# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class ThCollaboratorContractDocument(models.Model):
    """Quản lý các tệp tài liệu hợp đồng CTV theo từng giai đoạn ký."""
    _name = 'th.collaborator.contract.document'
    _description = 'Tệp tài liệu hợp đồng CTV'
    _order = 'th_upload_date desc, id desc'

    name = fields.Char(string='Tên tệp', required=True)
    th_contract_id = fields.Many2one(
        'th.collaborator.contract', string='Hợp đồng',
        ondelete='cascade', index=True, required=True)

    th_document_type = fields.Selection([
        ('company_raw', 'Bản công ty chưa ký'),
        ('company_signed', 'Bản công ty đã ký số'),
        ('ctv_signed', 'Bản CTV gửi (Ký ảnh / Scan)'),
        ('ctv_digital_signed', 'Bản CTV gửi (Có chữ ký số)'),
        ('final_signed', 'Bản hoàn tất đủ 2 chữ ký'),
    ], string='Phân loại bản ký', required=True, default='company_signed')

    th_file = fields.Binary(string='Tệp đính kèm', attachment=True, required=True)
    th_file_name = fields.Char(string='Tên file đính kèm')

    th_attachment_id = fields.Many2one(
        'ir.attachment', string='Tệp hệ thống (ir.attachment)', ondelete='set null', readonly=True)

    th_uploaded_by = fields.Selection([
        ('company', 'Công ty'),
        ('ctv', 'Cộng tác viên'),
    ], string='Nguồn tải lên', default='company', required=True)

    th_upload_date = fields.Datetime(
        string='Ngày tải lên', default=fields.Datetime.now, readonly=True)
    th_user_id = fields.Many2one(
        'res.users', string='Người tải lên', default=lambda self: self.env.user, readonly=True)
    th_notes = fields.Char(string='Ghi chú')

    @api.model_create_multi
    def create(self, vals_list):
        """Tạo bản ghi tài liệu hợp đồng và đồng bộ ir.attachment tương ứng (kiểm tra quyền ghi hợp đồng trước khi sudo)."""
        protected_fields = {'th_attachment_id', 'th_upload_date', 'th_user_id'}
        if not self.env.su:
            for vals in vals_list:
                if protected_fields.intersection(vals.keys()):
                    raise AccessError(_('Không được phép tự gán tệp hệ thống hoặc thông tin người/ngày tải lên.'))
        for vals in vals_list:
            if not vals.get('name') and vals.get('th_file_name'):
                vals['name'] = vals['th_file_name']
        records = super().create(vals_list)
        contracts = records.mapped('th_contract_id')
        if not self.env.su:
            contracts.check_access_rights('write')
            contracts.check_access_rule('write')
            if any(c.th_is_readonly for c in contracts):
                raise UserError(_('Hợp đồng đã Hoàn tất hoặc Đã hủy, không thể thêm tài liệu.'))
        for rec in records:
            if not rec.th_attachment_id and rec.th_file:
                att = self.env['ir.attachment'].sudo().create({
                    'name': rec.name or rec.th_file_name or 'contract_document.pdf',
                    'datas': rec.th_file,
                    'res_model': 'th.collaborator.contract',
                    'res_id': rec.th_contract_id.id,
                })
                rec.sudo().write({'th_attachment_id': att.id})
        return records

    def write(self, vals):
        """Cập nhật thông tin tài liệu và đồng bộ sang ir.attachment thuộc đúng hợp đồng."""
        protected_fields = {'th_attachment_id', 'th_upload_date', 'th_user_id'}
        if not self.env.su:
            if protected_fields.intersection(vals.keys()):
                raise AccessError(_('Không được phép tự thay đổi tệp hệ thống hoặc thông tin người/ngày tải lên.'))
            contracts = self.mapped('th_contract_id')
            contracts.check_access_rights('write')
            contracts.check_access_rule('write')
            if any(c.th_is_readonly for c in contracts):
                raise UserError(_('Hợp đồng đã Hoàn tất hoặc Đã hủy, không thể sửa tài liệu.'))
        res = super().write(vals)
        if any(f in vals for f in ('name', 'th_file', 'th_file_name')):
            for rec in self:
                att = rec.th_attachment_id
                if att and att.res_model == 'th.collaborator.contract' and att.res_id == rec.th_contract_id.id:
                    att_vals = {}
                    if 'th_file' in vals:
                        att_vals['datas'] = rec.th_file
                    if 'name' in vals or 'th_file_name' in vals:
                        att_vals['name'] = rec.name or rec.th_file_name or 'contract_document.pdf'
                    if att_vals:
                        att.sudo().write(att_vals)
                elif not att and rec.th_file and 'th_file' in vals:
                    new_att = self.env['ir.attachment'].sudo().create({
                        'name': rec.name or rec.th_file_name or 'contract_document.pdf',
                        'datas': rec.th_file,
                        'res_model': 'th.collaborator.contract',
                        'res_id': rec.th_contract_id.id,
                    })
                    rec.sudo().write({'th_attachment_id': new_att.id})
        return res

    def unlink(self):
        """Dọn dẹp ir.attachment liên kết thuộc hợp đồng sau khi kiểm tra quyền ghi và không còn tham chiếu."""
        contracts = self.mapped('th_contract_id')
        if not self.env.su:
            contracts.check_access_rights('write')
            contracts.check_access_rule('write')
            if any(c.th_is_readonly for c in contracts):
                raise UserError(_('Hợp đồng đã Hoàn tất hoặc Đã hủy, không thể xóa tài liệu.'))
        contract_ids = set(contracts.ids)
        candidate_atts = self.mapped('th_attachment_id').filtered(
            lambda a: a.res_model == 'th.collaborator.contract' and a.res_id in contract_ids
        )
        res = super().unlink()
        if candidate_atts:
            still_used_doc_ids = set(self.sudo().search([
                ('th_attachment_id', 'in', candidate_atts.ids),
            ]).mapped('th_attachment_id').ids)
            still_used_contract_ids = set()
            for contract in contracts.sudo():
                still_used_contract_ids.update(contract.th_company_attachment_ids.ids)
                still_used_contract_ids.update(contract.th_self_attachment_ids.ids)
                if contract.th_final_attachment_id:
                    still_used_contract_ids.add(contract.th_final_attachment_id.id)
            atts_to_unlink = candidate_atts.filtered(
                lambda a: a.id not in still_used_doc_ids and a.id not in still_used_contract_ids
            )
            if atts_to_unlink:
                atts_to_unlink.sudo().unlink()
        return res
