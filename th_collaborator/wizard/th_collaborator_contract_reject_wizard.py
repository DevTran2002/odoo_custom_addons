# -*- coding: utf-8 -*-
from markupsafe import escape
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class ThCollaboratorContractRejectWizard(models.TransientModel):
    """Wizard tiếp nhận lý do từ chối phê duyệt phiếu soạn hợp đồng CTV."""
    _name = 'th.collaborator.contract.reject.wizard'
    _description = 'Từ chối phê duyệt hợp đồng CTV'

    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft',
        string='Phiếu soạn hợp đồng',
        readonly=True
    )
    th_reason = fields.Text(
        string='Lý do từ chối',
        required=True,
        help='Nhập chi tiết lý do từ chối để người phụ trách nắm thông tin và điều chỉnh lại.'
    )

    @api.model
    def default_get(self, fields_list):
        """Khởi tạo phiếu soạn từ context truyền vào."""
        res = super().default_get(fields_list)
        if self.env.context.get('default_th_draft_id'):
            res['th_draft_id'] = self.env.context.get('default_th_draft_id')
        elif self.env.context.get('active_model') == 'th.collaborator.contract.draft':
            res['th_draft_id'] = self.env.context.get('active_id')
        return res

    def action_confirm_reject(self):
        """Xác nhận từ chối phê duyệt sau khi kiểm tra đúng người duyệt đang ở lượt pending (dùng sudo hẹp cập nhật các bước liên quan)."""
        self.ensure_one()
        current_user = self.env.user
        draft = self.th_draft_id
        if not draft:
            raise UserError(_('Không tìm thấy phiếu soạn hợp đồng cần từ chối.'))
        if draft.state != 'pending':
            raise UserError(_('Chỉ có thể từ chối khi phiếu soạn đang ở trạng thái "Chờ duyệt".'))

        all_approvers = draft.sudo().th_approver_ids
        approver_su = all_approvers.filtered(
            lambda a: a.th_user_id == current_user and a.th_status == 'pending'
        )
        if not approver_su and self.env.is_superuser():
            approver_su = all_approvers.filtered(lambda a: a.th_status == 'pending')
        if not approver_su:
            raise UserError(_('Bạn không có lượt phê duyệt đang chờ trên phiếu soạn hợp đồng này.'))

        target_approver = approver_su[:1]
        target_approver.write({
            'th_status': 'refused',
            'th_approved_date': fields.Datetime.now(),
            'th_note': self.th_reason,
        })

        other_pending = all_approvers.filtered(
            lambda a: a.th_status == 'pending' and a.id != target_approver.id
        )
        if other_pending:
            other_pending.write({'th_status': 'cancel'})

        remaining = all_approvers.filtered(lambda a: a.th_status in ('waiting', 'new'))
        if remaining:
            remaining.write({'th_status': 'cancel'})

        draft.sudo().write({
            'state': 'refused',
            'th_reject_reason': self.th_reason,
        })
        draft._clear_approval_activities(
            feedback=_("Phiếu soạn bị từ chối phê duyệt bởi %s: %s") % (current_user.name, self.th_reason)
        )
        draft.message_post(
            body=_(
                "Phiếu soạn hợp đồng đã bị từ chối phê duyệt bởi <b>%s</b>.<br/>"
                "<b>Lý do từ chối:</b> %s"
            ) % (escape(current_user.name or ''), escape(self.th_reason or ''))
        )
        return {'type': 'ir.actions.act_window_close'}
