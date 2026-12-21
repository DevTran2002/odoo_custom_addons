# -*- coding: utf-8 -*-
from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, UserError


class ThCollaboratorSigningBatchLine(models.Model):
    """Lưu danh sách CTV áp dụng kèm mẫu hợp đồng tương ứng trong Đợt ký."""
    _name = 'th.collaborator.signing.batch.line'
    _description = 'Chi tiết CTV trong đợt ký hợp đồng'
    _order = 'id'

    th_batch_id = fields.Many2one(
        'th.collaborator.signing.batch', string='Đợt ký hợp đồng',
        required=True, ondelete='cascade', index=True)
    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile', string='Cộng tác viên',
        required=True, domain=[('th_profile_level', '=', 'L4')], index=True)
    th_phone = fields.Char(related='th_collaborator_id.th_phone', string='SĐT', readonly=True)
    th_email = fields.Char(related='th_collaborator_id.th_email', string='Email', readonly=True)
    th_department_id = fields.Many2one(
        'th.collaborator.department', related='th_collaborator_id.th_department_id',
        string='Phòng ban', readonly=True)
    th_profile_level = fields.Selection(
        related='th_collaborator_id.th_profile_level', string='Cấp độ', readonly=True)
    th_contract_type_id = fields.Many2one(
        'th.collaborator.contract.type', string='Loại hợp đồng')
    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template', string='Mẫu hợp đồng áp dụng',
        domain="[('state', '=', 'approved'), ('th_contract_type_id', '=?', th_contract_type_id)]")
    th_contract_date = fields.Date(
        string='Ngày lập hợp đồng', default=fields.Date.context_today)
    date_start = fields.Date(
        string='Ngày bắt đầu', default=fields.Date.context_today)
    date_end = fields.Date(string='Ngày kết thúc')
    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft', string='Phiếu soạn đã tạo',
        readonly=True, copy=False)

    @api.onchange('th_contract_type_id')
    def _onchange_contract_type_id(self):
        """Tự động điền Mẫu hợp đồng nếu Loại hợp đồng chỉ có 1 mẫu đang áp dụng."""
        if not self.th_contract_type_id:
            return
        templates = self.env['th.collaborator.contract.template'].search([
            ('state', '=', 'approved'),
            ('th_contract_type_id', '=', self.th_contract_type_id.id),
        ])
        if len(templates) == 1:
            self.th_contract_template_id = templates[0]
        elif self.th_contract_template_id and self.th_contract_template_id.th_contract_type_id != self.th_contract_type_id:
            self.th_contract_template_id = False

    @api.onchange('th_contract_template_id')
    def _onchange_contract_template_id(self):
        """Tự động cập nhật Loại hợp đồng theo Mẫu hợp đồng đã chọn."""
        if self.th_contract_template_id and self.th_contract_template_id.th_contract_type_id:
            self.th_contract_type_id = self.th_contract_template_id.th_contract_type_id


