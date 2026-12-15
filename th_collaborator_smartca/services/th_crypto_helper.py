# -*- coding: utf-8 -*-
import base64
import binascii
import hashlib
import hmac
import os
import struct
import time

from cryptography.fernet import Fernet, InvalidToken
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
}


def get_master_key():
    """Đọc khóa mã hóa Fernet từ tham số smartca_encryption_key trong odoo.conf hoặc biến môi trường TH_SMARTCA_ENC_KEY."""
    raw_key = config.get('smartca_encryption_key') or os.environ.get('TH_SMARTCA_ENC_KEY')
    if not raw_key:
        raise UserError(_(
            'Chưa cấu hình khóa mã hóa SmartCA. Vui lòng sinh khóa Fernet và khai báo '
            '"smartca_encryption_key" trong odoo.conf hoặc biến môi trường "TH_SMARTCA_ENC_KEY".'
        ))
    key_bytes = raw_key.strip().encode('utf-8')
    try:
        Fernet(key_bytes)
    except Exception:
        raise UserError(_(
            'Khóa mã hóa SmartCA (smartca_encryption_key / TH_SMARTCA_ENC_KEY) không đúng định dạng Fernet hợp lệ.'
        ))
    return key_bytes


def is_encrypted(value):
    """Kiểm tra chuỗi giá trị đã được mã hóa với tiền tố enc:v1: hay chưa."""
    return isinstance(value, str) and value.startswith(ENC_PREFIX)


def encrypt_secret(value):
    """Mã hóa chuỗi bí mật bằng Fernet và gắn tiền tố nhận diện enc:v1: trước khi lưu PostgreSQL."""
    if not value:
        return False
    if is_encrypted(value):
        return value
    fernet = Fernet(get_master_key())
    token = fernet.encrypt(str(value).encode('utf-8')).decode('utf-8')
    return f'{ENC_PREFIX}{token}'


def decrypt_secret(value):
    """Giải mã chuỗi bí mật đã lưu trong PostgreSQL về dạng văn bản gốc trong bộ nhớ."""
    if not value:
        return ''
    if not is_encrypted(value):
        return str(value)
    fernet = Fernet(get_master_key())
    raw_token = value[len(ENC_PREFIX):].encode('utf-8')
    try:
        return fernet.decrypt(raw_token).decode('utf-8')
    except InvalidToken:
        raise UserError(_(
            'Không thể giải mã thông tin bí mật VNPT SmartCA. Vui lòng kiểm tra lại khóa '
            '"smartca_encryption_key" trong cấu hình máy chủ.'
        ))


def generate_totp(secret_b32, time_step=30, digits=6, for_time=None):
    """Sinh mã OTP 6 chữ số theo chuẩn RFC 6238 (SHA-1, bước 30 giây) từ khóa bí mật Base32."""
    if not secret_b32:
        raise UserError(_('Chưa có khóa bí mật TOTP để sinh mã xác thực eSeal.'))
    cleaned = ''.join(str(secret_b32).strip().split()).upper()
    pad_len = (-len(cleaned)) % 8
    if pad_len:
        cleaned += '=' * pad_len
    try:
        key = base64.b32decode(cleaned, casefold=True)
    except Exception as exc:
        raise UserError(_('Khóa bí mật TOTP không đúng định dạng Base32: %s') % str(exc))

    timestamp = int(time.time() if for_time is None else for_time)
    counter = timestamp // int(time_step)
    msg = struct.pack('>Q', counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    otp_val = code_int % (10 ** int(digits))
    return str(otp_val).zfill(int(digits))


def _is_valid_base32_secret(text):
    """Kiểm tra chuỗi giải mã có đúng định dạng Base32 của khóa bí mật TOTP hay không."""
    cleaned = ''.join(str(text or '').strip().split()).upper()
    if len(cleaned) < 8 or len(cleaned) > 128:
        return False
    pad_len = (-len(cleaned)) % 8
    try:
        decoded = base64.b32decode(cleaned + ('=' * pad_len), casefold=True)
        return len(decoded) >= 5
    except (binascii.Error, ValueError):
        return False


def decrypt_esca_totp_aes_cbc(encrypted_b64, sp_password):
    """Giải mã dữ liệu TOTP nhận từ API esca/v2/third_party/sync_data_linked bằng AES-CBC theo sp_password."""
    if not encrypted_b64 or not sp_password:
        raise UserError(_('Thiếu dữ liệu mã hóa TOTP hoặc mật khẩu đối tác SP để giải mã.'))

    try:
        raw_bytes = base64.b64decode(encrypted_b64.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise UserError(_('Dữ liệu mã hóa TOTP từ VNPT không đúng định dạng Base64.'))
    pwd_bytes = str(sp_password).encode('utf-8')
    key_candidates = [
        hashlib.sha256(pwd_bytes).digest()[:16],
        hashlib.sha256(pwd_bytes).digest(),
        pwd_bytes.ljust(16, b'\x00')[:16],
        pwd_bytes.ljust(32, b'\x00')[:32],
    ]
    iv_zero = b'\x00' * 16

    for key in key_candidates:
        for iv, ct in ((iv_zero, raw_bytes), (raw_bytes[:16], raw_bytes[16:])):
            if not ct or len(ct) % 16 != 0:
                continue
            try:
                cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
                decryptor = cipher.decryptor()
                padded = decryptor.update(ct) + decryptor.finalize()
                unpadder = sym_padding.PKCS7(128).unpadder()
                plain = unpadder.update(padded) + unpadder.finalize()
                text = plain.decode('utf-8').strip()
                if text and _is_valid_base32_secret(text):
                    return text
            except Exception:
                continue

    raise UserError(_(
        'Không giải mã được bí mật TOTP từ VNPT bằng AES-CBC. '
        'Vui lòng kiểm tra lại sp_password hoặc định dạng dữ liệu đồng bộ từ VNPT.'
    ))


def mask_sensitive_payload(payload):
    """Che toàn bộ giá trị nhạy cảm (mật khẩu, OTP, SAD, token) trước khi lưu nhật ký giao dịch."""
    if isinstance(payload, dict):
        masked = {}
        for k, v in payload.items():
            key_lower = str(k).lower()
            if key_lower in SENSITIVE_KEYS or any(s in key_lower for s in ('password', 'secret', 'otp', 'sad')):
                masked[k] = '***' if v else ''
            else:
                masked[k] = mask_sensitive_payload(v)
        return masked
    if isinstance(payload, list):
        return [mask_sensitive_payload(item) for item in payload]
    return payload


def mask_raw_text(text, max_len=500):
    """Che các cặp khóa-giá trị nhạy cảm trong văn bản thô không phải JSON trước khi lưu log."""
    content = str(text or '')[:max_len]
    for key in ('password', 'secret', 'otp', 'sad', 'token', 'authorization'):
        if key in content.lower():
            return '[Nội dung phản hồi thô có chứa từ khóa nhạy cảm đã được ẩn]'
    return content
