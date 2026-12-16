# -*- coding: utf-8 -*-
import ipaddress
import json
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlparse

import requests

from .th_crypto_helper import decrypt_esca_totp_aes_cbc, mask_raw_text, mask_sensitive_payload

VNPT_ERROR_MESSAGES = {
    'SP_CREDENTIAL_INVALID': 'Thông tin xác thực đối tác (SP ID / SP Password) không hợp lệ.',
    'CREDENTIAL_STATUS_INVALID': 'Trạng thái chứng thư số không hợp lệ hoặc đã bị thu hồi/tạm dừng.',
    'CREDENTIAL_NO_RESULT': 'Không tìm thấy chứng thư số VNPT SmartCA phù hợp trên hệ thống.',
    'USER_REJECTED': 'Người ký đã từ chối xác nhận ký trên ứng dụng VNPT SmartCA.',
    '4002': 'Người ký đã từ chối xác nhận ký trên ứng dụng VNPT SmartCA.',
    '4003': 'Phiên chờ xác nhận ký trên ứng dụng VNPT SmartCA đã hết hạn.',
    'EXPIRED': 'Phiên chờ xác nhận ký trên ứng dụng VNPT SmartCA đã hết hạn.',
    '41001': 'Dữ liệu đầu vào gửi sang VNPT SmartCA không hợp lệ.',
    '41002': 'Chứng thư số không tồn tại hoặc không thuộc quyền sở hữu của người dùng.',
    '41003': 'Mã xác thực OTP hoặc mật khẩu ký số eSeal không chính xác.',
    'OTP_INVALID': 'Mã OTP xác thực eSeal không chính xác hoặc đã hết cửa sổ 30 giây.',
    'INVALID_OTP': 'Mã OTP xác thực eSeal không chính xác hoặc đã hết cửa sổ 30 giây.',
    '1003': 'Mã OTP xác thực eSeal không chính xác. Vui lòng kiểm tra đồng bộ TOTP và giờ hệ thống.',
    '9010': 'Tài khoản eSeal đã tạm dừng quyền ký số tự động đối với ứng dụng.',
    '9011': 'Tài khoản eSeal đang chờ xác nhận liên kết ứng dụng trên VNPT SmartCA.',
    '50000': 'Xác thực giao dịch ký số VNPT SmartCA thất bại (Transaction authorize failed).',
    '62010': 'Định dạng dữ liệu ký gửi sang VNPT SmartCA không hợp lệ (chỉ hỗ trợ ký hash).',
}

TRANSIENT_CODES = {'OTP_INVALID', 'INVALID_OTP', '1003', '429', '500', '502', '503', '504', 'TIMEOUT', 'CONNECTION_ERROR'}
DEFAULT_ALLOWED_HOSTS = {
    'rmgateway.vnptit.vn',
    'gwsca.vnpt.vn',
    'smartca.vnpt.vn',
    'demorms.vnptit.vn',
}
_VN_TZ = timezone(timedelta(hours=7))


def _first_not_none(*values):
    """Trả về giá trị đầu tiên khác None và khác chuỗi rỗng (giữ nguyên số 0 và False)."""
    for val in values:
        if val is not None and val != '':
            return val
    return None


def validate_smartca_url(url, allowed_hosts=None):
    """Kiểm tra URL kết nối VNPT SmartCA dùng HTTPS, không chứa mật khẩu, không trỏ IP nội bộ và thuộc allow-list."""
    cleaned = (url or '').strip()
    if not cleaned:
        return ''
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != 'https' or not parsed.hostname:
        raise SmartCAPermanentError(
            'Đường dẫn kết nối SmartCA/TSA bắt buộc phải sử dụng giao thức https:// và tên miền hợp lệ.',
            code='INVALID_URL',
        )
    if parsed.username or parsed.password:
        raise SmartCAPermanentError(
            'Đường dẫn kết nối SmartCA/TSA không được phép chứa thông tin tài khoản/mật khẩu.',
            code='INVALID_URL',
        )
    host = parsed.hostname.lower().strip('.')
    if host in ('localhost', 'localhost.localdomain'):
        raise SmartCAPermanentError('Không cho phép kết nối tới máy chủ nội bộ (localhost).', code='INVALID_HOST')
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
            raise SmartCAPermanentError('Không cho phép kết nối trực tiếp tới địa chỉ IP nội bộ hoặc bảo lưu.', code='INVALID_HOST')
    except ValueError:
        pass

    whitelist = set(DEFAULT_ALLOWED_HOSTS)
    if allowed_hosts:
        for extra in allowed_hosts:
            item = str(extra or '').lower().strip().strip('.')
            if item:
                whitelist.add(item)
    if host not in whitelist and not any(host.endswith('.' + w) for w in whitelist):
        raise SmartCAPermanentError(
            f'Tên miền "{host}" không nằm trong danh sách tên miền VNPT SmartCA được phép kết nối.',
            code='HOST_NOT_ALLOWED',
        )
    return cleaned


