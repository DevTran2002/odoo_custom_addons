# -*- coding: utf-8 -*-
import logging
import re
import unicodedata

from odoo import _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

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

ANCHOR_LINK_IDS = {
    'company': 'TH_SIGN_A',
    'ctv': 'TH_SIGN_B',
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


def _normalize_pdf_text(text):
    """Chuẩn hóa Unicode NFC và gom khoảng trắng thừa để khớp regex ổn định trên PDF Linux."""
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', str(text or ''))).strip()


def _adjust_anchor_cy_below_label(page, side, cx, cy):
    """Đẩy tâm khung chữ ký xuống dưới tiêu đề ĐẠI DIỆN BÊN A/B nếu thẻ neo trên PDF cũ nằm quá sát nhãn."""
    pattern = LABEL_PATTERNS[side]
    min_gap = 6.0
    label_bottom = None
    page_dict = page.get_text('dict') or {}
    for block in page_dict.get('blocks', []):
        for line in block.get('lines', []):
            line_text = ' '.join(
                (span.get('text') or '') for span in line.get('spans', [])
            )
            text_norm = _normalize_pdf_text(line_text)
            if not pattern.search(text_norm):
                continue
            bbox = line.get('bbox') or block.get('bbox')
            if not bbox:
                continue
            x0, _y0, x1, y1 = bbox
            if (x0 - 20.0) <= cx <= (x1 + 20.0) and y1 <= cy + 4.0:
                if label_bottom is None or y1 > label_bottom:
                    label_bottom = y1
    if label_bottom is not None and (cy - (BOX_HEIGHT / 2.0)) < (label_bottom + min_gap):
        return label_bottom + min_gap + (BOX_HEIGHT / 2.0)
    return cy


def _find_by_link_annotation(doc, side):
    """Tầng 0: Quét PDF Link Annotation / Named Destination theo #TH_SIGN_A hoặc #TH_SIGN_B (độc lập với font/ToUnicode)."""
    anchor_id = ANCHOR_LINK_IDS[side]
    target_re = re.compile(rf'(?:#|/){re.escape(anchor_id)}$', re.IGNORECASE)
    found = None
    for page_idx in range(len(doc)):
        page = doc[page_idx]
        page_rect = page.rect
        for link in (page.get_links() or []):
            target = str(link.get('nameddest') or link.get('uri') or '').strip()
            if not target or not target_re.search(target):
                continue
            raw_rect = link.get('from')
            if not raw_rect:
                continue
            rect = fitz.Rect(raw_rect)
            if rect.width <= 0 or rect.height <= 0:
                continue
            cx = (rect.x0 + rect.x1) / 2.0
            cy = (rect.y0 + rect.y1) / 2.0
            pdf_rect = _top_left_center_to_pdf_rect(cx, cy, page_rect.width, page_rect.height)
            found = {
                'page': page_idx + 1,
                'rect': pdf_rect,
                'source': 'anchor_link',
            }
    if found:
        return found

    if hasattr(doc, 'resolve_names'):
        try:
            dests = doc.resolve_names() or {}
        except Exception:
            dests = {}
        for name, info in dests.items():
            if not target_re.search(str(name or '').strip()):
                continue
            page_idx = info.get('page')
            to_pt = info.get('to')
            if page_idx is None or not to_pt or not (0 <= int(page_idx) < len(doc)):
                continue
            page_rect = doc[int(page_idx)].rect
            x_left = float(to_pt[0])
            y_top_bottom_left = float(to_pt[1])
            cy_top_left = (page_rect.height - y_top_bottom_left) + (BOX_HEIGHT / 2.0)
            cx = x_left + (BOX_WIDTH / 2.0)
            pdf_rect = _top_left_center_to_pdf_rect(cx, cy_top_left, page_rect.width, page_rect.height)
            found = {
                'page': int(page_idx) + 1,
                'rect': pdf_rect,
                'source': 'anchor_dest',
            }
    return found


def _find_by_anchor_tag(doc, side):
    """Tầng 1: Quét toàn bộ trang tìm chính xác thẻ neo [[TH_SIGN_A]] hoặc [[TH_SIGN_B]], ưu tiên lần xuất hiện cuối."""
    tag = ANCHOR_TAGS[side]
    tag_compact = tag.replace(' ', '')
    found = None
    for page_idx in range(len(doc)):
        page = doc[page_idx]
        rects = page.search_for(tag)
        if rects:
            rect = rects[-1]
            cx = (rect.x0 + rect.x1) / 2.0
            cy = (rect.y0 + rect.y1) / 2.0
            cy = _adjust_anchor_cy_below_label(page, side, cx, cy)
            page_rect = page.rect
            pdf_rect = _top_left_center_to_pdf_rect(cx, cy, page_rect.width, page_rect.height)
            found = {
                'page': page_idx + 1,
                'rect': pdf_rect,
                'source': 'anchor_tag',
            }
            continue
        page_dict = page.get_text('dict') or {}
        for block in page_dict.get('blocks', []):
            for line in block.get('lines', []):
                joined = ''.join((span.get('text') or '') for span in line.get('spans', []))
                compact = re.sub(r'\s+', '', unicodedata.normalize('NFC', joined))
                if tag_compact in compact:
                    bbox = line.get('bbox') or block.get('bbox')
                    if bbox:
                        cx = (bbox[0] + bbox[2]) / 2.0
                        cy = (bbox[1] + bbox[3]) / 2.0
                        cy = _adjust_anchor_cy_below_label(page, side, cx, cy)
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
                text_norm = _normalize_pdf_text(line_text)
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
            box = _find_by_link_annotation(doc, side)
            if not box:
                box = _find_by_anchor_tag(doc, side)
            if not box:
                box = _find_by_label_fallback(doc, side)
                if box:
                    _logger.warning('Không tìm thấy thẻ neo chữ ký %s, chuyển sang định vị theo nhãn (%s).', side, box)
            if not box:
                box = _find_by_config_fallback(doc, side, fallback_config)
                if box:
                    _logger.warning('Không tìm thấy thẻ neo lẫn nhãn chữ ký %s, phải dùng tọa độ dự phòng config_fallback (%s).', side, box)
            if not box:
                raise UserError(_(
                    'Không xác định được vị trí đặt chữ ký %s trên tệp PDF. '
                    'Vui lòng kiểm tra lại thẻ neo chữ ký trong mẫu hoặc cấu hình tọa độ dự phòng.'
                ) % side_labels.get(side, side))
            result[side] = box
        return result
    finally:
        doc.close()
