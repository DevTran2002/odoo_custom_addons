# -*- coding: utf-8 -*-
import re
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class ThCollaboratorContractEditorWizard(models.TransientModel):
    _name = 'th.collaborator.contract.editor.wizard'
    _description = 'Cửa sổ đổi hợp đồng CTV'

    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft',
        string='Phiếu soạn hợp đồng',
        ondelete='cascade',
    )
    th_contract_id = fields.Many2one(
        'th.collaborator.contract',
        string='Hợp đồng',
        ondelete='cascade',
    )
    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template',
        string='Mẫu hợp đồng',
        domain="[('active', '=', True)]",
    )
    th_contract_html = fields.Html(
        string='Nội dung văn bản hợp đồng',
        sanitize=False,
    )
    th_is_locked = fields.Boolean(
        string='Đã khóa nội dung',
        default=False,
    )

    @api.model
    def default_get(self, fields_list):
        """Khởi tạo dữ liệu ban đầu cho wizard soạn thảo từ draft hoặc hợp đồng."""
        res = super(ThCollaboratorContractEditorWizard, self).default_get(fields_list)
        draft_id = self.env.context.get('default_th_draft_id')
        if not draft_id and self.env.context.get('active_model') == 'th.collaborator.contract.draft':
            draft_id = self.env.context.get('active_id')

        if draft_id:
            draft = self.env['th.collaborator.contract.draft'].browse(draft_id)
            if draft.exists():
                res['th_draft_id'] = draft.id
                res['th_contract_template_id'] = draft.th_contract_template_id.id if draft.th_contract_template_id else False
                res['th_contract_html'] = draft.th_contract_html or (draft.th_contract_template_id.body_html if draft.th_contract_template_id else '')
                res['th_is_locked'] = draft.state in ['approved', 'cancel']
                return res

        contract_id = self.env.context.get('default_th_contract_id') or self.env.context.get('active_id')
        if contract_id:
            contract = self.env['th.collaborator.contract'].browse(contract_id)
            if contract.exists():
                res['th_contract_id'] = contract.id
                res['th_contract_template_id'] = contract.th_contract_template_id.id if contract.th_contract_template_id else False
                res['th_contract_html'] = contract.th_contract_html or (contract.th_contract_template_id.body_html if contract.th_contract_template_id else '')
                res['th_is_locked'] = getattr(contract, 'th_is_locked', False)
        return res

    def action_render_from_template(self):
        """Trộn dữ liệu CTV vào mẫu hợp đồng đã chọn và cập nhật vào khung soạn thảo."""
        self.ensure_one()
        if self.th_is_locked:
            raise UserError(_('Nội dung hợp đồng đang bị khóa. Vui lòng bấm "Mở khóa sửa đổi" trước khi áp dụng mẫu mới.'))
        if not self.th_contract_template_id:
            raise UserError(_('Vui lòng chọn Mẫu hợp đồng trước khi thực hiện trộn dữ liệu.'))
        if self.th_contract_template_id.th_template_mode == 'docx':
            if not (self.th_contract_template_id.th_docx_mapped_file or self.th_contract_template_id.th_docx_file):
                raise UserError(_('Mẫu hợp đồng "%s" chưa có tệp Word (.docx).') % self.th_contract_template_id.name)
        elif not self.th_contract_template_id.body_html:
            raise UserError(_('Mẫu hợp đồng "%s" chưa có nội dung văn bản mẫu.') % self.th_contract_template_id.name)

        if self.th_draft_id:
            self.th_draft_id.th_contract_template_id = self.th_contract_template_id
            self.th_draft_id.action_render_from_template()
            self.th_draft_id.action_generate_approvers()
            self.th_contract_html = self.th_draft_id.th_contract_html
        elif self.th_contract_id:
            raise UserError(_('Không thể trộn lại mẫu trên bản ghi Hợp đồng chính thức. Việc trộn mẫu chỉ thực hiện trên Phiếu soạn hợp đồng.'))

        title = self.th_draft_id.name if self.th_draft_id else (self.th_contract_id.name if self.th_contract_id else '')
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
        """Lưu nội dung đã soạn thảo vào bản ghi draft hoặc hợp đồng và đóng popup."""
        self.ensure_one()
        if self.th_draft_id:
            self.th_draft_id.write({
                'th_contract_template_id': self.th_contract_template_id.id if self.th_contract_template_id else False,
                'th_contract_html': self.th_contract_html,
            })
        elif self.th_contract_id:
            self.th_contract_id.write({
                'th_contract_template_id': self.th_contract_template_id.id if self.th_contract_template_id else False,
                'th_contract_html': self.th_contract_html,
                'th_is_locked': self.th_is_locked,
            })
        return {'type': 'ir.actions.act_window_close'}

    def action_save_and_preview(self):
        """Lưu nội dung và mở ngay cửa sổ xem trước PDF."""
        self.ensure_one()
        if self.th_draft_id:
            self.th_draft_id.write({
                'th_contract_template_id': self.th_contract_template_id.id if self.th_contract_template_id else False,
                'th_contract_html': self.th_contract_html,
            })
            return self.th_draft_id.action_preview_contract_pdf()
        elif self.th_contract_id:
            self.th_contract_id.write({
                'th_contract_template_id': self.th_contract_template_id.id if self.th_contract_template_id else False,
                'th_contract_html': self.th_contract_html,
                'th_is_locked': self.th_is_locked,
            })
            return self.th_contract_id.action_preview_contract_pdf()
