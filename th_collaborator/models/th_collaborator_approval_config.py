# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError


class ThCollaboratorApprovalConfig(models.Model):
    """Cấu hình ma trận người phê duyệt hợp đồng CTV linh hoạt theo phòng ban và mẫu hợp đồng."""
    _name = 'th.collaborator.approval.config'
    _description = 'Cấu hình phê duyệt hợp đồng theo phòng ban'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'th_department_id, id desc'

    name = fields.Char(
        string='Tên cấu hình',
        compute='_compute_name',
        store=True,
        tracking=True
    )
    th_department_id = fields.Many2one(
        'hr.department',
        string='Phòng ban',
        required=True,
        ondelete='cascade',
        tracking=True
    )
    th_template_id = fields.Many2one(
        'th.collaborator.contract.template',
        string='Mẫu hợp đồng',
        ondelete='set null',
        tracking=True,
        help='Để trống nếu áp dụng chung cho tất cả các mẫu hợp đồng của phòng ban này.'
    )
    th_approver_l1_ids = fields.Many2many(
        'res.users',
        'th_rel_approval_config_l1',
        'config_id',
        'user_id',
        string='Người duyệt Cấp 1 (Trưởng phòng)',
        tracking=True,
        help='Danh sách người dùng có quyền phê duyệt Cấp 1 cho phòng ban này.'
    )
    th_approver_l2_ids = fields.Many2many(
        'res.users',
        'th_rel_approval_config_l2',
        'config_id',
        'user_id',
        string='Người duyệt Cấp 2 (Khối BOF)',
        tracking=True,
        help='Danh sách người dùng thuộc khối BOF / Pháp chế có quyền phê duyệt Cấp 2.'
    )
    th_approver_l3_ids = fields.Many2many(
        'res.users',
        'th_rel_approval_config_l3',
        'config_id',
        'user_id',
        string='Người duyệt Cấp 3 (Ban Giám đốc)',
        tracking=True,
        help='Danh sách người dùng thuộc Ban Giám đốc có quyền phê duyệt Cấp 3.'
    )
    active = fields.Boolean(
        string='Hiệu lực',
        default=True,
        tracking=True
    )
    th_note = fields.Text(
        string='Ghi chú'
    )

    @api.depends('th_department_id', 'th_department_id.name', 'th_template_id', 'th_template_id.name')
    def _compute_name(self):
        """Tự động sinh tên cấu hình theo phòng ban và mẫu hợp đồng."""
        for record in self:
            dept_name = record.th_department_id.name or 'Chưa chọn phòng ban'
            template_name = record.th_template_id.name or 'Tất cả mẫu hợp đồng'
            record.name = f"Ma trận duyệt - {dept_name} - {template_name}"

    @api.constrains('th_department_id', 'th_template_id', 'active')
    def _check_unique_config(self):
        """Kiểm tra không trùng lặp cấu hình phòng ban và mẫu hợp đồng đang hiệu lực."""
        for record in self:
            if not record.active:
                continue
            domain = [
                ('id', '!=', record.id),
                ('th_department_id', '=', record.th_department_id.id),
                ('th_template_id', '=', record.th_template_id.id),
                ('active', '=', True),
            ]
            if self.search_count(domain):
                template_name = record.th_template_id.name or _('Tất cả mẫu')
                raise ValidationError(
                    _("Đã tồn tại cấu hình phê duyệt cho phòng ban '%s' và mẫu '%s'. Vui lòng kiểm tra lại.")
                    % (record.th_department_id.name, template_name)
                )

    @api.model
    def _th_get_approval_matrix(self, department_id, template_id=None):
        """Tìm cấu hình ma trận phê duyệt phù hợp nhất theo phòng ban và mẫu hợp đồng."""
        if not department_id:
            return self.browse()

        if template_id:
            config = self.search([
                ('th_department_id', '=', department_id),
                ('th_template_id', '=', template_id),
                ('active', '=', True),
            ], limit=1)
            if config:
                return config

        return self.search([
            ('th_department_id', '=', department_id),
            ('th_template_id', '=', False),
            ('active', '=', True),
        ], limit=1)
