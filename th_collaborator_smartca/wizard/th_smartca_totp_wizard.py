# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError

from ..services.th_smartca_client import SmartCAError


class ThSmartCATotpWizard(models.TransientModel):
    """Wizard đồng bộ khóa bí mật TOTP 2 bước từ VNPT SmartCA cho tài khoản eSeal."""
    _name = 'th.collaborator.smartca.totp.wizard'
    _description = 'Đồng bộ khóa TOTP VNPT SmartCA'

    th_config_id = fields.Many2one(
        'th.collaborator.smartca.config', string='Cấu hình SmartCA', required=True, readonly=True)
    th_step = fields.Selection([
        ('request', 'Bước 1: Gửi yêu cầu liên kết'),
        ('verify', 'Bước 2: Nhập mã OTP xác nhận'),
    ], string='Bước thực hiện', default='request', required=True)
    th_otp_code = fields.Char(string='Mã OTP nhận từ VNPT')
    th_info_message = fields.Text(string='Thông báo', readonly=True)

    def _check_system_admin_rights(self):
        """Kiểm tra quyền Quản trị hệ thống (base.group_system) trước khi đồng bộ TOTP."""
        if not (self.env.su or self.env.user.has_group('base.group_system')):
            raise AccessError(_('Chỉ Quản trị viên hệ thống mới được phép đồng bộ khóa TOTP SmartCA.'))

    def action_request_totp_link(self):
        """Gọi API esca/v2/third_party/request_link để VNPT gửi mã OTP xác thực liên kết."""
        self.ensure_one()
        self._check_system_admin_rights()
        config = self.th_config_id
        if not config.th_eseal_user_id or not config.th_eseal_password:
            raise UserError(_('Vui lòng nhập đầy đủ Mã tài khoản eSeal và Mật khẩu ký eSeal trên cấu hình trước.'))

        secrets_map = config._get_decrypted_secrets()
        try:
            with config._build_client() as client:
                client.request_totp_link(config.th_eseal_user_id, secrets_map['eseal_password'])
        except SmartCAError as exc:
            raise UserError(_('Không thể gửi yêu cầu liên kết TOTP: %s') % exc.message)

        self.write({
            'th_step': 'verify',
            'th_info_message': _('VNPT đã gửi mã OTP tới kênh xác thực của tài khoản eSeal "%s". Vui lòng nhập mã OTP vào ô bên dưới.') % config.th_eseal_user_id,
        })
        return {
            'name': _('Đồng bộ TOTP eSeal (Bước 2)'),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_confirm_totp_sync(self):
        """Gọi API esca/v2/third_party/sync_data_linked, giải mã AES-CBC và lưu khóa TOTP đã mã hóa vào cấu hình."""
        self.ensure_one()
        self._check_system_admin_rights()
        otp_code = (self.th_otp_code or '').strip()
        if not otp_code:
            raise UserError(_('Vui lòng nhập mã OTP nhận được từ VNPT.'))

        config = self.th_config_id
        if not config.th_eseal_user_id:
            raise UserError(_('Cấu hình thiếu Mã tài khoản eSeal (Bên A).'))
        try:
            with config._build_client() as client:
                totp_secret_b32 = client.sync_totp_linked(config.th_eseal_user_id, otp_code)
        except SmartCAError as exc:
            raise UserError(_('Đồng bộ khóa bí mật TOTP thất bại: %s') % exc.message)

        config.write({'th_eseal_totp_secret': totp_secret_b32})
        self.write({'th_otp_code': False})
        config.message_post(body=_('Đã đồng bộ và mã hóa khóa bí mật TOTP eSeal thành công.'))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đồng bộ TOTP thành công'),
                'message': _('Khóa bí mật TOTP của tài khoản eSeal đã được giải mã, mã hóa Fernet và lưu an toàn.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }
