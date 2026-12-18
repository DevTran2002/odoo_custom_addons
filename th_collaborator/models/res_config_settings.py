# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class ResConfigSettings(models.TransientModel):
    """Cấu hình thiết lập hệ thống cho phân hệ Hợp đồng CTV."""
    _inherit = 'res.config.settings'

    th_contract_mail_template_id = fields.Many2one(
        'mail.template',
        string='Mẫu email gửi hợp đồng',
        domain="[('model_id.model', '=', 'th.collaborator.contract')]",
        config_parameter='th_collaborator.contract_mail_template_id',
    )
    th_contract_reminder_mail_template_id = fields.Many2one(
        'mail.template',
        string='Mẫu email nhắc nhở hợp đồng',
        domain="[('model_id.model', '=', 'th.collaborator.contract')]",
        config_parameter='th_collaborator.contract_reminder_mail_template_id',
    )
    th_contract_final_mail_template_id = fields.Many2one(
        'mail.template',
        string='Mẫu email gửi trả hợp đồng hoàn tất',
        domain="[('model_id.model', '=', 'th.collaborator.contract')]",
        config_parameter='th_collaborator.contract_final_mail_template_id',
    )

    @api.model
    def get_values(self):
        """Lấy giá trị cấu hình mẫu email (yêu cầu quyền quản trị cấu hình) và áp dụng mẫu mặc định nếu chưa thiết lập."""
        res = super().get_values()
        if not (self.env.is_superuser() or self.env.user.has_group('base.group_system')):
            return res
        icp = self.env['ir.config_parameter'].sudo()

        template_send_id = icp.get_param('th_collaborator.contract_mail_template_id')
        if not template_send_id:
            default_send = self.env.ref(
                'th_collaborator.th_collaborator_profile_send_mail_template', raise_if_not_found=False)
            if default_send:
                res['th_contract_mail_template_id'] = default_send.id

        template_reminder_id = icp.get_param('th_collaborator.contract_reminder_mail_template_id')
        if not template_reminder_id:
            default_reminder = self.env.ref(
                'th_collaborator.th_collaborator_contract_reminder_mail_template', raise_if_not_found=False)
            if default_reminder:
                res['th_contract_reminder_mail_template_id'] = default_reminder.id

        template_final_id = icp.get_param('th_collaborator.contract_final_mail_template_id')
        if not template_final_id:
            default_final = self.env.ref(
                'th_collaborator.th_collaborator_contract_final_mail_template', raise_if_not_found=False)
            if default_final:
                res['th_contract_final_mail_template_id'] = default_final.id

        return res

    def action_open_contract_mail_template(self):
        """Mở giao diện chỉnh sửa mẫu email gửi hợp đồng cho CTV."""
        self.ensure_one()
        template = self.th_contract_mail_template_id or self.env.ref(
            'th_collaborator.th_collaborator_profile_send_mail_template', raise_if_not_found=False)
        if not template:
            raise UserError(_('Không tìm thấy mẫu email gửi hợp đồng.'))
        return {
            'name': _('Mẫu email gửi hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'mail.template',
            'res_id': template.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_contract_reminder_mail_template(self):
        """Mở giao diện chỉnh sửa mẫu email nhắc nhở nộp hợp đồng."""
        self.ensure_one()
        template = self.th_contract_reminder_mail_template_id or self.env.ref(
            'th_collaborator.th_collaborator_contract_reminder_mail_template', raise_if_not_found=False)
        if not template:
            raise UserError(_('Không tìm thấy mẫu email nhắc nhở hợp đồng.'))
        return {
            'name': _('Mẫu email nhắc nhở hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'mail.template',
            'res_id': template.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_all_collaborator_mail_templates(self):
        """Mở danh sách toàn bộ các mẫu email thuộc phân hệ Hợp đồng CTV."""
        return {
            'name': _('Mẫu email hợp đồng CTV'),
            'type': 'ir.actions.act_window',
            'res_model': 'mail.template',
            'view_mode': 'tree,form',
            'domain': [('model_id.model', '=', 'th.collaborator.contract')],
            'context': {
                'default_model': 'th.collaborator.contract',
            },
            'target': 'current',
        }


class ThCollaboratorSettings(models.TransientModel):
    """Màn hình Thiết lập Hợp đồng CTV dành riêng cho nhóm Quản lý hợp đồng."""
    _name = 'th.collaborator.settings'
    _description = 'Thiết lập Hợp đồng CTV'

    th_contract_mail_template_id = fields.Many2one(
        'mail.template',
        string='Mẫu email mời ký hợp đồng',
        domain="[('model_id.model', '=', 'th.collaborator.contract')]",
    )
    th_contract_reminder_mail_template_id = fields.Many2one(
        'mail.template',
        string='Mẫu email nhắc nhở nộp hợp đồng',
        domain="[('model_id.model', '=', 'th.collaborator.contract')]",
    )

    def _check_settings_access(self):
        """Kiểm tra quyền Quản lý hợp đồng hoặc Quản trị hệ thống trước khi đọc/ghi thiết lập."""
        if not (
            self.env.is_superuser()
            or self.env.user.has_group('base.group_system')
            or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')
        ):
            raise AccessError(_('Chỉ Quản lý hợp đồng hoặc Quản trị viên mới có quyền thay đổi thiết lập này.'))

    @api.model
    def _get_default_mail_template(self, param_key, fallback_xmlid):
        """Đọc mẫu email từ ir.config_parameter (dùng sudo sau khi kiểm tra quyền) hoặc fallback mẫu mặc định."""
        icp = self.env['ir.config_parameter'].sudo()
        raw_id = icp.get_param(param_key)
        if raw_id:
            try:
                tpl = self.env['mail.template'].browse(int(raw_id)).exists()
                if tpl:
                    return tpl.id
            except (ValueError, TypeError):
                pass
        default_tpl = self.env.ref(fallback_xmlid, raise_if_not_found=False)
        return default_tpl.id if default_tpl else False

    @api.model
    def default_get(self, fields_list):
        """Nạp sẵn giá trị thiết lập hiện hành khi mở màn hình Thiết lập Hợp đồng CTV."""
        res = super().default_get(fields_list)
        if not (
            self.env.is_superuser()
            or self.env.user.has_group('base.group_system')
            or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')
        ):
            return res
        if 'th_contract_mail_template_id' in fields_list:
            res['th_contract_mail_template_id'] = self._get_default_mail_template(
                'th_collaborator.contract_mail_template_id',
                'th_collaborator.th_collaborator_profile_send_mail_template',
            )
        if 'th_contract_reminder_mail_template_id' in fields_list:
            res['th_contract_reminder_mail_template_id'] = self._get_default_mail_template(
                'th_collaborator.contract_reminder_mail_template_id',
                'th_collaborator.th_collaborator_contract_reminder_mail_template',
            )
        return res

    def _save_config_parameters(self):
        """Ghi các tham số cấu hình xuống ir.config_parameter bằng sudo sau khi đã kiểm tra quyền."""
        self.ensure_one()
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param(
            'th_collaborator.contract_mail_template_id',
            str(self.th_contract_mail_template_id.id) if self.th_contract_mail_template_id else False,
        )
        icp.set_param(
            'th_collaborator.contract_reminder_mail_template_id',
            str(self.th_contract_reminder_mail_template_id.id) if self.th_contract_reminder_mail_template_id else False,
        )

    def action_save_settings(self):
        """Lưu cấu hình Hợp đồng CTV và hiển thị thông báo thành công."""
        self.ensure_one()
        self._check_settings_access()
        self._save_config_parameters()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đã lưu thiết lập'),
                'message': _('Cấu hình Hợp đồng CTV đã được cập nhật.'),
                'type': 'success',
                'sticky': False,
            },
        }

    def action_open_contract_mail_template(self):
        """Mở giao diện chỉnh sửa mẫu email mời ký hợp đồng cho CTV."""
        self.ensure_one()
        template = self.th_contract_mail_template_id or self.env.ref(
            'th_collaborator.th_collaborator_profile_send_mail_template', raise_if_not_found=False)
        if not template:
            raise UserError(_('Không tìm thấy mẫu email mời ký hợp đồng.'))
        return {
            'name': _('Mẫu email mời ký hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'mail.template',
            'res_id': template.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_open_contract_reminder_mail_template(self):
        """Mở giao diện chỉnh sửa mẫu email nhắc nhở nộp hợp đồng."""
        self.ensure_one()
        template = self.th_contract_reminder_mail_template_id or self.env.ref(
            'th_collaborator.th_collaborator_contract_reminder_mail_template', raise_if_not_found=False)
        if not template:
            raise UserError(_('Không tìm thấy mẫu email nhắc nhở hợp đồng.'))
        return {
            'name': _('Mẫu email nhắc nhở hợp đồng'),
            'type': 'ir.actions.act_window',
            'res_model': 'mail.template',
            'res_id': template.id,
            'view_mode': 'form',
            'target': 'current',
        }
