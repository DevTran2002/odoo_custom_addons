# -*- coding: utf-8 -*-
import hmac
import json
import logging
import time
import uuid
from datetime import timedelta
from urllib.parse import quote

from odoo import _, fields, http
from odoo.http import content_disposition, request

from ..models.th_collaborator_sign_transaction import ACTIVE_TX_STATES
from ..services import th_crypto_helper
from ..services.pdf import th_pdf_service
from ..services.th_smartca_client import SmartCAError

_logger = logging.getLogger(__name__)

MAX_VERIFY_ATTEMPTS = 5
VERIFY_LOCK_SECONDS = 900
VERIFY_SESSION_TTL_SECONDS = 1800
_VERIFY_ATTEMPTS_CACHE = {}


class ThSmartCAController(http.Controller):
    """Điều phối cổng ký số VNPT SmartCA cho Cộng tác viên (Bên B) và tiếp nhận Push Webhook."""

    def _get_contract_by_token(self, token):
        """Tìm bản ghi hợp đồng theo token truy cập cổng ký công khai (dùng sudo cho cổng public)."""
        Contract = request.env['th.collaborator.contract'].sudo()
        if not token or len(token) < 20:
            return Contract.browse()
        return Contract.search([('th_access_token', '=', token)], limit=1)

    def _get_company_signed_pdf_bytes(self, contract):
        """Lấy nội dung nhị phân của tệp PDF bản công ty đã ký số (company_signed)."""
        doc = contract.th_document_ids.filtered(lambda d: d.th_document_type == 'company_signed')[:1]
        if doc and doc.th_attachment_id and doc.th_attachment_id.raw:
            return doc.th_attachment_id.raw
        if contract.th_company_sign_state == 'signed' and contract.th_company_attachment_ids:
            pdf_att = contract.th_company_attachment_ids.filtered(
                lambda a: (a.mimetype == 'application/pdf') or (a.name or '').lower().endswith('.pdf')
            )[:1]
            if pdf_att and pdf_att.raw:
                return pdf_att.raw
        return False

    def _get_active_waiting_tx(self, contract):
        """Tìm giao dịch Bên B đang ở trạng thái chờ xác nhận App còn hiệu lực."""
        TxModel = request.env['th.collaborator.sign.transaction'].sudo()
        tx = TxModel.search([
            ('th_contract_id', '=', contract.id),
            ('th_sign_side', '=', 'ctv'),
            ('state', '=', 'waiting_confirm'),
        ], limit=1)
        if tx and tx.th_expired_at and fields.Datetime.now() < tx.th_expired_at:
            return tx
        return TxModel.browse()

    def _get_verified_cccd_from_session(self, contract_id):
        """Kiểm tra và trả về số CCCD đã xác thực trong phiên còn hiệu lực TTL."""
        data = request.session.get(f'smartca_verified_{contract_id}')
        if not isinstance(data, dict):
            return False
        cccd = data.get('cccd')
        ts = float(data.get('ts') or 0.0)
        if not cccd or (time.time() - ts) > VERIFY_SESSION_TTL_SECONDS:
            request.session.pop(f'smartca_verified_{contract_id}', None)
            return False
        return cccd

    def _th_find_ctv_tx(self, contract, transaction_id=''):
        """Tìm giao dịch ký số Bên B của hợp đồng (dùng sudo cho cổng ký công khai đã xác thực phiên)."""
        TxModel = request.env['th.collaborator.sign.transaction'].sudo()
        domain = [('th_contract_id', '=', contract.id), ('th_sign_side', '=', 'ctv')]
        if transaction_id:
            domain.append(('th_transaction_id', '=', transaction_id))
        return TxModel.search(domain, limit=1)

    def _th_create_ctv_tx_and_attachment(self, contract, config, vals, prepared_bytes, doc_id):
        """Khởi tạo giao dịch ký số Bên B kèm tệp PDF tạm (dùng sudo sau khi đã xác thực token và phiên CCCD)."""
        TxModel = request.env['th.collaborator.sign.transaction'].sudo()
        tx = TxModel.create(vals)
        att = request.env['ir.attachment'].sudo().create({
            'name': f'prepared_ctv_{doc_id}.pdf',
            'raw': prepared_bytes,
            'mimetype': 'application/pdf',
            'res_model': tx._name,
            'res_id': tx.id,
        })
        tx.write({'th_prepared_attachment_id': att.id})
        return tx, TxModel

    def _th_find_waiting_tx_by_vnpt_id(self, vnpt_tx_id):
        """Tìm giao dịch Bên B đang chờ xác nhận App theo mã giao dịch VNPT (dùng sudo cho webhook đã xác thực token)."""
        return request.env['th.collaborator.sign.transaction'].sudo().search([
            ('th_transaction_id', '=', str(vnpt_tx_id).strip()),
            ('th_sign_side', '=', 'ctv'),
            ('state', '=', 'waiting_confirm'),
        ], limit=1)

    @staticmethod
    def _th_safe_public_sign_error(exc):
        """Chuyển lỗi VNPT SmartCA sang thông báo an toàn cho CTV, không lộ chi tiết cấu hình đối tác."""
        if exc.code in ('SP_CREDENTIAL_INVALID', 'INVALID_URL', 'INVALID_HOST', 'HOST_NOT_ALLOWED'):
            return _('Hệ thống ký số tạm thời gián đoạn cấu hình. Vui lòng liên hệ cán bộ phụ trách.')
        if exc.code in ('401', '403', '500', '502', '503', '504', 'CONNECTION_ERROR', 'HTTP_ERROR'):
            return _('Không thể kết nối dịch vụ ký số VNPT SmartCA lúc này. Vui lòng thử lại sau ít phút.')
        return exc.message or _('Không thể thực hiện thao tác ký số lúc này.')

    @http.route('/th_collaborator/smartca/sign/<string:token>', type='http', auth='public', website=True, methods=['GET'])
    def render_smartca_sign_page(self, token, **kwargs):
        """Hiển thị trang ký số trực tuyến VNPT SmartCA cho Cộng tác viên."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return request.not_found()

        config = request.env['th.collaborator.smartca.config']._get_active_config()
        has_company_signed = bool(self._get_company_signed_pdf_bytes(contract))
        is_cancelled = contract.state == 'cancel'
        is_completed = (contract.state == 'close') or (not is_cancelled and contract.th_ctv_sign_state == 'signed')
        is_blocked_state = (not is_completed) and (contract.state in ('draft', 'submitted', 'pending_sign'))

        is_verified = bool(self._get_verified_cccd_from_session(contract.id))
        values = {
            'token': token,
            'contract': contract,
            'profile': contract.th_collaborator_id,
            'smartca_enabled': bool(config),
            'has_company_signed': has_company_signed,
            'is_cancelled': is_cancelled,
            'is_completed': is_completed,
            'is_blocked_state': is_blocked_state,
            'is_verified': is_verified,
            'confirm_timeout_sec': int(config.th_ctv_confirm_timeout_sec or 299) if config else 299,
            'upload_url': f'/th_collaborator/upload/{token}',
            'pdf_preview_url': f'/web/static/lib/pdfjs/web/viewer.html?file={quote(f"/th_collaborator/smartca/pdf/{token}", safe="")}' if is_verified else '',
        }
        return request.render('th_collaborator_smartca.th_smartca_sign_portal_template', values)

    @http.route('/th_collaborator/smartca/pdf/<string:token>', type='http', auth='public', methods=['GET'])
    def stream_contract_pdf(self, token, download=False, **kwargs):
        """Truyền tệp PDF hợp đồng (ưu tiên bản hoàn tất, sau đó bản công ty đã ký) sau khi đã xác thực định danh."""
        contract = self._get_contract_by_token(token)
        if not contract or contract.state in ('draft', 'cancel'):
            return request.not_found()

        if not self._get_verified_cccd_from_session(contract.id):
            return request.make_response(
                _('Vui lòng xác thực Số điện thoại và Số CCCD trước khi xem hoặc tải hợp đồng.'),
                headers=[
                    ('Content-Type', 'text/plain; charset=utf-8'),
                    ('Cache-Control', 'no-store, private'),
                ],
                status=403,
            )

        pdf_bytes = False
        filename = f'{contract.th_code or contract.id}.pdf'
        if contract.th_final_attachment_id and contract.th_final_attachment_id.raw:
            pdf_bytes = contract.th_final_attachment_id.raw
            filename = contract.th_final_attachment_id.name or filename
        else:
            pdf_bytes = self._get_company_signed_pdf_bytes(contract)

        if not pdf_bytes:
            return request.not_found()

        disposition = content_disposition(filename)
        if not download:
            disposition = disposition.replace('attachment;', 'inline;', 1)
        return request.make_response(
            pdf_bytes,
            headers=[
                ('Content-Type', 'application/pdf'),
                ('Content-Length', len(pdf_bytes)),
                ('Content-Disposition', disposition),
                ('Cache-Control', 'no-store, private'),
                ('X-Content-Type-Options', 'nosniff'),
            ],
        )

    @http.route('/th_collaborator/smartca/verify_identity/<string:token>', type='json', auth='public', methods=['POST'])
    def verify_ctv_identity(self, token, phone='', cccd='', **kwargs):
        """Xác thực SĐT và số CCCD của CTV trước khi tra cứu chứng thư số VNPT SmartCA."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return {'ok': False, 'error': _('Không tìm thấy hợp đồng hợp lệ.')}
        if contract.state == 'cancel':
            return {'ok': False, 'error': _('Hợp đồng này đã bị hủy.')}
        is_completed = (contract.state == 'close') or (contract.th_ctv_sign_state == 'signed')
        if (not is_completed) and contract.state in ('draft', 'submitted', 'pending_sign'):
            return {'ok': False, 'error': _('Hợp đồng hiện không ở trạng thái cho phép ký số.')}
        has_final_pdf = bool(contract.th_final_attachment_id and contract.th_final_attachment_id.raw)
        if not self._get_company_signed_pdf_bytes(contract) and not (is_completed and has_final_pdf):
            return {'ok': False, 'error': _('Hợp đồng chưa hoàn tất chữ ký số Bên A (Công ty).')}

        now_ts = time.time()
        expired_keys = [
            k for k, v in list(_VERIFY_ATTEMPTS_CACHE.items())
            if (now_ts - float(v.get('last_ts') or 0.0)) > VERIFY_LOCK_SECONDS
        ]
        for k in expired_keys:
            _VERIFY_ATTEMPTS_CACHE.pop(k, None)

        attempt_info = _VERIFY_ATTEMPTS_CACHE.get(contract.id)
        if attempt_info and attempt_info['count'] >= MAX_VERIFY_ATTEMPTS:
            return {'ok': False, 'error': _('Bạn đã nhập sai thông tin định danh quá 5 lần. Vui lòng thử lại sau 15 phút.')}

        profile = contract.th_collaborator_id
        norm_phone = profile._normalize_phone(phone)
        expected_phone = profile._normalize_phone(contract.th_phone or profile.th_phone)
        input_cccd = (cccd or '').strip()
        expected_cccd = (profile.th_identification_id or '').strip()

        phone_ok = bool(
            norm_phone and expected_phone
            and hmac.compare_digest(norm_phone.encode('utf-8'), expected_phone.encode('utf-8'))
        )
        cccd_ok = bool(
            input_cccd and expected_cccd
            and hmac.compare_digest(input_cccd.encode('utf-8'), expected_cccd.encode('utf-8'))
        )
        if not phone_ok or not cccd_ok:
            prev_count = attempt_info['count'] if attempt_info else 0
            _VERIFY_ATTEMPTS_CACHE[contract.id] = {'count': prev_count + 1, 'last_ts': now_ts}
            return {
                'ok': False,
                'error': _('Số điện thoại hoặc số CCCD không khớp với hồ sơ hợp đồng.'),
            }

        _VERIFY_ATTEMPTS_CACHE.pop(contract.id, None)
        request.session[f'smartca_verified_{contract.id}'] = {'cccd': input_cccd, 'ts': now_ts}

        if is_completed:
            return {'ok': True, 'is_completed': True}

        config = request.env['th.collaborator.smartca.config']._get_active_config()
        if not config:
            return {'ok': True, 'smartca_disabled': True}

        waiting_tx = self._get_active_waiting_tx(contract)
        waiting_info = None
        if waiting_tx:
            remaining = max(0, int((waiting_tx.th_expired_at - fields.Datetime.now()).total_seconds()))
            waiting_info = {
                'transaction_id': waiting_tx.th_transaction_id,
                'doc_id': waiting_tx.th_doc_id,
                'remaining_seconds': remaining,
            }

        try:
            with config._build_client() as client:
                certs = client.get_certificates(input_cccd)
        except SmartCAError as exc:
            if exc.code in ('CREDENTIAL_NO_RESULT', '404'):
                return {
                    'ok': True,
                    'has_cert': False,
                    'certificates': [],
                    'waiting_tx': waiting_info,
                    'message': exc.message,
                }
            return {'ok': False, 'error': self._th_safe_public_sign_error(exc)}

        valid_certs = [c for c in certs if c.get('is_valid')]
        cert_items = [
            {
                'serial_number': c['serial_number'],
                'subject': c['subject'],
                'valid_to': c['valid_to'].strftime('%d/%m/%Y') if c.get('valid_to') else '',
            }
            for c in valid_certs
        ]

        return {
            'ok': True,
            'has_cert': bool(cert_items),
            'certificates': cert_items,
            'waiting_tx': waiting_info,
            'message': '' if cert_items else _('Tài khoản CCCD này chưa có chứng thư số VNPT SmartCA còn hiệu lực.'),
        }

    @http.route('/th_collaborator/smartca/initiate_sign/<string:token>', type='json', auth='public', methods=['POST'])
    def initiate_ctv_sign(self, token, serial_number='', **kwargs):
        """Khởi tạo phiên ký số Bên B trên VNPT SmartCA, khóa phiên chờ và hẹn giờ job đối soát."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return {'ok': False, 'error': _('Không tìm thấy hợp đồng hợp lệ.')}

        verified_cccd = self._get_verified_cccd_from_session(contract.id)
        if not verified_cccd:
            return {'ok': False, 'error': _('Phiên xác thực đã hết hạn. Vui lòng xác thực lại SĐT và số CCCD.')}

        if contract.state == 'cancel':
            return {'ok': False, 'error': _('Hợp đồng này đã bị hủy.')}
        if contract.state == 'close' or contract.th_ctv_sign_state == 'signed':
            return {'ok': False, 'error': _('Hợp đồng này đã hoàn tất ký số trước đó.')}
        if contract.state in ('draft', 'submitted', 'pending_sign'):
            return {'ok': False, 'error': _('Hợp đồng hiện không ở trạng thái cho phép ký số.')}

        config = request.env['th.collaborator.smartca.config']._get_active_config()
        if not config:
            return {'ok': False, 'error': _('Hệ thống chưa kích hoạt cấu hình kết nối VNPT SmartCA.')}

        TxModel = request.env['th.collaborator.sign.transaction'].sudo()
        if not TxModel._th_try_advisory_lock(contract.id, 'ctv'):
            return {'ok': False, 'error': _('Yêu cầu ký số đang được xử lý, vui lòng đợi vài giây.')}

        waiting_tx = self._get_active_waiting_tx(contract)
        if waiting_tx:
            remaining = max(0, int((waiting_tx.th_expired_at - fields.Datetime.now()).total_seconds()))
            return {
                'ok': True,
                'transaction_id': waiting_tx.th_transaction_id,
                'doc_id': waiting_tx.th_doc_id,
                'remaining_seconds': remaining,
            }

        stale_active = TxModel.search([
            ('th_contract_id', '=', contract.id),
            ('th_sign_side', '=', 'ctv'),
            ('state', 'in', ACTIVE_TX_STATES),
        ])
        for stx in stale_active:
            if stx.state == 'waiting_confirm':
                final_state = stx._th_verify_and_finalize_ctv_tx(confirm_method='polling')
                if final_state == 'signed':
                    return {'ok': False, 'error': _('Hợp đồng này vừa hoàn tất ký số thành công. Vui lòng tải lại trang.')}
            if stx.state in ACTIVE_TX_STATES:
                stx._th_cleanup_prepared_attachment()
                stx.write({
                    'state': 'expired',
                    'th_error_code': '4003',
                    'th_error_message': _('Phiên chờ ký trước đó đã hết hạn.'),
                    'th_completed_at': fields.Datetime.now(),
                })

        company_pdf = self._get_company_signed_pdf_bytes(contract)
        if not company_pdf:
            return {'ok': False, 'error': _('Hợp đồng chưa có bản công ty đã ký số (company_signed).')}

        try:
            existing_sigs = th_pdf_service.verify_pdf_signatures(company_pdf)
        except Exception:
            return {'ok': False, 'error': _('Không thể kiểm tra chữ ký số Bên A trên tệp PDF.')}

        sig_a = next((s for s in existing_sigs if s.get('field_name') == th_pdf_service.FIELD_NAME_COMPANY), None)
        if not sig_a or not sig_a.get('intact') or not sig_a.get('valid'):
            return {'ok': False, 'error': _('Chữ ký số Bên A trên hợp đồng không còn nguyên vẹn, không thể ký tiếp.')}

        try:
            with config._build_client() as client:
                certs = client.get_certificates(verified_cccd)
        except SmartCAError as exc:
            return {'ok': False, 'error': self._th_safe_public_sign_error(exc)}

        valid_certs = [c for c in certs if c.get('is_valid')]
        if not valid_certs:
            return {'ok': False, 'error': _('Không tìm thấy chứng thư số VNPT SmartCA còn hiệu lực cho CCCD này.')}

        chosen_cert = next((c for c in valid_certs if c.get('serial_number') == serial_number), None) or valid_certs[0]
        if not chosen_cert.get('cert_b64'):
            return {'ok': False, 'error': _('Chứng thư số trả về từ VNPT thiếu dữ liệu X.509.')}

        try:
            fallback_cfg = contract._th_get_smartca_fallback_box_config(config)
            boxes = th_pdf_service.locate_signature_boxes(company_pdf, fallback_config=fallback_cfg, sides=('ctv',))
            signer_meta = {
                'side': 'ctv',
                'field_name': th_pdf_service.FIELD_NAME_CTV,
                'signer_name': contract.th_collaborator_id.name or chosen_cert.get('subject') or 'Cộng tác viên',
                'issuer_name': chosen_cert.get('issuer') or 'VNPT SmartCA',
                'reason': _('CTV ký số hợp đồng %s') % (contract.th_code or ''),
            }
            prepared_bytes, second_hash_hex, sign_context = th_pdf_service.prepare_signature_field(
                company_pdf,
                boxes['ctv'],
                chosen_cert['cert_b64'],
                signer_meta=signer_meta,
            )
        except Exception:
            _logger.exception('Lỗi chuẩn bị vùng chữ ký PDF Bên B cho HĐ %s', contract.id)
            return {'ok': False, 'error': _('Không thể chuẩn bị vùng chữ ký PDF Bên B. Vui lòng liên hệ quản trị viên.')}

        tx_uuid = str(uuid.uuid4())
        doc_id = f'DOCB-{contract.id}-{uuid.uuid4().hex[:8].upper()}'
        file_name = f'{contract.th_code or contract.id}.pdf'

        tx, TxModel = self._th_create_ctv_tx_and_attachment(
            contract,
            config,
            {
                'th_contract_id': contract.id,
                'th_draft_id': contract.th_draft_id.id if contract.th_draft_id else False,
                'th_config_id': config.id,
                'th_transaction_id': tx_uuid,
                'th_doc_id': doc_id,
                'th_sign_side': 'ctv',
                'th_environment': config.th_environment,
                'th_signer_uid': verified_cccd,
                'th_cert_serial': chosen_cert.get('serial_number'),
                'th_cert_subject': chosen_cert.get('subject'),
                'th_cert_issuer': chosen_cert.get('issuer'),
                'th_cert_b64': chosen_cert.get('cert_b64'),
                'th_cert_chain_json': json.dumps(chosen_cert.get('cert_chain_b64') or [], ensure_ascii=False),
                'th_sign_context_json': json.dumps(sign_context, ensure_ascii=False),
                'th_hash_value': second_hash_hex,
                'state': 'processing',
                'th_requested_at': fields.Datetime.now(),
            },
            prepared_bytes,
            doc_id,
        )

        req_masked = ''
        resp_masked = ''
        try:
            with config._build_client() as client:
                try:
                    sign_res = client.sign_ctv_hash(
                        user_id=verified_cccd,
                        cert_serial=chosen_cert['serial_number'],
                        doc_id=doc_id,
                        hash_hex=second_hash_hex,
                        file_name=file_name,
                        transaction_id=tx_uuid,
                        tran_desc=_('Ký hợp đồng CTV %s') % (contract.th_code or ''),
                    )
                finally:
                    req_masked = client.last_request_masked
                    resp_masked = client.last_response_masked
        except SmartCAError as exc:
            tx._th_mark_tx_terminal_state(
                'failed', exc.code, exc.message,
                request_payload=req_masked, response_payload=resp_masked,
            )
            return {'ok': False, 'error': self._th_safe_public_sign_error(exc)}

        timeout_sec = int(config.th_ctv_confirm_timeout_sec or 299)
        expired_at = fields.Datetime.now() + timedelta(seconds=timeout_sec)
        vnpt_tx_id = sign_res.get('transaction_id') or tx_uuid
        tx.write({
            'th_transaction_id': vnpt_tx_id,
            'th_vnpt_tran_code': sign_res.get('tran_code') or '',
            'state': 'waiting_confirm',
            'th_expired_at': expired_at,
            'th_request_payload': req_masked,
            'th_response_payload': resp_masked,
        })
        contract.write({
            'th_ctv_sign_state': 'waiting_confirm',
        })

        TxModel.with_delay(
            channel='root.smartca',
            eta=timeout_sec + 16,
            max_retries=1,
            description=_('Đối soát hết hạn ký số Bên B giao dịch %s') % doc_id,
        )._job_check_ctv_sign_timeout(tx.id)

        return {
            'ok': True,
            'transaction_id': vnpt_tx_id,
            'doc_id': doc_id,
            'remaining_seconds': timeout_sec,
        }

    @http.route('/th_collaborator/smartca/poll_status/<string:token>', type='json', auth='public', methods=['POST'])
    def poll_ctv_sign_status(self, token, transaction_id='', **kwargs):
        """Kiểm tra tiến trình xác nhận ký trên App SmartCA cho giao diện cổng ký CTV."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return {'ok': False, 'error': _('Không tìm thấy hợp đồng.')}

        if not self._get_verified_cccd_from_session(contract.id):
            return {'ok': False, 'error': _('Phiên xác thực đã hết hạn. Vui lòng tải lại trang và xác thực lại.')}

        tx = self._th_find_ctv_tx(contract, transaction_id=transaction_id)
        if not tx:
            return {'ok': False, 'error': _('Không tìm thấy giao dịch ký số.')}

        if tx.state == 'waiting_confirm':
            poll_key = f'smartca_last_poll_{tx.id}'
            now_ts = time.time()
            last_ts = float(request.session.get(poll_key, 0.0))
            if now_ts - last_ts >= 5.0:
                request.session[poll_key] = now_ts
                tx._th_verify_and_finalize_ctv_tx(confirm_method='polling')
                tx.invalidate_recordset()
                contract.invalidate_recordset()

        if tx.state == 'signed':
            request.session.pop(f'smartca_last_poll_{tx.id}', None)

        remaining = 0
        if tx.state == 'waiting_confirm' and tx.th_expired_at:
            remaining = max(0, int((tx.th_expired_at - fields.Datetime.now()).total_seconds()))

        public_err = ''
        if tx.state in ('rejected', 'expired', 'failed'):
            if tx.state == 'rejected':
                public_err = _('Bạn đã từ chối xác nhận ký trên ứng dụng VNPT SmartCA.')
            elif tx.state == 'expired':
                public_err = _('Phiên chờ xác nhận ký trên ứng dụng VNPT SmartCA đã hết hạn.')
            else:
                public_err = _('Giao dịch ký số chưa hoàn tất. Vui lòng thử lại hoặc liên hệ cán bộ phụ trách.')

        return {
            'ok': True,
            'tx_state': tx.state,
            'remaining_seconds': remaining,
            'error_message': public_err,
            'is_completed': tx.state == 'signed',
        }

    @http.route('/th_collaborator/smartca/webhook/<string:webhook_token>', type='http', auth='public', methods=['POST'], csrf=False)
    def receive_smartca_webhook(self, webhook_token, **kwargs):
        """Tiếp nhận Push Webhook từ VNPT SmartCA sau khi xác thực token trên URL và gọi ngược /status để xác minh."""
        config = request.env['th.collaborator.smartca.config']._get_active_config()
        expected_token = ''
        if config:
            expected_token = config._get_decrypted_secrets().get('webhook_token') or ''
        if not expected_token:
            expected_token = request.env['ir.config_parameter'].sudo().get_param('th_collaborator_smartca.webhook_secret') or ''

        if not expected_token or not webhook_token or not hmac.compare_digest(
            str(webhook_token).encode('utf-8'),
            str(expected_token).encode('utf-8'),
        ):
            return request.make_json_response({'status': 'unauthorized'}, status=401)

        try:
            raw_body = request.httprequest.get_data(as_text=True) or '{}'
            payload = json.loads(raw_body)
        except Exception:
            payload = {}

        if not isinstance(payload, dict):
            return request.make_json_response({'status': 'ignored', 'reason': 'invalid_payload'}, status=400)

        data_node = payload.get('data') if isinstance(payload.get('data'), dict) else payload
        payload_sp_id = data_node.get('sp_id') or payload.get('sp_id') or ''
        if payload_sp_id and config and config.th_sp_id:
            if not hmac.compare_digest(
                str(payload_sp_id).strip().encode('utf-8'),
                str(config.th_sp_id).strip().encode('utf-8'),
            ):
                return request.make_json_response({'status': 'unauthorized'}, status=401)

        vnpt_tx_id = (
            data_node.get('transaction_id')
            or data_node.get('tran_id')
            or data_node.get('transactionId')
            or payload.get('transaction_id')
            or ''
        )
        if not vnpt_tx_id:
            return request.make_json_response({'status': 'ignored', 'reason': 'missing_transaction_id'}, status=400)

        tx = self._th_find_waiting_tx_by_vnpt_id(vnpt_tx_id)
        if not tx:
            return request.make_json_response({'status': 'ok'}, status=200)

        try:
            tx._th_verify_and_finalize_ctv_tx(confirm_method='webhook')
            return request.make_json_response({'status': 'ok'}, status=200)
        except Exception:
            _logger.exception(
                'Lỗi xử lý Webhook SmartCA cho giao dịch %s',
                th_crypto_helper.sanitize_log_text(vnpt_tx_id, max_len=100),
            )
            return request.make_json_response({'status': 'error', 'message': 'Internal server error'}, status=500)
