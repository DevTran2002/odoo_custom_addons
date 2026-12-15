# -*- coding: utf-8 -*-
import logging

from odoo import models

from ..services import th_crypto_helper

_logger = logging.getLogger(__name__)


class QueueJob(models.Model):
    """Tự động giải phóng giao dịch và hợp đồng ký số ngay khi queue job xử lý lô bị hủy hoặc thất bại."""
    _inherit = 'queue.job'

    def write(self, vals):
        """Kích hoạt thu hồi giao dịch ký số Bên A tức thì khi trạng thái job chuyển sang cancelled hoặc failed."""
        res = super().write(vals)
        new_state = vals.get('state')
        if new_state in ('cancelled', 'failed'):
            sign_jobs = self.filtered(
                lambda j: j.model_name == 'th.collaborator.sign.transaction'
                and j.method_name == '_job_process_company_sign_batch'
            )
            if sign_jobs:
                reason = vals.get('exc_message') or vals.get('result') or ''
                try:
                    with self.env.cr.savepoint():
                        self.env['th.collaborator.sign.transaction'].sudo()._th_release_by_dead_jobs(
                            sign_jobs,
                            target_state='cancelled' if new_state == 'cancelled' else 'failed',
                            reason=reason,
                        )
                except Exception as exc:
                    _logger.warning(
                        'Không thể tự động giải phóng giao dịch khi job %s đổi trạng thái %s: %s',
                        sign_jobs.mapped('uuid'), new_state, th_crypto_helper.sanitize_log_text(str(exc), max_len=200),
                    )
        return res
