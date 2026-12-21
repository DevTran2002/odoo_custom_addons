# -*- coding: utf-8 -*-
import base64
import re
from markupsafe import escape

from odoo import api, Command, fields, models, _
from odoo.exceptions import AccessError, UserError

from ..services import th_docx_helper

_LEVEL_LABELS = {10: 'Lần 1 (L1)', 20: 'Lần 2 (L2)', 30: 'Lần 3 (L3)'}


class ThCollaboratorContractDraft(models.Model):
    """Quản lý quy trình soạn thảo và phê duyệt nội bộ 3 cấp của hợp đồng CTV."""
    _name = 'th.collaborator.contract.draft'
    _description = 'Phiếu soạn hợp đồng CTV'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(string='Tiêu đề phiếu soạn', required=True, tracking=True)
    th_code = fields.Char(string='Mã hợp đồng dự kiến', required=True, copy=False, tracking=True)
    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile', string='Cộng tác viên',
        domain="[('th_profile_level', '=', 'L4')]",
        required=True, index=True, tracking=True)
    user_id = fields.Many2one(
        'res.users', string='Người phụ trách',
        related='th_collaborator_id.user_id', store=True, readonly=True)
    th_department_id = fields.Many2one(
        'th.collaborator.department', string='Phòng ban phụ trách',
        tracking=True)
    th_phone = fields.Char(
        string='Số điện thoại', readonly=True)
    th_email = fields.Char(
        string='Email', readonly=True)
    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template', string='Mẫu hợp đồng áp dụng',
        required=True, domain="[('state', '=', 'approved')]", tracking=True)
    th_docx_rendered_file = fields.Binary(
        string='Tệp Word đã trộn (.docx)', attachment=True, copy=False, readonly=True)
    th_contract_type_ids = fields.Many2many(
        'th.collaborator.contract.type', 'th_collaborator_contract_draft_type_rel',
        'th_draft_id', 'th_contract_type_id', string='Loại hợp đồng')
    th_contract_date = fields.Date(
        string='Ngày lập hợp đồng', default=fields.Date.context_today, tracking=True)
    th_need_rerender = fields.Boolean(
        string='Cần trộn lại từ mẫu', default=False, copy=False)
    date_start = fields.Date(
        string='Ngày bắt đầu', required=True, default=fields.Date.context_today, tracking=True)
    date_end = fields.Date(
        string='Ngày kết thúc', required=True, tracking=True)
    th_completion_deadline = fields.Date(
        string='Hạn hoàn thiện hợp đồng', tracking=True)
    th_contract_html = fields.Html(string='Nội dung văn bản hợp đồng')
    th_reject_reason = fields.Text(string='Lý do chỉnh sửa', tracking=True)
    th_contract_id = fields.Many2one(
        'th.collaborator.contract', string='Hợp đồng chính thức',
        readonly=True, copy=False, tracking=True)
    th_signing_batch_id = fields.Many2one(
        'th.collaborator.signing.batch', string='Đợt ký hợp đồng',
        ondelete='restrict', index=True, copy=False, tracking=True)

    th_raw_pdf_file = fields.Binary(
        string='Tệp PDF hợp đồng gốc', attachment=True, copy=False, readonly=True)
    th_raw_pdf_filename = fields.Char(
        string='Tên tệp PDF gốc', copy=False, readonly=True)

    state = fields.Selection([
        ('draft', 'Dự thảo'),
        ('pending', 'Chờ duyệt'),
        ('approved', 'Đã duyệt'),
        ('done', 'Đã tạo hợp đồng'),
        ('refused', 'Bị từ chối'),
        ('cancel', 'Đã hủy'),
    ], string='Trạng thái', default='draft', readonly=True, tracking=True)

    th_approval_stage = fields.Selection([
        ('draft', 'Dự thảo'),
        ('pending_l1', 'Chờ duyệt lần 1'),
        ('pending_l2', 'Chờ duyệt lần 2'),
        ('pending_l3', 'Chờ duyệt lần 3'),
        ('approved', 'Đã duyệt'),
        ('done', 'Đã tạo hợp đồng'),
        ('refused', 'Bị từ chối'),
        ('cancel', 'Đã hủy'),
    ], string='Giai đoạn xét duyệt', compute='_compute_approval_stage', store=True, index=True, tracking=True)

    th_current_approver_id = fields.Many2one(
        'res.users',
        string='Người đang chờ duyệt',
        compute='_compute_current_approver',
        store=True,
    )

    th_approver_ids = fields.One2many(
        'th.collaborator.contract.draft.approver', 'th_draft_id',
        string='(Những) Người phê duyệt', copy=False)
    th_version = fields.Integer(string='Phiên bản hiện tại', default=1, readonly=True, copy=False, tracking=True)
    th_approval_round = fields.Integer(string='Vòng duyệt hiện tại', default=0, readonly=True, copy=False)
    th_version_ids = fields.One2many(
        'th.collaborator.contract.draft.version', 'th_draft_id',
        string='Lịch sử phiên bản', readonly=True, copy=False)
    th_approval_history_ids = fields.One2many(
        'th.collaborator.contract.draft.approval.history', 'th_draft_id',
        string='Lịch sử phê duyệt / từ chối', readonly=True, copy=False)

    th_user_status = fields.Selection([
        ('new', 'Mới'),
        ('waiting', 'Chờ'),
        ('pending', 'Cần duyệt'),
        ('approved', 'Đã duyệt'),
        ('refused', 'Từ chối'),
        ('cancel', 'Hủy'),
    ], string='Trạng thái duyệt của tôi', compute='_compute_user_status')

    def _th_is_module_admin(self):
        """Kiểm tra người dùng hiện tại có phải Superuser hoặc Quản trị viên module Hợp đồng CTV hay không."""
        return self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_admin')

    @api.depends_context('uid')
    @api.depends('th_approver_ids.th_status', 'th_approver_ids.th_user_id')
    def _compute_user_status(self):
        """Tính toán trạng thái phê duyệt của người dùng hiện tại trong quy trình duyệt tuần tự."""
        is_admin = self._th_is_module_admin()
        for draft in self:
            user_approvers = draft.th_approver_ids.filtered(lambda a: a.th_user_id == self.env.user)
            if not user_approvers and is_admin:
                user_approvers = draft.th_approver_ids

            pending_step = user_approvers.filtered(lambda a: a.th_status == 'pending')
            if pending_step:
                draft.th_user_status = 'pending'
            elif user_approvers.filtered(lambda a: a.th_status in ('waiting', 'new')):
                draft.th_user_status = 'waiting'
            elif user_approvers.filtered(lambda a: a.th_status == 'refused'):
                draft.th_user_status = 'refused'
            elif user_approvers.filtered(lambda a: a.th_status == 'approved'):
                draft.th_user_status = 'approved'
            elif user_approvers.filtered(lambda a: a.th_status == 'cancel'):
                draft.th_user_status = 'cancel'
            else:
                draft.th_user_status = False

    @api.depends('state', 'th_approver_ids.th_status', 'th_approver_ids.th_sequence')
    def _compute_approval_stage(self):
        """Tính toán giai đoạn xét duyệt hiện tại để hiển thị phân cột trên Kanban (dùng sudo để luôn tính đúng khi recompute)."""
        for draft in self:
            if draft.state == 'draft':
                draft.th_approval_stage = 'draft'
            elif draft.state in ('approved', 'done'):
                draft.th_approval_stage = draft.state
            elif draft.state in ('refused', 'cancel'):
                draft.th_approval_stage = draft.state
            elif draft.state == 'pending':
                pending_app = draft.sudo().th_approver_ids.filtered(lambda a: a.th_status == 'pending')[:1]
                if not pending_app or pending_app.th_sequence <= 10:
                    draft.th_approval_stage = 'pending_l1'
                elif pending_app.th_sequence <= 20:
                    draft.th_approval_stage = 'pending_l2'
                else:
                    draft.th_approval_stage = 'pending_l3'
            else:
                draft.th_approval_stage = 'draft'

    @api.depends('th_approver_ids.th_status', 'th_approver_ids.th_user_id')
    def _compute_current_approver(self):
        """Xác định người dùng đang cần thực hiện duyệt ở bước hiện tại (dùng sudo để không bị lọc thiếu do quyền đọc)."""
        for draft in self:
            pending_app = draft.sudo().th_approver_ids.filtered(lambda a: a.th_status == 'pending')[:1]
            draft.th_current_approver_id = pending_app.th_user_id if pending_app else False

    @api.onchange('th_contract_template_id')
    def _onchange_contract_template_id(self):
        """Gợi ý loại hợp đồng theo mẫu đã chọn."""
        if self.th_contract_template_id and self.th_contract_template_id.th_contract_type_id:
            self.th_contract_type_ids = [Command.set([self.th_contract_template_id.th_contract_type_id.id])]

    @api.onchange('th_collaborator_id')
    def _onchange_collaborator_id(self):
        """Cập nhật phòng ban và tiêu đề phiếu theo CTV."""
        if self.th_collaborator_id:
            self.th_department_id = self.th_collaborator_id.th_department_id
            self.th_phone = self.th_collaborator_id.th_phone
            self.th_email = self.th_collaborator_id.th_email
            if not self.name or self.name.startswith('Soạn HĐ CTV'):
                self.name = f"Soạn HĐ CTV - {self.th_collaborator_id.name}"

    @api.model_create_multi
    def create(self, vals_list):
        """Tự động sinh mã hợp đồng dự kiến, cố định snapshot thông tin CTV, tạo hợp đồng liên kết 2 chiều và trộn văn bản."""
        if not self.env.su:
            for vals in vals_list:
                if vals.get('state') and vals.get('state') != 'draft':
                    raise AccessError(_('Không được phép khởi tạo phiếu soạn ở trạng thái khác Dự thảo.'))
                if vals.get('th_docx_rendered_file'):
                    raise AccessError(_('Không được phép tự gán tệp Word đã trộn khi tạo phiếu soạn.'))
                if vals.get('th_contract_id'):
                    target_contract = self.env['th.collaborator.contract'].browse(vals['th_contract_id']).exists()
                    if not target_contract or target_contract.state != 'draft' or target_contract.th_draft_id:
                        raise UserError(_('Chỉ được phép gắn phiếu soạn vào hợp đồng đang ở trạng thái Dự thảo và chưa có phiếu soạn.'))
        collab_ids = list({vals['th_collaborator_id'] for vals in vals_list if vals.get('th_collaborator_id')})
        collabs_by_id = {
            c.id: c for c in self.env['th.collaborator.profile'].browse(collab_ids).exists()
        } if collab_ids else {}
        is_manager = self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')
        for vals in vals_list:
            if not vals.get('th_code'):
                vals['th_code'] = self.env['ir.sequence'].next_by_code('th.collaborator.contract.code') or 'HDCTV-AUTO'
            collab = collabs_by_id.get(vals.get('th_collaborator_id'))
            if collab:
                if not self.env.su and not is_manager and not collab.user_id:
                    raise UserError(_('Hồ sơ CTV "%s" chưa được phân công Người phụ trách hợp đồng.') % collab.name)
                vals.setdefault('th_department_id', collab.th_department_id.id if collab.th_department_id else False)
                vals.setdefault('th_phone', collab.th_phone)
                vals.setdefault('th_email', collab.th_email)

        records = super().create(vals_list)
        for rec in records:
            if not rec.th_contract_type_ids and rec.th_contract_template_id and rec.th_contract_template_id.th_contract_type_id:
                rec.th_contract_type_ids = [Command.set([rec.th_contract_template_id.th_contract_type_id.id])]
            if not rec.th_contract_type_ids:
                raise UserError(_('Vui lòng chọn ít nhất một Loại hợp đồng cho phiếu soạn "%s".') % rec.name)

            if rec.th_contract_id and rec.th_contract_id.th_draft_id != rec:
                rec.th_contract_id.sudo().write({'th_draft_id': rec.id})

            if not rec.th_contract_html and not rec.th_docx_rendered_file and rec.th_contract_template_id:
                rec.action_render_from_template()
            if not rec.th_approver_ids:
                rec.action_generate_approvers()
        return records

    def write(self, vals):
        """Chặn ghi trực tiếp trường hệ thống qua RPC, khóa sửa HTML khi đã gửi duyệt và ghi nhận log note."""
        protected_fields = {'state', 'th_contract_id', 'th_docx_rendered_file', 'th_raw_pdf_file', 'th_raw_pdf_filename'}
        if not self.env.su and protected_fields.intersection(vals.keys()):
            raise AccessError(_('Không được phép thay đổi trực tiếp trạng thái hoặc liên kết hệ thống của phiếu soạn.'))

        html_modified = 'th_contract_html' in vals
        if html_modified and not self.env.su:
            locked_recs = self.filtered(lambda r: r.state not in ('draft', 'refused'))
            if locked_recs:
                raise UserError(_('Chỉ được phép chỉnh sửa nội dung văn bản khi phiếu ở trạng thái Dự thảo hoặc Bị từ chối.'))
        old_contents = {rec.id: (rec.th_contract_html or '') for rec in self} if html_modified else {}
        rerender_fields = {'th_code', 'th_contract_date', 'date_start', 'date_end'}
        check_rerender_change = (
            not self.env.context.get('th_rendered_from_template')
            and 'th_need_rerender' not in vals
            and bool(rerender_fields.intersection(vals.keys()))
        )
        old_rerender_vals = {
            rec.id: (rec.th_code, rec.th_contract_date, rec.date_start, rec.date_end)
            for rec in self
        } if check_rerender_change else {}

        res = super().write(vals)

        if check_rerender_change:
            changed_recs = self.filtered(
                lambda r: r.state in ('draft', 'refused')
                and (r.th_contract_html or r.th_docx_rendered_file)
                and (r.th_code, r.th_contract_date, r.date_start, r.date_end) != old_rerender_vals.get(r.id)
            )
            if changed_recs:
                super(ThCollaboratorContractDraft, changed_recs).write({'th_need_rerender': True})

        if html_modified:
            user_name = escape(self.env.user.name or '')
            for rec in self:
                old_html = old_contents.get(rec.id, '')
                new_html = rec.th_contract_html or ''
                if old_html.strip() != new_html.strip():
                    if self.env.context.get('th_rendered_from_template'):
                        body = _("Người dùng <b>%s</b> đã trộn lại nội dung từ mẫu hợp đồng.") % user_name
                    else:
                        body = _("Người dùng <b>%s</b> đã chỉnh sửa nội dung văn bản hợp đồng.") % user_name
                    rec.message_post(body=body, message_type='comment', subtype_xmlid='mail.mt_note')
        return res

    def _get_merge_context(self):
        """Chuẩn bị từ điển dữ liệu trộn hợp đồng dùng chung cho cả mẫu Word (.docx) và mẫu HTML."""
        self.ensure_one()
        collab = self.th_collaborator_id
        today = fields.Date.context_today(self)
        contract_date = self.th_contract_date
        return {
            'ctv_name': collab.name or '',
            'ctv_phone': collab.th_phone or '',
            'ctv_email': collab.th_email or '',
            'ctv_cccd': collab.th_identification_id or '',
            'ctv_cccd_date': collab.th_id_issue_date.strftime('%d/%m/%Y') if collab.th_id_issue_date else '',
            'ctv_cccd_place': collab.th_id_issue_place or '',
            'ctv_birthday': collab.th_birthday.strftime('%d/%m/%Y') if collab.th_birthday else '',
            'ctv_permanent_address': collab.th_permanent_address or '',
            'ctv_tax_code': collab.th_tax_code or '',
            'ctv_bank_account': collab.th_bank_account_number or '',
            'ctv_bank_name': collab.th_bank_name or '',
            'ctv_bank_branch': collab.th_bank_branch or '',
            'contract_code': self.th_code or '',
            'contract_name': self.name or '',
            'contract_type': ', '.join(self.th_contract_type_ids.mapped('name')) or '',
            'date_start': self.date_start.strftime('%d/%m/%Y') if self.date_start else '',
            'date_end': self.date_end.strftime('%d/%m/%Y') if self.date_end else '',
            'program': collab.th_program or self.name or '',
            'current_day': f"{today.day:02d}",
            'current_month': f"{today.month:02d}",
            'current_year': f"{today.year}",
            'contract_day': f"{contract_date.day:02d}" if contract_date else '',
            'contract_month': f"{contract_date.month:02d}" if contract_date else '',
            'contract_year': f"{contract_date.year}" if contract_date else '',
        }

    def action_render_from_template(self):
        """Trộn dữ liệu từ hồ sơ CTV vào mẫu Word (.docx) sau khi kiểm tra quyền ghi và trạng thái phiếu soạn."""
        self.ensure_one()
        if not self.env.su:
            self.check_access_rights('write')
            self.check_access_rule('write')
            if self.state not in ('draft', 'refused'):
                raise UserError(_('Chỉ có thể trộn lại dữ liệu từ mẫu khi phiếu soạn đang ở trạng thái Dự thảo hoặc Bị từ chối.'))
        template = self.th_contract_template_id
        if not template:
            raise UserError(_('Vui lòng chọn mẫu hợp đồng trước khi thực hiện trộn dữ liệu.'))

        merge_ctx = self._get_merge_context()
        raw_b64 = template.th_docx_mapped_file or template.th_docx_file
        if not raw_b64:
            raise UserError(_('Mẫu hợp đồng "%s" chưa có tệp Word (.docx) để trộn dữ liệu.') % template.name)

        rendered_bytes = th_docx_helper.render_docx_template(base64.b64decode(raw_b64), merge_ctx)
        preview_html = th_docx_helper.extract_docx_preview_html(rendered_bytes)

        self.sudo().with_context(th_rendered_from_template=True).write({
            'th_docx_rendered_file': base64.b64encode(rendered_bytes),
            'th_contract_html': preview_html,
            'th_need_rerender': False,
        })
        if self.env.context.get('th_reload_after_render'):
            return {'type': 'ir.actions.client', 'tag': 'reload'}

    def action_render_from_template_batch(self):
        """Trộn lại dữ liệu từ mẫu hiện tại hàng loạt cho các phiếu soạn đang ở Dự thảo hoặc Bị từ chối."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một phiếu soạn để trộn lại dữ liệu.'))
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền trộn lại dữ liệu hàng loạt.'))

        rendered_count = 0
        skipped = []
        state_labels = dict(self._fields['state'].selection)
        for rec in self:
            if rec.state not in ('draft', 'refused'):
                skipped.append((rec, _('Đang ở trạng thái "%s" (chỉ áp dụng cho Dự thảo hoặc Bị từ chối)') % state_labels.get(rec.state, rec.state)))
                continue
            if not rec.th_contract_template_id:
                skipped.append((rec, _('Chưa chọn mẫu hợp đồng')))
                continue
            try:
                with self.env.cr.savepoint():
                    rec.with_context(th_reload_after_render=False).action_render_from_template()
                rendered_count += 1
            except Exception as exc:
                skipped.append((rec, str(exc)))

        if not rendered_count:
            details = '\n'.join(f'- {r.th_code or r.name}: {reason}' for r, reason in skipped[:10])
            if len(skipped) > 10:
                details += _('\n... và %s phiếu khác.') % (len(skipped) - 10)
            raise UserError(_('Không có phiếu soạn nào được trộn lại dữ liệu.\n%s') % details)

        msg_lines = [_('Đã trộn lại dữ liệu thành công %s/%s phiếu soạn.') % (rendered_count, len(self))]
        if skipped:
            msg_lines.append(_('\nCác phiếu bỏ qua (%s):') % len(skipped))
            msg_lines.extend(f'- {r.th_code or r.name}: {reason}' for r, reason in skipped[:10])
            if len(skipped) > 10:
                msg_lines.append(_('... và %s phiếu khác.') % (len(skipped) - 10))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Trộn lại dữ liệu hàng loạt'),
                'message': '\n'.join(msg_lines),
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def _get_approval_activity_type(self):
        """Lấy bản ghi kiểu hoạt động Approval Request cho quy trình phê duyệt."""
        activity_type = self.env.ref('th_collaborator.mail_activity_data_contract_approval', raise_if_not_found=False)
        if not activity_type:
            activity_type = self.env['mail.activity.type'].search([('name', '=', 'Approval Request')], limit=1)
        if not activity_type:
            activity_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        return activity_type

    def _schedule_approval_activities(self, approvers):
        """Sử dụng sudo để cấp quyền hệ thống khi tự động lên lịch hoạt động Approval Request cho người duyệt."""
        activity_type = self._get_approval_activity_type()
        if not activity_type:
            return
        for draft in self:
            collab_name = escape(draft.sudo().th_collaborator_id.name or '')
            contract_code = escape(draft.sudo().th_code or draft.sudo().name or '')
            for approver in approvers:
                if not approver.th_user_id:
                    continue
                existing_acts = draft.sudo().activity_ids.filtered(
                    lambda a: a.activity_type_id == activity_type and a.user_id == approver.th_user_id
                )
                if not existing_acts:
                    level_label = _LEVEL_LABELS.get(approver.th_sequence, f"Cấp {approver.th_sequence}")
                    draft.sudo().activity_schedule(
                        act_type_xmlid='',
                        activity_type_id=activity_type.id,
                        user_id=approver.th_user_id.id,
                        summary=_("Approval Request"),
                        note=_(
                            "Yêu cầu phê duyệt phiếu soạn hợp đồng CTV: <b>%s</b> (%s) cho cộng tác viên <b>%s</b>."
                        ) % (contract_code, escape(level_label), collab_name)
                    )

    def _clear_approval_activities(self, user_ids=None, feedback=None):
        """Sử dụng sudo để đóng hoặc dọn dẹp các hoạt động Approval Request của người duyệt trong quy trình."""
        activity_type = self._get_approval_activity_type()
        for draft in self:
            acts = draft.sudo().activity_ids
            if activity_type:
                acts = acts.filtered(lambda a: a.activity_type_id == activity_type)
            if user_ids:
                acts = acts.filtered(lambda a: a.user_id.id in user_ids)
            if feedback:
                acts.action_feedback(feedback=feedback)
            else:
                acts.unlink()

    def action_generate_approvers(self):
        """Tự động thiết lập danh sách 3 cấp phê duyệt theo phòng ban của CTV (dùng sudo hẹp cho bảng approver sau khi kiểm tra quyền ghi draft)."""
        if not self.env.su:
            self.check_access_rights('write')
            self.check_access_rule('write')
        for draft in self:
            if draft.state not in ('draft', 'refused'):
                raise UserError(_('Chỉ có thể sinh lại danh sách người duyệt khi phiếu đang ở trạng thái Dự thảo hoặc Bị từ chối.'))
            draft._clear_approval_activities()
            draft.sudo().th_approver_ids.unlink()
            approver_vals = []
            dept = draft.th_department_id or draft.th_collaborator_id.th_department_id

            if dept:
                for seq, users in (
                    (10, dept.th_approver_l1_ids),
                    (20, dept.th_approver_l2_ids),
                    (30, dept.th_approver_l3_ids),
                ):
                    for user in users:
                        approver_vals.append({
                            'th_draft_id': draft.id,
                            'th_sequence': seq,
                            'th_user_id': user.id,
                            'th_required': True,
                            'th_status': 'new',
                        })

            if approver_vals:
                self.env['th.collaborator.contract.draft.approver'].sudo().create(approver_vals)

    def _th_save_version_snapshot(self, note=False):
        """Chụp và lưu phiên bản hiện tại của phiếu soạn vào bảng lịch sử phiên bản."""
        self.ensure_one()
        VersionModel = self.env['th.collaborator.contract.draft.version'].sudo()
        existing = VersionModel.search([
            ('th_draft_id', '=', self.id),
            ('th_version_no', '=', self.th_version),
        ], limit=1)
        vals = {
            'th_draft_id': self.id,
            'th_version_no': self.th_version,
            'th_contract_template_id': self.th_contract_template_id.id if self.th_contract_template_id else False,
            'th_docx_rendered_file': self.th_docx_rendered_file,
            'th_raw_pdf_file': self.th_raw_pdf_file,
            'th_contract_html': self.th_contract_html,
            'th_created_by': self.env.user.id,
            'th_created_date': fields.Datetime.now(),
            'th_note': note or _('Lưu phiên bản khi gửi phê duyệt'),
        }
        if existing:
            existing.write(vals)
        else:
            VersionModel.create(vals)

    def _th_record_approval_history(self, action_type, level_sequence=0, note=False):
        """Ghi nhận một dòng lịch sử bất biến cho thao tác gửi duyệt, phê duyệt, từ chối hoặc sửa lại."""
        self.ensure_one()
        self.env['th.collaborator.contract.draft.approval.history'].sudo().create({
            'th_draft_id': self.id,
            'th_round': self.th_approval_round or 1,
            'th_version_no': self.th_version or 1,
            'th_level_sequence': level_sequence or 0,
            'th_user_id': self.env.user.id,
            'th_action': action_type,
            'th_action_date': fields.Datetime.now(),
            'th_note': note or False,
        })

    def action_submit_for_approval(self):
        """Gửi phiếu soạn hợp đồng sang quy trình phê duyệt nội bộ theo cấp (dùng sudo hẹp sau khi kiểm tra quyền ghi draft)."""
        self.ensure_one()
        if not self.env.su:
            self.check_access_rights('write')
            self.check_access_rule('write')
        if self.state not in ('draft', 'refused'):
            raise UserError(_('Chỉ có thể gửi duyệt phiếu soạn đang ở trạng thái Dự thảo hoặc Bị từ chối.'))
        if self.state == 'refused':
            self.sudo().write({'th_version': (self.th_version or 1) + 1})
        if not self.th_contract_html and not self.th_docx_rendered_file:
            self.action_render_from_template()

        if not self.sudo().th_approver_ids:
            self.action_generate_approvers()

        all_approvers = self.sudo().th_approver_ids
        if not all_approvers:
            raise UserError(_('Không thể gửi duyệt vì chưa có người phê duyệt nào được chỉ định cho phòng ban này.'))

        self._clear_approval_activities()
        sequences = sorted(set(all_approvers.mapped('th_sequence')))
        first_seq = sequences[0]

        first_level_approvers = all_approvers.filtered(lambda a: a.th_sequence == first_seq)
        other_approvers = all_approvers.filtered(lambda a: a.th_sequence > first_seq)

        first_level_approvers.sudo().write({'th_status': 'pending'})
        if other_approvers:
            other_approvers.sudo().write({'th_status': 'waiting'})

        new_round = (self.th_approval_round or 0) + 1
        self.sudo().write({
            'state': 'pending',
            'th_reject_reason': False,
            'th_approval_round': new_round,
        })
        self._th_save_version_snapshot(note=_('Gửi duyệt vòng %s (v%s)') % (new_round, self.th_version or 1))
        self._th_record_approval_history('submit', level_sequence=first_seq, note=_('Gửi duyệt vòng %s') % new_round)

        self._schedule_approval_activities(first_level_approvers)

        approver_names = escape(', '.join(first_level_approvers.mapped('th_user_id.name')))
        level_label = escape(_LEVEL_LABELS.get(first_seq, f"Cấp {first_seq}"))

        self.message_post(
            body=_("Người dùng <b>%s</b> đã gửi duyệt phiếu soạn hợp đồng. Lượt phê duyệt <b>%s</b> được chuyển đến: <b>%s</b>.") % (
                escape(self.env.user.name or ''), level_label, approver_names
            ),
            message_type='comment',
            subtype_xmlid='mail.mt_note'
        )

    def action_approve(self, approver=None):
        """Xử lý phê duyệt theo cấp: xác minh người duyệt hợp lệ rồi dùng sudo hẹp điều phối bước kế tiếp."""
        self.ensure_one()
        if self.state != 'pending':
            raise UserError(_('Phiếu soạn hợp đồng này không ở trạng thái Chờ duyệt.'))

        all_approvers = self.sudo().th_approver_ids
        if approver:
            approver_su = approver.sudo()
            if approver_su.th_draft_id != self or approver_su.th_status != 'pending':
                raise UserError(_('Bước phê duyệt được chỉ định không hợp lệ hoặc đã được xử lý.'))
            if approver_su.th_user_id != self.env.user and not self._th_is_module_admin():
                raise UserError(_('Bạn không có quyền phê duyệt thay cho người dùng khác.'))
        else:
            approver_su = all_approvers.filtered(lambda a: a.th_user_id == self.env.user and a.th_status == 'pending')
            if not approver_su and self._th_is_module_admin():
                approver_su = all_approvers.filtered(lambda a: a.th_status == 'pending')[:1]

        if not approver_su:
            raise UserError(_('Không tìm thấy lượt phê duyệt hợp lệ cho tài khoản của bạn.'))

        approver_su = approver_su[:1]
        current_seq = approver_su.th_sequence
        level_label = _LEVEL_LABELS.get(current_seq, f"Cấp độ {current_seq}")
        user_name = escape(self.env.user.name or '')

        approver_su.write({
            'th_status': 'approved',
            'th_approved_date': fields.Datetime.now(),
        })

        other_in_level = all_approvers.filtered(
            lambda a: a.th_sequence == current_seq and a.id != approver_su.id and a.th_status == 'pending'
        )
        if other_in_level:
            other_in_level.write({
                'th_status': 'approved',
                'th_approved_date': fields.Datetime.now(),
                'th_note': _("Đã được đồng duyệt hoàn tất bởi %s") % (self.env.user.name or ''),
            })

        self._clear_approval_activities(
            user_ids=[approver_su.th_user_id.id],
            feedback=_("Đã phê duyệt %s bởi %s.") % (level_label, self.env.user.name or '')
        )
        if other_in_level:
            self._clear_approval_activities(
                user_ids=other_in_level.mapped('th_user_id.id'),
                feedback=_("Cấp duyệt %s đã hoàn tất bởi %s.") % (level_label, self.env.user.name or '')
            )

        self.sudo().message_post(
            body=_("Người dùng <b>%s</b> đã phê duyệt hợp đồng: <b>%s</b>.") % (user_name, escape(level_label)),
            author_id=self.env.user.partner_id.id,
            message_type='comment',
            subtype_xmlid='mail.mt_note'
        )
        self._th_record_approval_history('approve', level_sequence=current_seq, note=_('Phê duyệt %s') % level_label)

        next_approvers = all_approvers.filtered(
            lambda a: a.th_status in ['waiting', 'new'] and a.th_sequence > current_seq
        )

        if next_approvers:
            next_seq = min(next_approvers.mapped('th_sequence'))
            next_level_approvers = next_approvers.filtered(lambda a: a.th_sequence == next_seq)
            next_level_approvers.write({'th_status': 'pending'})
            self._schedule_approval_activities(next_level_approvers)

            next_label = escape(_LEVEL_LABELS.get(next_seq, f"Cấp độ {next_seq}"))
            next_names = escape(', '.join(next_level_approvers.mapped('th_user_id.name')))
            self.sudo().message_post(
                body=_("Chuyển tiếp lượt phê duyệt <b>%s</b> đến (những) người duyệt: <b>%s</b>.") % (
                    next_label, next_names
                ),
                author_id=self.env.user.partner_id.id,
                message_type='comment',
                subtype_xmlid='mail.mt_note'
            )
        else:
            self.sudo().write({'state': 'approved'})
            self._clear_approval_activities()
            self._th_render_approved_pdf()
            self.sudo().message_post(
                body=_("Đã hoàn tất toàn bộ quy trình phê duyệt 3 cấp! Phiếu soạn sẵn sàng tạo hợp đồng chính thức."),
                author_id=self.env.user.partner_id.id,
                message_type='comment',
                subtype_xmlid='mail.mt_note'
            )
            self._th_after_draft_approved()

    def _th_after_draft_approved(self):
        """Điểm mở rộng sau khi phiếu soạn hoàn tất duyệt 3 cấp."""
        pass

    def _th_check_can_create_official_contract(self):
        """Kiểm tra điều kiện hợp lệ trước khi chuyển phiếu soạn sang bản ghi Hợp đồng chính thức."""
        self.ensure_one()
        if self.state == 'done':
            raise UserError(_('Phiếu soạn "%s" đã được tạo hợp đồng chính thức trước đó.') % (self.th_code or self.name))
        if self.state != 'approved':
            raise UserError(_('Chỉ có thể tạo hợp đồng khi phiếu soạn ở trạng thái Đã duyệt.'))

    def _th_after_official_contract_created(self, contract):
        """Điểm mở rộng sau khi tạo hoặc cập nhật bản ghi Hợp đồng chính thức từ phiếu soạn."""
        pass

    def _th_render_approved_pdf(self):
        """Kết xuất và lưu tệp PDF gốc từ nội dung văn bản đã kiểm duyệt của phiếu soạn."""
        self.ensure_one()
        collab = self.th_collaborator_id

        if not self.th_contract_html:
            if self.th_docx_rendered_file:
                self.sudo().with_context(th_rendered_from_template=True).write({
                    'th_contract_html': th_docx_helper.extract_docx_preview_html(
                        base64.b64decode(self.th_docx_rendered_file)
                    )
                })
            elif self.th_contract_template_id:
                self.action_render_from_template()

        if not self.th_contract_html:
            raise UserError(_('Phiếu soạn "%s" chưa có nội dung HTML để kết xuất PDF.') % (self.name or self.th_code))

        cleaned_html = th_docx_helper.strip_trailing_empty_html_paragraphs(self.th_contract_html)
        if cleaned_html != self.th_contract_html:
            self.sudo().with_context(th_rendered_from_template=True).write({
                'th_contract_html': cleaned_html,
            })

        pdf_content, _report_format = self.env['ir.actions.report'].sudo()._render_qweb_pdf(
            'th_collaborator.action_report_th_collaborator_contract_draft',
            res_ids=self.ids,
        )
        clean_collab_name = re.sub(r'[^\w\s-]', '', collab.name or '').strip().replace(' ', '_')
        pdf_filename = f"{collab.th_phone or 'CTV'}_{clean_collab_name}_{self.th_code}.pdf"

        self.sudo().write({
            'th_raw_pdf_file': base64.b64encode(pdf_content),
            'th_raw_pdf_filename': pdf_filename,
        })
        return pdf_content, pdf_filename

    def _action_create_official_contract(self):
        """Tạo mới hoặc đồng bộ bản ghi Hợp đồng CTV chính thức từ dữ liệu đã duyệt của phiếu soạn."""
        self.ensure_one()
        self._th_check_can_create_official_contract()
        collab = self.th_collaborator_id

        if not self.th_raw_pdf_file:
            self._th_render_approved_pdf()

        pdf_base64 = self.th_raw_pdf_file
        pdf_filename = self.th_raw_pdf_filename or f"{self.th_code or self.id}.pdf"

        ContractModel = self.env['th.collaborator.contract'].sudo()
        DocModel = self.env['th.collaborator.contract.document'].sudo()

        contract = self.th_contract_id.sudo() if self.th_contract_id else ContractModel.browse()
        if not contract:
            contract = ContractModel.search([('th_draft_id', '=', self.id)], limit=1)

        if not contract:
            base_code = self.th_code or (self.env['ir.sequence'].next_by_code('th.collaborator.contract.code') or f"HDCTV-{collab.id}")
            contract_code = base_code
            suffix = 1
            while ContractModel.search_count([('th_code', '=', contract_code)]):
                contract_code = f"{base_code}-{suffix}"
                suffix += 1
            contract = ContractModel.create({
                'name': f"HĐ CTV - {collab.name}",
                'th_code': contract_code,
                'th_collaborator_id': collab.id,
                'th_contract_template_id': self.th_contract_template_id.id if self.th_contract_template_id else False,
                'th_contract_type_ids': [Command.set(self.th_contract_type_ids.ids)],
                'th_contract_date': self.th_contract_date,
                'date_start': self.date_start,
                'date_end': self.date_end,
                'th_completion_deadline': self.th_completion_deadline,
                'state': 'draft',
                'th_draft_id': self.id,
                'th_contract_html': self.th_contract_html,
            })

        update_vals = {
            'state': 'draft',
            'th_contract_html': self.th_contract_html,
            'th_draft_id': self.id,
        }
        update_vals.update(contract._th_prepare_contact_snapshot_vals())
        if not contract.th_contract_template_id and self.th_contract_template_id:
            update_vals['th_contract_template_id'] = self.th_contract_template_id.id
        if not contract.th_contract_date and self.th_contract_date:
            update_vals['th_contract_date'] = self.th_contract_date
        if not contract.date_start and self.date_start:
            update_vals['date_start'] = self.date_start
        if not contract.date_end and self.date_end:
            update_vals['date_end'] = self.date_end
        if not contract.th_completion_deadline and self.th_completion_deadline:
            update_vals['th_completion_deadline'] = self.th_completion_deadline
        if not contract.th_contract_type_ids and self.th_contract_type_ids:
            update_vals['th_contract_type_ids'] = [Command.set(self.th_contract_type_ids.ids)]

        contract.write(update_vals)

        existing_doc = DocModel.search([
            ('th_contract_id', '=', contract.id),
            ('th_document_type', '=', 'company_raw'),
        ], limit=1)
        if existing_doc:
            existing_doc.write({
                'th_file': pdf_base64,
                'th_file_name': pdf_filename,
                'th_notes': f"Cập nhật từ Phiếu soạn hợp đồng {self.name} khi tạo hợp đồng chính thức.",
            })
        else:
            DocModel.create({
                'th_contract_id': contract.id,
                'name': f"Hợp đồng chính thức - {self.th_code}",
                'th_document_type': 'company_raw',
                'th_file': pdf_base64,
                'th_file_name': pdf_filename,
                'th_uploaded_by': 'company',
                'th_notes': f"Được tạo từ Phiếu soạn hợp đồng {self.name}.",
            })

        self.sudo().write({
            'th_contract_id': contract.id,
            'state': 'done',
        })
        self._th_after_official_contract_created(contract)

        contract.message_post(
            body=_("Đã tiếp nhận hồ sơ từ phiếu soạn thảo <b>%s</b>. Hợp đồng chính thức sẵn sàng thực hiện bước tiếp theo.") % escape(self.name or ''),
            message_type='comment',
            subtype_xmlid='mail.mt_note'
        )
        self.message_post(
            body=_("Đã tạo/chuyển sang Hợp đồng chính thức <b>%s</b>.") % escape(contract.th_code or contract.name or ''),
            message_type='comment',
            subtype_xmlid='mail.mt_note'
        )
        return contract

    def action_create_official_contract(self):
        """Bấm tạo Hợp đồng chính thức từ phiếu soạn đã duyệt hoặc đã ký số."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')):
            raise AccessError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền tạo hợp đồng chính thức.'))
        contract = self._action_create_official_contract()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đã tạo Hợp đồng chính thức'),
                'message': _('Hợp đồng "%s" đã được khởi tạo từ phiếu soạn.') % (contract.th_code or contract.name),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_create_official_contract_batch(self):
        """Tạo Hợp đồng chính thức hàng loạt cho các phiếu soạn đã chọn trên danh sách."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một phiếu soạn để tạo hợp đồng.'))
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')):
            raise AccessError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền tạo hợp đồng hàng loạt.'))

        created_count = 0
        skipped = []
        for rec in self:
            try:
                with self.env.cr.savepoint():
                    rec._action_create_official_contract()
                created_count += 1
            except Exception as exc:
                skipped.append((rec, str(exc)))

        if not created_count:
            details = '\n'.join(f'- {r.th_code or r.name}: {reason}' for r, reason in skipped[:10])
            if len(skipped) > 10:
                details += _('\n... và %s phiếu khác.') % (len(skipped) - 10)
            raise UserError(_('Không có phiếu soạn nào đủ điều kiện tạo hợp đồng.\n%s') % details)

        msg_lines = [_('Đã tạo thành công %s/%s hợp đồng chính thức.') % (created_count, len(self))]
        if skipped:
            msg_lines.append(_('\nCác phiếu bị bỏ qua (%s):') % len(skipped))
            msg_lines.extend(f'- {r.th_code or r.name}: {reason}' for r, reason in skipped[:10])
            if len(skipped) > 10:
                msg_lines.append(_('... và %s phiếu khác.') % (len(skipped) - 10))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Tạo hợp đồng hàng loạt'),
                'message': '\n'.join(msg_lines),
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_open_reject_wizard(self):
        """Mở popup nhập lý do từ chối phê duyệt phiếu soạn hợp đồng."""
        self.ensure_one()
        return {
            'name': _('Từ chối phê duyệt phiếu soạn hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_draft_id': self.id,
            }
        }

    def action_reset_to_draft(self):
        """Khôi phục phiếu soạn về Dự thảo; Quản trị viên được phép đưa về từ mọi trạng thái chưa tạo hợp đồng."""
        self.ensure_one()
        if not self.env.su:
            self.check_access_rights('write')
            self.check_access_rule('write')
        is_admin = self._th_is_module_admin()
        allowed_states = ['pending', 'approved', 'refused', 'cancel'] if is_admin else ['refused', 'cancel']
        if self.state not in allowed_states:
            if is_admin:
                raise UserError(_('Không thể đưa phiếu soạn về Dự thảo từ trạng thái hiện tại.'))
            raise UserError(_('Chỉ có thể sửa lại khi phiếu soạn ở trạng thái Bị từ chối hoặc Đã hủy.'))
        self._clear_approval_activities()
        was_refused = self.state == 'refused'
        was_approved = self.state == 'approved'
        self.sudo().th_approver_ids.write({
            'th_status': 'new',
            'th_approved_date': False,
            'th_note': False,
        })
        update_vals = {
            'state': 'draft',
            'th_reject_reason': False,
        }
        if was_refused:
            update_vals['th_version'] = (self.th_version or 1) + 1
        if was_approved:
            update_vals['th_raw_pdf_file'] = False
            update_vals['th_raw_pdf_filename'] = False
        self.sudo().write(update_vals)
        self._th_record_approval_history('resubmit', note=_('Chuyển về Dự thảo tạo phiên bản v%s') % (self.th_version or 1))
        self.message_post(
            body=_("Người dùng <b>%s</b> đã chuyển phiếu soạn hợp đồng về trạng thái Dự thảo để điều chỉnh lại.") % escape(self.env.user.name or ''),
            message_type='comment',
            subtype_xmlid='mail.mt_note'
        )

    def action_open_contract_editor(self):
        """Mở cửa sổ chỉnh sửa nội dung hợp đồng CTV."""
        self.ensure_one()
        if not self.th_contract_html:
            self.action_render_from_template()
        return {
            'name': _('Chỉnh sửa nội dung hợp đồng CTV'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.editor.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_draft_id': self.id,
            }
        }

    def action_preview_contract_pdf(self):
        """Mở cửa sổ xem trước hợp đồng dạng modal A4 từ nội dung HTML."""
        self.ensure_one()
        self.check_access_rights('read')
        self.check_access_rule('read')
        if not self.th_docx_rendered_file and not self.th_contract_html:
            self.action_render_from_template()

        active_docx_b64 = self.th_docx_rendered_file
        html_content = self.th_contract_html or (
            th_docx_helper.extract_docx_preview_html(base64.b64decode(active_docx_b64)) if active_docx_b64 else ''
        )
        if not html_content:
            raise UserError(_('Phiếu soạn "%s" chưa có nội dung văn bản để xem trước.') % (self.name or self.th_code))

        preview_url = f'/report/html/th_collaborator.report_contract_draft_document/{self.id}'
        wrapped_html = self.env['th.collaborator.contract.preview.wizard']._wrap_in_a4_paper(html_content, self.name)

        wizard = self.env['th.collaborator.contract.preview.wizard'].create({
            'th_draft_id': self.id,
            'th_title': self.name or self.th_code or _('Phiếu soạn HĐ CTV'),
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

    def unlink(self):
        """Chặn xóa phiếu soạn khi đang chờ duyệt, đã duyệt, đã ký số hoặc đã tạo hợp đồng chính thức."""
        if not self.env.su:
            self.check_access_rights('unlink')
            self.check_access_rule('unlink')
        for rec in self:
            if rec.state not in ('draft', 'refused', 'cancel'):
                raise UserError(_(
                    'Không thể xóa phiếu soạn "%s" khi đang ở trạng thái "%s". Chỉ được xóa ở Dự thảo, Bị từ chối hoặc Đã hủy.'
                ) % (rec.th_code or rec.name, dict(rec._fields['state'].selection).get(rec.state, rec.state)))
        return super().unlink()

    def action_approve_batch(self):
        """Phê duyệt đồng loạt các phiếu soạn đang chờ lượt duyệt của người dùng hiện tại."""
        if not self:
            raise UserError(_('Vui lòng chọn ít nhất một phiếu soạn để phê duyệt.'))
        approved_count = 0
        skipped = []
        for rec in self:
            if rec.state != 'pending' or rec.th_user_status != 'pending':
                skipped.append((rec, _('Không ở lượt phê duyệt của bạn hoặc không ở trạng thái Chờ duyệt')))
                continue
            try:
                with self.env.cr.savepoint():
                    rec.action_approve()
                approved_count += 1
            except Exception as exc:
                skipped.append((rec, str(exc)))
        if not approved_count:
            details = '\n'.join(f'- {r.th_code or r.name}: {reason}' for r, reason in skipped[:10])
            raise UserError(_('Không có phiếu soạn nào được phê duyệt.\n%s') % details)
        msg_lines = [_('Đã phê duyệt thành công %s/%s phiếu soạn.') % (approved_count, len(self))]
        if skipped:
            msg_lines.append(_('\nCác phiếu bỏ qua (%s):') % len(skipped))
            msg_lines.extend(f'- {r.th_code or r.name}: {reason}' for r, reason in skipped[:10])
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Phê duyệt hàng loạt'),
                'message': '\n'.join(msg_lines),
                'type': 'warning' if skipped else 'success',
                'sticky': bool(skipped),
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_view_official_contract(self):
        """Mở xem bản ghi Hợp đồng chính thức đã sinh."""
        self.ensure_one()
        if not self.th_contract_id:
            raise UserError(_('Chưa có hợp đồng chính thức nào được tạo từ phiếu soạn này.'))
        return {
            'name': _('Hợp đồng CTV chính thức'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract',
            'res_id': self.th_contract_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_create_wizard(self):
        """Mở popup wizard khởi tạo nhanh phiếu soạn hợp đồng từ mẫu."""
        return {
            'name': _('Tạo hợp đồng CTV từ mẫu'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.create.wizard',
            'view_mode': 'form',
            'target': 'new',
        }
