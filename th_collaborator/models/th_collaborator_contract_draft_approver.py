# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import AccessError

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

    @api.model_create_multi
    def create(self, vals_list):
        """Chặn người dùng tự tạo bản ghi người duyệt qua RPC; chỉ luồng nghiệp vụ server mới được tạo bằng sudo."""
        if not self.env.su:
            raise AccessError(_('Không được phép tạo trực tiếp danh sách người phê duyệt.'))
        return super().create(vals_list)

    def write(self, vals):
        """Chặn người dùng tự sửa bản ghi người duyệt qua RPC; chỉ luồng nghiệp vụ server mới được cập nhật bằng sudo."""
        if not self.env.su:
            raise AccessError(_('Không được phép chỉnh sửa trực tiếp bản ghi người phê duyệt.'))
        return super().write(vals)

    def unlink(self):
        """Chặn người dùng tự xóa bản ghi người duyệt qua RPC; chỉ luồng nghiệp vụ server mới được xóa bằng sudo."""
        if not self.env.su:
            raise AccessError(_('Không được phép xóa trực tiếp bản ghi người phê duyệt.'))
        return super().unlink()
