# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class ThCollaboratorContractPreviewWizard(models.TransientModel):
    _name = 'th.collaborator.contract.preview.wizard'
    _description = 'Xem trước hợp đồng trực tiếp trên hệ thống'

    th_contract_id = fields.Many2one(
        'th.collaborator.contract',
        string='Hợp đồng',
        required=True,
        readonly=True,
        ondelete='cascade',
    )
    th_pdf_file = fields.Binary(
        string='Tệp PDF xem trước',
        readonly=True,
    )
    th_pdf_filename = fields.Char(
        string='Tên tệp PDF',
        readonly=True,
    )
    th_preview_url = fields.Char(
        string='Đường dẫn xem trước',
        readonly=True,
    )

    def action_open_in_new_tab(self):
        """Mở toàn màn hình xem trước PDF trên tab mới của trình duyệt."""
        self.ensure_one()
        if not self.th_preview_url:
            raise UserError(_('Không tìm thấy đường dẫn xem trước của hợp đồng.'))
        return {
            'type': 'ir.actions.act_url',
            'url': self.th_preview_url,
            'target': 'new',
        }

    def action_generate_contract_pdf(self):
        """Chốt và kết xuất tệp PDF chính thức gắn vào hồ sơ hợp đồng."""
        self.ensure_one()
        if not self.th_contract_id:
            raise UserError(_('Không tìm thấy bản ghi hợp đồng để kết xuất.'))
        return self.th_contract_id.action_generate_contract_pdf()
