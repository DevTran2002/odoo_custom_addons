# -*- coding: utf-8 -*-
import uuid

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .th_collaborator_sign_transaction import ACTIVE_TX_STATES


class ThCollaboratorContract(models.Model):
    """Mở rộng Hợp đồng CTV để theo dõi tiến trình ký số hai chiều VNPT SmartCA và lịch sử giao dịch."""
    _inherit = 'th.collaborator.contract'

    th_company_sign_state = fields.Selection([
        ('none', 'Chưa ký'),
        ('queued', 'Chờ ký lô'),
        ('signing', 'Đang gọi API'),
        ('signed', 'Đã ký Bên A'),
        ('error', 'Lỗi ký số'),
    ], string='Trạng thái ký số Bên A', default='none', readonly=True, copy=False, tracking=True, index=True)

    th_ctv_sign_state = fields.Selection([
        ('none', 'Chưa gửi ký'),
        ('waiting_confirm', 'Chờ xác nhận App'),
        ('signed', 'CTV đã ký số'),
        ('expired', 'Hết hạn 299s'),
        ('rejected', 'CTV từ chối trên App'),
        ('error', 'Lỗi kỹ thuật'),
    ], string='Trạng thái ký số Bên B', default='none', readonly=True, copy=False, tracking=True, index=True)

    th_last_sign_error = fields.Text(string='Lỗi ký số gần nhất', readonly=True, copy=False)
    th_sign_positions_json = fields.Text(string='Tọa độ chữ ký PDF (JSON)', readonly=True, copy=False)

    th_sign_transaction_ids = fields.One2many(
        'th.collaborator.sign.transaction', 'th_contract_id',
        string='Lịch sử giao dịch ký số')
    th_sign_transaction_count = fields.Integer(
        string='Số giao dịch ký số', compute='_compute_sign_transaction_count')
    th_smartca_sign_url = fields.Char(
        string='Link ký số SmartCA', compute='_compute_smartca_sign_url')

    @api.depends('th_sign_transaction_ids')
    def _compute_sign_transaction_count(self):
        """Đếm tổng số lượt giao dịch ký số phát sinh trên hợp đồng."""
        for rec in self:
            rec.th_sign_transaction_count = len(rec.th_sign_transaction_ids)

    @api.depends('th_access_token')
    def _compute_smartca_sign_url(self):
        """Dựng đường dẫn cổng ký số trực tuyến VNPT SmartCA dành cho CTV."""
        for rec in self:
            rec.th_smartca_sign_url = rec.th_access_token and '%s/th_collaborator/smartca/sign/%s' % (
                rec.get_base_url().rstrip('/'), rec.th_access_token
            ) or False

    def _get_company_mail_attachments(self):
        """Ưu tiên lấy bản công ty đã ký số (company_signed) để đính kèm gửi CTV khi hợp đồng đã ký số Bên A."""
        self.ensure_one()
        signed_docs = self.th_document_ids.filtered(lambda d: d.th_document_type == 'company_signed')
        signed_atts = signed_docs.mapped('th_attachment_id')
        if signed_atts:
            return signed_atts
        return super()._get_company_mail_attachments()

    def _get_contract_mail_template(self):
        """Ưu tiên mẫu email kèm link ký số SmartCA khi hợp đồng đã hoàn tất chữ ký số Bên A."""
        if len(self) == 1 and self.th_company_sign_state == 'signed':
            config = self.env['th.collaborator.smartca.config']._get_active_config()
            if config:
                smartca_tpl = self.env.ref('th_collaborator_smartca.th_smartca_invite_mail_template', raise_if_not_found=False)
                if smartca_tpl:
                    return smartca_tpl
        return super()._get_contract_mail_template()

    def _th_get_smartca_fallback_box_config(self, smartca_config=None):
        """Tổng hợp tọa độ dự phòng tầng 3 theo thứ tự ưu tiên từ mẫu hợp đồng đến cấu hình SmartCA chung."""
        self.ensure_one()
        cfg = smartca_config or self.env['th.collaborator.smartca.config']._get_active_config()
        tpl = self.th_contract_template_id

        sign_a_page = cfg.th_default_sign_a_page if cfg else -1
        sign_a_rect = cfg.th_default_sign_a_rect if cfg else '58,132,238,197'
        sign_b_page = cfg.th_default_sign_b_page if cfg else -1
        sign_b_rect = cfg.th_default_sign_b_rect if cfg else '336,132,516,197'

        if tpl:
            if getattr(tpl, 'th_sign_a_rect', False):
                sign_a_rect = tpl.th_sign_a_rect
            if getattr(tpl, 'th_sign_a_page', 0) != 0:
                sign_a_page = tpl.th_sign_a_page
            if getattr(tpl, 'th_sign_b_rect', False):
                sign_b_rect = tpl.th_sign_b_rect
            if getattr(tpl, 'th_sign_b_page', 0) != 0:
                sign_b_page = tpl.th_sign_b_page

        return {
            'th_sign_a_page': sign_a_page,
            'th_sign_a_rect': sign_a_rect,
            'th_sign_b_page': sign_b_page,
            'th_sign_b_rect': sign_b_rect,
        }

    @api.model_create_multi
    def create(self, vals_list):
        """Chặn ghi trực tiếp các trường trạng thái ký số SmartCA qua RPC khi tạo mới hợp đồng."""
        smartca_protected = {'th_company_sign_state', 'th_ctv_sign_state', 'th_last_sign_error', 'th_sign_positions_json'}
        if not self.env.su:
            for vals in vals_list:
                if smartca_protected.intersection(vals.keys()):
                    raise AccessError(_('Không được phép tự gán trạng thái hoặc dữ liệu kỹ thuật ký số SmartCA.'))
        return super().create(vals_list)

    def _th_cancel_active_sign_transactions(self, reason):
        """Hủy các giao dịch ký số đang hoạt động và đặt lại trạng thái ký trên hợp đồng (dùng sudo hẹp cho bảng lịch sử)."""
        active_txs = self.env['th.collaborator.sign.transaction'].sudo().search([
            ('th_contract_id', 'in', self.ids),
            ('state', 'in', ACTIVE_TX_STATES),
        ])
        if active_txs:
            active_txs._th_cleanup_prepared_attachment()
            active_txs.write({
                'state': 'cancelled',
                'th_completed_at': fields.Datetime.now(),
                'th_error_message': reason,
            })
        self.sudo().write({
            'th_company_sign_state': 'none',
            'th_ctv_sign_state': 'none',
            'th_last_sign_error': False,
        })

    def write(self, vals):
        """Chặn ghi trực tiếp trường SmartCA, tự động đẩy lô ký eSeal khi duyệt và hủy giao dịch khi hủy/trả Dự thảo."""
        smartca_protected = {'th_company_sign_state', 'th_ctv_sign_state', 'th_last_sign_error', 'th_sign_positions_json'}
        if not self.env.su and smartca_protected.intersection(vals.keys()):
            raise AccessError(_('Không được phép chỉnh sửa trực tiếp trạng thái hoặc dữ liệu kỹ thuật ký số SmartCA.'))

        old_states = {rec.id: rec.state for rec in self} if 'state' in vals else {}
        res = super().write(vals)

        if vals.get('th_draft_id'):
            newly_linked = self.filtered(lambda c: c.state == 'draft' and c.th_company_sign_state != 'signed')
            if newly_linked:
                ConfigModel = self.env['th.collaborator.smartca.config']
                config = ConfigModel._get_active_config()
                if config and ConfigModel._get_automation_flag(
                    'th_collaborator_smartca.auto_sign_on_approve',
                    config=config,
                    fallback_field='th_auto_sign_on_approve',
                ):
                    newly_linked._th_enqueue_company_sign(raise_if_empty=False)

        if vals.get('state') in ('cancel', 'draft') and not vals.get('th_draft_id'):
            if not (self.env.su or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
                raise AccessError(_('Chỉ Nhân viên pháp chế hoặc Quản lý mới có quyền hủy hoặc trả hợp đồng về Dự thảo.'))
            reason = _('Hợp đồng đã bị hủy.') if vals.get('state') == 'cancel' else _('Hợp đồng đã trả về Dự thảo.')
            self._th_cancel_active_sign_transactions(reason)
        return res

    def _th_has_company_raw_pdf(self):
        """Kiểm tra hợp đồng đã có tệp PDF gốc chưa ký (company_raw) hoặc tệp PDF công ty để ký số Bên A."""
        self.ensure_one()
        if self.th_document_ids.filtered(lambda d: d.th_document_type == 'company_raw'):
            return True
        return bool(self.th_company_attachment_ids.filtered(
            lambda a: (a.mimetype == 'application/pdf') or (a.name or '').lower().endswith('.pdf')
        ))

    def _th_enqueue_company_sign(self, raise_if_empty=True):
        """Khóa tư vấn từng hợp đồng, tạo giao dịch queued, chia lô theo batch_size và đẩy queue_job kênh root.smartca."""
        config = self.env['th.collaborator.smartca.config']._get_active_config(raise_if_missing=raise_if_empty)
        if not config:
            return {'queued_count': 0, 'skipped': []}

        TxModel = self.env['th.collaborator.sign.transaction'].sudo()
        TxModel._th_reclaim_stale_processing(contract_ids=self.ids, max_age_minutes=10)
        TxModel._th_reclaim_dead_queue_transactions(contract_ids=self.ids)

        eligible_contracts = self.env['th.collaborator.contract']
        skipped = []
        for rec in self:
            if rec.state in ('close', 'cancel'):
                skipped.append((rec, _('Hợp đồng đã hoàn tất hoặc đã hủy')))
                continue
            if rec.state != 'draft':
                skipped.append((rec, _('Hợp đồng không ở trạng thái Dự thảo')))
                continue
            if rec.th_company_sign_state == 'signed':
                skipped.append((rec, _('Hợp đồng đã ký số Bên A trước đó')))
                continue
            if not rec._th_has_company_raw_pdf():
                skipped.append((rec, _('Chưa có tệp PDF gốc (company_raw) để ký số')))
                continue
            if not TxModel._th_try_advisory_lock(rec.id, 'company'):
                skipped.append((rec, _('Hợp đồng đang được tiến trình khác xử lý ký số')))
                continue

            active_tx = TxModel.search([
                ('th_contract_id', '=', rec.id),
                ('th_sign_side', '=', 'company'),
                ('state', 'in', ACTIVE_TX_STATES),
            ], limit=1)
            if active_tx:
                skipped.append((rec, _('Đang có giao dịch ký Bên A ở trạng thái chờ/đang xử lý')))
                continue
            eligible_contracts |= rec

        if not eligible_contracts:
            if raise_if_empty:
                details = self._format_batch_skip_lines(skipped)
                raise UserError(_('Không có hợp đồng nào đủ điều kiện ký số Bên A.\n%s') % details)
            return {'queued_count': 0, 'skipped': skipped}

        batch_size = max(1, min(50, int(config.th_batch_size or 15)))
        contract_list = list(eligible_contracts)
        total_queued = 0

        for idx in range(0, len(contract_list), batch_size):
            chunk = contract_list[idx:idx + batch_size]
            batch_uid = f'BATCH-{uuid.uuid4().hex[:12].upper()}'
            created_txs = self.env['th.collaborator.sign.transaction'].sudo()
            for contract in chunk:
                tx = TxModel.create({
                    'th_contract_id': contract.id,
                    'th_config_id': config.id,
                    'th_transaction_id': str(uuid.uuid4()),
                    'th_doc_id': f'DOCA-{contract.id}-{uuid.uuid4().hex[:8].upper()}',
                    'th_batch_uid': batch_uid,
                    'th_sign_side': 'company',
                    'th_environment': config.th_environment,
                    'th_signer_uid': config.th_eseal_user_id,
                    'state': 'queued',
                    'th_requested_at': fields.Datetime.now(),
                })
                created_txs |= tx
                contract.sudo().write({
                    'th_company_sign_state': 'queued',
                    'th_last_sign_error': False,
                })
                total_queued += 1

            job_desc = _('Ký số eSeal Bên A lô %s (%s hợp đồng)') % (batch_uid, len(created_txs))
            delayed = TxModel.with_delay(
                channel='root.smartca',
                max_retries=1,
                description=job_desc,
            )._job_process_company_sign_batch(batch_uid, created_txs.ids)
            if delayed and getattr(delayed, 'uuid', None):
                created_txs.write({'th_queue_job_uuid': delayed.uuid})

            TxModel.with_delay(
                channel='root.smartca',
                eta=660,
                max_retries=1,
                description=_('Giám sát giải phóng lô eSeal %s') % batch_uid,
            )._job_watchdog_company_batch(batch_uid)

        return {'queued_count': total_queued, 'skipped': skipped}

    def _th_check_company_sign_rights(self):
        """Kiểm tra người dùng có quyền Pháp chế/Quản lý/Admin trước khi kích hoạt ký số eSeal công ty."""
        if not (
            self.env.is_superuser()
            or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')
        ):
            raise AccessError(_('Chỉ Nhân viên pháp chế, Quản lý hoặc Quản trị viên mới có quyền kích hoạt ký số Bên A.'))
        self.check_access_rights('write')
        self.check_access_rule('write')

    def action_smartca_sign_company(self):
        """Đẩy hợp đồng hiện tại vào hàng đợi ký số eSeal Bên A qua VNPT SmartCA."""
        self.ensure_one()
        self._th_check_company_sign_rights()
        self._th_enqueue_company_sign(raise_if_empty=True)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đã đưa vào hàng đợi ký số Bên A'),
                'message': _('Hợp đồng "%s" đã được xếp vào hàng đợi ký số eSeal VNPT SmartCA.') % (self.th_code or self.name),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_smartca_sign_company_batch(self):
        """Ký số Bên A hàng loạt cho các hợp đồng đã chọn trên danh sách."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một hợp đồng để ký số Bên A.'))
        self._th_check_company_sign_rights()
        result = self._th_enqueue_company_sign(raise_if_empty=True)
        skipped = result['skipped']
        msg_lines = [_('Đã xếp vào hàng đợi ký số eSeal %s/%s hợp đồng.') % (result['queued_count'], len(self))]
        if skipped:
            msg_lines.append(_('\nCác hợp đồng bị bỏ qua (%s):') % len(skipped))
            msg_lines.append(self._format_batch_skip_lines(skipped))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Ký số Bên A hàng loạt'),
                'message': '\n'.join(msg_lines),
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_view_sign_transactions(self):
        """Mở danh sách toàn bộ giao dịch ký số VNPT SmartCA của hợp đồng hiện tại."""
        self.ensure_one()
        return {
            'name': _('Lịch sử ký số - %s') % (self.th_code or self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.sign.transaction',
            'view_mode': 'tree,form',
            'domain': [('th_contract_id', '=', self.id)],
            'context': {'create': False, 'edit': False},
        }