class SmartCAError(Exception):
    """Ngoại lệ chung khi giao tiếp API VNPT SmartCA."""

    def __init__(self, message, code='SMARTCA_ERROR', http_status=0, raw_response=None):
        super().__init__(message)
        self.code = str(code or 'SMARTCA_ERROR')
        self.message = message
        self.http_status = http_status
        self.raw_response = raw_response


class SmartCATransientError(SmartCAError):
    """Lỗi tạm thời (lỗi mạng, timeout, HTTP 429/5xx, lệch cửa sổ TOTP) có thể thử lại tự động."""


class SmartCAPermanentError(SmartCAError):
    """Lỗi nghiệp vụ hoặc xác thực cố định (401/403/404, 41001..41003) không tự thử lại."""


def translate_vnpt_error(code, default_message=''):
    """Chuyển đổi mã lỗi từ cổng VNPT SmartCA sang thông báo tiếng Việt rõ nghĩa."""
    code_str = str(code or '').strip()
    if code_str in VNPT_ERROR_MESSAGES:
        return VNPT_ERROR_MESSAGES[code_str]
    code_upper = code_str.upper()
    for key, msg in VNPT_ERROR_MESSAGES.items():
        if not key.isdigit() and key in code_upper:
            return msg
    return default_message or f'Lỗi từ dịch vụ VNPT SmartCA (mã: {code_str or "không rõ"}).'


def _parse_iso_datetime(value):
    """Chuyển chuỗi thời gian từ phản hồi chứng thư VNPT sang đối tượng datetime naive UTC."""
    if not value:
        return False
    text = str(value).strip()
    try:
        iso_text = text[:-1] + '+00:00' if text.endswith('Z') else text
        dt = datetime.fromisoformat(iso_text)
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt.replace(tzinfo=_VN_TZ).astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        pass
    for fmt in (
        '%Y-%m-%dT%H:%M:%S.%fZ',
        '%Y-%m-%dT%H:%M:%SZ',
    ):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    for fmt in (
        '%Y-%m-%dT%H:%M:%S',
        '%Y-%m-%d %H:%M:%S',
        '%d/%m/%Y %H:%M:%S',
    ):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=_VN_TZ).astimezone(timezone.utc).replace(tzinfo=None)
        except ValueError:
            continue
    return False


