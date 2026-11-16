# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError

class ThCollaboratorContractDraftApprover(models.Model):
    """Lưu vết các bước phê duyệt nội bộ 3 cấp của phiếu soạn hợp đồng CTV."""
    _name = 'th.collaborator.contract.draft.approver'
    _description = 'Người phê duyệt phiếu soạn hợp đồng CTV'
    _order = 'th_sequence, id'

    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft', string='Phiếu soạn hợp đồng',
        required=True, ondelete='cascade', index=True)
    th_sequence = fields.Integer(string='Thứ tự', default=10)
    th_user_id = fields.Many2one(
        'res.users', string='Người phê duyệt', required=True, index=True)
    th_required = fields.Boolean(string='Bắt buộc', default=True)
    th_status = fields.Selection([
        ('new', 'Mới'),
        ('waiting', 'Chờ'),
        ('pending', 'Chờ phê duyệt'),
        ('approved', 'Đã duyệt'),
        ('refused', 'Từ chối'),
        ('cancel', 'Hủy'),
    ], string='Trạng thái', default='new', readonly=True)
    th_approved_date = fields.Datetime(string='Ngày duyệt', readonly=True)
    th_note = fields.Text(string='Ý kiến / Lý do')

    def action_approve(self):
        """Phê duyệt dòng hiện tại và ủy quyền chuyển bước tiếp theo cho draft."""
        for record in self:
            if record.th_user_id != self.env.user and not self.env.is_superuser():
                raise UserError(_('Bạn không có quyền phê duyệt thay cho người dùng khác.'))
            record.th_draft_id.action_approve(approver=record)

    def action_refuse(self):
        """Mở wizard từ chối phê duyệt cho dòng hiện tại."""
        self.ensure_one()
        return {
            'name': _('Từ chối phê duyệt phiếu soạn hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_draft_id': self.th_draft_id.id,
                'default_th_approver_id': self.id,
            }
        }
