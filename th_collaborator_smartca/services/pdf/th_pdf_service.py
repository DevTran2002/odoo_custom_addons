# -*- coding: utf-8 -*-
import base64
import hashlib
import io
import logging
import os
from datetime import datetime, timedelta, timezone

from odoo import _
from odoo.exceptions import UserError

from . import th_pdf_locator

_logger = logging.getLogger(__name__)
VN_TZ = timezone(timedelta(hours=7))

try:
    from asn1crypto import algos, cms, x509
    from cryptography.hazmat.primitives import hashes as crypto_hashes
    from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
    from pyhanko.pdf_utils.font.opentype import GlyphAccumulatorFactory
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.pdf_utils.text import TextBoxStyle
    from pyhanko.sign import fields as sig_fields
    from pyhanko.sign.diff_analysis import ModificationLevel
    from pyhanko.sign.general import as_signing_certificate_v2
    from pyhanko.sign.signers import pdf_byterange, pdf_signer
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko.stamp import TextStampStyle
    from pyhanko_certvalidator import ValidationContext
    HAS_PYHANKO = True
except ImportError:
    HAS_PYHANKO = False

FIELD_NAME_COMPANY = 'Signature_Company_A'
FIELD_NAME_CTV = 'Signature_CTV_B'
RESERVED_CONTENTS_BYTES = 16384


def _require_pyhanko():
    """Kiểm tra các thư viện pyHanko và asn1crypto đã được cài đặt trên môi trường Python."""
    if not HAS_PYHANKO:
        raise UserError(_(
            'Máy chủ chưa cài đặt thư viện pyHanko để đóng gói chữ ký số PDF PAdES. '
            'Vui lòng cài đặt pyHanko==0.17.2.'
        ))


