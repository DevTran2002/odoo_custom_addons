# -*- coding: utf-8 -*-
from markupsafe import escape
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class ThCollaboratorContractCreateWizard(models.TransientModel):
    """Wizard hỗ trợ khởi tạo nhanh phiếu soạn hợp đồng CTV từ mẫu văn bản."""
    _name = 'th.collaborator.contract.create.wizard'
    _description = 'Khởi tạo phiếu soạn hợp đồng từ mẫu'

    th_contract_id = fields.Many2one(
        'th.collaborator.contract',
        string='Hợp đồng áp dụng (nếu đã tạo trước)',
        domain="[('th_collaborator_id', '=?', th_collaborator_id), ('state', '=', 'draft'), ('th_draft_id', '=', False)]",
        help='Chọn hợp đồng đã import hoặc tạo trước đó để khớp đúng hợp đồng cần soạn thảo.'
    )
    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile',
        string='Cộng tác viên',
        required=True,
        domain="[('th_profile_level', '=', 'L4')]",
        help='Chỉ các cộng tác viên đã đạt cấp độ L4 mới đủ điều kiện tạo hợp đồng.'
    )
    th_department_id = fields.Many2one(
        'hr.department',
        string='Phòng ban phụ trách',
        related='th_collaborator_id.th_department_id',
        readonly=True
    )
    th_phone = fields.Char(
        string='Số điện thoại',
        related='th_collaborator_id.th_phone',
        readonly=True
    )
    th_email = fields.Char(
        string='Email',
        related='th_collaborator_id.th_email',
        readonly=True
    )
    th_contract_type_id = fields.Many2one(
        'th.collaborator.contract.type',
        string='Loại hợp đồng',
        required=True,
        help='Chọn loại hợp đồng cần lập để lọc danh sách mẫu hợp đồng tương ứng.'
    )
    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template',
        string='Mẫu hợp đồng áp dụng',
        required=True,
        domain="[('state', '=', 'approved'), ('th_contract_type_id', '=', th_contract_type_id)]",
        help='Chọn mẫu hợp đồng đang áp dụng thuộc loại hợp đồng đã chọn.'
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

    @api.onchange('th_contract_id')
    def _onchange_contract_id(self):
        """Khi chọn hợp đồng có sẵn, tự động điền các thông tin từ hợp đồng đó."""
        if self.th_contract_id:
            if not self.th_collaborator_id:
                self.th_collaborator_id = self.th_contract_id.th_collaborator_id
            if self.th_contract_id.th_contract_type_ids:
                self.th_contract_type_id = self.th_contract_id.th_contract_type_ids[:1]
            elif self.th_contract_id.th_contract_template_id and self.th_contract_id.th_contract_template_id.th_contract_type_id:
                self.th_contract_type_id = self.th_contract_id.th_contract_template_id.th_contract_type_id
            if self.th_contract_id.th_contract_template_id and (
                not self.th_contract_type_id
                or self.th_contract_id.th_contract_template_id.th_contract_type_id == self.th_contract_type_id
            ):
                self.th_contract_template_id = self.th_contract_id.th_contract_template_id
            if self.th_contract_id.date_start:
                self.date_start = self.th_contract_id.date_start
            if self.th_contract_id.date_end:
                self.date_end = self.th_contract_id.date_end

    @api.onchange('th_collaborator_id')
    def _onchange_collaborator_id(self):
        """Khi thay đổi CTV, làm mới hợp đồng đang chọn nếu không thuộc CTV này."""
        if self.th_contract_id and self.th_contract_id.th_collaborator_id != self.th_collaborator_id:
            self.th_contract_id = False

    @api.onchange('th_contract_type_id')
    def _onchange_contract_type_id(self):
        """Khi thay đổi Loại hợp đồng, đặt lại Mẫu hợp đồng nếu không thuộc loại đã chọn."""
        if self.th_contract_template_id and self.th_contract_template_id.th_contract_type_id != self.th_contract_type_id:
            self.th_contract_template_id = False

    def action_confirm_create(self):
        """Xác nhận tạo phiếu soạn hợp đồng, trộn dữ liệu từ mẫu và mở giao diện soạn thảo full layout."""
        self.ensure_one()
        collab = self.th_collaborator_id
        if not collab:
            raise UserError(_('Vui lòng chọn Cộng tác viên cần lập hợp đồng.'))

        if collab.th_profile_level != 'L4':
            raise UserError(_('Cộng tác viên "%s" chưa đạt cấp độ L4 để tạo hợp đồng.') % collab.name)

        if not self.th_contract_type_id:
            raise UserError(_('Vui lòng chọn Loại hợp đồng.'))

        if not self.th_contract_template_id:
            raise UserError(_('Vui lòng chọn Mẫu hợp đồng áp dụng.'))

        if self.th_contract_template_id.th_contract_type_id != self.th_contract_type_id:
            raise UserError(_('Mẫu hợp đồng "%s" không thuộc Loại hợp đồng "%s".') % (
                self.th_contract_template_id.name, self.th_contract_type_id.name
            ))

        if self.date_start and self.date_end and self.date_start > self.date_end:
            raise UserError(_('Ngày kết thúc phải lớn hơn hoặc bằng ngày bắt đầu hiệu lực.'))

        contract_type_cmds = [(6, 0, [self.th_contract_type_id.id])]

        if self.th_contract_id:
            contract = self.th_contract_id
            if contract.state != 'draft':
                raise UserError(_('Chỉ được phép tạo phiếu soạn cho hợp đồng đang ở trạng thái Dự thảo.'))
            if contract.th_draft_id:
                raise UserError(_('Hợp đồng "%s" đã gắn với phiếu soạn thảo "%s".') % (contract.name, contract.th_draft_id.name))
            contract_code = contract.th_code or f"HDCTV-{collab.id}"
            draft_name = f"Soạn HĐ CTV {self.th_contract_template_id.name} - {collab.name} ({contract_code})"
            contract.write({
                'th_contract_template_id': self.th_contract_template_id.id,
                'th_contract_type_ids': contract_type_cmds,
                'date_start': self.date_start,
                'date_end': self.date_end,
            })
        else:
            base_code = self.env['ir.sequence'].next_by_code('th.collaborator.contract.code') or f"HDCTV-{collab.id}"
            contract_code = base_code
            suffix = 1
            while self.env['th.collaborator.contract'].search_count([('th_code', '=', contract_code)]):
                contract_code = f"{base_code}-{suffix}"
                suffix += 1

            draft_name = f"Soạn HĐ CTV {self.th_contract_template_id.name} - {collab.name} ({contract_code})"
            contract_vals = {
                'name': f"HĐ CTV - {collab.name}",
                'th_code': contract_code,
                'th_collaborator_id': collab.id,
                'th_department_id': collab.th_department_id.id if collab.th_department_id else False,
                'th_contract_template_id': self.th_contract_template_id.id,
                'th_contract_type_ids': contract_type_cmds,
                'date_start': self.date_start,
                'date_end': self.date_end,
                'state': 'draft',
            }
            contract = self.env['th.collaborator.contract'].create(contract_vals)

        draft_vals = {
            'name': draft_name,
            'th_code': contract.th_code or contract_code,
            'th_collaborator_id': collab.id,
            'th_department_id': collab.th_department_id.id if collab.th_department_id else False,
            'th_contract_template_id': self.th_contract_template_id.id,
            'th_contract_type_ids': contract_type_cmds,
            'date_start': self.date_start,
            'date_end': self.date_end,
            'th_contract_id': contract.id,
            'state': 'draft',
        }
        draft = self.env['th.collaborator.contract.draft'].create(draft_vals)
        contract.message_post(
            body=_("Đã khởi tạo phiếu soạn thảo hợp đồng <b>%s</b> từ mẫu <b>%s</b>.") % (
                escape(draft.name or ''), escape(self.th_contract_template_id.name or '')
            )
        )

        return {
            'name': _('Phiếu soạn hợp đồng CTV - %s') % (collab.name or ''),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.draft',
            'res_id': draft.id,
            'view_mode': 'form',
            'target': 'current',
        }
