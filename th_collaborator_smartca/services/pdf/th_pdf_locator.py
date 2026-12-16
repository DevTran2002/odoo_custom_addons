# -*- coding: utf-8 -*-
import re

from odoo import _
from odoo.exceptions import UserError

try:
    import fitz
    HAS_PYMUPDF = True
except ImportError:
    fitz = None
    HAS_PYMUPDF = False

ANCHOR_TAGS = {
    'company': '[[TH_SIGN_A]]',
    'ctv': '[[TH_SIGN_B]]',
}

LABEL_PATTERNS = {
    'company': re.compile(r'đại\s*diện\s*bên\s*a', re.IGNORECASE),
    'ctv': re.compile(r'đại\s*diện\s*bên\s*b', re.IGNORECASE),
}

BOX_WIDTH = 190.0
BOX_HEIGHT = 105.0
MARGIN_X = 20.0
MARGIN_Y = 20.0


def _require_pymupdf():
    """Kiểm tra thư viện PyMuPDF (fitz) đã được cài đặt trên môi trường Python."""
    if not HAS_PYMUPDF:
        raise UserError(_(
            'Máy chủ chưa cài đặt thư viện PyMuPDF (fitz). '
            'Vui lòng cài đặt để sử dụng tính năng định vị chữ ký số trên PDF.'
        ))


def _clamp(value, min_val, max_val):
    """Giới hạn giá trị tọa độ trong khoảng an toàn của khổ trang PDF."""
    if max_val < min_val:
        return min_val
    return max(min_val, min(value, max_val))


def _top_left_center_to_pdf_rect(cx, cy_top_left, page_w, page_h):
    """Quy đổi tâm tọa độ top-left của PyMuPDF sang khung chữ ký bottom-left chuẩn PDF [llx, lly, urx, ury]."""
    llx = _clamp(cx - (BOX_WIDTH / 2.0), MARGIN_X, page_w - MARGIN_X - BOX_WIDTH)
    urx = llx + BOX_WIDTH
    cy_bottom_left = page_h - cy_top_left
    lly = _clamp(cy_bottom_left - (BOX_HEIGHT / 2.0), MARGIN_Y, page_h - MARGIN_Y - BOX_HEIGHT)
    ury = lly + BOX_HEIGHT
    return [round(llx, 2), round(lly, 2), round(urx, 2), round(ury, 2)]


def _parse_rect_string(rect_str):
    """Phân tích chuỗi tọa độ dạng 'llx,lly,urx,ury' thành danh sách 4 số thực."""
    if not rect_str:
        return None
    parts = [p.strip() for p in str(rect_str).split(',') if p.strip()]
    if len(parts) != 4:
        return None
    try:
        vals = [round(float(p), 2) for p in parts]
    except ValueError:
        return None
    if vals[2] <= vals[0] or vals[3] <= vals[1]:
        return None
    return vals


def _find_by_anchor_tag(doc, side):
    """Tầng 1: Quét toàn bộ trang tìm chính xác thẻ neo [[TH_SIGN_A]] hoặc [[TH_SIGN_B]], ưu tiên lần xuất hiện cuối."""
    tag = ANCHOR_TAGS[side]
    found = None
    for page_idx in range(len(doc)):
        page = doc[page_idx]
        rects = page.search_for(tag)
        if rects:
            rect = rects[-1]
            cx = (rect.x0 + rect.x1) / 2.0
            cy = (rect.y0 + rect.y1) / 2.0
            page_rect = page.rect
            pdf_rect = _top_left_center_to_pdf_rect(cx, cy, page_rect.width, page_rect.height)
            found = {
                'page': page_idx + 1,
                'rect': pdf_rect,
                'source': 'anchor_tag',
            }
    return found


