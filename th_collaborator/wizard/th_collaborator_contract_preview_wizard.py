# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class ThCollaboratorContractPreviewWizard(models.TransientModel):
    _name = 'th.collaborator.contract.preview.wizard'
    _description = 'Xem trước hợp đồng trực quan dạng A4'

    th_contract_id = fields.Many2one(
        'th.collaborator.contract',
        string='Hợp đồng',
        readonly=True,
        ondelete='cascade',
    )
    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft',
        string='Phiếu soạn hợp đồng',
        readonly=True,
        ondelete='cascade',
    )
    th_title = fields.Char(
        string='Tiêu đề văn bản',
        readonly=True,
    )
    th_preview_html = fields.Html(
        string='Nội dung văn bản xem trước',
        readonly=True,
        sanitize=False,
    )
    th_preview_url = fields.Char(
        string='Đường dẫn xem toàn màn hình',
        readonly=True,
    )

    @api.model
    def _wrap_in_a4_paper(self, body_html, title=''):
        """Đóng gói nội dung văn bản HTML vào khung giao diện mô phỏng tờ giấy in A4 chuẩn Nghị định 30."""
        content = body_html or '<div class="text-center text-muted p-5">Chưa có nội dung văn bản hợp đồng.</div>'
        return f"""
        <div class="th_contract_preview_wrapper">
            <div class="th_contract_preview_sheet">
                {content}
            </div>
        </div>
        """

    def action_open_in_new_tab(self):
        """Mở toàn màn hình văn bản trên tab mới của trình duyệt mà không tải tệp về máy."""
        self.ensure_one()
        if not self.th_preview_url:
            raise UserError(_('Không tìm thấy đường dẫn xem trước của hợp đồng.'))
        return {
            'type': 'ir.actions.act_url',
            'url': self.th_preview_url,
            'target': 'new',
        }
