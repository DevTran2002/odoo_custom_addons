# -*- coding: utf-8 -*-
import hmac
import io
import logging
import os
import re
import zipfile

from odoo import _, fields, http
from odoo.http import content_disposition, request

from odoo.addons.th_collaborator.models.th_collaborator_profile import TH_CONTRACT_ALLOWED_EXTENSIONS

_logger = logging.getLogger(__name__)

TH_UPLOAD_MAX_FILES = 10
TH_UPLOAD_MAX_FILE_SIZE = 10 * 1024 * 1024
TH_BATCH_MAX_CONTRACTS = 100
TH_BATCH_MAX_TOTAL_BYTES = 150 * 1024 * 1024


class ThCollaboratorController(http.Controller):
    """Điều phối cổng nộp hợp đồng trực tuyến công khai và tải tệp hợp đồng nội bộ."""

    def _get_contract_by_token(self, token):
        """Tìm bản ghi hợp đồng theo token upload công khai (dùng sudo cho cổng public và đối chiếu hằng thời gian)."""
        Contract = request.env['th.collaborator.contract']
        if not token or len(token) < 20:
            return Contract.browse()
        contract = Contract.sudo().search([('th_access_token', '=', token)], limit=1)
        if not contract or not hmac.compare_digest(
            str(contract.th_access_token or '').encode('utf-8'),
            str(token).encode('utf-8'),
        ):
            return Contract.browse()
        return contract

    def _render_upload_page(self, values):
        """Hiển thị giao diện trang tải lên hợp đồng công khai."""
        values.update({
            'th_max_files': TH_UPLOAD_MAX_FILES,
            'th_max_file_size_mb': TH_UPLOAD_MAX_FILE_SIZE // (1024 * 1024),
            'th_accept': ','.join(TH_CONTRACT_ALLOWED_EXTENSIONS),
        })
        return request.render('th_collaborator.th_collaborator_upload_page_template', values)

    def _get_upload_block_reason(self, contract):
        """Kiểm tra trạng thái hợp đồng có đang cho phép tiếp nhận tệp từ cổng công khai hay không."""
        if contract.state in ('close', 'cancel'):
            return _('Hợp đồng này đã hoàn tất hoặc đã hủy, cổng tiếp nhận tệp đã đóng.')
        if contract.state in ('submitted', 'pending_sign'):
            return _('Hợp đồng đã được nộp và đang trong quá trình kiểm duyệt, cổng tiếp nhận tệp đã khóa.')
        if contract.state != 'sent':
            return _('Hợp đồng đang trong quá trình soạn thảo, kiểm duyệt nội bộ hoặc chưa phát hành email, cổng tiếp nhận tệp chưa mở.')
        return False

    def _th_save_uploaded_files(self, contract, files, upload_type, ctv_notes):
        """Lưu tệp CTV tải lên từ cổng công khai bằng sudo sau khi đã xác thực token và trạng thái hợp đồng."""
        return contract.sudo()._add_self_contracts(files, upload_type=upload_type, ctv_notes=ctv_notes)

    def _read_uploaded_files(self):
        """Đọc và kiểm tra tính hợp lệ của danh sách tệp người dùng gửi lên."""
        storages = [f for f in request.httprequest.files.getlist('th_contract_files') if f.filename]
        if not storages:
            return [], _('Vui lòng chọn ít nhất 1 file hợp đồng.')
        if len(storages) > TH_UPLOAD_MAX_FILES:
            return [], _('Chỉ được tải tối đa %s file mỗi lần.') % TH_UPLOAD_MAX_FILES
        Profile = request.env['th.collaborator.profile']
        files = []
        for storage in storages:
            file_name = os.path.basename(storage.filename)
            content = storage.read(TH_UPLOAD_MAX_FILE_SIZE + 1)
            if len(content) > TH_UPLOAD_MAX_FILE_SIZE:
                return [], _('File "%s" vượt quá dung lượng cho phép.') % file_name
            if not Profile._is_allowed_contract_file(file_name, content=content):
                return [], _('File "%s" không hợp lệ, chỉ chấp nhận PDF, JPG hoặc PNG.') % file_name
            files.append((file_name, content))
        return files, False

    def _read_attachment_bytes(self, attachment):
        """Đọc nội dung nhị phân từ ir.attachment (ưu tiên raw, dự phòng filestore)."""
        file_content = attachment.raw
        if not file_content and attachment.store_fname:
            full_path = attachment._full_path(attachment.store_fname)
            if os.path.isfile(full_path):
                with open(full_path, 'rb') as f:
                    file_content = f.read()
        return file_content

    def _build_download_filename(self, contract, attachment, sub_idx=0, total_count=1, sep=' - '):
        """Chuẩn hóa tên tệp hợp đồng khi tải đơn lẻ hoặc đóng gói vào tệp ZIP."""
        code = re.sub(r'[\\/:*?"<>|]+', '_', (contract.th_code or f'HD{contract.id}').strip()).strip()
        phone = re.sub(r'[\\/:*?"<>|\s]+', '', str(contract.th_phone or contract.th_collaborator_id.th_phone or 'SDT')).strip()
        ctv_name = re.sub(r'[\\/:*?"<>|]+', '_', (contract.th_collaborator_id.name or 'CTV').strip()).strip()
        type_name = re.sub(r'[\\/:*?"<>|]+', '_', (contract.th_contract_type_ids[0].name if contract.th_contract_type_ids else 'HD').strip()).strip()
        ext = os.path.splitext(attachment.name or '')[1].lower() or '.pdf'
        base = f'{code}{sep}{phone}{sep}{ctv_name}{sep}{type_name}'
        if total_count > 1 and sub_idx:
            return f'{base}_{sub_idx:02d}{ext}'
        return f'{base}{ext}'

    @http.route('/th_collaborator/upload/<string:token>', type='http', auth='public', website=True, methods=['GET'])
    def render_upload_form(self, token, **kwargs):
        """Hiển thị biểu mẫu tiếp nhận tệp hợp đồng trực tuyến cho CTV."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return request.not_found()
        values = {
            'token': token,
            'contract': contract,
            'profile': contract.th_collaborator_id,
        }
        block_reason = self._get_upload_block_reason(contract)
        if block_reason:
            values['error'] = block_reason
            values['is_blocked'] = True
        return self._render_upload_page(values)

    @http.route('/th_collaborator/upload/<string:token>/submit', type='http', auth='public', website=True, methods=['POST'])
    def submit_upload_form(self, token, **kwargs):
        """Xử lý lưu các tệp hợp đồng do CTV gửi lên qua biểu mẫu trực tuyến."""
        contract = self._get_contract_by_token(token)
        if not contract:
            return request.not_found()

        request.env.cr.execute(
            'SELECT pg_try_advisory_xact_lock(hashtext(%s))',
            (f'th_upload_{contract.id}',),
        )
        row = request.env.cr.fetchone()
        if not (row and row[0]):
            return self._render_upload_page({
                'token': token,
                'contract': contract,
                'profile': contract.th_collaborator_id,
                'error': _('Yêu cầu trước đó đang được xử lý, vui lòng đợi vài giây.'),
            })

        contract.invalidate_recordset()
        profile = contract.th_collaborator_id
        values = {
            'token': token,
            'contract': contract,
            'profile': profile,
        }

        block_reason = self._get_upload_block_reason(contract)
        if block_reason:
            values['error'] = block_reason
            values['is_blocked'] = True
            return self._render_upload_page(values)

        files, error = self._read_uploaded_files()
        if error:
            values['error'] = error
            return self._render_upload_page(values)

        upload_type = kwargs.get('th_upload_type', 'signed_template')
        if upload_type not in ('signed_template', 'raw_template'):
            upload_type = 'signed_template'
        ctv_notes = (kwargs.get('th_notes') or '').strip()[:1000]
        self._th_save_uploaded_files(contract, files, upload_type, ctv_notes)

        values['success'] = _('Xin chào %s, hệ thống đã nhận %s file cho hợp đồng "%s" (Mã: %s). Cảm ơn bạn!') % (
            profile.name, len(files), contract.name, contract.th_code)
        return self._render_upload_page(values)

    @http.route('/th_collaborator/download_file', type='http', auth='user', methods=['GET'])
    def download_contract_file(self, contract_id, contract_type='company', **kwargs):
        """Tải trực tiếp tệp hợp đồng về máy người dùng theo tên định dạng chuẩn."""
        try:
            parsed_id = int(contract_id)
        except (ValueError, TypeError):
            return request.not_found()

        contract = request.env['th.collaborator.contract'].browse(parsed_id).exists()
        if not contract:
            return request.not_found()
        contract.check_access_rights('read')
        contract.check_access_rule('read')

        if contract_type == 'company':
            attachments = contract._get_company_mail_attachments()
        elif contract_type == 'self':
            attachments = contract.th_self_attachment_ids
        else:
            attachments = contract.th_final_attachment_id

        if not attachments:
            return request.not_found()

        attachment = attachments[0]
        file_content = self._read_attachment_bytes(attachment)
        if not file_content:
            return request.not_found()

        download_filename = self._build_download_filename(contract, attachment, sep=' - ')
        _logger.info('User %s downloaded contract file for contract %s', request.env.uid, contract.id)
        return request.make_response(
            file_content,
            headers=[
                ('Content-Type', attachment.mimetype or 'application/octet-stream'),
                ('Content-Length', len(file_content)),
                ('Content-Disposition', content_disposition(download_filename)),
            ],
        )

    @http.route('/th_collaborator/download_batch', type='http', auth='user', methods=['GET'])
    def download_batch_contract_files(self, contract_ids='', contract_type='company', company_sign_type='signed', **kwargs):
        """Tải gói tệp ZIP chứa toàn bộ tài liệu hợp đồng của các bản ghi đã chọn."""
        if not contract_ids:
            return request.not_found()

        id_list = [int(i.strip()) for i in contract_ids.split(',') if i.strip().isdigit()][:TH_BATCH_MAX_CONTRACTS]
        if not id_list:
            return request.not_found()

        contracts = request.env['th.collaborator.contract'].browse(id_list).exists()
        if not contracts:
            return request.not_found()

        contracts.check_access_rights('read')
        contracts.check_access_rule('read')

        contracts = contracts.sorted(key=lambda c: (c.th_collaborator_id.th_sequence or 999999, c.id))

        zip_buffer = io.BytesIO()
        used_filenames = set()
        file_count = 0
        total_bytes = 0

        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            for contract in contracts:
                if contract_type == 'company':
                    if company_sign_type == 'all':
                        attachments = contract._get_company_mail_attachments()
                    elif company_sign_type == 'signed':
                        docs = contract.th_document_ids.filtered(lambda d: d.th_document_type == 'company_signed')
                        attachments = docs.mapped('th_attachment_id')
                        if not attachments and contract.th_company_attachment_ids:
                            attachments = contract.th_company_attachment_ids
                    else:
                        docs = contract.th_document_ids.filtered(lambda d: d.th_document_type == 'company_raw')
                        attachments = docs.mapped('th_attachment_id')
                elif contract_type == 'self':
                    attachments = contract.th_self_attachment_ids
                else:
                    attachments = contract.th_final_attachment_id

                if not attachments:
                    continue

                for sub_idx, att in enumerate(attachments, start=1):
                    file_content = self._read_attachment_bytes(att)
                    if not file_content:
                        continue
                    total_bytes += len(file_content)
                    if total_bytes > TH_BATCH_MAX_TOTAL_BYTES:
                        break

                    entry_name = self._build_download_filename(
                        contract, att, sub_idx=sub_idx, total_count=len(attachments), sep='-'
                    )
                    unique_name = entry_name
                    counter = 1
                    while unique_name in used_filenames:
                        name_without_ext, name_ext = os.path.splitext(entry_name)
                        unique_name = f'{name_without_ext}_{counter}{name_ext}'
                        counter += 1

                    used_filenames.add(unique_name)
                    zip_file.writestr(unique_name, file_content)
                    file_count += 1
                if total_bytes > TH_BATCH_MAX_TOTAL_BYTES:
                    break

        if file_count == 0:
            return request.not_found()

        type_suffix = {
            'company': 'HD_CongTy_DaKySo' if company_sign_type == 'signed' else 'HD_CongTy_ChuaKy',
            'self': 'HD_CTV_Nop',
            'final': 'HD_HoanTat',
        }.get(contract_type, 'HopDong')

        today_str = fields.Date.today().strftime('%Y%m%d')
        zip_filename = f'{type_suffix}_{today_str}.zip'
        zip_bytes = zip_buffer.getvalue()

        _logger.info('User %s downloaded batch ZIP %s with %s files for %s contracts',
                     request.env.uid, zip_filename, file_count, len(contracts))

        return request.make_response(
            zip_bytes,
            headers=[
                ('Content-Type', 'application/zip'),
                ('Content-Length', len(zip_bytes)),
                ('Content-Disposition', content_disposition(zip_filename)),
            ],
        )
