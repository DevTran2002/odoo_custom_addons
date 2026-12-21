# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ThCollaboratorContractTemplateBatchWizard(models.TransientModel):
    """Wizard hỗ trợ trộn lại dữ liệu từ mẫu hàng loạt cho các phiếu soạn hợp đồng."""
    _name = 'th.collaborator.contract.template.batch.wizard'
    _description = 'Soạn hợp đồng hàng loạt từ mẫu'

    th_signing_batch_id = fields.Many2one(
        'th.collaborator.signing.batch',
        string='Đợt ký hợp đồng',
        required=True,
        help='Đợt ký hợp đồng sẽ tiếp nhận các phiếu soạn hợp đồng vừa tạo.'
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
    th_contract_date = fields.Date(
        string='Ngày lập hợp đồng',
        required=True,
        default=fields.Date.context_today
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
    th_draft_ids = fields.Many2many(
        'th.collaborator.contract.draft',
        'th_collaborator_contract_template_batch_draft_rel',
        'th_wizard_id', 'th_draft_id',
        string='Danh sách phiếu soạn áp dụng'
    )

    @api.model
    def default_get(self, fields_list):
        """Khởi tạo danh sách phiếu soạn từ ngữ cảnh gọi action."""
        res = super().default_get(fields_list)
        active_model = self.env.context.get('active_model')
        active_ids = self.env.context.get('active_ids')
        if active_model == 'th.collaborator.contract.draft' and active_ids:
            res['th_draft_ids'] = [fields.Command.set(active_ids)]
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

    def action_apply(self):
        """Thực hiện trộn lại dữ liệu từ mẫu hàng loạt cho các phiếu soạn đã chọn."""
        self.ensure_one()
        if self.date_end < self.date_start:
            raise UserError(_('Ngày kết thúc hiệu lực không được nhỏ hơn ngày bắt đầu hiệu lực.'))
        if not self.th_contract_template_id.th_contract_type_id:
            raise UserError(_('Mẫu hợp đồng "%s" chưa gắn Loại hợp đồng. Vui lòng cập nhật trước khi chạy hàng loạt.') % self.th_contract_template_id.name)
        if not self.th_draft_ids:
            raise UserError(_('Vui lòng chọn ít nhất một bản ghi phiếu soạn hợp đồng để thực hiện.'))

        success_count = 0
        skipped_records = []
        created_draft_ids = []

        for draft in self.th_draft_ids:
            if draft.state not in ('draft', 'refused'):
                skipped_records.append((draft, _('Đang ở trạng thái "%s" (chỉ áp dụng cho Dự thảo hoặc Bị từ chối)') % draft.state))
                continue

            try:
                with self.env.cr.savepoint():
                    draft.write({
                        'th_contract_template_id': self.th_contract_template_id.id,
                        'th_signing_batch_id': self.th_signing_batch_id.id,
                        'th_contract_date': self.th_contract_date,
                        'date_start': self.date_start,
                        'date_end': self.date_end,
                        'th_completion_deadline': self.th_signing_batch_id.th_completion_deadline,
                    })
                    draft.action_render_from_template()
                    draft.action_generate_approvers()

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
