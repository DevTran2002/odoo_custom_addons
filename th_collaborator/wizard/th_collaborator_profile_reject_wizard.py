# -*- coding: utf-8 -*-
from markupsafe import escape
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError


class ThCollaboratorProfileRejectWizard(models.TransientModel):
    """Wizard nhập lý do từ chối hồ sơ cá nhân hợp tác ở bước kiểm tra L2/L3."""
    _name = 'th.collaborator.profile.reject.wizard'
    _description = 'Từ chối hồ sơ cá nhân hợp tác'

    th_collaborator_id = fields.Many2one(
        'th.collaborator.profile',
        string='Cá nhân hợp tác',
        readonly=True,
    )
    th_reason = fields.Text(
        string='Lý do từ chối',
        required=True,
        help='Nhập rõ thông tin hoặc hồ sơ chưa đạt để bộ phận phụ trách điều chỉnh lại.',
    )

    @api.model
    def default_get(self, fields_list):
        """Khởi tạo hồ sơ CTV từ context truyền vào."""
        res = super().default_get(fields_list)
        if self.env.context.get('default_th_collaborator_id'):
            res['th_collaborator_id'] = self.env.context.get('default_th_collaborator_id')
        elif self.env.context.get('active_model') == 'th.collaborator.profile':
            res['th_collaborator_id'] = self.env.context.get('active_id')
        return res

    def action_confirm_reject(self):
        """Xác nhận từ chối hồ sơ, chuyển về Level 1 và lưu lịch sử thay đổi Level."""
        self.ensure_one()
        collab = self.th_collaborator_id
        if not collab:
            raise UserError(_('Không tìm thấy hồ sơ cá nhân hợp tác.'))
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền chuyển hồ sơ về Level 1.'))
        if collab.th_profile_level == 'L4' and not (
            self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')
        ):
            raise AccessError(_('Chỉ Quản lý hợp đồng hoặc Quản trị viên mới có quyền mở khóa hồ sơ Level 4 về Level 1.'))
        if collab.th_profile_level not in ('L2', 'L3', 'L4'):
            raise UserError(_('Chỉ có thể chuyển về Level 1 khi hồ sơ đang ở Level 2, Level 3 hoặc Level 4.'))

        collab.check_access_rights('write')
        collab.check_access_rule('write')

        old_level = collab.th_profile_level
        collab.with_context(th_auto_level_update=True, th_skip_auto_level=True).sudo().write({
            'th_profile_level': 'L1',
        })
        collab.message_post(
            body=_('Hồ sơ đã bị từ chối ở bước kiểm tra (từ <b>%s</b> về <b>L1</b>) bởi <b>%s</b>.<br/><b>Lý do:</b> %s') % (
                escape(old_level), escape(self.env.user.name or ''), escape(self.th_reason or '')
            ),
            subtype_xmlid='mail.mt_note',
        )
        return {'type': 'ir.actions.act_window_close'}
