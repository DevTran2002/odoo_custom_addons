# -*- coding: utf-8 -*-
import base64
import binascii
import hashlib
import hmac
import os
import re
import struct
import time

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from odoo import _
from odoo.exceptions import UserError
from odoo.tools import config

ENC_PREFIX = 'enc:v1:'
SENSITIVE_KEYS = {
    'sp_password',
    'password',
    'otp',
    'sad',
    'totp_secret',
    'th_eseal_totp_secret',
    'tsa_password',
    'th_tsa_password',
    'th_sp_password',
    'th_eseal_password',
    'pin',
    'secret',
    'authorization',
    'access_token',
    'token',
    'pin_code',
    'api_key',
    'private_key',
    'pwd',
    'credential',
    'secret_key',
    'totp_secret_encrypted',
    'signature',
    'signature_value',
    'timestamp_signature',
    'api-key',
    'webhook_token',
    'x-smartca-webhook-secret',
}
_URL_CRED_PATTERN = re.compile(r'(https?://)([^:/\s]+):([^@/\s]+)@', re.IGNORECASE)


def _get_fernet_instance():
    """Khởi tạo đối tượng MultiFernet từ một hoặc nhiều khóa phân tách dấu phẩy phục vụ xoay vòng khóa."""
    raw_key = config.get('smartca_encryption_key') or os.environ.get('TH_SMARTCA_ENC_KEY')
    if not raw_key:
        raise UserError(_(
            'Chưa cấu hình khóa mã hóa SmartCA. Vui lòng sinh khóa Fernet và khai báo '
            '"smartca_encryption_key" trong odoo.conf hoặc biến môi trường "TH_SMARTCA_ENC_KEY".'
        ))
    keys = [k.strip().encode('utf-8') for k in str(raw_key).split(',') if k.strip()]
    fernets = []
    for key_bytes in keys:
        try:
            fernets.append(Fernet(key_bytes))
        except Exception:
            raise UserError(_(
                'Khóa mã hóa SmartCA (smartca_encryption_key / TH_SMARTCA_ENC_KEY) không đúng định dạng Fernet hợp lệ.'
            ))
    if not fernets:
        raise UserError(_('Khóa mã hóa SmartCA không được để trống.'))
    return MultiFernet(fernets)


def get_master_key():
    """Đọc khóa mã hóa Fernet chính đầu tiên từ cấu hình máy chủ."""
    raw_key = config.get('smartca_encryption_key') or os.environ.get('TH_SMARTCA_ENC_KEY')
    if not raw_key:
        raise UserError(_(
            'Chưa cấu hình khóa mã hóa SmartCA. Vui lòng sinh khóa Fernet và khai báo '
            '"smartca_encryption_key" trong odoo.conf hoặc biến môi trường "TH_SMARTCA_ENC_KEY".'
        ))
    first_key = str(raw_key).split(',')[0].strip().encode('utf-8')
    try:
        Fernet(first_key)
    except Exception:
        raise UserError(_(
            'Khóa mã hóa SmartCA (smartca_encryption_key / TH_SMARTCA_ENC_KEY) không đúng định dạng Fernet hợp lệ.'
        ))
    return first_key


def is_encrypted(value):
    """Kiểm tra chuỗi giá trị đã được mã hóa với tiền tố enc:v1: hay chưa."""
    return isinstance(value, str) and value.startswith(ENC_PREFIX)


def encrypt_secret(value):
    """Mã hóa chuỗi bí mật bằng Fernet và gắn tiền tố nhận diện enc:v1: trước khi lưu PostgreSQL."""
    if not value:
        return False
    if is_encrypted(value):
        return value
    fernet = _get_fernet_instance()
    token = fernet.encrypt(str(value).encode('utf-8')).decode('utf-8')
    return f'{ENC_PREFIX}{token}'


def decrypt_secret(value):
    """Giải mã chuỗi bí mật đã lưu trong PostgreSQL về dạng văn bản gốc trong bộ nhớ."""
    if not value:
        return ''
    if not is_encrypted(value):
        return str(value)
    fernet = _get_fernet_instance()
    raw_token = value[len(ENC_PREFIX):].encode('utf-8')
    try:
        return fernet.decrypt(raw_token).decode('utf-8')
    except InvalidToken:
        raise UserError(_(
            'Không thể giải mã thông tin bí mật VNPT SmartCA. Vui lòng kiểm tra lại khóa '
            '"smartca_encryption_key" trong cấu hình máy chủ.'
        ))


def _decode_totp_secret_bytes(secret_str):
    """Giải mã khóa bí mật TOTP từ dạng Base64 (chuẩn VNPT SmartCA) hoặc Base32 sang bytes."""
    raw = ''.join(str(secret_str or '').strip().split())
    if not raw:
        raise UserError(_('Chưa có khóa bí mật TOTP để sinh mã xác thực eSeal.'))

    base32_chars = set('ABCDEFGHIJKLMNOPQRSTUVWXYZ234567=')
    if set(raw).issubset(base32_chars):
        cleaned_b32 = raw.upper()
        pad_len = (-len(cleaned_b32)) % 8
        if pad_len:
            cleaned_b32 += '=' * pad_len
        try:
            return base64.b32decode(cleaned_b32, casefold=True)
        except (binascii.Error, ValueError):
            pass

    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise UserError(_('Khóa bí mật TOTP không đúng định dạng Base64 hoặc Base32: %s') % str(exc))


