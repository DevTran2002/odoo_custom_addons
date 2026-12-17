# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ThCollaboratorContractTemplateBatchWizard(models.TransientModel):
    """Wizard hỗ trợ soạn hợp đồng hàng loạt từ mẫu cho CTV đạt Level 4."""
    _name = 'th.collaborator.contract.template.batch.wizard'
    _description = 'Soạn hợp đồng hàng loạt từ mẫu'

    th_source_model = fields.Selection([
        ('draft', 'Từ Phiếu soạn hợp đồng'),
        ('profile', 'Từ Hồ sơ Cộng tác viên'),
    ], string='Nguồn thực hiện', default='profile')

    th_signing_batch_id = fields.Many2one(
        'th.collaborator.signing.batch',
        string='Đợt ký hợp đồng',
        help='Gắn các phiếu soạn hợp đồng vừa tạo vào đợt ký đã chọn.'
    )
    th_contract_type_id = fields.Many2one(
        'th.collaborator.contract.type',
        string='Loại hợp đồng',
        help='Chọn loại hợp đồng để hệ thống lọc và tự động xác định mẫu tương ứng.'
    )
    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template',
        string='Mẫu hợp đồng áp dụng',
        required=True,
        domain="[('state', '=', 'approved'), ('th_contract_type_id', '=?', th_contract_type_id)]",
        help='Chỉ các mẫu hợp đồng đang ở trạng thái Đang áp dụng mới có thể sử dụng.'
    )
    th_department_id = fields.Many2one(
        'hr.department',
        string='Lọc theo phòng ban',
        help='Tùy chọn lọc CTV theo phòng ban cụ thể.'
    )
    date_start = fields.Date(
        string='Ngày bắt đầu hiệu lực',
        required=True,
        default=fields.Date.context_today
    )
    date_end = fields.Date(
        string='Ngày kết thúc hiệu lực',
        required=True
    )
    th_auto_submit_approval = fields.Boolean(
        string='Tự động kích hoạt quy trình duyệt 3 cấp',
        default=True,
        help='Sau khi trộn dữ liệu và sinh danh sách người duyệt theo phòng ban, tự động chuyển sang Chờ duyệt.'
    )
    th_draft_ids = fields.Many2many(
        'th.collaborator.contract.draft',
        'th_collaborator_contract_template_batch_draft_rel',
        'th_wizard_id', 'th_draft_id',
        string='Danh sách phiếu soạn áp dụng'
    )
    th_collaborator_ids = fields.Many2many(
        'th.collaborator.profile',
        'th_collaborator_contract_template_batch_profile_rel',
        'th_wizard_id', 'th_profile_id',
        string='Danh sách CTV áp dụng',
        domain=[('th_profile_level', '=', 'L4')]
    )
    th_total_selected = fields.Integer(
        string='Tổng số đã chọn',
        compute='_compute_counts'
    )
    th_total_eligible = fields.Integer(
        string='Số lượng đủ điều kiện',
        compute='_compute_counts'
    )

    @api.model
    def default_get(self, fields_list):
        """Khởi tạo danh sách từ ngữ cảnh gọi action."""
        res = super().default_get(fields_list)
        active_model = self.env.context.get('active_model')
        active_ids = self.env.context.get('active_ids')
        if active_model == 'th.collaborator.contract.draft' and active_ids:
            res['th_source_model'] = 'draft'
            res['th_draft_ids'] = [fields.Command.set(active_ids)]
        elif active_model == 'th.collaborator.profile' and active_ids:
            res['th_source_model'] = 'profile'
            res['th_collaborator_ids'] = [fields.Command.set(active_ids)]
        return res

    @api.onchange('th_contract_type_id')
    def _onchange_contract_type_id(self):
        """Tự động điền mẫu hợp đồng nếu loại đã chọn chỉ có đúng 1 mẫu đang áp dụng."""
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

    @api.depends(
        'th_source_model', 'th_department_id', 'th_draft_ids', 'th_collaborator_ids',
        'th_draft_ids.state', 'th_draft_ids.th_department_id',
        'th_collaborator_ids.th_profile_level', 'th_collaborator_ids.th_department_id',
    )
    def _compute_counts(self):
        """Tính toán tổng số lượng được chọn và số lượng đạt điều kiện sau lọc phòng ban."""
        for rec in self:
            if rec.th_source_model == 'profile':
                profiles = rec.th_collaborator_ids
                if rec.th_department_id:
                    profiles = profiles.filtered(lambda p: p.th_department_id == rec.th_department_id)
                rec.th_total_selected = len(profiles)
                rec.th_total_eligible = len(profiles.filtered(lambda p: p.th_profile_level == 'L4'))
            else:
                drafts = rec.th_draft_ids
                if rec.th_department_id:
                    drafts = drafts.filtered(lambda d: d.th_department_id == rec.th_department_id)
                rec.th_total_selected = len(drafts)
                rec.th_total_eligible = len(drafts.filtered(lambda d: d.state in ('draft', 'refused')))

    def action_apply(self):
        """Thực hiện tạo phiếu soạn hợp đồng hoặc trộn dữ liệu từ mẫu hàng loạt kèm ma trận phê duyệt 3 cấp."""
        self.ensure_one()
        if self.date_end < self.date_start:
            raise UserError(_('Ngày kết thúc hiệu lực không được nhỏ hơn ngày bắt đầu hiệu lực.'))
        if not self.th_contract_template_id.th_contract_type_id:
            raise UserError(_('Mẫu hợp đồng "%s" chưa gắn Loại hợp đồng. Vui lòng cập nhật trước khi chạy hàng loạt.') % self.th_contract_template_id.name)

        success_count = 0
        skipped_records = []
        created_draft_ids = []

        if self.th_source_model == 'profile':
            if not self.th_collaborator_ids:
                raise UserError(_('Vui lòng chọn ít nhất một Cộng tác viên để tạo hợp đồng.'))

            profiles = self.th_collaborator_ids
            if self.th_department_id:
                profiles = profiles.filtered(lambda p: p.th_department_id == self.th_department_id)

            for collab in profiles:
                if collab.th_profile_level != 'L4':
                    skipped_records.append((collab, _('Chưa đạt cấp độ L4 (hiện tại: %s)') % collab.th_profile_level))
                    continue

                missing_info = collab._th_get_missing_profile_info_fields()
                missing_docs = collab._th_get_missing_profile_documents()
                if missing_info or missing_docs:
                    skipped_records.append((collab, _('Thiếu thông tin/hồ sơ bắt buộc: %s') % ', '.join(missing_info + missing_docs)))
                    continue

                if not collab.th_department_id:
                    skipped_records.append((collab, _('Chưa được phân bổ Phòng ban phụ trách')))
                    continue

                try:
                    with self.env.cr.savepoint():
                        code_seq = self.env['ir.sequence'].next_by_code('th.collaborator.contract.code') or f"HDCTV-{collab.th_sequence or collab.id}"
                        draft_vals = {
                            'name': f"Soạn HĐ CTV {self.th_contract_template_id.name} - {collab.name}",
                            'th_code': code_seq,
                            'th_collaborator_id': collab.id,
                            'th_department_id': collab.th_department_id.id,
                            'th_contract_template_id': self.th_contract_template_id.id,
                            'th_contract_type_ids': [fields.Command.set([self.th_contract_template_id.th_contract_type_id.id])],
                            'th_signing_batch_id': self.th_signing_batch_id.id if self.th_signing_batch_id else False,
                            'date_start': self.date_start,
                            'date_end': self.date_end,
                            'state': 'draft',
                        }
                        draft = self.env['th.collaborator.contract.draft'].create(draft_vals)
                        if self.th_auto_submit_approval:
                            draft.action_submit_for_approval()

                        success_count += 1
                        created_draft_ids.append(draft.id)
                except Exception as e:
                    _logger.warning('Lỗi khi soạn hợp đồng hàng loạt cho CTV ID %s: %s', collab.id, repr(e)[:300])
                    skipped_records.append((collab, str(e)))

        else:
            if not self.th_draft_ids:
                raise UserError(_('Vui lòng chọn ít nhất một bản ghi phiếu soạn hợp đồng để thực hiện.'))

            drafts = self.th_draft_ids
            if self.th_department_id:
                drafts = drafts.filtered(lambda d: d.th_department_id == self.th_department_id)

            for draft in drafts:
                if draft.state not in ('draft', 'refused'):
                    skipped_records.append((draft, _('Đang ở trạng thái "%s" (chỉ áp dụng cho Dự thảo hoặc Bị từ chối)') % draft.state))
                    continue

                try:
                    with self.env.cr.savepoint():
                        draft.write({
                            'th_contract_template_id': self.th_contract_template_id.id,
                            'date_start': self.date_start,
                            'date_end': self.date_end,
                        })
                        draft.action_render_from_template()
                        draft.action_generate_approvers()

                        if self.th_auto_submit_approval:
                            draft.action_submit_for_approval()

                        success_count += 1
                        created_draft_ids.append(draft.id)
                except Exception as e:
                    _logger.warning('Lỗi khi trộn lại phiếu soạn hợp đồng ID %s: %s', draft.id, repr(e)[:300])
                    skipped_records.append((draft, str(e)))

        summary_lines = [
            _('Đã xử lý thành công %s hồ sơ.') % success_count
        ]
        if skipped_records:
            summary_lines.append(_('\nDanh sách bỏ qua (%s):') % len(skipped_records))
            for item, reason in skipped_records[:10]:
                item_name = getattr(item, 'name', str(item))
                summary_lines.append(f"- {item_name}: {reason}")

        if created_draft_ids:
            list_action = {
                'name': _('Phiếu soạn hợp đồng vừa tạo / xử lý hàng loạt'),
                'type': 'ir.actions.act_window',
                'res_model': 'th.collaborator.contract.draft',
                'view_mode': 'tree,form',
                'domain': [('id', 'in', created_draft_ids)],
            }
            if skipped_records:
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Hoàn tất một phần (%s bỏ qua)') % len(skipped_records),
                        'message': '\n'.join(summary_lines),
                        'type': 'warning',
                        'sticky': True,
                        'next': list_action,
                    },
                }
            return list_action

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Xử lý soạn hợp đồng hàng loạt từ mẫu'),
                'message': '\n'.join(summary_lines),
                'type': 'warning' if (skipped_records or success_count == 0) else 'success',
                'sticky': bool(skipped_records or success_count == 0),
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }
