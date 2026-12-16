# -*- coding: utf-8 -*-
from odoo import _, api, fields, models


class ThSmartcaPreviewWizard(models.TransientModel):
    """Mở rộng cửa sổ xem trước hợp đồng để hiển thị trực tiếp tệp PDF đã ký số đồng bộ với nội dung bên trong."""
    _inherit = 'th.collaborator.contract.preview.wizard'

    th_preview_pdf = fields.Binary(string='Tệp PDF xem trước', readonly=True)
    th_preview_pdf_name = fields.Char(string='Tên tệp PDF xem trước', readonly=True)

    @api.model
    def _th_open_pdf_preview(self, title, pdf_datas, filename, preview_url, draft_id=False, contract_id=False):
        """Khởi tạo wizard và trả về hành động mở cửa sổ xem trước tệp PDF (dùng chung cho phiếu soạn và hợp đồng)."""
        wizard = self.create({
            'th_draft_id': draft_id,
            'th_contract_id': contract_id,
            'th_title': title,
            'th_preview_pdf': pdf_datas,
            'th_preview_pdf_name': filename,
            'th_preview_url': preview_url,
        })
        return {
            'name': _('Xem trước hợp đồng - %s') % title,
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.preview.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
            'context': {'dialog_size': 'extra-large'},
        }