def generate_totp(secret_b32, time_step=30, digits=6, for_time=None):
    """Sinh mã OTP 6 chữ số theo chuẩn RFC 6238 (SHA-1, bước 30 giây) từ khóa bí mật Base64 hoặc Base32."""
    key = _decode_totp_secret_bytes(secret_b32)

    timestamp = int(time.time() if for_time is None else for_time)
    counter = timestamp // int(time_step)
    msg = struct.pack('>Q', counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    otp_val = code_int % (10 ** int(digits))
    return str(otp_val).zfill(int(digits))


def _is_valid_totp_secret(text):
    """Kiểm tra chuỗi giải mã có đúng định dạng Base64 (VNPT eSCA) hoặc Base32 của khóa bí mật TOTP hay không."""
    cleaned = ''.join(str(text or '').strip().split())
    if len(cleaned) < 8 or len(cleaned) > 256:
        return False
    try:
        decoded = _decode_totp_secret_bytes(cleaned)
        return len(decoded) >= 5
    except UserError:
        return False


def decrypt_esca_totp_aes_cbc(encrypted_b64, sp_password):
    """Giải mã dữ liệu TOTP nhận từ API esca/v2/third_party/sync_data_linked bằng AES-CBC theo sp_password."""
    if not encrypted_b64 or not sp_password:
        raise UserError(_('Thiếu dữ liệu mã hóa TOTP hoặc mật khẩu đối tác SP để giải mã.'))

    cleaned_b64 = ''.join(str(encrypted_b64).split())
    try:
        raw_bytes = base64.b64decode(cleaned_b64, validate=True)
    except (binascii.Error, ValueError):
        raise UserError(_('Dữ liệu mã hóa TOTP từ VNPT không đúng định dạng Base64.'))
    pwd_bytes = str(sp_password).encode('utf-8')
    sha256_digest = hashlib.sha256(pwd_bytes).digest()
    b64_sha256 = base64.b64encode(sha256_digest)
    b64_sha256_hex = base64.b64encode(hashlib.sha256(pwd_bytes).hexdigest().encode('utf-8'))
    key_candidates = [
        b64_sha256[:32],
        b64_sha256[:16],
        b64_sha256_hex[:32],
        b64_sha256_hex[:16],
        sha256_digest[:16],
        sha256_digest,
        pwd_bytes.ljust(16, b'\x00')[:16],
        pwd_bytes.ljust(32, b'\x00')[:32],
    ]
    iv_zero = b'\x00' * 16

    for key in key_candidates:
        for iv, ct in ((key[:16], raw_bytes), (iv_zero, raw_bytes), (raw_bytes[:16], raw_bytes[16:])):
            if not ct or len(ct) % 16 != 0:
                continue
            try:
                cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
                decryptor = cipher.decryptor()
                padded = decryptor.update(ct) + decryptor.finalize()
                unpadder = sym_padding.PKCS7(128).unpadder()
                plain = unpadder.update(padded) + unpadder.finalize()
                text = plain.decode('utf-8').strip()
                if text and _is_valid_totp_secret(text):
                    return text
            except Exception:
                continue

    raise UserError(_(
        'Không giải mã được bí mật TOTP từ VNPT bằng AES-CBC. '
        'Vui lòng kiểm tra lại sp_password hoặc định dạng dữ liệu đồng bộ từ VNPT.'
    ))


def sanitize_log_text(raw_value, max_len=500):
    """Làm sạch dữ liệu ngoài bằng repr(), che thông tin xác thực trong URL và cắt bớt độ dài trước khi ghi log."""
    text = repr(raw_value)
    text = _URL_CRED_PATTERN.sub(r'\1***:***@', text)
    if len(text) > max_len:
        return text[:max_len] + '...(truncated)'
    return text


def mask_sensitive_payload(payload, max_str_len=2000):
    """Che toàn bộ giá trị nhạy cảm (mật khẩu, OTP, SAD, chữ ký, CCCD) và giới hạn độ dài trước khi lưu nhật ký."""
    if isinstance(payload, dict):
        masked = {}
        for k, v in payload.items():
            key_lower = str(k).lower()
            if key_lower in SENSITIVE_KEYS or any(
                s in key_lower for s in ('password', 'secret', 'otp', 'sad', 'signature', 'token')
            ):
                masked[k] = '***' if v else ''
            elif key_lower == 'user_id' and isinstance(v, str) and len(v.strip()) >= 6:
                cleaned = v.strip()
                masked[k] = '***' + cleaned[-4:]
            else:
                masked[k] = mask_sensitive_payload(v, max_str_len=max_str_len)
        return masked
    if isinstance(payload, list):
        return [mask_sensitive_payload(item, max_str_len=max_str_len) for item in payload]
    if isinstance(payload, str):
        cleaned = _URL_CRED_PATTERN.sub(r'\1***:***@', payload)
        if len(cleaned) > max_str_len:
            return cleaned[:max_str_len] + '...(truncated)'
        return cleaned
    return payload


def mask_raw_text(text, max_len=500):
    """Che các cặp khóa-giá trị nhạy cảm trong văn bản thô không phải JSON trước khi lưu log."""
    content = str(text or '')
    for key in ('password', 'secret', 'otp', 'sad', 'token', 'authorization', 'signature', 'api-key'):
        if key in content.lower():
            return '[Nội dung phản hồi thô có chứa từ khóa nhạy cảm đã được ẩn]'
    return sanitize_log_text(content, max_len=max_len)
