# -*- coding: utf-8 -*-
import base64
import logging
import re
from odoo import api, Command, fields, models, _
from odoo.exceptions import UserError, ValidationError

from ..services import th_docx_helper

_logger = logging.getLogger(__name__)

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
        domain="[('th_profile_level', '=', 'l4')]",
        required=True, index=True, tracking=True)
    user_id = fields.Many2one(
        'res.users', string='Người phụ trách',
        related='th_collaborator_id.user_id', store=True, readonly=True)
    th_department_id = fields.Many2one(
        'hr.department', string='Phòng ban phụ trách',
        related='th_collaborator_id.th_department_id', store=True, readonly=False, tracking=True)
    th_phone = fields.Char(
        string='Số điện thoại', related='th_collaborator_id.th_phone', readonly=True)
    th_email = fields.Char(
        string='Email', related='th_collaborator_id.th_email', readonly=True)
    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template', string='Mẫu hợp đồng áp dụng',
        required=True, domain="[('state', '=', 'approved')]", tracking=True)
    th_template_mode = fields.Selection(
        related='th_contract_template_id.th_template_mode', readonly=True)
    th_custom_terms = fields.Text(
        string='Điều khoản bổ sung / Thỏa thuận riêng', tracking=True)
    th_docx_rendered_file = fields.Binary(
        string='Tệp Word đã trộn (.docx)', attachment=True, copy=False)
    th_docx_rendered_filename = fields.Char(
        string='Tên tệp Word đã trộn', copy=False)
    th_docx_override_file = fields.Binary(
        string='Tệp Word sửa riêng (nếu có)', attachment=True, copy=False)
    th_docx_override_filename = fields.Char(
        string='Tên tệp Word sửa riêng', copy=False)
    th_contract_type_ids = fields.Many2many(
        'th.collaborator.contract.type', 'th_collaborator_contract_draft_type_rel',
        'th_draft_id', 'th_contract_type_id', string='Loại hợp đồng')
    date_start = fields.Date(
        string='Ngày bắt đầu', required=True, default=fields.Date.context_today, tracking=True)
    date_end = fields.Date(
        string='Ngày kết thúc', required=True, tracking=True)
    th_contract_html = fields.Html(
        string='Nội dung văn bản hợp đồng', sanitize=False)
    th_reject_reason = fields.Text(string='Lý do từ chối', tracking=True)
    th_contract_id = fields.Many2one(
        'th.collaborator.contract', string='Hợp đồng chính thức',
        readonly=True, copy=False, tracking=True)

    state = fields.Selection([
        ('draft', 'Dự thảo'),
        ('pending', 'Chờ duyệt'),
        ('approved', 'Đã duyệt'),
        ('refused', 'Bị từ chối'),
        ('cancel', 'Đã hủy'),
    ], string='Trạng thái', default='draft', tracking=True)

    th_approval_stage = fields.Selection([
        ('draft', 'Dự thảo'),
        ('pending_l1', 'Chờ duyệt lần 1'),
        ('pending_l2', 'Chờ duyệt lần 2'),
        ('pending_l3', 'Chờ duyệt lần 3'),
        ('approved', 'Đã duyệt'),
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

    th_user_status = fields.Selection([
        ('new', 'Mới'),
        ('waiting', 'Chờ'),
        ('pending', 'Cần duyệt'),
        ('approved', 'Đã duyệt'),
        ('refused', 'Từ chối'),
        ('cancel', 'Hủy'),
    ], string='Trạng thái duyệt của tôi', compute='_compute_user_status')

    @api.depends_context('uid')
    @api.depends('th_approver_ids.th_status', 'th_approver_ids.th_user_id')
    def _compute_user_status(self):
        """Tính toán trạng thái phê duyệt của người dùng hiện tại trong quy trình duyệt tuần tự."""
        for draft in self:
            user_approvers = draft.th_approver_ids.filtered(lambda a: a.th_user_id == self.env.user)
            if not user_approvers and self.env.is_superuser():
                user_approvers = draft.th_approver_ids

            # Ưu tiên bước đang cần duyệt (pending) nếu người dùng đảm nhận nhiều cấp duyệt liên tiếp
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
        """Tính toán giai đoạn xét duyệt hiện tại để hiển thị phân cột trên Kanban."""
        for draft in self:
            if draft.state == 'draft':
                draft.th_approval_stage = 'draft'
            elif draft.state == 'approved':
                draft.th_approval_stage = 'approved'
            elif draft.state in ('refused', 'cancel'):
                draft.th_approval_stage = draft.state
            elif draft.state == 'pending':
                pending_app = draft.th_approver_ids.filtered(lambda a: a.th_status == 'pending')[:1]
                if not pending_app:
                    draft.th_approval_stage = 'pending_l1'
                elif pending_app.th_sequence <= 10:
                    draft.th_approval_stage = 'pending_l1'
                elif pending_app.th_sequence == 20:
                    draft.th_approval_stage = 'pending_l2'
                else:
                    draft.th_approval_stage = 'pending_l3'
            else:
                draft.th_approval_stage = 'draft'

    @api.depends('th_approver_ids.th_status', 'th_approver_ids.th_user_id')
    def _compute_current_approver(self):
        """Xác định người dùng đang cần thực hiện duyệt ở bước hiện tại."""
        for draft in self:
            pending_app = draft.th_approver_ids.filtered(lambda a: a.th_status == 'pending')[:1]
            draft.th_current_approver_id = pending_app.th_user_id if pending_app else False

    @api.onchange('th_contract_template_id')
    def _onchange_contract_template_id(self):
        """Gợi ý loại hợp đồng theo mẫu đã chọn."""
        if self.th_contract_template_id and self.th_contract_template_id.th_contract_type_ids:
            self.th_contract_type_ids = self.th_contract_template_id.th_contract_type_ids

    @api.onchange('th_collaborator_id')
    def _onchange_collaborator_id(self):
        """Cập nhật phòng ban và tiêu đề phiếu theo CTV."""
        if self.th_collaborator_id:
            self.th_department_id = self.th_collaborator_id.th_department_id
            if not self.name or self.name.startswith('Soạn HĐ CTV'):
                self.name = f"Soạn HĐ CTV - {self.th_collaborator_id.name}"
            if not self.th_code:
                next_seq = self.env['ir.sequence'].next_by_code('th.collaborator.contract.code') or 'HDCTV-AUTO'
                self.th_code = next_seq

    @api.model_create_multi
    def create(self, vals_list):
        """Tự động đảm bảo luôn có hợp đồng liên kết 2 chiều, trộn văn bản từ mẫu và sinh người duyệt."""
        records = super().create(vals_list)
        for rec in records:
            if not rec.th_contract_id and rec.th_collaborator_id:
                base_code = rec.th_code or (self.env['ir.sequence'].next_by_code('th.collaborator.contract.code') or f"HDCTV-{rec.th_collaborator_id.id}")
                contract_code = base_code
                suffix = 1
                while self.env['th.collaborator.contract'].search_count([('th_code', '=', contract_code)]):
                    contract_code = f"{base_code}-{suffix}"
                    suffix += 1

                contract_vals = {
                    'name': f"HĐ CTV - {rec.th_collaborator_id.name}",
                    'th_code': contract_code,
                    'th_collaborator_id': rec.th_collaborator_id.id,
                    'th_department_id': rec.th_department_id.id if rec.th_department_id else False,
                    'th_contract_template_id': rec.th_contract_template_id.id if rec.th_contract_template_id else False,
                    'th_contract_type_ids': [(6, 0, rec.th_contract_type_ids.ids)],
                    'date_start': rec.date_start,
                    'date_end': rec.date_end,
                    'state': 'draft',
                    'th_draft_id': rec.id,
                }
                contract = self.env['th.collaborator.contract'].create(contract_vals)
                rec.th_contract_id = contract.id
            elif rec.th_contract_id and rec.th_contract_id.th_draft_id != rec:
                rec.th_contract_id.th_draft_id = rec.id

            if not rec.th_contract_html and not rec.th_docx_rendered_file and rec.th_contract_template_id:
                rec.action_render_from_template()
            if not rec.th_approver_ids:
                rec.action_generate_approvers()
        return records

    def write(self, vals):
        """Ghi nhận log note vào chatter khi nội dung văn bản hợp đồng bị thay đổi."""
        html_modified = 'th_contract_html' in vals
        old_contents = {}
        if html_modified:
            for rec in self:
                old_contents[rec.id] = rec.th_contract_html or ''

        res = super(ThCollaboratorContractDraft, self).write(vals)

        if html_modified:
            for rec in self:
                old_html = old_contents.get(rec.id, '')
                new_html = rec.th_contract_html or ''
                if old_html.strip() != new_html.strip():
                    if self.env.context.get('th_rendered_from_template'):
                        rec.message_post(
                            body=_("Người dùng <b>%s</b> đã trộn lại nội dung từ mẫu hợp đồng.") % self.env.user.name,
                            message_type='comment',
                            subtype_xmlid='mail.mt_note'
                        )
                    else:
                        rec.message_post(
                            body=_("Người dùng <b>%s</b> đã chỉnh sửa nội dung văn bản hợp đồng.") % self.env.user.name,
                            message_type='comment',
                            subtype_xmlid='mail.mt_note'
                        )
        return res

    def _get_merge_context(self):
        """Chuẩn bị từ điển dữ liệu trộn hợp đồng dùng chung cho cả mẫu Word (.docx) và mẫu HTML."""
        self.ensure_one()
        collab = self.th_collaborator_id
        today = fields.Date.context_today(self)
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
            'th_custom_terms': self.th_custom_terms or '',
        }

    def action_render_from_template(self):
        """Trộn dữ liệu từ hồ sơ CTV vào mẫu Word (.docx) hoặc mẫu văn bản HTML."""
        self.ensure_one()
        template = self.th_contract_template_id
        if not template:
            raise UserError(_('Vui lòng chọn mẫu hợp đồng trước khi thực hiện trộn dữ liệu.'))

        merge_ctx = self._get_merge_context()
        if template.th_template_mode == 'docx':
            raw_b64 = template.th_docx_mapped_file or template.th_docx_file
            if not raw_b64:
                raise UserError(_('Mẫu hợp đồng "%s" chưa có tệp Word (.docx) để trộn dữ liệu.') % template.name)

            rendered_bytes = th_docx_helper.render_docx_template(base64.b64decode(raw_b64), merge_ctx)
            preview_html = th_docx_helper.extract_docx_preview_html(rendered_bytes)
            collab = self.th_collaborator_id
            clean_name = re.sub(r'[^\w\s-]', '', collab.name or '').strip().replace(' ', '_')
            docx_filename = f"{collab.th_phone or 'CTV'}_{clean_name}_{self.th_code}.docx"

            self.with_context(th_rendered_from_template=True).write({
                'th_docx_rendered_file': base64.b64encode(rendered_bytes),
                'th_docx_rendered_filename': docx_filename,
                'th_contract_html': preview_html,
            })
            return

        body_html = template.body_html or ''
        signature_company_html = (
            '<div style="text-align: center; font-weight: bold; margin-top: 15px; page-break-inside: avoid;">'
            '<p>ĐẠI DIỆN BÊN A</p>'
            '<p style="font-style: italic; font-weight: normal; font-size: 11pt;">(Ký, ghi rõ họ tên và đóng dấu)</p>'
            '<div style="height: 80px; line-height: 80px; text-align: center;" data-sign-anchor="company">'
            '<span style="font-size: 4pt; color: #ffffff; white-space: nowrap;">[[TH_SIGN_A]]</span>'
            '</div></div>'
        )
        signature_collaborator_html = (
            '<div style="text-align: center; font-weight: bold; margin-top: 15px; page-break-inside: avoid;">'
            '<p>ĐẠI DIỆN BÊN B</p>'
            '<p style="font-style: italic; font-weight: normal; font-size: 11pt;">(Ký và ghi rõ họ tên)</p>'
            '<div style="height: 80px; line-height: 80px; text-align: center;" data-sign-anchor="collaborator">'
            '<span style="font-size: 4pt; color: #ffffff; white-space: nowrap;">[[TH_SIGN_B]]</span>'
            '</div></div>'
        )

        replacements = {f'{{{{ {k} }}}}': v for k, v in merge_ctx.items()}
        replacements['{{ signature_company }}'] = signature_company_html
        replacements['{{ signature_collaborator }}'] = signature_collaborator_html

        rendered = body_html
        for placeholder, value in replacements.items():
            pattern = re.compile(r'\{\{\s*' + re.escape(placeholder[2:-2].strip()) + r'\s*\}\}')
            rendered = pattern.sub(lambda _m, v=str(value): v, rendered)

        self.with_context(th_rendered_from_template=True).write({'th_contract_html': rendered})

    def _get_approval_activity_type(self):
        """Lấy bản ghi kiểu hoạt động Approval Request cho quy trình phê duyệt."""
        activity_type = self.env.ref('th_collaborator.mail_activity_data_contract_approval', raise_if_not_found=False)
        if not activity_type:
            activity_type = self.env.ref('th_custom_approvals.mail_activity_data_approval', raise_if_not_found=False)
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
        level_map = {10: 'Lần 1 (L1)', 20: 'Lần 2 (L2)', 30: 'Lần 3 (L3)'}
        for draft in self:
            collab_name = draft.sudo().th_collaborator_id.name or ''
            contract_code = draft.sudo().th_code or draft.sudo().name
            for approver in approvers:
                if not approver.th_user_id:
                    continue
                # Tránh tạo trùng lặp hoạt động cho cùng một người dùng trên phiếu soạn
                existing_acts = draft.sudo().activity_ids.filtered(
                    lambda a: a.activity_type_id == activity_type and a.user_id == approver.th_user_id
                )
                if not existing_acts:
                    level_label = level_map.get(approver.th_sequence, f"Cấp {approver.th_sequence}")
                    draft.sudo().activity_schedule(
                        act_type_xmlid='',
                        activity_type_id=activity_type.id,
                        user_id=approver.th_user_id.id,
                        summary=_("Approval Request"),
                        note=_(
                            "Yêu cầu phê duyệt phiếu soạn hợp đồng CTV: <b>%s</b> (%s) cho cộng tác viên <b>%s</b>."
                        ) % (contract_code, level_label, collab_name)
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
        """Tự động thiết lập danh sách 3 cấp phê duyệt theo phòng ban của CTV."""
        for draft in self:
            draft._clear_approval_activities()
            draft.th_approver_ids.unlink()
            approver_vals = []
            dept = draft.th_department_id or draft.th_collaborator_id.th_department_id

            config_model = self.env['th.collaborator.approval.config']
            config = config_model.get_approval_matrix(
                department_id=dept.id if dept else False,
                template_id=draft.th_contract_template_id.id if draft.th_contract_template_id else False
            )

            if config:
                for user in config.th_approver_l1_ids:
                    approver_vals.append({
                        'th_draft_id': draft.id,
                        'th_sequence': 10,
                        'th_user_id': user.id,
                        'th_required': True,
                        'th_status': 'new',
                    })
                for user in config.th_approver_l2_ids:
                    approver_vals.append({
                        'th_draft_id': draft.id,
                        'th_sequence': 20,
                        'th_user_id': user.id,
                        'th_required': True,
                        'th_status': 'new',
                    })
                for user in config.th_approver_l3_ids:
                    approver_vals.append({
                        'th_draft_id': draft.id,
                        'th_sequence': 30,
                        'th_user_id': user.id,
                        'th_required': True,
                        'th_status': 'new',
                    })

            if approver_vals:
                self.env['th.collaborator.contract.draft.approver'].create(approver_vals)

    def action_submit_for_approval(self):
        """Gửi phiếu soạn hợp đồng sang quy trình phê duyệt nội bộ theo cấp (Lựa chọn A)."""
        self.ensure_one()
        if not self.th_contract_html and not self.th_docx_rendered_file and not self.th_docx_override_file:
            self.action_render_from_template()

        if not self.th_approver_ids:
            self.action_generate_approvers()

        if not self.th_approver_ids:
            raise UserError(_('Không thể gửi duyệt vì chưa có người phê duyệt nào được chỉ định cho phòng ban này.'))

        # Dọn dẹp mọi hoạt động duyệt cũ nếu có trước khi bắt đầu
        self._clear_approval_activities()

        # Xác định cấp độ đầu tiên (sequence nhỏ nhất)
        sequences = sorted(list(set(self.th_approver_ids.mapped('th_sequence'))))
        first_seq = sequences[0]

        # Toàn bộ người duyệt thuộc cấp đầu tiên chuyển sang trạng thái pending
        first_level_approvers = self.th_approver_ids.filtered(lambda a: a.th_sequence == first_seq)
        other_approvers = self.th_approver_ids.filtered(lambda a: a.th_sequence > first_seq)

        first_level_approvers.write({'th_status': 'pending'})
        if other_approvers:
            other_approvers.write({'th_status': 'waiting'})

        self.write({
            'state': 'pending',
            'th_reject_reason': False,
        })

        # Ghim hoạt động Approval Request lên chatter cho TẤT CẢ người duyệt ở Cấp 1
        self._schedule_approval_activities(first_level_approvers)

        approver_names = ', '.join(first_level_approvers.mapped('th_user_id.name'))
        level_map = {10: 'Lần 1 (L1)', 20: 'Lần 2 (L2)', 30: 'Lần 3 (L3)'}
        level_label = level_map.get(first_seq, f"Cấp {first_seq}")

        self.message_post(
            body=_("Người dùng <b>%s</b> đã gửi duyệt phiếu soạn hợp đồng. Lượt phê duyệt <b>%s</b> được chuyển đến: <b>%s</b>.") % (
                self.env.user.name, level_label, approver_names
            ),
            message_type='comment',
            subtype_xmlid='mail.mt_note'
        )

    def action_approve(self, approver=None):
        """Xử lý phê duyệt theo cấp: Khi 1 người trong cấp duyệt xong sẽ chuyển tiếp sang cấp tiếp theo."""
        self.ensure_one()
        if not approver:
            approver = self.th_approver_ids.filtered(lambda a: a.th_user_id == self.env.user and a.th_status == 'pending')

        if not approver:
            if self.env.is_superuser():
                approver = self.th_approver_ids.filtered(lambda a: a.th_status == 'pending')[:1]
            if not approver:
                raise UserError(_('Không tìm thấy lượt phê duyệt hợp lệ cho tài khoản của bạn.'))

        approver = approver[:1]
        current_seq = approver.th_sequence
        level_map = {10: 'Lần 1 (L1)', 20: 'Lần 2 (L2)', 30: 'Lần 3 (L3)'}
        level_label = level_map.get(current_seq, f"Cấp độ {current_seq}")

        # Đánh dấu người này đã duyệt
        approver.write({
            'th_status': 'approved',
            'th_approved_date': fields.Datetime.now(),
        })

        # Những người khác trong cùng cấp đó chuyển sang approved (đồng duyệt hoàn tất)
        other_in_level = self.th_approver_ids.filtered(
            lambda a: a.th_sequence == current_seq and a.id != approver.id and a.th_status == 'pending'
        )
        if other_in_level:
            other_in_level.write({
                'th_status': 'approved',
                'th_approved_date': fields.Datetime.now(),
                'th_note': _("Đã được đồng duyệt hoàn tất bởi %s") % self.env.user.name,
            })

        # Hoàn tất hoạt động Approval Request của người duyệt và dọn dẹp các activity cùng cấp
        self._clear_approval_activities(
            user_ids=[approver.th_user_id.id],
            feedback=_("Đã phê duyệt %s bởi %s.") % (level_label, self.env.user.name)
        )
        if other_in_level:
            self._clear_approval_activities(
                user_ids=other_in_level.mapped('th_user_id.id'),
                feedback=_("Cấp duyệt %s đã hoàn tất bởi %s.") % (level_label, self.env.user.name)
            )

        self.message_post(
            body=_("Người dùng <b>%s</b> đã phê duyệt hợp đồng: <b>%s</b>.") % (self.env.user.name, level_label),
            message_type='comment',
            subtype_xmlid='mail.mt_note'
        )

        # Tìm cấp độ tiếp theo
        next_approvers = self.th_approver_ids.filtered(
            lambda a: a.th_status in ['waiting', 'new'] and a.th_sequence > current_seq
        )

        if next_approvers:
            next_seq = min(next_approvers.mapped('th_sequence'))
            next_level_approvers = next_approvers.filtered(lambda a: a.th_sequence == next_seq)
            next_level_approvers.write({'th_status': 'pending'})

            # Ghim hoạt động Approval Request lên chatter cho TẤT CẢ người duyệt ở cấp tiếp theo
            self._schedule_approval_activities(next_level_approvers)

            next_label = level_map.get(next_seq, f"Cấp độ {next_seq}")
            next_names = ', '.join(next_level_approvers.mapped('th_user_id.name'))
            self.message_post(
                body=_("Chuyển tiếp lượt phê duyệt <b>%s</b> đến (những) người duyệt: <b>%s</b>.") % (
                    next_label, next_names
                ),
                message_type='comment',
                subtype_xmlid='mail.mt_note'
            )
        else:
            # Đã duyệt xong tất cả các cấp
            self.write({'state': 'approved'})
            self._clear_approval_activities()
            self._action_create_official_contract()
            self.message_post(
                body=_("Đã hoàn tất phê duyệt cả 3 cấp! Hợp đồng chính thức <b>%s</b> đã được tạo tự động và chuyển sang bộ phận Pháp chế.") % (
                    self.th_contract_id.name or self.th_code
                ),
                message_type='comment',
                subtype_xmlid='mail.mt_note'
            )

    def _action_create_official_contract(self):
        """Kết xuất tệp PDF chính thức và cập nhật Hợp đồng CTV đã liên kết sang trạng thái legal_review."""
        self.ensure_one()
        collab = self.th_collaborator_id

        # 1. Render PDF từ file Word (.docx) qua LibreOffice hoặc từ HTML qua QWeb
        if self.th_docx_override_file or self.th_template_mode == 'docx':
            if not self.th_docx_override_file and not self.th_docx_rendered_file:
                self.action_render_from_template()
            active_docx_b64 = self.th_docx_override_file or self.th_docx_rendered_file
            if not active_docx_b64:
                raise UserError(_('Phiếu soạn "%s" chưa có tệp Word để kết xuất PDF.') % (self.name or self.th_code))
            custom_lo = self.env['ir.config_parameter'].sudo().get_param('th_collaborator.libreoffice_path')
            pdf_content = th_docx_helper.convert_docx_to_pdf(base64.b64decode(active_docx_b64), custom_lo)
        else:
            report_ref = 'th_collaborator.action_report_th_collaborator_contract_draft'
            pdf_content, _report_type = self.env['ir.actions.report']._render_qweb_pdf(report_ref, res_ids=self.ids)
        pdf_base64 = base64.b64encode(pdf_content)

        clean_collab_name = re.sub(r'[^\w\s-]', '', collab.name or '').strip().replace(' ', '_')
        pdf_filename = f"{collab.th_phone or 'CTV'}_{clean_collab_name}_{self.th_code}.pdf"

        # 2. Lấy bản ghi Hợp đồng CTV đã được liên kết sẵn từ đầu
        contract = self.th_contract_id
        if not contract and self.th_code:
            contract = self.env['th.collaborator.contract'].search([
                ('th_code', '=', self.th_code),
                ('th_collaborator_id', '=', collab.id),
            ], limit=1)
        if not contract:
            contract = self.env['th.collaborator.contract'].search([
                ('th_draft_id', '=', self.id),
            ], limit=1)

        if not contract:
            raise UserError(_('Không tìm thấy bản ghi Hợp đồng liên kết với phiếu soạn "%s". Vui lòng kiểm tra lại liên kết hợp đồng trước khi phê duyệt.') % self.name)

        # 3. Đính kèm hoặc cập nhật tệp PDF chính thức vào danh mục tài liệu của Hợp đồng
        existing_doc = self.env['th.collaborator.contract.document'].search([
            ('th_contract_id', '=', contract.id),
            ('th_document_type', '=', 'company_raw'),
        ], limit=1)
        if existing_doc:
            existing_doc.write({
                'th_file': pdf_base64,
                'th_file_name': pdf_filename,
                'th_notes': f"Cập nhật từ Phiếu soạn hợp đồng {self.name} sau khi hoàn tất duyệt 3 cấp.",
            })
        else:
            doc_vals = {
                'th_contract_id': contract.id,
                'name': f"Hợp đồng chính thức - {self.th_code}",
                'th_document_type': 'company_raw',
                'th_file': pdf_base64,
                'th_file_name': pdf_filename,
                'th_uploaded_by': 'company',
                'th_notes': f"Được tự động kết xuất từ Phiếu soạn hợp đồng {self.name} sau khi hoàn tất phê duyệt 3 cấp.",
            }
            self.env['th.collaborator.contract.document'].create(doc_vals)

        # 4. Cập nhật trạng thái Hợp đồng sang 'legal_review' sau khi đã có tệp PDF hợp lệ
        update_vals = {
            'state': 'legal_review',
            'th_contract_html': self.th_contract_html,
            'th_is_locked': True,
            'th_draft_id': self.id,
        }
        if not contract.th_contract_template_id and self.th_contract_template_id:
            update_vals['th_contract_template_id'] = self.th_contract_template_id.id
        if not contract.th_department_id and self.th_department_id:
            update_vals['th_department_id'] = self.th_department_id.id
        if not contract.date_start and self.date_start:
            update_vals['date_start'] = self.date_start
        if not contract.date_end and self.date_end:
            update_vals['date_end'] = self.date_end
        if not contract.th_contract_type_ids and self.th_contract_type_ids:
            update_vals['th_contract_type_ids'] = [(6, 0, self.th_contract_type_ids.ids)]

        contract.write(update_vals)

        contract.message_post(
            body=_("Đã hoàn tất phê duyệt nội bộ 3 cấp từ phiếu soạn thảo <b>%s</b>. Hợp đồng được chuyển sang Pháp chế xem xét.") % self.name,
            message_type='comment',
            subtype_xmlid='mail.mt_note'
        )

        # 5. Đồng bộ liên kết 2 chiều
        self.write({'th_contract_id': contract.id})
        if contract.th_draft_id != self:
            contract.write({'th_draft_id': self.id})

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
        """Khôi phục phiếu soạn về Dự thảo khi bị từ chối để chỉnh sửa."""
        self.ensure_one()
        if self.state not in ['refused', 'cancel']:
            raise UserError(_('Chỉ có thể sửa lại khi phiếu soạn ở trạng thái Bị từ chối hoặc Đã hủy.'))
        self._clear_approval_activities()
        self.th_approver_ids.write({
            'th_status': 'new',
            'th_approved_date': False,
        })
        self.write({'state': 'draft'})
        self.message_post(
            body=_("Người dùng <b>%s</b> đã chuyển phiếu soạn hợp đồng về trạng thái Dự thảo để điều chỉnh lại.") % self.env.user.name,
            message_type='comment',
            subtype_xmlid='mail.mt_note'
        )

    def action_open_contract_editor(self):
        """Mở cửa sổ đổi hợp đồng CTV từ mẫu."""
        self.ensure_one()
        if not self.th_contract_html:
            self.action_render_from_template()
        return {
            'name': _('Đổi hợp đồng CTV'),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.editor.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_th_draft_id': self.id,
                'default_th_body_html': self.th_contract_html,
            }
        }

    def action_preview_contract_pdf(self):
        """Mở cửa sổ xem trước hợp đồng trực quan dạng modal A4 hoặc PDF xuất từ Word."""
        self.ensure_one()
        if self.th_docx_override_file or self.th_template_mode == 'docx':
            if not self.th_docx_override_file and not self.th_docx_rendered_file:
                self.action_render_from_template()
            active_docx_b64 = self.th_docx_override_file or self.th_docx_rendered_file
            custom_lo = self.env['ir.config_parameter'].sudo().get_param('th_collaborator.libreoffice_path')
            if active_docx_b64 and th_docx_helper.find_libreoffice_binary(custom_lo):
                pdf_bytes = th_docx_helper.convert_docx_to_pdf(base64.b64decode(active_docx_b64), custom_lo)
                att = self.env['ir.attachment'].create({
                    'name': f'Xem_truoc_{self.th_code or self.id}.pdf',
                    'type': 'binary',
                    'datas': base64.b64encode(pdf_bytes),
                    'mimetype': 'application/pdf',
                    'res_model': self._name,
                    'res_id': self.id,
                })
                return {
                    'type': 'ir.actions.act_url',
                    'url': f'/web/content/{att.id}?download=false',
                    'target': 'new',
                }
            html_content = th_docx_helper.extract_docx_preview_html(base64.b64decode(active_docx_b64)) if active_docx_b64 else ''
        else:
            if not self.th_contract_html:
                self.action_render_from_template()
            html_content = self.th_contract_html

        if not html_content:
            raise UserError(_('Phiếu soạn "%s" chưa có nội dung văn bản để xem trước.') % (self.name or self.th_code))

        preview_url = f'/report/html/th_collaborator.report_contract_document/{self.id}'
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
