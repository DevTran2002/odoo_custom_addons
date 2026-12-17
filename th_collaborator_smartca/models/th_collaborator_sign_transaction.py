# -*- coding: utf-8 -*-
import base64
import json
import logging
import uuid
from datetime import timedelta

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError

from ..services import th_crypto_helper
from ..services.pdf import th_pdf_service
from ..services.th_smartca_client import SmartCAError, SmartCAPermanentError, SmartCATransientError

_logger = logging.getLogger(__name__)

ACTIVE_TX_STATES = ('queued', 'processing', 'retry_waiting', 'waiting_confirm')


class ThCollaboratorSignTransaction(models.Model):
    """Lưu lịch sử giao dịch ký số hai chiều VNPT SmartCA, tệp tạm prepared_pdf và khóa chống ký trùng."""
    _name = 'th.collaborator.sign.transaction'
    _description = 'Lịch sử giao dịch ký số VNPT SmartCA'
    _order = 'id desc'
    _rec_name = 'th_doc_id'

    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft', string='Phiếu soạn hợp đồng',
        ondelete='cascade', index=True, readonly=True)
    th_contract_id = fields.Many2one(
        'th.collaborator.contract', string='Hợp đồng CTV',
        required=False, ondelete='cascade', index=True, readonly=True)
    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile', string='Cộng tác viên',
        compute='_compute_collaborator_id', store=True, index=True)

    @api.depends('th_contract_id.th_collaborator_id', 'th_draft_id.th_collaborator_id')
    def _compute_collaborator_id(self):
        """Xác định cộng tác viên từ hợp đồng chính thức hoặc phiếu soạn hợp đồng liên kết."""
        for rec in self:
            rec.th_collaborator_id = rec.th_contract_id.th_collaborator_id or rec.th_draft_id.th_collaborator_id
    th_config_id = fields.Many2one(
        'th.collaborator.smartca.config', string='Cấu hình SmartCA',
        ondelete='restrict', index=True, readonly=True,
        groups='base.group_system')

    th_transaction_id = fields.Char(string='Mã giao dịch (UUID)', copy=False, index=True, readonly=True)
    th_vnpt_batch_tx_id = fields.Char(string='Mã lô giao dịch VNPT', copy=False, index=True, readonly=True)
    th_doc_id = fields.Char(string='Mã tài liệu (doc_id)', required=True, copy=False, index=True, readonly=True)
    th_vnpt_tran_code = fields.Char(string='Mã giao dịch VNPT (tran_code)', copy=False, readonly=True)
    th_batch_uid = fields.Char(string='Mã gom lô eSeal', copy=False, index=True, readonly=True)

    th_sign_side = fields.Selection([
        ('company', 'Bên A (Công ty - eSeal)'),
        ('ctv', 'Bên B (CTV - App SmartCA)'),
    ], string='Chiều ký', required=True, index=True, readonly=True)
    th_environment = fields.Selection([
        ('sandbox', 'Sandbox'),
        ('production', 'Production'),
    ], string='Môi trường', required=True, default='sandbox', index=True, readonly=True)

    th_signer_uid = fields.Char(
        string='Định danh người ký (MST/CCCD)', readonly=True,
        groups='th_collaborator.th_role_collaborator_officer')
    th_cert_serial = fields.Char(string='Serial chứng thư số', readonly=True)
    th_cert_subject = fields.Char(string='Chủ thể chứng thư', readonly=True)
    th_cert_issuer = fields.Char(string='Đơn vị cấp phát', readonly=True)
    th_cert_b64 = fields.Text(string='Chứng thư số (Base64)', readonly=True)
    th_cert_chain_json = fields.Text(string='Chuỗi chứng thư (JSON)', readonly=True)

    th_prepared_attachment_id = fields.Many2one(
        'ir.attachment', string='Tệp PDF tạm (prepared_pdf)', ondelete='set null', copy=False, readonly=True)
    th_sign_context_json = fields.Text(string='Ngữ cảnh băm PAdES (JSON)', copy=False, readonly=True)
    th_hash_value = fields.Char(string='Mã băm SHA-256 (secondHash)', copy=False, readonly=True)
    th_signature_value = fields.Text(string='Chữ ký RSA (Base64)', copy=False, readonly=True)
    th_timestamp_signature = fields.Text(string='Dấu thời gian TSA (Base64)', copy=False, readonly=True)
    th_result_document_id = fields.Many2one(
        'th.collaborator.contract.document', string='Tệp PDF kết quả', ondelete='set null', copy=False, readonly=True)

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
    ], string='Trạng thái', default='queued', required=True, index=True, readonly=True)

    th_queue_job_uuid = fields.Char(string='UUID Queue Job', copy=False, readonly=True)
    th_retry_count = fields.Integer(string='Số lần đã thử lại', default=0, readonly=True)
    th_next_retry_at = fields.Datetime(string='Mốc thử lại kế tiếp', readonly=True)
    th_confirm_method = fields.Selection([
        ('sync_confirm', 'Xác nhận trực tiếp (eSeal)'),
        ('webhook', 'Push Webhook'),
        ('polling', 'UI Polling'),
        ('cron', 'Job đối soát hẹn giờ'),
    ], string='Kênh xác nhận', readonly=True)

    th_requested_at = fields.Datetime(string='Thời điểm gửi yêu cầu', default=fields.Datetime.now, readonly=True)
    th_expired_at = fields.Datetime(string='Mốc hết hạn xác nhận', index=True, readonly=True)
    th_completed_at = fields.Datetime(string='Thời điểm hoàn tất', readonly=True)
    th_duration_ms = fields.Integer(string='Thời lượng xử lý (ms)', readonly=True)

    th_error_code = fields.Char(string='Mã lỗi VNPT', index=True, readonly=True)
    th_error_message = fields.Text(string='Chi tiết lỗi', readonly=True)
    th_request_payload = fields.Text(
        string='Request Payload',
        readonly=True,
        groups='th_collaborator.th_role_collaborator_admin')
    th_response_payload = fields.Text(
        string='Response Payload',
        readonly=True,
        groups='th_collaborator.th_role_collaborator_admin')

    _sql_constraints = [
        ('th_tx_id_uniq', 'unique(th_transaction_id)', 'Mã giao dịch SmartCA đã tồn tại.'),
        ('th_doc_id_uniq', 'unique(th_doc_id)', 'Mã tài liệu ký số (doc_id) đã tồn tại.'),
    ]

    def _auto_init(self):
        """Khởi tạo Partial Unique Index tách riêng khóa chống ký trùng theo chiều Bên A (phiếu soạn) và Bên B (hợp đồng)."""
        res = super()._auto_init()
        self.env.cr.execute("""
            DROP INDEX IF EXISTS th_collaborator_sign_tx_active_uniq;
            CREATE UNIQUE INDEX IF NOT EXISTS th_collaborator_sign_tx_active_company_uniq
            ON th_collaborator_sign_transaction (th_draft_id)
            WHERE th_sign_side = 'company'
              AND th_draft_id IS NOT NULL
              AND state IN ('queued', 'processing', 'retry_waiting', 'waiting_confirm');
            CREATE UNIQUE INDEX IF NOT EXISTS th_collaborator_sign_tx_active_ctv_uniq
            ON th_collaborator_sign_transaction (th_contract_id)
            WHERE th_sign_side = 'ctv'
              AND th_contract_id IS NOT NULL
              AND state IN ('queued', 'processing', 'retry_waiting', 'waiting_confirm');
        """)
        return res

    @api.model_create_multi
    def create(self, vals_list):
        """Chặn người dùng tự tạo bản ghi lịch sử giao dịch ký số qua RPC; chỉ hệ thống tạo bằng sudo."""
        if not self.env.su:
            raise AccessError(_('Không được phép tạo trực tiếp bản ghi lịch sử giao dịch ký số.'))
        return super().create(vals_list)

    def write(self, vals):
        """Chặn người dùng tự chỉnh sửa lịch sử giao dịch ký số qua RPC; chỉ hệ thống cập nhật bằng sudo."""
        if not self.env.su:
            raise AccessError(_('Không được phép chỉnh sửa lịch sử giao dịch ký số.'))
        return super().write(vals)

    def unlink(self):
        """Chặn người dùng xóa lịch sử giao dịch ký số qua RPC để đảm bảo toàn vẹn nhật ký kiểm toán."""
        if not self.env.su:
            raise AccessError(_('Không được phép xóa lịch sử giao dịch ký số.'))
        return super().unlink()

    @api.model
    def _th_try_advisory_lock(self, contract_id, sign_side):
        """Lấy khóa tư vấn PostgreSQL cấp transaction để tuần tự hóa thao tác ký và đối soát trên một hợp đồng."""
        lock_key = f'th_smartca_{contract_id}_{sign_side}'
        self.env.cr.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s))', (lock_key,))
        row = self.env.cr.fetchone()
        return bool(row and row[0])

    @api.model
    def _th_try_advisory_lock_draft(self, draft_id, sign_side='company'):
        """Lấy khóa tư vấn PostgreSQL cấp transaction để tuần tự hóa thao tác ký Bên A trên một phiếu soạn."""
        lock_key = f'th_smartca_draft_{draft_id}_{sign_side}'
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

    def _th_mark_tx_terminal_state(self, state, error_code, error_message, confirm_method=None, response_payload=None, request_payload=None, notify=False):
        """Dọn tệp tạm và cập nhật đồng bộ trạng thái kết thúc cho giao dịch và hợp đồng liên quan."""
        now = fields.Datetime.now()
        contract_state_map = {
            'rejected': 'rejected',
            'expired': 'expired',
        }
        state_label_map = {
            'rejected': _('CTV từ chối trên App'),
            'expired': _('Hết hạn 299s'),
            'cancelled': _('Đã hủy'),
            'failed': _('Lỗi ký số'),
        }
        for tx in self:
            tx._th_cleanup_prepared_attachment()
            vals = {
                'state': state,
                'th_error_code': error_code or False,
                'th_error_message': error_message,
                'th_completed_at': now,
            }
            if confirm_method:
                vals['th_confirm_method'] = confirm_method
            if request_payload is not None:
                vals['th_request_payload'] = request_payload
            if response_payload is not None:
                vals['th_response_payload'] = response_payload
            tx.write(vals)

            side_label = _('Bên A') if tx.th_sign_side == 'company' else _('Bên B')
            status_label = state_label_map.get(state, state)
            code_suffix = f' [{error_code}]' if error_code else ''
            detail = error_message or _('Không có chi tiết bổ sung.')

            if tx.th_sign_side == 'company':
                draft = tx.th_draft_id.sudo()
                if draft and draft.state == 'approved':
                    draft.write({'th_company_sign_state': 'error'})
                target_record = draft or tx.th_contract_id.sudo()
            else:
                contract = tx.th_contract_id.sudo()
                if contract:
                    contract.write({'th_ctv_sign_state': contract_state_map.get(state, 'error')})
                target_record = contract

            if target_record:
                target_record.message_post(
                    body=_('Ký số %s (%s)%s: %s') % (side_label, status_label, code_suffix, detail)
                )
            if notify and error_message:
                tx._th_notify_sign_error(error_message)
        self._th_cancel_finished_batch_watchdogs()

    @api.model
    def _th_cancel_finished_batch_watchdogs(self, batch_uids=None):
        """Tự động hủy các queue job giám sát còn Pending khi toàn bộ lô ký số Bên A đã kết thúc (dùng sudo cho worker)."""
        batch_set = set(
            str(u).strip()
            for u in (batch_uids if batch_uids is not None else self.mapped('th_batch_uid'))
            if u
        )
        if not batch_set:
            return 0

        active_batches = set(
            self.sudo().search([
                ('th_batch_uid', 'in', list(batch_set)),
                ('state', 'in', ('queued', 'processing', 'retry_waiting')),
            ]).mapped('th_batch_uid')
        )
        finished_batches = batch_set - active_batches
        if not finished_batches:
            return 0

        QueueJob = self.env['queue.job'].sudo()
        candidate_jobs = QueueJob.search([
            ('model_name', '=', self._name),
            ('method_name', '=', '_job_watchdog_company_batch'),
            ('state', 'in', ('pending', 'wait_dependencies', 'enqueued')),
        ])
        cancelled_count = 0
        for job in candidate_jobs:
            arg_batch = str(job.args[0]).strip() if job.args else ''
            matched = arg_batch in finished_batches or any(b in (job.name or '') for b in finished_batches)
            if not matched:
                continue
            try:
                with self.env.cr.savepoint():
                    job._change_job_state('cancelled', result=_('Tự động hủy do lô ký số %s đã kết thúc.') % (arg_batch or ''))
                cancelled_count += 1
            except Exception as exc:
                _logger.warning(
                    'Không thể hủy job giám sát %s: %s',
                    job.uuid, th_crypto_helper.sanitize_log_text(str(exc), max_len=200),
                )
        return cancelled_count

    def _th_upsert_signed_document(self, contract, doc_type, file_name, pdf_bytes, uploaded_by, notes):
        """Tạo mới hoặc ghi đè tệp PDF kết quả ký số trong danh sách tài liệu của hợp đồng."""
        raw_b64 = base64.b64encode(pdf_bytes)
        DocModel = self.env['th.collaborator.contract.document'].sudo()
        existing_doc = contract.th_document_ids.filtered(lambda d: d.th_document_type == doc_type)[:1]
        if existing_doc:
            existing_doc.write({
                'name': file_name,
                'th_file': raw_b64,
                'th_file_name': file_name,
                'th_upload_date': fields.Datetime.now(),
                'th_notes': notes,
            })
            if not existing_doc.th_attachment_id:
                new_att = self.env['ir.attachment'].sudo().create({
                    'name': file_name,
                    'raw': pdf_bytes,
                    'mimetype': 'application/pdf',
                    'res_model': contract._name,
                    'res_id': contract.id,
                })
                existing_doc.write({'th_attachment_id': new_att.id})
            return existing_doc
        return DocModel.create({
            'name': file_name,
            'th_contract_id': contract.id,
            'th_document_type': doc_type,
            'th_file': raw_b64,
            'th_file_name': file_name,
            'th_uploaded_by': uploaded_by,
            'th_notes': notes,
        })

    @api.model
    def _th_reclaim_stale_processing(self, contract_ids=None, draft_ids=None, max_age_minutes=10):
        """Thu hồi các giao dịch bị kẹt ở trạng thái processing quá thời hạn do worker ngắt đột ngột."""
        cutoff = fields.Datetime.now() - timedelta(minutes=max_age_minutes)
        domain = [
            ('state', '=', 'processing'),
            ('write_date', '<', cutoff),
        ]
        if contract_ids:
            domain.append(('th_contract_id', 'in', list(contract_ids)))
        if draft_ids:
            domain.append(('th_draft_id', 'in', list(draft_ids)))
        stale_txs = self.sudo().search(domain)
        if stale_txs:
            msg = _('Giao dịch ký số bị gián đoạn quá %s phút và đã được hệ thống thu hồi để cho phép ký lại.') % max_age_minutes
            stale_txs._th_mark_tx_terminal_state('failed', 'STALE_PROCESSING', msg)
        return len(stale_txs)

    @api.model
    def _th_reclaim_dead_queue_transactions(self, contract_ids=None, draft_ids=None):
        """Thu hồi ngay các giao dịch ký Bên A đang chờ/chạy nếu queue job tương ứng đã bị hủy hoặc kết thúc."""
        domain = [
            ('th_sign_side', '=', 'company'),
            ('state', 'in', ('queued', 'processing', 'retry_waiting')),
            ('th_queue_job_uuid', '!=', False),
        ]
        if contract_ids:
            domain.append(('th_contract_id', 'in', list(contract_ids)))
        if draft_ids:
            domain.append(('th_draft_id', 'in', list(draft_ids)))
        candidates = self.sudo().search(domain)
        if not candidates:
            return 0

        uuids = [u for u in candidates.mapped('th_queue_job_uuid') if u]
        jobs = self.env['queue.job'].sudo().search([('uuid', 'in', uuids)])
        job_state_by_uuid = {j.uuid: j.state for j in jobs}
        dead_txs = candidates.filtered(
            lambda t: job_state_by_uuid.get(t.th_queue_job_uuid) in (None, 'cancelled', 'failed', 'done')
        )
        if dead_txs:
            msg = _('Tiến trình hàng đợi (Queue Job) đã bị hủy hoặc kết thúc trước khi hoàn tất, hệ thống đã giải phóng để ký lại.')
            dead_txs._th_mark_tx_terminal_state('cancelled', 'JOB_CANCELLED', msg)
        return len(dead_txs)

    @api.model
    def _th_release_by_dead_jobs(self, jobs, target_state='cancelled', reason=''):
        """Giải phóng ngay các giao dịch ký Bên A và hợp đồng thuộc những queue job vừa bị hủy hoặc failed."""
        uuids = [j.uuid for j in jobs if j.uuid]
        batch_uids = []
        tx_id_list = []
        for job in jobs:
            if job.args:
                if len(job.args) >= 1 and job.args[0]:
                    batch_uids.append(str(job.args[0]).strip())
                if len(job.args) >= 2 and isinstance(job.args[1], (list, tuple)):
                    tx_id_list.extend(int(tid) for tid in job.args[1] if tid)

        or_domains = []
        if uuids:
            or_domains.append(('th_queue_job_uuid', 'in', uuids))
        if batch_uids:
            or_domains.append(('th_batch_uid', 'in', batch_uids))
        if tx_id_list:
            or_domains.append(('id', 'in', tx_id_list))
        if not or_domains:
            return 0

        domain = [('th_sign_side', '=', 'company'), ('state', 'in', ('queued', 'processing', 'retry_waiting'))]
        if len(or_domains) == 1:
            domain.append(or_domains[0])
        elif len(or_domains) == 2:
            domain.extend(['|', or_domains[0], or_domains[1]])
        else:
            domain.extend(['|', '|', or_domains[0], or_domains[1], or_domains[2]])

        stuck_txs = self.sudo().search(domain)
        if stuck_txs:
            err_code = 'JOB_CANCELLED' if target_state == 'cancelled' else 'JOB_FAILED'
            base_msg = (
                _('Hàng đợi ký số đã bị hủy, hệ thống tự động giải phóng hợp đồng để cho phép ký lại.')
                if target_state == 'cancelled'
                else _('Tiến trình ký số gặp lỗi bất ngờ, hệ thống tự động giải phóng hợp đồng để cho phép ký lại.')
            )
            detail = f'{base_msg} ({reason})' if reason else base_msg
            stuck_txs._th_mark_tx_terminal_state(target_state, err_code, detail)
        if batch_uids:
            self._th_cancel_finished_batch_watchdogs(batch_uids)
        return len(stuck_txs)

    def action_manual_retry_company_sign(self):
        """Bấm thử ký lại Bên A thủ công từ giao dịch ký số đã lỗi hoặc đã hủy trên phiếu soạn."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
            raise AccessError(_('Chỉ Nhân viên pháp chế, Quản lý hoặc Quản trị viên mới được phép ký lại Bên A.'))
        if self.th_sign_side != 'company':
            raise UserError(_('Chức năng này chỉ áp dụng cho giao dịch ký số Bên A (eSeal).'))
        if not self.th_draft_id:
            raise UserError(_('Giao dịch ký số cũ này chưa gắn với phiếu soạn hợp đồng nên không thể ký lại tại đây.'))
        return self.th_draft_id.action_smartca_sign_company()

    def action_manual_retry_company_sign_batch(self):
        """Ký lại Bên A hàng loạt cho các phiếu soạn tương ứng với những dòng lịch sử giao dịch đã chọn."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một giao dịch ký số để ký lại Bên A.'))
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
            raise AccessError(_('Chỉ Nhân viên pháp chế, Quản lý hoặc Quản trị viên mới được phép ký lại Bên A.'))
        company_txs = self.filtered(lambda tx: tx.th_sign_side == 'company' and tx.th_draft_id)
        if not company_txs:
            raise UserError(_('Không có giao dịch ký số Bên A nào gắn với phiếu soạn trong các dòng đã chọn.'))
        drafts = company_txs.mapped('th_draft_id')
        return drafts.action_smartca_sign_company_batch()

    def _th_notify_sign_error(self, error_message):
        """Gửi activity nhắc nhở người phụ trách phiếu soạn hoặc hợp đồng khi giao dịch ký số gặp lỗi (dùng sudo cho job nền)."""
        self.ensure_one()
        record = self.th_draft_id.sudo() if self.th_sign_side == 'company' and self.th_draft_id else self.th_contract_id.sudo()
        if not record:
            return
        target_user = record.user_id or self.env.ref('base.user_admin', raise_if_not_found=False)
        if target_user:
            record.activity_schedule(
                'mail.mail_activity_data_todo',
                user_id=target_user.id,
                summary=_('Lỗi ký số %s') % (record.th_code or record.name),
                note=error_message,
            )

    def _th_prepare_company_pdf_hash(self, config):
        """Đọc tệp PDF gốc của phiếu soạn, chèn ô chữ ký Bên A và tính mã băm tầng 2 trong savepoint riêng."""
        self.ensure_one()
        draft = self.th_draft_id.sudo()
        if not draft:
            raise UserError(_('Giao dịch ký số Bên A chưa gắn với phiếu soạn hợp đồng.'))

        if not draft.th_raw_pdf_file:
            draft._th_render_approved_pdf()
        pdf_bytes = base64.b64decode(draft.th_raw_pdf_file) if draft.th_raw_pdf_file else False
        if not pdf_bytes:
            raise UserError(_('Phiếu soạn "%s" chưa có tệp PDF gốc để ký số Bên A.') % (draft.th_code or draft.name))

        if not config.th_eseal_cert_b64:
            raise UserError(_('Cấu hình SmartCA "%s" chưa có chứng thư số eSeal. Vui lòng bấm Kiểm tra kết nối trước.') % config.name)
        if config.th_eseal_cert_valid_to and fields.Datetime.now() > config.th_eseal_cert_valid_to:
            raise UserError(_('Chứng thư số eSeal trên cấu hình "%s" đã hết hạn hiệu lực.') % config.name)

        fallback_cfg = draft._th_get_smartca_fallback_box_config(config)
        boxes = th_pdf_service.locate_signature_boxes(pdf_bytes, fallback_config=fallback_cfg, sides=('company', 'ctv'))
        draft.th_sign_positions_json = json.dumps(boxes, ensure_ascii=False)

        signer_meta = {
            'side': 'company',
            'field_name': th_pdf_service.FIELD_NAME_COMPANY,
            'signer_name': config.th_eseal_cert_subject or self.env.company.name,
            'issuer_name': 'VNPT Certification Authority',
            'reason': _('Ký số hợp đồng CTV %s') % (draft.th_code or ''),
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
            signer_meta=signer_meta,
            visual_opts=visual_opts,
        )

        self._th_cleanup_prepared_attachment()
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
            'th_cert_issuer': 'VNPT Certification Authority',
            'th_cert_b64': config.th_eseal_cert_b64,
            'th_cert_chain_json': config.th_eseal_cert_chain_json,
            'th_signer_uid': config.th_eseal_user_id,
        })

    def _th_finalize_company_signed_pdf(self):
        """Nhúng chữ ký RSA eSeal vào tệp tạm, lưu bản PDF đã ký lên phiếu soạn và tự động tạo hợp đồng nếu cấu hình bật."""
        self.ensure_one()
        draft = self.th_draft_id.sudo()
        if not draft:
            raise UserError(_('Giao dịch ký số Bên A chưa gắn với phiếu soạn hợp đồng.'))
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

        file_name = f'{draft.th_code or draft.id}_company_signed.pdf'
        now = fields.Datetime.now()
        duration_ms = int((now - self.th_requested_at).total_seconds() * 1000) if self.th_requested_at else 0
        self._th_cleanup_prepared_attachment()
        draft.write({
            'th_company_signed_pdf': base64.b64encode(signed_bytes),
            'th_company_signed_pdf_name': file_name,
            'th_company_sign_state': 'signed',
            'state': 'company_signed',
        })
        result_att = self.env['ir.attachment'].sudo().search([
            ('res_model', '=', draft._name),
            ('res_id', '=', draft.id),
            ('res_field', '=', 'th_company_signed_pdf'),
        ], order='id desc', limit=1)
        self.write({
            'state': 'signed',
            'th_confirm_method': 'sync_confirm',
            'th_completed_at': now,
            'th_duration_ms': max(0, duration_ms),
            'th_error_code': False,
            'th_error_message': False,
            'th_result_attachment_id': result_att.id if result_att else False,
        })
        draft.message_post(
            body=_('Hệ thống đã hoàn tất ký số Bên A (eSeal VNPT SmartCA) và lưu tệp "%s".') % file_name
        )
        self._th_cancel_finished_batch_watchdogs()

    def _th_auto_create_contract_if_needed(self, config):
        """Tự động chuyển phiếu soạn sang Hợp đồng chính thức sau khi ký số Bên A nếu cấu hình Setting được bật."""
        self.ensure_one()
        draft = self.th_draft_id.sudo()
        if not draft or draft.state != 'company_signed':
            return
        auto_create = self.env['th.collaborator.smartca.config']._get_automation_flag(
            'th_collaborator_smartca.auto_create_contract_after_sign',
            config=config,
            fallback_field='th_auto_create_contract_after_sign',
        )
        if not auto_create:
            return
        try:
            with self.env.cr.savepoint():
                draft._action_create_official_contract()
        except Exception as exc:
            _logger.warning(
                'Ký số Bên A thành công nhưng tự động tạo hợp đồng cho phiếu soạn %s thất bại: %s',
                draft.id, th_crypto_helper.sanitize_log_text(str(exc), max_len=300),
            )

    @api.model
    def _job_process_company_sign_batch(self, batch_uid, tx_ids):
        """Job chạy ngầm trên kênh root.smartca:1 xử lý ký lô eSeal Bên A và luôn giải phóng trạng thái khi kết thúc hoặc lỗi."""
        txs = self.sudo().browse(tx_ids).exists().filtered(lambda t: t.state in ('queued', 'retry_waiting', 'processing'))
        if not txs:
            self._th_cancel_finished_batch_watchdogs([batch_uid])
            return

        try:
            self._th_execute_company_sign_batch(batch_uid, txs)
        except Exception as exc:
            err_msg = _('Lỗi bất ngờ khi xử lý lô ký số %s: %s') % (batch_uid, str(exc))
            _logger.exception('Lỗi bất ngờ trong _job_process_company_sign_batch lô %s', batch_uid)
            self.env.cr.rollback()
            remaining = self.sudo().browse(tx_ids).exists().filtered(
                lambda t: t.state in ('queued', 'retry_waiting', 'processing')
            )
            if remaining:
                remaining._th_mark_tx_terminal_state('failed', 'BATCH_UNEXPECTED_ERROR', err_msg, notify=True)
                self.env.cr.commit()
        finally:
            leftover = self.sudo().search([
                ('id', 'in', list(tx_ids or [])),
                ('th_sign_side', '=', 'company'),
                ('state', 'in', ('queued', 'retry_waiting', 'processing')),
            ])
            if leftover:
                msg = _('Lô ký số %s đã kết thúc nhưng còn giao dịch chưa hoàn tất, hệ thống tự động giải phóng để ký lại.') % batch_uid
                leftover._th_mark_tx_terminal_state('failed', 'BATCH_INCOMPLETE', msg, notify=True)
                self.env.cr.commit()
            self._th_cancel_finished_batch_watchdogs([batch_uid])

    def _th_execute_company_sign_batch(self, batch_uid, txs):
        """Thực thi toàn bộ các bước chuẩn bị hash, gọi API ký VNPT và nhúng chữ ký PDF cho một lô Bên A."""
        config = txs[0].sudo().th_config_id or self.env['th.collaborator.smartca.config']._get_active_config()
        if not config:
            txs._th_mark_tx_terminal_state('failed', 'NO_CONFIG', _('Không tìm thấy cấu hình VNPT SmartCA đang kích hoạt.'))
            return

        job_uuid = self.env.context.get('job_uuid') or ''
        pending_txs = self.env['th.collaborator.sign.transaction'].sudo()
        already_signed_txs = self.env['th.collaborator.sign.transaction'].sudo()

        for tx in txs:
            draft = tx.th_draft_id.sudo()
            if not draft or draft.state != 'approved':
                tx._th_cleanup_prepared_attachment()
                tx.write({
                    'state': 'cancelled',
                    'th_completed_at': fields.Datetime.now(),
                    'th_error_message': _('Phiếu soạn không còn ở trạng thái Đã duyệt trước khi ký số.'),
                })
                if draft and draft.th_company_sign_state in ('queued', 'signing'):
                    draft.write({'th_company_sign_state': 'none'})
                continue

            tx.write({
                'state': 'processing',
                'th_queue_job_uuid': job_uuid or tx.th_queue_job_uuid,
            })
            draft.write({'th_company_sign_state': 'signing'})
            if tx.th_signature_value:
                already_signed_txs |= tx
                continue

            if tx.th_prepared_attachment_id and tx.th_prepared_attachment_id.raw and tx.th_hash_value:
                pending_txs |= tx
                continue

            try:
                with self.env.cr.savepoint():
                    tx._th_prepare_company_pdf_hash(config)
                pending_txs |= tx
            except Exception as exc:
                err_msg = str(exc)
                _logger.warning(
                    'Lỗi chuẩn bị PDF Bên A lô %s cho phiếu soạn %s: %s',
                    batch_uid, draft.id, th_crypto_helper.sanitize_log_text(err_msg, max_len=300),
                )
                tx._th_mark_tx_terminal_state('failed', 'PDF_PREPARE_ERROR', err_msg, notify=True)

        self.env.cr.commit()

        for tx in already_signed_txs:
            try:
                with self.env.cr.savepoint():
                    tx._th_finalize_company_signed_pdf()
                self.env.cr.commit()
            except Exception as exc:
                tx._th_mark_tx_terminal_state('failed', 'PDF_EMBED_ERROR', str(exc), notify=True)
                self.env.cr.commit()
                continue
            tx._th_auto_create_contract_if_needed(config)
            self.env.cr.commit()

        if not pending_txs:
            return

        try:
            secrets_map = config._get_decrypted_secrets()
        except Exception as exc:
            pending_txs._th_mark_tx_terminal_state('failed', 'TOTP_PREPARE_ERROR', str(exc), notify=True)
            return

        ready_to_embed = self.env['th.collaborator.sign.transaction'].sudo()
        with config._build_client() as client:
            ready_to_embed = self._th_sign_eseal_group_with_fallback(
                client, config, secrets_map, pending_txs, batch_uid
            )

        for tx in ready_to_embed:
            try:
                with self.env.cr.savepoint():
                    tx._th_finalize_company_signed_pdf()
                self.env.cr.commit()
            except Exception as exc:
                err_msg = _('Lỗi khi nhúng chữ ký Bên A vào PDF (lô %s): %s') % (batch_uid, str(exc))
                tx._th_mark_tx_terminal_state('failed', 'PDF_EMBED_ERROR', err_msg, notify=True)
                self.env.cr.commit()
                continue
            tx._th_auto_create_contract_if_needed(config)
            self.env.cr.commit()

    def _th_sign_eseal_group_with_fallback(self, client, config, secrets_map, tx_group, batch_uid):
        """Gọi API ký lô eSeal và tự động chia đôi đệ quy khi gặp lỗi để cô lập đúng giao dịch lỗi, bảo toàn các giao dịch hợp lệ."""
        ready_to_embed = self.env['th.collaborator.sign.transaction'].sudo()
        if not tx_group:
            return ready_to_embed

        sign_files = [
            {
                'doc_id': tx.th_doc_id,
                'data_to_be_signed': tx.th_hash_value,
                'file_type': 'pdf',
                'sign_type': 'hash',
            }
            for tx in tx_group
        ]

        try:
            otp_code = th_crypto_helper.generate_totp(secrets_map['eseal_totp_secret'])
        except Exception as exc:
            tx_group._th_mark_tx_terminal_state('failed', 'TOTP_PREPARE_ERROR', str(exc), notify=True)
            self.env.cr.commit()
            return ready_to_embed

        batch_tx_uuid = str(uuid.uuid4())
        req_masked = ''
        resp_masked = ''
        try:
            try:
                res = client.sign_eseal_batch(
                    user_id=config.th_eseal_user_id,
                    password=secrets_map['eseal_password'],
                    cert_serial=config.th_eseal_serial_number,
                    sign_files=sign_files,
                    otp=otp_code,
                    transaction_id=batch_tx_uuid,
                )
            finally:
                req_masked = client.last_request_masked
                resp_masked = client.last_response_masked
        except SmartCAError as exc:
            if len(tx_group) > 1:
                _logger.warning(
                    'Lô eSeal %s (%s tài liệu) gặp lỗi [%s], tự động chia đôi để cô lập giao dịch lỗi.',
                    batch_uid, len(tx_group), exc.code,
                )
                mid = len(tx_group) // 2
                ready_to_embed |= self._th_sign_eseal_group_with_fallback(
                    client, config, secrets_map, tx_group[:mid], batch_uid
                )
                ready_to_embed |= self._th_sign_eseal_group_with_fallback(
                    client, config, secrets_map, tx_group[mid:], batch_uid
                )
                return ready_to_embed

            tx_group._th_mark_tx_terminal_state(
                'failed', exc.code, exc.message,
                request_payload=req_masked, response_payload=resp_masked, notify=True,
            )
            self.env.cr.commit()
            return ready_to_embed

        signatures_map = res.get('signatures') or {}
        for tx in tx_group:
            sig_info = signatures_map.get(tx.th_doc_id)
            if not sig_info or not sig_info.get('signature_value'):
                err_msg = _('Phản hồi lô eSeal %s từ VNPT không có chữ ký cho tài liệu %s.') % (batch_uid, tx.th_doc_id)
                tx._th_mark_tx_terminal_state(
                    'failed', 'MISSING_SIGNATURE', err_msg,
                    request_payload=req_masked, response_payload=resp_masked, notify=True,
                )
                continue

            tx.write({
                'th_vnpt_batch_tx_id': batch_tx_uuid,
                'th_vnpt_tran_code': res.get('tran_code') or tx.th_vnpt_tran_code,
                'th_signature_value': sig_info['signature_value'],
                'th_timestamp_signature': sig_info.get('timestamp_signature') or False,
                'th_request_payload': req_masked,
                'th_response_payload': resp_masked,
            })
            ready_to_embed |= tx
        self.env.cr.commit()
        return ready_to_embed

    @api.model
    def _job_watchdog_company_batch(self, batch_uid):
        """Job canh hạn chạy đúng một lần sau 660 giây để giải phóng các giao dịch bị kẹt ở processing nếu worker chết."""
        cutoff = fields.Datetime.now() - timedelta(minutes=10)
        stuck_txs = self.sudo().search([
            ('th_batch_uid', '=', batch_uid),
            ('state', '=', 'processing'),
            ('write_date', '<=', cutoff),
        ])
        if stuck_txs:
            msg = _('Giao dịch ký số lô %s bị kẹt ở trạng thái đang xử lý quá 10 phút và đã được tự động thu hồi.') % batch_uid
            stuck_txs._th_mark_tx_terminal_state('failed', 'WATCHDOG_TIMEOUT', msg, notify=True)

    @api.model
    def _job_send_ctv_invite_mail(self, contract_id):
        """Job tách riêng gửi email mời CTV ký số VNPT SmartCA sau khi Bên A ký xong (dùng sudo cho worker)."""
        contract = self.env['th.collaborator.contract'].sudo().browse(contract_id).exists()
        if not contract or contract.state not in ('draft', 'mail_error'):
            return
        if contract.th_company_sign_state != 'signed':
            return
        if not contract.th_completion_deadline:
            contract.write({'th_completion_deadline': contract.date_end or (fields.Date.context_today(contract) + timedelta(days=7))})

        template = contract._get_mail_template_from_param(
            'th_collaborator_smartca.invite_mail_template_id',
            'th_collaborator_smartca.th_smartca_invite_mail_template',
        ) or contract._get_contract_mail_template()
        if not template or not contract.th_email or not contract.user_id.email:
            err_msg = _('Không thể tự động gửi email mời ký SmartCA do thiếu thông tin email hoặc mẫu thư.')
            contract.write({'state': 'mail_error', 'th_mail_error': err_msg})
            contract.message_post(body=err_msg)
            return

        company_attachments = contract._get_company_mail_attachments()
        if not company_attachments:
            err_msg = _('Không thể tự động gửi email mời ký SmartCA do thiếu tệp hợp đồng công ty đã ký.')
            contract.write({'state': 'mail_error', 'th_mail_error': err_msg})
            contract.message_post(body=err_msg)
            return

        try:
            attachment_commands, _all_attachments = contract._th_merge_mail_attachments(template, company_attachments)
            email_values = {
                'email_from': contract.user_id.email_formatted,
                'reply_to': contract.user_id.email_formatted,
                'attachment_ids': attachment_commands,
            }
            email_cc = contract._get_contract_mail_cc()
            if email_cc:
                email_values['email_cc'] = email_cc
            mail_id = template.sudo().with_context(th_skip_mail_state_sync=True).send_mail(
                contract.id, force_send=True, email_values=email_values
            )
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
            _logger.warning(
                'Gửi email mời ký SmartCA thất bại cho HĐ %s: %s',
                contract.id, th_crypto_helper.sanitize_log_text(str(exc), max_len=300),
            )
            err_detail = _('Lỗi máy chủ SMTP khi gửi email mời ký SmartCA.')
            contract.write({'state': 'mail_error', 'th_mail_error': err_detail})
            contract.message_post(body=err_detail)

    @api.model
    def _job_check_ctv_sign_timeout(self, tx_id, attempt=1):
        """Job hẹn giờ chạy sau 315 giây để đối soát mất Webhook, tự hẹn lại bằng queue job nếu gặp lỗi mạng tạm thời."""
        tx = self.sudo().browse(tx_id).exists()
        if not tx or tx.state != 'waiting_confirm':
            return
        result_state = tx._th_verify_and_finalize_ctv_tx(confirm_method='cron')
        if result_state != 'waiting_confirm':
            return

        if attempt < 3:
            delay_seconds = 60 * attempt
            tx.with_delay(
                channel='root.smartca',
                eta=delay_seconds,
                max_retries=1,
                description=_('Đối soát lại giao dịch ký số Bên B %s (lần %s)') % (tx.th_doc_id, attempt + 1),
            )._job_check_ctv_sign_timeout(tx.id, attempt=attempt + 1)
            return

        if tx.th_expired_at and fields.Datetime.now() >= tx.th_expired_at:
            tx._th_mark_tx_terminal_state(
                'expired',
                'STATUS_CHECK_TIMEOUT',
                _('Phiên chờ xác nhận ký đã hết hạn và không thể đối soát trạng thái từ VNPT do lỗi kết nối.'),
                confirm_method='cron',
            )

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
        if not (
            sig_a and sig_b
            and sig_a.get('intact') and sig_a.get('valid') and sig_a.get('diff_ok')
            and sig_b.get('intact') and sig_b.get('valid') and sig_b.get('diff_ok')
        ):
            raise UserError(_('Tệp PDF sau khi nhúng chữ ký Bên B chưa đạt đủ 2 chữ ký số hợp lệ và nguyên vẹn.'))

        file_name = f'{contract.th_code or contract.id}_final_signed.pdf'
        result_doc = self._th_upsert_signed_document(
            contract,
            'final_signed',
            file_name,
            final_bytes,
            'ctv',
            _('Hoàn tất đủ 2 chữ ký số VNPT SmartCA (doc_id: %s).') % self.th_doc_id,
        )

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
        })
        contract.message_post(
            body=_('CTV đã ký số VNPT SmartCA thành công (%s). Đã kiểm tra đủ 2 chữ ký hợp lệ trên tệp "%s".') % (
                confirm_method, file_name
            )
        )

        ConfigModel = self.env['th.collaborator.smartca.config']
        config = self.sudo().th_config_id or ConfigModel._get_active_config()
        auto_close = ConfigModel._get_automation_flag(
            'th_collaborator_smartca.auto_close_after_ctv_sign',
            config=config,
            fallback_field='th_auto_close_after_ctv_sign',
        )
        if config and auto_close and contract.state not in ('close', 'cancel'):
            if contract.th_email and contract.th_final_attachment_id:
                try:
                    with self.env.cr.savepoint():
                        contract.th_action_send_final_contract_mail()
                except Exception as exc:
                    _logger.warning(
                        'Lưu chữ ký CTV thành công nhưng gửi email hoàn tất HĐ %s thất bại: %s',
                        contract.id, th_crypto_helper.sanitize_log_text(str(exc), max_len=300),
                    )
                    contract.write({'state': 'close'})
                    contract.message_post(body=_('Đã chốt Hoàn tất hợp đồng nhưng gửi email bản hoàn tất cho CTV thất bại.'))
            else:
                contract.write({'state': 'close'})

    def _th_verify_and_finalize_ctv_tx(self, confirm_method='webhook'):
        """Khóa advisory lock, gọi ngược API /status xác minh kết quả từ VNPT rồi nhúng PDF hoặc cập nhật từ chối/hết hạn."""
        self.ensure_one()
        if not self._th_try_advisory_lock(self.th_contract_id.id, 'ctv'):
            return self.state

        self.invalidate_recordset()
        if self.th_contract_id.state in ('close', 'cancel'):
            if self.state in ACTIVE_TX_STATES:
                self._th_cleanup_prepared_attachment()
                self.write({
                    'state': 'cancelled',
                    'th_completed_at': fields.Datetime.now(),
                    'th_error_message': _('Hợp đồng đã hoàn tất hoặc đã hủy trước khi chốt chữ ký Bên B.'),
                })
            return self.state
        if self.state == 'signed':
            return 'signed'
        if self.state not in ('waiting_confirm', 'processing'):
            return self.state

        config = self.sudo().th_config_id or self.env['th.collaborator.smartca.config']._get_active_config()
        if not config:
            return self.state

        req_masked = ''
        resp_masked = ''
        try:
            with config._build_client() as client:
                try:
                    status_res = client.get_sign_status(self.th_transaction_id)
                finally:
                    req_masked = client.last_request_masked
                    resp_masked = client.last_response_masked
        except SmartCATransientError as exc:
            _logger.warning(
                'Lỗi tạm thời khi hỏi /status giao dịch %s: %s',
                self.th_transaction_id, th_crypto_helper.sanitize_log_text(exc.message, max_len=300),
            )
            return self.state
        except SmartCAPermanentError as exc:
            self._th_mark_tx_terminal_state(
                'failed', exc.code, exc.message,
                request_payload=req_masked, response_payload=resp_masked,
            )
            return 'failed'

        norm_status = status_res.get('status')
        if norm_status == 'signed':
            signatures = status_res.get('signatures') or {}
            sig_info = signatures.get(self.th_doc_id)
            if not sig_info or not sig_info.get('signature_value'):
                if confirm_method == 'cron' and self.th_expired_at and fields.Datetime.now() >= self.th_expired_at:
                    self._th_mark_tx_terminal_state(
                        'failed', 'MISSING_SIGNATURE',
                        _('VNPT báo đã ký nhưng không trả về chữ ký cho tài liệu %s.') % self.th_doc_id,
                        confirm_method=confirm_method,
                        request_payload=req_masked,
                        response_payload=resp_masked,
                        notify=True,
                    )
                    return 'failed'
                return self.state
            self.write({
                'th_signature_value': sig_info['signature_value'],
                'th_timestamp_signature': sig_info.get('timestamp_signature') or False,
                'th_request_payload': req_masked,
                'th_response_payload': resp_masked,
            })
            try:
                with self.env.cr.savepoint():
                    self._th_finalize_ctv_signed_pdf(confirm_method=confirm_method)
                return 'signed'
            except Exception as exc:
                err_msg = _('Lỗi khi nhúng chữ ký Bên B vào PDF: %s') % str(exc)
                _logger.warning(
                    'Lỗi nhúng PDF Bên B giao dịch %s: %s',
                    self.th_doc_id, th_crypto_helper.sanitize_log_text(err_msg, max_len=300),
                )
                self._th_mark_tx_terminal_state(
                    'failed', 'PDF_EMBED_ERROR', err_msg,
                    confirm_method=confirm_method, request_payload=req_masked,
                    response_payload=resp_masked, notify=True,
                )
                return 'failed'

        if norm_status == 'rejected':
            msg = status_res.get('error_message') or _('CTV đã từ chối xác nhận ký trên ứng dụng VNPT SmartCA.')
            self._th_mark_tx_terminal_state(
                'rejected', status_res.get('error_code') or '4002', msg,
                confirm_method=confirm_method, request_payload=req_masked, response_payload=resp_masked,
            )
            return 'rejected'

        if norm_status == 'expired' or (
            confirm_method == 'cron' and self.th_expired_at and fields.Datetime.now() >= self.th_expired_at
        ):
            msg = _('Phiên chờ xác nhận ký trên ứng dụng VNPT SmartCA đã hết hạn.')
            self._th_mark_tx_terminal_state(
                'expired', status_res.get('error_code') or '4003', msg,
                confirm_method=confirm_method, request_payload=req_masked, response_payload=resp_masked,
            )
            return 'expired'

        if norm_status == 'failed':
            msg = status_res.get('error_message') or _('Giao dịch ký số Bên B thất bại trên hệ thống VNPT.')
            self._th_mark_tx_terminal_state(
                'failed', status_res.get('error_code') or 'FAILED', msg,
                confirm_method=confirm_method, request_payload=req_masked, response_payload=resp_masked,
            )
            return 'failed'

        return 'waiting_confirm'
