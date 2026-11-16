# -*- coding: utf-8 -*-
from odoo import models, fields


class HrDepartment(models.Model):
    """Mở rộng phòng ban để quản lý danh sách người phê duyệt hợp đồng cấp 1."""
    _inherit = 'hr.department'

    th_manager_user_ids = fields.Many2many(
        'res.users',
        'th_rel_department_manager_users',
        'department_id',
        'user_id',
        string='Người phụ trách duyệt Cấp 1',
        help='Danh sách người dùng đứng đầu phòng ban có thẩm quyền phê duyệt hợp đồng CTV Cấp 1.'
    )
