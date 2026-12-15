# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from ..services.pdf import th_pdf_locator


class ThCollaboratorContractTemplate(models.Model):
    """Mở rộng Mẫu hợp đồng CTV để cấu hình tọa độ chữ ký dự phòng (tầng 3) cho Bên A và Bên B."""
    _inherit = 'th.collaborator.contract.template'

    th_sign_a_page = fields.Integer(
        string='Trang ký dự phòng Bên A (-1 = trang cuối)', default=-1)
    th_sign_a_rect = fields.Char(
        string='Tọa độ ký dự phòng Bên A (llx,lly,urx,ury)',
        help='Tọa độ chuẩn PDF (point, gốc dưới-trái), ví dụ: 58,132,238,197')
    th_sign_b_page = fields.Integer(
        string='Trang ký dự phòng Bên B (-1 = trang cuối)', default=-1)
    th_sign_b_rect = fields.Char(
        string='Tọa độ ký dự phòng Bên B (llx,lly,urx,ury)',
        help='Tọa độ chuẩn PDF (point, gốc dưới-trái), ví dụ: 336,132,516,197')

    @api.constrains('th_sign_a_rect', 'th_sign_b_rect')
    def _check_template_sign_rects(self):
        """Kiểm tra định dạng tọa độ dự phòng trên mẫu hợp đồng theo chuẩn PDF llx,lly,urx,ury."""
        for rec in self:
            for fname in ('th_sign_a_rect', 'th_sign_b_rect'):
                val = (rec[fname] or '').strip()
                if val and not th_pdf_locator._parse_rect_string(val):
                    raise ValidationError(_('Tọa độ dự phòng phải đúng định dạng 4 số thực "llx,lly,urx,ury" với urx > llx và ury > lly.'))
