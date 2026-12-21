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
    th_signing_batch_id = fields.Many2one(
        'th.collaborator.signing.batch',
        string='Đợt ký hợp đồng',
        help='Tùy chọn gắn phiếu soạn vào đợt ký để theo dõi và phê duyệt theo đợt.'
    )
    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile',
        string='Cộng tác viên',
        required=True,
        domain="[('th_profile_level', '=', 'L4')]",
        help='Chỉ các cộng tác viên đã đạt cấp độ L4 mới đủ điều kiện tạo hợp đồng.'
    )
    th_department_id = fields.Many2one(
        'th.collaborator.department',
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
            if self.th_contract_id.th_contract_date:
                self.th_contract_date = self.th_contract_id.th_contract_date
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
        """Tự động chọn Mẫu hợp đồng nếu Loại hợp đồng chỉ có 1 mẫu đang áp dụng; ngược lại đặt lại để người dùng chọn."""
        if not self.th_contract_type_id:
            self.th_contract_template_id = False
            return
        templates = self.env['th.collaborator.contract.template'].search([
            ('state', '=', 'approved'),
            ('th_contract_type_id', '=', self.th_contract_type_id.id),
        ])
        if len(templates) == 1:
            self.th_contract_template_id = templates[0]
        elif self.th_contract_template_id and self.th_contract_template_id.th_contract_type_id != self.th_contract_type_id:
            self.th_contract_template_id = False

    def action_confirm_create(self):
        """Xác nhận tạo phiếu soạn hợp đồng, kiểm tra đủ hồ sơ bắt buộc và trộn dữ liệu từ mẫu."""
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

        if self.th_contract_type_id not in collab.th_contract_type_ids:
            raise UserError(_(
                'Hồ sơ "%s" chưa được gắn loại hợp đồng "%s". '
                'Vui lòng đưa hồ sơ về Level 1 để bổ sung loại hợp đồng và duyệt lại lên Level 4.'
            ) % (collab.name, self.th_contract_type_id.name))

        missing_all = collab._th_get_missing_required_up_to_level('L4', contract_types=self.th_contract_type_id)
        if missing_all:
            raise UserError(_(
                'Hồ sơ của "%s" chưa đầy đủ thông tin/tài liệu bắt buộc cho loại hợp đồng "%s":\n- %s'
            ) % (collab.name, self.th_contract_type_id.name, '\n- '.join(missing_all)))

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
                'th_contract_date': self.th_contract_date,
                'date_start': self.date_start,
                'date_end': self.date_end,
            })
        else:
            contract = False
            base_code = self.env['ir.sequence'].next_by_code('th.collaborator.contract.code') or f"HDCTV-{collab.id}"
            contract_code = base_code
            suffix = 1
            while (
                self.env['th.collaborator.contract'].sudo().search_count([('th_code', '=', contract_code)])
                or self.env['th.collaborator.contract.draft'].sudo().search_count([('th_code', '=', contract_code)])
            ):
                contract_code = f"{base_code}-{suffix}"
                suffix += 1
            draft_name = f"Soạn HĐ CTV {self.th_contract_template_id.name} - {collab.name} ({contract_code})"

        draft_vals = {
            'name': draft_name,
            'th_code': contract.th_code if contract else contract_code,
            'th_collaborator_id': collab.id,
            'th_department_id': collab.th_department_id.id if collab.th_department_id else False,
            'th_contract_template_id': self.th_contract_template_id.id,
            'th_contract_type_ids': contract_type_cmds,
            'th_contract_date': self.th_contract_date,
            'date_start': self.date_start,
            'date_end': self.date_end,
            'th_contract_id': contract.id if contract else False,
            'th_signing_batch_id': self.th_signing_batch_id.id if self.th_signing_batch_id else False,
            'state': 'draft',
        }
        draft = self.env['th.collaborator.contract.draft'].create(draft_vals)
        if contract:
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