class ThCollaboratorSigningBatch(models.Model):
    """Quản lý đợt ký hợp đồng cá nhân hợp tác theo dự án hoặc chương trình."""
    _name = 'th.collaborator.signing.batch'
    _description = 'Đợt ký hợp đồng CTV'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'th_batch_date desc, id desc'

    name = fields.Char(string='Tên đợt ký', required=True, tracking=True)
    th_code = fields.Char(
        string='Mã đợt ký', required=True, copy=False, index=True,
        default=lambda self: _('Mới'), tracking=True)
    th_program = fields.Char(string='Dự án / Chương trình', tracking=True)
    th_batch_date = fields.Date(
        string='Ngày tạo đợt', required=True,
        default=fields.Date.context_today, tracking=True)
    th_completion_deadline = fields.Date(
        string='Hạn hoàn thiện hợp đồng', required=True,
        default=lambda self: fields.Date.end_of(fields.Date.context_today(self), 'month'),
        tracking=True)
    user_id = fields.Many2one(
        'res.users', string='Người tạo đợt ký',
        default=lambda self: self.env.user, required=True, tracking=True)
    th_note = fields.Text(string='Ghi chú')

    th_collaborator_line_ids = fields.One2many(
        'th.collaborator.signing.batch.line', 'th_batch_id',
        string='Danh sách CTV áp dụng')
    th_draft_ids = fields.One2many(
        'th.collaborator.contract.draft', 'th_signing_batch_id',
        string='Danh sách phiếu soạn hợp đồng')

    th_draft_count = fields.Integer(string='Tổng số HĐ', compute='_compute_batch_stats', store=True)
    th_pending_count = fields.Integer(string='Đang chờ duyệt', compute='_compute_batch_stats', store=True)
    th_approved_count = fields.Integer(string='Đã duyệt', compute='_compute_batch_stats', store=True)
    th_refused_count = fields.Integer(string='Bị từ chối', compute='_compute_batch_stats', store=True)
    th_done_count = fields.Integer(string='Đã tạo HĐ', compute='_compute_batch_stats', store=True)
    th_can_my_approve_count = fields.Integer(
        string='Số HĐ đến lượt tôi duyệt', compute='_compute_can_my_approve_count')
    th_pending_line_count = fields.Integer(
        string='Số CTV chờ tạo HĐ', compute='_compute_batch_action_counts')
    th_submittable_count = fields.Integer(
        string='Số phiếu chờ gửi duyệt', compute='_compute_batch_action_counts')

    state = fields.Selection([
        ('draft', 'Dự thảo'),
        ('in_progress', 'Đang xử lý'),
        ('done', 'Hoàn tất'),
    ], string='Trạng thái đợt', compute='_compute_batch_stats', store=True, tracking=True)

    _sql_constraints = [
        ('th_code_uniq', 'unique(th_code)', 'Mã đợt ký đã tồn tại trong hệ thống.'),
    ]

    @api.depends('th_draft_ids.state')
    def _compute_batch_stats(self):
        """Tổng hợp số lượng và trạng thái tổng thể của đợt ký từ các phiếu soạn thuộc đợt."""
        for rec in self:
            drafts = rec.th_draft_ids
            rec.th_draft_count = len(drafts)
            rec.th_pending_count = len(drafts.filtered(lambda d: d.state == 'pending'))
            rec.th_approved_count = len(drafts.filtered(lambda d: d.state in ('approved', 'company_signed')))
            rec.th_refused_count = len(drafts.filtered(lambda d: d.state == 'refused'))
            rec.th_done_count = len(drafts.filtered(lambda d: d.state == 'done'))
            if not drafts or all(d.state == 'draft' for d in drafts):
                rec.state = 'draft'
            elif all(d.state in ('done', 'cancel') for d in drafts):
                rec.state = 'done'
            else:
                rec.state = 'in_progress'

    @api.depends_context('uid')
    @api.depends('th_draft_ids.state', 'th_draft_ids.th_approver_ids.th_status', 'th_draft_ids.th_approver_ids.th_user_id')
    def _compute_can_my_approve_count(self):
        """Đếm số phiếu soạn trong đợt đang chờ chính người dùng hiện tại phê duyệt."""
        for rec in self:
            rec.th_can_my_approve_count = len(rec.th_draft_ids.filtered(
                lambda d: d.state == 'pending' and d.th_user_status == 'pending'
            ))

    @api.depends('th_collaborator_line_ids.th_draft_id', 'th_draft_ids.state')
    def _compute_batch_action_counts(self):
        """Đếm số dòng CTV chưa tạo phiếu soạn và số phiếu có thể gửi duyệt để điều khiển hiển thị nút."""
        for rec in self:
            rec.th_pending_line_count = len(rec.th_collaborator_line_ids.filtered(lambda l: not l.th_draft_id))
            rec.th_submittable_count = len(rec.th_draft_ids.filtered(lambda d: d.state in ('draft', 'refused')))

    @api.model_create_multi
    def create(self, vals_list):
        """Tự động sinh mã đợt ký theo sequence khi tạo mới."""
        for vals in vals_list:
            if not vals.get('th_code') or vals.get('th_code') == _('Mới'):
                vals['th_code'] = self.env['ir.sequence'].next_by_code('th.collaborator.signing.batch.code') or 'DK-AUTO'
        return super().create(vals_list)

    def write(self, vals):
        """Đồng bộ Hạn hoàn thiện hợp đồng xuống các phiếu soạn chưa duyệt khi cập nhật trên đợt ký."""
        res = super().write(vals)
        if 'th_completion_deadline' in vals:
            for rec in self:
                editable_drafts = rec.th_draft_ids.filtered(lambda d: d.state in ('draft', 'refused'))
                if editable_drafts:
                    editable_drafts.write({'th_completion_deadline': rec.th_completion_deadline})
        return res

    def unlink(self):
        """Chặn xóa đợt ký khi vẫn còn hợp đồng/phiếu soạn thuộc đợt."""
        for rec in self:
            if rec.th_draft_ids:
                raise UserError(_(
                    'Không thể xóa đợt ký "%s" vì vẫn còn %s hợp đồng thuộc đợt.'
                ) % (rec.name, len(rec.th_draft_ids)))
        return super().unlink()

    def action_open_add_collaborator_wizard(self):
        """Mở popup Thêm CTV vào đợt hợp đồng với danh sách trống để người dùng chủ động tích chọn."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền thêm CTV vào đợt hợp đồng.'))
        return {
            'name': _('Thêm CTV vào đợt hợp đồng - %s') % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.add.to.batch.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_signing_batch_id': self.id,
            },
        }

    def action_add_drafts_wizard(self):
        """Tạo hàng loạt phiếu soạn hợp đồng từ Danh sách CTV áp dụng (mỗi dòng theo đúng mẫu đã gán)."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền tạo hợp đồng trong đợt ký.'))

        pending_lines = self.th_collaborator_line_ids.filtered(lambda l: not l.th_draft_id)
        if not pending_lines:
            return {
                'name': _('Thêm hợp đồng vào đợt ký - %s') % self.name,
                'type': 'ir.actions.act_window',
                'res_model': 'th.collaborator.contract.template.batch.wizard',
                'view_mode': 'form',
                'target': 'new',
                'context': {
                    'default_th_source_model': 'profile',
                    'default_th_signing_batch_id': self.id,
                },
            }

        is_manager = self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')
        created_count = 0
        skipped = []
        DraftModel = self.env['th.collaborator.contract.draft']
        for line in pending_lines:
            collab = line.th_collaborator_id
            tpl = line.th_contract_template_id
            if not collab.user_id:
                skipped.append(f'- {collab.name}: Chưa phân công Người phụ trách hợp đồng trên hồ sơ CTV')
                continue
            if not is_manager and collab.user_id != self.env.user:
                skipped.append(f'- {collab.name}: Hồ sơ CTV thuộc phụ trách của nhân viên hợp đồng khác ({collab.user_id.name})')
                continue
            if not tpl:
                skipped.append(f'- {collab.name}: Chưa chọn Mẫu hợp đồng áp dụng')
                continue
            if not tpl.th_contract_type_id:
                skipped.append(f'- {collab.name}: Mẫu "{tpl.name}" chưa gắn Loại hợp đồng')
                continue
            if collab.th_profile_level != 'L4':
                skipped.append(f'- {collab.name}: Chưa đạt Level 4 ({collab.th_profile_level})')
                continue
            if tpl.th_contract_type_id not in collab.th_contract_type_ids:
                skipped.append(f'- {collab.name}: Hồ sơ chưa gắn loại hợp đồng "{tpl.th_contract_type_id.name}" (cần đưa về L1 bổ sung và duyệt lại)')
                continue
            missing = collab._th_get_missing_required_up_to_level('L4', contract_types=tpl.th_contract_type_id)
            if missing:
                skipped.append(f'- {collab.name}: Thiếu thông tin/hồ sơ theo loại HĐ "{tpl.th_contract_type_id.name}" ({", ".join(missing)})')
                continue
            if not line.date_start or not line.date_end:
                skipped.append(f'- {collab.name}: Chưa nhập Ngày bắt đầu / Ngày kết thúc')
                continue
            if line.date_end < line.date_start:
                skipped.append(f'- {collab.name}: Ngày kết thúc nhỏ hơn Ngày bắt đầu')
                continue
            try:
                with self.env.cr.savepoint():
                    code_seq = self.env['ir.sequence'].next_by_code('th.collaborator.contract.code') or f"HDCTV-{collab.th_sequence or collab.id}"
                    draft = DraftModel.create({
                        'name': f"Soạn HĐ CTV {tpl.name} - {collab.name}",
                        'th_code': code_seq,
                        'th_collaborator_id': collab.id,
                        'th_department_id': collab.th_department_id.id if collab.th_department_id else False,
                        'th_contract_template_id': tpl.id,
                        'th_contract_type_ids': [Command.set([tpl.th_contract_type_id.id])],
                        'th_signing_batch_id': self.id,
                        'th_contract_date': line.th_contract_date or fields.Date.context_today(self),
                        'date_start': line.date_start,
                        'date_end': line.date_end,
                        'th_completion_deadline': self.th_completion_deadline,
                        'state': 'draft',
                    })
                    line.write({'th_draft_id': draft.id})
                    created_count += 1
            except Exception as exc:
                skipped.append(f'- {collab.name}: {exc}')

        if not created_count:
            raise UserError(_('Không thể tạo hợp đồng cho CTV nào trong danh sách áp dụng.\n%s') % '\n'.join(skipped[:10]))

        msg = _('Đã tạo thành công %s/%s phiếu soạn hợp đồng trong đợt "%s".') % (created_count, len(pending_lines), self.name)
        if skipped:
            msg += _('\nCác dòng bỏ qua (%s):\n%s') % (len(skipped), '\n'.join(skipped[:10]))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Tạo hợp đồng từ danh sách CTV'),
                'message': msg,
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_submit_all_drafts(self):
        """Gửi duyệt toàn bộ các phiếu soạn đang ở Dự thảo hoặc Bị từ chối trong đợt ký."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền gửi duyệt đợt ký.'))
        target_drafts = self.th_draft_ids.filtered(lambda d: d.state in ('draft', 'refused'))
        if not target_drafts:
            raise UserError(_('Không có phiếu soạn nào ở trạng thái Dự thảo hoặc Bị từ chối để gửi duyệt.'))
        ok_count = 0
        skipped = []
        for draft in target_drafts:
            try:
                with self.env.cr.savepoint():
                    draft.action_submit_for_approval()
                ok_count += 1
            except Exception as exc:
                skipped.append(f'- {draft.th_code or draft.name}: {exc}')
        if not ok_count:
            raise UserError(_('Không thể gửi duyệt phiếu nào trong đợt.\n%s') % '\n'.join(skipped[:10]))
        msg = _('Đã gửi duyệt thành công %s/%s phiếu soạn trong đợt.') % (ok_count, len(target_drafts))
        if skipped:
            msg += _('\nCác phiếu bỏ qua:\n%s') % '\n'.join(skipped[:10])
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Gửi duyệt đợt ký'),
                'message': msg,
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_approve_batch_my_turn(self):
        """Phê duyệt đồng loạt các phiếu soạn trong đợt đang chờ lượt duyệt của người dùng hiện tại."""
        self.ensure_one()
        my_drafts = self.th_draft_ids.filtered(lambda d: d.state == 'pending' and d.th_user_status == 'pending')
        if not my_drafts:
            raise UserError(_('Không có hợp đồng nào trong đợt ký này đang ở lượt phê duyệt của bạn.'))
        return my_drafts.action_approve_batch()
