# -*- coding: utf-8 -*-
from odoo import models, fields, api


class ThCollaboratorContractApprover(models.Model):
    """Chi tiết từng người phê duyệt và trạng thái phê duyệt tuần tự của hợp đồng CTV (học theo th_custom_approvals)."""
    _name = 'th.collaborator.contract.approver'
    _description = 'Người phê duyệt hợp đồng CTV'
    _order = 'th_sequence, id'

    th_contract_id = fields.Many2one(
        'th.collaborator.contract',
        string='Hợp đồng',
        required=True,
        ondelete='cascade',
        index=True
    )
    th_sequence = fields.Integer(
        string='Thứ tự',
        default=10
    )
    th_user_id = fields.Many2one(
        'res.users',
        string='Người phê duyệt',
        required=True,
        index=True
    )
    th_required = fields.Boolean(
        string='Bắt buộc',
        default=True,
        help='Bắt buộc người này phải phê duyệt trước khi hoàn tất phê duyệt hợp đồng.'
    )
    th_status = fields.Selection([
        ('new', 'Mới'),
        ('waiting', 'Chờ'),
        ('pending', 'Chờ phê duyệt'),
        ('approved', 'Đã duyệt'),
        ('refused', 'Từ chối'),
        ('cancel', 'Hủy'),
    ], string='Trạng thái', default='new', required=True, index=True)
    th_approved_date = fields.Datetime(
        string='Ngày phê duyệt'
    )
    th_note = fields.Text(
        string='Ý kiến / Lý do'
    )

    def action_approve(self):
        """Xác nhận phê duyệt từ dòng người duyệt."""
        self.ensure_one()
        self.th_contract_id.action_approve(self)

    def action_refuse(self):
        """Từ chối phê duyệt từ dòng người duyệt."""
        self.ensure_one()
        self.th_contract_id.action_open_reject_wizard()
