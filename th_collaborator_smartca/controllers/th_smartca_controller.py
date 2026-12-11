# -*- coding: utf-8 -*-
import json
import logging
import time
import uuid
from datetime import timedelta

from odoo import _, fields, http
from odoo.http import content_disposition, request

from ..models.th_collaborator_sign_transaction import ACTIVE_TX_STATES
from ..services.pdf import th_pdf_service
from ..services.th_smartca_client import SmartCAError

_logger = logging.getLogger(__name__)

MAX_VERIFY_ATTEMPTS = 5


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
        if contract.th_company_attachment_ids:
            return contract.th_company_attachment_ids[0].raw
        return False

    def _get_active_waiting_tx(self, contract):
        """Tìm giao dịch Bên B đang ở trạng thái chờ xác nhận App còn hiệu lực (299 giây)."""
        TxModel = request.env['th.collaborator.sign.transaction'].sudo()
        tx = TxModel.search([
            ('th_contract_id', '=', contract.id),
            ('th_sign_side', '=', 'ctv'),
            ('state', '=', 'waiting_confirm'),
        ], limit=1)
        if tx and tx.th_expired_at and fields.Datetime.now() < tx.th_expired_at:
            return tx
        return TxModel.browse()

    @http.route('/th_collaborator/smartca/sign/<string:token>', type='http', auth='public', website=True, methods=['GET'])
    def render_smartca_sign_page(self, token, **kwargs):
        """Hiển thị trang ký số trực tuyến VNPT SmartCA cho Cộng tác viên."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return request.not_found()

        config = request.env['th.collaborator.smartca.config']._get_active_config()
        has_company_signed = bool(self._get_company_signed_pdf_bytes(contract))
        waiting_tx = self._get_active_waiting_tx(contract)
        remaining_sec = 0
        if waiting_tx and waiting_tx.th_expired_at:
            remaining_sec = max(0, int((waiting_tx.th_expired_at - fields.Datetime.now()).total_seconds()))

        values = {
            'token': token,
            'contract': contract,
            'profile': contract.th_collaborator_id,
            'smartca_enabled': bool(config),
            'has_company_signed': has_company_signed,
            'is_closed': contract.state in ('close', 'cancel') or contract.th_ctv_sign_state == 'signed',
            'is_blocked_state': contract.state in ('draft', 'legal_review'),
            'waiting_tx': waiting_tx,
            'remaining_sec': remaining_sec,
            'upload_url': f'/th_collaborator/upload/{token}',
            'pdf_preview_url': f'/th_collaborator/smartca/pdf/{token}',
        }
        return request.render('th_collaborator_smartca.th_smartca_sign_portal_template', values)

    @http.route('/th_collaborator/smartca/pdf/<string:token>', type='http', auth='public', methods=['GET'])
    def stream_contract_pdf(self, token, **kwargs):
        """Truyền tệp PDF hợp đồng (ưu tiên bản hoàn tất, sau đó bản công ty đã ký) để hiển thị xem trước."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return request.not_found()

        pdf_bytes = False
        filename = f'{contract.th_code or contract.id}.pdf'
        if contract.th_final_attachment_id and contract.th_final_attachment_id.raw:
            pdf_bytes = contract.th_final_attachment_id.raw
            filename = contract.th_final_attachment_id.name or filename
        else:
            pdf_bytes = self._get_company_signed_pdf_bytes(contract)

        if not pdf_bytes:
            return request.not_found()

        return request.make_response(
            pdf_bytes,
            headers=[
                ('Content-Type', 'application/pdf'),
                ('Content-Length', len(pdf_bytes)),
                ('Content-Disposition', content_disposition(filename, disposition_type='inline')),
            ],
        )

    @http.route('/th_collaborator/smartca/verify_identity/<string:token>', type='json', auth='public', methods=['POST'])
    def verify_ctv_identity(self, token, phone='', cccd='', **kwargs):
        """Xác thực SĐT và số CCCD của CTV trước khi tra cứu chứng thư số VNPT SmartCA."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return {'ok': False, 'error': _('Không tìm thấy hợp đồng hợp lệ.')}

        attempt_key = f'smartca_fail_{contract.id}'
        fail_count = int(request.session.get(attempt_key, 0))
        if fail_count >= MAX_VERIFY_ATTEMPTS:
            return {'ok': False, 'error': _('Bạn đã nhập sai thông tin định danh quá 5 lần. Vui lòng thử lại sau.')}

        profile = contract.th_collaborator_id
        norm_phone = profile._normalize_phone(phone)
        expected_phone = profile._normalize_phone(contract.th_phone or profile.th_phone)
        input_cccd = (cccd or '').strip()
        expected_cccd = (profile.th_identification_id or '').strip()

        if not norm_phone or not input_cccd or norm_phone != expected_phone or input_cccd != expected_cccd:
            request.session[attempt_key] = fail_count + 1
            return {
                'ok': False,
                'error': _('Số điện thoại hoặc số CCCD không khớp với hồ sơ hợp đồng.'),
            }

        request.session[attempt_key] = 0
        request.session[f'smartca_verified_{contract.id}'] = input_cccd

        config = request.env['th.collaborator.smartca.config']._get_active_config()
        if not config:
            return {'ok': False, 'error': _('Hệ thống chưa kích hoạt cấu hình kết nối VNPT SmartCA.')}

        client = config._build_client()
        try:
            certs = client.get_certificates(input_cccd)
        except SmartCAError as exc:
            return {
                'ok': True,
                'has_cert': False,
                'certificates': [],
                'message': exc.message,
            }

        valid_certs = [c for c in certs if c.get('is_valid')]
        cert_items = [
            {
                'serial_number': c['serial_number'],
                'subject': c['subject'],
                'issuer': c['issuer'],
                'valid_to': c['valid_to'].strftime('%d/%m/%Y') if c.get('valid_to') else '',
            }
            for c in valid_certs
        ]

        waiting_tx = self._get_active_waiting_tx(contract)
        waiting_info = None
        if waiting_tx:
            remaining = max(0, int((waiting_tx.th_expired_at - fields.Datetime.now()).total_seconds()))
            waiting_info = {
                'transaction_id': waiting_tx.th_transaction_id,
                'doc_id': waiting_tx.th_doc_id,
                'tran_code': waiting_tx.th_vnpt_tran_code,
                'remaining_seconds': remaining,
            }

        return {
            'ok': True,
            'has_cert': bool(cert_items),
            'certificates': cert_items,
            'waiting_tx': waiting_info,
        }

    @http.route('/th_collaborator/smartca/initiate_sign/<string:token>', type='json', auth='public', methods=['POST'])
    def initiate_ctv_sign(self, token, serial_number='', **kwargs):
        """Khởi tạo phiên ký số Bên B trên VNPT SmartCA, khóa phiên chờ 299s và hẹn giờ job đối soát 315s."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return {'ok': False, 'error': _('Không tìm thấy hợp đồng hợp lệ.')}

        verified_cccd = request.session.get(f'smartca_verified_{contract.id}')
        if not verified_cccd:
            return {'ok': False, 'error': _('Phiên xác thực đã hết hạn. Vui lòng xác thực lại SĐT và số CCCD.')}

        if contract.state in ('close', 'cancel') or contract.th_ctv_sign_state == 'signed':
            return {'ok': False, 'error': _('Hợp đồng này đã hoàn tất ký số trước đó.')}
        if contract.state in ('draft', 'legal_review'):
            return {'ok': False, 'error': _('Hợp đồng chưa được duyệt để thực hiện ký số.')}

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
                'already_waiting': True,
                'transaction_id': waiting_tx.th_transaction_id,
                'doc_id': waiting_tx.th_doc_id,
                'tran_code': waiting_tx.th_vnpt_tran_code,
                'remaining_seconds': remaining,
            }

        stale_active = TxModel.search([
            ('th_contract_id', '=', contract.id),
            ('th_sign_side', '=', 'ctv'),
            ('state', 'in', ACTIVE_TX_STATES),
        ])
        for stx in stale_active:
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

        existing_sigs = th_pdf_service.verify_pdf_signatures(company_pdf)
        sig_a = next((s for s in existing_sigs if s.get('field_name') == th_pdf_service.FIELD_NAME_COMPANY), None)
        if not sig_a or not sig_a.get('intact') or not sig_a.get('valid'):
            return {'ok': False, 'error': _('Chữ ký số Bên A trên hợp đồng không còn nguyên vẹn, không thể ký tiếp.')}

        client = config._build_client()
        try:
            certs = client.get_certificates(verified_cccd)
        except SmartCAError as exc:
            return {'ok': False, 'error': exc.message}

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
                cert_chain_b64=chosen_cert.get('cert_chain_b64'),
                signer_meta=signer_meta,
            )
        except Exception as exc:
            return {'ok': False, 'error': _('Lỗi chuẩn bị vùng chữ ký PDF Bên B: %s') % str(exc)}

        tx_uuid = str(uuid.uuid4())
        doc_id = f'DOCB-{contract.id}-{uuid.uuid4().hex[:8].upper()}'
        file_name = f'{contract.th_code or contract.id}.pdf'

        tx = TxModel.create({
            'th_contract_id': contract.id,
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
        })
        att = request.env['ir.attachment'].sudo().create({
            'name': f'prepared_ctv_{doc_id}.pdf',
            'raw': prepared_bytes,
            'mimetype': 'application/pdf',
            'res_model': tx._name,
            'res_id': tx.id,
        })
        tx.write({'th_prepared_attachment_id': att.id})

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
        except SmartCAError as exc:
            tx._th_cleanup_prepared_attachment()
            tx.write({
                'state': 'failed',
                'th_error_code': exc.code,
                'th_error_message': exc.message,
                'th_completed_at': fields.Datetime.now(),
                'th_request_payload': client.last_request_masked,
                'th_response_payload': client.last_response_masked,
            })
            contract.write({
                'th_ctv_sign_state': 'error',
                'th_last_sign_error': exc.message,
            })
            return {'ok': False, 'error': exc.message}

        timeout_sec = int(config.th_ctv_confirm_timeout_sec or 299)
        expired_at = fields.Datetime.now() + timedelta(seconds=timeout_sec)
        vnpt_tx_id = sign_res.get('transaction_id') or tx_uuid
        tx.write({
            'th_transaction_id': vnpt_tx_id,
            'th_vnpt_tran_code': sign_res.get('tran_code') or '',
            'state': 'waiting_confirm',
            'th_expired_at': expired_at,
            'th_request_payload': client.last_request_masked,
            'th_response_payload': client.last_response_masked,
        })
        contract.write({
            'th_ctv_sign_state': 'waiting_confirm',
            'th_last_sign_error': False,
        })

        TxModel.with_delay(
            channel='root.smartca',
            eta=timeout_sec + 16,
            max_retries=0,
            description=_('Đối soát hết hạn ký số Bên B giao dịch %s') % doc_id,
        )._job_check_ctv_sign_timeout(tx.id)

        return {
            'ok': True,
            'already_waiting': False,
            'transaction_id': vnpt_tx_id,
            'doc_id': doc_id,
            'tran_code': tx.th_vnpt_tran_code,
            'remaining_seconds': timeout_sec,
        }

    @http.route('/th_collaborator/smartca/poll_status/<string:token>', type='json', auth='public', methods=['POST'])
    def poll_ctv_sign_status(self, token, transaction_id='', **kwargs):
        """Kiểm tra tiến trình xác nhận ký trên App SmartCA cho giao diện cổng ký CTV."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return {'ok': False, 'error': _('Không tìm thấy hợp đồng.')}

        if not request.session.get(f'smartca_verified_{contract.id}'):
            return {'ok': False, 'error': _('Chưa xác thực định danh.')}

        TxModel = request.env['th.collaborator.sign.transaction'].sudo()
        domain = [('th_contract_id', '=', contract.id), ('th_sign_side', '=', 'ctv')]
        if transaction_id:
            domain.append(('th_transaction_id', '=', transaction_id))
        tx = TxModel.search(domain, limit=1)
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

        remaining = 0
        if tx.state == 'waiting_confirm' and tx.th_expired_at:
            remaining = max(0, int((tx.th_expired_at - fields.Datetime.now()).total_seconds()))

        return {
            'ok': True,
            'tx_state': tx.state,
            'ctv_sign_state': contract.th_ctv_sign_state,
            'remaining_seconds': remaining,
            'error_message': tx.th_error_message or '',
            'is_completed': tx.state == 'signed',
        }

    @http.route('/th_collaborator/smartca/webhook', type='http', auth='public', methods=['POST'], csrf=False)
    def receive_smartca_webhook(self, **kwargs):
        """Tiếp nhận Push Webhook từ VNPT SmartCA và gọi ngược /status để xác minh trước khi nhúng chữ ký."""
        try:
            raw_body = request.httprequest.get_data(as_text=True) or '{}'
            payload = json.loads(raw_body)
        except Exception:
            payload = {}

        data_node = payload.get('data') if isinstance(payload.get('data'), dict) else payload
        vnpt_tx_id = (
            data_node.get('transaction_id')
            or data_node.get('tran_id')
            or data_node.get('transactionId')
            or payload.get('transaction_id')
            or ''
        )
        if not vnpt_tx_id:
            return request.make_json_response({'status': 'ignored', 'reason': 'missing_transaction_id'}, status=400)

        tx = request.env['th.collaborator.sign.transaction'].sudo().search([
            ('th_transaction_id', '=', str(vnpt_tx_id).strip()),
        ], limit=1)
        if not tx:
            return request.make_json_response({'status': 'ignored', 'reason': 'transaction_not_found'}, status=200)

        try:
            final_state = tx._th_verify_and_finalize_ctv_tx(confirm_method='webhook')
            return request.make_json_response({'status': 'ok', 'tx_state': final_state}, status=200)
        except Exception as exc:
            _logger.exception('Lỗi xử lý Webhook SmartCA cho giao dịch %s: %s', vnpt_tx_id, str(exc))
            return request.make_json_response({'status': 'error', 'message': str(exc)}, status=500)
