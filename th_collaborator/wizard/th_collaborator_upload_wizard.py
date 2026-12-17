# -*- coding: utf-8 -*-
import logging

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command

_logger = logging.getLogger(__name__)

MAX_UPLOAD_WIZARD_FILES = 50
MAX_UPLOAD_WIZARD_FILE_BYTES = 20 * 1024 * 1024


class ThCollaboratorUploadWizard(models.TransientModel):
    """Wizard hỗ trợ nạp hàng loạt file hợp đồng công ty từ máy tính."""
    _name = 'th.collaborator.upload.wizard'
    _description = 'Nạp hợp đồng CTV hàng loạt'

    th_mode = fields.Selection([
        ('add', 'Bổ sung hợp đồng mới'),
        ('replace', 'Thay thế hợp đồng cũ'),
    ], string='Chế độ xử lý', default='add', required=True)

    th_company_sign_type = fields.Selection([
        ('signed', 'Bản có chữ ký số'),
        ('raw', 'Bản chưa có ký số'),
    ], string='Phân loại chữ ký số', default='signed', required=True)

    th_contract_type_ids = fields.Many2many(
        'th.collaborator.contract.type', 'th_collaborator_upload_wizard_contract_type_rel',
        'th_wizard_id', 'th_contract_type_id', string='Loại hợp đồng')

    th_batch_date = fields.Date(
        string='Ngày đẩy hợp đồng', default=fields.Date.context_today)
    date_start = fields.Date(
        string='Ngày bắt đầu', default=fields.Date.context_today)
    date_end = fields.Date(
        string='Ngày kết thúc')

    th_attachment_ids = fields.Many2many(
        'ir.attachment', 'th_collaborator_upload_wizard_attachment_rel',
        'th_wizard_id', 'th_attachment_id', string='Các file hợp đồng')

    th_result_note = fields.Text(string='Kết quả xử lý')
    th_is_done = fields.Boolean(string='Đã xử lý', default=False)

    def _validate_target_contract_editable(self, contract, file_name, code, mode_label):
        """Kiểm tra trạng thái hợp đồng có hợp lệ để bổ sung hoặc thay thế tệp hay không."""
        if contract.state in ('close', 'cancel') or contract.th_is_readonly:
            return _('%s: Hợp đồng "%s" (Mã: %s) đã ở trạng thái Hoàn tất hoặc Đã hủy, không thể %s tệp.') % (
                file_name, contract.name, code, mode_label
            )
        if contract.state != 'draft':
            state_label = dict(contract._fields['state'].selection).get(contract.state, contract.state)
            return _('%s: Hợp đồng "%s" (Mã: %s) đang ở trạng thái "%s". Chỉ được %s tệp khi ở trạng thái Dự thảo.') % (
                file_name, contract.name, code, state_label, mode_label
            )
        return False

    def th_action_import_contracts(self):
        """Thực hiện xử lý nạp hàng loạt tệp hợp đồng theo chế độ bổ sung mới hoặc thay thế."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng trở lên mới có quyền nạp hợp đồng hàng loạt.'))
        if not self.th_attachment_ids:
            raise UserError(_('Vui lòng chọn ít nhất 1 file hợp đồng cần tải lên.'))
        if len(self.th_attachment_ids) > MAX_UPLOAD_WIZARD_FILES:
            raise UserError(_('Chỉ được nạp tối đa %s tệp mỗi lần.') % MAX_UPLOAD_WIZARD_FILES)

        Profile = self.env['th.collaborator.profile']
        Contract = self.env['th.collaborator.contract']

        invalid_files = []
        oversized_files = []
        for att in self.th_attachment_ids:
            raw_content = att.raw or b''
            if len(raw_content) > MAX_UPLOAD_WIZARD_FILE_BYTES:
                oversized_files.append(att.name)
            elif not Profile._is_allowed_contract_file(att.name, content=raw_content):
                invalid_files.append(att.name)
        if oversized_files:
            raise UserError(_('Các tệp sau vượt quá dung lượng tối đa 20 MB:\n%s') % '\n'.join(oversized_files))
        if invalid_files:
            raise UserError(_('Chỉ chấp nhận tệp PDF, JPG hoặc PNG hợp lệ. Các tệp sau không hợp lệ:\n%s') % '\n'.join(invalid_files))

        if self.th_mode == 'add':
            if not self.th_contract_type_ids:
                raise UserError(_('Vui lòng chọn Loại hợp đồng cho đợt hợp đồng mới.'))
            if not self.date_start:
                raise UserError(_('Vui lòng nhập Ngày bắt đầu cho đợt hợp đồng mới.'))
            if not self.date_end:
                raise UserError(_('Vui lòng nhập Ngày kết thúc cho đợt hợp đồng mới.'))
            if self.date_end < self.date_start:
                raise UserError(_('Ngày kết thúc không được nhỏ hơn ngày bắt đầu.'))

        created_contracts = self.env['th.collaborator.contract']
        updated_contracts = self.env['th.collaborator.contract']
        unmatched_errors = []
        target_doc_type = 'company_signed' if self.th_company_sign_type == 'signed' else 'company_raw'

        for att in self.th_attachment_ids:
            existing_contract, phone, code, collaborator_name, err_msg = Contract._th_match_contract_for_file(att.name)
            if err_msg:
                unmatched_errors.append(err_msg)
                continue

            profile = Profile.sudo().search([('th_phone_normalized', '=', phone)], limit=1)
            if not profile:
                unmatched_errors.append(_('%s: Không tìm thấy CTV có số điện thoại %s.') % (att.name, phone))
                continue
            try:
                profile.check_access_rights('write')
                profile.check_access_rule('write')
            except AccessError:
                unmatched_errors.append(
                    _('%s: CTV %s (SĐT: %s) thuộc phạm vi phụ trách của nhân viên khác.') % (
                        att.name, profile.name, phone
                    )
                )
                continue

            if existing_contract and existing_contract.th_collaborator_id.id != profile.id:
                unmatched_errors.append(
                    _('%s: Mã HĐ "%s" thuộc về CTV khác (%s), không khớp với CTV có SĐT %s (%s).') % (
                        att.name, code, existing_contract.th_collaborator_id.name, phone, profile.name
                    )
                )
                continue

            try:
                with self.env.cr.savepoint():
                    if self.th_mode == 'add':
                        if existing_contract:
                            state_err = self._validate_target_contract_editable(existing_contract, att.name, code, _('nạp thêm'))
                            if state_err:
                                unmatched_errors.append(state_err)
                                continue
                            existing_contract._th_attach_document_file(
                                att, document_type=target_doc_type, notes=_('Bổ sung tệp qua wizard nạp hợp đồng')
                            )
                            updated_contracts |= existing_contract
                            continue

                        if Contract.sudo().search_count([('th_code', '=', code)]):
                            unmatched_errors.append(
                                _('%s: Mã HĐ "%s" đã tồn tại trên hệ thống (thuộc phạm vi phụ trách khác).') % (att.name, code)
                            )
                            continue

                        contract_name = f"Hợp đồng {code} - {collaborator_name or profile.name}"
                        new_contract = Contract.create({
                            'name': contract_name,
                            'th_code': code,
                            'th_collaborator_id': profile.id,
                            'th_batch_date': self.th_batch_date or fields.Date.context_today(self),
                            'th_contract_type_ids': [Command.set(self.th_contract_type_ids.ids)] if self.th_contract_type_ids else False,
                            'date_start': self.date_start or fields.Date.context_today(self),
                            'date_end': self.date_end,
                            'state': 'draft',
                        })
                        new_contract._th_attach_document_file(
                            att, document_type=target_doc_type, notes=_('Nạp từ wizard tải hàng loạt')
                        )
                        created_contracts |= new_contract
                    else:
                        if not existing_contract:
                            unmatched_errors.append(
                                _('%s: Không tìm thấy hợp đồng có mã "%s" của CTV %s (SĐT: %s) để thay thế.') % (
                                    att.name, code, profile.name, phone
                                )
                            )
                            continue
                        state_err = self._validate_target_contract_editable(existing_contract, att.name, code, _('thay thế'))
                        if state_err:
                            unmatched_errors.append(state_err)
                            continue
                        existing_contract._th_replace_document_file(
                            att, document_type=target_doc_type, notes=_('Thay thế file qua nạp hàng loạt')
                        )
                        updated_contracts |= existing_contract
            except Exception as exc:
                unmatched_errors.append(f'{att.name}: {str(exc)}')

        self.th_attachment_ids.filtered(lambda a: a.res_model == self._name).unlink()

        result_lines = []
        if self.th_mode == 'add':
            if created_contracts:
                result_lines.append(_('Tạo mới thành công %s hợp đồng.') % len(created_contracts))
            if updated_contracts:
                result_lines.append(_('Bổ sung tệp thành công cho %s hợp đồng đã có.') % len(updated_contracts))
            if not created_contracts and not updated_contracts:
                result_lines.append(_('Không có hợp đồng nào được tạo mới hoặc bổ sung tệp.'))
        else:
            result_lines.append(_('Cập nhật/thay thế file thành công cho %s hợp đồng.') % len(updated_contracts))

        if unmatched_errors:
            result_lines.append(_('\nDanh sách file xử lý thất bại (%s file):') % len(unmatched_errors))
            for err in unmatched_errors:
                result_lines.append(f"  - {err}")

        self.write({
            'th_result_note': '\n'.join(result_lines),
            'th_is_done': True,
        })
        _logger.info('Upload wizard: created %s, updated %s, failed %s',
                     len(created_contracts), len(updated_contracts), len(unmatched_errors))

        return {
            'name': _('Kết quả nạp hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }
