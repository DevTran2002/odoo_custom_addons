# -*- coding: utf-8 -*-
import logging
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import email_normalize
from odoo.tools.mimetypes import guess_mimetype

_logger = logging.getLogger(__name__)

TH_CONTRACT_ALLOWED_EXTENSIONS = ('.pdf', '.jpg', '.jpeg', '.png')


class ThCollaboratorProfile(models.Model):
    """Quản lý hồ sơ định danh và liên hệ của Cộng tác viên (CTV)."""
    _name = 'th.collaborator.profile'
    _description = 'Cộng tác viên'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'th_sequence, id desc'

    th_sequence = fields.Integer(
        string='Số thứ tự CTV', default=0, tracking=True, copy=False)
    name = fields.Char(string='Họ và tên', required=True, tracking=True)
    th_program = fields.Char(string='Chương trình', tracking=True)
    th_birthday = fields.Date(string='Ngày sinh', tracking=True)
    th_email = fields.Char(string='Email', required=True, tracking=True)
    th_email_cc = fields.Char(string='Email CC', tracking=True)
    th_phone = fields.Char(string='Số điện thoại', required=True, tracking=True)
    th_phone_normalized = fields.Char(
        string='SĐT chuẩn hoá', compute='th_compute_phone_normalized', store=True, index=True)
    user_id = fields.Many2one(
        'res.users', string='Người phụ trách', tracking=True,
        default=lambda self: self.env.user)
    th_department_id = fields.Many2one(
        'hr.department', string='Phòng ban', tracking=True)
    th_profile_level = fields.Selection([
        ('L0', 'L0'),
        ('L1', 'L1'),
        ('L2', 'L2'),
        ('L3', 'L3'),
        ('L4', 'L4'),
    ], string='Cấp độ hồ sơ', default='L0', tracking=True, index=True)
    th_is_qualified_for_contract = fields.Boolean(
        string='Đủ điều kiện ký HĐ',
        compute='_compute_qualified_for_contract',
        store=True,
        index=True
    )

    th_identification_id = fields.Char(string='Số CCCD', index=True, tracking=True)
    th_id_issue_date = fields.Date(string='Ngày cấp CCCD', tracking=True)
    th_id_issue_place = fields.Char(string='Nơi cấp CCCD', tracking=True)
    th_permanent_address = fields.Char(
        string='Địa chỉ thường trú', tracking=True,
        help='Lấy theo thông tin trên VNeID hoặc eTax mobile')
    th_tax_code = fields.Char(string='Mã số thuế', tracking=True)

    th_bank_account_number = fields.Char(string='Số tài khoản ngân hàng', tracking=True)
    th_bank_name = fields.Char(string='Tại ngân hàng', tracking=True)
    th_bank_branch = fields.Char(string='Chi nhánh ngân hàng', tracking=True)

    th_id_front_image = fields.Binary(
        string='Ảnh mặt trước CCCD', attachment=True)
    th_id_back_image = fields.Binary(
        string='Ảnh mặt sau CCCD', attachment=True)
    th_portrait_image = fields.Binary(
        string='Ảnh chân dung 3x4 (ảnh chụp trong vòng 6 tháng)', attachment=True)

    th_contract_ids = fields.One2many(
        'th.collaborator.contract', 'th_collaborator_id', string='Danh sách hợp đồng')
    th_completed_contract_ids = fields.One2many(
        'th.collaborator.contract', 'th_collaborator_id', string='Hợp đồng đã hoàn tất',
        domain=[('state', '=', 'close')])
    th_contract_count = fields.Integer(
        string='Số lượng hợp đồng', compute='_compute_contract_counts')

    th_mail_sent_count = fields.Integer(string='Đã gửi', compute='_compute_mail_statistics')
    th_mail_delivered_count = fields.Integer(string='Đã nhận (SL)', compute='_compute_mail_statistics')
    th_mail_failed_count = fields.Integer(string='Lỗi (SL)', compute='_compute_mail_statistics')
    th_mail_delivered_ratio = fields.Integer(string='Đã nhận', compute='_compute_mail_statistics')
    th_mail_failed_ratio = fields.Integer(string='Lỗi', compute='_compute_mail_statistics')

    _sql_constraints = [
        ('th_phone_normalized_uniq', 'unique(th_phone_normalized)',
         'Số điện thoại đã tồn tại ở một CTV khác.'),
    ]

    @api.depends('th_contract_ids')
    def _compute_contract_counts(self):
        """Đếm tổng số lượng hợp đồng của CTV."""
        for rec in self:
            rec.th_contract_count = len(rec.th_contract_ids)

    @api.depends('th_profile_level')
    def _compute_qualified_for_contract(self):
        """Đánh dấu CTV đã đạt cấp độ L4 sẵn sàng ký kết hợp đồng."""
        for rec in self:
            rec.th_is_qualified_for_contract = (rec.th_profile_level == 'L4')

    def action_create_contract_from_template(self):
        """Mở giao diện tạo phiếu soạn hợp đồng từ mẫu cho CTV đạt cấp độ L4."""
        self.ensure_one()
        if self.th_profile_level != 'L4':
            raise UserError(_('Chỉ cho phép tạo hợp đồng từ mẫu khi CTV đạt cấp độ L4.'))
        return {
            'name': _('Soạn hợp đồng CTV'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.draft',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_th_collaborator_id': self.id,
                'default_th_department_id': self.th_department_id.id if self.th_department_id else False,
            }
        }

    @api.model
    def _normalize_phone(self, phone):
        """Chuẩn hoá số điện thoại về dạng 0xxxxxxxxx để định danh."""
        digits = re.sub(r'\D', '', phone or '')
        if digits.startswith('84') and len(digits) >= 11:
            digits = '0' + digits[2:]
        return digits

    @api.model
    def _is_allowed_contract_file(self, file_name, content=None, mimetype=None):
        """Kiểm tra định dạng file hợp đồng chỉ chấp nhận PDF hoặc ảnh."""
        if not (file_name or '').lower().endswith(TH_CONTRACT_ALLOWED_EXTENSIONS):
            return False
        if content is not None:
            mimetype = guess_mimetype(content)
        return bool(mimetype) and (mimetype == 'application/pdf' or mimetype.startswith('image/'))

    @api.depends('th_phone')
    def th_compute_phone_normalized(self):
        """Tính số điện thoại chuẩn hoá từ dữ liệu người dùng nhập."""
        for rec in self:
            rec.th_phone_normalized = self._normalize_phone(rec.th_phone) or False

    @api.constrains('th_email')
    def th_check_email(self):
        """Kiểm tra tính hợp lệ của địa chỉ email CTV."""
        for rec in self:
            if rec.th_email and not email_normalize(rec.th_email):
                raise ValidationError(_('Email "%s" không hợp lệ.') % rec.th_email)

    @api.constrains('th_phone')
    def th_check_phone(self):
        """Kiểm tra độ dài tối thiểu của số điện thoại CTV."""
        for rec in self:
            if rec.th_phone and len(rec.th_phone_normalized or '') < 9:
                raise ValidationError(_('Số điện thoại "%s" không hợp lệ.') % rec.th_phone)

    @api.model_create_multi
    def create(self, vals_list):
        """Khởi tạo hồ sơ CTV, đảm bảo chỉ Quản lý mới được chỉ định người phụ trách khác."""
        is_manager = self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser() or self.env.su
        if not is_manager:
            current_user_id = self.env.user.id
            for vals in vals_list:
                # Nếu không phải Quản lý và chỉ định người phụ trách khác tài khoản hiện tại
                if 'user_id' in vals and vals.get('user_id') and vals.get('user_id') != current_user_id:
                    raise UserError(_('Chỉ người dùng có quyền Quản lý mới được phép phân công Người phụ trách CTV cho nhân sự khác.'))
                # Đảm bảo mặc định người phụ trách là tài khoản hiện tại nếu chưa được gán
                if not vals.get('user_id'):
                    vals['user_id'] = current_user_id
        return super().create(vals_list)

    def write(self, vals):
        """Cập nhật hồ sơ CTV, chỉ cho phép Quản lý thay đổi Người phụ trách và đồng bộ thông tin sang hợp đồng chưa duyệt."""
        if 'user_id' in vals:
            is_manager = self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser() or self.env.su
            if not is_manager:
                for rec in self:
                    new_user_id = vals.get('user_id')
                    if new_user_id != rec.user_id.id:
                        raise UserError(_('Chỉ người dùng có quyền Quản lý mới được phép thay đổi Người phụ trách CTV.'))
        res = super().write(vals)

        # Đồng bộ thông tin liên hệ (SĐT, Email, Email CC) sang các hợp đồng chưa được duyệt pháp chế
        contact_fields = {'th_phone', 'th_email', 'th_email_cc'}
        changed_contacts = contact_fields.intersection(vals.keys())
        if changed_contacts:
            for profile in self:
                # Chỉ cập nhật các hợp đồng đang ở trạng thái Dự thảo hoặc Chờ duyệt
                # Tuyệt đối không thay đổi trên các hợp đồng đã được Pháp chế phê duyệt (approved, sent, submitted, pending_sign, close, cancel...)
                unapproved_contracts = self.env['th.collaborator.contract'].search([
                    ('th_collaborator_id', '=', profile.id),
                    ('state', 'in', ('draft', 'legal_review')),
                ])
                if unapproved_contracts:
                    contract_vals = {}
                    if 'th_phone' in changed_contacts:
                        contract_vals['th_phone'] = profile.th_phone
                    if 'th_email' in changed_contacts:
                        contract_vals['th_email'] = profile.th_email
                    if 'th_email_cc' in changed_contacts:
                        contract_vals['th_email_cc'] = profile.th_email_cc
                    if contract_vals:
                        unapproved_contracts.write(contract_vals)
        return res

    def action_open_collaborator_contracts(self):
        """Mở danh sách hợp đồng thuộc CTV hiện tại."""
        self.ensure_one()
        return {
            'name': _('Hợp đồng của %s') % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract',
            'view_mode': 'tree,form',
            'domain': [('th_collaborator_id', '=', self.id)],
            'context': {
                'default_th_collaborator_id': self.id,
                'default_user_id': self.user_id.id if self.user_id else False,
            },
        }

    def _compute_mail_statistics(self):
        """Tính toán thống kê số lượng và tỷ lệ email đã gửi cho CTV này."""
        MailSent = self.env['th.collaborator.mail.sent']
        for profile in self:
            mails = MailSent.search([('th_collaborator_id', '=', profile.id)])
            sent_count = len(mails.filtered(lambda m: m.state in ('sent', 'outgoing', 'exception')))
            delivered_count = len(mails.filtered(lambda m: m.state == 'sent'))
            failed_count = len(mails.filtered(lambda m: m.state == 'exception'))

            profile.th_mail_sent_count = sent_count
            profile.th_mail_delivered_count = delivered_count
            profile.th_mail_failed_count = failed_count

            if sent_count > 0:
                profile.th_mail_delivered_ratio = int(100 * delivered_count / sent_count)
                profile.th_mail_failed_ratio = int(100 * failed_count / sent_count)
            else:
                profile.th_mail_delivered_ratio = 0
                profile.th_mail_failed_ratio = 0

    def th_action_view_sent_mails(self):
        """Mở danh sách toàn bộ email đã gửi cho CTV này."""
        self.ensure_one()
        return {
            'name': _('Email đã gửi - CTV %s') % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.mail.sent',
            'view_mode': 'tree,form',
            'domain': [('th_collaborator_id', '=', self.id)],
            'context': {'create': False, 'edit': False, 'delete': False},
        }

    def th_action_view_delivered_mails(self):
        """Mở danh sách email đã gửi thành công (sent) cho CTV này."""
        self.ensure_one()
        return {
            'name': _('Email đã nhận - CTV %s') % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.mail.sent',
            'view_mode': 'tree,form',
            'domain': [('th_collaborator_id', '=', self.id), ('state', '=', 'sent')],
            'context': {'create': False, 'edit': False, 'delete': False},
        }

    def th_action_view_failed_mails(self):
        """Mở danh sách email bị lỗi khi gửi cho CTV này."""
        self.ensure_one()
        return {
            'name': _('Email lỗi - CTV %s') % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.mail.sent',
            'view_mode': 'tree,form',
            'domain': [('th_collaborator_id', '=', self.id), ('state', '=', 'exception')],
            'context': {'create': False, 'edit': False, 'delete': False},
        }
