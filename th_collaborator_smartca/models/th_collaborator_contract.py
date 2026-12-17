# -*- coding: utf-8 -*-
import uuid
from urllib.parse import quote

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .th_collaborator_sign_transaction import ACTIVE_TX_STATES


class ThCollaboratorContract(models.Model):
    """Mở rộng Hợp đồng CTV để theo dõi tiến trình ký số hai chiều VNPT SmartCA và lịch sử giao dịch."""
    _inherit = 'th.collaborator.contract'

    th_company_sign_state = fields.Selection([
        ('none', 'Chưa ký số'),
        ('signed', 'Đã ký số Bên A'),
    ], string='Trạng thái ký số Bên A', default='none', readonly=True, copy=False, tracking=True, index=True)

    def _auto_init(self):
        """Chuẩn hóa dữ liệu trạng thái ký Bên A cũ trên hợp đồng về giá trị hợp lệ sau khi chuyển quy trình ký sang Phiếu soạn."""
        res = super()._auto_init()
        self.env.cr.execute("""
            UPDATE th_collaborator_contract
            SET th_company_sign_state = 'none'
            WHERE th_company_sign_state IS NOT NULL
              AND th_company_sign_state NOT IN ('none', 'signed')
        """)
        return res

    th_ctv_sign_state = fields.Selection([
        ('none', 'Chưa gửi ký'),
        ('waiting_confirm', 'Chờ xác nhận App'),
        ('signed', 'CTV đã ký số'),
        ('expired', 'Hết hạn 299s'),
        ('rejected', 'CTV từ chối trên App'),
        ('error', 'Lỗi kỹ thuật'),
    ], string='Trạng thái ký số Bên B', default='none', readonly=True, copy=False, tracking=True, index=True)

    th_sign_positions_json = fields.Text(string='Tọa độ chữ ký PDF (JSON)', readonly=True, copy=False)

    th_sign_transaction_ids = fields.One2many(
        'th.collaborator.sign.transaction', 'th_contract_id',
        string='Lịch sử giao dịch ký số')
    th_sign_transaction_count = fields.Integer(
        string='Số giao dịch ký số', compute='_compute_sign_transaction_count')
    th_smartca_sign_url = fields.Char(
        string='Link ký số SmartCA', compute='_compute_smartca_sign_url')

    @api.depends('th_sign_transaction_ids')
    def _compute_sign_transaction_count(self):
        """Đếm tổng số lượt giao dịch ký số phát sinh trên hợp đồng."""
        for rec in self:
            rec.th_sign_transaction_count = len(rec.th_sign_transaction_ids)

    @api.depends('th_access_token')
    def _compute_smartca_sign_url(self):
        """Dựng đường dẫn cổng ký số trực tuyến VNPT SmartCA dành cho CTV."""
        for rec in self:
            rec.th_smartca_sign_url = rec.th_access_token and '%s/th_collaborator/smartca/sign/%s' % (
                rec.get_base_url().rstrip('/'), rec.th_access_token
            ) or False

    def _get_company_mail_attachments(self):
        """Ưu tiên lấy bản công ty đã ký số (company_signed) để đính kèm gửi CTV khi hợp đồng đã ký số Bên A."""
        self.ensure_one()
        signed_docs = self.th_document_ids.filtered(lambda d: d.th_document_type == 'company_signed')
        signed_atts = signed_docs.mapped('th_attachment_id')
        if signed_atts:
            return signed_atts
        return super()._get_company_mail_attachments()

    def _get_contract_mail_template(self):
        """Ưu tiên mẫu email mời ký số SmartCA theo cấu hình hoặc mẫu mặc định khi đã ký số Bên A."""
        if len(self) == 1 and self.th_company_sign_state == 'signed':
            config = self.env['th.collaborator.smartca.config']._get_active_config()
            if config:
                smartca_tpl = self._get_mail_template_from_param(
                    'th_collaborator_smartca.invite_mail_template_id',
                    'th_collaborator_smartca.th_smartca_invite_mail_template',
                )
                if smartca_tpl:
                    return smartca_tpl
        return super()._get_contract_mail_template()

    def _th_get_smartca_fallback_box_config(self, smartca_config=None):
        """Tổng hợp tọa độ dự phòng tầng 3 theo thứ tự ưu tiên từ mẫu hợp đồng đến cấu hình SmartCA chung."""
        self.ensure_one()
        cfg = smartca_config or self.env['th.collaborator.smartca.config']._get_active_config()
        tpl = self.th_contract_template_id

        sign_a_page = cfg.th_default_sign_a_page if cfg else -1
        sign_a_rect = cfg.th_default_sign_a_rect if cfg else '58,132,238,197'
        sign_b_page = cfg.th_default_sign_b_page if cfg else -1
        sign_b_rect = cfg.th_default_sign_b_rect if cfg else '336,132,516,197'

        if tpl:
            if getattr(tpl, 'th_sign_a_rect', False):
                sign_a_rect = tpl.th_sign_a_rect
            if getattr(tpl, 'th_sign_a_page', 0) != 0:
                sign_a_page = tpl.th_sign_a_page
            if getattr(tpl, 'th_sign_b_rect', False):
                sign_b_rect = tpl.th_sign_b_rect
            if getattr(tpl, 'th_sign_b_page', 0) != 0:
                sign_b_page = tpl.th_sign_b_page

        return {
            'th_sign_a_page': sign_a_page,
            'th_sign_a_rect': sign_a_rect,
            'th_sign_b_page': sign_b_page,
            'th_sign_b_rect': sign_b_rect,
        }

    @api.model_create_multi
    def create(self, vals_list):
        """Chặn ghi trực tiếp các trường trạng thái ký số SmartCA qua RPC khi tạo mới hợp đồng."""
        smartca_protected = {'th_company_sign_state', 'th_ctv_sign_state', 'th_sign_positions_json'}
        if not self.env.su:
            for vals in vals_list:
                if smartca_protected.intersection(vals.keys()):
                    raise AccessError(_('Không được phép tự gán trạng thái hoặc dữ liệu kỹ thuật ký số SmartCA.'))
        return super().create(vals_list)

    def _th_cancel_active_sign_transactions(self, reason):
        """Hủy các giao dịch ký số Bên B đang hoạt động và đặt lại trạng thái ký Bên B trên hợp đồng."""
        active_txs = self.env['th.collaborator.sign.transaction'].sudo().search([
            ('th_contract_id', 'in', self.ids),
            ('th_sign_side', '=', 'ctv'),
            ('state', 'in', ACTIVE_TX_STATES),
        ])
        if active_txs:
            active_txs._th_cleanup_prepared_attachment()
            active_txs.write({
                'state': 'cancelled',
                'th_completed_at': fields.Datetime.now(),
                'th_error_message': reason,
            })
        self.sudo().write({
            'th_ctv_sign_state': 'none',
        })

    def write(self, vals):
        """Chặn ghi trực tiếp trường SmartCA và hủy giao dịch ký Bên B khi hủy/trả Dự thảo."""
        smartca_protected = {'th_company_sign_state', 'th_ctv_sign_state', 'th_sign_positions_json'}
        if not self.env.su and smartca_protected.intersection(vals.keys()):
            raise AccessError(_('Không được phép chỉnh sửa trực tiếp trạng thái hoặc dữ liệu kỹ thuật ký số SmartCA.'))

        res = super().write(vals)

        if vals.get('state') in ('cancel', 'draft') and not vals.get('th_draft_id'):
            if not (self.env.su or self.env.user.has_group('th_collaborator.th_role_collaborator_legal')):
                raise AccessError(_('Chỉ Nhân viên pháp chế hoặc Quản lý mới có quyền hủy hoặc trả hợp đồng về Dự thảo.'))
            reason = _('Hợp đồng đã bị hủy.') if vals.get('state') == 'cancel' else _('Hợp đồng đã trả về Dự thảo.')
            self._th_cancel_active_sign_transactions(reason)
        return res

    def action_view_sign_transactions(self):
        """Mở danh sách toàn bộ giao dịch ký số VNPT SmartCA của hợp đồng hiện tại."""
        self.ensure_one()
        return {
            'name': _('Lịch sử ký số - %s') % (self.th_code or self.name),
            'type': 'ir.actions.act_window',
            'res_model': 'th.collaborator.sign.transaction',
            'view_mode': 'tree,form',
            'domain': [('th_contract_id', '=', self.id)],
            'context': {'create': False, 'edit': False},
        }

    def action_preview_contract_pdf(self):
        """Hiển thị bản xem trước đồng bộ trên hợp đồng: ưu tiên tệp PDF đã ký số thay vì HTML thô."""
        self.ensure_one()
        self.check_access_rights('read')
        self.check_access_rule('read')
        signed_doc = self.th_document_ids.filtered(
            lambda d: d.th_document_type == 'final_signed' and d.th_attachment_id.datas
        ).sorted('id', reverse=True)[:1]
        if not signed_doc:
            signed_doc = self.th_document_ids.filtered(
                lambda d: d.th_document_type == 'company_signed' and d.th_attachment_id.datas
            ).sorted('id', reverse=True)[:1]
        if signed_doc:
            att = signed_doc.th_attachment_id
            filename = signed_doc.name or att.name or f'{self.th_code or self.id}_signed.pdf'
            preview_url = f'/web/content/ir.attachment/{att.id}/datas/{quote(filename)}'
            return self.env['th.collaborator.contract.preview.wizard']._th_open_pdf_preview(
                title=self.name or self.th_code or _('Hợp đồng CTV'),
                pdf_datas=att.datas,
                filename=filename,
                preview_url=preview_url,
                contract_id=self.id,
            )
        return super().action_preview_contract_pdf()
