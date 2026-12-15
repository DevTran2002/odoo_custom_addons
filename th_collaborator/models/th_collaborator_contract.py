# -*- coding: utf-8 -*-
import logging
import secrets

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)


class ThCollaboratorContract(models.Model):
    """Quản lý hợp đồng và tài liệu đính kèm của Cộng tác viên."""
    _name = 'th.collaborator.contract'
    _description = 'Hợp đồng cộng tác viên'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'th.collaborator.mail.stat.mixin']
    _order = 'id desc'
    _mail_stat_field = 'th_contract_id'

    def _th_default_access_token(self):
        """Sinh token ngẫu nhiên cho link upload công khai của Hợp đồng."""
        return secrets.token_urlsafe(32)

    name = fields.Char(string='Tên hợp đồng', required=True, tracking=True)
    th_code = fields.Char(string='Mã hợp đồng', required=True, index=True, copy=False, tracking=True)
    th_access_token = fields.Char(
        string='Token upload', copy=False, readonly=True,
        groups='th_collaborator.th_access_collaborator_user',
        default=lambda self: self._th_default_access_token())
    th_upload_url = fields.Char(
        string='Link upload hợp đồng', compute='_compute_upload_url',
        groups='th_collaborator.th_access_collaborator_user')
    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile', string='Cộng tác viên',
        required=True, index=True, ondelete='restrict', tracking=True)
    th_collaborator_sequence = fields.Integer(
        string='Số thứ tự CTV', related='th_collaborator_id.th_sequence',
        store=True, readonly=True, index=True)
    user_id = fields.Many2one(
        'res.users', string='Người phụ trách',
        related='th_collaborator_id.user_id',
        store=True, readonly=True, index=True)
    th_department_id = fields.Many2one(
        'hr.department', string='Phòng ban phụ trách',
        related='th_collaborator_id.th_department_id',
        store=True, readonly=True, tracking=True)
    th_phone = fields.Char(
        string='Số điện thoại', store=True, readonly=True, tracking=True)
    th_email = fields.Char(
        string='Email', store=True, readonly=True, tracking=True)
    th_email_cc = fields.Char(
        string='Email CC', store=True, readonly=True, tracking=True)
    th_batch_date = fields.Date(
        string='Ngày đẩy hợp đồng', required=True, default=fields.Date.context_today, index=True, tracking=True)
    th_contract_type_ids = fields.Many2many(
        'th.collaborator.contract.type', 'th_collaborator_contract_type_rel',
        'th_contract_id', 'th_contract_type_id', string='Loại hợp đồng', required=True)
    date_start = fields.Date(
        string='Ngày bắt đầu', required=True, default=fields.Date.context_today, tracking=True)
    date_end = fields.Date(
        string='Ngày kết thúc', required=True, tracking=True)
    th_completion_deadline = fields.Date(
        string='Hạn hoàn thiện hợp đồng', copy=False, tracking=True)
    th_is_expired = fields.Boolean(
        string='Đã hết hạn', compute='_compute_expiration_status', store=True, index=True, tracking=True)
    th_expiration_status = fields.Selection([
        ('valid', 'Đang chạy'),
        ('expired', 'Đã hết hạn'),
    ], string='Thời hạn hợp đồng', compute='_compute_expiration_status', store=True, index=True)
    state = fields.Selection([
        ('draft', 'Dự thảo'),
        ('legal_review', 'Chờ pháp chế duyệt'),
        ('approved', 'Đã duyệt'),
        ('sent', 'Gửi mail'),
        ('submitted', 'Kiểm tra'),
        ('pending_sign', 'Chờ ký'),
        ('close', 'Hoàn tất'),
        ('mail_error', 'Gửi mail lỗi'),
        ('cancel', 'Đã hủy'),
    ], string='Trạng thái', default='draft', tracking=True)

    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft', string='Phiếu soạn hợp đồng',
        readonly=True, copy=False, tracking=True)

    th_contract_flow = fields.Selection([
        ('signed_template', 'Mẫu đã ký số'),
        ('raw_template', 'Mẫu chưa ký số'),
    ], string='Luồng ký hợp đồng', compute='_compute_contract_flow', store=True, readonly=False, copy=False, tracking=True)

    th_is_signed = fields.Boolean(
        string='Đã ký/nộp', compute='_compute_is_signed', store=True, tracking=True)
    th_mail_error = fields.Text(string='Lỗi gửi mail', copy=False, readonly=True, tracking=True)

    th_document_ids = fields.One2many(
        'th.collaborator.contract.document', 'th_contract_id',
        string='Danh sách tệp hợp đồng')
    th_company_attachment_ids = fields.Many2many(
        'ir.attachment', 'th_collaborator_contract_company_attachment_rel',
        'th_contract_id', 'th_attachment_id', string='Hợp đồng công ty')
    th_self_attachment_ids = fields.Many2many(
        'ir.attachment', 'th_collaborator_contract_self_attachment_rel',
        'th_contract_id', 'th_attachment_id', string='Hợp đồng CTV tải lên')
    th_final_attachment_id = fields.Many2one(
        'ir.attachment', string='Hợp đồng hoàn tất đủ 2 chữ ký', copy=False)
    th_mail_sent_date = fields.Datetime(string='Ngày gửi mail', copy=False, readonly=True)
    th_reminder_date = fields.Datetime(
        string='Ngày gửi mail nhắc nhở', copy=False, readonly=True, tracking=True)
    th_last_upload_date = fields.Datetime(string='Ngày CTV tải lên', copy=False, readonly=True)

    th_company_file_name = fields.Char(
        string='HĐ công ty cung cấp', compute='_compute_contract_file_info', store=True)
    th_company_signed_file_name = fields.Char(
        string='HĐ công ty có chữ ký số', compute='_compute_contract_file_info', store=True)
    th_company_raw_file_name = fields.Char(
        string='HĐ công ty chưa ký số', compute='_compute_contract_file_info', store=True)
    th_self_file_name = fields.Char(
        string='HĐ CTV nộp', compute='_compute_contract_file_info', store=True)
    th_final_file_name = fields.Char(
        string='HĐ đủ 2 chữ ký', compute='_compute_contract_file_info', store=True)
    th_has_company_file = fields.Boolean(
        string='Đã có HĐ công ty', compute='_compute_contract_file_info', store=True)
    th_has_self_file = fields.Boolean(
        string='Đã có HĐ CTV nộp', compute='_compute_contract_file_info', store=True)
    th_has_final_file = fields.Boolean(
        string='Đã có HĐ hoàn tất', compute='_compute_contract_file_info', store=True)

    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template', string='Mẫu hợp đồng', tracking=True)
    th_contract_html = fields.Html(string='Nội dung hợp đồng sau khi merge')
    th_can_preview = fields.Boolean(
        string='Có thể xem trước', compute='_compute_can_preview')

    th_is_readonly = fields.Boolean(
        string='Khóa chỉnh sửa', compute='_compute_is_readonly')
    th_is_info_readonly = fields.Boolean(
        string='Khóa thông tin nghiệp vụ', compute='_compute_is_info_readonly')
    th_can_legal_approve = fields.Boolean(
        string='Được quyền duyệt pháp chế', compute='_compute_can_legal_approve')

    _sql_constraints = [
        ('th_code_uniq', 'unique(th_code)', 'Mã hợp đồng đã tồn tại trong hệ thống. Vui lòng chọn mã khác.'),
        ('th_contract_access_token_uniq', 'unique(th_access_token)', 'Token upload của hợp đồng bị trùng.'),
    ]

    @api.depends('state')
    def _compute_is_readonly(self):
        """Khóa thao tác khi hợp đồng ở trạng thái Hoàn tất hoặc Đã hủy."""
        for rec in self:
            rec.th_is_readonly = bool(rec.state in ('close', 'cancel'))

    @api.depends('state')
    def _compute_is_info_readonly(self):
        """Khóa chỉnh sửa thông tin khi hợp đồng đã chuyển sang kiểm duyệt HCNS hoặc đã Hoàn tất."""
        for rec in self:
            rec.th_is_info_readonly = bool(rec.state != 'draft')

    def _is_legal_approver_user(self):
        """Kiểm tra người dùng hiện tại có thuộc nhóm Nhân viên pháp chế (không phải Quản lý thuần túy) hoặc Admin CTV."""
        user = self.env.user
        is_collab_admin = user.has_group('th_collaborator.th_role_collaborator_admin')
        is_legal = user.has_group('th_collaborator.th_role_collaborator_legal')
        is_manager = user.has_group('th_collaborator.th_role_collaborator_manager')
        return bool(is_collab_admin or (is_legal and not is_manager))

    @api.depends_context('uid')
    def _compute_can_legal_approve(self):
        """Xác định quyền hiển thị nút duyệt pháp chế theo vai trò của người dùng hiện tại."""
        can_approve = self._is_legal_approver_user()
        for rec in self:
            rec.th_can_legal_approve = can_approve

    def _check_legal_approval_rights(self):
        """Kiểm tra quyền thực hiện phê duyệt/từ chối kiểm duyệt pháp chế."""
        if self._is_legal_approver_user() or self.env.is_superuser():
            return True
        raise UserError(_('Chỉ Nhân viên pháp chế hoặc Quản trị viên module Hợp đồng CTV mới có quyền kiểm duyệt hợp đồng.'))

    def _add_sql_constraints(self):
        """Khởi tạo token upload ngẫu nhiên duy nhất cho các bản ghi cũ trước khi gán ràng buộc unique (dùng SQL thô trong giai đoạn init schema trước khi ORM sẵn sàng)."""
        self.env.cr.execute("""
            SELECT id FROM th_collaborator_contract
            WHERE th_access_token IS NULL OR th_access_token IN (
                SELECT th_access_token FROM th_collaborator_contract GROUP BY th_access_token HAVING count(*) > 1
            )
        """)
        dup_ids = [r[0] for r in self.env.cr.fetchall()]
        for rec_id in dup_ids:
            new_token = secrets.token_urlsafe(32)
            self.env.cr.execute(
                "UPDATE th_collaborator_contract SET th_access_token = %s WHERE id = %s",
                (new_token, rec_id)
            )
        super()._add_sql_constraints()

    @api.constrains('date_start', 'date_end')
    def _check_contract_dates(self):
        """Kiểm tra ngày kết thúc hợp đồng không được nhỏ hơn ngày bắt đầu."""
        for rec in self:
            if rec.date_start and rec.date_end and rec.date_end < rec.date_start:
                raise ValidationError(
                    _('Ngày kết thúc hợp đồng (%s) không được nhỏ hơn ngày bắt đầu (%s).')
                    % (rec.date_end, rec.date_start)
                )

    @api.depends('date_start', 'date_end')
    def _compute_expiration_status(self):
        """Xác định trạng thái hết hạn hiệu lực của hợp đồng dựa vào ngày kết thúc."""
        today = fields.Date.context_today(self)
        for rec in self:
            is_expired = bool(rec.date_end and rec.date_end < today)
            rec.th_is_expired = is_expired
            rec.th_expiration_status = 'expired' if is_expired else 'valid'

    @api.depends('th_self_attachment_ids', 'th_final_attachment_id', 'th_document_ids.th_document_type', 'state')
    def _compute_is_signed(self):
        """Xác định trạng thái đã nộp hoặc hoàn tất ký kết của hợp đồng."""
        for rec in self:
            has_signed_doc = bool(rec.th_document_ids.filtered(
                lambda d: d.th_document_type in ('ctv_signed', 'ctv_digital_signed', 'final_signed')
            ))
            rec.th_is_signed = bool(
                rec.th_self_attachment_ids or rec.th_final_attachment_id or has_signed_doc
                or rec.state in ('submitted', 'pending_sign', 'close')
            )

    @api.depends('state', 'th_document_ids.th_document_type')
    def _compute_contract_flow(self):
        """Tự động xác định luồng ký hợp đồng theo trạng thái hoặc tài liệu nộp."""
        for rec in self:
            if rec.state == 'pending_sign':
                rec.th_contract_flow = 'raw_template'
            elif rec.state == 'submitted':
                rec.th_contract_flow = 'signed_template'
            elif not rec.th_contract_flow:
                has_raw = any(d.th_document_type == 'ctv_signed' for d in rec.th_document_ids)
                has_signed = any(d.th_document_type == 'ctv_digital_signed' for d in rec.th_document_ids)
                if has_raw:
                    rec.th_contract_flow = 'raw_template'
                elif has_signed:
                    rec.th_contract_flow = 'signed_template'
                else:
                    rec.th_contract_flow = False

    @api.depends(
        'th_company_attachment_ids', 'th_company_attachment_ids.name',
        'th_self_attachment_ids', 'th_self_attachment_ids.name',
        'th_final_attachment_id', 'th_final_attachment_id.name',
        'th_document_ids', 'th_document_ids.th_document_type', 'th_document_ids.name',
    )
    def _compute_contract_file_info(self):
        """Tính toán tên hiển thị và cờ kiểm tra trạng thái tệp hợp đồng công ty, CTV và bản hoàn tất."""
        for rec in self:
            company_docs = rec.th_document_ids.filtered(lambda d: d.th_document_type in ('company_raw', 'company_signed'))
            company_files = company_docs.mapped('name') or rec.th_company_attachment_ids.mapped('name')
            rec.th_has_company_file = bool(company_files)
            if company_files:
                rec.th_company_file_name = company_files[0] if len(company_files) == 1 else f"{company_files[0]} (+{len(company_files) - 1})"
            else:
                rec.th_company_file_name = _('Chưa có file')

            signed_docs = rec.th_document_ids.filtered(lambda d: d.th_document_type == 'company_signed')
            signed_files = signed_docs.mapped('name') or (rec.th_company_attachment_ids.mapped('name') if not company_docs else [])
            rec.th_company_signed_file_name = signed_files[0] if signed_files else _('Chưa có')

            raw_docs = rec.th_document_ids.filtered(lambda d: d.th_document_type == 'company_raw')
            raw_files = raw_docs.mapped('name')
            rec.th_company_raw_file_name = raw_files[0] if raw_files else _('Chưa có')

            self_docs = rec.th_document_ids.filtered(lambda d: d.th_document_type in ('ctv_signed', 'ctv_digital_signed'))
            self_files = self_docs.mapped('name') or rec.th_self_attachment_ids.mapped('name')
            rec.th_has_self_file = bool(self_files)
            if self_files:
                rec.th_self_file_name = self_files[0] if len(self_files) == 1 else f"{self_files[0]} (+{len(self_files) - 1})"
            else:
                rec.th_self_file_name = _('Chưa nộp')

            final_doc = rec.th_document_ids.filtered(lambda d: d.th_document_type == 'final_signed')[:1]
            rec.th_has_final_file = bool(final_doc or rec.th_final_attachment_id)
            if final_doc:
                rec.th_final_file_name = final_doc.name or _('Đã có bản hoàn tất')
            elif rec.th_final_attachment_id:
                rec.th_final_file_name = rec.th_final_attachment_id.name or _('Đã có bản hoàn tất')
            else:
                rec.th_final_file_name = _('Chưa có')

    @api.onchange('th_collaborator_id')
    def _onchange_collaborator_id_sync_contact(self):
        """Hiển thị tức thì SĐT, Email, Email CC từ hồ sơ CTV khi chọn CTV trên giao diện hợp đồng."""
        if self.th_collaborator_id and self.state in ('draft', 'legal_review'):
            self.th_phone = self.th_collaborator_id.th_phone
            self.th_email = self.th_collaborator_id.th_email
            self.th_email_cc = self.th_collaborator_id.th_email_cc

    @api.model_create_multi
    def create(self, vals_list):
        """Tạo hợp đồng mới, chặn ghi trường hệ thống khi chưa dùng sudo và khởi tạo token upload."""
        protected_fields = {
            'th_access_token', 'th_mail_sent_date', 'th_reminder_date',
            'th_last_upload_date', 'th_mail_error', 'th_draft_id',
        }
        if not self.env.su:
            for vals in vals_list:
                if vals.get('state') and vals.get('state') != 'draft':
                    raise AccessError(_('Không được phép khởi tạo hợp đồng ở trạng thái khác Dự thảo.'))
                if protected_fields.intersection(vals.keys()):
                    raise AccessError(_('Không được phép tự gán các trường hệ thống quản lý của hợp đồng.'))

        collab_ids = list({vals['th_collaborator_id'] for vals in vals_list if vals.get('th_collaborator_id')})
        profiles_by_id = {
            p.id: p for p in self.env['th.collaborator.profile'].browse(collab_ids).exists()
        } if collab_ids else {}

        for vals in vals_list:
            if not vals.get('th_access_token'):
                vals['th_access_token'] = self._th_default_access_token()
            profile = profiles_by_id.get(vals.get('th_collaborator_id'))
            if profile:
                vals.setdefault('th_phone', profile.th_phone)
                vals.setdefault('th_email', profile.th_email)
                vals.setdefault('th_email_cc', profile.th_email_cc)
        records = super().create(vals_list)
        records._link_contract_attachments()
        return records

    def _validate_state_transition(self, new_state):
        """Kiểm tra tính hợp lệ của việc chuyển trạng thái trên từng bản ghi hợp đồng."""
        for rec in self:
            current_state = rec.state
            if new_state == current_state:
                continue
            if current_state == 'close':
                raise UserError(_('Hợp đồng "%s" đã ở trạng thái Hoàn tất, không thể thay đổi trạng thái.') % rec.name)

            if new_state == 'draft':
                if not self.env.su:
                    self._check_legal_approval_rights()
            elif new_state == 'cancel':
                if not (self.env.su or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
                    raise AccessError(_('Chỉ Nhân viên pháp chế hoặc Quản lý mới có quyền hủy hợp đồng.'))
            elif new_state == 'legal_review':
                if current_state != 'draft':
                    raise UserError(_('Hợp đồng "%s" phải ở trạng thái "Dự thảo" trước khi chuyển sang "Chờ duyệt".') % rec.name)
                if not rec._has_company_contract_file():
                    raise UserError(_('Không thể chuyển sang trạng thái "Chờ duyệt": Hợp đồng "%s" chưa có tệp hợp đồng do công ty tải lên.') % rec.name)
            elif new_state == 'approved':
                if current_state != 'legal_review':
                    raise UserError(_('Hợp đồng "%s" phải ở trạng thái "Chờ duyệt" trước khi được phê duyệt.') % rec.name)
                self._check_legal_approval_rights()
            elif new_state == 'mail_error':
                if current_state not in ('approved', 'sent', 'mail_error'):
                    raise UserError(_('Hợp đồng "%s" chưa được Bộ phận Pháp chế phê duyệt trước khi phát hành email.') % rec.name)
            elif new_state == 'sent':
                if current_state not in ('approved', 'mail_error'):
                    raise UserError(_('Hợp đồng "%s" phải được Bộ phận Pháp chế phê duyệt (ở trạng thái "Đã duyệt") trước khi chuyển sang "Gửi mail".') % rec.name)
                if not rec._has_company_contract_file():
                    raise UserError(_('Không thể chuyển sang trạng thái "Gửi mail": Hợp đồng "%s" chưa có tệp hợp đồng do công ty tải lên.') % rec.name)
                if not rec.th_email:
                    raise UserError(_('Không thể chuyển sang trạng thái "Gửi mail": CTV chưa có địa chỉ email.'))
                if not rec.user_id.email:
                    raise UserError(_('Không thể chuyển sang trạng thái "Gửi mail": Người phụ trách chưa có địa chỉ email.'))
            elif new_state == 'submitted':
                if current_state != 'sent':
                    raise UserError(_('Hợp đồng "%s" phải ở trạng thái "Gửi mail" trước khi chuyển sang "Kiểm tra".') % rec.name)
                if not rec._has_ctv_submitted_file():
                    raise UserError(_('Không thể chuyển sang trạng thái "Kiểm tra": Hợp đồng "%s" chưa có tệp bản ký do CTV nộp.') % rec.name)
            elif new_state == 'pending_sign':
                if current_state not in ('sent', 'submitted'):
                    raise UserError(_('Hợp đồng "%s" phải ở trạng thái "Gửi mail" hoặc "Kiểm tra" trước khi chuyển sang "Chờ ký".') % rec.name)
                if not rec._has_ctv_submitted_file():
                    raise UserError(_('Không thể chuyển sang trạng thái "Chờ ký": Hợp đồng "%s" chưa có tệp bản ký do CTV nộp.') % rec.name)
            elif new_state == 'close':
                if not (self.env.su or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')):
                    raise UserError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền phê duyệt Hoàn tất hợp đồng.'))
                if not self.env.su and current_state not in ('submitted', 'pending_sign'):
                    raise UserError(_('Hợp đồng "%s" phải ở trạng thái "Kiểm tra" hoặc "Chờ ký" trước khi chuyển sang Hoàn tất.') % rec.name)
                if not rec._has_final_or_ctv_file():
                    raise UserError(_('Không thể chuyển sang trạng thái "Hoàn tất": Hợp đồng "%s" chưa có bản hợp đồng do CTV nộp.') % rec.name)

    def write(self, vals):
        """Cập nhật hợp đồng và kiểm soát các ràng buộc điều kiện khi chuyển trạng thái."""
        protected_fields = {
            'th_access_token', 'th_mail_sent_date', 'th_reminder_date',
            'th_last_upload_date', 'th_mail_error', 'th_draft_id',
        }
        if not self.env.su and protected_fields.intersection(vals.keys()):
            raise AccessError(_('Không được phép tự chỉnh sửa các trường hệ thống quản lý của hợp đồng.'))

        contact_fields = {'th_phone', 'th_email', 'th_email_cc'}
        business_fields = {
            'name', 'th_code', 'th_collaborator_id', 'user_id',
            'th_batch_date', 'th_contract_type_ids', 'date_start', 'date_end',
        }
        if any(f in vals for f in business_fields):
            for rec in self:
                if rec.th_is_info_readonly:
                    raise UserError(
                        _('Hợp đồng "%s" đã chuyển sang bước kiểm duyệt hoặc đã Hoàn tất, thông tin đã bị khóa không thể chỉnh sửa.')
                        % rec.name
                    )

        new_state = vals.get('state')
        if contact_fields.intersection(vals.keys()) and not self.env.is_superuser():
            for rec in self:
                if rec.state not in ('draft', 'legal_review'):
                    for f in contact_fields.intersection(vals.keys()):
                        if vals[f] != getattr(rec, f):
                            state_label = dict(rec._fields['state'].selection).get(rec.state, rec.state)
                            raise UserError(
                                _('Hợp đồng "%s" đã được phê duyệt pháp chế (trạng thái: %s). Thông tin liên hệ đã được chốt cố định.')
                                % (rec.name, state_label)
                            )

        if new_state:
            self._validate_state_transition(new_state)

        old_states = {rec.id: rec.state for rec in self} if 'state' in vals else {}
        res = super().write(vals)

        if 'th_collaborator_id' in vals and vals['th_collaborator_id']:
            new_collab = self.env['th.collaborator.profile'].browse(vals['th_collaborator_id'])
            if new_collab.exists():
                for rec in self:
                    if rec.state == 'draft':
                        sync_vals = {}
                        if 'th_phone' not in vals:
                            sync_vals['th_phone'] = new_collab.th_phone
                        if 'th_email' not in vals:
                            sync_vals['th_email'] = new_collab.th_email
                        if 'th_email_cc' not in vals:
                            sync_vals['th_email_cc'] = new_collab.th_email_cc
                        if sync_vals:
                            super(ThCollaboratorContract, rec).write(sync_vals)

        if new_state == 'approved':
            for rec in self:
                if old_states.get(rec.id) != 'approved':
                    snap_vals = rec._th_prepare_contact_snapshot_vals()
                    if snap_vals:
                        super(ThCollaboratorContract, rec).write(snap_vals)
        elif new_state == 'close':
            for rec in self:
                if not rec.th_final_attachment_id:
                    final_doc = rec._th_find_final_or_ctv_doc()
                    if final_doc and final_doc.th_attachment_id:
                        super(ThCollaboratorContract, rec).write({'th_final_attachment_id': final_doc.th_attachment_id.id})
        elif new_state == 'sent':
            for rec in self:
                if old_states.get(rec.id) != 'sent':
                    if not rec.th_mail_sent_date:
                        rec.message_post(
                            body=_('Nhân sự %s đã xác nhận chuyển trạng thái sang "Gửi mail" thủ công.')
                            % (self.env.user.name or '')
                        )
                    if rec.th_mail_error:
                        super(ThCollaboratorContract, rec).write({'th_mail_error': False})

        if 'th_company_attachment_ids' in vals or 'th_self_attachment_ids' in vals or 'th_final_attachment_id' in vals:
            self._link_contract_attachments()
        return res

    def _th_prepare_contact_snapshot_vals(self):
        """Tạo từ điển giá trị snapshot thông tin liên hệ từ hồ sơ CTV nếu hợp đồng chưa chốt."""
        self.ensure_one()
        snap = {}
        if not self.th_phone and self.th_collaborator_id.th_phone:
            snap['th_phone'] = self.th_collaborator_id.th_phone
        if not self.th_email and self.th_collaborator_id.th_email:
            snap['th_email'] = self.th_collaborator_id.th_email
        if not self.th_email_cc and self.th_collaborator_id.th_email_cc:
            snap['th_email_cc'] = self.th_collaborator_id.th_email_cc
        return snap

    def _th_find_final_or_ctv_doc(self):
        """Tìm bản ghi tài liệu hoàn tất hoặc bản CTV đã nộp gần nhất trên hợp đồng."""
        self.ensure_one()
        return self.th_document_ids.filtered(
            lambda d: d.th_document_type in ('final_signed', 'ctv_signed', 'ctv_digital_signed')
        )[:1]

    def _has_ctv_submitted_file(self):
        """Kiểm tra hợp đồng đã có tệp bản ký do CTV nộp hay chưa."""
        self.ensure_one()
        return bool(
            self.th_self_attachment_ids
            or self.th_document_ids.filtered(lambda d: d.th_document_type in ('ctv_signed', 'ctv_digital_signed'))
        )

    def _has_final_or_ctv_file(self):
        """Kiểm tra hợp đồng đã có bản hoàn tất hoặc tệp CTV nộp để đủ điều kiện hoàn tất."""
        self.ensure_one()
        return bool(self.th_final_attachment_id or self._th_find_final_or_ctv_doc() or self.th_self_attachment_ids)

    def _link_contract_attachments(self):
        """Gắn liên kết res_model và res_id vào tệp đính kèm để quản lý phân quyền."""
        for rec in self:
            all_attachments = rec.th_company_attachment_ids | rec.th_self_attachment_ids
            if rec.th_final_attachment_id:
                all_attachments |= rec.th_final_attachment_id
            attachments = all_attachments.filtered(
                lambda att: att.res_model != rec._name or att.res_id != rec.id)
            if attachments:
                attachments.write({'res_model': rec._name, 'res_id': rec.id})

    def _has_company_contract_file(self):
        """Kiểm tra hợp đồng đã có tệp do công ty tải lên (bản ký số hoặc chưa ký số)."""
        self.ensure_one()
        return bool(
            self.th_company_attachment_ids
            or self.th_document_ids.filtered(lambda d: d.th_document_type in ('company_raw', 'company_signed'))
        )

    @api.model
    def _format_batch_skip_lines(self, skipped_records, limit=10):
        """Định dạng danh sách hợp đồng bị bỏ qua kèm lý do khi xử lý hàng loạt."""
        lines = [
            f"- {rec.th_code or rec.name} ({rec.th_collaborator_id.name or _('Chưa rõ CTV')}): {reason}"
            for rec, reason in skipped_records[:limit]
        ]
        if len(skipped_records) > limit:
            lines.append(_('- ... và %s hợp đồng khác.') % (len(skipped_records) - limit))
        return '\n'.join(lines)

    def action_set_draft(self):
        """Chuyển hợp đồng về trạng thái dự thảo (chỉ Pháp chế/Quản lý khi hợp đồng chưa Hoàn tất)."""
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
            raise AccessError(_('Chỉ Nhân viên pháp chế hoặc Quản lý mới có quyền trả hợp đồng về Dự thảo.'))
        self.write({'state': 'draft'})

    def th_action_open_draft(self):
        """Mở phiếu soạn thảo hợp đồng đã được khởi tạo cho hợp đồng hiện tại."""
        self.ensure_one()
        if not self.th_draft_id:
            raise UserError(_('Hợp đồng này chưa có phiếu soạn thảo nào.'))
        return {
            'name': _('Phiếu soạn hợp đồng CTV - %s') % (self.th_collaborator_id.name or self.th_code),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.draft',
            'res_id': self.th_draft_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def th_action_create_draft(self):
        """Mở wizard khởi tạo phiếu soạn thảo hợp đồng từ mẫu khi hợp đồng ở Dự thảo và chưa có phiếu soạn."""
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('Chỉ có thể tạo phiếu soạn từ hợp đồng đang ở trạng thái Dự thảo.'))
        if self.th_draft_id:
            raise UserError(_('Hợp đồng này đã có phiếu soạn thảo "%s".') % (self.th_draft_id.name or self.th_draft_id.id))

        collab = self.th_collaborator_id
        if not collab:
            raise UserError(_('Hợp đồng chưa gắn với Cộng tác viên nào.'))

        if collab.th_profile_level != 'L4':
            raise UserError(_('Cộng tác viên "%s" chưa đạt cấp độ L4 để tạo hợp đồng.') % collab.name)

        return {
            'name': _('Soạn hợp đồng từ mẫu - %s') % (self.th_code or self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.create.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_collaborator_id': collab.id,
                'default_th_contract_id': self.id,
                'default_th_contract_type_id': self.th_contract_type_ids[:1].id if self.th_contract_type_ids else False,
                'default_th_contract_template_id': self.th_contract_template_id.id if self.th_contract_template_id else False,
                'default_date_start': self.date_start,
                'default_date_end': self.date_end,
            }
        }

    @api.depends('th_contract_html', 'th_draft_id.th_contract_html')
    def _compute_can_preview(self):
        """Kiểm tra hợp đồng có nội dung văn bản để xem trước hay không."""
        for rec in self:
            rec.th_can_preview = bool(rec.th_contract_html or (rec.th_draft_id and rec.th_draft_id.th_contract_html))

    def action_preview_contract_pdf(self):
        """Mở cửa sổ xem trước hợp đồng trực quan dạng modal A4 mà không tải tệp về máy."""
        self.ensure_one()
        html_content = self.th_contract_html or (self.th_draft_id.th_contract_html if self.th_draft_id else False)
        if not html_content:
            raise UserError(_('Hợp đồng "%s" chưa có nội dung văn bản để xem trước.') % (self.name or self.th_code))

        preview_url = f'/report/html/th_collaborator.report_contract_document/{self.id}'
        wrapped_html = self.env['th.collaborator.contract.preview.wizard']._wrap_in_a4_paper(html_content, self.name)

        wizard = self.env['th.collaborator.contract.preview.wizard'].create({
            'th_contract_id': self.id,
            'th_title': self.name or self.th_code or _('Hợp đồng CTV'),
            'th_preview_html': wrapped_html,
            'th_preview_url': preview_url,
        })

        return {
            'name': _('Xem trước hợp đồng - %s') % (self.name or self.th_code or ''),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.preview.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
            'context': {'dialog_size': 'extra-large'},
        }

    def action_submit_legal_review(self):
        """Chuyển hợp đồng sang trạng thái Chờ duyệt (pháp chế duyệt)."""
        state_selection = dict(self._fields['state'].selection)
        for rec in self:
            if rec.th_is_readonly:
                raise UserError(_('Hợp đồng "%s" đã khóa, không thể gửi kiểm duyệt.') % rec.name)
            if rec.state != 'draft':
                state_label = state_selection.get(rec.state, rec.state)
                raise UserError(
                    _('Hợp đồng "%s" đang ở trạng thái "%s". Chỉ hợp đồng ở trạng thái "Dự thảo" mới có thể gửi duyệt pháp chế.')
                    % (rec.name, state_label)
                )
            if not rec._has_company_contract_file():
                raise UserError(_('Không thể gửi kiểm duyệt: Hợp đồng "%s" chưa có tệp hợp đồng do công ty tải lên.') % rec.name)
            rec.write({'state': 'legal_review'})
            rec.message_post(body=_('Hồ sơ hợp đồng đã được chuyển sang Bộ phận Pháp chế để kiểm duyệt trước khi gửi email.'))

    def action_submit_legal_review_batch(self):
        """Gửi duyệt pháp chế hàng loạt cho các hợp đồng đang ở trạng thái Dự thảo và đã có tệp công ty."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một hợp đồng để gửi duyệt pháp chế.'))

        valid_contracts = self.env['th.collaborator.contract']
        skipped_records = []
        state_selection = dict(self._fields['state'].selection)

        for rec in self:
            if rec.th_is_readonly:
                skipped_records.append((rec, _('Hợp đồng đã hoàn tất hoặc đã hủy')))
            elif rec.state != 'draft':
                state_label = state_selection.get(rec.state, rec.state)
                skipped_records.append((rec, _('Đang ở trạng thái "%s" (chỉ gửi duyệt từ Dự thảo)') % state_label))
            elif not rec._has_company_contract_file():
                skipped_records.append((rec, _('Chưa có tệp hợp đồng do công ty tải lên')))
            else:
                valid_contracts |= rec

        if not valid_contracts:
            skip_details = self._format_batch_skip_lines(skipped_records)
            raise UserError(
                _('Không có hợp đồng nào đủ điều kiện gửi duyệt pháp chế trong các bản ghi đã chọn.\n\nChi tiết các hợp đồng bị bỏ qua:\n%s')
                % skip_details
            )

        valid_contracts.write({'state': 'legal_review'})
        for rec in valid_contracts:
            rec.message_post(
                body=_('Hồ sơ hợp đồng đã được %s chuyển sang Bộ phận Pháp chế để kiểm duyệt hàng loạt trước khi gửi email.')
                % self.env.user.name
            )

        summary_lines = [
            _('Đã gửi duyệt pháp chế thành công %s/%s hợp đồng đã chọn.') % (len(valid_contracts), len(self))
        ]
        if skipped_records:
            summary_lines.append(_('\nDanh sách hợp đồng bị bỏ qua (%s):') % len(skipped_records))
            summary_lines.append(self._format_batch_skip_lines(skipped_records))

        _logger.info(
            'Gửi duyệt pháp chế hàng loạt: thành công %s, bỏ qua %s (uid: %s)',
            len(valid_contracts), len(skipped_records), self.env.user.id
        )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Gửi duyệt pháp chế hàng loạt'),
                'message': '\n'.join(summary_lines),
                'type': 'warning' if skipped_records else 'success',
                'sticky': bool(skipped_records),
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }

    def action_legal_approve(self):
        """Pháp chế chấp nhận duyệt hợp đồng đạt yêu cầu."""
        self._check_legal_approval_rights()
        for rec in self:
            if rec.th_is_readonly:
                raise UserError(_('Hợp đồng "%s" đã khóa, không thể phê duyệt.') % rec.name)
            if rec.state != 'legal_review':
                raise UserError(_('Hợp đồng "%s" không ở trạng thái "Chờ duyệt".') % rec.name)
            approve_vals = {'state': 'approved'}
            approve_vals.update(rec._th_prepare_contact_snapshot_vals())
            rec.write(approve_vals)
            rec.message_post(body=_(
                'Bộ phận Pháp chế (%s) đã chấp nhận duyệt hợp đồng. Thông tin liên hệ (SĐT: %s, Email: %s, Email CC: %s) đã được chốt cố định.'
            ) % (self.env.user.name, rec.th_phone or '', rec.th_email or '', rec.th_email_cc or _('Không có')))

    def action_legal_approve_batch(self):
        """Duyệt hàng loạt hợp đồng đang ở trạng thái Chờ duyệt và gom lô ký số Bên A hiệu quả."""
        self._check_legal_approval_rights()
        valid_contracts = self.filtered(lambda c: c.state == 'legal_review' and not c.th_is_readonly)
        if not valid_contracts:
            raise UserError(_('Không có hợp đồng nào ở trạng thái "Chờ duyệt" hợp lệ để phê duyệt.'))
        valid_contracts.write({'state': 'approved'})
        for rec in valid_contracts:
            rec.message_post(body=_('Bộ phận Pháp chế (%s) đã chấp nhận duyệt hàng loạt hợp đồng đạt yêu cầu.') % self.env.user.name)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Pháp chế duyệt hàng loạt thành công'),
                'message': _('Đã phê duyệt chấp nhận thành công %s hợp đồng.') % len(valid_contracts),
                'type': 'success',
                'sticky': False,
            }
        }

    def action_legal_reject(self):
        """Pháp chế không chấp nhận và trả về trạng thái Dự thảo để nhân viên chỉnh sửa."""
        self._check_legal_approval_rights()
        for rec in self:
            if rec.th_is_readonly:
                raise UserError(_('Hợp đồng "%s" đã khóa, không thể thao tác.') % rec.name)
            if rec.state != 'legal_review':
                raise UserError(_('Hợp đồng "%s" không ở trạng thái "Chờ duyệt".') % rec.name)
            rec.write({'state': 'draft'})
            rec.message_post(body=_('Bộ phận Pháp chế (%s) không chấp nhận duyệt và trả về Dự thảo để nhân viên cập nhật lại.') % self.env.user.name)

    def action_set_close(self):
        """Quản lý chuyển hợp đồng từ Kiểm tra/Chờ ký sang trạng thái hoàn tất."""
        if not (self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser()):
            raise UserError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền phê duyệt Hoàn tất hợp đồng.'))
        for rec in self:
            rec.write({'state': 'close'})
            rec.message_post(body=_('Quản lý (%s) đã phê duyệt hoàn tất hợp đồng.') % self.env.user.name)

    def action_set_close_batch(self):
        """Quản lý duyệt hoàn tất hàng loạt cho các hợp đồng đang ở Kiểm tra hoặc Chờ ký."""
        if not (self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser()):
            raise UserError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền phê duyệt Hoàn tất hợp đồng.'))
        valid_contracts = self.filtered(
            lambda c: c.state in ('submitted', 'pending_sign') and not c.th_is_readonly and c._has_final_or_ctv_file()
        )
        if not valid_contracts:
            raise UserError(_('Không có hợp đồng nào ở trạng thái "Kiểm tra" hoặc "Chờ ký" có tệp nộp để Quản lý duyệt hoàn tất.'))
        valid_contracts.write({'state': 'close'})
        for rec in valid_contracts:
            rec.message_post(body=_('Quản lý (%s) đã phê duyệt hoàn tất hàng loạt hợp đồng.') % self.env.user.name)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Quản lý duyệt hoàn tất thành công'),
                'message': _('Đã phê duyệt hoàn tất thành công %s hợp đồng.') % len(valid_contracts),
                'type': 'success',
                'sticky': False,
            }
        }

    def action_set_cancel(self):
        """Hủy hợp đồng (yêu cầu quyền ghi và chỉ áp dụng cho hợp đồng chưa Hoàn tất)."""
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
            raise AccessError(_('Chỉ Nhân viên pháp chế hoặc Quản lý mới có quyền hủy hợp đồng.'))
        self.check_access_rights('write')
        self.check_access_rule('write')
        self.write({'state': 'cancel'})

    @api.depends('th_access_token')
    def _compute_upload_url(self):
        """Dựng đường dẫn trang web công khai để CTV tải lên hợp đồng."""
        for rec in self:
            rec.th_upload_url = rec.th_access_token and '%s/th_collaborator/upload/%s' % (
                rec.get_base_url(), rec.th_access_token) or False

    def th_action_regenerate_token(self):
        """Tạo mới token upload sau khi kiểm tra quyền ghi và hợp đồng chưa khóa (dùng sudo hẹp ghi trường hệ thống)."""
        self.ensure_one()
        if not self.env.su:
            self.check_access_rights('write')
            self.check_access_rule('write')
        if self.th_is_readonly:
            raise UserError(_('Hợp đồng "%s" đã Hoàn tất hoặc Đã hủy, không thể tạo lại link upload.') % self.name)
        self.sudo().write({'th_access_token': self._th_default_access_token()})
        self.message_post(body=_('Đã tạo lại link upload cho hợp đồng này, link cũ không còn hiệu lực.'))
        return True

    def action_open_contract_form(self):
        """Mở form xem chi tiết và theo dõi lịch sử thao tác của hợp đồng."""
        self.ensure_one()
        return {
            'name': _('Hợp đồng %s') % (self.th_code or self.name),
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }
