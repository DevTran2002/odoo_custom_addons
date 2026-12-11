# -*- coding: utf-8 -*-
import base64
import json
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..services import th_docx_helper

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
    th_template_mode = fields.Selection([
        ('docx', 'Mẫu Word (.docx)'),
        ('html', 'Soạn thảo HTML (Cũ)'),
    ], string='Định dạng mẫu', default='docx', required=True, tracking=True)
    th_docx_file = fields.Binary(string='Tệp Word gốc (.docx)', attachment=True)
    th_docx_filename = fields.Char(string='Tên tệp Word gốc')
    th_docx_mapped_file = fields.Binary(string='Tệp Word đã gắn thẻ (.docx)', attachment=True, copy=False)
    th_docx_mapped_filename = fields.Char(string='Tên tệp đã gắn thẻ', copy=False)
    th_docx_structure_json = fields.Text(string='Cấu trúc nội dung Word (JSON)', copy=False)
    th_docx_placements_json = fields.Text(string='Danh sách vị trí trường đã đặt (JSON)', default='[]', copy=False)
    th_mapping_line_ids = fields.One2many(
        'th.collaborator.contract.template.mapping', 'th_template_id',
        string='Bảng ánh xạ chỗ trống', copy=False
    )
    th_mapping_count = fields.Integer(
        string='Số thẻ trường đã gắn', compute='_compute_mapping_count'
    )
    th_has_sign_anchors = fields.Boolean(
        string='Đã có đủ neo chữ ký A & B', compute='_compute_has_sign_anchors'
    )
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

    def init(self):
        """Giữ nguyên chế độ HTML cho các mẫu cũ đã tạo trước khi nâng cấp lên mẫu Word."""
        self.env.cr.execute("""
            UPDATE th_collaborator_contract_template t
               SET th_template_mode = 'html'
             WHERE t.th_template_mode = 'docx'
               AND t.body_html IS NOT NULL
               AND NOT EXISTS (
                   SELECT 1 FROM ir_attachment a
                    WHERE a.res_model = 'th.collaborator.contract.template'
                      AND a.res_field = 'th_docx_file'
                      AND a.res_id = t.id
               )
        """)

    @api.depends('th_contract_ids')
    def _compute_contract_count(self):
        """Đếm số lượng hợp đồng đã tạo từ mẫu này."""
        for rec in self:
            rec.th_contract_count = len(rec.th_contract_ids)

    @api.depends('th_docx_placements_json', 'th_mapping_line_ids')
    def _compute_mapping_count(self):
        """Đếm số lượng trường dữ liệu người dùng đã đặt lên mẫu Word."""
        for rec in self:
            try:
                placements = json.loads(rec.th_docx_placements_json or '[]')
                if isinstance(placements, list) and placements:
                    rec.th_mapping_count = len(placements)
                    continue
            except Exception:
                pass
            rec.th_mapping_count = len(rec.th_mapping_line_ids)

    @api.depends('th_docx_file', 'th_docx_mapped_file', 'th_template_mode')
    def _compute_has_sign_anchors(self):
        """Kiểm tra tệp Word hiện hành đã chứa đủ hai thẻ neo chữ ký Bên A và Bên B hay chưa."""
        for rec in self:
            if rec.th_template_mode != 'docx':
                rec.th_has_sign_anchors = False
                continue
            raw_b64 = rec.th_docx_mapped_file or rec.th_docx_file
            if not raw_b64:
                rec.th_has_sign_anchors = False
                continue
            try:
                has_a, has_b = th_docx_helper.check_docx_signature_tags(base64.b64decode(raw_b64))
                rec.th_has_sign_anchors = has_a and has_b
            except Exception:
                rec.th_has_sign_anchors = False

    @api.model_create_multi
    def create(self, vals_list):
        """Tự động quét danh sách chỗ trống ngay khi tạo mới mẫu kèm tệp Word."""
        records = super().create(vals_list)
        for rec in records:
            if rec.th_template_mode == 'docx' and rec.th_docx_file:
                rec._populate_mapping_lines()
        return records

    def write(self, vals):
        """Tự động phân tích cấu trúc khi tải tệp Word mới và cập nhật tệp gắn thẻ khi thay đổi vị trí trường."""
        res = super().write(vals)
        if self.env.context.get('skip_docx_rescan'):
            return res

        if 'th_docx_file' in vals:
            for rec in self:
                if rec.th_docx_file:
                    rec._populate_mapping_lines()
                else:
                    rec.with_context(skip_docx_rescan=True).write({
                        'th_docx_mapped_file': False,
                        'th_docx_mapped_filename': False,
                        'th_docx_structure_json': False,
                        'th_docx_placements_json': '[]',
                    })
                    rec.th_mapping_line_ids.unlink()
        elif 'th_docx_placements_json' in vals:
            for rec in self:
                if rec.th_template_mode == 'docx' and rec.th_docx_file:
                    rec._rebuild_mapped_docx()
        return res

    def _rebuild_mapped_docx(self):
        """Sinh lại tệp Word đã gắn thẻ từ tệp gốc và danh sách vị trí hiện tại."""
        self.ensure_one()
        if not self.th_docx_file:
            return 0
        try:
            placements = json.loads(self.th_docx_placements_json or '[]')
        except Exception:
            placements = []

        mapped_bytes = th_docx_helper.apply_placements_to_docx(
            base64.b64decode(self.th_docx_file),
            placements,
            auto_sign_anchors=True,
        )
        base_name = (self.th_docx_filename or 'mau_hop_dong.docx').rsplit('.', 1)[0]
        self.with_context(skip_docx_rescan=True).write({
            'th_docx_mapped_file': base64.b64encode(mapped_bytes),
            'th_docx_mapped_filename': f'{base_name}_da_gan_the.docx',
        })
        return len(placements)

    def action_update_docx_paragraph_text(self, para_key, new_text):
        """Cho phép chỉnh sửa trực tiếp nội dung một đoạn trong tệp Word gốc ngay trên màn hình kéo thả."""
        self.ensure_one()
        if not self.th_docx_file:
            raise UserError(_('Không tìm thấy tệp Word gốc để cập nhật.'))

        updated_bytes = th_docx_helper.update_docx_paragraph_text(
            base64.b64decode(self.th_docx_file), para_key, new_text
        )
        structure = th_docx_helper.extract_docx_structure(updated_bytes)

        # Loại bỏ các thẻ cũ trên chính đoạn vừa sửa để tránh lệch offset
        try:
            placements = json.loads(self.th_docx_placements_json or '[]')
        except Exception:
            placements = []
        filtered_placements = [p for p in placements if p.get('para_key') != para_key]

        mapped_bytes = th_docx_helper.apply_placements_to_docx(
            updated_bytes, filtered_placements, auto_sign_anchors=True
        )
        base_name = (self.th_docx_filename or 'mau_hop_dong.docx').rsplit('.', 1)[0]
        self.with_context(skip_docx_rescan=True).write({
            'th_docx_file': base64.b64encode(updated_bytes),
            'th_docx_structure_json': json.dumps(structure, ensure_ascii=False),
            'th_docx_placements_json': json.dumps(filtered_placements, ensure_ascii=False),
            'th_docx_mapped_file': base64.b64encode(mapped_bytes),
            'th_docx_mapped_filename': f'{base_name}_da_gan_the.docx',
        })
        return True

    def _validate_docx_filename(self):
        """Đảm bảo tệp tải lên đúng định dạng Word .docx."""
        self.ensure_one()
        if self.th_docx_filename and not self.th_docx_filename.lower().endswith('.docx'):
            raise ValidationError(_('Hệ thống chỉ hỗ trợ tệp Word định dạng .docx (không hỗ trợ .doc cũ hoặc .pdf).'))

    def _populate_mapping_lines(self):
        """Phân tích cấu trúc tệp Word gốc để hiển thị trực quan và tự động gắn sẵn hai vùng chữ ký."""
        self.ensure_one()
        self._validate_docx_filename()
        if not self.th_docx_file:
            return
        raw_bytes = base64.b64decode(self.th_docx_file)
        structure = th_docx_helper.extract_docx_structure(raw_bytes)
        mapped_bytes = th_docx_helper.apply_placements_to_docx(raw_bytes, [], auto_sign_anchors=True)
        base_name = (self.th_docx_filename or 'mau_hop_dong.docx').rsplit('.', 1)[0]

        self.with_context(skip_docx_rescan=True).write({
            'th_docx_structure_json': json.dumps(structure, ensure_ascii=False),
            'th_docx_placements_json': '[]',
            'th_docx_mapped_file': base64.b64encode(mapped_bytes),
            'th_docx_mapped_filename': f'{base_name}_da_gan_the.docx',
        })

    def action_scan_docx_slots(self):
        """Đọc lại cấu trúc văn bản từ tệp Word gốc và đặt lại vùng chữ ký tự động."""
        self.ensure_one()
        if not self.th_docx_file:
            raise UserError(_('Vui lòng tải lên tệp Word (.docx) trước khi thực hiện.'))
        self._populate_mapping_lines()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Đã nạp cấu trúc tệp Word'),
                'message': _('Hệ thống đã hiển thị nội dung Word và tự động gắn vùng chữ ký Bên A, Bên B.'),
                'type': 'success',
                'sticky': False,
            }
        }

    def action_apply_docx_mapping(self):
        """Ghi các hộp trường người dùng đã đặt trên giao diện cùng hai vùng chữ ký tự động vào tệp Word."""
        self.ensure_one()
        if not self.th_docx_file:
            raise UserError(_('Vui lòng tải lên tệp Word (.docx) gốc trước khi áp dụng gắn thẻ.'))

        count = self._rebuild_mapped_docx()
        self.message_post(body=_('Đã cập nhật %s vị trí trường dữ liệu và vùng chữ ký vào tệp Word mẫu.') % count)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Áp dụng thành công'),
                'message': _('Đã ghi %s vị trí trường và thẻ chữ ký vào tệp Word sẵn sàng trộn dữ liệu.') % count,
                'type': 'success',
                'sticky': False,
            }
        }

    def _get_sample_render_context(self):
        """Tạo dữ liệu CTV mẫu phục vụ xem thử kết quả trộn trên màn hình Mẫu hợp đồng."""
        today = fields.Date.context_today(self)
        return {
            'ctv_name': 'NGUYỄN VĂN MẪU',
            'ctv_birthday': '15/08/1995',
            'ctv_cccd': '001095012345',
            'ctv_cccd_date': '10/05/2021',
            'ctv_cccd_place': 'Cục Cảnh sát QLHC về TTXH',
            'ctv_permanent_address': 'Số 10 Phố Duy Tân, Cầu Giấy, Hà Nội',
            'ctv_phone': '0912345678',
            'ctv_email': 'ctv.mau@example.com',
            'ctv_tax_code': '8012345678',
            'ctv_bank_account': '19031234567890',
            'ctv_bank_name': 'Techcombank',
            'ctv_bank_branch': 'Chi nhánh Hà Nội',
            'contract_code': 'HDCTV-MAU-001',
            'contract_name': self.name or 'Hợp đồng Cộng tác viên',
            'contract_type': ', '.join(self.th_contract_type_ids.mapped('name')) or 'Hợp đồng CTV',
            'date_start': today.strftime('%d/%m/%Y'),
            'date_end': today.replace(year=today.year + 1).strftime('%d/%m/%Y'),
            'program': self.th_program or 'Chương trình CTV',
            'current_day': f'{today.day:02d}',
            'current_month': f'{today.month:02d}',
            'current_year': f'{today.year}',
            'th_custom_terms': 'Các thỏa thuận bổ sung (nếu có) sẽ hiển thị tại đây.',
        }

    def action_preview_docx_template(self):
        """Trộn thử dữ liệu mẫu vào tệp Word và mở xem trước PDF hoặc HTML."""
        self.ensure_one()
        raw_b64 = self.th_docx_mapped_file or self.th_docx_file
        if not raw_b64:
            raise UserError(_('Vui lòng tải lên tệp Word (.docx) trước khi xem thử.'))

        rendered_bytes = th_docx_helper.render_docx_template(
            base64.b64decode(raw_b64), self._get_sample_render_context()
        )
        custom_lo = self.env['ir.config_parameter'].sudo().get_param('th_collaborator.libreoffice_path')
        if th_docx_helper.find_libreoffice_binary(custom_lo):
            pdf_bytes = th_docx_helper.convert_docx_to_pdf(rendered_bytes, custom_lo)
            att = self.env['ir.attachment'].create({
                'name': f'Xem_thu_{self.th_code or self.id}.pdf',
                'type': 'binary',
                'datas': base64.b64encode(pdf_bytes),
                'mimetype': 'application/pdf',
                'res_model': self._name,
                'res_id': self.id,
            })
            return {
                'type': 'ir.actions.act_url',
                'url': f'/web/content/{att.id}?download=false',
                'target': 'new',
            }

        preview_html = th_docx_helper.extract_docx_preview_html(rendered_bytes)
        wizard = self.env['th.collaborator.contract.preview.wizard'].create({
            'th_title': _('Xem thử mẫu: %s (chế độ HTML do máy chủ chưa cài LibreOffice)') % self.name,
            'th_preview_html': self.env['th.collaborator.contract.preview.wizard']._wrap_in_a4_paper(preview_html, self.name),
        })
        return {
            'name': _('Xem thử mẫu hợp đồng - %s') % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract.preview.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
            'context': {'dialog_size': 'extra-large'},
        }

    def action_set_approved(self):
        """Phê duyệt ban hành mẫu hợp đồng đưa vào áp dụng."""
        for rec in self:
            if rec.th_template_mode == 'docx':
                raw_b64 = rec.th_docx_mapped_file or rec.th_docx_file
                if not raw_b64:
                    raise UserError(_('Mẫu hợp đồng "%s" chưa có tệp Word (.docx). Vui lòng tải tệp lên trước khi duyệt.') % rec.name)
                has_a, has_b = th_docx_helper.check_docx_signature_tags(base64.b64decode(raw_b64))
                if not has_a or not has_b:
                    raise UserError(_(
                        'Tệp Word của mẫu "%s" chưa có đủ thẻ vị trí chữ ký Bên A ({{ signature_company }}) '
                        'và Bên B ({{ signature_collaborator }}). Vui lòng gắn thẻ trong bảng ánh xạ và bấm "Áp dụng vào tệp Word" trước khi duyệt.'
                    ) % rec.name)
            else:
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


class ThCollaboratorContractTemplateMapping(models.Model):
    """Lưu từng vị trí chỗ trống phát hiện trong file Word để người dùng ánh xạ thành thẻ dữ liệu."""
    _name = 'th.collaborator.contract.template.mapping'
    _description = 'Ánh xạ vị trí trường trên mẫu Word'
    _order = 'th_sequence, id'

    th_template_id = fields.Many2one(
        'th.collaborator.contract.template', string='Mẫu hợp đồng',
        required=True, ondelete='cascade', index=True
    )
    th_sequence = fields.Integer(string='Thứ tự', default=10)
    th_slot_key = fields.Char(string='Mã vị trí', required=True, readonly=True)
    th_location_label = fields.Char(string='Vị trí trong Word', readonly=True)
    th_context_text = fields.Char(string='Đoạn văn bản chứa chỗ trống', readonly=True)
    th_raw_token = fields.Char(string='Ký hiệu gốc', readonly=True)
    th_field_code = fields.Selection(
        selection=lambda self: th_docx_helper.PLACEHOLDER_LABELS,
        string='Gắn vào thông tin'
    )
    th_is_applied = fields.Boolean(string='Đã gắn thẻ', default=False, readonly=True)


