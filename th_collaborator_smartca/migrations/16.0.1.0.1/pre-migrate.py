# -*- coding: utf-8 -*-
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Dọn sạch metadata mồ côi của wizard th.collaborator.smartca.totp.wizard trước khi Odoo chạy _process_end."""
    if not version:
        return

    removed_model = 'th.collaborator.smartca.totp.wizard'

    cr.execute(
        """
        DELETE FROM ir_model_data
        WHERE model = 'ir.model.fields.selection'
          AND res_id IN (
              SELECT s.id
              FROM ir_model_fields_selection s
              JOIN ir_model_fields f ON f.id = s.field_id
              WHERE f.model = %s
          )
        """,
        (removed_model,),
    )
    cr.execute(
        """
        DELETE FROM ir_model_fields_selection
        WHERE field_id IN (
            SELECT id FROM ir_model_fields WHERE model = %s
        )
        """,
        (removed_model,),
    )
    cr.execute(
        """
        DELETE FROM ir_model_data
        WHERE module = 'th_collaborator_smartca'
          AND (name LIKE %s OR name LIKE %s)
        """,
        ('%totp_wizard%', '%smartca_totp_wizard%'),
    )
    cr.execute("DELETE FROM ir_ui_view WHERE model = %s", (removed_model,))
    cr.execute("DELETE FROM ir_model_access WHERE model_id IN (SELECT id FROM ir_model WHERE model = %s)", (removed_model,))
    cr.execute("DELETE FROM ir_model_fields WHERE model = %s", (removed_model,))
    cr.execute("DELETE FROM ir_model WHERE model = %s", (removed_model,))
    cr.execute("DROP TABLE IF EXISTS th_collaborator_smartca_totp_wizard")

    cr.execute("SELECT to_regclass('public.th_collaborator_sign_transaction')")
    if cr.fetchone()[0]:
        cr.execute(
            """
            UPDATE th_collaborator_sign_transaction
            SET state = 'failed'
            WHERE state = 'retry_waiting'
            """
        )

    _logger.info('Đã dọn metadata mồ côi của %s trong pre-migrate 16.0.1.0.1.', removed_model)
