# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command


class ThCollaboratorAddToBatchWizard(models.TransientModel):
    """Wizard thêm nhanh danh sách Cộng tác viên đạt L4 vào Đợt ký hợp đồng."""
    _name = 'th.collaborator.add.to.batch.wizard'
    _description = 'Thêm CTV vào đợt hợp đồng'

    th_signing_batch_id = fields.Many2one(
        'th.collaborator.signing.batch',
        string='Đợt ký hợp đồng',
        required=True,
    )
    th_collaborator_ids = fields.Many2many(
        'th.collaborator.profile',
        'th_collaborator_add_to_batch_profile_rel',
        'th_wizard_id', 'th_profile_id',
        string='Danh sách CTV áp dụng',
        domain=[('th_profile_level', '=', 'L4')],
    )

    @api.model
    def default_get(self, fields_list):
        """Tự động nạp danh sách CTV đạt Level 4 từ các dòng đã chọn trên danh sách."""
        res = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'th.collaborator.profile' and self.env.context.get('active_ids'):
            profiles = self.env['th.collaborator.profile'].browse(self.env.context['active_ids']).exists()
            eligible = profiles.filtered(lambda p: p.th_profile_level == 'L4')
            res['th_collaborator_ids'] = [Command.set(eligible.ids)]
        return res

    def action_confirm_add(self):
        """Thêm các CTV L4 đã chọn vào danh sách CTV áp dụng của Đợt ký."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền thêm CTV vào đợt hợp đồng.'))
        if not self.th_collaborator_ids:
            raise UserError(_('Không có Cộng tác viên nào đạt Level 4 để thêm vào đợt hợp đồng.'))

        invalid = self.th_collaborator_ids.filtered(lambda p: p.th_profile_level != 'L4')
        if invalid:
            raise UserError(_('Chỉ được phép thêm Cộng tác viên đạt Level 4 vào đợt hợp đồng: %s') % ', '.join(invalid.mapped('name')))

        batch = self.th_signing_batch_id
        batch.check_access_rights('write')
        batch.check_access_rule('write')

        existing_ids = set(batch.th_collaborator_ids.ids)
        new_profiles = self.th_collaborator_ids.filtered(lambda p: p.id not in existing_ids)
        if new_profiles:
            batch.write({'th_collaborator_ids': [Command.link(pid) for pid in new_profiles.ids]})

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đã thêm vào đợt hợp đồng'),
                'message': _('Đã thêm %s CTV vào danh sách áp dụng của đợt "%s".') % (len(new_profiles), batch.name),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
