# -*- coding: utf-8 -*-
from odoo import _, api, fields, models, tools


class ThCollaboratorMailStatMixin(models.AbstractModel):
    """Mixin dùng chung tính toán thống kê email và mở danh sách email theo đối tượng."""
    _name = 'th.collaborator.mail.stat.mixin'
    _description = 'Thống kê email hợp đồng CTV'

    _mail_stat_field = 'th_contract_id'

    th_mail_sent_count = fields.Integer(string='Đã gửi', compute='_compute_mail_statistics')
    th_mail_delivered_count = fields.Integer(string='Đã nhận (SL)', compute='_compute_mail_statistics')
    th_mail_failed_count = fields.Integer(string='Lỗi (SL)', compute='_compute_mail_statistics')
    th_mail_delivered_ratio = fields.Integer(string='Đã nhận', compute='_compute_mail_statistics')
    th_mail_failed_ratio = fields.Integer(string='Lỗi', compute='_compute_mail_statistics')

    def _compute_mail_statistics(self):
        """Tính toán thống kê số lượng và tỷ lệ email đã gửi bằng một truy vấn read_group."""
        field_name = self._mail_stat_field
        for rec in self:
            rec.th_mail_sent_count = 0
            rec.th_mail_delivered_count = 0
            rec.th_mail_failed_count = 0
            rec.th_mail_delivered_ratio = 0
            rec.th_mail_failed_ratio = 0

        ids = [r.id for r in self if r.id]
        if not ids:
            return

        groups = self.env['th.collaborator.mail.sent'].read_group(
            [(field_name, 'in', ids), ('state', 'in', ('sent', 'outgoing', 'exception'))],
            [field_name, 'state'],
            [field_name, 'state'],
            lazy=False,
        )
        stats_map = {}
        for g in groups:
            ref = g.get(field_name)
            rec_id = ref[0] if isinstance(ref, (tuple, list)) else ref
            if not rec_id:
                continue
            entry = stats_map.setdefault(rec_id, {'sent': 0, 'delivered': 0, 'failed': 0})
            cnt = g.get('__count', 0)
            entry['sent'] += cnt
            if g.get('state') == 'sent':
                entry['delivered'] += cnt
            elif g.get('state') == 'exception':
                entry['failed'] += cnt

        for rec in self:
            entry = stats_map.get(rec.id)
            if not entry:
                continue
            sent_count = entry['sent']
            delivered_count = entry['delivered']
            failed_count = entry['failed']
            rec.th_mail_sent_count = sent_count
            rec.th_mail_delivered_count = delivered_count
            rec.th_mail_failed_count = failed_count
            if sent_count > 0:
                rec.th_mail_delivered_ratio = int(100 * delivered_count / sent_count)
                rec.th_mail_failed_ratio = int(100 * failed_count / sent_count)

    def _th_open_mail_list_action(self, title, extra_domain=None):
        """Trả về action mở danh sách email đã gửi gắn với bản ghi hiện tại."""
        self.ensure_one()
        domain = [(self._mail_stat_field, '=', self.id)]
        if extra_domain:
            domain.extend(extra_domain)
        return {
            'name': title,
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.mail.sent',
            'view_mode': 'tree,form',
            'domain': domain,
            'context': {'create': False, 'edit': False, 'delete': False},
        }

    def th_action_view_sent_mails(self):
        """Mở danh sách toàn bộ email đã gửi gắn với bản ghi hiện tại."""
        self.ensure_one()
        return self._th_open_mail_list_action(_('Email đã gửi - %s') % (self.name or ''))

    def th_action_view_delivered_mails(self):
        """Mở danh sách email đã gửi thành công gắn với bản ghi hiện tại."""
        self.ensure_one()
        return self._th_open_mail_list_action(
            _('Email đã nhận - %s') % (self.name or ''),
            extra_domain=[('state', '=', 'sent')],
        )

    def th_action_view_failed_mails(self):
        """Mở danh sách email bị lỗi khi gửi gắn với bản ghi hiện tại."""
        self.ensure_one()
        return self._th_open_mail_list_action(
            _('Email lỗi - %s') % (self.name or ''),
            extra_domain=[('state', '=', 'exception')],
        )


