# -*- coding: utf-8 -*-
import base64
import logging
import os
import re
from markupsafe import escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command

_logger = logging.getLogger(__name__)


class ThCollaboratorContractDocumentOps(models.Model):
    """Mở rộng Hợp đồng CTV cho nghiệp vụ portal upload, tải file, bóc tách tên và thay thế tài liệu."""
    _inherit = 'th.collaborator.contract'

    def _build_self_contract_file_names(self, original_names):
        """Quy chuẩn hóa tên tệp CTV tải lên theo cú pháp: SĐT_MãHĐ_TênHĐ.đuôi_tệp."""
        self.ensure_one()
        phone = self.th_collaborator_id.th_phone_normalized or ''
        code = self.th_code or ''
        name = self.name or ''
        base_name = re.sub(r'[\\/:*?"<>|]+', '_', f'{phone}_{code}_{name}').strip()
        file_names = []
        for index, original_name in enumerate(original_names, start=1):
            extension = os.path.splitext(original_name or '')[1].lower()
            suffix = f'_{index}' if len(original_names) > 1 else ''
            file_names.append(f'{base_name}{suffix}{extension}')
        return file_names

    def _add_self_contracts(self, files, upload_type='signed_template', ctv_notes=None):
        """Lưu trữ tệp hợp đồng do CTV gửi lên qua cổng portal trực tuyến."""
        self.ensure_one()
        if upload_type not in ('signed_template', 'raw_template'):
            upload_type = 'signed_template'
        Attachment = self.env['ir.attachment']
        DocModel = self.env['th.collaborator.contract.document']
        existing_attachments = {att.name: att for att in self.th_self_attachment_ids}
        file_names = self._build_self_contract_file_names([file_name for file_name, _dummy in files])

        result_attachments = self.env['ir.attachment']
        commands = []
        is_raw = bool(upload_type == 'raw_template')
        doc_type = 'ctv_signed' if is_raw else 'ctv_digital_signed'
        notes = _('Bản ký từ mẫu chưa có chữ ký số công ty') if is_raw else _('Bản ký từ mẫu đã có chữ ký số công ty')
        clean_notes = (ctv_notes or '').strip()[:1000]
        if clean_notes:
            notes = f"{notes} | Ghi chú CTV: {clean_notes}"

        for file_name, (_dummy, content) in zip(file_names, files):
            raw_b64 = base64.b64encode(content) if isinstance(content, bytes) else content
            if file_name in existing_attachments:
                att = existing_attachments[file_name]
                att.write({'raw': content})
                result_attachments |= att
            else:
                att = Attachment.create({
                    'name': file_name,
                    'raw': content,
                    'res_model': self._name,
                    'res_id': self.id,
                })
                commands.append(Command.link(att.id))
                result_attachments |= att

            existing_doc = self.th_document_ids.filtered(
                lambda d: d.name == file_name and d.th_uploaded_by == 'ctv')[:1]
            if existing_doc:
                existing_doc.write({
                    'th_file': raw_b64,
                    'th_document_type': doc_type,
                    'th_upload_date': fields.Datetime.now(),
                    'th_attachment_id': att.id,
                    'th_notes': notes,
                })
            else:
                DocModel.create({
                    'name': file_name,
                    'th_contract_id': self.id,
                    'th_document_type': doc_type,
                    'th_file': raw_b64,
                    'th_file_name': file_name,
                    'th_attachment_id': att.id,
                    'th_uploaded_by': 'ctv',
                    'th_upload_date': fields.Datetime.now(),
                    'th_notes': notes,
                })

        new_state = 'pending_sign' if is_raw else 'submitted'
        vals = {
            'th_last_upload_date': fields.Datetime.now(),
            'state': new_state,
            'th_contract_flow': upload_type,
        }
        if commands:
            vals['th_self_attachment_ids'] = commands
        self.write(vals)

        if is_raw:
            msg = _('CTV đã nộp %s file hợp đồng từ mẫu chưa có chữ ký số công ty: %s. Trạng thái chuyển sang Chờ ký.') % (
                len(result_attachments), escape(', '.join(result_attachments.mapped('name'))))
        else:
            msg = _('CTV đã nộp %s file hợp đồng từ mẫu đã có chữ ký số công ty: %s. Trạng thái chuyển sang Kiểm tra.') % (
                len(result_attachments), escape(', '.join(result_attachments.mapped('name'))))
        if clean_notes:
            msg += _('<br/><strong>Ghi chú từ CTV:</strong> <em>%s</em>') % escape(clean_notes)
        self.message_post(body=msg, subtype_xmlid='mail.mt_comment')
        _logger.info('Collaborator contract %s: uploaded %s file(s) with state %s', self.id, len(result_attachments), new_state)
        return result_attachments

    def action_open_upload_document_wizard(self):
        """Mở cửa sổ wizard cho phép nhân viên tải lên tệp hợp đồng."""
        self.ensure_one()
        if self.th_is_readonly:
            raise UserError(_('Hợp đồng đã ở trạng thái Hoàn tất hoặc Đã hủy, không thể tải lên thêm tệp.'))
        default_doc_type = 'final_signed' if self.state in ('submitted', 'pending_sign') else False
        if not default_doc_type and self.state in ('draft', 'legal_review'):
            type_names = ' '.join(self.th_contract_type_ids.mapped('name') or []).lower()
            if any(k in type_names for k in ('chưa ký', 'chua ky')) or self.th_contract_flow == 'raw_template':
                default_doc_type = 'company_raw'
            else:
                default_doc_type = 'company_signed'
        return {
            'name': _('Tải lên tệp hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.document.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_contract_id': self.id,
                'default_th_document_type': default_doc_type,
            },
        }

    def _get_download_contract_action(self, contract_type):
        """Khởi tạo hành động tải tệp hợp đồng về máy người dùng theo phân loại."""
        self.ensure_one()
        contract = self
        if contract_type == 'company':
            attachments = contract._get_company_mail_attachments()
        elif contract_type == 'self':
            attachments = contract.th_self_attachment_ids
        else:
            attachments = contract.th_final_attachment_id

        if not attachments:
            raise UserError(_('Hợp đồng "%s" chưa có file để tải về.') % contract.name)

        return {
            'type': 'ir.actions.act_url',
            'url': f'/th_collaborator/download_file?contract_id={contract.id}&contract_type={contract_type}',
            'target': 'self',
        }

    def th_action_download_company_contracts(self):
        """Tải tệp hợp đồng do công ty cung cấp về máy."""
        return self._get_download_contract_action('company')

    def th_action_download_self_contracts(self):
        """Tải tệp hợp đồng do CTV nộp về máy."""
        return self._get_download_contract_action('self')

    def th_action_download_final_contracts(self):
        """Tải tệp hợp đồng hoàn tất đủ chữ ký hai bên về máy."""
        return self._get_download_contract_action('final')

    def action_open_batch_contract_wizard(self):
        """Mở cửa sổ wizard thao tác tải / nạp hàng loạt cho các hợp đồng đã chọn."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất 1 hợp đồng.'))
        return {
            'name': _('Thao tác tệp hợp đồng hàng loạt'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.batch.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_contract_ids': [Command.set(self.ids)],
            },
        }

    @api.model
    def _th_extract_file_info(self, file_name):
        """Bóc tách số điện thoại, mã hợp đồng và tên CTV từ tên tệp theo quy chuẩn [Mã HĐ]-[SĐT]-[Tên CTV]."""
        Profile = self.env['th.collaborator.profile']
        base_name = os.path.splitext(os.path.basename(file_name or ''))[0].strip()

        parts = [p.strip() for p in re.split(r'\s*-\s*', base_name) if p.strip()]
        if len(parts) < 2:
            parts = [p.strip() for p in re.split(r'\s*_\s*', base_name) if p.strip()]

        phone_idx = -1
        phone_val = False
        for idx, part in enumerate(parts):
            norm_phone = Profile._normalize_phone(part)
            if norm_phone and len(norm_phone) in (10, 11) and norm_phone.startswith('0'):
                phone_idx = idx
                phone_val = norm_phone
                break

        if phone_idx != -1:
            if phone_idx > 0:
                code = '-'.join(parts[:phone_idx]).strip()
                collaborator_name = ' - '.join(parts[phone_idx + 1:]).strip() if phone_idx + 1 < len(parts) else False
            else:
                code = parts[1].strip() if len(parts) > 1 else False
                collaborator_name = ' - '.join(parts[2:]).strip() if len(parts) > 2 else False
            return phone_val, code, collaborator_name

        return False, False, False

    @api.model
    def _th_match_contract_for_file(self, file_name, candidate_contracts=None):
        """Tìm kiếm và đối chiếu hợp đồng phù hợp từ tên tệp tin tải lên theo quy chuẩn [Mã HĐ]-[SĐT]-[Tên CTV]."""
        phone, code, collaborator_name = self._th_extract_file_info(file_name)
        if not phone:
            return False, False, False, False, _(
                '%s: Tên tệp thiếu Số điện thoại CTV hợp lệ. Bắt buộc theo quy chuẩn [Mã HĐ]-[SĐT]-[Tên CTV].'
            ) % file_name
        if not code or not code.strip():
            return False, phone, False, False, _(
                '%s: Tên tệp thiếu Mã hợp đồng. Bắt buộc theo quy chuẩn [Mã HĐ]-[SĐT]-[Tên CTV].'
            ) % file_name

        Profile = self.env['th.collaborator.profile']
        if candidate_contracts is not None:
            for contract in candidate_contracts:
                c_code = (contract.th_code or '').strip().lower()
                c_phone = contract.th_collaborator_id.th_phone_normalized or Profile._normalize_phone(contract.th_phone or '')
                if c_code == code.lower() and c_phone == phone:
                    return contract, phone, code, collaborator_name, False
            return False, phone, code, collaborator_name, _(
                '%s: Không tìm thấy hợp đồng nào khớp cả Mã HĐ "%s" và SĐT "%s" trong danh sách đã chọn.'
            ) % (file_name, code, phone)

        existing_contract = self.search([('th_code', '=', code)], limit=1)
        if existing_contract:
            c_phone = existing_contract.th_collaborator_id.th_phone_normalized or Profile._normalize_phone(existing_contract.th_phone or '')
            if c_phone != phone:
                return False, phone, code, collaborator_name, _(
                    '%s: Mã HĐ "%s" thuộc về CTV khác (%s), không khớp với CTV có SĐT %s (%s).'
                ) % (file_name, code, existing_contract.th_collaborator_id.name, phone, collaborator_name or _('Chưa rõ tên'))
        return existing_contract, phone, code, collaborator_name, False

    def _th_prepare_attachment_from_input(self, attachment):
        """Chuẩn hóa dữ liệu đầu vào (ir.attachment hoặc tuple) thành ir.attachment gắn vào hợp đồng (dùng sudo tạo attachment)."""
        self.ensure_one()
        if isinstance(attachment, models.Model) and attachment._name == 'ir.attachment':
            att = attachment
            file_name = att.name
            file_data = att.datas
        else:
            file_name, file_data = attachment
            att = self.env['ir.attachment'].sudo().create({
                'name': file_name,
                'datas': file_data,
                'res_model': self._name,
                'res_id': self.id,
            })

        if att.res_model != self._name or att.res_id != self.id:
            att.write({'res_model': self._name, 'res_id': self.id})
        return att, file_name, file_data

    def _th_check_document_write_access(self):
        """Kiểm tra quyền ghi hợp đồng và trạng thái chưa khóa trước khi thay đổi tài liệu."""
        self.ensure_one()
        if not self.env.su:
            self.check_access_rights('write')
            self.check_access_rule('write')
        if self.th_is_readonly:
            raise UserError(_('Hợp đồng "%s" đã Hoàn tất hoặc Đã hủy, không thể cập nhật tệp tài liệu.') % self.name)

    def _th_attach_document_file(self, attachment, document_type='company_signed', notes=None, user_id=None):
        """Khởi tạo tài liệu hợp đồng và liên kết tệp đính kèm (kiểm tra quyền ghi trước khi dùng sudo)."""
        self.ensure_one()
        self._th_check_document_write_access()
        DocModel = self.env['th.collaborator.contract.document']
        DocModel.check_access_rights('create')
        current_user = (user_id or self.env.user.id) if self.env.su else self.env.user.id
        att, file_name, file_data = self._th_prepare_attachment_from_input(attachment)
        uploaded_by = 'ctv' if document_type in ('ctv_signed', 'ctv_digital_signed') else 'company'

        new_doc = DocModel.sudo().create({
            'name': file_name,
            'th_contract_id': self.id,
            'th_document_type': document_type,
            'th_file': file_data,
            'th_file_name': file_name,
            'th_attachment_id': att.id,
            'th_uploaded_by': uploaded_by,
            'th_upload_date': fields.Datetime.now(),
            'th_user_id': current_user,
            'th_notes': notes or _('Bổ sung tệp tài liệu hợp đồng'),
        })

        if document_type in ('company_signed', 'company_raw'):
            if att.id not in self.th_company_attachment_ids.ids:
                self.write({'th_company_attachment_ids': [Command.link(att.id)]})
        elif document_type in ('ctv_signed', 'ctv_digital_signed'):
            if att.id not in self.th_self_attachment_ids.ids:
                self.write({'th_self_attachment_ids': [Command.link(att.id)]})
            self.sudo().write({'th_last_upload_date': fields.Datetime.now()})
        elif document_type == 'final_signed':
            self.write({'th_final_attachment_id': att.id})

        doc_type_label = dict(DocModel._fields['th_document_type'].selection).get(document_type, document_type)
        self.message_post(body=_('Đã nạp tệp tài liệu mới "%s" (Phân loại: %s).') % (escape(file_name or ''), escape(doc_type_label)))
        return new_doc

    def _th_replace_document_file(self, attachment, document_type='company_signed', notes=None, user_id=None):
        """Thay thế tệp tài liệu cũ trên hợp đồng bằng tệp mới và dọn dẹp liên kết tệp cũ (kiểm tra quyền ghi trước khi dùng sudo)."""
        self.ensure_one()
        self._th_check_document_write_access()
        DocModel = self.env['th.collaborator.contract.document']
        DocModel.check_access_rights('write')
        DocModel.check_access_rights('create')
        current_user = (user_id or self.env.user.id) if self.env.su else self.env.user.id
        att, file_name, file_data = self._th_prepare_attachment_from_input(attachment)

        if document_type not in ('company_signed', 'company_raw'):
            return self._th_attach_document_file(att, document_type=document_type, notes=notes, user_id=current_user)

        old_file_names = self.th_company_attachment_ids.mapped('name')
        old_same_name_atts = self.th_company_attachment_ids.filtered(lambda a: a.name == file_name)
        commands = [Command.link(att.id)]
        for old_a in old_same_name_atts:
            if old_a.id != att.id:
                commands.append(Command.unlink(old_a.id))
        self.write({'th_company_attachment_ids': commands})

        same_name_docs = self.th_document_ids.filtered(
            lambda d: d.name == file_name or d.th_file_name == file_name
        )
        target_doc = False
        if same_name_docs:
            target_doc = same_name_docs.sorted(
                key=lambda d: (d.th_upload_date or fields.Datetime.now(), d.id),
                reverse=True
            )[0]
        else:
            type_docs = self.th_document_ids.filtered(lambda d: d.th_document_type == document_type)
            if len(type_docs) == 1:
                target_doc = type_docs[0]

        if target_doc:
            old_att = target_doc.th_attachment_id
            target_doc.sudo().write({
                'name': file_name,
                'th_document_type': document_type,
                'th_file': file_data,
                'th_file_name': file_name,
                'th_attachment_id': att.id,
                'th_uploaded_by': 'company',
                'th_upload_date': fields.Datetime.now(),
                'th_user_id': current_user,
                'th_notes': notes or _('Thay thế tệp hợp đồng'),
            })
            if old_att and old_att.id != att.id:
                if old_att.id in self.th_company_attachment_ids.ids:
                    self.write({'th_company_attachment_ids': [Command.unlink(old_att.id)]})
                other_using_old = self.th_document_ids.filtered(
                    lambda d: d.id != target_doc.id and d.th_attachment_id.id == old_att.id
                )
                if not other_using_old and old_att.res_model == self._name and old_att.res_id == self.id:
                    old_att.sudo().unlink()
        else:
            DocModel.sudo().create({
                'name': file_name,
                'th_contract_id': self.id,
                'th_document_type': document_type,
                'th_file': file_data,
                'th_file_name': file_name,
                'th_attachment_id': att.id,
                'th_uploaded_by': 'company',
                'th_upload_date': fields.Datetime.now(),
                'th_user_id': current_user,
                'th_notes': notes or _('Thay thế tệp hợp đồng'),
            })

        self.message_post(
            body=_('Đã thay thế tệp hợp đồng công ty cũ [%s] bằng tệp mới [%s].') % (
                escape(', '.join(old_file_names) if old_file_names else _('Chưa có')),
                escape(file_name or ''),
            )
        )
