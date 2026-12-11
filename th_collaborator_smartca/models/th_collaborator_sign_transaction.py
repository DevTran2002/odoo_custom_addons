# -*- coding: utf-8 -*-
import base64
import json
import logging
import os
import time
import uuid
from datetime import timedelta

from odoo import _, api, Command, fields, models
from odoo.addons.queue_job.exception import RetryableJobError
from odoo.exceptions import UserError

from ..services import th_crypto_helper
from ..services.pdf import th_pdf_service
from ..services.th_smartca_client import SmartCAPermanentError, SmartCATransientError

_logger = logging.getLogger(__name__)

ACTIVE_TX_STATES = ('queued', 'processing', 'retry_waiting', 'waiting_confirm')


class ThCollaboratorSignTransaction(models.Model):
    """Lưu lịch sử giao dịch ký số hai chiều VNPT SmartCA, tệp tạm prepared_pdf và khóa chống ký trùng."""
    _name = 'th.collaborator.sign.transaction'
    _description = 'Lịch sử giao dịch ký số VNPT SmartCA'
    _order = 'id desc'
    _rec_name = 'th_doc_id'

    th_contract_id = fields.Many2one(
        'th.collaborator.contract', string='Hợp đồng CTV',
        required=True, ondelete='cascade', index=True)
    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile', string='Cộng tác viên',
        related='th_contract_id.th_collaborator_id', store=True, index=True)
    th_config_id = fields.Many2one(
        'th.collaborator.smartca.config', string='Cấu hình SmartCA',
        ondelete='restrict', index=True)

    th_transaction_id = fields.Char(string='Mã giao dịch (UUID)', copy=False, index=True)
    th_doc_id = fields.Char(string='Mã tài liệu (doc_id)', required=True, copy=False, index=True)
    th_vnpt_tran_code = fields.Char(string='Mã giao dịch VNPT (tran_code)', copy=False)
    th_batch_uid = fields.Char(string='Mã gom lô eSeal', copy=False, index=True)

    th_sign_side = fields.Selection([
        ('company', 'Bên A (Công ty - eSeal)'),
        ('ctv', 'Bên B (CTV - App SmartCA)'),
    ], string='Chiều ký', required=True, index=True)
    th_environment = fields.Selection([
        ('sandbox', 'Sandbox'),
        ('production', 'Production'),
    ], string='Môi trường', required=True, default='sandbox', index=True)

    th_signer_uid = fields.Char(string='Định danh người ký (MST/CCCD)')
    th_cert_serial = fields.Char(string='Serial chứng thư số')
    th_cert_subject = fields.Char(string='Chủ thể chứng thư')
    th_cert_issuer = fields.Char(string='Đơn vị cấp phát')
    th_cert_b64 = fields.Text(string='Chứng thư số (Base64)')
    th_cert_chain_json = fields.Text(string='Chuỗi chứng thư (JSON)')

    th_prepared_attachment_id = fields.Many2one(
        'ir.attachment', string='Tệp PDF tạm (prepared_pdf)', ondelete='set null', copy=False)
    th_sign_context_json = fields.Text(string='Ngữ cảnh băm PAdES (JSON)', copy=False)
    th_hash_value = fields.Char(string='Mã băm SHA-256 (secondHash)', copy=False)
    th_signature_value = fields.Text(string='Chữ ký RSA (Base64)', copy=False)
    th_timestamp_signature = fields.Text(string='Dấu thời gian TSA (Base64)', copy=False)
    th_result_document_id = fields.Many2one(
        'th.collaborator.contract.document', string='Tệp PDF kết quả', ondelete='set null', copy=False)

    state = fields.Selection([
        ('queued', 'Chờ xử lý lô'),
        ('processing', 'Đang xử lý'),
        ('retry_waiting', 'Chờ thử lại'),
        ('waiting_confirm', 'Chờ xác nhận App (299s)'),
        ('signed', 'Đã ký thành công'),
        ('rejected', 'CTV từ chối trên App'),
        ('expired', 'Hết hạn 299s'),
        ('failed', 'Lỗi ký số'),
        ('cancelled', 'Đã hủy'),
    ], string='Trạng thái', default='queued', required=True, index=True)

    th_queue_job_uuid = fields.Char(string='UUID Queue Job', copy=False)
    th_retry_count = fields.Integer(string='Số lần đã thử lại', default=0)
    th_next_retry_at = fields.Datetime(string='Mốc thử lại kế tiếp')
    th_confirm_method = fields.Selection([
        ('sync_confirm', 'Xác nhận trực tiếp (eSeal)'),
        ('webhook', 'Push Webhook'),
        ('polling', 'UI Polling'),
        ('cron', 'Job đối soát hẹn giờ'),
    ], string='Kênh xác nhận')

    th_requested_at = fields.Datetime(string='Thời điểm gửi yêu cầu', default=fields.Datetime.now)
    th_expired_at = fields.Datetime(string='Mốc hết hạn xác nhận', index=True)
    th_completed_at = fields.Datetime(string='Thời điểm hoàn tất')
    th_duration_ms = fields.Integer(string='Thời lượng xử lý (ms)')

    th_error_code = fields.Char(string='Mã lỗi VNPT', index=True)
    th_error_message = fields.Text(string='Chi tiết lỗi')
    th_request_payload = fields.Text(
        string='Request Payload (đã che bí mật)',
        groups='th_collaborator.th_role_collaborator_admin')
    th_response_payload = fields.Text(
        string='Response Payload (đã che bí mật)',
        groups='th_collaborator.th_role_collaborator_admin')

    _sql_constraints = [
        ('th_tx_id_uniq', 'unique(th_transaction_id)', 'Mã giao dịch SmartCA đã tồn tại.'),
        ('th_doc_id_uniq', 'unique(th_doc_id)', 'Mã tài liệu ký số (doc_id) đã tồn tại.'),
    ]

    def _auto_init(self):
        """Khởi tạo Partial Unique Index khóa cứng ở PostgreSQL không cho tạo 2 giao dịch đang chạy cùng hợp đồng và chiều ký."""
        res = super()._auto_init()
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS th_collaborator_sign_tx_active_uniq
            ON th_collaborator_sign_transaction (th_contract_id, th_sign_side)
            WHERE state IN ('queued', 'processing', 'retry_waiting', 'waiting_confirm')
        """)
        return res

    @api.model
    def _th_try_advisory_lock(self, contract_id, sign_side):
        """Lấy khóa tư vấn PostgreSQL cấp transaction để tuần tự hóa thao tác ký và đối soát trên một hợp đồng."""
        lock_key = f'th_smartca_{contract_id}_{sign_side}'
        self.env.cr.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s))', (lock_key,))
        row = self.env.cr.fetchone()
        return bool(row and row[0])

    def _th_cleanup_prepared_attachment(self):
        """Xóa tệp tạm prepared_pdf khỏi ir.attachment sau khi đã nhúng xong hoặc giao dịch kết thúc lỗi/hết hạn."""
        for rec in self:
            if rec.th_prepared_attachment_id:
                att = rec.th_prepared_attachment_id
                rec.th_prepared_attachment_id = False
                att.sudo().unlink()

    @api.model
    def _th_reclaim_stale_processing(self, contract_ids=None, max_age_minutes=10):
        """Thu hồi các giao dịch bị kẹt ở trạng thái processing quá thời hạn do worker ngắt đột ngột."""
        cutoff = fields.Datetime.now() - timedelta(minutes=max_age_minutes)
        domain = [
            ('state', '=', 'processing'),
            ('write_date', '<', cutoff),
        ]
        if contract_ids:
            domain.append(('th_contract_id', 'in', list(contract_ids)))
        stale_txs = self.sudo().search(domain)
        for tx in stale_txs:
            tx._th_cleanup_prepared_attachment()
            msg = _('Giao dịch ký số bị gián đoạn quá %s phút và đã được hệ thống thu hồi để cho phép ký lại.') % max_age_minutes
            tx.write({
                'state': 'failed',
                'th_error_code': 'STALE_PROCESSING',
                'th_error_message': msg,
                'th_completed_at': fields.Datetime.now(),
            })
            if tx.th_sign_side == 'company':
                tx.th_contract_id.sudo().write({
                    'th_company_sign_state': 'error',
                    'th_last_sign_error': msg,
                })
            else:
                tx.th_contract_id.sudo().write({
                    'th_ctv_sign_state': 'error',
                    'th_last_sign_error': msg,
                })
        return len(stale_txs)

    def _th_notify_sign_error(self, error_message):
        """Gửi activity nhắc nhở người phụ trách hợp đồng khi giao dịch ký số gặp lỗi cố định (dùng sudo cho job nền)."""
        self.ensure_one()
        contract = self.th_contract_id.sudo()
        target_user = contract.user_id or self.env.ref('base.user_admin', raise_if_not_found=False)
        if target_user:
            contract.activity_schedule(
                'mail.mail_activity_data_todo',
                user_id=target_user.id,
                summary=_('Lỗi ký số hợp đồng %s') % (contract.th_code or contract.name),
                note=error_message,
            )

    def _th_prepare_company_pdf_hash(self, config):
        """Đọc tệp company_raw của hợp đồng, chèn ô chữ ký Bên A và tính mã băm tầng 2 trong savepoint riêng."""
        self.ensure_one()
        contract = self.th_contract_id.sudo()
        raw_doc = contract.th_document_ids.filtered(lambda d: d.th_document_type == 'company_raw')[:1]
        pdf_bytes = False
        if raw_doc and raw_doc.th_attachment_id and raw_doc.th_attachment_id.raw:
            pdf_bytes = raw_doc.th_attachment_id.raw
        elif raw_doc and raw_doc.th_file:
            pdf_bytes = base64.b64decode(raw_doc.th_file)
        elif contract.th_company_attachment_ids:
            pdf_bytes = contract.th_company_attachment_ids[0].raw

        if not pdf_bytes:
            raise UserError(_('Hợp đồng "%s" chưa có tệp PDF gốc (company_raw) để ký số Bên A.') % (contract.th_code or contract.name))

        if not config.th_eseal_cert_b64:
            raise UserError(_('Cấu hình SmartCA "%s" chưa có chứng thư số eSeal. Vui lòng bấm Kiểm tra kết nối trước.') % config.name)

        fallback_cfg = contract._th_get_smartca_fallback_box_config(config)
        boxes = th_pdf_service.locate_signature_boxes(pdf_bytes, fallback_config=fallback_cfg, sides=('company', 'ctv'))
        contract.th_sign_positions_json = json.dumps(boxes, ensure_ascii=False)

        cert_chain = json.loads(config.th_eseal_cert_chain_json or '[]')
        signer_meta = {
            'side': 'company',
            'field_name': th_pdf_service.FIELD_NAME_COMPANY,
            'signer_name': config.th_eseal_cert_subject or self.env.company.name,
            'issuer_name': 'VNPT Certification Authority',
            'reason': _('Ký số hợp đồng CTV %s') % (contract.th_code or ''),
        }
        visual_opts = {}
        if config.th_company_stamp_image:
            visual_opts['stamp_image_b64'] = config.th_company_stamp_image.decode('ascii') if isinstance(
                config.th_company_stamp_image, bytes
            ) else config.th_company_stamp_image

        prepared_bytes, second_hash_hex, sign_context = th_pdf_service.prepare_signature_field(
            pdf_bytes,
            boxes['company'],
            config.th_eseal_cert_b64,
            cert_chain_b64=cert_chain,
            signer_meta=signer_meta,
            visual_opts=visual_opts,
        )

        att = self.env['ir.attachment'].sudo().create({
            'name': f'prepared_company_{self.th_doc_id}.pdf',
            'raw': prepared_bytes,
            'mimetype': 'application/pdf',
            'res_model': self._name,
            'res_id': self.id,
        })
        self.write({
            'th_prepared_attachment_id': att.id,
            'th_sign_context_json': json.dumps(sign_context, ensure_ascii=False),
            'th_hash_value': second_hash_hex,
            'th_cert_serial': config.th_eseal_serial_number,
            'th_cert_subject': config.th_eseal_cert_subject,
            'th_cert_b64': config.th_eseal_cert_b64,
            'th_cert_chain_json': config.th_eseal_cert_chain_json,
            'th_signer_uid': config.th_eseal_user_id,
        })
        return second_hash_hex

    def _th_finalize_company_signed_pdf(self):
        """Nhúng chữ ký RSA eSeal đã lưu vào tệp tạm prepared_pdf thành bản company_signed và dọn tệp tạm."""
        self.ensure_one()
        contract = self.th_contract_id.sudo()
        if not self.th_prepared_attachment_id or not self.th_prepared_attachment_id.raw:
            raise UserError(_('Không tìm thấy tệp tạm prepared_pdf để nhúng chữ ký Bên A.'))

        sign_context = json.loads(self.th_sign_context_json or '{}')
        cert_chain = json.loads(self.th_cert_chain_json or '[]')
        signed_bytes = th_pdf_service.embed_signature(
            self.th_prepared_attachment_id.raw,
            self.th_signature_value,
            sign_context,
            self.th_cert_b64,
            cert_chain_b64=cert_chain,
            timestamp_b64=self.th_timestamp_signature,
        )

        file_name = f'{contract.th_code or contract.id}_company_signed.pdf'
        raw_b64 = base64.b64encode(signed_bytes)
        DocModel = self.env['th.collaborator.contract.document'].sudo()
        existing_doc = contract.th_document_ids.filtered(lambda d: d.th_document_type == 'company_signed')[:1]
        if existing_doc:
            existing_doc.write({
                'name': file_name,
                'th_file': raw_b64,
                'th_file_name': file_name,
                'th_upload_date': fields.Datetime.now(),
                'th_notes': _('Ký số eSeal Bên A tự động qua VNPT SmartCA (doc_id: %s).') % self.th_doc_id,
            })
            result_doc = existing_doc
        else:
            result_doc = DocModel.create({
                'name': file_name,
                'th_contract_id': contract.id,
                'th_document_type': 'company_signed',
                'th_file': raw_b64,
                'th_file_name': file_name,
                'th_uploaded_by': 'company',
                'th_notes': _('Ký số eSeal Bên A tự động qua VNPT SmartCA (doc_id: %s).') % self.th_doc_id,
            })

        if result_doc.th_attachment_id and result_doc.th_attachment_id not in contract.th_company_attachment_ids:
            contract.write({'th_company_attachment_ids': [Command.link(result_doc.th_attachment_id.id)]})

        now = fields.Datetime.now()
        duration_ms = int((now - self.th_requested_at).total_seconds() * 1000) if self.th_requested_at else 0
        self.write({
            'state': 'signed',
            'th_result_document_id': result_doc.id,
            'th_confirm_method': 'sync_confirm',
            'th_completed_at': now,
            'th_duration_ms': max(0, duration_ms),
            'th_error_code': False,
            'th_error_message': False,
        })
        self._th_cleanup_prepared_attachment()
        contract.write({
            'th_company_sign_state': 'signed',
            'th_last_sign_error': False,
        })
        contract.message_post(
            body=_('Hệ thống đã hoàn tất ký số Bên A (eSeal VNPT SmartCA) và lưu tệp "%s".') % file_name
        )

    @api.model
    def _job_process_company_sign_batch(self, batch_uid, tx_ids):
        """Job chạy ngầm trên kênh root.smartca:1 xử lý ký lô eSeal Bên A cho nhiều hợp đồng."""
        txs = self.sudo().browse(tx_ids).exists().filtered(lambda t: t.state in ('queued', 'retry_waiting', 'processing'))
        if not txs:
            return

        config = txs[0].th_config_id or self.env['th.collaborator.smartca.config']._get_active_config()
        if not config:
            for tx in txs:
                tx.write({
                    'state': 'failed',
                    'th_error_code': 'NO_CONFIG',
                    'th_error_message': _('Không tìm thấy cấu hình VNPT SmartCA đang kích hoạt.'),
                    'th_completed_at': fields.Datetime.now(),
                })
                tx.th_contract_id.sudo().write({
                    'th_company_sign_state': 'error',
                    'th_last_sign_error': _('Chưa kích hoạt cấu hình VNPT SmartCA.'),
                })
            return

        job_uuid = self.env.context.get('job_uuid') or ''
        pending_txs = self.env['th.collaborator.sign.transaction'].sudo()
        already_signed_txs = self.env['th.collaborator.sign.transaction'].sudo()

        for tx in txs:
            tx.write({
                'state': 'processing',
                'th_queue_job_uuid': job_uuid or tx.th_queue_job_uuid,
            })
            tx.th_contract_id.sudo().write({'th_company_sign_state': 'signing'})
            if tx.th_signature_value:
                already_signed_txs |= tx
                continue

            try:
                with self.env.cr.savepoint():
                    tx._th_prepare_company_pdf_hash(config)
                pending_txs |= tx
            except Exception as exc:
                err_msg = str(exc)
                _logger.warning('Lỗi chuẩn bị PDF Bên A cho HĐ %s: %s', tx.th_contract_id.id, err_msg)
                tx._th_cleanup_prepared_attachment()
                tx.write({
                    'state': 'failed',
                    'th_error_code': 'PDF_PREPARE_ERROR',
                    'th_error_message': err_msg,
                    'th_completed_at': fields.Datetime.now(),
                })
                tx.th_contract_id.sudo().write({
                    'th_company_sign_state': 'error',
                    'th_last_sign_error': err_msg,
                })
                tx._th_notify_sign_error(err_msg)

        for tx in already_signed_txs:
            try:
                tx._th_finalize_company_signed_pdf()
                self.env.cr.commit()
            except Exception as exc:
                tx.write({
                    'state': 'failed',
                    'th_error_code': 'PDF_EMBED_ERROR',
                    'th_error_message': str(exc),
                })

        if not pending_txs:
            return

        sign_files = [
            {
                'doc_id': tx.th_doc_id,
                'data_to_be_signed': tx.th_hash_value,
                'file_name': f'{tx.th_contract_id.th_code or tx.th_contract_id.id}.pdf',
            }
            for tx in pending_txs
        ]

        secrets_map = config._get_decrypted_secrets()
        client = config._build_client()
        batch_tx_uuid = pending_txs[0].th_transaction_id or str(uuid.uuid4())
        otp_code = th_crypto_helper.generate_totp(secrets_map['eseal_totp_secret'])

        try:
            res = client.sign_eseal_batch(
                user_id=config.th_eseal_user_id,
                password=secrets_map['eseal_password'],
                cert_serial=config.th_eseal_serial_number,
                sign_files=sign_files,
                otp=otp_code,
                transaction_id=batch_tx_uuid,
            )
        except SmartCATransientError as exc:
            max_retries = config.th_max_retries
            current_retry = max(pending_txs.mapped('th_retry_count') or [0])
            if current_retry < max_retries:
                next_retry = current_retry + 1
                delay = int(config.th_retry_backoff_sec) * (3 ** (next_retry - 1))
                next_at = fields.Datetime.now() + timedelta(seconds=delay)
                pending_txs.write({
                    'state': 'retry_waiting',
                    'th_retry_count': next_retry,
                    'th_next_retry_at': next_at,
                    'th_error_code': exc.code,
                    'th_error_message': exc.message,
                    'th_request_payload': client.last_request_masked,
                    'th_response_payload': client.last_response_masked,
                })
                self.env.cr.commit()
                raise RetryableJobError(exc.message, seconds=delay, ignore_retry=True)

            pending_txs._th_cleanup_prepared_attachment()
            pending_txs.write({
                'state': 'failed',
                'th_error_code': exc.code,
                'th_error_message': exc.message,
                'th_completed_at': fields.Datetime.now(),
                'th_request_payload': client.last_request_masked,
                'th_response_payload': client.last_response_masked,
            })
            for tx in pending_txs:
                tx.th_contract_id.sudo().write({
                    'th_company_sign_state': 'error',
                    'th_last_sign_error': exc.message,
                })
                tx._th_notify_sign_error(exc.message)
            return
        except SmartCAPermanentError as exc:
            pending_txs._th_cleanup_prepared_attachment()
            pending_txs.write({
                'state': 'failed',
                'th_error_code': exc.code,
                'th_error_message': exc.message,
                'th_completed_at': fields.Datetime.now(),
                'th_request_payload': client.last_request_masked,
                'th_response_payload': client.last_response_masked,
            })
            for tx in pending_txs:
                tx.th_contract_id.sudo().write({
                    'th_company_sign_state': 'error',
                    'th_last_sign_error': exc.message,
                })
                tx._th_notify_sign_error(exc.message)
            return

        signatures_map = res.get('signatures') or {}
        for tx in pending_txs:
            sig_info = signatures_map.get(tx.th_doc_id)
            if not sig_info or not sig_info.get('signature_value'):
                err_msg = _('Phản hồi lô eSeal từ VNPT không có chữ ký cho tài liệu %s.') % tx.th_doc_id
                tx._th_cleanup_prepared_attachment()
                tx.write({
                    'state': 'failed',
                    'th_error_code': 'MISSING_SIGNATURE',
                    'th_error_message': err_msg,
                    'th_completed_at': fields.Datetime.now(),
                    'th_request_payload': client.last_request_masked,
                    'th_response_payload': client.last_response_masked,
                })
                tx.th_contract_id.sudo().write({
                    'th_company_sign_state': 'error',
                    'th_last_sign_error': err_msg,
                })
                continue

            tx.write({
                'th_vnpt_tran_code': res.get('tran_code') or tx.th_vnpt_tran_code,
                'th_signature_value': sig_info['signature_value'],
                'th_timestamp_signature': sig_info.get('timestamp_signature') or False,
                'th_request_payload': client.last_request_masked,
                'th_response_payload': client.last_response_masked,
            })
            self.env.cr.commit()

            try:
                tx._th_finalize_company_signed_pdf()
                self.env.cr.commit()
                if config.th_auto_send_mail_after_company_sign:
                    self.with_delay(
                        channel='root.smartca',
                        max_retries=0,
                        description=_('Gửi email mời ký Bên B cho hợp đồng %s') % (tx.th_contract_id.th_code or tx.th_contract_id.id),
                    )._job_send_ctv_invite_mail(tx.th_contract_id.id)
            except Exception as exc:
                err_msg = _('Lỗi khi nhúng chữ ký Bên A vào PDF: %s') % str(exc)
                tx.write({
                    'state': 'failed',
                    'th_error_code': 'PDF_EMBED_ERROR',
                    'th_error_message': err_msg,
                })
                tx.th_contract_id.sudo().write({
                    'th_company_sign_state': 'error',
                    'th_last_sign_error': err_msg,
                })

    @api.model
    def _job_watchdog_company_batch(self, batch_uid):
        """Job canh hạn chạy đúng một lần sau 600 giây để giải phóng các giao dịch bị kẹt ở processing nếu worker chết."""
        cutoff = fields.Datetime.now() - timedelta(minutes=10)
        stuck_txs = self.sudo().search([
            ('th_batch_uid', '=', batch_uid),
            ('state', '=', 'processing'),
            ('write_date', '<=', cutoff),
        ])
        for tx in stuck_txs:
            tx._th_cleanup_prepared_attachment()
            msg = _('Giao dịch ký số lô %s bị kẹt ở trạng thái đang xử lý quá 10 phút và đã được tự động thu hồi.') % batch_uid
            tx.write({
                'state': 'failed',
                'th_error_code': 'WATCHDOG_TIMEOUT',
                'th_error_message': msg,
                'th_completed_at': fields.Datetime.now(),
            })
            tx.th_contract_id.sudo().write({
                'th_company_sign_state': 'error',
                'th_last_sign_error': msg,
            })

    @api.model
    def _job_send_ctv_invite_mail(self, contract_id):
        """Job tách riêng gửi email mời CTV ký số VNPT SmartCA sau khi Bên A ký xong (dùng sudo cho worker)."""
        contract = self.env['th.collaborator.contract'].sudo().browse(contract_id).exists()
        if not contract or contract.state not in ('approved', 'mail_error'):
            return
        if not contract.th_completion_deadline:
            contract.write({'th_completion_deadline': contract.date_end or (fields.Date.context_today(contract) + timedelta(days=7))})

        smartca_tpl = self.env.ref('th_collaborator_smartca.th_smartca_invite_mail_template', raise_if_not_found=False)
        template = smartca_tpl or contract._get_contract_mail_template()
        if not template or not contract.th_email or not contract.user_id.email:
            contract.message_post(body=_('Không thể tự động gửi email mời ký SmartCA do thiếu thông tin email hoặc mẫu thư.'))
            return

        company_attachments = contract._get_company_mail_attachments()
        if not company_attachments:
            return

        try:
            attachment_commands, all_attachments = contract._th_merge_mail_attachments(template, company_attachments)
            email_values = {
                'email_from': contract.user_id.email_formatted,
                'reply_to': contract.user_id.email_formatted,
                'attachment_ids': attachment_commands,
            }
            email_cc = contract._get_contract_mail_cc()
            if email_cc:
                email_values['email_cc'] = email_cc
            mail_id = template.send_mail(contract.id, force_send=True, email_values=email_values)
            mail = self.env['mail.mail'].sudo().browse(mail_id)
            if mail.exists() and mail.state == 'exception':
                err_detail = mail.failure_reason or _('Máy chủ SMTP báo lỗi khi gửi thư mời ký SmartCA.')
                contract.write({'state': 'mail_error', 'th_mail_error': err_detail})
                contract.message_post(body=_('Gửi email mời ký SmartCA thất bại: %s') % err_detail)
                return

            contract.write({
                'th_mail_sent_date': fields.Datetime.now(),
                'th_reminder_date': False,
                'th_mail_error': False,
                'state': 'sent',
            })
            contract.message_post(
                body=_('Đã tự động gửi email mời ký số VNPT SmartCA tới CTV %s.') % contract.th_email
            )
        except Exception as exc:
            contract.write({'state': 'mail_error', 'th_mail_error': str(exc)})
            contract.message_post(body=_('Gửi email mời ký SmartCA thất bại: %s') % str(exc))

    @api.model
    def _job_check_ctv_sign_timeout(self, tx_id):
        """Job hẹn giờ chạy một lần sau 315 giây để đối soát mất Webhook hoặc chốt hết hạn phiên 299 giây."""
        tx = self.sudo().browse(tx_id).exists()
        if not tx or tx.state != 'waiting_confirm':
            return
        tx._th_verify_and_finalize_ctv_tx(confirm_method='cron')

    def _th_finalize_ctv_signed_pdf(self, confirm_method):
        """Nhúng chữ ký Bên B theo Incremental Update, xác minh đủ 2 chữ ký trên PDF và chốt hoàn tất hợp đồng."""
        self.ensure_one()
        contract = self.th_contract_id.sudo()
        if not self.th_prepared_attachment_id or not self.th_prepared_attachment_id.raw:
            raise UserError(_('Không tìm thấy tệp tạm prepared_pdf để nhúng chữ ký Bên B.'))

        sign_context = json.loads(self.th_sign_context_json or '{}')
        cert_chain = json.loads(self.th_cert_chain_json or '[]')
        final_bytes = th_pdf_service.embed_signature(
            self.th_prepared_attachment_id.raw,
            self.th_signature_value,
            sign_context,
            self.th_cert_b64,
            cert_chain_b64=cert_chain,
            timestamp_b64=self.th_timestamp_signature,
        )

        verified_sigs = th_pdf_service.verify_pdf_signatures(final_bytes)
        sig_by_name = {s.get('field_name'): s for s in verified_sigs}
        sig_a = sig_by_name.get(th_pdf_service.FIELD_NAME_COMPANY)
        sig_b = sig_by_name.get(th_pdf_service.FIELD_NAME_CTV)
        if not (sig_a and sig_b and sig_a.get('intact') and sig_a.get('valid') and sig_b.get('intact') and sig_b.get('valid') and sig_b.get('diff_ok')):
            raise UserError(_('Tệp PDF sau khi nhúng chữ ký Bên B chưa đạt đủ 2 chữ ký số hợp lệ và nguyên vẹn.'))

        file_name = f'{contract.th_code or contract.id}_final_signed.pdf'
        raw_b64 = base64.b64encode(final_bytes)
        DocModel = self.env['th.collaborator.contract.document'].sudo()
        existing_doc = contract.th_document_ids.filtered(lambda d: d.th_document_type == 'final_signed')[:1]
        if existing_doc:
            existing_doc.write({
                'name': file_name,
                'th_file': raw_b64,
                'th_file_name': file_name,
                'th_upload_date': fields.Datetime.now(),
                'th_notes': _('Hoàn tất đủ 2 chữ ký số VNPT SmartCA (doc_id: %s).') % self.th_doc_id,
            })
            result_doc = existing_doc
        else:
            result_doc = DocModel.create({
                'name': file_name,
                'th_contract_id': contract.id,
                'th_document_type': 'final_signed',
                'th_file': raw_b64,
                'th_file_name': file_name,
                'th_uploaded_by': 'ctv',
                'th_notes': _('Hoàn tất đủ 2 chữ ký số VNPT SmartCA (doc_id: %s).') % self.th_doc_id,
            })

        now = fields.Datetime.now()
        duration_ms = int((now - self.th_requested_at).total_seconds() * 1000) if self.th_requested_at else 0
        self.write({
            'state': 'signed',
            'th_result_document_id': result_doc.id,
            'th_confirm_method': confirm_method,
            'th_completed_at': now,
            'th_duration_ms': max(0, duration_ms),
            'th_error_code': False,
            'th_error_message': False,
        })
        self._th_cleanup_prepared_attachment()

        contract.write({
            'th_ctv_sign_state': 'signed',
            'th_final_attachment_id': result_doc.th_attachment_id.id if result_doc.th_attachment_id else False,
            'th_last_upload_date': now,
            'th_last_sign_error': False,
        })
        contract.message_post(
            body=_('CTV đã ký số VNPT SmartCA thành công (%s). Đã kiểm tra đủ 2 chữ ký hợp lệ trên tệp "%s".') % (
                confirm_method, file_name
            )
        )

        config = self.th_config_id or self.env['th.collaborator.smartca.config']._get_active_config()
        if config and config.th_auto_close_after_ctv_sign and contract.state != 'close':
            if contract.th_email and contract.th_final_attachment_id:
                contract.th_action_send_final_contract_mail()
            else:
                contract.write({'state': 'close'})

    def _th_verify_and_finalize_ctv_tx(self, confirm_method='webhook'):
        """Khóa advisory lock, gọi ngược API /status xác minh kết quả từ VNPT rồi nhúng PDF hoặc cập nhật từ chối/hết hạn."""
        self.ensure_one()
        if not self._th_try_advisory_lock(self.th_contract_id.id, 'ctv'):
            return self.state

        self.invalidate_recordset()
        if self.state == 'signed':
            return 'signed'
        if self.state not in ('waiting_confirm', 'processing'):
            return self.state

        config = self.th_config_id or self.env['th.collaborator.smartca.config']._get_active_config()
        if not config:
            return self.state

        client = config._build_client()
        try:
            status_res = client.get_sign_status(self.th_transaction_id)
        except SmartCATransientError as exc:
            _logger.warning('Lỗi tạm thời khi hỏi /status giao dịch %s: %s', self.th_transaction_id, exc.message)
            return self.state
        except SmartCAPermanentError as exc:
            self._th_cleanup_prepared_attachment()
            self.write({
                'state': 'failed',
                'th_error_code': exc.code,
                'th_error_message': exc.message,
                'th_completed_at': fields.Datetime.now(),
                'th_request_payload': client.last_request_masked,
                'th_response_payload': client.last_response_masked,
            })
            self.th_contract_id.sudo().write({
                'th_ctv_sign_state': 'error',
                'th_last_sign_error': exc.message,
            })
            return 'failed'

        norm_status = status_res.get('status')
        if norm_status == 'signed':
            sig_info = (status_res.get('signatures') or {}).get(self.th_doc_id) or next(
                iter((status_res.get('signatures') or {}).values()), {}
            )
            if not sig_info.get('signature_value'):
                return self.state
            self.write({
                'th_signature_value': sig_info['signature_value'],
                'th_timestamp_signature': sig_info.get('timestamp_signature') or False,
                'th_request_payload': client.last_request_masked,
                'th_response_payload': client.last_response_masked,
            })
            self._th_finalize_ctv_signed_pdf(confirm_method=confirm_method)
            return 'signed'

        if norm_status == 'rejected':
            self._th_cleanup_prepared_attachment()
            msg = status_res.get('error_message') or _('CTV đã từ chối xác nhận ký trên ứng dụng VNPT SmartCA.')
            self.write({
                'state': 'rejected',
                'th_confirm_method': confirm_method,
                'th_error_code': status_res.get('error_code') or '4002',
                'th_error_message': msg,
                'th_completed_at': fields.Datetime.now(),
                'th_response_payload': client.last_response_masked,
            })
            self.th_contract_id.sudo().write({
                'th_ctv_sign_state': 'rejected',
                'th_last_sign_error': msg,
            })
            return 'rejected'

        if norm_status == 'expired' or (
            confirm_method == 'cron' and self.th_expired_at and fields.Datetime.now() >= self.th_expired_at
        ):
            self._th_cleanup_prepared_attachment()
            msg = _('Phiên chờ xác nhận ký trên ứng dụng VNPT SmartCA đã hết hạn (299 giây).')
            self.write({
                'state': 'expired',
                'th_confirm_method': confirm_method,
                'th_error_code': status_res.get('error_code') or '4003',
                'th_error_message': msg,
                'th_completed_at': fields.Datetime.now(),
                'th_response_payload': client.last_response_masked,
            })
            self.th_contract_id.sudo().write({
                'th_ctv_sign_state': 'expired',
                'th_last_sign_error': msg,
            })
            return 'expired'

        if norm_status == 'failed':
            self._th_cleanup_prepared_attachment()
            msg = status_res.get('error_message') or _('Giao dịch ký số Bên B thất bại trên hệ thống VNPT.')
            self.write({
                'state': 'failed',
                'th_confirm_method': confirm_method,
                'th_error_code': status_res.get('error_code') or 'FAILED',
                'th_error_message': msg,
                'th_completed_at': fields.Datetime.now(),
                'th_response_payload': client.last_response_masked,
            })
            self.th_contract_id.sudo().write({
                'th_ctv_sign_state': 'error',
                'th_last_sign_error': msg,
            })
            return 'failed'

        return 'waiting_confirm'
