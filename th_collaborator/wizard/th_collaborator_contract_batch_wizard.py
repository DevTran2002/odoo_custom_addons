# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command

MAX_BATCH_UPLOAD_FILES = 50
MAX_BATCH_FILE_BYTES = 20 * 1024 * 1024


class ThCollaboratorContractBatchWizard(models.TransientModel):
    """Wizard hỗ trợ tải về hoặc nạp tệp lên hàng loạt cho các hợp đồng đã chọn."""
    _name = 'th.collaborator.contract.batch.wizard'
    _description = 'Thao tác hợp đồng hàng loạt'

    th_contract_type = fields.Selection([
        ('company', 'Hợp đồng công ty cung cấp'),
        ('self', 'Hợp đồng CTV nộp'),
        ('final', 'Hợp đồng hoàn tất đủ 2 chữ ký'),
    ], string='Phân loại hợp đồng', default='company', required=True)

    th_company_sign_type = fields.Selection([
        ('signed', 'Bản có chữ ký số'),
        ('raw', 'Bản chưa có ký số'),
    ], string='Phân loại chữ ký số', default='signed', required=True)

    th_action_type = fields.Selection([
        ('download', 'Tải về hàng loạt (ZIP)'),
        ('upload', 'Nạp tệp lên hàng loạt'),
        ('replace', 'Thay thế tệp hàng loạt'),
    ], string='Thao tác thực hiện', default='download', required=True)

    th_contract_ids = fields.Many2many(
        'th.collaborator.contract',
        'th_collaborator_contract_batch_wizard_contract_rel',
        'th_wizard_id', 'th_contract_id',
        string='Hợp đồng đã chọn')

    th_total_selected = fields.Integer(
        string='Số HĐ đã chọn', compute='_compute_contract_counts')
    th_total_has_file = fields.Integer(
        string='Số HĐ đã có tệp', compute='_compute_contract_counts')

    th_attachment_ids = fields.Many2many(
        'ir.attachment',
        'th_collaborator_contract_batch_wizard_attachment_rel',
        'th_wizard_id', 'th_attachment_id',
        string='Các tệp tải lên')

    th_result_note = fields.Text(string='Kết quả xử lý')
    th_is_done = fields.Boolean(string='Đã xử lý xong', default=False)

    @api.model
    def default_get(self, fields_list):
        """Khởi tạo danh sách hợp đồng mục tiêu từ các bản ghi được chọn."""
        res = super().default_get(fields_list)
        active_model = self.env.context.get('active_model')
        active_ids = self.env.context.get('active_ids')
        if active_model == 'th.collaborator.contract' and active_ids:
            res['th_contract_ids'] = [Command.set(active_ids)]
        return res

    def _contract_has_target_file(self, contract):
        """Kiểm tra hợp đồng đã có tệp đúng phân loại đang chọn trên wizard hay chưa."""
        if self.th_contract_type == 'company':
            if self.th_company_sign_type == 'signed':
                return bool(
                    contract.th_document_ids.filtered(lambda d: d.th_document_type == 'company_signed')
                    or contract.th_company_attachment_ids
                )
            return bool(contract.th_document_ids.filtered(lambda d: d.th_document_type == 'company_raw'))
        if self.th_contract_type == 'self':
            return bool(
                contract.th_self_attachment_ids
                or contract.th_document_ids.filtered(lambda d: d.th_document_type in ('ctv_signed', 'ctv_digital_signed'))
            )
        return bool(
            contract.th_final_attachment_id
            or contract.th_document_ids.filtered(lambda d: d.th_document_type == 'final_signed')
        )

    @api.depends('th_contract_ids', 'th_contract_type', 'th_action_type', 'th_company_sign_type')
    def _compute_contract_counts(self):
        """Tính toán tổng số hợp đồng đã chọn và số lượng hợp đồng đã có file sẵn sàng thao tác."""
        for rec in self:
            rec.th_total_selected = len(rec.th_contract_ids)
            rec.th_total_has_file = sum(1 for c in rec.th_contract_ids if rec._contract_has_target_file(c))

    def action_clear_contracts(self):
        """Xóa toàn bộ hợp đồng khỏi danh sách đang chọn trong wizard."""
        self.ensure_one()
        self.write({'th_contract_ids': [Command.clear()]})
        return {
            'name': _('Thao tác hợp đồng hàng loạt'),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def th_action_download_zip(self):
        """Khởi tạo đường dẫn tải xuống gói tệp ZIP chứa toàn bộ tài liệu của các hợp đồng đã chọn."""
        self.ensure_one()
        if not self.th_contract_ids:
            raise UserError(_('Vui lòng chọn ít nhất 1 hợp đồng.'))

        has_file = any(self._contract_has_target_file(c) for c in self.th_contract_ids)
        if not has_file:
            label = dict(self._fields['th_contract_type'].selection).get(self.th_contract_type)
            raise UserError(_('Không có hợp đồng nào trong các hợp đồng đã chọn có tệp đính kèm (%s) để tải về.') % label)

        contract_ids_param = ','.join(str(cid) for cid in self.th_contract_ids.ids[:100])
        url = (
            f'/th_collaborator/download_batch?contract_ids={contract_ids_param}'
            f'&contract_type={self.th_contract_type}&company_sign_type={self.th_company_sign_type}'
        )
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def _build_candidate_lookup(self):
        """Tạo từ điển tra cứu O(1) theo cặp (mã HĐ chuẩn hóa, SĐT chuẩn hóa) cho các hợp đồng đã chọn."""
        Profile = self.env['th.collaborator.profile']
        lookup = {}
        for contract in self.th_contract_ids:
            c_code = (contract.th_code or '').strip().lower()
            c_phone = contract.th_collaborator_id.th_phone_normalized or Profile._normalize_phone(contract.th_phone or '')
            if c_code and c_phone:
                lookup[(c_code, c_phone)] = contract
        return lookup

    def _resolve_target_doc_type(self):
        """Xác định loại tài liệu th_document_type tương ứng với lựa chọn trên wizard."""
        if self.th_contract_type == 'company':
            return 'company_signed' if self.th_company_sign_type == 'signed' else 'company_raw'
        if self.th_contract_type == 'self':
            return 'ctv_digital_signed'
        return 'final_signed'

    def _replace_non_company_document(self, contract, att, doc_type):
        """Thay thế tệp CTV nộp hoặc tệp hoàn tất trên hợp đồng và dọn tệp cũ không còn dùng."""
        DocModel = self.env['th.collaborator.contract.document'].sudo()
        now = fields.Datetime.now()

        if doc_type == 'final_signed':
            old_final = contract.th_final_attachment_id
            existing_docs = contract.th_document_ids.filtered(lambda d: d.th_document_type == 'final_signed')
            if not existing_docs and not old_final:
                return _('Hợp đồng "%s" chưa có bản HĐ đủ 2 chữ ký để thay thế.') % contract.name
            att.write({'res_model': contract._name, 'res_id': contract.id})
            contract.write({'th_final_attachment_id': att.id})
            if existing_docs:
                target_doc = existing_docs.sorted(key=lambda d: (d.th_upload_date or now, d.id), reverse=True)[0]
                old_att = target_doc.th_attachment_id
                target_doc.sudo().write({
                    'name': att.name,
                    'th_file': att.datas,
                    'th_file_name': att.name,
                    'th_attachment_id': att.id,
                    'th_upload_date': now,
                    'th_user_id': self.env.user.id,
                    'th_notes': _('Thay thế bản HĐ đủ 2 chữ ký qua thao tác hàng loạt'),
                })
                if old_att and old_att.id != att.id and not contract.th_document_ids.filtered(
                    lambda d: d.id != target_doc.id and d.th_attachment_id.id == old_att.id
                ):
                    old_att.sudo().unlink()
            else:
                DocModel.create({
                    'name': att.name,
                    'th_contract_id': contract.id,
                    'th_document_type': 'final_signed',
                    'th_file': att.datas,
                    'th_file_name': att.name,
                    'th_attachment_id': att.id,
                    'th_uploaded_by': 'company',
                    'th_upload_date': now,
                    'th_user_id': self.env.user.id,
                    'th_notes': _('Thay thế bản HĐ đủ 2 chữ ký qua thao tác hàng loạt'),
                })
                if old_final and old_final.id != att.id and not contract.th_document_ids.filtered(
                    lambda d: d.th_attachment_id.id == old_final.id
                ):
                    old_final.sudo().unlink()
            contract.message_post(body=_('Đã thay thế bản HĐ đủ 2 chữ ký [%s] qua thao tác hàng loạt.') % att.name)
            return False

        self_docs = contract.th_document_ids.filtered(lambda d: d.th_document_type in ('ctv_signed', 'ctv_digital_signed'))
        if not self_docs and not contract.th_self_attachment_ids:
            return _('Hợp đồng "%s" chưa có tệp CTV nộp để thay thế.') % contract.name
        att.write({'res_model': contract._name, 'res_id': contract.id})
        old_same = contract.th_self_attachment_ids.filtered(lambda a: a.name == att.name)
        cmds = [Command.link(att.id)] + [Command.unlink(a.id) for a in old_same if a.id != att.id]
        contract.write({'th_self_attachment_ids': cmds})
        contract.sudo().write({'th_last_upload_date': now})
        same_doc = self_docs.filtered(lambda d: d.name == att.name or d.th_file_name == att.name)[:1]
        if same_doc:
            old_att = same_doc.th_attachment_id
            same_doc.sudo().write({
                'name': att.name,
                'th_file': att.datas,
                'th_file_name': att.name,
                'th_attachment_id': att.id,
                'th_upload_date': now,
                'th_notes': _('Thay thế bản CTV nộp qua thao tác hàng loạt'),
            })
            if old_att and old_att.id != att.id and not contract.th_document_ids.filtered(
                lambda d: d.id != same_doc.id and d.th_attachment_id.id == old_att.id
            ):
                old_att.sudo().unlink()
        else:
            DocModel.create({
                'name': att.name,
                'th_contract_id': contract.id,
                'th_document_type': doc_type,
                'th_file': att.datas,
                'th_file_name': att.name,
                'th_attachment_id': att.id,
                'th_uploaded_by': 'ctv',
                'th_upload_date': now,
                'th_user_id': self.env.user.id,
                'th_notes': _('Thay thế bản CTV nộp qua thao tác hàng loạt'),
            })
        contract.message_post(body=_('Đã thay thế bản CTV nộp [%s] qua thao tác hàng loạt.') % att.name)
        return False

    def th_action_upload_files(self):
        """Thực hiện gắn hoặc thay thế hàng loạt tệp tải lên vào đúng các hợp đồng đã chọn."""
        self.ensure_one()
        if not self.th_attachment_ids:
            raise UserError(_('Vui lòng chọn ít nhất 1 tệp hợp đồng cần nạp lên.'))
        if len(self.th_attachment_ids) > MAX_BATCH_UPLOAD_FILES:
            raise UserError(_('Chỉ được xử lý tối đa %s tệp mỗi lần.') % MAX_BATCH_UPLOAD_FILES)
        if not self.th_contract_ids:
            raise UserError(_('Không có hợp đồng mục tiêu nào được chọn.'))
        if self.th_action_type not in ('upload', 'replace'):
            raise UserError(_('Thao tác không hợp lệ.'))

        self.th_contract_ids.check_access_rights('write')
        self.th_contract_ids.check_access_rule('write')

        Profile = self.env['th.collaborator.profile']
        Contract = self.env['th.collaborator.contract']
        invalid_files = []
        oversized_files = []
        for att in self.th_attachment_ids:
            raw_content = att.raw or b''
            if len(raw_content) > MAX_BATCH_FILE_BYTES:
                oversized_files.append(att.name)
            elif not Profile._is_allowed_contract_file(att.name, content=raw_content):
                invalid_files.append(att.name)
        if oversized_files:
            raise UserError(_('Các tệp sau vượt quá dung lượng tối đa 20 MB:\n%s') % '\n'.join(oversized_files))
        if invalid_files:
            raise UserError(_('Chỉ chấp nhận tệp PDF, JPG hoặc PNG hợp lệ. Các tệp sau không hợp lệ:\n%s') % '\n'.join(invalid_files))

        lookup = self._build_candidate_lookup()
        doc_type = self._resolve_target_doc_type()
        updated_contracts = self.env['th.collaborator.contract']
        unmatched_errors = []

        for att in self.th_attachment_ids:
            phone, code, _collab = Contract._th_extract_file_info(att.name)
            if not phone or not code:
                unmatched_errors.append(_('%s: Tên tệp thiếu Mã HĐ hoặc SĐT hợp lệ theo quy chuẩn [Mã HĐ]-[SĐT]-[Tên CTV].') % att.name)
                continue

            contract = lookup.get((code.strip().lower(), phone))
            if not contract:
                unmatched_errors.append(_('%s: Không tìm thấy hợp đồng nào khớp cả Mã HĐ "%s" và SĐT "%s" trong danh sách đã chọn.') % (att.name, code, phone))
                continue

            if contract.th_is_readonly or contract.state in ('close', 'cancel'):
                unmatched_errors.append(_('%s: Hợp đồng "%s" đã Hoàn tất hoặc Đã hủy, không thể thao tác tệp.') % (att.name, contract.name))
                continue

            if self.th_contract_type == 'company' and contract.state not in ('draft', 'legal_review'):
                state_label = dict(contract._fields['state'].selection).get(contract.state, contract.state)
                unmatched_errors.append(_('%s: Hợp đồng "%s" đang ở trạng thái "%s". Chỉ được thao tác tệp công ty khi ở Dự thảo hoặc Chờ pháp chế duyệt.') % (
                    att.name, contract.name, state_label
                ))
                continue

            if self.th_action_type == 'upload':
                contract._th_attach_document_file(att, document_type=doc_type, notes=_('Nạp tệp qua thao tác hàng loạt'))
                updated_contracts |= contract
            elif self.th_contract_type == 'company':
                if not contract._has_company_contract_file():
                    unmatched_errors.append(_('%s: Hợp đồng "%s" chưa có tệp công ty để thay thế.') % (att.name, contract.name))
                    continue
                contract._th_replace_document_file(att, document_type=doc_type, notes=_('Thay thế tệp qua thao tác hàng loạt'))
                updated_contracts |= contract
            else:
                err = self._replace_non_company_document(contract, att, doc_type)
                if err:
                    unmatched_errors.append(f'{att.name}: {err}')
                else:
                    updated_contracts |= contract

        self.th_attachment_ids.filtered(lambda a: a.res_model == self._name).unlink()

        action_verb = _('Thay thế') if self.th_action_type == 'replace' else _('Nạp')
        result_lines = [_('%s tệp thành công cho %s hợp đồng.') % (action_verb, len(updated_contracts))]
        if unmatched_errors:
            result_lines.append(_('\nDanh sách tệp xử lý thất bại (%s tệp):') % len(unmatched_errors))
            for err in unmatched_errors:
                result_lines.append(f'  - {err}')

        self.write({
            'th_result_note': '\n'.join(result_lines),
            'th_is_done': True,
        })
        return {
            'name': _('Kết quả thao tác hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }
