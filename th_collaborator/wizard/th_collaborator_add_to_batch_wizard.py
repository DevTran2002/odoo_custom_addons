# -*- coding: utf-8 -*-
from markupsafe import escape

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
    th_contract_type_id = fields.Many2one(
        'th.collaborator.contract.type',
        string='Loại hợp đồng',
        help='Chọn loại hợp đồng để tự động lọc và điền mẫu hợp đồng áp dụng.',
    )
    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template',
        string='Mẫu hợp đồng áp dụng',
        required=True,
        domain="[('state', '=', 'approved'), ('th_contract_type_id', '=?', th_contract_type_id)]",
    )
    th_contract_date = fields.Date(
        string='Ngày lập hợp đồng',
        required=True,
        default=fields.Date.context_today,
    )
    date_start = fields.Date(
        string='Ngày bắt đầu hiệu lực',
        required=True,
        default=fields.Date.context_today,
    )
    date_end = fields.Date(
        string='Ngày kết thúc hiệu lực',
        required=True,
        default=lambda self: fields.Date.end_of(fields.Date.context_today(self), 'month'),
    )
    th_collaborator_ids = fields.Many2many(
        'th.collaborator.profile',
        'th_collaborator_add_to_batch_profile_rel',
        'th_wizard_id', 'th_profile_id',
        string='Danh sách CTV áp dụng',
        domain="[('th_profile_level', '=', 'L4'), ('id', 'not in', th_existing_collaborator_ids)]",
    )
    th_existing_collaborator_ids = fields.Many2many(
        'th.collaborator.profile',
        compute='_compute_existing_collaborator_ids',
        string='CTV đã có trong đợt',
    )

    @api.model
    def _get_batch_existing_collaborator_ids(self, batch):
        """Trả về tập ID các CTV đã nằm trong danh sách áp dụng hoặc phiếu soạn của đợt."""
        if not batch:
            return set()
        line_collabs = batch.th_collaborator_line_ids.mapped('th_collaborator_id')
        draft_collabs = batch.th_draft_ids.mapped('th_collaborator_id')
        return {p._origin.id or p.id for p in (line_collabs | draft_collabs) if (p._origin.id or p.id)}

    @api.depends(
        'th_signing_batch_id',
        'th_signing_batch_id.th_collaborator_line_ids.th_collaborator_id',
        'th_signing_batch_id.th_draft_ids.th_collaborator_id',
    )
    def _compute_existing_collaborator_ids(self):
        """Lấy danh sách CTV đã tồn tại trong Đợt ký hợp đồng đang chọn để loại khỏi lựa chọn."""
        for rec in self:
            existing_ids = list(self._get_batch_existing_collaborator_ids(rec.th_signing_batch_id))
            rec.th_existing_collaborator_ids = [Command.set(existing_ids)] if existing_ids else [Command.clear()]

    @api.onchange('th_signing_batch_id')
    def _onchange_signing_batch_id(self):
        """Loại bỏ các CTV đã có trong Đợt ký hợp đồng khỏi danh sách áp dụng bên dưới."""
        if not self.th_signing_batch_id:
            return
        existing_ids = self._get_batch_existing_collaborator_ids(self.th_signing_batch_id)
        if existing_ids and self.th_collaborator_ids:
            remaining_ids = [
                p._origin.id or p.id
                for p in self.th_collaborator_ids
                if (p._origin.id or p.id) not in existing_ids
            ]
            self.th_collaborator_ids = [Command.set(remaining_ids)] if remaining_ids else [Command.clear()]

    @api.onchange('th_contract_type_id')
    def _onchange_contract_type_id(self):
        """Tự động điền Mẫu hợp đồng nếu Loại hợp đồng chỉ có 1 mẫu đang áp dụng."""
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

    @api.onchange('th_contract_template_id')
    def _onchange_contract_template_id(self):
        """Tự động điền Loại hợp đồng theo Mẫu hợp đồng đã chọn."""
        if self.th_contract_template_id and self.th_contract_template_id.th_contract_type_id:
            self.th_contract_type_id = self.th_contract_template_id.th_contract_type_id

    @api.model
    def default_get(self, fields_list):
        """Tự động nạp danh sách CTV đạt Level 4 từ các dòng đã chọn trên danh sách."""
        res = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'th.collaborator.profile' and self.env.context.get('active_ids'):
            profiles = self.env['th.collaborator.profile'].browse(self.env.context['active_ids']).exists()
            eligible = profiles.filtered(lambda p: p.th_profile_level == 'L4')
            res['th_collaborator_ids'] = [Command.set(eligible.ids)]
            if eligible and not res.get('th_contract_type_id'):
                first_type = eligible[0].th_contract_type_ids[:1]
                if first_type:
                    res['th_contract_type_id'] = first_type.id
                    templates = self.env['th.collaborator.contract.template'].search([
                        ('state', '=', 'approved'),
                        ('th_contract_type_id', '=', first_type.id),
                    ], limit=2)
                    if len(templates) == 1:
                        res['th_contract_template_id'] = templates[0].id
        return res

    def action_confirm_add(self):
        """Thêm các CTV L4 đã chọn kèm mẫu hợp đồng áp dụng vào Đợt ký; dùng sudo nội bộ để tự bổ sung loại hợp đồng vào hồ sơ L4 khi đã đủ trường bắt buộc."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_officer')):
            raise AccessError(_('Chỉ Nhân viên hợp đồng hoặc Quản lý mới có quyền thêm CTV vào đợt hợp đồng.'))
        if not self.th_collaborator_ids:
            raise UserError(_('Không có Cộng tác viên nào đạt Level 4 để thêm vào đợt hợp đồng.'))
        if self.date_end < self.date_start:
            raise UserError(_('Ngày kết thúc hiệu lực không được nhỏ hơn ngày bắt đầu hiệu lực.'))

        invalid = self.th_collaborator_ids.filtered(lambda p: p.th_profile_level != 'L4')
        if invalid:
            raise UserError(_('Chỉ được phép thêm Cộng tác viên đạt Level 4 vào đợt hợp đồng: %s') % ', '.join(invalid.mapped('name')))

        batch = self.th_signing_batch_id
        batch.check_access_rights('write')
        batch.check_access_rule('write')

        contract_type = self.th_contract_type_id or self.th_contract_template_id.th_contract_type_id
        contract_type_id = contract_type.id if contract_type else False
        for profile in self.th_collaborator_ids:
            missing = profile._th_get_missing_required_up_to_level('L4', contract_types=contract_type)
            if missing:
                raise UserError(_(
                    'Hồ sơ "%s" chưa đủ thông tin bắt buộc của loại hợp đồng "%s". '
                    'Vui lòng đưa hồ sơ về Level 1 để bổ sung:\n- %s'
                ) % (profile.name, contract_type.name if contract_type else '', '\n- '.join(missing)))
        existing_collab_ids = self._get_batch_existing_collaborator_ids(batch)
        line_cmds = []
        added_count = 0
        auto_linked_profiles = self.env['th.collaborator.profile']
        for profile in self.th_collaborator_ids:
            if profile.id in existing_collab_ids:
                continue
            if contract_type and contract_type not in profile.th_contract_type_ids:
                profile.sudo().with_context(th_auto_level_update=True).write({
                    'th_contract_type_ids': [Command.link(contract_type_id)],
                })
                profile.sudo().message_post(
                    body=_('Đã tự động bổ sung loại hợp đồng <b>%s</b> khi thêm vào đợt ký <b>%s</b> bởi <b>%s</b>.') % (
                        escape(contract_type.name or ''),
                        escape(batch.name or ''),
                        escape(self.env.user.name or ''),
                    )
                )
                auto_linked_profiles |= profile
            line_cmds.append(Command.create({
                'th_collaborator_id': profile.id,
                'th_contract_type_id': contract_type_id,
                'th_contract_template_id': self.th_contract_template_id.id,
                'th_contract_date': self.th_contract_date,
                'date_start': self.date_start,
                'date_end': self.date_end,
            }))
            added_count += 1

        if not line_cmds:
            raise UserError(_('Tất cả Cộng tác viên đã chọn đều đã có trong đợt "%s".') % batch.name)

        batch.write({'th_collaborator_line_ids': line_cmds})

        message = _('Đã thêm %s CTV kèm mẫu "%s" vào danh sách áp dụng của đợt "%s".') % (
            added_count, self.th_contract_template_id.name, batch.name
        )
        if auto_linked_profiles and contract_type:
            message += _(' Đã tự động bổ sung loại hợp đồng "%s" cho %s hồ sơ.') % (
                contract_type.name, len(auto_linked_profiles)
            )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đã thêm vào đợt hợp đồng'),
                'message': message,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
