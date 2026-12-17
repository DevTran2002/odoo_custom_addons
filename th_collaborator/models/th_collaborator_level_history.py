# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import AccessError


_LEVEL_SELECTION = [
    ('L0', 'L0'),
    ('L1', 'L1'),
    ('L2', 'L2'),
    ('L3', 'L3'),
    ('L4', 'L4'),
]


class ThCollaboratorLevelHistory(models.Model):
    """Lưu vết toàn bộ lịch sử thay đổi Level của hồ sơ cá nhân hợp tác."""
    _name = 'th.collaborator.level.history'
    _description = 'Lịch sử thay đổi Level CTV'
    _order = 'th_change_date desc, id desc'

    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile', string='Cá nhân hợp tác',
        required=True, ondelete='cascade', index=True)
    th_from_level = fields.Selection(_LEVEL_SELECTION, string='Từ Level', readonly=True)
    th_to_level = fields.Selection(_LEVEL_SELECTION, string='Đến Level', required=True, readonly=True)
    th_user_id = fields.Many2one(
        'res.users', string='Người thực hiện',
        default=lambda self: self.env.user, readonly=True)
    th_change_date = fields.Datetime(
        string='Thời gian thay đổi',
        default=fields.Datetime.now, required=True, readonly=True)
    th_action_type = fields.Selection([
        ('auto', 'Hệ thống tự động'),
        ('approve', 'Xác nhận / Phê duyệt'),
        ('reject', 'Từ chối'),
        ('manual', 'Điều chỉnh thủ công'),
    ], string='Hình thức', default='auto', required=True, readonly=True)
    th_note = fields.Text(string='Ghi chú / Lý do', readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        """Chặn người dùng tự tạo lịch sử đổi Level qua RPC; chỉ luồng nghiệp vụ server mới ghi bằng sudo."""
        if not self.env.su:
            raise AccessError(_('Không được phép tạo trực tiếp bản ghi lịch sử thay đổi Level.'))
        return super().create(vals_list)

    def write(self, vals):
        """Chặn sửa bản ghi lịch sử thay đổi Level để đảm bảo tính bất biến kiểm toán."""
        if not self.env.su:
            raise AccessError(_('Không được phép chỉnh sửa lịch sử thay đổi Level.'))
        return super().write(vals)

    def unlink(self):
        """Chặn xóa bản ghi lịch sử thay đổi Level."""
        if not self.env.su:
            raise AccessError(_('Không được phép xóa lịch sử thay đổi Level.'))
        return super().unlink()
