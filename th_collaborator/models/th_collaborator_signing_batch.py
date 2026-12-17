# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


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
        string='Hạn hoàn thiện hợp đồng', required=True, tracking=True)
    user_id = fields.Many2one(
        'res.users', string='Người tạo đợt ký',
        default=lambda self: self.env.user, required=True, tracking=True)
    th_note = fields.Text(string='Ghi chú')

    th_collaborator_ids = fields.Many2many(
        'th.collaborator.profile',
        'th_collaborator_signing_batch_profile_rel',
        'th_batch_id', 'th_profile_id',
        string='Danh sách CTV áp dụng',
        domain=[('th_profile_level', '=', 'L4')])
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
                    'Không thể xóa đợt ký "%s" vì vẫn còn %s hợp đồng thuộc đợt. '
                    'Vui lòng gỡ toàn bộ hợp đồng khỏi đợt ký trước khi xóa.'
                ) % (rec.name, len(rec.th_draft_ids)))
        return super().unlink()

    def action_add_drafts_wizard(self):
        """Mở wizard chọn CTV Level 4 và loại hợp đồng để tạo hàng loạt phiếu soạn gắn vào đợt ký."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền thêm hợp đồng vào đợt ký.'))
        ctx = {
            'default_th_source_model': 'profile',
            'default_th_signing_batch_id': self.id,
        }
        if self.th_collaborator_ids:
            ctx['default_th_collaborator_ids'] = [(6, 0, self.th_collaborator_ids.ids)]
        return {
            'name': _('Thêm hợp đồng vào đợt ký - %s') % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.template.batch.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': ctx,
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

    def action_remove_all_eligible_drafts(self):
        """Gỡ toàn bộ các phiếu soạn ở trạng thái Dự thảo, Bị từ chối hoặc Đã hủy khỏi đợt ký."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền gỡ hợp đồng khỏi đợt ký.'))
        removable = self.th_draft_ids.filtered(lambda d: d.state in ('draft', 'refused', 'cancel'))
        if not removable:
            raise UserError(_('Không có phiếu soạn nào ở trạng thái Dự thảo, Bị từ chối hoặc Đã hủy để gỡ khỏi đợt.'))
        blocked_count = len(self.th_draft_ids) - len(removable)
        removable.write({'th_signing_batch_id': False})
        msg = _('Đã gỡ %s phiếu soạn khỏi đợt ký.') % len(removable)
        if blocked_count:
            msg += _(' Còn %s phiếu đang chờ duyệt/đã duyệt hoặc đã tạo hợp đồng nên chưa thể gỡ.') % blocked_count
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Gỡ hợp đồng khỏi đợt ký'),
                'message': msg,
                'type': 'warning' if blocked_count else 'success',
                'sticky': bool(blocked_count),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }
