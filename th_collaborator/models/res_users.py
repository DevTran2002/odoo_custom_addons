# -*- coding: utf-8 -*-
from odoo import api, fields, models

TH_COLLABORATOR_ROLE_XMLIDS = (
    ('admin', 'th_collaborator.th_role_collaborator_admin'),
    ('manager', 'th_collaborator.th_role_collaborator_manager'),
    ('officer', 'th_collaborator.th_role_collaborator_officer'),
    ('department', 'th_collaborator.th_role_collaborator_department'),
)


class ResUsers(models.Model):
    """Mở rộng form Người dùng để gom phân quyền Hợp đồng CTV thành 1 dropdown và 1 ô chọn Pháp chế."""
    _inherit = 'res.users'

    th_collaborator_role = fields.Selection(
        selection=[
            ('department', 'Nhân viên phòng ban'),
            ('officer', 'Nhân viên hợp đồng'),
            ('manager', 'Quản lý hợp đồng'),
            ('admin', 'Quản trị viên'),
        ],
        string='Vai trò Hợp đồng CTV',
        compute='_compute_th_collaborator_role',
        inverse='_inverse_th_collaborator_role',
        groups='base.group_erp_manager',
        help='Phân cấp vai trò chính trong phân hệ Hợp đồng CTV.',
    )

    th_is_collaborator_legal = fields.Boolean(
        string='Quyền pháp chế',
        compute='_compute_th_is_collaborator_legal',
        inverse='_inverse_th_is_collaborator_legal',
        groups='base.group_erp_manager',
        help='Cấp quyền rà soát và phê duyệt hợp đồng, mẫu hợp đồng CTV độc lập với dropdown.',
    )

    def _th_get_collaborator_role_groups(self):
        """Trả về ánh xạ role key sang bản ghi res.groups tương ứng."""
        result = {}
        for key, xmlid in TH_COLLABORATOR_ROLE_XMLIDS:
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                result[key] = group
        return result

    @api.depends('groups_id')
    def _compute_th_collaborator_role(self):
        """Xác định vai trò cao nhất hiện có của người dùng trong phân hệ Hợp đồng CTV."""
        role_groups = self._th_get_collaborator_role_groups()
        for user in self:
            role_value = False
            for key, _xmlid in TH_COLLABORATOR_ROLE_XMLIDS:
                group = role_groups.get(key)
                if group and group in user.groups_id:
                    role_value = key
                    break
            user.th_collaborator_role = role_value

    def _inverse_th_collaborator_role(self):
        """Đồng bộ nhóm quyền tương ứng khi thay đổi dropdown Vai trò Hợp đồng CTV và gỡ nhóm kế thừa cũ."""
        role_groups = self._th_get_collaborator_role_groups()
        all_role_ids = [g.id for g in role_groups.values()]
        base_user_group = self.env.ref('th_collaborator.th_access_collaborator_user', raise_if_not_found=False)
        mail_editor_group = self.env.ref('mail.group_mail_template_editor', raise_if_not_found=False)
        legal_group = self.env.ref('th_collaborator.th_role_collaborator_legal', raise_if_not_found=False)
        for user in self:
            commands = [(3, gid) for gid in all_role_ids]
            target_role = user.th_collaborator_role
            target_group = role_groups.get(target_role)
            if target_group:
                commands.append((4, target_group.id))
            else:
                has_legal = bool(legal_group and legal_group in user.groups_id)
                if base_user_group and not has_legal:
                    commands.append((3, base_user_group.id))
            if mail_editor_group and target_role not in ('manager', 'admin'):
                commands.append((3, mail_editor_group.id))
            user.groups_id = commands

    @api.depends('groups_id')
    def _compute_th_is_collaborator_legal(self):
        """Xác định người dùng có đang thuộc nhóm Nhân viên pháp chế Hợp đồng CTV hay không."""
        legal_group = self.env.ref('th_collaborator.th_role_collaborator_legal', raise_if_not_found=False)
        for user in self:
            user.th_is_collaborator_legal = bool(legal_group and legal_group in user.groups_id)

    def _inverse_th_is_collaborator_legal(self):
        """Đồng bộ nhóm Nhân viên pháp chế khi quản trị viên bật hoặc tắt ô chọn trên form người dùng."""
        legal_group = self.env.ref('th_collaborator.th_role_collaborator_legal', raise_if_not_found=False)
        if not legal_group:
            return
        for user in self:
            if user.th_is_collaborator_legal:
                user.groups_id = [(4, legal_group.id)]
            else:
                user.groups_id = [(3, legal_group.id)]

    @api.onchange('th_collaborator_role')
    def _onchange_th_collaborator_role(self):
        """Tự động bật hiển thị ô Nhân viên pháp chế khi chọn Quản lý hợp đồng hoặc Quản trị viên."""
        if self.th_collaborator_role in ('manager', 'admin'):
            self.th_is_collaborator_legal = True