def _find_vietnamese_font_path():
    """Tìm đường dẫn phông chữ TrueType hỗ trợ tiếng Việt UTF-8 trong module hoặc trên hệ điều hành."""
    module_font = os.path.abspath(
        os.path.join(os.path.dirname(__file__), '..', '..', 'static', 'fonts', 'times.ttf')
    )
    candidates = [
        module_font,
        r'C:\Windows\Fonts\times.ttf',
        r'C:\Windows\Fonts\arial.ttf',
        '/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf',
        '/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf',
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _decode_cert_der(cert_b64):
    """Giải mã chuỗi chứng thư Base64 hoặc PEM sang dữ liệu nhị phân DER và đối tượng asn1crypto x509."""
    if not cert_b64:
        raise UserError(_('Thiếu dữ liệu chứng thư số để chuẩn bị vùng ký PDF.'))
    text = str(cert_b64).strip()
    if '-----BEGIN CERTIFICATE-----' in text:
        lines = [
            line.strip() for line in text.splitlines()
            if line.strip() and not line.strip().startswith('-----')
        ]
        text = ''.join(lines)
    der_bytes = base64.b64decode(text)
    cert_obj = x509.Certificate.load(der_bytes)
    return der_bytes, cert_obj


def _build_signed_attrs(first_hash_bytes, cert_obj, signing_dt_utc):
    """Dựng tập thuộc tính SignedAttrs chuẩn CMS/PAdES (contentType, messageDigest, signingTime, signingCertificateV2)."""
    signing_cert_v2 = as_signing_certificate_v2(cert_obj, hash_algo='sha256')

    attrs = cms.CMSAttributes([
        cms.CMSAttribute({
            'type': 'content_type',
            'values': ['data'],
        }),
        cms.CMSAttribute({
            'type': 'message_digest',
            'values': [first_hash_bytes],
        }),
        cms.CMSAttribute({
            'type': 'signing_time',
            'values': [cms.Time({'utc_time': signing_dt_utc})],
        }),
        cms.CMSAttribute({
            'type': 'signing_certificate_v2',
            'values': [signing_cert_v2],
        }),
    ])
    return attrs


def _build_stamp_style(signer_meta, visual_opts=None):
    """Khởi tạo kiểu hiển thị khung chữ ký tiếng Việt UTF-8 trên PDF."""
    visual_opts = visual_opts or {}
    signer_name = str(signer_meta.get('signer_name') or 'Người ký').replace('%', '%%')
    issuer_name = str(signer_meta.get('issuer_name') or 'VNPT SmartCA').replace('%', '%%')
    sign_time_str = str(
        signer_meta.get('signing_time_display') or datetime.now(VN_TZ).strftime('%d/%m/%Y %H:%M:%S')
    ).replace('%', '%%')

    stamp_text = (
        f"Ký bởi: {signer_name}\n"
        f"Ngày ký: {sign_time_str}\n"
        f"Xác thực: {issuer_name}"
    )

    font_path = _find_vietnamese_font_path()
    stamp_kwargs = {}
    if font_path:
        stamp_kwargs['text_box_style'] = TextBoxStyle(
            font=GlyphAccumulatorFactory(font_path),
            font_size=8,
        )

    background = None
    stamp_img_b64 = visual_opts.get('stamp_image_b64')
    if stamp_img_b64:
        try:
            from PIL import Image
            from pyhanko.pdf_utils.images import PdfImage
            img_bytes = base64.b64decode(stamp_img_b64)
            pil_img = Image.open(io.BytesIO(img_bytes))
            background = PdfImage(pil_img)
        except Exception as exc:
            _logger.warning('Không thể nạp ảnh con dấu công ty cho khung chữ ký PDF: %s', str(exc))
            background = None

    return TextStampStyle(
        stamp_text=stamp_text,
        border_width=1,
        background=background,
        background_opacity=0.25 if background else 0.0,
        **stamp_kwargs,
    )


def locate_signature_boxes(pdf_bytes, fallback_config=None, sides=('company', 'ctv')):
    """Quét tìm số trang và tọa độ khung chữ ký Bên A / Bên B trên tệp PDF."""
    return th_pdf_locator.locate_signature_boxes(pdf_bytes, fallback_config=fallback_config, sides=sides)


def prepare_signature_field(pdf_bytes, sign_box, cert_b64, signer_meta=None, visual_opts=None):
    """Chèn ô chữ ký, dự trữ /Contents 16.384 bytes theo Incremental Update và tính mã băm tầng 2 (secondHash)."""
    _require_pyhanko()
    signer_meta = signer_meta or {}
    side = signer_meta.get('side', 'company')
    field_name = signer_meta.get('field_name') or (
        FIELD_NAME_COMPANY if side == 'company' else FIELD_NAME_CTV
    )

    _cert_der_bytes, cert_obj = _decode_cert_der(cert_b64)
    page_idx_0 = max(0, int(sign_box.get('page', 1)) - 1)
    rect = tuple(float(v) for v in sign_box['rect'])

    writer = IncrementalPdfFileWriter(io.BytesIO(pdf_bytes), strict=False)
    total_pages = len(writer.root['/Pages']['/Kids']) if '/Pages' in writer.root else 1
    if page_idx_0 >= total_pages:
        raise UserError(_('Số trang ký (%s) vượt quá tổng số trang của tệp PDF (%s).') % (page_idx_0 + 1, total_pages))
    field_spec = sig_fields.SigFieldSpec(
        sig_field_name=field_name,
        on_page=page_idx_0,
        box=rect,
    )
    cms_embedder = pdf_signer.PdfCMSEmbedder(new_field_spec=field_spec)
    coro = cms_embedder.write_cms(field_name, writer, existing_fields_only=False)
    next(coro)

    signing_dt_utc = datetime.now(timezone.utc).replace(microsecond=0)
    stamp_style = _build_stamp_style(signer_meta, visual_opts=visual_opts)
    appearance_setup = pdf_signer.SigAppearanceSetup(
        style=stamp_style,
        name=signer_meta.get('signer_name') or field_name,
        timestamp=signing_dt_utc,
    )

    sig_obj = pdf_byterange.SignatureObject(
        timestamp=signing_dt_utc,
        subfilter=sig_fields.SigSeedSubFilter.ADOBE_PKCS7_DETACHED,
        name=signer_meta.get('signer_name') or field_name,
        reason=signer_meta.get('reason') or 'Ký số hợp đồng cộng tác viên',
        location=signer_meta.get('location') or 'Việt Nam',
        bytes_reserved=RESERVED_CONTENTS_BYTES * 2,
    )
    coro.send(pdf_signer.SigObjSetup(
        sig_placeholder=sig_obj,
        appearance_setup=appearance_setup,
    ))

    prepared_digest, output_stream = coro.send(pdf_signer.SigIOSetup(md_algorithm='sha256'))
    prepared_pdf_bytes = output_stream.getvalue()

    first_hash_bytes = prepared_digest.document_digest
    signed_attrs = _build_signed_attrs(first_hash_bytes, cert_obj, signing_dt_utc)
    signed_attrs_der = signed_attrs.dump()
    second_hash_hex = hashlib.sha256(signed_attrs_der).hexdigest()

    sign_context = {
        'reserved_region_start': prepared_digest.reserved_region_start,
        'reserved_region_end': prepared_digest.reserved_region_end,
        'document_digest_b64': base64.b64encode(first_hash_bytes).decode('ascii'),
        'signed_attrs_der_b64': base64.b64encode(signed_attrs_der).decode('ascii'),
    }
    return prepared_pdf_bytes, second_hash_hex, sign_context


def embed_signature(
    prepared_pdf_bytes,
    signature_b64,
    sign_context,
    cert_b64,
    cert_chain_b64=None,
    timestamp_b64=None,
):
    """Xác minh chữ ký RSA thô trên SignedAttrs đã lưu và đóng gói khối CMS SignedData vào đúng vùng /Contents."""
    _require_pyhanko()
    if not signature_b64:
        raise UserError(_('Không có dữ liệu chữ ký số trả về từ VNPT để nhúng vào PDF.'))

    sig_bytes = base64.b64decode(str(signature_b64).strip())
    signed_attrs_der = base64.b64decode(sign_context['signed_attrs_der_b64'])
    cert_der_bytes, cert_obj = _decode_cert_der(cert_b64)

    from cryptography import x509 as crypto_x509
    from cryptography.hazmat.backends import default_backend
    crypto_cert = crypto_x509.load_der_x509_certificate(cert_der_bytes, backend=default_backend())
    public_key = crypto_cert.public_key()
    try:
        public_key.verify(
            sig_bytes,
            signed_attrs_der,
            asym_padding.PKCS1v15(),
            crypto_hashes.SHA256(),
        )
    except Exception as exc:
        raise UserError(_('Chữ ký số trả về từ VNPT không khớp với mã băm tài liệu: %s') % str(exc))

    signed_attrs_obj = cms.CMSAttributes.load(signed_attrs_der)
    signer_id = cms.SignerIdentifier({
        'issuer_and_serial_number': cms.IssuerAndSerialNumber({
            'issuer': cert_obj.issuer,
            'serial_number': cert_obj.serial_number,
        })
    })

    unsigned_attrs = None
    if timestamp_b64:
        try:
            tst_bytes = base64.b64decode(str(timestamp_b64).strip())
            tst_info = cms.ContentInfo.load(tst_bytes)
            unsigned_attrs = cms.CMSAttributes([
                cms.CMSAttribute({
                    'type': 'signature_time_stamp_token',
                    'values': [tst_info],
                })
            ])
        except Exception as exc:
            _logger.warning('Bỏ qua dấu thời gian TSA do dữ liệu không hợp lệ: %s', str(exc))

    signer_info = cms.SignerInfo({
        'version': 'v1',
        'sid': signer_id,
        'digest_algorithm': algos.DigestAlgorithm({'algorithm': 'sha256'}),
        'signed_attrs': signed_attrs_obj,
        'signature_algorithm': algos.SignedDigestAlgorithm({'algorithm': 'sha256_rsa'}),
        'signature': sig_bytes,
        'unsigned_attrs': unsigned_attrs,
    })

    certs_list = [cms.CertificateChoices({'certificate': cert_obj})]
    seen_der = {cert_der_bytes}
    for chain_item in (cert_chain_b64 or []):
        try:
            c_der, c_obj = _decode_cert_der(chain_item)
            if c_der not in seen_der:
                seen_der.add(c_der)
                certs_list.append(cms.CertificateChoices({'certificate': c_obj}))
        except Exception as exc:
            _logger.warning('Bỏ qua chứng thư chuỗi CA không hợp lệ: %s', str(exc))
            continue

    signed_data = cms.SignedData({
        'version': 'v1',
        'digest_algorithms': [algos.DigestAlgorithm({'algorithm': 'sha256'})],
        'encap_content_info': {'content_type': 'data'},
        'certificates': certs_list,
        'signer_infos': [signer_info],
    })
    content_info = cms.ContentInfo({
        'content_type': 'signed_data',
        'content': signed_data,
    })
    if len(content_info.dump()) > RESERVED_CONTENTS_BYTES:
        raise UserError(_('Kích thước gói chữ ký CMS vượt quá vùng dự trữ /Contents của tệp PDF.'))

    prepared_digest = pdf_byterange.PreparedByteRangeDigest(
        document_digest=base64.b64decode(sign_context['document_digest_b64']),
        reserved_region_start=int(sign_context['reserved_region_start']),
        reserved_region_end=int(sign_context['reserved_region_end']),
    )
    out_stream = io.BytesIO(prepared_pdf_bytes)
    prepared_digest.fill_with_cms(out_stream, content_info)
    return out_stream.getvalue()


def verify_pdf_signatures(pdf_bytes):
    """Đọc tệp PDF, kiểm tra tính toàn vẹn /ByteRange, chữ ký mật mã và bảo toàn nội dung từng Revision."""
    _require_pyhanko()
    reader = PdfFileReader(io.BytesIO(pdf_bytes), strict=False)
    results = []
    for emb_sig in reader.embedded_signatures:
        signer_cert = emb_sig.signer_cert
        if not signer_cert:
            results.append({
                'field_name': emb_sig.field_name,
                'intact': False,
                'valid': False,
                'diff_ok': False,
                'summary': _('Ô chữ ký không chứa chứng thư số hợp lệ.'),
            })
            continue
        vc = ValidationContext(trust_roots=[signer_cert], allow_fetching=False)
        status = validate_pdf_signature(emb_sig, vc)
        diff_ok = bool(
            status.modification_level in (
                ModificationLevel.NONE,
                ModificationLevel.LTA_UPDATES,
                ModificationLevel.FORM_FILLING,
            )
        )
        results.append({
            'field_name': emb_sig.field_name,
            'intact': bool(status.intact),
            'valid': bool(status.valid),
            'diff_ok': diff_ok,
            'subject': signer_cert.subject.human_friendly if signer_cert else '',
            'issuer': signer_cert.issuer.human_friendly if signer_cert else '',
            'serial_number': format(signer_cert.serial_number, 'x') if signer_cert else '',
            'signing_time': status.signer_reported_dt.isoformat() if status.signer_reported_dt else '',
        })
    return results
