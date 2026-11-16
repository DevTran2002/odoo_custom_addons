# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class ThCollaboratorContractTemplate(models.Model):
    """Quản lý kho mẫu hợp đồng và phụ lục áp dụng cho Cộng tác viên."""
    _name = 'th.collaborator.contract.template'
    _description = 'Mẫu hợp đồng CTV'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    name = fields.Char(string='Tên mẫu hợp đồng', required=True, tracking=True)
    th_code = fields.Char(string='Mã mẫu hợp đồng', required=True, copy=False, index=True, tracking=True)
    th_contract_type_ids = fields.Many2many(
        'th.collaborator.contract.type',
        'th_collaborator_contract_template_type_rel',
        'th_template_id', 'th_contract_type_id',
        string='Loại hợp đồng',
        tracking=True
    )
    th_program = fields.Char(string='Chương trình / Dự án', tracking=True)
    body_html = fields.Html(string='Nội dung mẫu hợp đồng', sanitize=False)
    state = fields.Selection([
        ('draft', 'Dự thảo'),
        ('approved', 'Đang áp dụng'),
        ('deprecated', 'Ngừng áp dụng'),
    ], string='Trạng thái', default='draft', tracking=True)
    active = fields.Boolean(string='Đang sử dụng', default=True, tracking=True)
    th_description = fields.Text(string='Mô tả / Hướng dẫn')

    th_contract_ids = fields.One2many(
        'th.collaborator.contract', 'th_contract_template_id',
        string='Danh sách hợp đồng sử dụng mẫu'
    )
    th_contract_count = fields.Integer(
        string='Số lượng hợp đồng',
        compute='_compute_contract_count'
    )

    _sql_constraints = [
        ('th_code_uniq', 'unique(th_code)', 'Mã mẫu hợp đồng đã tồn tại trong hệ thống.'),
    ]

    @api.depends('th_contract_ids')
    def _compute_contract_count(self):
        """Đếm số lượng hợp đồng đã tạo từ mẫu này."""
        for rec in self:
            rec.th_contract_count = len(rec.th_contract_ids)

    def action_set_approved(self):
        """Phê duyệt ban hành mẫu hợp đồng đưa vào áp dụng."""
        for rec in self:
            if not rec.body_html:
                raise UserError(_('Mẫu hợp đồng "%s" chưa có nội dung văn bản. Vui lòng soạn thảo nội dung trước khi duyệt.') % rec.name)
            rec.write({'state': 'approved'})
            rec.message_post(body=_('Mẫu hợp đồng đã được phê duyệt đưa vào sử dụng chính thức.'))

    def action_set_draft(self):
        """Chuyển mẫu hợp đồng về trạng thái dự thảo để chỉnh sửa."""
        self.write({'state': 'draft'})

    def action_set_deprecated(self):
        """Ngừng áp dụng mẫu hợp đồng khi hết hiệu lực."""
        self.write({'state': 'deprecated'})

    @api.model
    def get_placeholder_catalog(self):
        """Danh mục các mã thẻ placeholder phân nhóm phục vụ thanh công cụ kéo thả."""
        return [
            {
                'group': _('Thông tin Cộng tác viên'),
                'items': [
                    {'code': '{{ ctv_name }}', 'label': _('Họ và tên CTV')},
                    {'code': '{{ ctv_birthday }}', 'label': _('Ngày sinh (dd/mm/yyyy)')},
                    {'code': '{{ ctv_cccd }}', 'label': _('Số CCCD')},
                    {'code': '{{ ctv_cccd_date }}', 'label': _('Ngày cấp CCCD')},
                    {'code': '{{ ctv_cccd_place }}', 'label': _('Nơi cấp CCCD')},
                    {'code': '{{ ctv_permanent_address }}', 'label': _('Địa chỉ thường trú')},
                    {'code': '{{ ctv_phone }}', 'label': _('Số điện thoại')},
                    {'code': '{{ ctv_email }}', 'label': _('Địa chỉ email')},
                    {'code': '{{ ctv_tax_code }}', 'label': _('Mã số thuế cá nhân')},
                    {'code': '{{ ctv_bank_account }}', 'label': _('Số tài khoản ngân hàng')},
                    {'code': '{{ ctv_bank_name }}', 'label': _('Tại ngân hàng')},
                    {'code': '{{ ctv_bank_branch }}', 'label': _('Chi nhánh ngân hàng')},
                ]
            },
            {
                'group': _('Thông tin Hợp đồng'),
                'items': [
                    {'code': '{{ contract_code }}', 'label': _('Mã hợp đồng')},
                    {'code': '{{ contract_name }}', 'label': _('Tên hợp đồng')},
                    {'code': '{{ contract_type }}', 'label': _('Tên loại hợp đồng')},
                    {'code': '{{ date_start }}', 'label': _('Ngày bắt đầu (dd/mm/yyyy)')},
                    {'code': '{{ date_end }}', 'label': _('Ngày kết thúc (dd/mm/yyyy)')},
                    {'code': '{{ program }}', 'label': _('Tên chương trình / dự án')},
                    {'code': '{{ current_day }}', 'label': _('Ngày hiện tại (dd)')},
                    {'code': '{{ current_month }}', 'label': _('Tháng hiện tại (mm)')},
                    {'code': '{{ current_year }}', 'label': _('Năm hiện tại (yyyy)')},
                ]
            },
            {
                'group': _('Khung Chữ ký số'),
                'items': [
                    {'code': '{{ signature_company }}', 'label': _('Chữ ký Bên A (Công ty - Thẻ neo ký số HSM)')},
                    {'code': '{{ signature_collaborator }}', 'label': _('Chữ ký Bên B (CTV - Thẻ neo ký số SmartCA)')},
                ]
            }
        ]

    @api.model
    def _get_default_placeholders_table(self):
        """Sinh bảng HTML danh mục thẻ placeholder phục vụ xem nhanh và sao chép."""
        catalog = self.get_placeholder_catalog()
        html_parts = ['<div class="th_placeholder_catalog">']
        for group in catalog:
            html_parts.append(f'<div class="font-weight-bold text-dark mt-2 mb-1" style="font-size: 13px;">{group["group"]}</div>')
            html_parts.append('<table class="table table-sm table-bordered mb-2" style="font-size: 12px;">')
            html_parts.append('<thead class="bg-light"><tr><th>Ý nghĩa</th><th>Mã thẻ</th></tr></thead><tbody>')
            for item in group['items']:
                code = item['code']
                label = item['label']
                html_parts.append(
                    f'<tr>'
                    f'<td style="padding: 3px 6px;">{label}</td>'
                    f'<td style="padding: 3px 6px;"><code style="cursor: pointer; user-select: all;" title="Sao chép thẻ">{code}</code></td>'
                    f'</tr>'
                )
            html_parts.append('</tbody></table>')
        html_parts.append('</div>')
        return ''.join(html_parts)

