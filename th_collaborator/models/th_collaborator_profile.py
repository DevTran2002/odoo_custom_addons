# -*- coding: utf-8 -*-
import os
import re
from markupsafe import escape

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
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
    th_partner_type_id = fields.Many2one(
        'th.collaborator.partner.type', string='Loại cá nhân hợp tác',
        default=lambda self: self.env['th.collaborator.partner.type'].search([], limit=1),
        tracking=True)
    th_profile_level = fields.Selection([
        ('L0', 'L0'),
        ('L1', 'L1'),
        ('L2', 'L2'),
        ('L3', 'L3'),
        ('L4', 'L4'),
    ], string='Cấp độ hồ sơ', default='L0', tracking=True, index=True)
    th_level_reject_reason = fields.Text(string='Lý do từ chối hồ sơ', tracking=True, copy=False)

    th_education_level = fields.Selection([
        ('intermediate', 'Trung cấp'),
        ('college', 'Cao đẳng'),
        ('university', 'Đại học'),
        ('master', 'Thạc sĩ'),
        ('doctor', 'Tiến sĩ'),
        ('other', 'Khác'),
    ], string='Bằng cấp', tracking=True, groups='th_collaborator.th_access_collaborator_user')
    th_education_note = fields.Char(
        string='Chi tiết bằng cấp / Chuyên ngành', tracking=True,
        groups='th_collaborator.th_access_collaborator_user')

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

    th_cv_attachment_ids = fields.Many2many(
        'ir.attachment', 'th_collaborator_profile_cv_attachment_rel',
        'th_profile_id', 'th_attachment_id',
        string='Sơ yếu lý lịch',
        groups='th_collaborator.th_access_collaborator_user')
    th_degree_attachment_ids = fields.Many2many(
        'ir.attachment', 'th_collaborator_profile_degree_attachment_rel',
        'th_profile_id', 'th_attachment_id',
        string='Bằng cấp/Chứng chỉ chuyên môn',
        groups='th_collaborator.th_access_collaborator_user')
    th_pedagogy_attachment_ids = fields.Many2many(
        'ir.attachment', 'th_collaborator_profile_pedagogy_attachment_rel',
        'th_profile_id', 'th_attachment_id',
        string='Chứng chỉ nghiệp vụ sư phạm',
        groups='th_collaborator.th_access_collaborator_user')
    th_other_degree_attachment_ids = fields.Many2many(
        'ir.attachment', 'th_collaborator_profile_other_degree_attachment_rel',
        'th_profile_id', 'th_attachment_id',
        string='Bằng cấp khác (nếu có)',
        groups='th_collaborator.th_access_collaborator_user')

    th_level_history_ids = fields.One2many(
        'th.collaborator.level.history', 'th_collaborator_id',
        string='Lịch sử thay đổi Level', readonly=True)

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

    def action_open_add_to_batch_wizard(self):
        """Mở wizard thêm các CTV đạt Level 4 đã chọn trên danh sách vào Đợt ký hợp đồng."""
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền thêm CTV vào đợt hợp đồng.'))
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một Cộng tác viên trên danh sách.'))
        eligible = self.filtered(lambda p: p.th_profile_level == 'L4')
        if not eligible:
            raise UserError(_('Không có Cộng tác viên nào đạt Level 4 trong các bản ghi đã chọn.'))
        return {
            'name': _('Thêm CTV vào đợt hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.add.to.batch.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_collaborator_ids': [(6, 0, eligible.ids)],
            },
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
        """Khởi tạo hồ sơ CTV, kiểm soát quyền tạo và tự động xét Level L0–L2."""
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
        records = super().create(vals_list)
        if not self.env.context.get('th_skip_auto_level'):
            for rec in records:
                rec._th_record_level_history(False, rec.th_profile_level, action_type='auto', note=_('Khởi tạo hồ sơ'))
                rec._th_evaluate_profile_level()
        return records

    def write(self, vals):
        """Cập nhật hồ sơ CTV, kiểm soát phạm vi Nhân viên phòng ban, xét tự động L0–L2 và đồng bộ sang hợp đồng chưa duyệt."""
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
        old_levels = {rec.id: rec.th_profile_level for rec in self} if 'th_profile_level' in vals else {}
        res = super().write(vals)

        if 'th_profile_level' in vals and not self.env.context.get('th_auto_level_update'):
            for rec in self:
                old_lvl = old_levels.get(rec.id)
                if old_lvl and old_lvl != rec.th_profile_level:
                    rec._th_record_level_history(
                        old_lvl, rec.th_profile_level,
                        action_type='manual',
                        note=_('Điều chỉnh thủ công trên giao diện'),
                    )

        if not self.env.context.get('th_skip_auto_level') and not self.env.context.get('th_auto_level_update'):
            self._th_evaluate_profile_level()

        return res

    def _th_record_level_history(self, from_level, to_level, action_type='auto', note=False):
        """Ghi nhận một dòng lịch sử thay đổi Level bằng quyền hệ thống sau khi đã kiểm tra nghiệp vụ."""
        self.ensure_one()
        self.env['th.collaborator.level.history'].sudo().create({
            'th_collaborator_id': self.id,
            'th_from_level': from_level or False,
            'th_to_level': to_level,
            'th_user_id': self.env.user.id,
            'th_change_date': fields.Datetime.now(),
            'th_action_type': action_type,
            'th_note': note or False,
        })

    def _th_get_missing_profile_info_fields(self):
        """Trả về danh sách nhãn các trường thông tin cá nhân bắt buộc còn thiếu để đạt Level 1."""
        self.ensure_one()
        required_fields = [
            ('name', _('Họ và tên')),
            ('th_program', _('Chương trình')),
            ('th_phone', _('Số điện thoại')),
            ('th_email', _('Email')),
            ('th_birthday', _('Ngày sinh')),
            ('th_education_level', _('Bằng cấp')),
            ('th_identification_id', _('Số CCCD')),
            ('th_id_issue_date', _('Ngày cấp CCCD')),
            ('th_id_issue_place', _('Nơi cấp CCCD')),
            ('th_permanent_address', _('Địa chỉ thường trú')),
            ('th_tax_code', _('Mã số thuế')),
            ('th_bank_account_number', _('Số tài khoản ngân hàng')),
            ('th_bank_name', _('Tại ngân hàng')),
        ]
        missing = []
        for field_name, label in required_fields:
            if not self.sudo()[field_name]:
                missing.append(label)
        return missing

    def _th_get_missing_profile_documents(self):
        """Trả về danh sách nhãn các hồ sơ đính kèm bắt buộc còn thiếu theo Loại cá nhân hợp tác để đạt Level 2."""
        self.ensure_one()
        partner_type = self.th_partner_type_id
        req_cccd = partner_type.th_require_cccd_images if partner_type else True
        req_cv = partner_type.th_require_cv if partner_type else True
        req_degree = partner_type.th_require_degree_doc if partner_type else True
        req_pedagogy = partner_type.th_require_pedagogy_cert if partner_type else False
        req_other = partner_type.th_require_other_degree_doc if partner_type else False

        rec_su = self.sudo()
        missing = []
        if req_cccd and (not rec_su.th_id_front_image or not rec_su.th_id_back_image):
            missing.append(_('Ảnh CCCD mặt trước & mặt sau'))
        if req_cv and not rec_su.th_cv_attachment_ids:
            missing.append(_('Sơ yếu lý lịch'))
        if req_degree and not rec_su.th_degree_attachment_ids:
            missing.append(_('Bằng cấp/Chứng chỉ chuyên môn'))
        if req_pedagogy and not rec_su.th_pedagogy_attachment_ids:
            missing.append(_('Chứng chỉ nghiệp vụ sư phạm'))
        if req_other and not rec_su.th_other_degree_attachment_ids:
            missing.append(_('Bằng cấp khác'))
        return missing

    def _th_evaluate_profile_level(self):
        """Tự động cập nhật Level L0–L2 căn cứ vào mức độ hoàn thiện thông tin và danh mục hồ sơ."""
        for rec in self:
            if rec.th_profile_level in ('L3', 'L4'):
                continue
            missing_info = rec._th_get_missing_profile_info_fields()
            missing_docs = rec._th_get_missing_profile_documents()
            if missing_info:
                target_level = 'L0'
                reason = _('Thiếu thông tin bắt buộc: %s') % ', '.join(missing_info)
            elif missing_docs:
                target_level = 'L1'
                reason = _('Đủ thông tin cá nhân, còn thiếu hồ sơ: %s') % ', '.join(missing_docs)
            else:
                target_level = 'L2'
                reason = _('Đã đủ thông tin bắt buộc và danh mục hồ sơ theo loại đối tượng')

            if rec.th_profile_level != target_level:
                old_level = rec.th_profile_level
                rec.with_context(th_auto_level_update=True, th_skip_auto_level=True).sudo().write({
                    'th_profile_level': target_level,
                    'th_level_reject_reason': False if target_level == 'L2' else rec.th_level_reject_reason,
                })
                rec._th_record_level_history(old_level, target_level, action_type='auto', note=reason)

    def action_confirm_level_l3(self):
        """Nhân viên hợp đồng / Kế toán kiểm tra xác nhận điều kiện chuyên môn để chuyển hồ sơ lên Level 3."""
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền xác nhận Level 3.'))
        self.check_access_rights('write')
        self.check_access_rule('write')
        for rec in self:
            if rec.th_profile_level != 'L2':
                raise UserError(_('Chỉ có thể xác nhận Level 3 khi hồ sơ "%s" đang ở Level 2.') % rec.name)
            missing_info = rec._th_get_missing_profile_info_fields()
            missing_docs = rec._th_get_missing_profile_documents()
            if missing_info or missing_docs:
                details = missing_info + missing_docs
                raise UserError(_('Hồ sơ "%s" chưa đủ điều kiện lên Level 3. Còn thiếu:\n- %s') % (
                    rec.name, '\n- '.join(details)
                ))
            rec.with_context(th_auto_level_update=True, th_skip_auto_level=True).sudo().write({
                'th_profile_level': 'L3',
                'th_level_reject_reason': False,
            })
            rec._th_record_level_history('L2', 'L3', action_type='approve', note=_('Xác nhận đủ điều kiện chuyên môn'))
            rec.message_post(body=_('Hồ sơ đã được <b>%s</b> xác nhận chuyển lên <b>Level 3</b>.') % escape(self.env.user.name or ''))

    def action_approve_level_l4(self):
        """Quản lý chuyên môn phê duyệt hồ sơ đủ điều kiện ký hợp đồng (Level 4)."""
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')):
            raise AccessError(_('Chỉ Quản lý hợp đồng hoặc Quản trị viên mới có quyền phê duyệt Level 4.'))
        self.check_access_rights('write')
        self.check_access_rule('write')
        for rec in self:
            if rec.th_profile_level != 'L3':
                raise UserError(_('Chỉ có thể phê duyệt Level 4 khi hồ sơ "%s" đang ở Level 3.') % rec.name)
            rec.with_context(th_auto_level_update=True, th_skip_auto_level=True).sudo().write({
                'th_profile_level': 'L4',
                'th_level_reject_reason': False,
            })
            rec._th_record_level_history('L3', 'L4', action_type='approve', note=_('Phê duyệt đủ điều kiện ký hợp đồng'))
            rec.message_post(body=_('Hồ sơ đã được <b>%s</b> phê duyệt lên <b>Level 4</b> (Đủ điều kiện ký hợp đồng).') % escape(self.env.user.name or ''))

    def action_open_level_reject_wizard(self):
        """Mở popup nhập lý do từ chối hồ sơ ở bước kiểm tra Level 2 / Level 3."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền từ chối hồ sơ.'))
        if self.th_profile_level not in ('L2', 'L3'):
            raise UserError(_('Chỉ có thể từ chối hồ sơ đang ở Level 2 hoặc Level 3.'))
        return {
            'name': _('Từ chối hồ sơ cá nhân hợp tác'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.profile.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_th_collaborator_id': self.id},
        }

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
