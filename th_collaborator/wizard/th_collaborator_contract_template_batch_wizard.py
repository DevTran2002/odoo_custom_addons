# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class ThCollaboratorContractTemplateBatchWizard(models.TransientModel):
    """Wizard hỗ trợ soạn hợp đồng hàng loạt từ mẫu cho danh sách Cộng tác viên (F2.1 & F2.2)."""
    _name = 'th.collaborator.contract.template.batch.wizard'
    _description = 'Soạn hợp đồng hàng loạt từ mẫu'

    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template',
        string='Mẫu hợp đồng áp dụng',
        required=True,
        domain=[('state', '=', 'approved')],
        help='Chỉ các mẫu hợp đồng đang ở trạng thái Đang áp dụng mới có thể sử dụng.'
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
    th_auto_generate_pdf = fields.Boolean(
        string='Tự động xuất tệp PDF chính thức',
        default=True,
        help='Tự động kết xuất file PDF sau khi trộn dữ liệu và khóa nội dung để sẵn sàng gửi duyệt.'
    )
    th_contract_ids = fields.Many2many(
        'th.collaborator.contract',
        'th_collaborator_contract_template_batch_contract_rel',
        'th_wizard_id', 'th_contract_id',
        string='Danh sách hợp đồng áp dụng'
    )
    th_total_selected = fields.Integer(
        string='Tổng số HĐ đã chọn',
        compute='_compute_counts'
    )
    th_total_eligible = fields.Integer(
        string='Số HĐ đủ điều kiện (Dự thảo & CTV đạt L4)',
        compute='_compute_counts'
    )

    @api.model
    def default_get(self, fields_list):
        """Khởi tạo danh sách hợp đồng được chọn từ giao diện danh sách."""
        res = super().default_get(fields_list)
        active_model = self.env.context.get('active_model')
        active_ids = self.env.context.get('active_ids')
        if active_model == 'th.collaborator.contract' and active_ids:
            res['th_contract_ids'] = [fields.Command.set(active_ids)]
        return res

    @api.depends('th_contract_ids', 'th_contract_ids.state', 'th_contract_ids.th_collaborator_id.th_profile_level')
    def _compute_counts(self):
        """Tính toán tổng số hợp đồng đã chọn và số lượng đủ điều kiện soạn thảo."""
        for rec in self:
            rec.th_total_selected = len(rec.th_contract_ids)
            rec.th_total_eligible = len(rec.th_contract_ids.filtered(
                lambda c: c.state == 'draft' and c.th_collaborator_id.th_profile_level == 'L4'
            ))

    def action_apply(self):
        """Thực hiện trộn dữ liệu từ mẫu và kết xuất PDF hàng loạt."""
        self.ensure_one()
        if not self.th_contract_ids:
            raise UserError(_('Vui lòng chọn ít nhất một bản ghi hợp đồng để thực hiện.'))

        if self.date_end < self.date_start:
            raise UserError(_('Ngày kết thúc hiệu lực không được nhỏ hơn ngày bắt đầu hiệu lực.'))

        success_count = 0
        skipped_records = []
        state_selection = dict(self.env['th.collaborator.contract']._fields['state'].selection)

        for contract in self.th_contract_ids:
            collab = contract.th_collaborator_id
            collab_name = collab.name or _('Chưa rõ CTV')
            contract_ref = contract.th_code or contract.name

            # Kiểm tra trạng thái hợp đồng phải ở dự thảo
            if contract.state != 'draft':
                state_label = state_selection.get(contract.state, contract.state)
                skipped_records.append((contract, _('Đang ở trạng thái "%s" (chỉ soạn từ Dự thảo)') % state_label))
                continue

            # Kiểm tra điều kiện hồ sơ CTV đạt chuẩn L4 theo quy trình QT01 Ver 6
            if collab.th_profile_level != 'L4':
                level_label = dict(collab._fields['th_profile_level'].selection).get(collab.th_profile_level, collab.th_profile_level)
                skipped_records.append((contract, _('Hồ sơ CTV chưa đạt mức L4 (hiện tại: %s)') % level_label))
                continue

            try:
                # Cập nhật thông tin chung
                contract.write({
                    'th_contract_template_id': self.th_contract_template_id.id,
                    'date_start': self.date_start,
                    'date_end': self.date_end,
                })
                # Trộn dữ liệu từ mẫu
                contract.action_render_from_template()

                # Tự động kết xuất PDF nếu có cấu hình
                if self.th_auto_generate_pdf:
                    contract.action_generate_contract_pdf()

                success_count += 1
            except Exception as e:
                _logger.exception('Lỗi khi soạn hợp đồng hàng loạt cho ID %s: %s', contract.id, str(e))
                skipped_records.append((contract, str(e)))

        # Tạo thông báo tóm tắt
        summary_lines = [
            _('Đã soạn hợp đồng thành công cho %s/%s hồ sơ đã chọn.') % (success_count, len(self.th_contract_ids))
        ]
        if skipped_records:
            summary_lines.append(_('\nDanh sách bản ghi bị bỏ qua (%s):') % len(skipped_records))
            summary_lines.append(
                self.env['th.collaborator.contract']._format_batch_skip_lines(skipped_records, limit=10)
            )

        _logger.info(
            'Soạn hợp đồng hàng loạt hoàn tất: thành công %s, bỏ qua %s (người thực hiện: %s)',
            success_count, len(skipped_records), self.env.user.login
        )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Soạn hợp đồng hàng loạt từ mẫu'),
                'message': '\n'.join(summary_lines),
                'type': 'warning' if skipped_records else 'success',
                'sticky': bool(skipped_records),
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }
