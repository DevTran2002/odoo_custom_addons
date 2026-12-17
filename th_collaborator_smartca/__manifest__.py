# -*- coding: utf-8 -*-
{
    'name': 'Hợp đồng CTV - Kết nối VNPT SmartCA',
    'summary': 'Tích hợp ký số hai chiều VNPT SmartCA (eSeal Bên A và App SmartCA Bên B) cho Hợp đồng CTV',
    'author': 'AUM',
    'version': '16.0.1.0.0',
    'license': 'LGPL-3',
    'category': 'Human Resources',
    'depends': ['th_collaborator', 'queue_job'],
    'external_dependencies': {
        'python': ['cryptography', 'requests', 'pyhanko', 'asn1crypto', 'fitz', 'PIL'],
    },
    'assets': {
        'web.assets_backend': [
            'th_collaborator_smartca/static/src/scss/th_smartca_backend.scss',
        ],
        'web.assets_frontend': [
            'th_collaborator_smartca/static/src/js/th_smartca_portal.js',
        ],
    },
    'data': [
        'security/ir.model.access.csv',
        'security/th_smartca_rules.xml',
        'data/th_smartca_queue_job_data.xml',
        'data/th_smartca_mail_template_data.xml',
        'wizard/th_smartca_totp_wizard_views.xml',
        'wizard/th_smartca_preview_wizard_views.xml',
        'views/res_config_settings_views.xml',
        'views/th_collaborator_smartca_config_views.xml',
        'views/th_collaborator_sign_transaction_views.xml',
        'views/th_collaborator_signing_batch_views.xml',
        'views/th_collaborator_contract_draft_views.xml',
        'views/th_collaborator_contract_views.xml',
        'views/th_collaborator_contract_template_views.xml',
        'views/th_smartca_portal_templates.xml',
        'views/th_smartca_menus.xml',
    ],
    'installable': True,
    'application': False,
}
