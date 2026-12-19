# -*- coding: utf-8 -*-
from odoo import api, fields, models


class ThCollaboratorDepartment(models.Model):
    """Quản lý phòng ban, danh sách nhân sự thuộc phòng ban và ma trận người phê duyệt 3 cấp."""
    _name = 'th.collaborator.department'
    _description = 'Cấu hình phòng ban & phê duyệt'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'name, id'

    name = fields.Char(
        string='Tên phòng ban',
        required=True,
        tracking=True,
    )
    th_code = fields.Char(
        string='Mã phòng ban',
        tracking=True,
    )
    active = fields.Boolean(
        string='Hiệu lực',
        default=True,
        tracking=True,
    )
    th_member_ids = fields.Many2many(
        'res.users',
        'th_rel_collab_dept_member',
        'department_id',
        'user_id',
        string='Nhân sự phòng ban',
        domain="[('share', '=', False)]",
        tracking=True,
        help='Danh sách nhân sự thuộc phòng ban này (có thể gắn nhiều phòng ban cho một nhân sự).',
    )
    th_member_count = fields.Integer(
        string='Số nhân sự',
        compute='_compute_th_member_count',
    )
    th_approver_l1_ids = fields.Many2many(
        'res.users',
        'th_rel_collab_dept_approver_l1',
        'department_id',
        'user_id',
        string='Người duyệt Cấp 1 (Trưởng phòng)',
        domain="[('share', '=', False)]",
        tracking=True,
        help='Danh sách người dùng có quyền phê duyệt Cấp 1 cho phòng ban này.',
    )
    th_approver_l2_ids = fields.Many2many(
        'res.users',
        'th_rel_collab_dept_approver_l2',
        'department_id',
        'user_id',
        string='Người duyệt Cấp 2 (Khối BOF)',
        domain="[('share', '=', False)]",
        tracking=True,
        help='Danh sách người dùng thuộc khối BOF / Pháp chế có quyền phê duyệt Cấp 2.',
    )
    th_approver_l3_ids = fields.Many2many(
        'res.users',
        'th_rel_collab_dept_approver_l3',
        'department_id',
        'user_id',
        string='Người duyệt Cấp 3 (Ban Giám đốc)',
        domain="[('share', '=', False)]",
        tracking=True,
        help='Danh sách người dùng thuộc Ban Giám đốc có quyền phê duyệt Cấp 3.',
    )
    th_note = fields.Text(
        string='Ghi chú',
    )

    _sql_constraints = [
        ('name_uniq', 'unique(name)', 'Tên phòng ban đã tồn tại trong hệ thống.'),
    ]

    @api.depends('th_member_ids')
    def _compute_th_member_count(self):
        """Đếm số lượng nhân sự đang thuộc phòng ban."""
        for record in self:
            record.th_member_count = len(record.th_member_ids)
