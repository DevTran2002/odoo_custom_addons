# -*- coding: utf-8 -*-
from random import randint

from odoo import fields, models


class ThCollaboratorContractType(models.Model):
    """Quản lý danh mục loại hợp đồng áp dụng cho Cộng tác viên."""
    _name = 'th.collaborator.contract.type'
    _description = 'Loại hợp đồng CTV'
    _order = 'sequence, name'

    def _th_default_color(self):
        """Gán màu ngẫu nhiên để các nhãn phân loại dễ phân biệt trên giao diện."""
        return randint(1, 11)

    name = fields.Char(string='Tên loại hợp đồng', required=True, translate=True)
    sequence = fields.Integer(string='Thứ tự', default=10)
    th_color = fields.Integer(string='Màu', default=lambda self: self._th_default_color())
    active = fields.Boolean(string='Đang sử dụng', default=True)
    th_template_ids = fields.One2many(
        'th.collaborator.contract.template',
        'th_contract_type_id',
        string='Danh sách mẫu hợp đồng'
    )
    th_l2_required_field_ids = fields.Many2many(
        'ir.model.fields',
        'th_contract_type_l2_field_rel',
        'th_contract_type_id',
        'th_field_id',
        string='Trường bắt buộc Level 2',
        domain="[('model', '=', 'th.collaborator.profile'), ('store', '=', True), ('name', 'not in', ('id', 'create_uid', 'create_date', 'write_uid', 'write_date', '__last_update', 'message_main_attachment_id', 'th_profile_level', 'th_contract_type_ids'))]",
        help='Các trường hồ sơ/chứng từ bắt buộc phải có để đạt Level 2 đối với loại hợp đồng này.'
    )

    _sql_constraints = [
        ('th_name_uniq', 'unique(name)', 'Loại hợp đồng đã tồn tại.'),
    ]

    def _register_hook(self):
        """Dọn dẹp menu và action mồ côi còn sót lại từ model cũ th.collaborator.partner.type."""
        res = super()._register_hook()
        orphan_actions = self.env['ir.actions.act_window'].sudo().search([
            ('res_model', '=', 'th.collaborator.partner.type'),
        ])
        if orphan_actions:
            action_refs = [f'ir.actions.act_window,{act.id}' for act in orphan_actions]
            orphan_menus = self.env['ir.ui.menu'].sudo().search([('action', 'in', action_refs)])
            if orphan_menus:
                orphan_menus.unlink()
            orphan_actions.unlink()
        return res
