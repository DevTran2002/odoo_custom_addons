# -*- coding: utf-8 -*-
from odoo import fields, models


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
