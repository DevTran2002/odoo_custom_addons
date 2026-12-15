# -*- coding: utf-8 -*-
import uuid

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
        ('verify', 'Bước 2: Xác nhận trên App & Đồng bộ'),
    ], string='Bước thực hiện', default='request', required=True)
    th_transaction_id = fields.Char(string='Mã giao dịch liên kết', readonly=True)
    th_info_message = fields.Text(string='Thông báo', readonly=True)

    def _check_system_admin_rights(self):
        """Kiểm tra quyền Quản trị hệ thống (base.group_system) trước khi đồng bộ TOTP."""
        if not (self.env.su or self.env.user.has_group('base.group_system')):
            raise AccessError(_('Chỉ Quản trị viên hệ thống mới được phép đồng bộ khóa TOTP SmartCA.'))

    def _validate_link_config(self, config, secrets_map):
        """Kiểm tra đủ thông số đối tác SP, tài khoản eSeal và serial chứng thư trước khi gọi API eSCA."""
        if not config.th_sp_id or not secrets_map.get('sp_password'):
            raise UserError(_('Vui lòng nhập đầy đủ Mã đối tác (SP ID) và Mật khẩu đối tác (SP Password) trên cấu hình trước.'))
        if not config.th_eseal_user_id or not secrets_map.get('eseal_password'):
            raise UserError(_('Vui lòng nhập đầy đủ Mã tài khoản eSeal và Mật khẩu ký eSeal trên cấu hình trước.'))
        if not config.th_eseal_serial_number:
            raise UserError(_(
                'Chưa có Serial chứng thư eSeal. Vui lòng bấm "Kiểm tra kết nối & Lấy CTS eSeal" trên cấu hình trước.'
            ))

    def _move_to_verify_step(self, config, tx_id, info_message):
        """Lưu mã giao dịch đang chờ, chuyển wizard sang Bước 2 và mở lại cửa sổ."""
        config.write({'th_totp_pending_tx_id': tx_id})
        self.write({
            'th_step': 'verify',
            'th_transaction_id': tx_id,
            'th_info_message': info_message,
        })
        return {
            'name': _('Đồng bộ TOTP eSeal (Bước 2)'),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def _call_sync_totp(self, config, secrets_map, tx_id):
        """Gọi API đồng bộ khóa TOTP từ VNPT theo mã giao dịch đã liên kết."""
        with config._build_client() as client:
            return client.sync_totp_linked(
                user_id=config.th_eseal_user_id,
                password=secrets_map['eseal_password'],
                serial_number=config.th_eseal_serial_number,
                transaction_id=tx_id,
            )

    def _save_totp_and_notify(self, config, totp_secret_b32):
        """Lưu khóa bí mật TOTP đã giải mã vào cấu hình, xóa mã giao dịch chờ và hiển thị thông báo thành công."""
        config.write({
            'th_eseal_totp_secret': totp_secret_b32,
            'th_totp_pending_tx_id': False,
        })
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

    def action_request_totp_link(self):
        """Đồng bộ ngay nếu đã có giao dịch chờ được xác nhận, hoặc gửi yêu cầu request_link mới sang VNPT SmartCA."""
        self.ensure_one()
        self._check_system_admin_rights()
        config = self.th_config_id
        secrets_map = config._get_decrypted_secrets()
        self._validate_link_config(config, secrets_map)

        pending_tx = (self.th_transaction_id or config.th_totp_pending_tx_id or '').strip()
        if pending_tx:
            try:
                totp_secret_b32 = self._call_sync_totp(config, secrets_map, pending_tx)
                return self._save_totp_and_notify(config, totp_secret_b32)
            except SmartCAError:
                pass

        tx_id = str(uuid.uuid4())
        try:
            with config._build_client() as client:
                res = client.request_totp_link(
                    user_id=config.th_eseal_user_id,
                    password=secrets_map['eseal_password'],
                    serial_number=config.th_eseal_serial_number,
                    transaction_id=tx_id,
                )
        except SmartCAError as exc:
            raw = exc.raw_response if isinstance(exc.raw_response, dict) else {}
            raw_data = raw.get('data') if isinstance(raw.get('data'), dict) else raw
            returned_tx = str(
                raw_data.get('tran_id') or raw_data.get('transaction_id')
                or raw.get('tran_id') or raw.get('transaction_id') or ''
            ).strip()
            msg_lower = (exc.message or '').lower()
            if returned_tx or 'chờ' in msg_lower:
                fallback_tx = returned_tx or pending_tx or tx_id
                return self._move_to_verify_step(
                    config,
                    fallback_tx,
                    _(
                        'VNPT thông báo: %s. Vui lòng kiểm tra xác nhận trên ứng dụng VNPT SmartCA, '
                        'sau đó bấm "Đồng bộ khóa TOTP".'
                    ) % exc.message,
                )
            raise UserError(_('Không thể gửi yêu cầu liên kết TOTP: %s') % exc.message)

        final_tx_id = res.get('transaction_id') or tx_id
        return self._move_to_verify_step(
            config,
            final_tx_id,
            _(
                'Đã gửi yêu cầu liên kết cho tài khoản eSeal "%s" (Serial: %s). '
                'Vui lòng mở ứng dụng VNPT SmartCA để ký xác nhận yêu cầu liên kết, sau đó bấm "Đồng bộ khóa TOTP".'
            ) % (config.th_eseal_user_id, config.th_eseal_serial_number),
        )

    def action_confirm_totp_sync(self):
        """Gọi API esca/v2/third_party/sync_data_linked, giải mã AES-CBC và lưu khóa TOTP đã mã hóa vào cấu hình."""
        self.ensure_one()
        self._check_system_admin_rights()
        config = self.th_config_id
        secrets_map = config._get_decrypted_secrets()
        self._validate_link_config(config, secrets_map)

        tx_id = (self.th_transaction_id or config.th_totp_pending_tx_id or '').strip()
        if not tx_id:
            raise UserError(_('Thiếu mã giao dịch liên kết. Vui lòng thực hiện lại từ Bước 1.'))

        try:
            totp_secret_b32 = self._call_sync_totp(config, secrets_map, tx_id)
        except SmartCAError as exc:
            raise UserError(_('Đồng bộ khóa bí mật TOTP thất bại: %s') % exc.message)

        return self._save_totp_and_notify(config, totp_secret_b32)
