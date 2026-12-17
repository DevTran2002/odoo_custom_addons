# -*- coding: utf-8 -*-
from odoo import fields, models


class ThCollaboratorPartnerType(models.Model):
    """Cấu hình loại cá nhân hợp tác và danh mục hồ sơ bắt buộc để đạt Level 2."""
    _name = 'th.collaborator.partner.type'
    _description = 'Loại cá nhân hợp tác'
    _order = 'sequence, id'

    name = fields.Char(string='Tên loại đối tượng', required=True, translate=True)
    th_code = fields.Char(string='Mã loại', required=True, copy=False, index=True)
    sequence = fields.Integer(string='Thứ tự', default=10)
    active = fields.Boolean(string='Đang sử dụng', default=True)

    th_require_cccd_images = fields.Boolean(
        string='Bắt buộc ảnh CCCD (2 mặt)', default=True,
        help='Yêu cầu phải có đầy đủ ảnh mặt trước và mặt sau CCCD.')
    th_require_cv = fields.Boolean(
        string='Bắt buộc Sơ yếu lý lịch', default=True,
        help='Yêu cầu đính kèm tệp Sơ yếu lý lịch.')
    th_require_degree_doc = fields.Boolean(
        string='Bắt buộc Bằng cấp/Chứng chỉ chuyên môn', default=True,
        help='Yêu cầu đính kèm Bằng cấp hoặc Chứng chỉ chuyên môn.')
    th_require_pedagogy_cert = fields.Boolean(
        string='Bắt buộc Chứng chỉ nghiệp vụ sư phạm', default=False,
        help='Yêu cầu đính kèm Chứng chỉ nghiệp vụ sư phạm (thường áp dụng cho Giảng viên).')
    th_require_other_degree_doc = fields.Boolean(
        string='Bắt buộc Bằng cấp khác', default=False,
        help='Yêu cầu đính kèm thêm các bằng cấp/chứng chỉ bổ sung khác.')
    th_note = fields.Text(string='Ghi chú')

    _sql_constraints = [
        ('th_code_uniq', 'unique(th_code)', 'Mã loại cá nhân hợp tác đã tồn tại.'),
    ]
