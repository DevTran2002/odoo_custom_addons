# -*- coding: utf-8 -*-
import os
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import email_normalize
from odoo.tools.mimetypes import guess_mimetype

TH_CONTRACT_ALLOWED_EXTENSIONS = ('.pdf', '.jpg', '.jpeg', '.png')
TH_CONTRACT_ALLOWED_MIME_BY_EXT = {
    '.pdf': {'application/pdf'},
    '.jpg': {'image/jpeg'},
    '.jpeg': {'image/jpeg'},
    '.png': {'image/png'},
}


class ThCollaboratorProfile(models.Model):
    """Quản lý hồ sơ định danh và liên hệ của Cộng tác viên (CTV)."""
    _name = 'th.collaborator.profile'
    _description = 'Cộng tác viên'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'th.collaborator.mail.stat.mixin']
    _order = 'th_sequence, id desc'
    _mail_stat_field = 'th_collaborator_id'

    th_sequence = fields.Integer(
        string='Số thứ tự CTV', default=0, tracking=True, copy=False)
    name = fields.Char(string='Họ và tên', required=True, tracking=True)
    th_program = fields.Char(string='Chương trình', tracking=True)
    th_birthday = fields.Date(string='Ngày sinh', tracking=True)
    th_email = fields.Char(string='Email', required=True, tracking=True)
    th_email_cc = fields.Char(string='Email CC', tracking=True)
    th_phone = fields.Char(string='Số điện thoại', required=True, tracking=True)
    th_phone_normalized = fields.Char(
        string='SĐT chuẩn hoá', compute='_th_compute_phone_normalized', store=True, index=True)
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

    th_identification_id = fields.Char(
        string='Số CCCD', index=True, tracking=True,
        groups='th_collaborator.th_access_collaborator_user')
    th_id_issue_date = fields.Date(
        string='Ngày cấp CCCD', tracking=True,
        groups='th_collaborator.th_access_collaborator_user')
    th_id_issue_place = fields.Char(
        string='Nơi cấp CCCD', tracking=True,
        groups='th_collaborator.th_access_collaborator_user')
    th_permanent_address = fields.Char(
        string='Địa chỉ thường trú', tracking=True,
        groups='th_collaborator.th_access_collaborator_user',
        help='Lấy theo thông tin trên VNeID hoặc eTax mobile')
    th_tax_code = fields.Char(
        string='Mã số thuế', tracking=True,
        groups='th_collaborator.th_access_collaborator_user')

    th_bank_account_number = fields.Char(
        string='Số tài khoản ngân hàng', tracking=True,
        groups='th_collaborator.th_access_collaborator_user')
    th_bank_name = fields.Char(
        string='Tại ngân hàng', tracking=True,
        groups='th_collaborator.th_access_collaborator_user')
    th_bank_branch = fields.Char(
        string='Chi nhánh ngân hàng', tracking=True,
        groups='th_collaborator.th_access_collaborator_user')

    th_id_front_image = fields.Binary(
        string='Ảnh mặt trước CCCD', attachment=True,
        groups='th_collaborator.th_access_collaborator_user')
    th_id_back_image = fields.Binary(
        string='Ảnh mặt sau CCCD', attachment=True,
        groups='th_collaborator.th_access_collaborator_user')
    th_portrait_image = fields.Binary(
        string='Ảnh chân dung 3x4 (ảnh chụp trong vòng 6 tháng)', attachment=True,
        groups='th_collaborator.th_access_collaborator_user')

    th_contract_ids = fields.One2many(
        'th.collaborator.contract', 'th_collaborator_id', string='Danh sách hợp đồng')
    th_draft_ids = fields.One2many(
        'th.collaborator.contract.draft', 'th_collaborator_id', string='Phiếu soạn hợp đồng')
    th_completed_contract_ids = fields.One2many(
        'th.collaborator.contract', 'th_collaborator_id', string='Hợp đồng đã hoàn tất',
        domain=[('state', '=', 'close')])
    th_contract_count = fields.Integer(
        string='Số lượng hợp đồng', compute='_compute_contract_counts')

    _sql_constraints = [
        ('th_phone_normalized_uniq', 'unique(th_phone_normalized)',
         'Số điện thoại đã tồn tại ở một CTV khác.'),
    ]

    @api.depends('th_contract_ids')
    def _compute_contract_counts(self):
        """Đếm tổng số lượng hợp đồng của CTV bằng truy vấn read_group."""
        for rec in self:
            rec.th_contract_count = 0
        ids = [r.id for r in self if r.id]
        if not ids:
            return
        groups = self.env['th.collaborator.contract'].read_group(
            [('th_collaborator_id', 'in', ids)],
            ['th_collaborator_id'],
            ['th_collaborator_id'],
        )
        count_map = {g['th_collaborator_id'][0]: g['th_collaborator_id_count'] for g in groups if g.get('th_collaborator_id')}
        for rec in self:
            rec.th_contract_count = count_map.get(rec.id, 0)

    def action_create_contract_from_template(self):
        """Mở wizard tạo và soạn hợp đồng từ mẫu cho CTV đạt cấp độ L4."""
        self.ensure_one()
        if self.th_profile_level != 'L4':
            raise UserError(_('Chỉ cho phép tạo hợp đồng từ mẫu khi CTV đạt cấp độ L4.'))
        return {
            'name': _('Tạo và soạn Hợp đồng CTV'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.create.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_collaborator_id': self.id,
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
        """Kiểm tra định dạng file hợp đồng khớp chặt chẽ giữa phần mở rộng và magic bytes PDF/JPG/PNG."""
        ext = os.path.splitext((file_name or '').strip().lower())[1]
        allowed_mimes = TH_CONTRACT_ALLOWED_MIME_BY_EXT.get(ext)
        if not allowed_mimes:
            return False
        if content is not None:
            if ext == '.pdf' and not content[:5].startswith(b'%PDF-'):
                return False
            mimetype = guess_mimetype(content)
        return bool(mimetype) and mimetype in allowed_mimes

    @api.depends('th_phone')
    def _th_compute_phone_normalized(self):
        """Tính số điện thoại chuẩn hoá từ dữ liệu người dùng nhập."""
        for rec in self:
            rec.th_phone_normalized = self._normalize_phone(rec.th_phone) or False

    @api.constrains('th_email')
    def _th_check_email(self):
        """Kiểm tra tính hợp lệ của địa chỉ email CTV."""
        for rec in self:
            if rec.th_email and not email_normalize(rec.th_email):
                raise ValidationError(_('Email "%s" không hợp lệ.') % rec.th_email)

    @api.constrains('th_phone')
    def _th_check_phone(self):
        """Kiểm tra độ dài tối thiểu của số điện thoại CTV."""
        for rec in self:
            if rec.th_phone and len(rec.th_phone_normalized or '') < 9:
                raise ValidationError(_('Số điện thoại "%s" không hợp lệ.') % rec.th_phone)

    @api.model_create_multi
    def create(self, vals_list):
        """Khởi tạo hồ sơ CTV, đảm bảo chỉ Quản lý mới được chỉ định người phụ trách khác và Nhân viên phòng ban không tự gán Level cao."""
        is_manager = self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser()
        is_officer = self.env.user.has_group('th_collaborator.th_role_collaborator_officer') or self.env.is_superuser()
        for vals in vals_list:
            if not is_manager:
                current_user_id = self.env.user.id
                if 'user_id' in vals and vals.get('user_id') and vals.get('user_id') != current_user_id:
                    raise UserError(_('Chỉ người dùng có quyền Quản lý mới được phép phân công Người phụ trách CTV cho nhân sự khác.'))
                if not vals.get('user_id'):
                    vals['user_id'] = current_user_id
            if not is_officer and vals.get('th_profile_level') and vals.get('th_profile_level') != 'L0':
                raise UserError(_('Nhân viên phòng ban không có quyền tự gán cấp độ hồ sơ khác L0.'))
        return super().create(vals_list)

    def write(self, vals):
        """Cập nhật hồ sơ CTV, kiểm soát phạm vi Nhân viên phòng ban và đồng bộ thông tin sang hợp đồng chưa duyệt."""
        is_manager = self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser()
        is_officer = self.env.user.has_group('th_collaborator.th_role_collaborator_officer') or self.env.is_superuser()
        if not is_officer:
            if 'th_profile_level' in vals and not self.env.context.get('th_auto_level_update'):
                raise UserError(_('Nhân viên phòng ban không có quyền tự thay đổi cấp độ hồ sơ CTV.'))
            for rec in self:
                if rec.th_profile_level not in ('L0', 'L1', 'L2'):
                    raise UserError(_('Hồ sơ "%s" đã qua bước kiểm tra (Level %s), Nhân viên phòng ban không thể chỉnh sửa.') % (rec.name, rec.th_profile_level))
        if 'user_id' in vals and not is_manager:
            for rec in self:
                if vals.get('user_id') != rec.user_id.id:
                    raise UserError(_('Chỉ người dùng có quyền Quản lý mới được phép thay đổi Người phụ trách CTV.'))
        res = super().write(vals)

        contact_fields = {'th_phone', 'th_email', 'th_email_cc'}
        changed_contacts = contact_fields.intersection(vals.keys())
        if changed_contacts and self.ids:
            unapproved_contracts = self.env['th.collaborator.contract'].search([
                ('th_collaborator_id', 'in', self.ids),
                ('state', '=', 'draft'),
            ])
            for contract in unapproved_contracts:
                profile = contract.th_collaborator_id
                contract_vals = {fname: profile[fname] for fname in changed_contacts}
                if contract_vals:
                    contract.write(contract_vals)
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
