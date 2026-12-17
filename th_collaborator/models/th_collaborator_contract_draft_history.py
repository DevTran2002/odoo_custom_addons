# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import AccessError


class ThCollaboratorContractDraftVersion(models.Model):
    """Lưu trữ ảnh chụp từng phiên bản nội dung của phiếu soạn hợp đồng để tra cứu và đối chiếu."""
    _name = 'th.collaborator.contract.draft.version'
    _description = 'Phiên bản phiếu soạn hợp đồng CTV'
    _order = 'th_version_no desc, id desc'

    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft', string='Phiếu soạn hợp đồng',
        required=True, ondelete='cascade', index=True)
    th_version_no = fields.Integer(string='Số phiên bản', required=True, readonly=True)
    name = fields.Char(string='Phiên bản', compute='_compute_name', store=True)
    th_contract_template_id = fields.Many2one(
        'th.collaborator.contract.template', string='Mẫu hợp đồng', readonly=True)
    th_docx_rendered_file = fields.Binary(string='Tệp Word (.docx)', attachment=True, readonly=True)
    th_raw_pdf_file = fields.Binary(string='Tệp PDF', attachment=True, readonly=True)
    th_contract_html = fields.Html(string='Nội dung HTML', readonly=True)
    th_created_by = fields.Many2one(
        'res.users', string='Người tạo phiên bản',
        default=lambda self: self.env.user, readonly=True)
    th_created_date = fields.Datetime(
        string='Thời gian lưu', default=fields.Datetime.now, readonly=True)
    th_note = fields.Text(string='Ghi chú', readonly=True)

    @api.depends('th_version_no')
    def _compute_name(self):
        """Định dạng tên hiển thị phiên bản dạng v1, v2..."""
        for rec in self:
            rec.name = f'v{rec.th_version_no or 1}'

    @api.model_create_multi
    def create(self, vals_list):
        """Chặn tạo trực tiếp bản ghi phiên bản qua RPC; chỉ luồng nghiệp vụ server ghi bằng sudo."""
        if not self.env.su:
            raise AccessError(_('Không được phép tạo trực tiếp phiên bản hợp đồng.'))
        return super().create(vals_list)

    def write(self, vals):
        """Chặn sửa bản ghi phiên bản hợp đồng để bảo đảm tính bất biến."""
        if not self.env.su:
            raise AccessError(_('Không được phép chỉnh sửa phiên bản hợp đồng đã lưu.'))
        return super().write(vals)

    def unlink(self):
        """Chặn xóa bản ghi phiên bản hợp đồng."""
        if not self.env.su:
            raise AccessError(_('Không được phép xóa phiên bản hợp đồng đã lưu.'))
        return super().unlink()


class ThCollaboratorContractDraftApprovalHistory(models.Model):
    """Lưu vết toàn bộ lịch sử gửi duyệt, phê duyệt và từ chối qua các vòng của phiếu soạn hợp đồng."""
    _name = 'th.collaborator.contract.draft.approval.history'
    _description = 'Lịch sử phê duyệt phiếu soạn hợp đồng CTV'
    _order = 'th_action_date desc, id desc'

    th_draft_id = fields.Many2one(
        'th.collaborator.contract.draft', string='Phiếu soạn hợp đồng',
        required=True, ondelete='cascade', index=True)
    th_round = fields.Integer(string='Vòng duyệt', default=1, readonly=True)
    th_version_no = fields.Integer(string='Phiên bản', default=1, readonly=True)
    th_level_sequence = fields.Integer(string='Cấp duyệt', readonly=True)
    th_level_label = fields.Char(string='Cấp phê duyệt', compute='_compute_level_label', store=True)
    th_user_id = fields.Many2one(
        'res.users', string='Người thực hiện',
        default=lambda self: self.env.user, readonly=True)
    th_action = fields.Selection([
        ('submit', 'Gửi duyệt'),
        ('approve', 'Phê duyệt'),
        ('refuse', 'Từ chối'),
        ('resubmit', 'Chuyển về sửa lại'),
    ], string='Thao tác', required=True, readonly=True)
    th_action_date = fields.Datetime(
        string='Thời gian', default=fields.Datetime.now, required=True, readonly=True)
    th_note = fields.Text(string='Ý kiến / Lý do', readonly=True)

    @api.depends('th_level_sequence')
    def _compute_level_label(self):
        """Ánh xạ thứ tự cấp duyệt sang nhãn Cấp 1/2/3 dễ đọc."""
        labels = {10: 'Cấp 1', 20: 'Cấp 2', 30: 'Cấp 3'}
        for rec in self:
            rec.th_level_label = labels.get(rec.th_level_sequence, '-') if rec.th_level_sequence else '-'

    @api.model_create_multi
    def create(self, vals_list):
        """Chặn tạo trực tiếp lịch sử phê duyệt qua RPC; chỉ luồng nghiệp vụ server ghi bằng sudo."""
        if not self.env.su:
            raise AccessError(_('Không được phép tạo trực tiếp lịch sử phê duyệt.'))
        return super().create(vals_list)

    def write(self, vals):
        """Chặn chỉnh sửa lịch sử phê duyệt để đảm bảo tính kiểm toán."""
        if not self.env.su:
            raise AccessError(_('Không được phép chỉnh sửa lịch sử phê duyệt.'))
        return super().write(vals)

    def unlink(self):
        """Chặn xóa lịch sử phê duyệt."""
        if not self.env.su:
            raise AccessError(_('Không được phép xóa lịch sử phê duyệt.'))
        return super().unlink()
