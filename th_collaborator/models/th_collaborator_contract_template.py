# -*- coding: utf-8 -*-
import base64
import json
import logging
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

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
    th_contract_type_id = fields.Many2one(
        'th.collaborator.contract.type',
        string='Loại hợp đồng',
        tracking=True,
        help='Một loại hợp đồng có thể có nhiều mẫu hợp đồng áp dụng.'
    )
    th_docx_file = fields.Binary(string='Tệp Word gốc (.docx)', attachment=True)
    th_docx_filename = fields.Char(string='Tên tệp Word gốc')
    th_docx_mapped_file = fields.Binary(string='Tệp Word đã gắn thẻ (.docx)', attachment=True, copy=False)
    th_docx_structure_json = fields.Text(string='Cấu trúc nội dung Word (JSON)', copy=False)
    th_docx_placements_json = fields.Text(string='Danh sách vị trí trường đã đặt (JSON)', default='[]', copy=False)
    state = fields.Selection([
        ('draft', 'Dự thảo'),
        ('pending_approval', 'Chờ duyệt'),
        ('approved', 'Đang áp dụng'),
        ('deprecated', 'Ngừng áp dụng'),
    ], string='Trạng thái', default='draft', readonly=True, tracking=True)
    active = fields.Boolean(string='Đang sử dụng', default=True, tracking=True)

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
        """Đếm số lượng hợp đồng đã tạo từ mẫu này bằng read_group."""
        for rec in self:
            rec.th_contract_count = 0
        ids = [r.id for r in self if r.id]
        if not ids:
            return
        groups = self.env['th.collaborator.contract'].read_group(
            [('th_contract_template_id', 'in', ids)],
            ['th_contract_template_id'],
            ['th_contract_template_id'],
        )
        count_map = {g['th_contract_template_id'][0]: g['th_contract_template_id_count'] for g in groups if g.get('th_contract_template_id')}
        for rec in self:
            rec.th_contract_count = count_map.get(rec.id, 0)

    def action_open_template_contracts(self):
        """Mở danh sách hợp đồng đang sử dụng mẫu hợp đồng hiện tại."""
        self.ensure_one()
        return {
            'name': _('Hợp đồng dùng mẫu %s') % (self.name or ''),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.contract',
            'view_mode': 'tree,form',
            'domain': [('th_contract_template_id', '=', self.id)],
            'context': {'create': False},
        }

    @api.model_create_multi
    def create(self, vals_list):
        """Chặn gán trạng thái khác Dự thảo qua RPC và tự động quét chỗ trống khi tạo mới mẫu kèm tệp Word."""
        if not self.env.su:
            for vals in vals_list:
                if vals.get('state') and vals.get('state') != 'draft':
                    raise AccessError(_('Không được phép khởi tạo mẫu hợp đồng ở trạng thái khác Dự thảo.'))
        records = super().create(vals_list)
        for rec in records:
            if rec.th_docx_file:
                rec._populate_mapping_lines()
        return records

    def write(self, vals):
        """Chặn sửa trực tiếp trạng thái qua RPC; tự động phân tích cấu trúc và cập nhật tệp gắn thẻ."""
        if not self.env.su and 'state' in vals:
            raise AccessError(_('Vui lòng sử dụng các nút nghiệp vụ để thay đổi trạng thái mẫu hợp đồng.'))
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
                        'th_docx_structure_json': False,
                        'th_docx_placements_json': '[]',
                    })
        elif 'th_docx_placements_json' in vals:
            for rec in self:
                if rec.th_docx_file:
                    rec._rebuild_mapped_docx()
        return res

    def _rebuild_mapped_docx(self):
        """Sinh lại tệp Word đã gắn thẻ từ tệp gốc và danh sách vị trí hiện tại."""
        self.ensure_one()
        if not self.th_docx_file:
            return 0
        try:
            placements = json.loads(self.th_docx_placements_json or '[]')
        except Exception as exc:
            _logger.warning('Dữ liệu th_docx_placements_json của mẫu %s không hợp lệ: %s', self.id, repr(exc)[:300])
            placements = []

        mapped_bytes = th_docx_helper.apply_placements_to_docx(
            base64.b64decode(self.th_docx_file),
            placements,
            auto_sign_anchors=True,
        )
        self.with_context(skip_docx_rescan=True).write({
            'th_docx_mapped_file': base64.b64encode(mapped_bytes),
        })
        return len(placements)

    def action_update_docx_paragraph_text(self, para_key, new_text):
        """Cho phép chỉnh sửa trực tiếp nội dung một đoạn trong tệp Word gốc ngay trên màn hình kéo thả."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
            raise AccessError(_('Bạn không có quyền chỉnh sửa mẫu hợp đồng.'))
        if self.state != 'draft':
            raise UserError(_('Chỉ được phép chỉnh sửa nội dung mẫu khi mẫu đang ở trạng thái Dự thảo.'))
        if not self.th_docx_file:
            raise UserError(_('Không tìm thấy tệp Word gốc để cập nhật.'))

        updated_bytes = th_docx_helper.update_docx_paragraph_text(
            base64.b64decode(self.th_docx_file), para_key, new_text
        )
        structure = th_docx_helper.extract_docx_structure(updated_bytes)

        try:
            placements = json.loads(self.th_docx_placements_json or '[]')
        except Exception as exc:
            _logger.warning('Dữ liệu th_docx_placements_json của mẫu %s không hợp lệ: %s', self.id, repr(exc)[:300])
            placements = []
        filtered_placements = [p for p in placements if p.get('para_key') != para_key]

        mapped_bytes = th_docx_helper.apply_placements_to_docx(
            updated_bytes, filtered_placements, auto_sign_anchors=True
        )
        self.with_context(skip_docx_rescan=True).write({
            'th_docx_file': base64.b64encode(updated_bytes),
            'th_docx_structure_json': json.dumps(structure, ensure_ascii=False),
            'th_docx_placements_json': json.dumps(filtered_placements, ensure_ascii=False),
            'th_docx_mapped_file': base64.b64encode(mapped_bytes),
        })
        return {
            'structure': structure,
            'placements': filtered_placements,
        }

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

        self.with_context(skip_docx_rescan=True).write({
            'th_docx_structure_json': json.dumps(structure, ensure_ascii=False),
            'th_docx_placements_json': '[]',
            'th_docx_mapped_file': base64.b64encode(mapped_bytes),
        })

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
            'contract_type': self.th_contract_type_id.name or 'Hợp đồng CTV',
            'date_start': today.strftime('%d/%m/%Y'),
            'date_end': (today + relativedelta(years=1)).strftime('%d/%m/%Y'),
            'program': 'Chương trình CTV',
            'current_day': f'{today.day:02d}',
            'current_month': f'{today.month:02d}',
            'current_year': f'{today.year}',
            'contract_day': f'{today.day:02d}',
            'contract_month': f'{today.month:02d}',
            'contract_year': f'{today.year}',
        }

    def action_preview_docx_template(self):
        """Trộn thử dữ liệu mẫu vào tệp Word và mở xem trước dạng HTML khổ A4."""
        self.ensure_one()
        self.check_access_rights('read')
        self.check_access_rule('read')
        raw_b64 = self.th_docx_mapped_file or self.th_docx_file
        if not raw_b64:
            raise UserError(_('Vui lòng tải lên tệp Word (.docx) trước khi xem thử.'))

        rendered_bytes = th_docx_helper.render_docx_template(
            base64.b64decode(raw_b64), self._get_sample_render_context()
        )
        preview_html = th_docx_helper.extract_docx_preview_html(rendered_bytes, show_signature_preview=True)
        wizard = self.env['th.collaborator.contract.preview.wizard'].create({
            'th_title': _('Xem thử mẫu: %s') % self.name,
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

    def _check_template_manage_rights(self):
        """Kiểm tra quyền Quản lý trước khi thay đổi trạng thái mẫu hợp đồng (khớp với view XML)."""
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_manager')):
            raise AccessError(_('Chỉ Quản lý hoặc Quản trị viên mới có quyền thay đổi trạng thái mẫu hợp đồng.'))

    def action_submit_for_approval(self):
        """Nhân viên pháp chế gửi mẫu hợp đồng lên Quản lý chuyên môn phê duyệt."""
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
            raise AccessError(_('Chỉ Nhân viên pháp chế hoặc Quản lý mới có quyền gửi duyệt mẫu hợp đồng.'))
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Chỉ có thể gửi duyệt mẫu hợp đồng "%s" khi đang ở trạng thái Dự thảo.') % rec.name)
            if not rec.th_contract_type_id:
                raise UserError(_('Mẫu hợp đồng "%s" chưa chọn Loại hợp đồng.') % rec.name)
            raw_b64 = rec.th_docx_mapped_file or rec.th_docx_file
            if not raw_b64:
                raise UserError(_('Mẫu hợp đồng "%s" chưa có tệp Word (.docx).') % rec.name)
            has_a, has_b = th_docx_helper.check_docx_signature_tags(base64.b64decode(raw_b64))
            if not has_a or not has_b:
                raise UserError(_(
                    'Tệp Word của mẫu "%s" chưa có đủ thẻ vị trí chữ ký Bên A ({{ signature_company }}) '
                    'và Bên B ({{ signature_collaborator }}).'
                ) % rec.name)
            rec.sudo().write({'state': 'pending_approval'})
            rec.message_post(body=_('Mẫu hợp đồng đã được gửi phê duyệt áp dụng.'))

    def action_set_approved(self):
        """Phê duyệt ban hành mẫu hợp đồng đưa vào áp dụng."""
        self._check_template_manage_rights()
        for rec in self:
            if rec.state not in ('draft', 'pending_approval'):
                raise UserError(_('Chỉ có thể phê duyệt mẫu "%s" từ trạng thái Dự thảo hoặc Chờ duyệt.') % rec.name)
            if not rec.th_contract_type_id:
                raise UserError(_('Mẫu hợp đồng "%s" chưa chọn Loại hợp đồng. Vui lòng cập nhật trước khi duyệt.') % rec.name)
            raw_b64 = rec.th_docx_mapped_file or rec.th_docx_file
            if not raw_b64:
                raise UserError(_('Mẫu hợp đồng "%s" chưa có tệp Word (.docx). Vui lòng tải tệp lên trước khi duyệt.') % rec.name)
            has_a, has_b = th_docx_helper.check_docx_signature_tags(base64.b64decode(raw_b64))
            if not has_a or not has_b:
                raise UserError(_(
                    'Tệp Word của mẫu "%s" chưa có đủ thẻ vị trí chữ ký Bên A ({{ signature_company }}) '
                    'và Bên B ({{ signature_collaborator }}). Vui lòng kiểm tra lại dòng đại diện ký trong tệp Word trước khi duyệt.'
                ) % rec.name)
            rec.sudo().write({'state': 'approved'})
            rec.message_post(body=_('Mẫu hợp đồng đã được phê duyệt đưa vào sử dụng chính thức.'))

    def action_set_draft(self):
        """Chuyển mẫu hợp đồng về trạng thái dự thảo để chỉnh sửa."""
        self._check_template_manage_rights()
        self.sudo().write({'state': 'draft'})

    def action_set_deprecated(self):
        """Ngừng áp dụng mẫu hợp đồng khi hết hiệu lực."""
        self._check_template_manage_rights()
        self.sudo().write({'state': 'deprecated'})

    def unlink(self):
        """Chặn xóa mẫu hợp đồng đã được sử dụng để tạo phiếu soạn hoặc hợp đồng nhằm bảo đảm lưu vết."""
        if not self.env.su:
            self.check_access_rights('unlink')
            self.check_access_rule('unlink')
        DraftModel = self.env['th.collaborator.contract.draft'].sudo()
        ContractModel = self.env['th.collaborator.contract'].sudo()
        for rec in self:
            used_draft = DraftModel.search_count([('th_contract_template_id', '=', rec.id)])
            used_contract = ContractModel.search_count([('th_contract_template_id', '=', rec.id)])
            if used_draft or used_contract:
                raise UserError(_(
                    'Không thể xóa mẫu hợp đồng "%s" vì đã được sử dụng để tạo phiếu soạn hoặc hợp đồng.'
                ) % rec.name)
        return super().unlink()