class MailMail(models.Model):
    """Mở rộng model mail.mail để lưu trữ liên kết tới Hợp đồng và Cộng tác viên."""
    _inherit = 'mail.mail'

    th_contract_id = fields.Many2one(
        'th.collaborator.contract',
        string='Hợp đồng',
        compute='_compute_th_collaborator_info',
        store=True,
        index=True,
        help='Hợp đồng CTV liên kết với email này'
    )
    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile',
        string='Cộng tác viên',
        compute='_compute_th_collaborator_info',
        store=True,
        index=True,
        help='Cộng tác viên nhận email này'
    )

    @api.depends('mail_message_id', 'mail_message_id.model', 'mail_message_id.res_id')
    def _compute_th_collaborator_info(self):
        """Tự động xác định Hợp đồng và Cộng tác viên từ thông điệp mail_message_id."""
        Contract = self.env['th.collaborator.contract']
        Profile = self.env['th.collaborator.profile']
        contract_ids = {
            m.mail_message_id.res_id for m in self
            if m.mail_message_id and m.mail_message_id.model == 'th.collaborator.contract' and m.mail_message_id.res_id
        }
        profile_ids = {
            m.mail_message_id.res_id for m in self
            if m.mail_message_id and m.mail_message_id.model == 'th.collaborator.profile' and m.mail_message_id.res_id
        }
        existing_contracts = {c.id: c for c in Contract.browse(list(contract_ids)).exists()} if contract_ids else {}
        existing_profiles = set(Profile.browse(list(profile_ids)).exists().ids) if profile_ids else set()

        for mail in self:
            msg = mail.mail_message_id
            if msg and msg.model == 'th.collaborator.contract' and msg.res_id in existing_contracts:
                contract = existing_contracts[msg.res_id]
                mail.th_contract_id = contract.id
                mail.th_collaborator_id = contract.th_collaborator_id.id if contract.th_collaborator_id else False
            elif msg and msg.model == 'th.collaborator.profile' and msg.res_id in existing_profiles:
                mail.th_contract_id = False
                mail.th_collaborator_id = msg.res_id
            else:
                mail.th_contract_id = False
                mail.th_collaborator_id = False

    def write(self, vals):
        """Đồng bộ lỗi SMTP từ email hợp đồng sang trạng thái mail_error của Hợp đồng tương ứng."""
        res = super().write(vals)
        if self.env.context.get('th_skip_mail_state_sync'):
            return res
        new_state = vals.get('state')
        if new_state == 'exception':
            for mail in self:
                contract = mail.th_contract_id
                if contract and contract.state in ('approved', 'sent') and not contract.th_mail_sent_date:
                    err_msg = mail.failure_reason or _('Lỗi máy chủ khi gửi thư (SMTP).')
                    contract.sudo().write({
                        'state': 'mail_error',
                        'th_mail_error': err_msg,
                    })
                    contract.message_post(body=_('Gửi email hợp đồng thất bại: %s') % err_msg)
        elif new_state == 'sent':
            for mail in self:
                contract = mail.th_contract_id
                if contract and contract.state == 'mail_error' and contract.th_email and contract._get_company_mail_attachments():
                    contract.sudo().write({
                        'state': 'sent',
                        'th_mail_error': False,
                        'th_mail_sent_date': fields.Datetime.now(),
                    })
                    contract.message_post(body=_('Email hợp đồng đã được gửi thành công đến CTV: %s') % (contract.th_email or ''))
        return res


class ThCollaboratorMailSent(models.Model):
    """Mô hình SQL View hiển thị danh sách và chi tiết email đã gửi cho Cộng tác viên."""
    _name = 'th.collaborator.mail.sent'
    _description = 'Mail đã gửi cho cộng tác viên'
    _auto = False
    _order = 'date desc, id desc'
    _rec_name = 'name'

    id = fields.Integer('ID', readonly=True)
    th_collaborator_id = fields.Many2one('th.collaborator.profile', string='Cộng tác viên', readonly=True)
    th_collaborator_name = fields.Char('Tên cộng tác viên', readonly=True)
    th_contract_id = fields.Many2one('th.collaborator.contract', string='Hợp đồng', readonly=True)
    th_contract_code = fields.Char('Mã hợp đồng', readonly=True)
    th_contract_name = fields.Char('Tên hợp đồng', readonly=True)
    subject = fields.Char('Tiêu đề', readonly=True)
    email_to = fields.Char('Email đến', readonly=True)
    email_from = fields.Char('Email từ', readonly=True)
    date = fields.Datetime('Ngày gửi', readonly=True)
    state = fields.Selection([
        ('outgoing', 'Đang gửi'),
        ('sent', 'Đã gửi'),
        ('received', 'Đã nhận'),
        ('exception', 'Lỗi'),
        ('cancel', 'Đã hủy'),
    ], string='Trạng thái', readonly=True)
    body_html = fields.Html('Nội dung', readonly=True)
    failure_reason = fields.Text('Lý do thất bại', readonly=True)
    name = fields.Char('Tên hiển thị', readonly=True)

    def init(self):
        """Khởi tạo hoặc cập nhật định nghĩa SQL View th_collaborator_mail_sent."""
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW th_collaborator_mail_sent AS (
                SELECT
                    mm.id,
                    CASE
                        WHEN msg.model = 'th.collaborator.contract' THEN tc.th_collaborator_id
                        WHEN msg.model = 'th.collaborator.profile' THEN tp_direct.id
                        ELSE NULL
                    END AS th_collaborator_id,
                    COALESCE(tp_contract.name, tp_direct.name, '') AS th_collaborator_name,
                    CASE
                        WHEN msg.model = 'th.collaborator.contract' THEN tc.id
                        ELSE NULL
                    END AS th_contract_id,
                    COALESCE(tc.th_code, '') AS th_contract_code,
                    COALESCE(tc.name, '') AS th_contract_name,
                    msg.subject,
                    mm.email_to,
                    msg.email_from,
                    msg.date,
                    mm.state,
                    COALESCE(mm.body_html, msg.body) AS body_html,
                    mm.failure_reason,
                    CONCAT(
                        COALESCE(tp_contract.name, tp_direct.name, 'CTV'),
                        ' - ',
                        COALESCE(msg.subject, 'Email')
                    ) AS name
                FROM mail_mail mm
                INNER JOIN mail_message msg ON mm.mail_message_id = msg.id
                LEFT JOIN th_collaborator_contract tc ON msg.model = 'th.collaborator.contract' AND msg.res_id = tc.id
                LEFT JOIN th_collaborator_profile tp_contract ON tc.th_collaborator_id = tp_contract.id
                LEFT JOIN th_collaborator_profile tp_direct ON msg.model = 'th.collaborator.profile' AND msg.res_id = tp_direct.id
                WHERE (msg.model = 'th.collaborator.contract' AND tc.id IS NOT NULL)
                   OR (msg.model = 'th.collaborator.profile' AND tp_direct.id IS NOT NULL)
            )
        """)
