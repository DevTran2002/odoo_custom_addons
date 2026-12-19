# -*- coding: utf-8 -*-
import json
import secrets
import uuid

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from ..services import th_crypto_helper
from ..services.pdf import th_pdf_locator, th_pdf_service
from ..services.th_smartca_client import SmartCAError, ThSmartCAClient, validate_smartca_url

SECRET_FIELDS = (
    'th_sp_password',
    'th_eseal_password',
    'th_eseal_totp_secret',
    'th_tsa_password',
    'th_webhook_token',
)

DEFAULT_URLS = {
    'sandbox': {
        'base_url': 'https://rmgateway.vnptit.vn/sca/sp769',
        'esca_base_url': 'https://rmgateway.vnptit.vn',
    },
    'production': {
        'base_url': 'https://gwsca.vnpt.vn/sca/sp769',
        'esca_base_url': 'https://gwsca.vnpt.vn',
    },
}


class ThCollaboratorSmartCAConfig(models.Model):
    """Quản lý các hồ sơ cấu hình kết nối VNPT SmartCA với cơ chế mã hóa khóa bí mật và switch một bản ghi chạy."""
    _name = 'th.collaborator.smartca.config'
    _description = 'Cấu hình kết nối VNPT SmartCA'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'th_is_active desc, id desc'

    name = fields.Char(string='Tên cấu hình', required=True, tracking=True)
    th_environment = fields.Selection([
        ('sandbox', 'Sandbox (Thử nghiệm)'),
        ('production', 'Production (Chính thức)'),
    ], string='Môi trường', required=True, default='sandbox', tracking=True)
    th_is_active = fields.Boolean(
        string='Đang kích hoạt', default=False, copy=False, tracking=True)
    th_state = fields.Selection([
        ('draft', 'Nháp'),
        ('running', 'Đang chạy'),
        ('stopped', 'Dừng hoạt động'),
    ], string='Trạng thái', default='draft', required=True, copy=False, tracking=True)

    th_base_url = fields.Char(
        string='Địa chỉ máy chủ ký số', required=True,
        default=lambda self: DEFAULT_URLS['sandbox']['base_url'], tracking=True)
    th_esca_base_url = fields.Char(
        string='Địa chỉ liên kết OTP tự động',
        default=lambda self: DEFAULT_URLS['sandbox']['esca_base_url'], tracking=True)
    th_webhook_token = fields.Char(
        string='Mã bảo mật Webhook', copy=False,
        groups='base.group_system',
        default=lambda self: secrets.token_urlsafe(32))
    th_webhook_url = fields.Char(
        string='Đường dẫn nhận kết quả (Webhook)', compute='_compute_webhook_url',
        groups='base.group_system')

    th_sp_id = fields.Char(string='Mã ứng dụng (Client ID)', required=True, copy=False)
    th_eseal_totp_secret = fields.Char(
        string='Khóa tạo mã OTP tự động (TOTP)', copy=False,
        groups='base.group_system')
    th_totp_pending_tx_id = fields.Char(
        string='Mã giao dịch liên kết TOTP gần nhất', readonly=True, copy=False,
        groups='base.group_system')
    th_sp_password = fields.Char(
        string='Mã bí mật (Client Secret)', copy=False,
        groups='base.group_system')
    th_eseal_user_id = fields.Char(string='Tài khoản ký công ty (Bên A)', copy=False)
    th_eseal_password = fields.Char(
        string='Mật khẩu tài khoản ký', copy=False,
        groups='base.group_system')
    th_tsa_password = fields.Char(
        string='Mật khẩu TSA', copy=False,
        groups='base.group_system')

    th_eseal_serial_number = fields.Char(
        string='Số seri chứng thư', readonly=True, copy=False, tracking=True)
    th_eseal_cert_subject = fields.Char(
        string='Đơn vị sở hữu chứng thư', readonly=True, copy=False)
    th_eseal_cert_valid_to = fields.Datetime(
        string='Hiệu lực đến', readonly=True, copy=False, tracking=True)
    th_eseal_cert_b64 = fields.Text(
        string='Nội dung chứng thư (Base64)', readonly=True, copy=False)
    th_eseal_cert_chain_json = fields.Text(
        string='Chuỗi chứng thư CA (JSON)', readonly=True, copy=False)

    th_company_stamp_image = fields.Binary(
        string='Ảnh con dấu công ty', attachment=True)
    th_tsa_url = fields.Char(string='Địa chỉ máy chủ TSA (RFC 3161)')
    th_tsa_username = fields.Char(string='Tài khoản TSA')

    th_batch_size = fields.Integer(
        string='Số hợp đồng ký mỗi lượt', default=15, required=True)
    th_http_timeout_sec = fields.Integer(
        string='Thời gian chờ phản hồi (giây)', default=30, required=True)
    th_max_retries = fields.Integer(
        string='Số lần thử lại tối đa', default=3, required=True)
    th_retry_backoff_sec = fields.Integer(
        string='Thời gian nghỉ trước khi thử lại (giây)', default=60, required=True)
    th_ctv_confirm_timeout_sec = fields.Integer(
        string='Thời gian chờ CTV bấm ký trên app (giây)', default=299, required=True)

    th_auto_sign_on_approve = fields.Boolean(
        string='Tự động ký Bên A khi duyệt hợp đồng', default=True, tracking=True)
    th_auto_create_contract_after_sign = fields.Boolean(
        string='Tự động tạo Hợp đồng sau khi ký số Bên A', default=False, tracking=True)
    th_auto_send_mail_after_company_sign = fields.Boolean(
        string='Tự động gửi email mời CTV ký sau khi công ty ký xong', default=False, tracking=True)
    th_auto_close_after_ctv_sign = fields.Boolean(
        string='Tự động hoàn tất hợp đồng khi đủ 2 chữ ký', default=False, tracking=True)

    th_default_sign_a_page = fields.Integer(
        string='Trang dự phòng Bên A (-1 = trang cuối)', default=-1)
    th_default_sign_a_rect = fields.Char(
        string='Tọa độ dự phòng Bên A (llx,lly,urx,ury)', default='58,132,238,197')
    th_default_sign_b_page = fields.Integer(
        string='Trang dự phòng Bên B (-1 = trang cuối)', default=-1)
    th_default_sign_b_rect = fields.Char(
        string='Tọa độ dự phòng Bên B (llx,lly,urx,ury)', default='336,132,516,197')

    def _auto_init(self):
        """Khởi tạo Partial Unique Index và đồng bộ trạng thái cho dữ liệu cấu hình hiện có."""
        res = super()._auto_init()
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS th_collaborator_smartca_config_active_uniq
            ON th_collaborator_smartca_config (th_is_active)
            WHERE th_is_active IS TRUE
        """)
        self.env.cr.execute("""
            UPDATE th_collaborator_smartca_config
            SET th_state = 'running'
            WHERE th_is_active IS TRUE AND (th_state IS NULL OR th_state != 'running')
        """)
        return res

    @api.constrains('th_batch_size', 'th_http_timeout_sec', 'th_max_retries', 'th_retry_backoff_sec', 'th_ctv_confirm_timeout_sec')
    def _check_numeric_thresholds(self):
        """Kiểm tra ngưỡng hợp lệ cho các tham số chia lô, timeout và số lần thử lại."""
        for rec in self:
            if not (1 <= rec.th_batch_size <= 50):
                raise ValidationError(_('Số hợp đồng mỗi lô eSeal phải nằm trong khoảng từ 1 đến 50.'))
            if rec.th_http_timeout_sec <= 0 or rec.th_retry_backoff_sec <= 0 or rec.th_ctv_confirm_timeout_sec <= 0:
                raise ValidationError(_('Các tham số thời gian chờ và độ trễ thử lại phải lớn hơn 0.'))
            if rec.th_max_retries < 0:
                raise ValidationError(_('Số lần thử lại tối đa không được âm.'))

    @api.model
    def _get_allowed_hosts(self):
        """Đọc danh sách tên miền VNPT SmartCA/TSA bổ sung từ tham số hệ thống (nếu admin khai báo)."""
        raw = self.env['ir.config_parameter'].sudo().get_param('th_collaborator_smartca.allowed_hosts', '')
        return [h.strip() for h in str(raw or '').split(',') if h.strip()]

    @api.constrains('th_base_url', 'th_esca_base_url', 'th_tsa_url')
    def _check_https_urls(self):
        """Kiểm tra các URL kết nối cổng VNPT SmartCA và TSA dùng HTTPS hợp lệ, không trỏ nội bộ và thuộc allow-list."""
        allowed_hosts = self._get_allowed_hosts()
        for rec in self:
            for fname in ('th_base_url', 'th_esca_base_url', 'th_tsa_url'):
                val = (rec[fname] or '').strip()
                if val:
                    try:
                        validate_smartca_url(val, allowed_hosts=allowed_hosts)
                    except SmartCAError as exc:
                        raise ValidationError(exc.message)

    @api.constrains('th_default_sign_a_rect', 'th_default_sign_b_rect')
    def _check_default_sign_rects(self):
        """Kiểm tra định dạng tọa độ dự phòng chuẩn PDF llx,lly,urx,ury."""
        for rec in self:
            for fname in ('th_default_sign_a_rect', 'th_default_sign_b_rect'):
                val = (rec[fname] or '').strip()
                if val and not th_pdf_locator._parse_rect_string(val):
                    raise ValidationError(_('Tọa độ dự phòng phải đúng định dạng 4 số thực "llx,lly,urx,ury" với urx > llx và ury > lly.'))

    @api.depends_context('uid')
    @api.depends('th_webhook_token')
    def _compute_webhook_url(self):
        """Tính đường dẫn Webhook kèm token bảo mật của Odoo để khai báo với VNPT SmartCA."""
        base_url = self.get_base_url().rstrip('/')
        for rec in self:
            token = ''
            if rec.th_webhook_token:
                try:
                    token = th_crypto_helper.decrypt_secret(rec.th_webhook_token)
                except UserError:
                    token = ''
            rec.th_webhook_url = f'{base_url}/th_collaborator/smartca/webhook/{token}' if token else f'{base_url}/th_collaborator/smartca/webhook'

    @api.onchange('th_environment')
    def _onchange_environment(self):
        """Gợi ý URL cổng VNPT mặc định khi chuyển loại môi trường Sandbox/Production."""
        urls = DEFAULT_URLS.get(self.th_environment)
        if urls:
            self.th_base_url = urls['base_url']
            self.th_esca_base_url = urls['esca_base_url']

    @api.model
    def _encrypt_secret_vals(self, vals):
        """Mã hóa các trường bí mật bằng Fernet trước khi ghi xuống PostgreSQL."""
        encrypted_vals = dict(vals)
        for field_name in SECRET_FIELDS:
            if field_name in encrypted_vals and encrypted_vals[field_name]:
                encrypted_vals[field_name] = th_crypto_helper.encrypt_secret(encrypted_vals[field_name])
        return encrypted_vals

    @api.model
    def _sync_state_and_active_vals(self, vals):
        """Đồng bộ hai chiều giữa trường th_state và th_is_active trong từ điển giá trị ghi."""
        synced = dict(vals)
        if 'th_state' in synced:
            synced['th_is_active'] = synced['th_state'] == 'running'
        elif 'th_is_active' in synced:
            synced['th_state'] = 'running' if synced['th_is_active'] else 'stopped'
        return synced

    @api.model_create_multi
    def create(self, vals_list):
        """Mã hóa thông tin bí mật và khóa tư vấn để đảm bảo tối đa một bản ghi được kích hoạt."""
        secured_list = []
        for vals in vals_list:
            item = self._sync_state_and_active_vals(vals)
            if not item.get('th_webhook_token'):
                item['th_webhook_token'] = secrets.token_urlsafe(32)
            secured_list.append(self._encrypt_secret_vals(item))
        active_indices = [idx for idx, vals in enumerate(secured_list) if vals.get('th_is_active')]
        if active_indices:
            self.env.cr.execute("SELECT pg_advisory_xact_lock(hashtext('th_smartca_config_activate'))")
            last_active_idx = active_indices[-1]
            for idx in active_indices[:-1]:
                secured_list[idx]['th_is_active'] = False
                secured_list[idx]['th_state'] = 'stopped'
            if secured_list[last_active_idx].get('th_is_active'):
                self.search([('th_is_active', '=', True)]).write({
                    'th_is_active': False,
                    'th_state': 'stopped',
                })
        return super().create(secured_list)

    def write(self, vals):
        """Mã hóa thông tin bí mật khi cập nhật và tuần tự hóa chuyển đổi cấu hình kích hoạt."""
        secured_vals = self._encrypt_secret_vals(self._sync_state_and_active_vals(vals))
        if secured_vals.get('th_is_active'):
            if len(self) > 1:
                raise UserError(_('Chỉ được phép kích hoạt một cấu hình VNPT SmartCA tại một thời điểm.'))
            self.env.cr.execute("SELECT pg_advisory_xact_lock(hashtext('th_smartca_config_activate'))")
            others = self.search([('th_is_active', '=', True), ('id', 'not in', self.ids)])
            if others:
                others.write({'th_is_active': False, 'th_state': 'stopped'})
            if not self.th_webhook_token and 'th_webhook_token' not in secured_vals:
                secured_vals['th_webhook_token'] = th_crypto_helper.encrypt_secret(secrets.token_urlsafe(32))
        return super().write(secured_vals)

    def _get_decrypted_secrets(self):
        """Giải mã tạm thời các trường bí mật trong bộ nhớ phục vụ gọi API VNPT SmartCA."""
        self.ensure_one()
        return {
            'sp_password': th_crypto_helper.decrypt_secret(self.th_sp_password),
            'eseal_password': th_crypto_helper.decrypt_secret(self.th_eseal_password),
            'eseal_totp_secret': th_crypto_helper.decrypt_secret(self.th_eseal_totp_secret),
            'tsa_password': th_crypto_helper.decrypt_secret(self.th_tsa_password),
            'webhook_token': th_crypto_helper.decrypt_secret(self.th_webhook_token),
        }

    def _build_client(self):
        """Khởi tạo đối tượng ThSmartCAClient từ hồ sơ cấu hình hiện tại."""
        self.ensure_one()
        secrets_map = self._get_decrypted_secrets()
        return ThSmartCAClient(
            base_url=self.th_base_url,
            esca_base_url=self.th_esca_base_url or self.th_base_url,
            sp_id=self.th_sp_id,
            sp_password=secrets_map['sp_password'],
            timeout=self.th_http_timeout_sec,
            allowed_hosts=self._get_allowed_hosts(),
        )

    @api.model
    def _get_active_config(self, raise_if_missing=False):
        """Lấy bản ghi cấu hình VNPT SmartCA duy nhất đang ở trạng thái kích hoạt (dùng sudo cho luồng nền/portal)."""
        config = self.sudo().search([('th_is_active', '=', True)], limit=1)
        if not config and raise_if_missing:
            raise UserError(_(
                'Chưa có cấu hình VNPT SmartCA nào được kích hoạt. '
                'Vui lòng vào Hợp đồng CTV > Cấu hình > Kết nối VNPT SmartCA để kích hoạt.'
            ))
        return config

    @api.model
    def _get_automation_flag(self, param_key, config=None, fallback_field=None):
        """Đọc cờ tự động hóa quy trình từ Thiết lập hệ thống (ir.config_parameter), ưu tiên tham số chung."""
        raw = self.env['ir.config_parameter'].sudo().get_param(param_key, default=None)
        if raw is None:
            if config and fallback_field:
                return bool(getattr(config, fallback_field, False))
            return param_key == 'th_collaborator_smartca.auto_sign_on_approve'
        return str(raw).strip().lower() in ('1', 'true', 'yes', 'on')

    def _check_system_admin_rights(self):
        """Kiểm tra quyền Quản trị hệ thống (base.group_system) trước khi thao tác cấu hình tích hợp."""
        if not (self.env.su or self.env.user.has_group('base.group_system')):
            raise AccessError(_('Chỉ Quản trị viên hệ thống mới được phép thao tác cấu hình kết nối VNPT SmartCA.'))

    def _th_notify_and_reload(self, title, message, notif_type='success'):
        """Trả về action hiển thị thông báo góc màn hình và tải lại giao diện."""
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': message,
                'type': notif_type,
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_activate_config(self):
        """Chuyển trạng thái cấu hình sang Đang chạy và tự động dừng cấu hình đang chạy cũ."""
        self.ensure_one()
        self._check_system_admin_rights()
        self.write({'th_state': 'running'})
        self.message_post(body=_('Đã kích hoạt cấu hình kết nối VNPT SmartCA "%s" (%s).') % (
            self.name, dict(self._fields['th_environment'].selection).get(self.th_environment)
        ))
        return self._th_notify_and_reload(
            _('Kích hoạt thành công'),
            _('Cấu hình "%s" đã được đặt làm kết nối VNPT SmartCA đang chạy.') % self.name,
        )

    def action_stop_config(self):
        """Dừng hoạt động cấu hình VNPT SmartCA hiện tại."""
        self.ensure_one()
        self._check_system_admin_rights()
        self.write({'th_state': 'stopped'})
        self.message_post(body=_('Đã dừng hoạt động cấu hình kết nối VNPT SmartCA "%s".') % self.name)
        return self._th_notify_and_reload(
            _('Đã dừng hoạt động'),
            _('Cấu hình "%s" đã chuyển sang trạng thái Dừng hoạt động.') % self.name,
            notif_type='warning',
        )

    def action_reset_to_draft(self):
        """Đưa cấu hình từ trạng thái Dừng hoạt động về Nháp để chỉnh sửa lại."""
        self.ensure_one()
        self._check_system_admin_rights()
        self.write({'th_state': 'draft'})
        self.message_post(body=_('Đã chuyển cấu hình kết nối VNPT SmartCA "%s" về trạng thái Nháp.') % self.name)
        return self._th_notify_and_reload(
            _('Đã chuyển về nháp'),
            _('Cấu hình "%s" đã được chuyển về trạng thái Nháp.') % self.name,
            notif_type='info',
        )

    def action_regenerate_webhook_token(self):
        """Xoay vòng token bảo mật trên đường dẫn Webhook VNPT SmartCA."""
        self.ensure_one()
        self._check_system_admin_rights()
        self.write({'th_webhook_token': secrets.token_urlsafe(32)})
        self.message_post(body=_('Đã tạo mới token bảo mật Webhook VNPT SmartCA. Vui lòng cập nhật URL mới với VNPT.'))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đã tạo mới Token Webhook'),
                'message': _('URL Webhook mới đã được cập nhật. Link cũ không còn hiệu lực.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_test_connection_and_fetch_cert(self):
        """Kiểm tra kết nối cổng VNPT SmartCA và tự động lấy thông tin chứng thư số eSeal còn hiệu lực."""
        self.ensure_one()
        self._check_system_admin_rights()
        if not self.th_eseal_user_id:
            raise UserError(_('Vui lòng nhập Mã tài khoản eSeal (Bên A) trước khi kiểm tra kết nối.'))
        try:
            with self._build_client() as client:
                certs = client.get_certificates(self.th_eseal_user_id)
        except SmartCAError as exc:
            raise UserError(_('Kiểm tra kết nối VNPT SmartCA thất bại: %s') % exc.message)

        valid_certs = [c for c in certs if c.get('is_valid') and c.get('cert_b64')]
        if not valid_certs:
            if not certs:
                raise UserError(_(
                    'Kết nối thành công nhưng VNPT SmartCA trả về 0 chứng thư số cho tài khoản "%s" trên môi trường này.'
                ) % self.th_eseal_user_id)
            details = '; '.join([
                (
                    f"Serial={c.get('serial_number') or '?'}, "
                    f"status={c.get('raw_status') or '?'}, "
                    f"valid_from={c.get('raw_valid_from') or '?'}, "
                    f"valid_to={c.get('raw_valid_to') or '?'}, "
                    f"has_x509={bool(c.get('cert_b64'))}, "
                    f"keys={','.join(c.get('raw_keys') or [])}"
                )
                for c in certs
            ])
            raise UserError(_(
                'Kết nối thành công (tìm thấy %s chứng thư số cho "%s") nhưng không có chứng thư nào còn hiệu lực và đầy đủ X.509.\nChi tiết: %s'
            ) % (len(certs), self.th_eseal_user_id, details))
        target_cert = valid_certs[0]
        try:
            th_pdf_service._decode_cert_der(target_cert['cert_b64'])
        except Exception:
            raise UserError(_('Dữ liệu chứng thư số eSeal trả về từ VNPT không đúng chuẩn X.509.'))

        self.write({
            'th_eseal_serial_number': target_cert.get('serial_number') or False,
            'th_eseal_cert_subject': target_cert.get('subject') or False,
            'th_eseal_cert_valid_to': target_cert.get('valid_to') or False,
            'th_eseal_cert_b64': target_cert.get('cert_b64') or False,
            'th_eseal_cert_chain_json': json.dumps(target_cert.get('cert_chain_b64') or [], ensure_ascii=False),
        })
        self.message_post(body=_('Đã kiểm tra kết nối VNPT SmartCA thành công. Serial chứng thư eSeal: %s.') % (
            target_cert.get('serial_number') or _('Không rõ')
        ))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Kết nối thành công'),
                'message': _('Đã lấy được chứng thư số eSeal (Serial: %s).') % (target_cert.get('serial_number') or ''),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_request_system_link(self):
        """Gửi yêu cầu liên kết hệ thống lên VNPT SmartCA để xác thực liên kết tài khoản eSeal."""
        self.ensure_one()
        self._check_system_admin_rights()
        secrets_map = self._get_decrypted_secrets()
        if not self.th_sp_id or not secrets_map.get('sp_password'):
            raise UserError(_('Vui lòng nhập đầy đủ Mã ứng dụng (Client ID) và Mã bí mật (Client Secret) trước.'))
        if not self.th_eseal_user_id or not secrets_map.get('eseal_password'):
            raise UserError(_('Vui lòng nhập đầy đủ Tài khoản ký công ty và Mật khẩu tài khoản ký trước.'))
        if not self.th_eseal_serial_number:
            raise UserError(_(
                'Chưa có Số seri chứng thư. Vui lòng bấm "Kiểm tra & Lấy chữ ký số" trước.'
            ))

        tx_id = str(uuid.uuid4())
        final_tx_id = tx_id
        notify_msg = _(
            'Đã gửi yêu cầu liên kết hệ thống cho tài khoản "%s" (Serial: %s). '
            'Vui lòng mở ứng dụng VNPT SmartCA để xác nhận liên kết.'
        ) % (self.th_eseal_user_id, self.th_eseal_serial_number)

        try:
            with self._build_client() as client:
                res = client.request_totp_link(
                    user_id=self.th_eseal_user_id,
                    password=secrets_map['eseal_password'],
                    serial_number=self.th_eseal_serial_number,
                    transaction_id=tx_id,
                )
            final_tx_id = res.get('transaction_id') or tx_id
        except SmartCAError as exc:
            raw = exc.raw_response if isinstance(exc.raw_response, dict) else {}
            raw_data = raw.get('data') if isinstance(raw.get('data'), dict) else raw
            returned_tx = str(
                raw_data.get('tran_id') or raw_data.get('transaction_id')
                or raw.get('tran_id') or raw.get('transaction_id') or ''
            ).strip()
            msg_lower = (exc.message or '').lower()
            if returned_tx or 'chờ' in msg_lower:
                final_tx_id = returned_tx or self.th_totp_pending_tx_id or tx_id
                notify_msg = _(
                    'VNPT thông báo: %s. Vui lòng kiểm tra và xác nhận liên kết trên ứng dụng VNPT SmartCA.'
                ) % exc.message
            else:
                raise UserError(_('Không thể gửi yêu cầu liên kết hệ thống SmartCA: %s') % exc.message)

        self.write({'th_totp_pending_tx_id': final_tx_id})
        self.message_post(body=_('Đã gửi yêu cầu liên kết hệ thống lên VNPT SmartCA (Mã giao dịch: %s).') % final_tx_id)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đã gửi yêu cầu liên kết'),
                'message': notify_msg,
                'type': 'success',
                'sticky': True,
            }
        }
