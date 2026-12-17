# -*- coding: utf-8 -*-
import logging
from markupsafe import escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command

_logger = logging.getLogger(__name__)


class ThCollaboratorContractMail(models.Model):
    """Mở rộng Hợp đồng CTV cho nghiệp vụ phát hành email mời ký, nhắc nhở, hoàn tất và cron."""
    _inherit = 'th.collaborator.contract'

    @api.model
    def _get_mail_template_from_param(self, param_key, fallback_xmlid):
        """Đọc mẫu email từ tham số hệ thống (dùng sudo đọc ir.config_parameter) và dự phòng về mẫu mặc định."""
        template_id_str = self.env['ir.config_parameter'].sudo().get_param(param_key)
        if template_id_str:
            try:
                template = self.env['mail.template'].browse(int(template_id_str)).exists()
                if template:
                    return template
            except (ValueError, TypeError):
                _logger.warning('Giá trị tham số %s không phải số nguyên hợp lệ: %s', param_key, repr(template_id_str)[:100])
        return self.env.ref(fallback_xmlid, raise_if_not_found=False)

    @api.model
    def _get_contract_mail_template(self):
        """Lấy mẫu email phát hành hợp đồng theo cấu hình hệ thống hoặc mẫu mặc định."""
        return self._get_mail_template_from_param(
            'th_collaborator.contract_mail_template_id',
            'th_collaborator.th_collaborator_profile_send_mail_template',
        )

    @api.model
    def _get_contract_reminder_mail_template(self):
        """Lấy mẫu email nhắc nhở nộp hợp đồng theo cấu hình hệ thống hoặc mẫu mặc định."""
        return self._get_mail_template_from_param(
            'th_collaborator.contract_reminder_mail_template_id',
            'th_collaborator.th_collaborator_contract_reminder_mail_template',
        )

    @api.model
    def _get_contract_final_mail_template(self):
        """Lấy mẫu email gửi trả bản hợp đồng hoàn tất theo cấu hình hệ thống hoặc mẫu mặc định."""
        return self._get_mail_template_from_param(
            'th_collaborator.contract_final_mail_template_id',
            'th_collaborator.th_collaborator_contract_final_mail_template',
        )

    def _get_company_mail_attachments(self):
        """Lấy danh sách tệp đính kèm do công ty cung cấp để gửi mail cho CTV."""
        self.ensure_one()
        target_docs = self.th_document_ids.filtered(
            lambda d: d.th_document_type in ('company_raw', 'company_signed')
        )
        attachments = target_docs.mapped('th_attachment_id')
        if not attachments and self.th_company_attachment_ids:
            attachments = self.th_company_attachment_ids
        return attachments

    def _th_merge_mail_attachments(self, template, company_attachments):
        """Gộp danh sách tệp hợp đồng công ty với tệp đính kèm cố định trên mẫu email (dùng sudo đọc attachment_ids trên mẫu)."""
        template_attachments = template.sudo().attachment_ids if template else self.env['ir.attachment']
        all_attachments = company_attachments | template_attachments
        attachment_commands = [Command.link(att_id) for att_id in all_attachments.ids]
        return attachment_commands, all_attachments

    def _get_contract_mail_cc(self, include_officer=False):
        """Lấy danh sách địa chỉ email CC từ hợp đồng (kèm email người phụ trách nếu cần)."""
        self.ensure_one()
        cc_list = []
        email_cc = self.th_email_cc or self.th_collaborator_id.th_email_cc
        if email_cc:
            raw_ccs = [e.strip() for e in email_cc.replace(';', ',').split(',') if e.strip()]
            cc_list.extend(raw_ccs)
        if include_officer and self.user_id.email and self.user_id.email not in cc_list:
            cc_list.append(self.user_id.email)
        return ', '.join(cc_list) if cc_list else False

    def _th_send_invite_mail_single(self, template):
        """Kiểm tra điều kiện và phát hành một email mời ký hợp đồng cho CTV; trả về (ok, error_message)."""
        self.ensure_one()
        if not self.th_completion_deadline:
            return False, _('Hợp đồng chưa có Hạn hoàn thiện hợp đồng.')
        if self.state not in ('draft', 'sent', 'mail_error'):
            return False, _('Hợp đồng chưa ở trạng thái "Dự thảo" hoặc "Gửi mail" để phát hành email.')
        if not self.th_email:
            return False, _('CTV chưa có địa chỉ email để gửi hợp đồng.')
        if not self.user_id.email:
            return False, _('Người phụ trách chưa có địa chỉ email để làm hòm thư phát hành.')

        company_attachments = self._get_company_mail_attachments()
        if not company_attachments:
            return False, _('Hợp đồng chưa có tài liệu bản công ty ký số hoặc chưa ký số để gửi.')
        if not template:
            return False, _('Không tìm thấy mẫu email gửi hợp đồng.')

        if not self.env.su:
            self.check_access_rights('write')
            self.check_access_rule('write')
        try:
            attachment_commands, all_attachments = self._th_merge_mail_attachments(template, company_attachments)
            email_values = {
                'email_from': self.user_id.email_formatted,
                'reply_to': self.user_id.email_formatted,
                'attachment_ids': attachment_commands,
            }
            email_cc = self._get_contract_mail_cc()
            if email_cc:
                email_values['email_cc'] = email_cc
            mail_id = template.with_context(th_skip_mail_state_sync=True).send_mail(
                self.id, force_send=True, email_values=email_values
            )
            mail = self.env['mail.mail'].browse(mail_id)
            if mail.exists() and mail.state == 'exception':
                err_detail = mail.failure_reason or _('Máy chủ gửi mail (SMTP) báo lỗi khi gửi thư.')
                self.sudo().write({'state': 'mail_error', 'th_mail_error': err_detail})
                self.message_post(body=_('Gửi email hợp đồng thất bại: %s') % escape(err_detail))
                return False, err_detail

            self.sudo().write({
                'th_mail_sent_date': fields.Datetime.now(),
                'th_reminder_date': False,
                'th_mail_error': False,
                'state': 'sent',
            })
            attached_names = ', '.join(all_attachments.mapped('name'))
            self.message_post(
                body=_('Đã phát hành email hợp đồng thành công cho CTV: %s (Đính kèm: %s)') % (
                    escape(self.th_email or ''), escape(attached_names)
                )
            )
            return True, False
        except Exception as exc:
            _logger.warning('Lỗi phát hành email hợp đồng %s: %s', self.id, repr(exc)[:300])
            err_detail = _('Lỗi máy chủ khi gửi email hợp đồng. Vui lòng kiểm tra cấu hình SMTP.')
            self.sudo().write({'state': 'mail_error', 'th_mail_error': err_detail})
            self.message_post(body=err_detail)
            return False, err_detail

    def th_action_send_contract_mail(self):
        """Phát hành email mời ký hợp đồng đến địa chỉ email của CTV."""
        self.ensure_one()
        if not self.th_completion_deadline:
            raise UserError(_('Vui lòng nhập "Hạn hoàn thiện hợp đồng" trước khi gửi email cho CTV.'))
        if self.state not in ('draft', 'sent', 'mail_error'):
            raise UserError(_('Hợp đồng không ở trạng thái hợp lệ để gửi email (Cần ở trạng thái "Dự thảo").'))

        default_template = self._get_contract_mail_template()
        ok, error_msg = self._th_send_invite_mail_single(default_template)
        if not ok:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Gửi email hợp đồng thất bại'),
                    'message': error_msg,
                    'type': 'danger',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Thành công'),
                'message': _('Đã phát hành email hợp đồng thành công cho CTV: %s') % self.th_email,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def th_action_send_contract_mail_batch(self):
        """Gửi email hợp đồng hàng loạt cho các bản ghi được chọn trên danh sách."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một hợp đồng để gửi mail.'))

        default_template = self._get_contract_mail_template()
        if not default_template:
            raise UserError(_('Không tìm thấy mẫu email gửi hợp đồng.'))

        skipped_records = []
        processable_records = self.env['th.collaborator.contract']

        for rec in self:
            if rec.state in ('close', 'cancel'):
                skipped_records.append((rec, _('Đã hoàn tất hoặc đã hủy')))
            elif rec.th_is_expired:
                skipped_records.append((rec, _('Đã hết hạn hiệu lực')))
            elif rec.state in ('submitted', 'pending_sign'):
                skipped_records.append((rec, _('CTV đã nộp bản ký / đang xử lý duyệt')))
            elif rec.state == 'sent':
                skipped_records.append((rec, _('Đã gửi mail trước đó')))
            elif rec.state not in ('draft', 'mail_error'):
                skipped_records.append((rec, _('Không ở trạng thái Dự thảo / Gửi mail lỗi')))
            else:
                processable_records |= rec

        if not processable_records:
            raise UserError(
                _('Không có hợp đồng nào phù hợp để gửi mail trong các bản ghi đã chọn.\n\nChi tiết các hợp đồng bị bỏ qua:\n%s')
                % self._format_batch_skip_lines(skipped_records)
            )

        success_records = self.env['th.collaborator.contract']
        failed_records = []
        for rec in processable_records:
            ok, err_detail = rec._th_send_invite_mail_single(default_template)
            if ok:
                success_records |= rec
            else:
                failed_records.append((rec, err_detail))

        summary_lines = [
            _('Tổng kết gửi mail: Thành công %s/%s hợp đồng cần gửi.') % (len(success_records), len(processable_records))
        ]
        if skipped_records:
            summary_lines.append(_('Đã bỏ qua %s hợp đồng do đã hoàn tất, đã nộp hoặc đã gửi mail trước đó.') % len(skipped_records))
        if failed_records:
            summary_lines.append(_('\nDanh sách thất bại (%s):') % len(failed_records))
            summary_lines.append(self._format_batch_skip_lines(failed_records))

        _logger.info('Batch mail sent: %s success, %s skipped, %s failed', len(success_records), len(skipped_records), len(failed_records))

        notify_type = 'success' if not failed_records else ('warning' if success_records else 'danger')
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Kết quả gửi email hợp đồng'),
                'type': notify_type,
                'message': '\n'.join(summary_lines),
                'sticky': bool(failed_records or skipped_records),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def th_action_send_final_contract_mail(self):
        """Gửi trả bản hợp đồng đã hoàn tất đủ 2 chữ ký cho CTV qua email (yêu cầu quyền Quản lý và ghi nhận mail)."""
        self.ensure_one()
        if not (self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser()):
            raise UserError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền gửi trả bản hoàn tất và chốt Hoàn tất hợp đồng.'))
        if not self.env.su:
            self.check_access_rights('write')
            self.check_access_rule('write')
        if self.state not in ('submitted', 'pending_sign'):
            raise UserError(_('Chỉ có thể gửi trả bản hoàn tất khi hợp đồng đang ở trạng thái "Kiểm tra" hoặc "Chờ ký".'))

        if not self.th_final_attachment_id:
            final_doc = self.th_document_ids.filtered(lambda d: d.th_document_type == 'final_signed')[:1]
            if final_doc and final_doc.th_attachment_id:
                self.th_final_attachment_id = final_doc.th_attachment_id.id

        if not self.th_final_attachment_id:
            raise UserError(_('Vui lòng tải lên tệp hợp đồng hoàn tất đã đủ 2 chữ ký trước khi gửi trả CTV.'))
        if not self.th_email:
            raise UserError(_('CTV chưa có địa chỉ email để gửi hợp đồng.'))

        final_template = self._get_contract_final_mail_template()
        if not final_template:
            raise UserError(_('Không tìm thấy mẫu email gửi trả hợp đồng hoàn tất.'))

        attachment_commands, _all_attachments = self._th_merge_mail_attachments(
            final_template, self.th_final_attachment_id
        )
        email_values = {
            'email_from': self.user_id.email_formatted or self.env.company.email,
            'reply_to': self.user_id.email_formatted or self.env.company.email,
            'email_to': self.th_email,
            'attachment_ids': attachment_commands,
        }
        email_cc = self._get_contract_mail_cc()
        if email_cc:
            email_values['email_cc'] = email_cc
        mail_id = final_template.sudo().with_context(th_skip_mail_state_sync=True).send_mail(
            self.id, force_send=True, email_values=email_values
        )
        mail = self.env['mail.mail'].sudo().browse(mail_id)
        if mail.exists() and mail.state == 'exception':
            raise UserError(mail.failure_reason or _('Máy chủ SMTP báo lỗi khi gửi email hợp đồng hoàn tất.'))

        self.write({'state': 'close'})
        self.message_post(
            body=_('Đã gửi trả hợp đồng hoàn tất "%s" cho CTV qua email và chuyển trạng thái sang Hoàn tất.')
            % escape(self.th_final_attachment_id.name or '')
        )
        return True

    def _th_send_reminder_mail_single(self, reminder_template, days_diff=None):
        """Thực hiện gửi email nhắc nhở nộp bản ký cho một hợp đồng và ghi nhận nhật ký (dùng sudo hẹp cập nhật ngày nhắc)."""
        self.ensure_one()
        if not self.env.su:
            self.check_access_rights('write')
            self.check_access_rule('write')
        company_attachments = self._get_company_mail_attachments()
        if not company_attachments:
            raise UserError(_('Hợp đồng chưa có tài liệu công ty để đính kèm gửi thư nhắc nhở.'))
        attachment_commands, all_attachments = self._th_merge_mail_attachments(reminder_template, company_attachments)
        email_values = {
            'email_from': self.user_id.email_formatted or self.env.company.email,
            'reply_to': self.user_id.email_formatted or self.env.company.email,
            'email_to': self.th_email,
            'email_cc': self._get_contract_mail_cc(include_officer=True),
            'attachment_ids': attachment_commands,
        }
        reminder_template.with_context(th_skip_mail_state_sync=True).send_mail(
            self.id, force_send=True, email_values=email_values
        )
        self.sudo().write({'th_reminder_date': fields.Datetime.now()})
        attached_names = ', '.join(all_attachments.mapped('name'))
        if days_diff is not None:
            body = _('Hệ thống đã tự động gửi email nhắc nhở CTV nộp bản ký hợp đồng sau %s ngày gửi thư lần đầu (Đính kèm: %s).') % (
                days_diff, escape(attached_names or _('Không có tệp'))
            )
        else:
            body = _('Đã gửi email nhắc nhở CTV nộp bản ký hợp đồng đến: %s (Đính kèm: %s)') % (
                escape(self.th_email or ''), escape(attached_names)
            )
        self.message_post(body=body)

    def th_action_send_contract_reminder(self):
        """Gửi email nhắc nhở CTV hoàn thiện và nộp bản ký hợp đồng (kèm tệp hợp đồng công ty)."""
        self.ensure_one()
        if self.state in ('close', 'cancel'):
            raise UserError(_('Hợp đồng "%s" đã hoàn tất hoặc đã hủy, không thể gửi nhắc nhở.') % self.name)
        if self.th_is_expired:
            raise UserError(_('Hợp đồng "%s" đã hết hạn hiệu lực.') % self.name)
        if self.th_is_signed:
            raise UserError(_('Hợp đồng "%s" đã được CTV nộp bản ký.') % self.name)
        if not self.th_email:
            raise UserError(_('CTV chưa có địa chỉ email để gửi thư nhắc nhở.'))

        reminder_template = self._get_contract_reminder_mail_template()
        if not reminder_template:
            raise UserError(_('Không tìm thấy mẫu email nhắc nhở hợp đồng.'))

        try:
            self._th_send_reminder_mail_single(reminder_template)
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Thành công'),
                    'message': _('Đã gửi email nhắc nhở nộp bản ký cho CTV: %s') % self.th_email,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }
        except Exception as exc:
            _logger.warning('Lỗi gửi email nhắc nhở hợp đồng %s: %s', self.id, repr(exc)[:300])
            self.message_post(body=_('Không thể gửi email nhắc nhở. Vui lòng kiểm tra cấu hình SMTP.'))
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Gửi email nhắc nhở thất bại'),
                    'message': _('Không thể gửi email nhắc nhở. Vui lòng kiểm tra cấu hình SMTP.'),
                    'type': 'danger',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    @api.model
    def _th_cron_send_contract_reminders(self):
        """Cron job hằng ngày: Cập nhật hạn hợp đồng và tự động gửi email nhắc nhở sau 2 ngày nếu CTV chưa nộp bản ký."""
        tz_self = self.with_context(tz=self.env.company.partner_id.tz or 'Asia/Ho_Chi_Minh')
        today = fields.Date.context_today(tz_self)
        active_contracts = tz_self.search([
            ('date_end', '!=', False),
            ('state', '!=', 'cancel'),
        ])
        if active_contracts:
            active_contracts._compute_expiration_status()

        contracts = tz_self.search([
            ('state', '=', 'sent'),
            ('th_mail_sent_date', '!=', False),
            ('th_reminder_date', '=', False),
            ('th_is_signed', '=', False),
            ('th_is_expired', '=', False),
            ('th_email', '!=', False),
        ])
        reminder_template = self._get_contract_reminder_mail_template()
        if not reminder_template:
            _logger.warning('Không tìm thấy mẫu email nhắc nhở hợp đồng.')
            return False

        reminded_count = 0
        for contract in contracts:
            sent_date = fields.Date.context_today(tz_self, timestamp=contract.th_mail_sent_date)
            if not sent_date:
                continue
            days_diff = (today - sent_date).days
            if days_diff >= 2:
                try:
                    contract._th_send_reminder_mail_single(reminder_template, days_diff=days_diff)
                    reminded_count += 1
                except Exception as exc:
                    _logger.error('Lỗi khi gửi mail nhắc nhở hợp đồng %s: %s', contract.id, repr(exc)[:300])

        _logger.info('Cron _th_cron_send_contract_reminders hoàn thành: %s hợp đồng được nhắc nhở.', reminded_count)
        return True
