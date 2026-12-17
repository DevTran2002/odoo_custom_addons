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
        default=True,
    )
    th_smartca_auto_close_after_ctv_sign = fields.Boolean(
        string='Tự động hoàn tất hợp đồng và gửi mail khi đủ 2 chữ ký',
        config_parameter='th_collaborator_smartca.auto_close_after_ctv_sign',
        default=True,
    )
    th_smartca_invite_mail_template_id = fields.Many2one(
        'mail.template',
        string='Mẫu email mời ký số SmartCA',
        domain="[('model_id.model', '=', 'th.collaborator.contract')]",
        config_parameter='th_collaborator_smartca.invite_mail_template_id',
    )

    @api.model
    def get_values(self):
        """Khởi tạo giá trị mặc định bật cho các tùy chọn tự động hóa khi tham số hệ thống chưa được thiết lập."""
        res = super().get_values()
        if not (self.env.is_superuser() or self.env.user.has_group('base.group_system')):
            return res
        icp = self.env['ir.config_parameter'].sudo()
        mapping = {
            'th_smartca_auto_sign_on_approve': 'th_collaborator_smartca.auto_sign_on_approve',
            'th_smartca_auto_send_mail_after_company_sign': 'th_collaborator_smartca.auto_send_mail_after_company_sign',
            'th_smartca_auto_close_after_ctv_sign': 'th_collaborator_smartca.auto_close_after_ctv_sign',
        }
        for field_name, param_key in mapping.items():
            if icp.get_param(param_key, default=None) is None:
                res[field_name] = True
        if not icp.get_param('th_collaborator_smartca.invite_mail_template_id'):
            default_tpl = self.env.ref('th_collaborator_smartca.th_smartca_invite_mail_template', raise_if_not_found=False)
            if default_tpl:
                res['th_smartca_invite_mail_template_id'] = default_tpl.id
        return res
