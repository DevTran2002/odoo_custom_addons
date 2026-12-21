# -*- coding: utf-8 -*-
from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    """Mở rộng màn hình Thiết lập Hợp đồng CTV để quản lý các tùy chọn tự động hóa ký số VNPT SmartCA."""
    _inherit = 'res.config.settings'

    th_smartca_auto_sign_on_approve = fields.Boolean(
        string='Tự động ký Bên A khi duyệt hợp đồng',
        config_parameter='th_collaborator_smartca.auto_sign_on_approve',
        default=True,
    )
    th_smartca_auto_create_contract_after_sign = fields.Boolean(
        string='Tự động tạo Hợp đồng sau khi ký số Bên A',
        config_parameter='th_collaborator_smartca.auto_create_contract_after_sign',
        default=False,
    )
    th_smartca_auto_send_mail_after_company_sign = fields.Boolean(
        string='Tự động gửi email mời CTV ký sau khi công ty ký xong',
        config_parameter='th_collaborator_smartca.auto_send_mail_after_company_sign',
        default=False,
    )
    th_smartca_auto_close_after_ctv_sign = fields.Boolean(
        string='Tự động hoàn tất hợp đồng khi đủ 2 chữ ký',
        config_parameter='th_collaborator_smartca.auto_close_after_ctv_sign',
        default=True,
    )

    @api.model
    def get_values(self):
        """Khởi tạo giá trị mặc định khi tham số hệ thống chưa được thiết lập (bật tự động ký Bên A và tự động hoàn tất khi đủ 2 chữ ký)."""
        res = super().get_values()
        if not (self.env.is_superuser() or self.env.user.has_group('base.group_system')):
            return res
        icp = self.env['ir.config_parameter'].sudo()
        for field_name, param_key in (
            ('th_smartca_auto_sign_on_approve', 'th_collaborator_smartca.auto_sign_on_approve'),
            ('th_smartca_auto_close_after_ctv_sign', 'th_collaborator_smartca.auto_close_after_ctv_sign'),
        ):
            if icp.get_param(param_key, default=None) is None:
                res[field_name] = True
        for field_name, param_key in (
            ('th_smartca_auto_create_contract_after_sign', 'th_collaborator_smartca.auto_create_contract_after_sign'),
            ('th_smartca_auto_send_mail_after_company_sign', 'th_collaborator_smartca.auto_send_mail_after_company_sign'),
        ):
            if icp.get_param(param_key, default=None) is None:
                res[field_name] = False
        return res


class ThCollaboratorSettings(models.TransientModel):
    """Mở rộng màn hình Thiết lập Hợp đồng CTV (Quản lý hợp đồng) với các tùy chọn tự động hóa ký số."""
    _inherit = 'th.collaborator.settings'

    th_smartca_auto_sign_on_approve = fields.Boolean(
        string='Tự động ký Bên A khi duyệt hợp đồng',
        default=True,
    )
    th_smartca_auto_create_contract_after_sign = fields.Boolean(
        string='Tự động tạo Hợp đồng sau khi ký số Bên A',
        default=False,
    )
    th_smartca_auto_send_mail_after_company_sign = fields.Boolean(
        string='Tự động gửi email mời CTV ký sau khi công ty ký xong',
        default=False,
    )
    th_smartca_auto_close_after_ctv_sign = fields.Boolean(
        string='Tự động hoàn tất hợp đồng khi đủ 2 chữ ký',
        default=True,
    )

    _SMARTCA_FLAG_MAP = (
        ('th_smartca_auto_sign_on_approve', 'th_collaborator_smartca.auto_sign_on_approve', True),
        ('th_smartca_auto_create_contract_after_sign', 'th_collaborator_smartca.auto_create_contract_after_sign', False),
        ('th_smartca_auto_send_mail_after_company_sign', 'th_collaborator_smartca.auto_send_mail_after_company_sign', False),
        ('th_smartca_auto_close_after_ctv_sign', 'th_collaborator_smartca.auto_close_after_ctv_sign', True),
    )

    @api.model
    def default_get(self, fields_list):
        """Nạp trạng thái các cờ tự động hóa ký số từ ir.config_parameter cho Quản lý hợp đồng."""
        res = super().default_get(fields_list)
        if not (
            self.env.is_superuser()
            or self.env.user.has_group('base.group_system')
            or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')
        ):
            return res
        icp = self.env['ir.config_parameter'].sudo()
        for field_name, param_key, default_val in self._SMARTCA_FLAG_MAP:
            if field_name in fields_list:
                raw = icp.get_param(param_key, default=None)
                if raw is None:
                    res[field_name] = default_val
                else:
                    res[field_name] = str(raw).strip().lower() in ('1', 'true', 'yes', 'on')
        return res

    def _save_config_parameters(self):
        """Lưu các cờ tự động hóa ký số xuống ir.config_parameter cùng với cấu hình email."""
        super()._save_config_parameters()
        icp = self.env['ir.config_parameter'].sudo()
        for field_name, param_key, _default_val in self._SMARTCA_FLAG_MAP:
            icp.set_param(param_key, 'True' if self[field_name] else 'False')
