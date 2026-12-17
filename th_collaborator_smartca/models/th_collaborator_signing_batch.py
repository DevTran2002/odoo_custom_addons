# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class ThCollaboratorSigningBatch(models.Model):
    """Mở rộng Đợt ký hợp đồng để theo dõi tiến độ ký số và phát lệnh ký số Bên A cả đợt."""
    _inherit = 'th.collaborator.signing.batch'

    th_company_signed_count = fields.Integer(
        string='Đã ký số Bên A', compute='_compute_smartca_batch_stats')
    th_company_sign_error_count = fields.Integer(
        string='Lỗi ký số Bên A', compute='_compute_smartca_batch_stats')
    th_ready_to_sign_count = fields.Integer(
        string='Số phiếu chờ ký số Bên A', compute='_compute_smartca_batch_stats')
    th_ready_to_create_contract_count = fields.Integer(
        string='Số phiếu chờ tạo HĐ chính thức', compute='_compute_smartca_batch_stats')

    @api.depends('th_draft_ids.state', 'th_draft_ids.th_company_sign_state')
    def _compute_smartca_batch_stats(self):
        """Đếm số lượng phiếu soạn đã ký số Bên A, bị lỗi ký số hoặc sẵn sàng cho bước tiếp theo trong đợt."""
        for rec in self:
            drafts = rec.th_draft_ids
            rec.th_company_signed_count = len(drafts.filtered(
                lambda d: d.state == 'company_signed' or d.th_company_sign_state == 'signed'
            ))
            rec.th_company_sign_error_count = len(drafts.filtered(
                lambda d: d.th_company_sign_state == 'error'
            ))
            rec.th_ready_to_sign_count = len(drafts.filtered(
                lambda d: d.state == 'approved' and d.th_company_sign_state in ('none', 'error')
            ))
            rec.th_ready_to_create_contract_count = len(drafts.filtered(
                lambda d: d.state == 'company_signed' and d.th_company_sign_state == 'signed'
            ))

    def action_smartca_sign_company_batch(self):
        """Đẩy toàn bộ các phiếu soạn đã duyệt (chưa ký hoặc lỗi ký) trong đợt vào hàng đợi ký số eSeal Bên A."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
            raise AccessError(_('Chỉ Nhân viên pháp chế, Quản lý hoặc Quản trị viên mới có quyền ký số Bên A.'))
        target_drafts = self.th_draft_ids.filtered(
            lambda d: d.state == 'approved' and d.th_company_sign_state in ('none', 'error')
        )
        if not target_drafts:
            raise UserError(_('Không có phiếu soạn nào ở trạng thái Đã duyệt (chưa ký hoặc lỗi ký) để ký số Bên A.'))
        return target_drafts.action_smartca_sign_company_batch()

    def action_create_official_contracts_batch(self):
        """Tạo Hợp đồng chính thức hàng loạt cho các phiếu soạn đã hoàn tất ký số Bên A trong đợt."""
        self.ensure_one()
        if not (self.env.is_superuser() or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
            raise AccessError(_('Chỉ Nhân viên pháp chế, Quản lý hoặc Quản trị viên mới có quyền tạo hợp đồng chính thức.'))
        target_drafts = self.th_draft_ids.filtered(
            lambda d: d.state == 'company_signed' and d.th_company_sign_state == 'signed'
        )
        if not target_drafts:
            raise UserError(_('Không có phiếu soạn nào đã ký số Bên A thành công để tạo Hợp đồng chính thức.'))
        return target_drafts.action_create_official_contract_batch()
