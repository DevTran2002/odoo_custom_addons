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
    @api.model
    def _default_th_department_id(self):
        """Tự động điền phòng ban mặc định nếu người dùng hiện tại chỉ thuộc đúng một phòng ban."""
        Dept = self.env['th.collaborator.department']
        depts = Dept.search(Dept._th_get_user_department_domain(self.env.user.id))
        return depts.id if len(depts) == 1 else False

    user_id = fields.Many2one(
        'res.users', string='Người phụ trách', tracking=True,
        default=lambda self: self.env.user)
    th_department_id = fields.Many2one(
        'th.collaborator.department', string='Phòng ban', tracking=True,
        default=_default_th_department_id)
    th_allowed_department_ids = fields.Many2many(
        'th.collaborator.department',
        compute='_compute_th_allowed_department_ids',
        string='Phòng ban hợp lệ theo người phụ trách')
    th_allowed_user_ids = fields.Many2many(
        'res.users',
        compute='_compute_th_allowed_user_ids',
        string='Người phụ trách hợp lệ theo phòng ban')
    th_contract_type_ids = fields.Many2many(
        'th.collaborator.contract.type',
        'th_collab_applied_ctype_rel',
        'th_profile_id',
        'th_contract_type_id',
        string='Loại hợp đồng áp dụng',
        tracking=True)
    th_profile_level = fields.Selection([
        ('L0', 'L0'),
        ('L1', 'L1'),
        ('L2', 'L2'),
        ('L3', 'L3'),
        ('L4', 'L4'),
    ], string='Cấp độ hồ sơ', default='L0', tracking=True, index=True)

    th_education_level = fields.Selection([
        ('intermediate', 'Trung cấp'),
        ('college', 'Cao đẳng'),
        ('university', 'Đại học'),
        ('master', 'Thạc sĩ'),
        ('doctor', 'Tiến sĩ'),
        ('other', 'Khác'),
    ], string='Bằng cấp', tracking=True,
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

    @api.depends('user_id')
    def _compute_th_allowed_department_ids(self):
        """Tính danh sách phòng ban hợp lệ theo người phụ trách đã chọn."""
        Dept = self.env['th.collaborator.department']
        all_depts = Dept.search([])
        for rec in self:
            if rec.user_id:
                rec.th_allowed_department_ids = Dept.search(
                    Dept._th_get_user_department_domain(rec.user_id.id)
                )
            else:
                rec.th_allowed_department_ids = all_depts

    @api.depends(
        'th_department_id',
        'th_department_id.th_member_ids',
        'th_department_id.th_manager_ids',
        'th_department_id.th_approver_l1_id',
    )
    def _compute_th_allowed_user_ids(self):
        """Tính danh sách nhân sự hợp lệ theo phòng ban đã chọn."""
        all_internal_users = self.env['res.users'].search([('share', '=', False)])
        for rec in self:
            if rec.th_department_id:
                rec.th_allowed_user_ids = rec.th_department_id._th_get_all_staff_users()
            else:
                rec.th_allowed_user_ids = all_internal_users

    @api.onchange('user_id')
    def _onchange_user_id_sync_department(self):
        """Tự động điền hoặc xóa phòng ban không khớp khi thay đổi người phụ trách."""
        if not self.user_id:
            return
        Dept = self.env['th.collaborator.department']
        depts = Dept.search(Dept._th_get_user_department_domain(self.user_id.id))
        if len(depts) == 1:
            self.th_department_id = depts
        elif self.th_department_id and self.th_department_id not in depts:
            self.th_department_id = False

    @api.onchange('th_department_id')
    def _onchange_department_id_sync_user(self):
        """Đồng bộ người phụ trách khi đổi phòng ban (chỉ áp dụng khi người dùng có quyền đổi người phụ trách)."""
        if not self.th_department_id:
            return
        members = self.th_department_id._th_get_all_staff_users()
        if self.user_id and self.user_id in members:
            return
        if self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser():
            self.user_id = members[0] if len(members) == 1 else False

    @api.constrains('user_id', 'th_department_id')
    def _check_user_department_membership(self):
        """Đảm bảo người phụ trách được chọn phải thuộc danh sách nhân sự, quản lý hoặc trưởng phòng của phòng ban."""
        for rec in self:
            if (
                rec.user_id
                and rec.th_department_id
                and rec.user_id not in rec.th_department_id._th_get_all_staff_users()
            ):
                raise ValidationError(
                    _('Người phụ trách "%s" không thuộc phòng ban "%s". Vui lòng kiểm tra lại cấu hình phòng ban.')
                    % (rec.user_id.name, rec.th_department_id.name)
                )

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
            if vals.get('user_id') and not vals.get('th_department_id'):
                Dept = self.env['th.collaborator.department']
                user_depts = Dept.search(Dept._th_get_user_department_domain(vals['user_id']))
                if len(user_depts) == 1:
                    vals['th_department_id'] = user_depts.id
            if not is_officer and vals.get('th_profile_level') and vals.get('th_profile_level') != 'L0':
                raise UserError(_('Nhân viên phòng ban không có quyền tự gán cấp độ hồ sơ khác L0.'))
        records = super().create(vals_list)
        if not self.env.context.get('th_skip_auto_level'):
            for rec in records:
                rec._th_evaluate_profile_level()
        return records

    def write(self, vals):
        """Cập nhật hồ sơ CTV, kiểm soát phạm vi Nhân viên phòng ban, xét tự động L0–L2 và đồng bộ sang hợp đồng chưa duyệt."""
        is_manager = self.env.user.has_group('th_collaborator.th_role_collaborator_manager') or self.env.is_superuser()
        is_officer = self.env.user.has_group('th_collaborator.th_role_collaborator_officer') or self.env.is_superuser()
        if not self.env.context.get('th_auto_level_update'):
            for rec in self:
                if rec.th_profile_level == 'L4':
                    raise UserError(_('Hồ sơ "%s" đang ở Level 4 (đã khóa). Vui lòng chuyển hồ sơ về Level 1 trước khi chỉnh sửa hoặc bổ sung loại hợp đồng.') % rec.name)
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

        if not self.env.context.get('th_skip_auto_level') and not self.env.context.get('th_auto_level_update'):
            self._th_evaluate_profile_level()

        return res

    def _th_get_missing_fields_by_level(self, level_code, contract_types=None):
        """Trả về danh sách nhãn các trường bắt buộc còn thiếu cho L1 (mặc định hệ thống) hoặc L2 (setup trên Loại HĐ)."""
        self.ensure_one()
        rec_su = self.sudo()
        missing = []

        if level_code == 'L1':
            required_l1 = [
                ('name', _('Họ và tên')),
                ('th_contract_type_ids', _('Loại hợp đồng áp dụng')),
                ('th_phone', _('Số điện thoại')),
                ('th_email', _('Email')),
                ('user_id', _('Người phụ trách hợp đồng')),
            ]
            for field_name, label in required_l1:
                if not rec_su[field_name]:
                    missing.append(label)
            return missing

        if level_code == 'L2':
            types = contract_types if contract_types is not None else self.th_contract_type_ids
            configured_fields = types.sudo().mapped('th_l2_required_field_ids') if types else self.env['ir.model.fields']
            seen_names = set()
            for ir_field in configured_fields:
                if ir_field.name in seen_names or ir_field.name not in self._fields:
                    continue
                seen_names.add(ir_field.name)
                if not rec_su[ir_field.name]:
                    missing.append(ir_field.field_description or ir_field.name)
            return missing

        return missing

    def _th_get_missing_required_up_to_level(self, max_level='L2', contract_types=None):
        """Gom toàn bộ trường còn thiếu của cấu hình L1–L2 để kiểm tra trước khi duyệt L3/L4 hoặc tạo hợp đồng."""
        self.ensure_one()
        level_order = ['L1', 'L2']
        limit_idx = level_order.index(max_level) if max_level in level_order else len(level_order) - 1
        missing = []
        for lvl in level_order[:limit_idx + 1]:
            for label in self._th_get_missing_fields_by_level(lvl, contract_types=contract_types):
                if label not in missing:
                    missing.append(label)
        return missing

    def _th_evaluate_profile_level(self):
        """Tự động cập nhật Level L0–L2 căn cứ vào trường bắt buộc L1/L2 của các loại hợp đồng áp dụng."""
        for rec in self:
            if rec.th_profile_level in ('L3', 'L4'):
                continue
            missing_l1 = rec._th_get_missing_fields_by_level('L1')
            missing_l2 = rec._th_get_missing_fields_by_level('L2')
            if missing_l1:
                target_level = 'L0'
            elif missing_l2:
                target_level = 'L1'
            else:
                target_level = 'L2'

            if rec.th_profile_level != target_level:
                rec.with_context(th_auto_level_update=True, th_skip_auto_level=True).sudo().write({
                    'th_profile_level': target_level,
                })

    def action_confirm_level_l3(self):
        """Nhân viên hợp đồng / Quản lý kiểm tra điều kiện L1–L3 theo loại hợp đồng để chuyển hồ sơ lên Level 3."""
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền xác nhận Level 3.'))
        self.check_access_rights('write')
        self.check_access_rule('write')
        for rec in self:
            if rec.th_profile_level != 'L2':
                raise UserError(_('Chỉ có thể xác nhận Level 3 khi hồ sơ "%s" đang ở Level 2.') % rec.name)
            missing = rec._th_get_missing_required_up_to_level('L3')
            if missing:
                raise UserError(_('Hồ sơ "%s" chưa đủ điều kiện lên Level 3. Còn thiếu:\n- %s') % (
                    rec.name, '\n- '.join(missing)
                ))
            rec.with_context(th_auto_level_update=True, th_skip_auto_level=True).sudo().write({
                'th_profile_level': 'L3',
            })
            rec.message_post(body=_('Hồ sơ đã được <b>%s</b> xác nhận chuyển lên <b>Level 3</b>.') % escape(self.env.user.name or ''))

    def action_approve_level_l4(self):
        """Quản lý chuyên môn phê duyệt hồ sơ đủ điều kiện ký hợp đồng (Level 4) và khóa chỉnh sửa."""
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')):
            raise AccessError(_('Chỉ Quản lý hợp đồng hoặc Quản trị viên mới có quyền phê duyệt Level 4.'))
        self.check_access_rights('write')
        self.check_access_rule('write')
        for rec in self:
            if rec.th_profile_level != 'L3':
                raise UserError(_('Chỉ có thể phê duyệt Level 4 khi hồ sơ "%s" đang ở Level 3.') % rec.name)
            missing = rec._th_get_missing_required_up_to_level('L4')
            if missing:
                raise UserError(_('Hồ sơ "%s" chưa đủ điều kiện lên Level 4. Còn thiếu:\n- %s') % (
                    rec.name, '\n- '.join(missing)
                ))
            rec.with_context(th_auto_level_update=True, th_skip_auto_level=True).sudo().write({
                'th_profile_level': 'L4',
            })
            rec.message_post(body=_('Hồ sơ đã được <b>%s</b> phê duyệt lên <b>Level 4</b> (Đủ điều kiện ký hợp đồng).') % escape(self.env.user.name or ''))

    def action_open_level_reject_wizard(self):
        """Mở popup nhập lý do từ chối / đưa hồ sơ về Level 1 theo đúng thẩm quyền từng cấp."""
        self.ensure_one()
        if self.th_profile_level == 'L4':
            if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')):
                raise AccessError(_('Chỉ Quản lý mới có quyền mở khóa chỉnh sửa hồ sơ đã phê duyệt Level 4.'))
        elif not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền chuyển hồ sơ về Level 1.'))
        if self.th_profile_level not in ('L2', 'L3', 'L4'):
            raise UserError(_('Chỉ có thể chuyển về Level 1 khi hồ sơ đang ở Level 2, Level 3 hoặc Level 4.'))
        return {
            'name': _('Chuyển hồ sơ về Level 1'),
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
