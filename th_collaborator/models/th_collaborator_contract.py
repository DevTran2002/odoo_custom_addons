# -*- coding: utf-8 -*-
import base64
import logging
import os
import re
import secrets

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command

_logger = logging.getLogger(__name__)

class ThCollaboratorContract(models.Model):
    """Quản lý hợp đồng và tài liệu đính kèm của Cộng tác viên."""
    _name = 'th.collaborator.contract'
    _description = 'Hợp đồng cộng tác viên'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    def th_default_access_token(self):
        """Sinh token ngẫu nhiên cho link upload công khai của Hợp đồng."""
        return secrets.token_urlsafe(32)

    name = fields.Char(string='Tên hợp đồng', required=True, tracking=True)
    th_code = fields.Char(string='Mã hợp đồng', required=True, index=True, copy=False, tracking=True)
    th_access_token = fields.Char(
        string='Token upload', copy=False, default=lambda self: self.th_default_access_token())
    th_upload_url = fields.Char(
        string='Link upload hợp đồng', compute='_compute_upload_url')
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
        store=True, readonly=False, tracking=True)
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
        ('refused', 'Bị từ chối'),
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
    th_reject_reason = fields.Text(string='Lý do từ chối', copy=False, tracking=True)

    th_contract_flow = fields.Selection([
        ('signed_template', 'Mẫu đã ký số'),
        ('raw_template', 'Mẫu chưa ký số'),
    ], string='Luồng ký hợp đồng', compute='_compute_contract_flow', store=True, readonly=False, copy=False, tracking=True)

    th_is_signed = fields.Boolean(
        string='Đã ký/nộp', compute='_compute_is_signed', store=True, tracking=True)
    th_mail_error = fields.Text(string='Lỗi gửi mail', copy=False, tracking=True)

    th_mail_sent_count = fields.Integer(string='Đã gửi', compute='_compute_mail_statistics')
    th_mail_delivered_count = fields.Integer(string='Đã nhận (SL)', compute='_compute_mail_statistics')
    th_mail_failed_count = fields.Integer(string='Lỗi (SL)', compute='_compute_mail_statistics')
    th_mail_delivered_ratio = fields.Integer(string='Đã nhận', compute='_compute_mail_statistics')
    th_mail_failed_ratio = fields.Integer(string='Lỗi', compute='_compute_mail_statistics')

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
    th_mail_sent_date = fields.Datetime(string='Ngày gửi mail', copy=False)
    th_reminder_date = fields.Datetime(
        string='Ngày gửi mail nhắc nhở', copy=False, tracking=True)
    th_last_upload_date = fields.Datetime(string='Ngày CTV tải lên', copy=False)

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

    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template', string='Mẫu hợp đồng', tracking=True)
    th_contract_html = fields.Html(
        string='Nội dung hợp đồng sau khi merge', sanitize=False)
    th_can_preview = fields.Boolean(
        string='Có thể xem trước', compute='_compute_can_preview')
    th_is_locked = fields.Boolean(
        string='Đã khóa nội dung', default=False, copy=False, tracking=True)
    th_source_type = fields.Selection([
        ('upload', 'Tải file lên'),
        ('template', 'Soạn từ mẫu'),
    ], string='Nguồn tạo hợp đồng', default='upload', tracking=True)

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

    def _compute_can_legal_approve(self):
        """Kiểm tra quyền hiển thị nút duyệt pháp chế:
        - Quản trị viên module CTV (th_role_collaborator_admin): Luôn được hiển thị nút duyệt.
        - Nhân viên pháp chế (th_role_collaborator_legal) không phải Quản lý: Được hiển thị nút duyệt.
        - Quản lý thuần túy hoặc Nhân viên thường: Ẩn nút duyệt.
        Lưu ý: Không kiểm tra base.group_system hay _is_admin() để khi người dùng quản trị
        chuyển vai trò CTV sang Nhân viên/Quản lý thì giao diện phản ánh đúng vai trò đó (ẩn nút).
        """
        user = self.env.user
        is_collab_admin = user.has_group('th_collaborator.th_role_collaborator_admin')
        is_legal = user.has_group('th_collaborator.th_role_collaborator_legal')
        is_manager = user.has_group('th_collaborator.th_role_collaborator_manager')

        if is_collab_admin:
            can_approve = True
        elif is_legal and not is_manager:
            can_approve = True
        else:
            can_approve = False

        for rec in self:
            rec.th_can_legal_approve = can_approve

    def _check_legal_approval_rights(self):
        """Kiểm tra quyền thực hiện phê duyệt/từ chối kiểm duyệt pháp chế."""
        user = self.env.user
        is_collab_admin = user.has_group('th_collaborator.th_role_collaborator_admin')
        is_legal = user.has_group('th_collaborator.th_role_collaborator_legal')
        is_manager = user.has_group('th_collaborator.th_role_collaborator_manager')

        if is_collab_admin or (is_legal and not is_manager):
            return True
        raise UserError(_('Chỉ Nhân viên pháp chế hoặc Quản trị viên module Hợp đồng CTV mới có quyền kiểm duyệt hợp đồng.'))

    def _add_sql_constraints(self):
        """Khởi tạo token upload ngẫu nhiên duy nhất cho các bản ghi cũ trước khi gán ràng buộc unique."""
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
            has_signed_doc = bool(rec.th_document_ids.filtered(lambda d: d.th_document_type in ('ctv_signed', 'ctv_digital_signed', 'final_signed')))
            rec.th_is_signed = bool(
                rec.th_self_attachment_ids or rec.th_final_attachment_id or has_signed_doc or rec.state in ('submitted', 'pending_sign', 'close')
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

    @api.depends('th_company_attachment_ids', 'th_self_attachment_ids', 'th_final_attachment_id', 'th_document_ids', 'th_document_ids.th_document_type', 'th_document_ids.name')
    def _compute_contract_file_info(self):
        """Tính toán tên hiển thị phân biệt rõ 3 loại tệp hợp đồng trên tree view."""
        for rec in self:
            company_docs = rec.th_document_ids.filtered(lambda d: d.th_document_type in ('company_raw', 'company_signed'))
            company_files = company_docs.mapped('name') or rec.th_company_attachment_ids.mapped('name')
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
            if self_files:
                rec.th_self_file_name = self_files[0] if len(self_files) == 1 else f"{self_files[0]} (+{len(self_files) - 1})"
            else:
                rec.th_self_file_name = _('Chưa nộp')

            final_doc = rec.th_document_ids.filtered(lambda d: d.th_document_type == 'final_signed')[:1]
            if final_doc:
                rec.th_final_file_name = final_doc.name or _('Đã có bản hoàn tất')
            elif rec.th_final_attachment_id:
                rec.th_final_file_name = rec.th_final_attachment_id.name or _('Đã có bản hoàn tất')
            else:
                rec.th_final_file_name = _('Chưa có')

    @api.onchange('th_collaborator_id')
    def _onchange_th_collaborator_id(self):
        """Tự động đồng bộ người phụ trách từ hồ sơ CTV khi được chọn."""
        if self.th_collaborator_id and self.th_collaborator_id.user_id:
            self.user_id = self.th_collaborator_id.user_id


    @api.onchange('th_collaborator_id')
    def _onchange_collaborator_id_sync_contact(self):
        """Hiển thị tức thì SĐT, Email, Email CC từ hồ sơ CTV khi chọn CTV trên giao diện hợp đồng (chỉ ở Dự thảo hoặc Chờ duyệt)."""
        if self.th_collaborator_id and self.state in ('draft', 'legal_review'):
            self.th_phone = self.th_collaborator_id.th_phone
            self.th_email = self.th_collaborator_id.th_email
            self.th_email_cc = self.th_collaborator_id.th_email_cc

    @api.model_create_multi
    def create(self, vals_list):
        """Tạo hợp đồng mới, tự động khởi tạo token upload, gắn file đính kèm và chốt thông tin liên hệ ban đầu."""
        for vals in vals_list:
            if not vals.get('th_access_token'):
                vals['th_access_token'] = self.th_default_access_token()
            # Tự động sao chép thông tin liên hệ từ hồ sơ CTV khi tạo mới hợp đồng
            if vals.get('th_collaborator_id'):
                profile = self.env['th.collaborator.profile'].browse(vals['th_collaborator_id'])
                if profile.exists():
                    if 'th_phone' not in vals:
                        vals['th_phone'] = profile.th_phone
                    if 'th_email' not in vals:
                        vals['th_email'] = profile.th_email
                    if 'th_email_cc' not in vals:
                        vals['th_email_cc'] = profile.th_email_cc
        records = super().create(vals_list)
        records._link_contract_attachments()
        return records

    def write(self, vals):
        """Cập nhật hợp đồng và kiểm soát các ràng buộc điều kiện khi chuyển trạng thái."""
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

        # Khóa cứng không cho thay đổi thông tin liên hệ trên hợp đồng đã được pháp chế phê duyệt
        if contact_fields.intersection(vals.keys()):
            for rec in self:
                if rec.state not in ('draft', 'legal_review') and new_state != 'approved':
                    if not self.env.is_superuser():
                        for f in contact_fields.intersection(vals.keys()):
                            if vals[f] != getattr(rec, f):
                                state_label = dict(rec._fields['state'].selection).get(rec.state, rec.state)
                                raise UserError(
                                    _('Hợp đồng "%s" đã được phê duyệt pháp chế (trạng thái: %s). Thông tin liên hệ (SĐT, Email, Email CC) đã được chốt và khóa cố định theo hợp đồng.')
                                    % (rec.name, state_label)
                                )

        # Nếu thay đổi CTV ở trạng thái Dự thảo hoặc Chờ duyệt, tự động cập nhật lại thông tin liên hệ
        if 'th_collaborator_id' in vals and vals['th_collaborator_id']:
            new_collab = self.env['th.collaborator.profile'].browse(vals['th_collaborator_id'])
            for rec in self:
                if rec.state in ('draft', 'legal_review'):
                    if 'th_phone' not in vals:
                        vals['th_phone'] = new_collab.th_phone
                    if 'th_email' not in vals:
                        vals['th_email'] = new_collab.th_email
                    if 'th_email_cc' not in vals:
                        vals['th_email_cc'] = new_collab.th_email_cc
        if new_state:
            for rec in self:
                current_state = rec.state
                if new_state == current_state:
                    continue

                if current_state == 'close':
                    raise UserError(
                        _('Hợp đồng "%s" đã ở trạng thái Hoàn tất, không thể thay đổi trạng thái.')
                        % rec.name
                    )

                if new_state == 'legal_review':
                    if current_state not in ('draft', 'legal_review'):
                        raise UserError(
                            _('Hợp đồng "%s" phải ở trạng thái "Dự thảo" trước khi chuyển sang "Chờ duyệt".')
                            % rec.name
                        )
                    if not rec._has_company_contract_file():
                        raise UserError(
                            _('Không thể chuyển sang trạng thái "Chờ duyệt": Hợp đồng "%s" chưa có tệp hợp đồng do công ty tải lên.')
                            % rec.name
                        )

                elif new_state == 'approved':
                    if current_state not in ('legal_review', 'approved'):
                        raise UserError(
                            _('Hợp đồng "%s" phải ở trạng thái "Chờ duyệt" trước khi được phê duyệt.')
                            % rec.name
                        )
                    self._check_legal_approval_rights()
                    # Chốt và khóa snapshot thông tin liên hệ tại thời điểm pháp chế phê duyệt
                    if not rec.th_phone and rec.th_collaborator_id.th_phone:
                        vals.setdefault('th_phone', rec.th_collaborator_id.th_phone)
                    if not rec.th_email and rec.th_collaborator_id.th_email:
                        vals.setdefault('th_email', rec.th_collaborator_id.th_email)
                    if not rec.th_email_cc and rec.th_collaborator_id.th_email_cc:
                        vals.setdefault('th_email_cc', rec.th_collaborator_id.th_email_cc)

                elif new_state == 'sent':
                    if current_state not in ('approved', 'sent', 'mail_error'):
                        raise UserError(
                            _('Hợp đồng "%s" phải được Bộ phận Pháp chế phê duyệt (ở trạng thái "Đã duyệt") trước khi chuyển sang trạng thái "Gửi mail".')
                            % rec.name
                        )
                    if not rec._has_company_contract_file():
                        raise UserError(
                            _('Không thể chuyển sang trạng thái "Gửi mail": Hợp đồng "%s" chưa có tệp hợp đồng do công ty tải lên.')
                            % rec.name
                        )
                    if not rec.th_email:
                        raise UserError(
                            _('Không thể chuyển sang trạng thái "Gửi mail": CTV chưa có địa chỉ email.')
                        )
                    if not rec.user_id.email:
                        raise UserError(
                            _('Không thể chuyển sang trạng thái "Gửi mail": Người phụ trách chưa có địa chỉ email.')
                        )

                elif new_state == 'submitted':
                    if current_state not in ('sent', 'submitted'):
                        raise UserError(
                            _('Hợp đồng "%s" phải ở trạng thái "Gửi mail" trước khi chuyển sang "Chờ duyệt".')
                            % rec.name
                        )
                    has_ctv_file = bool(
                        rec.th_self_attachment_ids or
                        rec.th_document_ids.filtered(lambda d: d.th_document_type in ('ctv_signed', 'ctv_digital_signed'))
                    )
                    if not has_ctv_file:
                        raise UserError(
                            _('Không thể chuyển sang trạng thái "Chờ duyệt": Hợp đồng "%s" chưa có tệp bản ký do CTV nộp.')
                            % rec.name
                        )

                elif new_state == 'pending_sign':
                    if current_state not in ('sent', 'submitted', 'pending_sign'):
                        raise UserError(
                            _('Hợp đồng "%s" phải ở trạng thái "Gửi mail" hoặc "Chờ duyệt" trước khi chuyển sang "Chờ ký".')
                            % rec.name
                        )
                    has_ctv_file = bool(
                        rec.th_self_attachment_ids or
                        rec.th_document_ids.filtered(lambda d: d.th_document_type in ('ctv_signed', 'ctv_digital_signed'))
                    )
                    if not has_ctv_file:
                        raise UserError(
                            _('Không thể chuyển sang trạng thái "Chờ ký": Hợp đồng "%s" chưa có tệp bản ký do CTV nộp.')
                            % rec.name
                        )

                elif new_state == 'close':
                    if not (self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser()):
                        raise UserError(
                            _('Chỉ Quản lý hoặc Quản trị viên mới có quyền phê duyệt Hoàn tất hợp đồng.')
                        )
                    has_final_file = bool(
                        vals.get('th_final_attachment_id') or
                        rec.th_final_attachment_id or
                        rec.th_document_ids.filtered(lambda d: d.th_document_type in ('final_signed', 'ctv_signed', 'ctv_digital_signed')) or
                        rec.th_self_attachment_ids
                    )
                    if not has_final_file:
                        raise UserError(
                            _('Không thể chuyển sang trạng thái "Hoàn tất": Hợp đồng "%s" chưa có bản hợp đồng do CTV nộp.')
                            % rec.name
                        )
                    if not rec.th_final_attachment_id and not vals.get('th_final_attachment_id'):
                        final_doc = rec.th_document_ids.filtered(lambda d: d.th_document_type in ('final_signed', 'ctv_signed', 'ctv_digital_signed'))[:1]
                        if final_doc and final_doc.th_attachment_id:
                            vals['th_final_attachment_id'] = final_doc.th_attachment_id.id

        old_states = {rec.id: rec.state for rec in self} if 'state' in vals else {}
        res = super().write(vals)

        if vals.get('state') == 'sent':
            for rec in self:
                if old_states.get(rec.id) != 'sent':
                    if not rec.th_mail_sent_date:
                        rec.message_post(
                            body=_('Nhân sự %s đã xác nhận chuyển trạng thái sang "Gửi mail" thủ công (Hợp đồng chưa phát hành email qua hệ thống).')
                            % self.env.user.name
                        )
                    if rec.th_mail_error:
                        rec.th_mail_error = False

        if 'th_company_attachment_ids' in vals or 'th_self_attachment_ids' in vals or 'th_final_attachment_id' in vals:
            self._link_contract_attachments()
        return res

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
            self.th_company_attachment_ids or
            self.th_document_ids.filtered(lambda d: d.th_document_type in ('company_raw', 'company_signed'))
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
        """Chuyển hợp đồng về trạng thái dự thảo."""
        self.write({'state': 'draft'})

    def _get_template_render_context(self):
        """Thu thập và định dạng dữ liệu CTV và hợp đồng để thay thế vào mẫu."""
        self.ensure_one()
        collab = self.th_collaborator_id
        today = fields.Date.context_today(self)
        collab_name = collab.name or ""

        # Chuẩn bị khung chữ ký số neo vị trí
        signature_company_html = (
            '<table style="width: 100%; border: none; margin-top: 30px; border-collapse: collapse;">'
            '<tr>'
            '<td style="width: 50%; text-align: center; vertical-align: top; border: none; padding: 10px;">'
            '<strong>ĐẠI DIỆN BÊN A</strong><br/>'
            '<em>(Ký số điện tử và đóng dấu)</em><br/>'
            '<div data-sign-anchor="company" style="min-height: 90px; padding: 10px 0;"></div>'
            '<strong>CÔNG TY CỔ PHẦN TƯ VẤN DỊCH VỤ ĐÀO TẠO AUM VIỆT NAM</strong>'
            '</td>'
            '<td style="width: 50%; text-align: center; vertical-align: top; border: none; padding: 10px;">'
            '<strong>ĐẠI DIỆN BÊN B</strong><br/>'
            '<em>(Ký số điện tử)</em><br/>'
            '<div data-sign-anchor="collaborator" style="min-height: 90px; padding: 10px 0;"></div>'
            f'<strong>{collab_name}</strong>'
            '</td>'
            '</tr>'
            '</table>'
        )
        signature_collaborator_html = (
            '<div data-sign-anchor="collaborator" style="min-height: 90px; padding: 10px 0; text-align: center;">'
            f'<strong>{collab_name}</strong>'
            '</div>'
        )

        return {
            'ctv_name': collab.name or '........................',
            'ctv_birthday': collab.th_birthday.strftime('%d/%m/%Y') if collab.th_birthday else '........................',
            'ctv_cccd': collab.th_identification_id or '........................',
            'ctv_cccd_date': collab.th_id_issue_date.strftime('%d/%m/%Y') if collab.th_id_issue_date else '........................',
            'ctv_cccd_place': collab.th_id_issue_place or '........................',
            'ctv_permanent_address': collab.th_permanent_address or '........................',
            'ctv_phone': collab.th_phone or self.th_phone or '........................',
            'ctv_email': collab.th_email or self.th_email or '........................',
            'ctv_tax_code': collab.th_tax_code or '........................',
            'ctv_bank_account': collab.th_bank_account_number or '........................',
            'ctv_bank_name': collab.th_bank_name or '........................',
            'ctv_bank_branch': collab.th_bank_branch or '........................',
            'contract_code': self.th_code or '........................',
            'contract_name': self.name or '........................',
            'contract_type': ', '.join(self.th_contract_type_ids.mapped('name')) or '........................',
            'date_start': self.date_start.strftime('%d/%m/%Y') if self.date_start else '........................',
            'date_end': self.date_end.strftime('%d/%m/%Y') if self.date_end else '........................',
            'program': collab.th_program or self.name or '........................',
            'current_day': f"{today.day:02d}",
            'current_month': f"{today.month:02d}",
            'current_year': f"{today.year}",
            'signature_company': signature_company_html,
            'signature_collaborator': signature_collaborator_html,
        }

    def action_render_from_template(self):
        """Trộn dữ liệu thông tin CTV và hợp đồng vào mẫu đã chọn."""
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Chỉ có thể soạn hợp đồng từ mẫu khi hợp đồng ở trạng thái "Dự thảo".'))
            if rec.th_is_locked:
                raise UserError(_('Hợp đồng "%s" đã khóa nội dung. Vui lòng mở khóa trước khi thực hiện soạn lại.') % rec.name)
            if not rec.th_contract_template_id:
                raise UserError(_('Vui lòng chọn Mẫu hợp đồng trước khi thực hiện soạn nội dung cho hợp đồng "%s".') % rec.name)
            if not rec.th_contract_template_id.body_html:
                raise UserError(_('Mẫu hợp đồng "%s" chưa có nội dung văn bản.') % rec.th_contract_template_id.name)

            ctx = rec._get_template_render_context()
            rendered_html = rec.th_contract_template_id.body_html
            for key, val in ctx.items():
                rendered_html = re.sub(r'\{\{\s*' + re.escape(key) + r'\s*\}\}', str(val), rendered_html)

            rec.write({
                'th_contract_html': rendered_html,
                'th_source_type': 'template',
            })
            rec.message_post(body=_('Đã nạp và trộn dữ liệu hợp đồng từ mẫu: %s') % rec.th_contract_template_id.name)

    def action_unlock_contract_content(self):
        """Mở khóa nội dung văn bản để nhân sự BOF chỉnh sửa lại trước khi trình duyệt."""
        for rec in self:
            if rec.state not in ('draft', 'legal_review'):
                raise UserError(_('Chỉ có thể mở khóa nội dung khi hợp đồng ở trạng thái "Dự thảo" hoặc "Chờ duyệt".'))
            rec.write({'th_is_locked': False})
            rec.message_post(body=_('Đã mở khóa nội dung hợp đồng để chỉnh sửa lại.'))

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

        if not self.th_contract_html and html_content:
            self.th_contract_html = html_content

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

    def action_generate_contract_pdf(self):
        """Kết xuất tệp PDF chính thức từ nội dung đã soạn, lưu tệp và khóa nội dung trình duyệt."""
        report_xmlid = 'th_collaborator.action_report_th_collaborator_contract'
        for rec in self:
            if not rec.th_contract_html:
                raise UserError(_('Hợp đồng "%s" chưa có nội dung văn bản để kết xuất PDF.') % rec.name)

            # Render nội dung file PDF qua wkhtmltopdf
            pdf_content, _unused = self.env['ir.actions.report']._render_qweb_pdf(report_xmlid, rec.ids)

            phone = rec.th_phone or rec.th_collaborator_id.th_phone or 'NoPhone'
            collab_name = re.sub(r'[^\w\s-]', '', rec.th_collaborator_id.name or 'CTV').strip().replace(' ', '_')
            code = re.sub(r'[^\w\s-]', '', rec.th_code or 'HD').strip().replace(' ', '_')
            file_name = f"{phone}_{collab_name}_{code}.pdf"

            # Tạo bản ghi ir.attachment lưu trữ file PDF
            attachment = self.env['ir.attachment'].create({
                'name': file_name,
                'datas': base64.b64encode(pdf_content),
                'mimetype': 'application/pdf',
                'res_model': rec._name,
                'res_id': rec.id,
            })

            # Gắn vào th_company_attachment_ids và đánh dấu khóa
            rec.write({
                'th_company_attachment_ids': [Command.link(attachment.id)],
                'th_contract_flow': 'raw_template',
                'th_is_locked': True,
            })

            # Tạo bản ghi chi tiết trong danh sách tệp th_document_ids
            self.env['th.collaborator.contract.document'].create({
                'th_contract_id': rec.id,
                'name': file_name,
                'th_document_type': 'company_raw',
                'th_file': base64.b64encode(pdf_content),
                'th_file_name': file_name,
                'th_attachment_id': attachment.id,
                'th_uploaded_by': 'company',
                'th_notes': _('Được tạo tự động từ Mẫu hợp đồng: %s') % (rec.th_contract_template_id.name or _('Mẫu hệ thống')),
            })

            rec.message_post(body=_('Đã kết xuất thành công tệp hợp đồng PDF "%s" từ mẫu và khóa nội dung để trình duyệt.') % file_name)

        return True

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

        # Cập nhật trạng thái hàng loạt rồi ghi nhật ký chatter cho từng hợp đồng hợp lệ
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
            'Gửi duyệt pháp chế hàng loạt: thành công %s, bỏ qua %s (người thực hiện: %s)',
            len(valid_contracts), len(skipped_records), self.env.user.login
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
            # Chốt và khóa snapshot thông tin liên hệ tại thời điểm pháp chế duyệt
            approve_vals = {'state': 'approved'}
            if not rec.th_phone and rec.th_collaborator_id.th_phone:
                approve_vals['th_phone'] = rec.th_collaborator_id.th_phone
            if not rec.th_email and rec.th_collaborator_id.th_email:
                approve_vals['th_email'] = rec.th_collaborator_id.th_email
            if not rec.th_email_cc and rec.th_collaborator_id.th_email_cc:
                approve_vals['th_email_cc'] = rec.th_collaborator_id.th_email_cc
            rec.write(approve_vals)
            rec.message_post(body=_('Bộ phận Pháp chế (%s) đã chấp nhận duyệt hợp đồng. Thông tin liên hệ tại thời điểm duyệt (SĐT: %s, Email: %s, Email CC: %s) đã được chốt và khóa cố định theo hợp đồng.') % (
                self.env.user.name, rec.th_phone or '', rec.th_email or '', rec.th_email_cc or _('Không có')
            ))

    def action_legal_approve_batch(self):
        """Duyệt hàng loạt hợp đồng đang ở trạng thái Chờ duyệt."""
        self._check_legal_approval_rights()
        valid_contracts = self.filtered(lambda c: c.state == 'legal_review' and not c.th_is_readonly)
        if not valid_contracts:
            raise UserError(_('Không có hợp đồng nào ở trạng thái "Chờ duyệt" hợp lệ để phê duyệt.'))
        for rec in valid_contracts:
            approve_vals = {'state': 'approved'}
            if not rec.th_phone and rec.th_collaborator_id.th_phone:
                approve_vals['th_phone'] = rec.th_collaborator_id.th_phone
            if not rec.th_email and rec.th_collaborator_id.th_email:
                approve_vals['th_email'] = rec.th_collaborator_id.th_email
            if not rec.th_email_cc and rec.th_collaborator_id.th_email_cc:
                approve_vals['th_email_cc'] = rec.th_collaborator_id.th_email_cc
            rec.write(approve_vals)
            rec.message_post(body=_('Bộ phận Pháp chế (%s) đã chấp nhận duyệt hàng loạt hợp đồng đạt yêu cầu. Thông tin liên hệ đã được chốt và khóa cố định theo hợp đồng.') % self.env.user.name)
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
            rec.write({
                'state': 'draft',
                'th_is_locked': False,
            })
            rec.message_post(body=_('Bộ phận Pháp chế (%s) không chấp nhận duyệt và yêu cầu nhân viên phụ trách kiểm tra, cập nhật lại hợp đồng (trả về Dự thảo và mở khóa nội dung).') % self.env.user.name)

    def action_open_reject_wizard(self):
        """Mở popup tiếp nhận lý do từ chối phê duyệt pháp chế."""
        self.ensure_one()
        return {
            'name': _('Pháp chế từ chối phê duyệt hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_contract_id': self.id,
            }
        }

    def action_set_sent(self):
        """Chuyển hợp đồng sang trạng thái Gửi mail thủ công."""
        self.write({'state': 'sent'})

    def action_set_close(self):
        """Quản lý chuyển hợp đồng từ Chờ duyệt sang trạng thái hoàn tất."""
        if not (self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser()):
            raise UserError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền phê duyệt Hoàn tất hợp đồng.'))
        for rec in self:
            has_final_file = bool(
                rec.th_final_attachment_id or
                rec.th_document_ids.filtered(lambda d: d.th_document_type in ('final_signed', 'ctv_signed', 'ctv_digital_signed')) or
                rec.th_self_attachment_ids
            )
            if not has_final_file:
                raise UserError(
                    _('Không thể hoàn tất hợp đồng "%s": CTV chưa nộp tệp bản ký hợp đồng.')
                    % rec.name
                )
            if not rec.th_final_attachment_id:
                final_doc = rec.th_document_ids.filtered(lambda d: d.th_document_type in ('final_signed', 'ctv_signed', 'ctv_digital_signed'))[:1]
                if final_doc and final_doc.th_attachment_id:
                    rec.th_final_attachment_id = final_doc.th_attachment_id.id
            rec.write({'state': 'close'})
            rec.message_post(body=_('Quản lý (%s) đã phê duyệt hoàn tất hợp đồng.') % self.env.user.name)

    def action_set_close_batch(self):
        """Quản lý duyệt hoàn tất hàng loạt cho các hợp đồng đang ở Chờ duyệt (hoặc Chờ ký)."""
        if not (self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser()):
            raise UserError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền phê duyệt Hoàn tất hợp đồng.'))
        valid_contracts = self.filtered(
            lambda c: c.state in ('submitted', 'pending_sign') and not c.th_is_readonly and (
                c.th_final_attachment_id or c.th_self_attachment_ids or c.th_document_ids.filtered(lambda d: d.th_document_type in ('final_signed', 'ctv_signed', 'ctv_digital_signed'))
            )
        )
        if not valid_contracts:
            raise UserError(_('Không có hợp đồng nào ở trạng thái "Chờ duyệt" có tệp nộp để Quản lý duyệt hoàn tất.'))
        for rec in valid_contracts:
            if not rec.th_final_attachment_id:
                final_doc = rec.th_document_ids.filtered(lambda d: d.th_document_type in ('final_signed', 'ctv_signed', 'ctv_digital_signed'))[:1]
                if final_doc and final_doc.th_attachment_id:
                    rec.th_final_attachment_id = final_doc.th_attachment_id.id
            rec.write({'state': 'close'})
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
        """Hủy hợp đồng."""
        self.write({'state': 'cancel'})

    def _compute_mail_statistics(self):
        """Tính toán thống kê số lượng và tỷ lệ email đã gửi cho hợp đồng này."""
        MailSent = self.env['th.collaborator.mail.sent']
        for contract in self:
            mails = MailSent.search([('th_contract_id', '=', contract.id)])
            sent_count = len(mails.filtered(lambda m: m.state in ('sent', 'outgoing', 'exception')))
            delivered_count = len(mails.filtered(lambda m: m.state == 'sent'))
            failed_count = len(mails.filtered(lambda m: m.state == 'exception'))

            contract.th_mail_sent_count = sent_count
            contract.th_mail_delivered_count = delivered_count
            contract.th_mail_failed_count = failed_count

            if sent_count > 0:
                contract.th_mail_delivered_ratio = int(100 * delivered_count / sent_count)
                contract.th_mail_failed_ratio = int(100 * failed_count / sent_count)
            else:
                contract.th_mail_delivered_ratio = 0
                contract.th_mail_failed_ratio = 0

    def th_action_view_sent_mails(self):
        """Mở danh sách toàn bộ email đã phát hành cho hợp đồng này."""
        self.ensure_one()
        return {
            'name': _('Email đã gửi - Hợp đồng %s') % (self.th_code or self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.mail.sent',
            'view_mode': 'tree,form',
            'domain': [('th_contract_id', '=', self.id)],
            'context': {'create': False, 'edit': False, 'delete': False},
        }

    def th_action_view_delivered_mails(self):
        """Mở danh sách email đã gửi thành công (sent) cho hợp đồng này."""
        self.ensure_one()
        return {
            'name': _('Email đã nhận - Hợp đồng %s') % (self.th_code or self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.mail.sent',
            'view_mode': 'tree,form',
            'domain': [('th_contract_id', '=', self.id), ('state', '=', 'sent')],
            'context': {'create': False, 'edit': False, 'delete': False},
        }

    def th_action_view_failed_mails(self):
        """Mở danh sách email gửi thất bại của hợp đồng này."""
        self.ensure_one()
        return {
            'name': _('Email lỗi - Hợp đồng %s') % (self.th_code or self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.mail.sent',
            'view_mode': 'tree,form',
            'domain': [('th_contract_id', '=', self.id), ('state', '=', 'exception')],
            'context': {'create': False, 'edit': False, 'delete': False},
        }

    @api.depends('th_access_token')
    def _compute_upload_url(self):
        """Dựng đường dẫn trang web công khai để CTV tải lên hợp đồng."""
        for rec in self:
            rec.th_upload_url = rec.th_access_token and '%s/th_collaborator/upload/%s' % (
                rec.get_base_url(), rec.th_access_token) or False

    def th_action_regenerate_token(self):
        """Tạo mới token upload và làm mất hiệu lực đường dẫn upload cũ."""
        self.ensure_one()
        self.th_access_token = self.th_default_access_token()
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

    def _build_self_contract_file_names(self, original_names):
        """Quy chuẩn hóa tên tệp CTV tải lên theo cú pháp: SĐT_MãHĐ_TênHĐ.đuôi_tệp."""
        self.ensure_one()
        phone = self.th_collaborator_id.th_phone_normalized or ''
        code = self.th_code or ''
        name = self.name or ''
        base_name = re.sub(r'[\\/:*?"<>|]+', '_', f'{phone}_{code}_{name}').strip()
        file_names = []
        for index, original_name in enumerate(original_names, start=1):
            extension = os.path.splitext(original_name or '')[1].lower()
            suffix = f'_{index}' if len(original_names) > 1 else ''
            file_names.append(f'{base_name}{suffix}{extension}')
        return file_names

    def _add_self_contracts(self, files, upload_type='signed_template', ctv_notes=None):
        """Lưu trữ tệp hợp đồng do CTV gửi lên qua cổng portal trực tuyến."""
        self.ensure_one()
        Attachment = self.env['ir.attachment']
        DocModel = self.env['th.collaborator.contract.document']
        existing_attachments = {att.name: att for att in self.th_self_attachment_ids}
        file_names = self._build_self_contract_file_names([file_name for file_name, dummy in files])

        result_attachments = self.env['ir.attachment']
        commands = []
        is_raw = bool(upload_type == 'raw_template')
        doc_type = 'ctv_signed' if is_raw else 'ctv_digital_signed'
        notes = _('Bản ký từ mẫu chưa có chữ ký số công ty') if is_raw else _('Bản ký từ mẫu đã có chữ ký số công ty')
        if ctv_notes:
            notes = f"{notes} | Ghi chú CTV: {ctv_notes}"

        for file_name, (dummy, content) in zip(file_names, files):
            raw_b64 = base64.b64encode(content) if isinstance(content, bytes) else content
            if file_name in existing_attachments:
                att = existing_attachments[file_name]
                att.write({'raw': content})
                result_attachments |= att
            else:
                att = Attachment.create({
                    'name': file_name,
                    'raw': content,
                    'res_model': self._name,
                    'res_id': self.id,
                })
                commands.append(Command.link(att.id))
                result_attachments |= att

            existing_doc = self.th_document_ids.filtered(
                lambda d: d.name == file_name and d.th_uploaded_by == 'ctv')[:1]
            if existing_doc:
                existing_doc.write({
                    'th_file': raw_b64,
                    'th_document_type': doc_type,
                    'th_upload_date': fields.Datetime.now(),
                    'th_attachment_id': att.id,
                    'th_notes': notes,
                })
            else:
                DocModel.create({
                    'name': file_name,
                    'th_contract_id': self.id,
                    'th_document_type': doc_type,
                    'th_file': raw_b64,
                    'th_file_name': file_name,
                    'th_attachment_id': att.id,
                    'th_uploaded_by': 'ctv',
                    'th_upload_date': fields.Datetime.now(),
                    'th_notes': notes,
                })

        new_state = 'pending_sign' if is_raw else 'submitted'
        vals = {
            'th_last_upload_date': fields.Datetime.now(),
            'state': new_state,
            'th_contract_flow': upload_type,
        }
        if commands:
            vals['th_self_attachment_ids'] = commands
        self.write(vals)

        if is_raw:
            msg = _('CTV đã nộp %s file hợp đồng từ mẫu chưa có chữ ký số công ty: %s. Trạng thái chuyển sang Chờ ký.') % (
                len(result_attachments), ', '.join(result_attachments.mapped('name')))
        else:
            msg = _('CTV đã nộp %s file hợp đồng từ mẫu đã có chữ ký số công ty: %s. Trạng thái chuyển sang Chờ duyệt.') % (
                len(result_attachments), ', '.join(result_attachments.mapped('name')))
        if ctv_notes:
            msg += _('<br/><strong>Ghi chú từ CTV:</strong> <em>%s</em>') % ctv_notes
        self.message_post(body=msg, subtype_xmlid='mail.mt_comment')
        _logger.info('Collaborator contract %s: uploaded %s file(s) with state %s', self.id, len(result_attachments), new_state)
        return result_attachments

    @api.model
    def _get_contract_mail_template(self):
        """Lấy mẫu email phát hành hợp đồng theo cấu hình hệ thống hoặc mẫu mặc định."""
        template_id = self.env['ir.config_parameter'].sudo().get_param('th_collaborator.contract_mail_template_id')
        if template_id:
            template = self.env['mail.template'].browse(int(template_id)).exists()
            if template:
                return template
        return self.env.ref(
            'th_collaborator.th_collaborator_profile_send_mail_template', raise_if_not_found=False)

    @api.model
    def _get_contract_reminder_mail_template(self):
        """Lấy mẫu email nhắc nhở nộp hợp đồng theo cấu hình hệ thống hoặc mẫu mặc định."""
        template_id = self.env['ir.config_parameter'].sudo().get_param('th_collaborator.contract_reminder_mail_template_id')
        if template_id:
            template = self.env['mail.template'].browse(int(template_id)).exists()
            if template:
                return template
        return self.env.ref(
            'th_collaborator.th_collaborator_contract_reminder_mail_template', raise_if_not_found=False)

    def _get_company_mail_attachments(self):
        """Lấy danh sách tệp đính kèm do công ty cung cấp để gửi mail cho CTV."""
        self.ensure_one()
        target_docs = self.th_document_ids.filtered(
            lambda d: d.th_document_type in ('company_raw', 'company_signed')
        )
        attachments = target_docs.mapped('th_attachment_id')
        if not attachments and self.th_company_attachment_ids:
            attachments = self.th_company_attachment_ids
        return attachments

    def _get_contract_mail_cc(self, include_officer=False):
        """Lấy danh sách địa chỉ email CC từ hợp đồng (kèm email người phụ trách nếu cần)."""
        self.ensure_one()
        cc_list = []
        # Ưu tiên lấy email CC lưu trên hợp đồng (đã chốt khi duyệt), nếu chưa có thì lấy từ hồ sơ CTV
        email_cc = self.th_email_cc or self.th_collaborator_id.th_email_cc
        if email_cc:
            raw_ccs = [e.strip() for e in email_cc.replace(';', ',').split(',') if e.strip()]
            cc_list.extend(raw_ccs)
        if include_officer and self.user_id.email:
            if self.user_id.email not in cc_list:
                cc_list.append(self.user_id.email)
        return ', '.join(cc_list) if cc_list else False

    def th_action_send_contract_mail(self):
        """Phát hành email mời ký hợp đồng đến địa chỉ email của CTV."""
        self.ensure_one()
        error_msg = False
        if self.state not in ('approved', 'sent', 'mail_error'):
            error_msg = _('Hợp đồng chưa được Bộ phận Pháp chế phê duyệt (Cần ở trạng thái "Đã duyệt" trước khi gửi email).')
        elif not self.th_email:
            error_msg = _('CTV chưa có địa chỉ email để gửi hợp đồng.')
        elif not self.user_id.email:
            error_msg = _('Người phụ trách chưa có địa chỉ email để làm hòm thư phát hành.')

        company_attachments = self._get_company_mail_attachments()
        if not company_attachments and not error_msg:
            error_msg = _('Hợp đồng chưa có tài liệu có trạng thái bản công ty ký số hoặc bản công ty chưa ký số để gửi.')

        default_template = self._get_contract_mail_template()
        if not default_template and not error_msg:
            error_msg = _('Không tìm thấy mẫu email gửi hợp đồng.')

        if error_msg:
            self.write({
                'state': 'mail_error',
                'th_mail_error': error_msg,
            })
            self.message_post(body=_('Gửi email hợp đồng thất bại: %s') % error_msg)
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Gửi email hợp đồng thất bại'),
                    'message': error_msg,
                    'type': 'danger',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

        try:
            email_values = {
                'email_from': self.user_id.email_formatted,
                'reply_to': self.user_id.email_formatted,
                'attachment_ids': company_attachments.ids,
            }
            email_cc = self._get_contract_mail_cc()
            if email_cc:
                email_values['email_cc'] = email_cc
            mail_id = default_template.send_mail(self.id, force_send=True, email_values=email_values)
            mail = self.env['mail.mail'].browse(mail_id)
            if mail.exists() and mail.state == 'exception':
                err_detail = mail.failure_reason or _('Máy chủ gửi mail (SMTP) báo lỗi khi gửi thư.')
                self.write({
                    'state': 'mail_error',
                    'th_mail_error': err_detail,
                })
                self.message_post(body=_('Gửi email hợp đồng thất bại: %s') % err_detail)
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Gửi email hợp đồng thất bại'),
                        'message': err_detail,
                        'type': 'danger',
                        'sticky': True,
                        'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                    }
                }

            vals = {
                'th_mail_sent_date': fields.Datetime.now(),
                'th_reminder_date': False,
                'th_mail_error': False,
                'state': 'sent',
            }
            self.write(vals)
            attached_names = ', '.join(company_attachments.mapped('name'))
            self.message_post(
                body=_('Đã phát hành email hợp đồng thành công cho CTV: %s (Đính kèm: %s)') % (self.th_email, attached_names)
            )
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Thành công'),
                    'message': _('Đã phát hành email hợp đồng thành công cho CTV: %s') % self.th_email,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }
        except Exception as e:
            err_detail = str(e)
            self.write({
                'state': 'mail_error',
                'th_mail_error': err_detail,
            })
            self.message_post(body=_('Gửi email hợp đồng thất bại: %s') % err_detail)
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Gửi email hợp đồng thất bại'),
                    'message': err_detail,
                    'type': 'danger',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def th_action_send_contract_mail_batch(self):
        """Gửi email hợp đồng hàng loạt cho các bản ghi được chọn trên danh sách."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một hợp đồng để gửi mail.'))

        default_template = self._get_contract_mail_template()
        if not default_template:
            raise UserError(_('Không tìm thấy mẫu email gửi hợp đồng.'))

        skipped_records = []
        processable_records = self.env['th.collaborator.contract']

        for rec in self:
            if rec.state in ('close', 'cancel'):
                skipped_records.append((rec, _('Đã hoàn tất hoặc đã hủy')))
            elif rec.th_is_expired:
                skipped_records.append((rec, _('Đã hết hạn hiệu lực')))
            elif rec.state in ('submitted', 'pending_sign', 'valid'):
                skipped_records.append((rec, _('CTV đã nộp bản ký / đang xử lý duyệt')))
            elif rec.state == 'sent':
                skipped_records.append((rec, _('Đã gửi mail trước đó')))
            elif rec.state not in ('approved', 'mail_error'):
                skipped_records.append((rec, _('Chưa được Pháp chế phê duyệt')))
            else:
                processable_records |= rec

        if not processable_records:
            skip_details = '\n'.join([f"- {r.th_code or r.name} ({r.th_collaborator_id.name}): {reason}" for r, reason in skipped_records[:10]])
            if len(skipped_records) > 10:
                skip_details += _('\n- ... và %s hợp đồng khác.') % (len(skipped_records) - 10)
            raise UserError(
                _('Không có hợp đồng nào phù hợp để gửi mail trong các bản ghi đã chọn.\n\nChi tiết các hợp đồng bị bỏ qua:\n%s')
                % skip_details
            )

        success_records = self.env['th.collaborator.contract']
        failed_records = []

        for rec in processable_records:
            company_attachments = rec._get_company_mail_attachments()
            error_msg = False
            if not rec.th_email:
                error_msg = _('CTV chưa có địa chỉ email.')
            elif not company_attachments:
                error_msg = _('Hợp đồng chưa có tài liệu có trạng thái bản công ty ký số hoặc bản công ty chưa ký số.')
            elif not rec.user_id.email:
                error_msg = _('Người phụ trách chưa có địa chỉ email.')

            if error_msg:
                rec.write({
                    'state': 'mail_error',
                    'th_mail_error': error_msg,
                })
                failed_records.append((rec, error_msg))
                continue

            try:
                email_values = {
                    'email_from': rec.user_id.email_formatted,
                    'reply_to': rec.user_id.email_formatted,
                    'attachment_ids': company_attachments.ids,
                }
                email_cc = rec._get_contract_mail_cc()
                if email_cc:
                    email_values['email_cc'] = email_cc
                mail_id = default_template.send_mail(rec.id, force_send=True, email_values=email_values)
                mail = self.env['mail.mail'].browse(mail_id)
                if mail.exists() and mail.state == 'exception':
                    err_detail = mail.failure_reason or _('Máy chủ gửi mail (SMTP) báo lỗi khi gửi thư.')
                    rec.write({
                        'state': 'mail_error',
                        'th_mail_error': err_detail,
                    })
                    rec.message_post(body=_('Gửi email hợp đồng thất bại: %s') % err_detail)
                    failed_records.append((rec, err_detail))
                    continue

                vals = {
                    'th_mail_sent_date': fields.Datetime.now(),
                    'th_reminder_date': False,
                    'th_mail_error': False,
                    'state': 'sent',
                }
                rec.write(vals)
                attached_names = ', '.join(company_attachments.mapped('name'))
                rec.message_post(
                    body=_('Đã phát hành email hợp đồng thành công cho CTV: %s (Đính kèm: %s)') % (rec.th_email, attached_names)
                )
                success_records |= rec
            except Exception as e:
                err_detail = str(e)
                rec.write({
                    'state': 'mail_error',
                    'th_mail_error': err_detail,
                })
                rec.message_post(body=_('Gửi email hợp đồng thất bại: %s') % err_detail)
                failed_records.append((rec, err_detail))

        summary_lines = [
            _('Tổng kết gửi mail: Thành công %s/%s hợp đồng cần gửi.') % (len(success_records), len(processable_records))
        ]
        if skipped_records:
            summary_lines.append(_('Đã bỏ qua %s hợp đồng do đã hoàn tất, đã nộp hoặc đã gửi mail trước đó.') % len(skipped_records))
        if failed_records:
            summary_lines.append(_('\nDanh sách thất bại (%s):') % len(failed_records))
            for contract, reason in failed_records[:10]:
                summary_lines.append(f"- {contract.th_code or contract.name} ({contract.th_collaborator_id.name}): {reason}")
            if len(failed_records) > 10:
                summary_lines.append(_('- ... và %s hợp đồng khác.') % (len(failed_records) - 10))

        message = '\n'.join(summary_lines)
        _logger.info('Batch mail sent: %s success, %s skipped, %s failed', len(success_records), len(skipped_records), len(failed_records))

        notify_type = 'success' if not failed_records else ('warning' if success_records else 'danger')
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Kết quả gửi email hợp đồng'),
                'type': notify_type,
                'message': message,
                'sticky': bool(failed_records or skipped_records),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }

    def th_action_send_final_contract_mail(self):
        """Gửi trả bản hợp đồng đã hoàn tất đủ 2 chữ ký cho CTV qua email."""
        self.ensure_one()
        if not self.th_final_attachment_id:
            final_doc = self.th_document_ids.filtered(lambda d: d.th_document_type == 'final_signed')[:1]
            if final_doc and final_doc.th_attachment_id:
                self.th_final_attachment_id = final_doc.th_attachment_id.id

        if not self.th_final_attachment_id:
            raise UserError(_('Vui lòng tải lên tệp hợp đồng hoàn tất đã đủ 2 chữ ký trước khi gửi trả CTV.'))
        if not self.th_email:
            raise UserError(_('CTV chưa có địa chỉ email để gửi hợp đồng.'))

        mail_values = {
            'subject': _('[%s] HỢP ĐỒNG HOÀN TẤT ĐỦ CHỮ KÝ - %s') % (self.env.company.name, self.name),
            'body_html': _(
                '<p>Kính gửi Anh/Chị <strong>%s</strong>,</p>'
                '<p>Công ty xin gửi lại Anh/Chị bản hợp đồng <strong>"%s"</strong> (Mã: <strong>%s</strong>) '
                'đã có đầy đủ chữ ký của hai bên trong tệp đính kèm để Anh/Chị lưu trữ.</p>'
                '<p>Trân trọng cảm ơn sự hợp tác của Anh/Chị!</p>'
            ) % (self.th_collaborator_id.name, self.name, self.th_code),
            'email_from': self.user_id.email_formatted or self.env.company.email,
            'reply_to': self.user_id.email_formatted or self.env.company.email,
            'email_to': self.th_email,
            'attachment_ids': [Command.link(self.th_final_attachment_id.id)],
        }
        email_cc = self._get_contract_mail_cc()
        if email_cc:
            mail_values['email_cc'] = email_cc
        mail = self.env['mail.mail'].sudo().create(mail_values)
        mail.send()
        self.write({'state': 'close'})
        self.message_post(body=_('Đã gửi trả hợp đồng hoàn tất "%s" cho CTV qua email và chuyển trạng thái sang Hoàn tất.') % self.th_final_attachment_id.name)
        return True

    def action_open_upload_document_wizard(self):
        """Mở cửa sổ wizard cho phép nhân viên tải lên tệp hợp đồng."""
        self.ensure_one()
        if self.th_is_readonly:
            raise UserError(_('Hợp đồng đã ở trạng thái Hoàn tất hoặc đã Hết hạn, không thể tải lên thêm tệp.'))
        if self.state in ('close', 'cancel'):
            raise UserError(_('Hợp đồng đã ở trạng thái Hoàn tất hoặc Đã hủy, không thể tải lên thêm tệp.'))
        # Tự động gán phân loại bản ký mặc định theo ngữ cảnh
        default_doc_type = 'final_signed' if self.state in ('submitted', 'pending_sign') else False
        if not default_doc_type and self.state in ('draft', 'legal_review'):
            type_names = ' '.join(self.th_contract_type_ids.mapped('name') or []).lower()
            if any(k in type_names for k in ('chưa ký', 'chua ky')) or self.th_contract_flow == 'raw_template':
                default_doc_type = 'company_raw'
            else:
                default_doc_type = 'company_signed'
        return {
            'name': _('Tải lên tệp hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.document.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_contract_id': self.id,
                'default_th_document_type': default_doc_type,
            },
        }

    def _get_download_contract_action(self, contract_type):
        """Khởi tạo hành động tải tệp hợp đồng về máy người dùng theo phân loại."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất 1 hợp đồng.'))
        contract = self[0]
        if contract_type == 'company':
            attachments = contract._get_company_mail_attachments()
        elif contract_type == 'self':
            attachments = contract.th_self_attachment_ids
        else:
            attachments = contract.th_final_attachment_id

        if not attachments:
            raise UserError(_('Hợp đồng "%s" chưa có file để tải về.') % contract.name)

        return {
            'type': 'ir.actions.act_url',
            'url': f'/th_collaborator/download_file?contract_id={contract.id}&contract_type={contract_type}',
            'target': 'self',
        }

    def th_action_download_company_contracts(self):
        """Tải tệp hợp đồng do công ty cung cấp về máy."""
        return self._get_download_contract_action('company')

    def th_action_download_self_contracts(self):
        """Tải tệp hợp đồng do CTV nộp về máy."""
        return self._get_download_contract_action('self')

    def th_action_download_final_contracts(self):
        """Tải tệp hợp đồng hoàn tất đủ chữ ký hai bên về máy."""
        return self._get_download_contract_action('final')

    def action_open_batch_contract_wizard(self):
        """Mở cửa sổ wizard thao tác tải / nạp hàng loạt cho các hợp đồng đã chọn."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất 1 hợp đồng.'))
        return {
            'name': _('Thao tác tệp hợp đồng hàng loạt'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.batch.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_contract_ids': [Command.set(self.ids)],
            },
        }

    def th_action_send_contract_reminder(self):
        """Gửi email nhắc nhở CTV hoàn thiện và nộp bản ký hợp đồng (kèm tệp hợp đồng công ty)."""
        self.ensure_one()
        if self.state in ('close', 'cancel'):
            raise UserError(_('Hợp đồng "%s" đã hoàn tất hoặc đã hủy, không thể gửi nhắc nhở.') % self.name)
        if self.th_is_expired:
            raise UserError(_('Hợp đồng "%s" đã hết hạn hiệu lực.') % self.name)
        if self.th_is_signed:
            raise UserError(_('Hợp đồng "%s" đã được CTV nộp bản ký.') % self.name)
        if not self.th_email:
            raise UserError(_('CTV chưa có địa chỉ email để gửi thư nhắc nhở.'))

        company_attachments = self._get_company_mail_attachments()
        if not company_attachments:
            raise UserError(_('Hợp đồng chưa có tài liệu công ty để đính kèm gửi thư nhắc nhở.'))

        reminder_template = self._get_contract_reminder_mail_template()
        if not reminder_template:
            raise UserError(_('Không tìm thấy mẫu email nhắc nhở hợp đồng.'))

        try:
            email_values = {
                'email_from': self.user_id.email_formatted or self.env.company.email,
                'reply_to': self.user_id.email_formatted or self.env.company.email,
                'email_to': self.th_email,
                'email_cc': self._get_contract_mail_cc(include_officer=True),
                'attachment_ids': company_attachments.ids,
            }
            reminder_template.send_mail(self.id, force_send=True, email_values=email_values)
            self.write({
                'th_reminder_date': fields.Datetime.now(),
            })
            attached_names = ', '.join(company_attachments.mapped('name'))
            self.message_post(
                body=_('Đã gửi email nhắc nhở CTV nộp bản ký hợp đồng đến: %s (Đính kèm: %s)') % (self.th_email, attached_names)
            )
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Thành công'),
                    'message': _('Đã gửi email nhắc nhở nộp bản ký cho CTV: %s') % self.th_email,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }
        except Exception as e:
            err_detail = str(e)
            self.message_post(body=_('Gửi email nhắc nhở hợp đồng thất bại: %s') % err_detail)
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Gửi email nhắc nhở thất bại'),
                    'message': err_detail,
                    'type': 'danger',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    @api.model
    def th_cron_send_contract_reminders(self):
        """Cron job hằng ngày: Cập nhật hạn hợp đồng và tự động gửi email nhắc nhở nộp hợp đồng sau 2 ngày nếu CTV chưa nộp bản ký."""
        today = fields.Date.context_today(self)
        active_contracts = self.search([
            ('date_end', '!=', False),
            ('state', 'not in', ('close', 'cancel')),
        ])
        if active_contracts:
            active_contracts._compute_expiration_status()

        contracts = self.search([
            ('state', '=', 'sent'),
            ('th_mail_sent_date', '!=', False),
            ('th_reminder_date', '=', False),
            ('th_is_signed', '=', False),
            ('th_is_expired', '=', False),
            ('th_email', '!=', False),
        ])
        reminder_template = self._get_contract_reminder_mail_template()
        if not reminder_template:
            _logger.warning('Không tìm thấy mẫu email nhắc nhở hợp đồng.')
            return False

        reminded_count = 0
        for contract in contracts:
            sent_date = fields.Date.to_date(contract.th_mail_sent_date)
            if not sent_date:
                continue
            days_diff = (today - sent_date).days
            if days_diff >= 2:
                try:
                    company_attachments = contract._get_company_mail_attachments()
                    email_values = {
                        'email_from': contract.user_id.email_formatted or self.env.company.email,
                        'reply_to': contract.user_id.email_formatted or self.env.company.email,
                        'email_to': contract.th_email,
                        'email_cc': contract._get_contract_mail_cc(include_officer=True),
                        'attachment_ids': company_attachments.ids,
                    }
                    reminder_template.send_mail(contract.id, force_send=True, email_values=email_values)
                    contract.write({
                        'th_reminder_date': fields.Datetime.now(),
                    })
                    attached_names = ', '.join(company_attachments.mapped('name'))
                    contract.message_post(
                        body=_(
                            'Hệ thống đã tự động gửi email nhắc nhở CTV nộp bản ký hợp đồng sau %s ngày gửi thư lần đầu (Đính kèm: %s).'
                        ) % (days_diff, attached_names or _('Không có tệp'))
                    )
                    reminded_count += 1
                except Exception as e:
                    _logger.error('Lỗi khi gửi mail nhắc nhở hợp đồng %s: %s', contract.id, str(e))

        _logger.info('Cron th_cron_send_contract_reminders hoàn thành: %s hợp đồng được nhắc nhở.', reminded_count)
        return True


    # -------------------------------------------------------------------------
    # CÁC HÀM TIỆN ÍCH DÙNG CHUNG CHO BÓC TÁCH VÀ NẠP TỆP HỢP ĐỒNG (BASE METHODS)
    # -------------------------------------------------------------------------

    @api.model
    def th_extract_file_info(self, file_name):
        """Bóc tách số điện thoại, mã hợp đồng và tên CTV từ tên tệp tin theo quy chuẩn [Mã HĐ]-[SĐT]-[Tên CTV].
        
        Trả về tuple: (phone, code, collaborator_name)
        - phone: Số điện thoại chuẩn hóa (bắt đầu bằng 0, 10-11 số) hoặc False nếu không tìm thấy.
        - code: Mã hợp đồng hoặc False nếu không tìm thấy.
        - collaborator_name: Tên CTV hoặc False nếu không có.
        """
        Profile = self.env['th.collaborator.profile']
        base_name = os.path.splitext(os.path.basename(file_name or ''))[0].strip()

        # Tách chuỗi theo dấu gạch ngang '-', nếu không có thì thử tách theo dấu gạch dưới '_'
        parts = [p.strip() for p in re.split(r'\s*-\s*', base_name) if p.strip()]
        if len(parts) < 2:
            parts = [p.strip() for p in re.split(r'\s*_\s*', base_name) if p.strip()]

        # Tìm vị trí phần tử chứa số điện thoại hợp lệ
        phone_idx = -1
        phone_val = False
        for idx, part in enumerate(parts):
            norm_phone = Profile._normalize_phone(part)
            if norm_phone and len(norm_phone) in (10, 11) and norm_phone.startswith('0'):
                phone_idx = idx
                phone_val = norm_phone
                break

        if phone_idx != -1:
            if phone_idx > 0:
                # Cấu trúc: [Mã HĐ]-[SĐT]-[Tên CTV]
                code = '-'.join(parts[:phone_idx]).strip()
                collaborator_name = ' - '.join(parts[phone_idx + 1:]).strip() if phone_idx + 1 < len(parts) else False
            else:
                # Cấu trúc: [SĐT]-[Mã HĐ]-[Tên CTV]
                code = parts[1].strip() if len(parts) > 1 else False
                collaborator_name = ' - '.join(parts[2:]).strip() if len(parts) > 2 else False
            return phone_val, code, collaborator_name

        return False, False, False

    @api.model
    def th_match_contract_for_file(self, file_name, candidate_contracts=None):
        """Tìm kiếm và đối chiếu hợp đồng phù hợp từ tên tệp tin tải lên theo quy chuẩn [Mã HĐ]-[SĐT]-[Tên CTV].
        
        Trả về tuple: (contract, phone, code, collaborator_name, error_message)
        """
        phone, code, collaborator_name = self.th_extract_file_info(file_name)
        if not phone:
            return False, False, False, False, _('%s: Tên tệp thiếu Số điện thoại CTV hợp lệ. Bắt buộc theo quy chuẩn [Mã HĐ]-[SĐT]-[Tên CTV] (Ví dụ: HD01-0912345678-Nguyen Van A.pdf).') % file_name
        if not code or not code.strip():
            return False, phone, False, False, _('%s: Tên tệp thiếu Mã hợp đồng. Bắt buộc theo quy chuẩn [Mã HĐ]-[SĐT]-[Tên CTV] (Ví dụ: HD01-0912345678-Nguyen Van A.pdf).') % file_name

        Profile = self.env['th.collaborator.profile']
        if candidate_contracts is not None:
            # Đối chiếu trong danh sách hợp đồng ứng viên đã chọn (Batch Wizard)
            for contract in candidate_contracts:
                c_code = (contract.th_code or '').strip().lower()
                c_phone = contract.th_collaborator_id.th_phone_normalized or Profile._normalize_phone(contract.th_phone or '')
                if c_code == code.lower() and c_phone == phone:
                    return contract, phone, code, collaborator_name, False
            return False, phone, code, collaborator_name, _('%s: Không tìm thấy hợp đồng nào khớp cả Mã HĐ "%s" và SĐT "%s" trong danh sách đã chọn.') % (file_name, code, phone)
        else:
            # Tra cứu trong toàn bộ hệ thống (Upload Wizard)
            existing_contract = self.search([('th_code', '=', code)], limit=1)
            if existing_contract:
                c_phone = existing_contract.th_collaborator_id.th_phone_normalized or Profile._normalize_phone(existing_contract.th_phone or '')
                if c_phone != phone:
                    return False, phone, code, collaborator_name, _(
                        '%s: Mã HĐ "%s" thuộc về CTV khác (%s), không khớp với CTV có SĐT %s (%s).'
                    ) % (file_name, code, existing_contract.th_collaborator_id.name, phone, collaborator_name or _('Chưa rõ tên'))
            return existing_contract, phone, code, collaborator_name, False

    def th_attach_document_file(self, attachment, document_type='company_signed', notes=None, user_id=None):
        """Khởi tạo tài liệu th.collaborator.contract.document và liên kết tệp đính kèm vào hợp đồng hiện tại.
        
        - attachment: bản ghi ir.attachment hoặc tuple (file_name, file_data_base64)
        - document_type: loại bản ký ('company_signed', 'company_raw', 'ctv_signed', 'ctv_digital_signed', 'final_signed')
        - notes: ghi chú nguồn nạp
        - user_id: ID người thực hiện tải lên
        """
        self.ensure_one()
        DocModel = self.env['th.collaborator.contract.document']
        current_user = user_id or self.env.user.id

        if isinstance(attachment, models.Model) and attachment._name == 'ir.attachment':
            att = attachment
            file_name = att.name
            file_data = att.datas
        else:
            file_name, file_data = attachment
            # Dùng sudo() để đảm bảo quyền tạo ir.attachment gắn với hợp đồng
            att = self.env['ir.attachment'].sudo().create({
                'name': file_name,
                'datas': file_data,
                'res_model': self._name,
                'res_id': self.id,
            })

        if att.res_model != self._name or att.res_id != self.id:
            att.write({
                'res_model': self._name,
                'res_id': self.id,
            })

        doc_vals = {
            'name': file_name,
            'th_contract_id': self.id,
            'th_document_type': document_type,
            'th_file': file_data,
            'th_file_name': file_name,
            'th_attachment_id': att.id,
            'th_uploaded_by': 'company',
            'th_upload_date': fields.Datetime.now(),
            'th_user_id': current_user,
            'th_notes': notes or _('Bổ sung tệp tài liệu hợp đồng'),
        }
        # Dùng sudo() để đảm bảo nhân sự được phân quyền có thể ghi nhận tài liệu hợp đồng
        new_doc = DocModel.sudo().create(doc_vals)

        # Cập nhật liên kết đặc thù trên hợp đồng
        if document_type in ('company_signed', 'company_raw'):
            if att.id not in self.th_company_attachment_ids.ids:
                self.write({'th_company_attachment_ids': [Command.link(att.id)]})
        elif document_type == 'final_signed':
            self.write({'th_final_attachment_id': att.id})

        doc_type_label = dict(DocModel._fields['th_document_type'].selection).get(document_type, document_type)
        self.message_post(body=_('Đã nạp tệp tài liệu mới "%s" (Phân loại: %s).') % (file_name, doc_type_label))
        return new_doc

    def th_replace_document_file(self, attachment, document_type='company_signed', notes=None, user_id=None):
        """Thay thế tệp tài liệu cũ trên hợp đồng bằng tệp mới và dọn dẹp liên kết tệp cũ."""
        self.ensure_one()
        DocModel = self.env['th.collaborator.contract.document']
        current_user = user_id or self.env.user.id

        if isinstance(attachment, models.Model) and attachment._name == 'ir.attachment':
            att = attachment
            file_name = att.name
            file_data = att.datas
        else:
            file_name, file_data = attachment
            # Dùng sudo() để tạo tệp hệ thống mới cho hợp đồng
            att = self.env['ir.attachment'].sudo().create({
                'name': file_name,
                'datas': file_data,
                'res_model': self._name,
                'res_id': self.id,
            })

        if att.res_model != self._name or att.res_id != self.id:
            att.write({
                'res_model': self._name,
                'res_id': self.id,
            })

        old_file_names = self.th_company_attachment_ids.mapped('name')
        if document_type in ('company_signed', 'company_raw'):
            old_same_name_atts = self.th_company_attachment_ids.filtered(lambda a: a.name == file_name)
            commands = [Command.link(att.id)]
            for old_a in old_same_name_atts:
                if old_a.id != att.id:
                    commands.append(Command.unlink(old_a.id))
            self.write({'th_company_attachment_ids': commands})

            same_name_docs = self.th_document_ids.filtered(
                lambda d: d.name == file_name or d.th_file_name == file_name
            )
            if same_name_docs:
                target_doc = same_name_docs.sorted(
                    key=lambda d: (d.th_upload_date or fields.Datetime.now(), d.id),
                    reverse=True
                )[0]
                old_att = target_doc.th_attachment_id
                # Dùng sudo() để cập nhật bản ghi tài liệu hợp đồng
                target_doc.sudo().write({
                    'name': file_name,
                    'th_document_type': document_type,
                    'th_file': file_data,
                    'th_file_name': file_name,
                    'th_attachment_id': att.id,
                    'th_uploaded_by': 'company',
                    'th_upload_date': fields.Datetime.now(),
                    'th_user_id': current_user,
                    'th_notes': notes or _('Thay thế tệp hợp đồng'),
                })
                if old_att and old_att.id != att.id:
                    other_using_old = self.th_document_ids.filtered(
                        lambda d: d.id != target_doc.id and d.th_attachment_id.id == old_att.id
                    )
                    if not other_using_old:
                        # Dùng sudo() để xóa tệp đính kèm cũ không còn sử dụng
                        old_att.sudo().unlink()
            else:
                type_docs = self.th_document_ids.filtered(lambda d: d.th_document_type == document_type)
                if len(type_docs) == 1:
                    # Dùng sudo() để cập nhật bản ghi tài liệu duy nhất của phân loại này
                    type_docs[0].sudo().write({
                        'name': file_name,
                        'th_document_type': document_type,
                        'th_file': file_data,
                        'th_file_name': file_name,
                        'th_attachment_id': att.id,
                        'th_uploaded_by': 'company',
                        'th_upload_date': fields.Datetime.now(),
                        'th_user_id': current_user,
                        'th_notes': notes or _('Thay thế tệp hợp đồng'),
                    })
                else:
                    # Dùng sudo() để tạo mới tài liệu bổ sung nếu không tìm thấy bản ghi cũ phù hợp
                    DocModel.sudo().create({
                        'name': file_name,
                        'th_contract_id': self.id,
                        'th_document_type': document_type,
                        'th_file': file_data,
                        'th_file_name': file_name,
                        'th_attachment_id': att.id,
                        'th_uploaded_by': 'company',
                        'th_upload_date': fields.Datetime.now(),
                        'th_user_id': current_user,
                        'th_notes': notes or _('Thay thế tệp hợp đồng'),
                    })

            self.message_post(
                body=_('Đã thay thế tệp hợp đồng công ty cũ [%s] bằng tệp mới [%s].') % (
                    ', '.join(old_file_names) if old_file_names else _('Chưa có'), file_name
                )
            )
        else:
            return self.th_attach_document_file(att, document_type=document_type, notes=notes, user_id=user_id)

