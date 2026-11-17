# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class ThCollaboratorContractRejectWizard(models.TransientModel):
    """Wizard tiếp nhận lý do từ chối phê duyệt (cho cả Soạn hợp đồng và Hợp đồng chính thức)."""
    _name = 'th.collaborator.contract.reject.wizard'
    _description = 'Từ chối phê duyệt hợp đồng CTV'

    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft',
        string='Phiếu soạn hợp đồng',
        readonly=True
    )
    th_contract_id = fields.Many2one(
        'th.collaborator.contract',
        string='Hợp đồng',
        readonly=True
    )
    th_reason = fields.Text(
        string='Lý do từ chối',
        required=True,
        help='Nhập chi tiết lý do từ chối để người phụ trách nắm thông tin và điều chỉnh lại.'
    )

    @api.model
    def default_get(self, fields_list):
        """Khởi tạo từ context draft_id hoặc contract_id."""
        res = super(ThCollaboratorContractRejectWizard, self).default_get(fields_list)
        if self.env.context.get('default_th_draft_id'):
            res['th_draft_id'] = self.env.context.get('default_th_draft_id')
        elif self.env.context.get('active_model') == 'th.collaborator.contract.draft':
            res['th_draft_id'] = self.env.context.get('active_id')
        elif self.env.context.get('default_th_contract_id'):
            res['th_contract_id'] = self.env.context.get('default_th_contract_id')
        elif self.env.context.get('active_model') == 'th.collaborator.contract':
            res['th_contract_id'] = self.env.context.get('active_id')
        return res

    def action_confirm_reject(self):
        """Xác nhận từ chối phê duyệt."""
        self.ensure_one()
        current_user = self.env.user

        if self.th_draft_id:
            draft = self.th_draft_id
            if draft.state != 'pending':
                raise UserError(_('Chỉ có thể từ chối khi phiếu soạn đang ở trạng thái "Chờ duyệt".'))

            approver = draft.th_approver_ids.filtered(
                lambda a: a.th_user_id == current_user and a.th_status == 'pending'
            )
            if not approver and self.env.is_superuser():
                approver = draft.th_approver_ids.filtered(lambda a: a.th_status == 'pending')

            if approver:
                approver[:1].write({
                    'th_status': 'refused',
                    'th_approved_date': fields.Datetime.now(),
                    'th_note': self.th_reason,
                })

            other_pending = draft.th_approver_ids.filtered(lambda a: a.th_status == 'pending' and a.id != (approver[:1].id if approver else 0))
            if other_pending:
                other_pending.write({'th_status': 'cancel'})

            remaining = draft.th_approver_ids.filtered(lambda a: a.th_status in ('waiting', 'new'))
            if remaining:
                remaining.write({'th_status': 'cancel'})

            draft.write({
                'state': 'refused',
                'th_reject_reason': self.th_reason,
            })
            draft._clear_approval_activities(
                feedback=_("Phiếu soạn bị từ chối phê duyệt bởi %s: %s") % (current_user.name, self.th_reason)
            )
            draft.message_post(
                body=_(
                    f"Phiếu soạn hợp đồng đã bị từ chối phê duyệt bởi <b>{current_user.name}</b>.<br/>"
                    f"<b>Lý do từ chối:</b> {self.th_reason}"
                )
            )

        elif self.th_contract_id:
            contract = self.th_contract_id
            contract.write({
                'state': 'refused',
                'th_reject_reason': self.th_reason,
            })
            contract.message_post(
                body=_(
                    f"Hợp đồng đã bị Pháp chế từ chối phê duyệt bởi <b>{current_user.name}</b>.<br/>"
                    f"<b>Lý do từ chối:</b> {self.th_reason}"
                )
            )

        return {'type': 'ir.actions.act_window_close'}
