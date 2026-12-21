# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class ThCollaboratorContractEditorWizard(models.TransientModel):
    """Cửa sổ chỉnh sửa nội dung văn bản hợp đồng trên phiếu soạn thảo."""
    _name = 'th.collaborator.contract.editor.wizard'
    _description = 'Cửa sổ đổi hợp đồng CTV'

    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft',
        string='Phiếu soạn hợp đồng',
        ondelete='cascade',
    )
    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template',
        string='Mẫu hợp đồng',
        domain="[('state', '=', 'approved')]",
    )
    th_contract_html = fields.Html(string='Nội dung văn bản hợp đồng')
    th_is_locked = fields.Boolean(string='Đã khóa nội dung', default=False)

    @api.model
    def default_get(self, fields_list):
        """Khởi tạo dữ liệu ban đầu cho wizard soạn thảo từ phiếu soạn hợp đồng."""
        res = super().default_get(fields_list)
        draft_id = self.env.context.get('default_th_draft_id')
        if not draft_id and self.env.context.get('active_model') == 'th.collaborator.contract.draft':
            draft_id = self.env.context.get('active_id')

        if draft_id:
            draft = self.env['th.collaborator.contract.draft'].browse(draft_id)
            if draft.exists():
                res['th_draft_id'] = draft.id
                res['th_contract_template_id'] = draft.th_contract_template_id.id if draft.th_contract_template_id else False
                res['th_contract_html'] = draft.th_contract_html or ''
                res['th_is_locked'] = draft.state not in ('draft', 'refused')
        return res

    def _save_to_draft(self):
        """Lưu mẫu và nội dung HTML hiện tại vào phiếu soạn hợp đồng."""
        self.ensure_one()
        if not self.th_draft_id:
            raise UserError(_('Không tìm thấy phiếu soạn hợp đồng để lưu nội dung.'))
        if self.th_draft_id.state not in ('draft', 'refused'):
            raise UserError(_('Chỉ có thể chỉnh sửa nội dung khi phiếu soạn đang ở trạng thái Dự thảo hoặc Bị từ chối.'))
        self.th_draft_id.write({
            'th_contract_template_id': self.th_contract_template_id.id if self.th_contract_template_id else False,
            'th_contract_html': self.th_contract_html,
        })

    def action_render_from_template(self):
        """Trộn dữ liệu CTV vào mẫu hợp đồng đã chọn và cập nhật vào khung soạn thảo."""
        self.ensure_one()
        if self.th_is_locked or (self.th_draft_id and self.th_draft_id.state not in ('draft', 'refused')):
            raise UserError(_('Nội dung hợp đồng đang bị khóa, không thể áp dụng mẫu mới.'))
        if not self.th_contract_template_id:
            raise UserError(_('Vui lòng chọn Mẫu hợp đồng trước khi thực hiện trộn dữ liệu.'))
        if not (self.th_contract_template_id.th_docx_mapped_file or self.th_contract_template_id.th_docx_file):
            raise UserError(_('Mẫu hợp đồng "%s" chưa có tệp Word (.docx).') % self.th_contract_template_id.name)

        if self.th_draft_id:
            self.th_draft_id.th_contract_template_id = self.th_contract_template_id
            self.th_draft_id.action_render_from_template()
            if self.th_draft_id.state in ('draft', 'refused'):
                self.th_draft_id.action_generate_approvers()
            self.th_contract_html = self.th_draft_id.th_contract_html

        title = self.th_draft_id.name if self.th_draft_id else ''
        return {
            'name': _('Đổi hợp đồng - %s') % title,
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'context': dict(self.env.context, dialog_size='extra-large'),
        }

    def action_save_and_close(self):
        """Lưu nội dung đã soạn thảo vào phiếu soạn hợp đồng và đóng popup."""
        self._save_to_draft()
        return {'type': 'ir.actions.act_window_close'}

    def action_save_and_preview(self):
        """Lưu nội dung đã chỉnh sửa và mở cửa sổ xem trước văn bản."""
        self._save_to_draft()
        return self.th_draft_id.with_context(prefer_edited_html=True).action_preview_contract_pdf()
