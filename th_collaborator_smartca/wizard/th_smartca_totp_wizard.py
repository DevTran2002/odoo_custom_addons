# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import AccessError


class ThSmartCATotpWizard(models.TransientModel):
    """Wizard gửi yêu cầu liên kết hệ thống tới VNPT SmartCA cho tài khoản eSeal."""
    _name = 'th.collaborator.smartca.totp.wizard'
    _description = 'Liên kết hệ thống VNPT SmartCA'

    th_config_id = fields.Many2one(
        'th.collaborator.smartca.config', string='Cấu hình SmartCA', required=True, readonly=True)
    th_step = fields.Selection([
        ('request', 'Gửi yêu cầu liên kết'),
    ], string='Bước thực hiện', default='request', required=True)
    th_transaction_id = fields.Char(string='Mã giao dịch liên kết', readonly=True)
    th_info_message = fields.Text(string='Thông báo', readonly=True)

    def _check_system_admin_rights(self):
        """Kiểm tra quyền Quản trị hệ thống (base.group_system) trước khi gửi yêu cầu liên kết."""
        if not (self.env.su or self.env.user.has_group('base.group_system')):
            raise AccessError(_('Chỉ Quản trị viên hệ thống mới được phép liên kết hệ thống SmartCA.'))

    def action_request_totp_link(self):
        """Gửi yêu cầu liên kết hệ thống lên VNPT SmartCA qua cấu hình hiện tại."""
        self.ensure_one()
        self._check_system_admin_rights()
        return self.th_config_id.action_request_system_link()