def _find_by_label_fallback(doc, side):
    """Tầng 2: Quét 2 trang cuối theo từng dòng văn bản tìm 'ĐẠI DIỆN BÊN A/B' để tránh gộp nhầm 2 cột bảng."""
    pattern = LABEL_PATTERNS[side]
    total_pages = len(doc)
    start_idx = max(0, total_pages - 2)
    found = None
    for page_idx in range(start_idx, total_pages):
        page = doc[page_idx]
        page_rect = page.rect
        page_dict = page.get_text('dict') or {}
        for block in page_dict.get('blocks', []):
            for line in block.get('lines', []):
                line_text = ' '.join(
                    (span.get('text') or '') for span in line.get('spans', [])
                )
                text_norm = re.sub(r'\s+', ' ', line_text).strip()
                if pattern.search(text_norm):
                    bbox = line.get('bbox') or block.get('bbox')
                    cx = (bbox[0] + bbox[2]) / 2.0
                    cy_top_left = bbox[3] + 12.0 + (BOX_HEIGHT / 2.0)
                    pdf_rect = _top_left_center_to_pdf_rect(cx, cy_top_left, page_rect.width, page_rect.height)
                    found = {
                        'page': page_idx + 1,
                        'rect': pdf_rect,
                        'source': 'label_fallback',
                    }
    return found


def _find_by_config_fallback(doc, side, fallback_config):
    """Tầng 3: Đọc tọa độ dự phòng từ cấu hình mẫu hợp đồng hoặc hồ sơ cấu hình SmartCA."""
    if not fallback_config or not isinstance(fallback_config, dict):
        return None
    total_pages = len(doc)
    if side == 'company':
        raw_page = fallback_config.get('th_sign_a_page')
        raw_rect = fallback_config.get('th_sign_a_rect')
    else:
        raw_page = fallback_config.get('th_sign_b_page')
        raw_rect = fallback_config.get('th_sign_b_rect')

    parsed_rect = _parse_rect_string(raw_rect) if isinstance(raw_rect, str) else raw_rect
    if not parsed_rect or len(parsed_rect) != 4:
        return None
    try:
        vals = [round(float(x), 2) for x in parsed_rect]
    except (ValueError, TypeError):
        return None

    try:
        page_num = int(raw_page or -1)
    except (ValueError, TypeError):
        page_num = -1
    if page_num <= 0:
        page_num = total_pages
    page_num = max(1, min(page_num, total_pages))

    page_rect = doc[page_num - 1].rect
    llx = _clamp(vals[0], 0.0, max(0.0, page_rect.width - 1.0))
    lly = _clamp(vals[1], 0.0, max(0.0, page_rect.height - 1.0))
    urx = _clamp(vals[2], llx + 1.0, page_rect.width)
    ury = _clamp(vals[3], lly + 1.0, page_rect.height)

    return {
        'page': page_num,
        'rect': [round(llx, 2), round(lly, 2), round(urx, 2), round(ury, 2)],
        'source': 'config_fallback',
    }


def locate_signature_boxes(pdf_bytes, fallback_config=None, sides=('company', 'ctv')):
    """Quét tệp PDF theo chiến lược 3 tầng để xác định số trang (từ 1) và khung tọa độ chữ ký Bên A / Bên B."""
    _require_pymupdf()
    if not pdf_bytes:
        raise UserError(_('Không có dữ liệu tệp PDF để quét tọa độ chữ ký.'))

    try:
        doc = fitz.open(stream=pdf_bytes, filetype='pdf')
    except Exception:
        raise UserError(_('Tệp PDF hợp đồng không hợp lệ hoặc bị hỏng cấu trúc.'))
    try:
        if len(doc) == 0:
            raise UserError(_('Tệp PDF hợp đồng không có trang nào hợp lệ.'))

        result = {}
        side_labels = {'company': 'Bên A (Công ty)', 'ctv': 'Bên B (CTV)'}
        for side in sides:
            box = _find_by_anchor_tag(doc, side)
            if not box:
                box = _find_by_label_fallback(doc, side)
            if not box:
                box = _find_by_config_fallback(doc, side, fallback_config)
            if not box:
                raise UserError(_(
                    'Không xác định được vị trí đặt chữ ký %s trên tệp PDF. '
                    'Vui lòng kiểm tra lại thẻ neo chữ ký trong mẫu hoặc cấu hình tọa độ dự phòng.'
                ) % side_labels.get(side, side))
            result[side] = box
        return result
    finally:
        doc.close()