class ThSmartCAClient:
    """Lớp gọi API VNPT SmartCA chuẩn 769 v3.0 cho cả luồng eSeal (Bên A) và App (Bên B)."""

    def __init__(self, base_url, esca_base_url, sp_id, sp_password, timeout=30, allowed_hosts=None):
        self.base_url = validate_smartca_url(base_url, allowed_hosts=allowed_hosts).rstrip('/')
        self.esca_base_url = validate_smartca_url(esca_base_url or base_url, allowed_hosts=allowed_hosts).rstrip('/')
        self.sp_id = sp_id
        self.sp_password = sp_password
        self.timeout = int(timeout or 30)
        self.session = requests.Session()
        self.last_request_masked = ''
        self.last_response_masked = ''

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def close(self):
        """Đóng phiên kết nối HTTP để giải phóng tài nguyên socket."""
        if self.session:
            self.session.close()

    @staticmethod
    def _extract_signatures_map(sig_list):
        """Chuẩn hóa danh sách chữ ký trả về từ VNPT thành từ điển theo doc_id."""
        signatures_by_doc = {}
        for item in (sig_list or []):
            if not isinstance(item, dict):
                continue
            doc_id = str(item.get('doc_id') or '')
            if doc_id:
                signatures_by_doc[doc_id] = {
                    'signature_value': item.get('signature_value') or item.get('signature') or '',
                    'timestamp_signature': item.get('timestamp_signature') or item.get('timestamp') or '',
                }
        return signatures_by_doc

    def _post_json(self, url, payload, allow_status_errors=False):
        """Thực hiện HTTP POST JSON, lưu nhật ký đã che bí mật và phân loại lỗi tạm thời/vĩnh viễn."""
        req_headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        self.last_request_masked = json.dumps(mask_sensitive_payload(payload), ensure_ascii=False)
        try:
            resp = self.session.post(
                url, json=payload, headers=req_headers,
                timeout=self.timeout, verify=True, allow_redirects=False,
            )
        except (requests.Timeout, requests.ConnectionError):
            self.last_response_masked = json.dumps({'error': 'connection_or_timeout'}, ensure_ascii=False)
            raise SmartCATransientError(
                'Không thể kết nối hoặc quá thời gian chờ phản hồi từ cổng VNPT SmartCA.',
                code='CONNECTION_ERROR',
                http_status=0,
            )
        except requests.RequestException:
            self.last_response_masked = json.dumps({'error': 'http_transport_error'}, ensure_ascii=False)
            raise SmartCATransientError(
                'Lỗi truyền tải HTTP tới cổng VNPT SmartCA.',
                code='HTTP_ERROR',
                http_status=0,
            )

        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {'raw_text': mask_raw_text(resp.text)}

        self.last_response_masked = json.dumps(mask_sensitive_payload(data), ensure_ascii=False)

        if resp.status_code in (429, 500, 502, 503, 504):
            raw_status_code = str(_first_not_none(data.get('status_code')) or '').strip()
            if raw_status_code in ('0', '200'):
                raw_status_code = ''
            err_code = str(_first_not_none(data.get('code'), data.get('message_code'), raw_status_code) or '').strip()
            detail_msg = str(_first_not_none(data.get('message'), data.get('title')) or '').strip()
            if err_code or detail_msg:
                effective_code = err_code or str(resp.status_code)
                err_msg = translate_vnpt_error(effective_code, detail_msg or f'Lỗi HTTP {resp.status_code}')
                if effective_code in TRANSIENT_CODES or 'OTP' in effective_code.upper():
                    raise SmartCATransientError(err_msg, code=effective_code, http_status=resp.status_code, raw_response=data)
                raise SmartCAPermanentError(err_msg, code=effective_code, http_status=resp.status_code, raw_response=data)
            raise SmartCATransientError(
                f'Cổng VNPT SmartCA tạm thời bận hoặc lỗi máy chủ (HTTP {resp.status_code}).',
                code=str(resp.status_code),
                http_status=resp.status_code,
                raw_response=data,
            )

        if resp.status_code in (401, 403, 404):
            err_code = str(_first_not_none(data.get('code'), data.get('message_code'), data.get('status_code'), resp.status_code))
            err_msg = translate_vnpt_error(err_code, data.get('message') or f'Lỗi HTTP {resp.status_code}')
            raise SmartCAPermanentError(err_msg, code=err_code, http_status=resp.status_code, raw_response=data)

        if resp.status_code >= 400:
            err_code = str(_first_not_none(data.get('code'), data.get('message_code'), data.get('status_code'), resp.status_code))
            detail_msg = data.get('message') or data.get('title') or f'Lỗi HTTP {resp.status_code}'
            if isinstance(data.get('errors'), dict):
                err_parts = [
                    f"{k}: {', '.join(str(x) for x in v) if isinstance(v, list) else v}"
                    for k, v in data['errors'].items()
                ]
                if err_parts:
                    detail_msg = f"{detail_msg} ({'; '.join(err_parts)})"
            err_msg = translate_vnpt_error(err_code, detail_msg)
            if err_code in TRANSIENT_CODES:
                raise SmartCATransientError(err_msg, code=err_code, http_status=resp.status_code, raw_response=data)
            raise SmartCAPermanentError(err_msg, code=err_code, http_status=resp.status_code, raw_response=data)

        if not allow_status_errors:
            status_val = data.get('status')
            code_val = str(data.get('code') or '')
            status_code_val = str(data.get('status_code') if data.get('status_code') is not None else '')
            is_status_failed = (status_val is False) or (
                isinstance(status_val, str) and status_val.lower() in ('error', 'failed')
            )
            effective_code = code_val or (
                status_code_val if status_code_val and status_code_val not in ('0', '200') else ''
            )
            if is_status_failed or (effective_code and effective_code not in ('0', '200', 'SUCCESS', 'sig_wait_for_user_confirm')):
                err_code = effective_code or str(data.get('message_code') or 'VNPT_ERROR')
                err_msg = translate_vnpt_error(err_code, data.get('message') or '')
                if err_code in TRANSIENT_CODES or 'OTP' in err_code.upper():
                    raise SmartCATransientError(err_msg, code=err_code, http_status=resp.status_code, raw_response=data)
                raise SmartCAPermanentError(err_msg, code=err_code, http_status=resp.status_code, raw_response=data)

        return data

    def get_certificates(self, user_id):
        """Lấy danh sách chứng thư số của tổ chức (eSeal) hoặc cá nhân (CCCD) qua v1/credentials/get_certificate."""
        url = f'{self.base_url}/v1/credentials/get_certificate'
        payload = {
            'sp_id': self.sp_id,
            'sp_password': self.sp_password,
            'user_id': str(user_id or '').strip(),
            'transaction_id': str(uuid.uuid4()),
        }
        data = self._post_json(url, payload)
        raw_certs = data.get('data')
        if isinstance(raw_certs, dict):
            raw_certs = raw_certs.get('user_certificates') or raw_certs.get('certificates') or [raw_certs]
        if not isinstance(raw_certs, list):
            raw_certs = data.get('user_certificates') or data.get('certificates') or []

        now = datetime.utcnow()
        certs = []
        for item in raw_certs:
            if not isinstance(item, dict):
                continue
            chain_obj = item.get('cert_chain') or item.get('chain') or item.get('chain_data') or {}
            cert_b64 = (
                item.get('cert_b64')
                or item.get('cert_data')
                or item.get('certificate')
                or (chain_obj.get('end_entity') if isinstance(chain_obj, dict) else '')
            )
            cert_chain = []
            if isinstance(chain_obj, dict):
                for key in ('ca', 'ca_cert', 'intermediate', 'root', 'root_cert', 'sub_ca', 'root_ca'):
                    if chain_obj.get(key):
                        cert_chain.append(chain_obj[key])
            elif isinstance(chain_obj, list):
                cert_chain = [c for c in chain_obj if c]

            raw_valid_from = item.get('valid_from') or item.get('cert_valid_from') or item.get('not_before')
            raw_valid_to = item.get('valid_to') or item.get('cert_valid_to') or item.get('not_after')
            valid_from = _parse_iso_datetime(raw_valid_from)
            valid_to = _parse_iso_datetime(raw_valid_to)
            raw_cert_status = _first_not_none(
                item.get('cert_status_code'), item.get('cert_status'), item.get('status'), 'valid'
            )
            status_str = str(raw_cert_status).strip().lower()
            is_active_status = status_str in ('valid', 'active', '0', 'good', 'issued', 'đang hoạt động')
            is_after_start = bool(valid_from and valid_from <= now) if raw_valid_from else True
            is_not_expired = bool(valid_to and valid_to >= now) if raw_valid_to else True
            certs.append({
                'serial_number': str(item.get('serial_number') or item.get('serial') or '').strip(),
                'subject': str(
                    item.get('subject')
                    or item.get('cert_subject')
                    or item.get('subject_dn')
                    or item.get('common_name')
                    or ''
                ),
                'issuer': str(item.get('issuer') or item.get('issuer_dn') or 'VNPT Certification Authority'),
                'valid_to': valid_to,
                'is_valid': bool(is_active_status and is_after_start and is_not_expired),
                'cert_b64': cert_b64 or '',
                'cert_chain_b64': cert_chain,
                'raw_status': str(_first_not_none(item.get('cert_status'), item.get('cert_status_code')) or ''),
                'raw_valid_from': str(raw_valid_from or ''),
                'raw_valid_to': str(raw_valid_to or ''),
                'raw_keys': sorted(item.keys()),
            })
        return certs

    @staticmethod
    def _normalize_sign_files(sign_files):
        """Chuẩn hóa danh sách tài liệu ký theo đúng cấu trúc sign_files của VNPT SmartCA."""
        normalized = []
        for item in (sign_files or []):
            if not isinstance(item, dict):
                continue
            normalized.append({
                'data_to_be_signed': item.get('data_to_be_signed') or '',
                'doc_id': item.get('doc_id') or '',
                'file_type': item.get('file_type') or 'pdf',
                'sign_type': item.get('sign_type') or 'hash',
            })
        return normalized

    def sign_eseal_batch(self, user_id, password, cert_serial, sign_files, otp, transaction_id=None):
        """Thực hiện quy trình 2 bước ký lô eSeal: gọi v2/signatures/sign (kèm TOTP) lấy SAD rồi gọi v2/signatures/confirm."""
        sign_url = f'{self.base_url}/v2/signatures/sign'
        sign_payload = {
            'sp_id': self.sp_id,
            'sp_password': self.sp_password,
            'user_id': str(user_id or '').strip(),
            'password': password,
            'otp': str(otp or '').strip(),
            'serial_number': cert_serial,
            'sign_files': self._normalize_sign_files(sign_files),
        }
        if transaction_id:
            sign_payload['transaction_id'] = transaction_id

        sign_resp = self._post_json(sign_url, sign_payload)
        sign_data = sign_resp.get('data') if isinstance(sign_resp.get('data'), dict) else sign_resp
        sad = sign_data.get('sad') or sign_resp.get('sad') or ''
        vnpt_tx_id = sign_data.get('transaction_id') or sign_resp.get('transaction_id') or transaction_id or ''
        tran_code = sign_data.get('tran_code') or sign_resp.get('tran_code') or ''
        if not sad or not vnpt_tx_id:
            raise SmartCAPermanentError(
                'Phản hồi bước 1 ký eSeal từ VNPT thiếu mã SAD hoặc mã giao dịch.',
                code='MISSING_SAD',
                raw_response=sign_resp,
            )

        confirm_url = f'{self.base_url}/v2/signatures/confirm'
        confirm_payload = {
            'sp_id': self.sp_id,
            'sp_password': self.sp_password,
            'user_id': str(user_id or '').strip(),
            'password': password,
            'transaction_id': vnpt_tx_id,
            'sad': sad,
        }
        confirm_resp = self._post_json(confirm_url, confirm_payload)
        confirm_data = confirm_resp.get('data') if isinstance(confirm_resp.get('data'), dict) else confirm_resp
        sig_list = (
            confirm_data.get('signatures')
            or confirm_resp.get('signatures')
            or confirm_data.get('sign_files')
            or []
        )
        return {
            'transaction_id': vnpt_tx_id,
            'tran_code': tran_code,
            'signatures': self._extract_signatures_map(sig_list),
        }

    def sign_ctv_hash(self, user_id, cert_serial, doc_id, hash_hex, file_name, transaction_id, tran_desc=None):
        """Gửi yêu cầu ký số hash cho Bên B qua v1/signatures/sign để đẩy thông báo xác nhận lên App SmartCA."""
        url = f'{self.base_url}/v1/signatures/sign'
        payload = {
            'sp_id': self.sp_id,
            'sp_password': self.sp_password,
            'user_id': str(user_id or '').strip(),
            'serial_number': cert_serial,
            'transaction_id': transaction_id,
            'transaction_desc': tran_desc or f'Ký hợp đồng CTV {file_name}',
            'sign_files': self._normalize_sign_files([
                {
                    'doc_id': doc_id,
                    'data_to_be_signed': hash_hex,
                    'file_type': 'pdf',
                    'sign_type': 'hash',
                }
            ]),
        }
        resp = self._post_json(url, payload)
        data = resp.get('data') if isinstance(resp.get('data'), dict) else resp
        return {
            'transaction_id': data.get('transaction_id') or resp.get('transaction_id') or transaction_id,
            'tran_code': data.get('tran_code') or resp.get('tran_code') or '',
            'status': data.get('status') or resp.get('status') or 'sig_wait_for_user_confirm',
        }

    def get_sign_status(self, transaction_id):
        """Truy vấn trạng thái thực tế của giao dịch ký số Bên B qua v1/signatures/sign/{transaction_id}/status."""
        safe_tx_id = quote(str(transaction_id or '').strip(), safe='')
        url = f'{self.base_url}/v1/signatures/sign/{safe_tx_id}/status'
        payload = {
            'sp_id': self.sp_id,
            'sp_password': self.sp_password,
            'transaction_id': str(transaction_id or '').strip(),
        }
        resp = self._post_json(url, payload, allow_status_errors=True)
        data = resp.get('data') if isinstance(resp.get('data'), dict) else resp
        raw_status_val = _first_not_none(data.get('tran_status'), data.get('status'), resp.get('status'))
        raw_status = '' if raw_status_val is None else str(raw_status_val).strip().lower()
        raw_msg_val = _first_not_none(data.get('message'), resp.get('message'))
        raw_msg = '' if raw_msg_val is None else str(raw_msg_val).strip().lower()
        err_code_val = _first_not_none(data.get('error_code'), data.get('code'), resp.get('code'))
        err_code = '' if err_code_val is None else str(err_code_val).strip()
        if err_code in ('0', '200', 'SUCCESS', 'PENDING', 'sig_wait_for_user_confirm'):
            err_code = ''
        status_code_val = _first_not_none(resp.get('status_code'), data.get('status_code'))

        sig_list = data.get('signatures') or resp.get('signatures') or []
        signatures_by_doc = self._extract_signatures_map(sig_list)

        if raw_status in ('success', 'signed', 'completed', '1', 'done') or signatures_by_doc or raw_msg == 'success':
            norm_status = 'signed'
        elif raw_status in ('rejected', 'user_rejected', 'cancel', '4002') or err_code in ('4002', 'USER_REJECTED'):
            norm_status = 'rejected'
        elif raw_status in ('expired', 'timeout', '4003') or err_code in ('4003', 'EXPIRED'):
            norm_status = 'expired'
        elif (
            raw_status in ('waiting', 'sig_wait_for_user_confirm', 'pending', 'processing', '0')
            or raw_msg in ('waiting', 'sig_wait_for_user_confirm', 'pending', 'processing')
            or str(err_code_val or '').strip() == 'sig_wait_for_user_confirm'
            or (str(status_code_val) == '200' and not err_code)
        ):
            norm_status = 'waiting'
        else:
            norm_status = 'failed'

        err_msg = translate_vnpt_error(err_code, data.get('message') or '') if err_code else ''
        return {
            'status': norm_status,
            'signatures': signatures_by_doc,
            'error_code': err_code,
            'error_message': err_msg,
        }

    def request_totp_link(self, user_id, password, serial_number, transaction_id=None):
        """Gửi yêu cầu liên kết đồng bộ TOTP bước 1 tới esca/v2/third_party/request_link."""
        tx_id = str(transaction_id or uuid.uuid4()).strip()
        url = f'{self.esca_base_url}/esca/v2/third_party/request_link'
        payload = {
            'sp_id': self.sp_id,
            'sp_password': self.sp_password,
            'user_id': str(user_id or '').strip(),
            'password': password,
            'serial_number': str(serial_number or '').strip(),
            'transaction_id': tx_id,
        }
        resp = self._post_json(url, payload)
        data = resp.get('data') if isinstance(resp.get('data'), dict) else resp
        return {
            'transaction_id': str(data.get('tran_id') or data.get('transaction_id') or tx_id).strip(),
            'tran_code': str(data.get('tran_code') or resp.get('tran_code') or '').strip(),
            'raw': resp,
        }

    def sync_totp_linked(self, user_id, password, serial_number, transaction_id):
        """Đồng bộ khóa bí mật TOTP bước 2 qua esca/v2/third_party/sync_data_linked và giải mã AES-CBC."""
        url = f'{self.esca_base_url}/esca/v2/third_party/sync_data_linked'
        payload = {
            'sp_id': self.sp_id,
            'sp_password': self.sp_password,
            'user_id': str(user_id or '').strip(),
            'password': password,
            'serial_number': str(serial_number or '').strip(),
            'transaction_id': str(transaction_id or '').strip(),
        }
        resp = self._post_json(url, payload)
        data = resp.get('data') if isinstance(resp.get('data'), dict) else resp
        encrypted_totp = (
            data.get('totp')
            or resp.get('totp')
            or data.get('totp_secret_encrypted')
            or data.get('secret_key')
            or data.get('totp_secret')
            or resp.get('totp_secret')
            or ''
        )
        if not encrypted_totp:
            raise SmartCAPermanentError(
                'Phản hồi đồng bộ TOTP từ VNPT không chứa dữ liệu khóa bí mật.',
                code='TOTP_EMPTY',
                raw_response=resp,
            )
        return decrypt_esca_totp_aes_cbc(encrypted_totp, self.sp_password)
