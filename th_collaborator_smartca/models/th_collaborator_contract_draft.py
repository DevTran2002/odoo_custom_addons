# -*- coding: utf-8 -*-
import base64
import logging
import uuid
from urllib.parse import quote

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError

from .th_collaborator_sign_transaction import ACTIVE_TX_STATES
from ..services import th_crypto_helper

_logger = logging.getLogger(__name__)


class ThCollaboratorContractDraft(models.Model):
    """Mở rộng Phiếu soạn hợp đồng để xử lý ký số Bên A (eSeal) sau duyệt 3 cấp và bàn giao sang Hợp đồng chính thức."""
    _inherit = 'th.collaborator.contract.draft'

    state = fields.Selection(
        selection_add=[('company_signed', 'Đã ký số'), ('done',)],
        ondelete={'company_signed': lambda recs: recs.write({'state': 'approved'})},
    )
    th_approval_stage = fields.Selection(
        selection_add=[('company_signed', 'Đã ký số'), ('done',)],
        ondelete={'company_signed': 'set null'},
    )

    th_company_sign_state = fields.Selection([
        ('none', 'Chưa ký'),
        ('queued', 'Chờ ký lô'),
        ('signing', 'Đang gọi API'),
        ('signed', 'Đã ký Bên A'),
        ('error', 'Lỗi ký số'),
    ], string='Trạng thái ký số Bên A', default='none', readonly=True, copy=False, tracking=True, index=True)

    th_company_signed_pdf = fields.Binary(
        string='Tệp PDF đã ký Bên A', attachment=True, copy=False, readonly=True)
    th_company_signed_pdf_name = fields.Char(
        string='Tên tệp PDF đã ký Bên A', copy=False, readonly=True)
    th_sign_positions_json = fields.Text(
        string='Tọa độ chữ ký PDF (JSON)', readonly=True, copy=False)

    th_sign_transaction_ids = fields.One2many(
        'th.collaborator.sign.transaction', 'th_draft_id',
        string='Lịch sử giao dịch ký số')
    th_sign_transaction_count = fields.Integer(
        string='Số giao dịch ký số', compute='_compute_sign_transaction_count')
    th_last_sign_error = fields.Text(
        string='Lỗi ký số gần nhất', compute='_compute_last_sign_error')

    @api.depends('th_sign_transaction_ids')
    def _compute_sign_transaction_count(self):
        """Đếm tổng số lượt giao dịch ký số phát sinh trên phiếu soạn."""
        for rec in self:
            rec.th_sign_transaction_count = len(rec.th_sign_transaction_ids)

    @api.depends(
        'th_company_sign_state',
        'th_sign_transaction_ids.state',
        'th_sign_transaction_ids.th_error_code',
        'th_sign_transaction_ids.th_error_message',
    )
    def _compute_last_sign_error(self):
        """Tổng hợp mã lỗi và chi tiết lỗi của giao dịch Bên A gần nhất để hiển thị cảnh báo trên phiếu soạn (đọc sudo sau khi user đã có quyền đọc phiếu soạn)."""
        for rec in self:
            if rec.th_company_sign_state != 'error':
                rec.th_last_sign_error = False
                continue
            latest_err_tx = rec.sudo().th_sign_transaction_ids.filtered(
                lambda t: t.th_sign_side == 'company' and t.state in ('failed', 'cancelled')
            ).sorted('id', reverse=True)[:1]
            if not latest_err_tx:
                rec.th_last_sign_error = False
                continue
            code = f'[{latest_err_tx.th_error_code}] ' if latest_err_tx.th_error_code else ''
            rec.th_last_sign_error = f'{code}{latest_err_tx.th_error_message or ""}'.strip() or False

    @api.model_create_multi
    def create(self, vals_list):
        """Chặn ghi trực tiếp các trường kỹ thuật ký số SmartCA qua RPC khi khởi tạo phiếu soạn."""
        smartca_protected = {
            'th_company_sign_state',
            'th_company_signed_pdf',
            'th_company_signed_pdf_name',
            'th_sign_positions_json',
        }
        if not self.env.su:
            for vals in vals_list:
                if smartca_protected.intersection(vals.keys()):
                    raise AccessError(_('Không được phép tự gán trạng thái hoặc dữ liệu kỹ thuật ký số SmartCA.'))
        return super().create(vals_list)

    def write(self, vals):
        """Chặn ghi trực tiếp các trường kỹ thuật ký số SmartCA qua RPC khi cập nhật phiếu soạn."""
        smartca_protected = {
            'th_company_sign_state',
            'th_company_signed_pdf',
            'th_company_signed_pdf_name',
            'th_sign_positions_json',
        }
        if not self.env.su and smartca_protected.intersection(vals.keys()):
            raise AccessError(_('Không được phép chỉnh sửa trực tiếp trạng thái hoặc dữ liệu kỹ thuật ký số SmartCA.'))
        return super().write(vals)

    def _th_after_draft_approved(self):
        """Tự động đẩy phiếu soạn vào hàng đợi ký số Bên A sau khi hoàn tất duyệt 3 cấp nếu cấu hình bật."""
        super()._th_after_draft_approved()
        ConfigModel = self.env['th.collaborator.smartca.config']
        config = ConfigModel._get_active_config()
        if config and ConfigModel._get_automation_flag(
            'th_collaborator_smartca.auto_sign_on_approve',
            config=config,
            fallback_field='th_auto_sign_on_approve',
        ):
            self._th_enqueue_company_sign(raise_if_empty=False)

    def _compute_approval_stage(self):
        """Bổ sung ánh xạ giai đoạn Đã ký số khi phiếu soạn hoàn tất ký Bên A."""
        super()._compute_approval_stage()
        for draft in self:
            if draft.state == 'company_signed':
                draft.th_approval_stage = 'company_signed'

    def _th_check_can_create_official_contract(self):
        """Bắt buộc phiếu soạn phải hoàn tất ký số Bên A thành công mới được tạo Hợp đồng chính thức và gửi CTV."""
        self.ensure_one()
        if self.state == 'done':
            raise UserError(_('Phiếu soạn "%s" đã được tạo hợp đồng chính thức trước đó.') % (self.th_code or self.name))
        if self.th_company_sign_state in ('queued', 'signing'):
            raise UserError(_('Phiếu soạn "%s" đang xử lý ký số Bên A, vui lòng đợi hoàn tất trước khi tạo hợp đồng.') % (self.th_code or self.name))
        if self.state != 'company_signed' or self.th_company_sign_state != 'signed':
            raise UserError(_('Phiếu soạn "%s" chưa hoàn tất ký số Bên A (eSeal). Không thể chuyển sang Hợp đồng chính thức để gửi cho CTV.') % (self.th_code or self.name))

    def _th_after_official_contract_created(self, contract):
        """Đồng bộ lịch sử giao dịch, tệp PDF đã ký Bên A sang Hợp đồng chính thức và gửi email mời CTV nếu cấu hình bật."""
        super()._th_after_official_contract_created(contract)
        self.sudo().th_sign_transaction_ids.write({'th_contract_id': contract.id})

        if self.th_company_sign_state == 'signed' and self.th_company_signed_pdf:
            TxModel = self.env['th.collaborator.sign.transaction'].sudo()
            pdf_bytes = base64.b64decode(self.th_company_signed_pdf)
            file_name = self.th_company_signed_pdf_name or f'{contract.th_code or contract.id}_company_signed.pdf'
            result_doc = TxModel._th_upsert_signed_document(
                contract,
                'company_signed',
                file_name,
                pdf_bytes,
                'company',
                _('Ký số eSeal Bên A từ phiếu soạn %s.') % (self.th_code or self.name),
            )
            if result_doc.th_attachment_id and result_doc.th_attachment_id not in contract.th_company_attachment_ids:
                contract.sudo().write({'th_company_attachment_ids': [Command.link(result_doc.th_attachment_id.id)]})

            contract.sudo().write({
                'th_company_sign_state': 'signed',
                'th_sign_positions_json': self.th_sign_positions_json,
            })
            contract.message_post(
                body=_('Đã chuyển giao bản hợp đồng đã ký số Bên A "%s" từ phiếu soạn thảo.') % file_name
            )

            ConfigModel = self.env['th.collaborator.smartca.config']
            config = ConfigModel._get_active_config()
            auto_send = ConfigModel._get_automation_flag(
                'th_collaborator_smartca.auto_send_mail_after_company_sign',
                config=config,
                fallback_field='th_auto_send_mail_after_company_sign',
            )
            if auto_send and contract.state != 'cancel':
                try:
                    TxModel.with_delay(
                        channel='root.smartca',
                        max_retries=1,
                        description=_('Gửi email mời ký Bên B cho hợp đồng %s') % (contract.th_code or contract.id),
                    )._job_send_ctv_invite_mail(contract.id)
                except Exception as exc:
                    _logger.warning(
                        'Không thể đẩy job gửi email mời ký CTV cho HĐ %s: %s',
                        contract.id, th_crypto_helper.sanitize_log_text(str(exc), max_len=300),
                    )

    def _th_get_smartca_fallback_box_config(self, smartca_config=None):
        """Tổng hợp tọa độ dự phòng tầng 3 theo thứ tự ưu tiên từ mẫu hợp đồng đến cấu hình SmartCA chung."""
        self.ensure_one()
        cfg = smartca_config or self.env['th.collaborator.smartca.config']._get_active_config()
        tpl = self.th_contract_template_id

        sign_a_page = cfg.th_default_sign_a_page if cfg else -1
        sign_a_rect = cfg.th_default_sign_a_rect if cfg else '58,132,238,197'
        sign_b_page = cfg.th_default_sign_b_page if cfg else -1
        sign_b_rect = cfg.th_default_sign_b_rect if cfg else '336,132,516,197'

        if tpl:
            if getattr(tpl, 'th_sign_a_rect', False):
                sign_a_rect = tpl.th_sign_a_rect
            if getattr(tpl, 'th_sign_a_page', 0) != 0:
                sign_a_page = tpl.th_sign_a_page
            if getattr(tpl, 'th_sign_b_rect', False):
                sign_b_rect = tpl.th_sign_b_rect
            if getattr(tpl, 'th_sign_b_page', 0) != 0:
                sign_b_page = tpl.th_sign_b_page

        return {
            'th_sign_a_page': sign_a_page,
            'th_sign_a_rect': sign_a_rect,
            'th_sign_b_page': sign_b_page,
            'th_sign_b_rect': sign_b_rect,
        }

    def _th_check_company_sign_rights(self):
        """Kiểm tra người dùng có quyền Quản lý hoặc Quản trị viên trước khi kích hoạt ký số eSeal công ty."""
        if not (
            self.env.is_superuser()
            or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')
        ):
            raise AccessError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền kích hoạt ký số Bên A.'))
        self.check_access_rights('write')
        self.check_access_rule('write')

    @staticmethod
    def _format_batch_skip_lines(skipped, max_items=10):
        """Định dạng danh sách phiếu soạn bị bỏ qua trong thông báo ký lô."""
        lines = [f'- {rec.th_code or rec.name}: {reason}' for rec, reason in skipped[:max_items]]
        if len(skipped) > max_items:
            lines.append(_('... và %s phiếu khác.') % (len(skipped) - max_items))
        return '\n'.join(lines)

    def _th_enqueue_company_sign(self, raise_if_empty=True):
        """Khóa tư vấn từng phiếu soạn, tạo giao dịch queued, chia lô theo batch_size và đẩy queue_job kênh root.smartca."""
        config = self.env['th.collaborator.smartca.config']._get_active_config(raise_if_missing=raise_if_empty)
        if not config:
            return {'queued_count': 0, 'skipped': []}

        TxModel = self.env['th.collaborator.sign.transaction'].sudo()
        TxModel._th_reclaim_stale_processing(draft_ids=self.ids, max_age_minutes=10)
        TxModel._th_reclaim_dead_queue_transactions(draft_ids=self.ids)

        eligible_drafts = self.env['th.collaborator.contract.draft']
        skipped = []
        for rec in self:
            if rec.state == 'done':
                skipped.append((rec, _('Phiếu soạn đã tạo Hợp đồng chính thức, không thể ký lại')))
                continue
            if rec.state == 'company_signed' or rec.th_company_sign_state == 'signed':
                skipped.append((rec, _('Phiếu soạn đã ký số Bên A trước đó')))
                continue
            if rec.state != 'approved':
                skipped.append((rec, _('Phiếu soạn chưa hoàn tất duyệt 3 cấp')))
                continue
            if not TxModel._th_try_advisory_lock_draft(rec.id, 'company'):
                skipped.append((rec, _('Phiếu soạn đang được tiến trình khác xử lý ký số')))
                continue

            active_tx = TxModel.search([
                ('th_draft_id', '=', rec.id),
                ('th_sign_side', '=', 'company'),
                ('state', 'in', ACTIVE_TX_STATES),
            ], limit=1)
            if active_tx:
                skipped.append((rec, _('Đang có giao dịch ký Bên A ở trạng thái chờ/đang xử lý')))
                continue

            if not rec.th_raw_pdf_file:
                try:
                    with self.env.cr.savepoint():
                        rec._th_render_approved_pdf()
                except Exception as exc:
                    skipped.append((rec, _('Không thể kết xuất PDF gốc: %s') % str(exc)))
                    continue

            eligible_drafts |= rec

        if not eligible_drafts:
            if raise_if_empty:
                details = self._format_batch_skip_lines(skipped)
                raise UserError(_('Không có phiếu soạn nào đủ điều kiện ký số Bên A.\n%s') % details)
            return {'queued_count': 0, 'skipped': skipped}

        batch_size = max(1, min(50, int(config.th_batch_size or 15)))
        draft_list = list(eligible_drafts)
        total_queued = 0

        for idx in range(0, len(draft_list), batch_size):
            chunk = draft_list[idx:idx + batch_size]
            batch_uid = f'BATCH-{uuid.uuid4().hex[:12].upper()}'
            created_txs = self.env['th.collaborator.sign.transaction'].sudo()
            for draft in chunk:
                tx = TxModel.create({
                    'th_draft_id': draft.id,
                    'th_contract_id': draft.th_contract_id.id if draft.th_contract_id else False,
                    'th_config_id': config.id,
                    'th_transaction_id': str(uuid.uuid4()),
                    'th_doc_id': f'DOCA-D{draft.id}-{uuid.uuid4().hex[:8].upper()}',
                    'th_batch_uid': batch_uid,
                    'th_sign_side': 'company',
                    'th_environment': config.th_environment,
                    'th_signer_uid': config.th_eseal_user_id,
                    'state': 'queued',
                    'th_requested_at': fields.Datetime.now(),
                })
                created_txs |= tx
                draft.sudo().write({
                    'th_company_sign_state': 'queued',
                })
                total_queued += 1

            job_desc = _('Ký số eSeal Bên A lô %s (%s phiếu soạn)') % (batch_uid, len(created_txs))
            delayed = TxModel.with_delay(
                channel='root.smartca',
                max_retries=1,
                description=job_desc,
            )._job_process_company_sign_batch(batch_uid, created_txs.ids)
            if delayed and getattr(delayed, 'uuid', None):
                created_txs.write({'th_queue_job_uuid': delayed.uuid})

            TxModel.with_delay(
                channel='root.smartca',
                eta=660,
                max_retries=1,
                description=_('Giám sát giải phóng lô eSeal %s') % batch_uid,
            )._job_watchdog_company_batch(batch_uid)

        return {'queued_count': total_queued, 'skipped': skipped}

    def action_smartca_sign_company(self):
        """Đẩy phiếu soạn hiện tại vào hàng đợi ký số eSeal Bên A qua VNPT SmartCA."""
        self.ensure_one()
        self._th_check_company_sign_rights()
        self._th_enqueue_company_sign(raise_if_empty=True)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đã đưa vào hàng đợi ký số Bên A'),
                'message': _('Phiếu soạn "%s" đã được xếp vào hàng đợi ký số eSeal VNPT SmartCA.') % (self.th_code or self.name),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_smartca_sign_company_batch(self):
        """Ký số Bên A hàng loạt cho các phiếu soạn đã chọn trên danh sách."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một phiếu soạn để ký số Bên A.'))
        self._th_check_company_sign_rights()
        result = self._th_enqueue_company_sign(raise_if_empty=True)
        skipped = result['skipped']
        msg_lines = [_('Đã xếp vào hàng đợi ký số eSeal %s/%s phiếu soạn.') % (result['queued_count'], len(self))]
        if skipped:
            msg_lines.append(_('\nCác phiếu bị bỏ qua (%s):') % len(skipped))
            msg_lines.append(self._format_batch_skip_lines(skipped))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Ký số Bên A hàng loạt'),
                'message': '\n'.join(msg_lines),
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_view_sign_transactions(self):
        """Mở danh sách toàn bộ giao dịch ký số VNPT SmartCA của phiếu soạn hiện tại."""
        self.ensure_one()
        return {
            'name': _('Lịch sử ký số - %s') % (self.th_code or self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.sign.transaction',
            'view_mode': 'tree,form',
            'domain': [('th_draft_id', '=', self.id)],
            'context': {'create': False, 'edit': False},
        }

    def action_preview_contract_pdf(self):
        """Hiển thị bản xem trước đồng bộ: ưu tiên PDF đã ký số (hoặc PDF gốc khi hoàn tất) thay vì HTML thô."""
        self.ensure_one()
        self.check_access_rights('read')
        self.check_access_rule('read')
        title = self.name or self.th_code or _('Phiếu soạn HĐ CTV')
        if self.th_company_signed_pdf:
            filename = self.th_company_signed_pdf_name or f'{self.th_code or self.id}_company_signed.pdf'
            preview_url = f'/web/content/th.collaborator.contract.draft/{self.id}/th_company_signed_pdf/{quote(filename)}'
            return self.env['th.collaborator.contract.preview.wizard']._th_open_pdf_preview(
                title=title,
                pdf_datas=self.th_company_signed_pdf,
                filename=filename,
                preview_url=preview_url,
                draft_id=self.id,
            )
        if self.state == 'done' and self.th_raw_pdf_file:
            filename = self.th_raw_pdf_filename or f'{self.th_code or self.id}.pdf'
            preview_url = f'/web/content/th.collaborator.contract.draft/{self.id}/th_raw_pdf_file/{quote(filename)}'
            return self.env['th.collaborator.contract.preview.wizard']._th_open_pdf_preview(
                title=title,
                pdf_datas=self.th_raw_pdf_file,
                filename=filename,
                preview_url=preview_url,
                draft_id=self.id,
            )
        return super().action_preview_contract_pdf()
