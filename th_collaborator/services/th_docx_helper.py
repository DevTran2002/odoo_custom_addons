# -*- coding: utf-8 -*-
import html
import io
import logging
import os
import re
import shutil
import subprocess
import tempfile

from odoo import _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

try:
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor
    from docxtpl import DocxTemplate
    HAS_DOCX_LIBS = True
except ImportError:
    HAS_DOCX_LIBS = False


PLACEHOLDER_LABELS = [
    ('ctv_name', 'Họ và tên CTV'),
    ('ctv_birthday', 'Ngày sinh (dd/mm/yyyy)'),
    ('ctv_cccd', 'Số CCCD'),
    ('ctv_cccd_date', 'Ngày cấp CCCD'),
    ('ctv_cccd_place', 'Nơi cấp CCCD'),
    ('ctv_permanent_address', 'Địa chỉ thường trú'),
    ('ctv_phone', 'Số điện thoại'),
    ('ctv_email', 'Địa chỉ email'),
    ('ctv_tax_code', 'Mã số thuế cá nhân'),
    ('ctv_bank_account', 'Số tài khoản ngân hàng'),
    ('ctv_bank_name', 'Tại ngân hàng'),
    ('ctv_bank_branch', 'Chi nhánh ngân hàng'),
    ('contract_code', 'Mã hợp đồng'),
    ('contract_name', 'Tên hợp đồng'),
    ('contract_type', 'Tên loại hợp đồng'),
    ('date_start', 'Ngày bắt đầu (dd/mm/yyyy)'),
    ('date_end', 'Ngày kết thúc (dd/mm/yyyy)'),
    ('program', 'Tên chương trình / dự án'),
    ('current_day', 'Ngày hiện tại (dd)'),
    ('current_month', 'Tháng hiện tại (mm)'),
    ('current_year', 'Năm hiện tại (yyyy)'),
    ('th_custom_terms', 'Điều khoản bổ sung / Thỏa thuận riêng'),
    ('th_space_4', 'Khoảng trắng'),
    ('signature_company', 'Chữ ký Bên A (Neo ký số eSeal)'),
    ('signature_collaborator', 'Chữ ký Bên B (Neo ký số SmartCA)'),
]

# Các từ khóa gợi ý tự động ánh xạ dựa trên ngữ cảnh đứng trước/xung quanh chỗ trống
AUTO_GUESS_RULES = [
    (r'(đại\s*diện\s*bên\s*a|bên\s*a\s*\(công\s*ty\)|cty\s*ký)', 'signature_company'),
    (r'(đại\s*diện\s*bên\s*b|bên\s*b\s*\(cộng\s*tác\s*viên\)|người\s*lao\s*động|cộng\s*tác\s*viên\s*ký)', 'signature_collaborator'),
    (r'(họ\s*(và\s*)?tên|ông\s*/\s*bà)', 'ctv_name'),
    (r'(ngày\s*sinh|sinh\s*ngày)', 'ctv_birthday'),
    (r'(số\s*cccd|căn\s*cước|cmnd)', 'ctv_cccd'),
    (r'(ngày\s*cấp)', 'ctv_cccd_date'),
    (r'(nơi\s*cấp|cơ\s*quan\s*cấp)', 'ctv_cccd_place'),
    (r'(thường\s*trú|địa\s*chỉ|hộ\s*khẩu)', 'ctv_permanent_address'),
    (r'(điện\s*thoại|sđt|di\s*động)', 'ctv_phone'),
    (r'(email|thư\s*điện\s*tử)', 'ctv_email'),
    (r'(mã\s*số\s*thuế|mst)', 'ctv_tax_code'),
    (r'(số\s*tài\s*khoản|stk|tài\s*khoản\s*ngân\s*hàng)', 'ctv_bank_account'),
    (r'(chi\s*nhánh)', 'ctv_bank_branch'),
    (r'(tại\s*ngân\s*hàng|ngân\s*hàng)', 'ctv_bank_name'),
    (r'(mã\s*hợp\s*đồng|hợp\s*đồng\s*số|số\s*hđ)', 'contract_code'),
    (r'(loại\s*hợp\s*đồng)', 'contract_type'),
    (r'(chương\s*trình|dự\s*án)', 'program'),
    (r'(từ\s*ngày|ngày\s*bắt\s*đầu|hiệu\s*lực\s*từ)', 'date_start'),
    (r'(đến\s*ngày|ngày\s*kết\s*thúc)', 'date_end'),
    (r'(điều\s*khoản\s*bổ\s*sung|thỏa\s*thuận\s*khác)', 'th_custom_terms'),
]

SLOT_PATTERN = re.compile(
    r'(\{\{\s*[a-zA-Z0-9_]+\s*\}\}'
    r'|\[[^\]]{1,40}\]'
    r'|\.{3,}|_{3,}|…{2,})'
)


def _require_docx_libs():
    """Kiểm tra thư viện python-docx và docxtpl đã được cài đặt trong môi trường Python."""
    if not HAS_DOCX_LIBS:
        raise UserError(_(
            'Máy chủ chưa cài đặt thư viện python-docx và docxtpl. '
            'Vui lòng cài đặt bằng lệnh: pip install python-docx docxtpl'
        ))


def _iter_all_paragraphs(doc):
    """Duyệt toàn bộ đoạn văn bản trong thân tài liệu và các bảng (tránh lặp ô đã gộp)."""
    for idx, p in enumerate(doc.paragraphs):
        yield f'p_{idx}', f'Đoạn {idx + 1}', p

    seen_tcs = set()

    def _walk_tables(tables, prefix_key, prefix_label):
        for t_idx, tbl in enumerate(tables):
            for r_idx, row in enumerate(tbl.rows):
                for c_idx, cell in enumerate(row.cells):
                    if cell._tc in seen_tcs:
                        continue
                    seen_tcs.add(cell._tc)
                    for p_idx, p in enumerate(cell.paragraphs):
                        key = f'{prefix_key}t_{t_idx}_r_{r_idx}_c_{c_idx}_p_{p_idx}'
                        label = f'{prefix_label}Bảng {t_idx + 1} (Dòng {r_idx + 1}, Cột {c_idx + 1})'
                        yield key, label, p
                    if cell.tables:
                        yield from _walk_tables(
                            cell.tables,
                            f'{prefix_key}t_{t_idx}_r_{r_idx}_c_{c_idx}_',
                            f'{prefix_label}Bảng {t_idx + 1}.'
                        )

    yield from _walk_tables(doc.tables, '', '')


def _merge_adjacent_runs(paragraph):
    """Gộp các thẻ w:r liền kề có cùng định dạng w:rPr để tránh Word xé lẻ chỗ trống khi sửa nhiều lần."""
    runs = list(paragraph.runs)
    if len(runs) <= 1:
        return

    prev_run = runs[0]
    for cur_run in runs[1:]:
        prev_el = prev_run._r
        cur_el = cur_run._r
        # Chỉ gộp khi hai thẻ w:r nằm liền kề trực tiếp trong XML của đoạn
        if prev_el.getnext() is not cur_el:
            prev_run = cur_run
            continue

        prev_rpr = prev_el.find(qn('w:rPr'))
        cur_rpr = cur_el.find(qn('w:rPr'))
        prev_xml = prev_rpr.xml if prev_rpr is not None else ''
        cur_xml = cur_rpr.xml if cur_rpr is not None else ''

        # Không gộp nếu run chứa ảnh, tab hoặc ngắt trang
        has_special = any(
            el.find(qn(tag)) is not None
            for el in (prev_el, cur_el)
            for tag in ('w:drawing', 'w:pict', 'w:br', 'w:tab')
        )
        if prev_xml == cur_xml and not has_special:
            prev_run.text = (prev_run.text or '') + (cur_run.text or '')
            cur_el.getparent().remove(cur_el)
        else:
            prev_run = cur_run


def _guess_field_code(context_text, raw_token):
    """Gợi ý mã trường dữ liệu phù hợp dựa trên ngữ cảnh tiếng Việt xung quanh chỗ trống."""
    existing_match = re.match(r'^\{\{\s*([a-zA-Z0-9_]+)\s*\}\}$', raw_token.strip())
    if existing_match:
        code = existing_match.group(1)
        valid_codes = {item[0] for item in PLACEHOLDER_LABELS}
        return code if code in valid_codes else False

    lowered = (context_text or '').lower()
    for pattern, code in AUTO_GUESS_RULES:
        if re.search(pattern, lowered):
            return code

    # Gợi ý ngày / tháng / năm theo từ đứng ngay trước chỗ trống
    if re.search(r'ngày\s*$', lowered):
        return 'current_day'
    if re.search(r'tháng\s*$', lowered):
        return 'current_month'
    if re.search(r'năm\s*$', lowered):
        return 'current_year'
    return False


def scan_docx_slots(docx_bytes):
    """Quét file .docx để tìm danh sách các chỗ trống (dấu chấm, ngoặc vuông hoặc thẻ có sẵn) cần ánh xạ."""
    _require_docx_libs()
    doc = Document(io.BytesIO(docx_bytes))
    slots = []

    for base_key, label, paragraph in _iter_all_paragraphs(doc):
        _merge_adjacent_runs(paragraph)
        text = paragraph.text or ''
        if not text.strip():
            continue

        # Bỏ qua các ký hiệu neo nội bộ nếu đã được chèn
        matches = list(SLOT_PATTERN.finditer(text))
        for m_idx, m in enumerate(matches):
            token = m.group(0)
            if token in ('[[TH_SIGN_A]]', '[[TH_SIGN_B]]'):
                continue

            start = max(0, m.start() - 45)
            end = min(len(text), m.end() + 25)
            snippet = text[start:end].replace('\n', ' ').strip()
            prefix_ctx = text[max(0, m.start() - 50):m.start()]
            guessed = _guess_field_code(prefix_ctx + ' ' + snippet, token)

            slots.append({
                'slot_key': f'{base_key}_m_{m_idx}',
                'location_label': label,
                'context_text': snippet,
                'raw_token': token,
                'guessed_code': guessed,
                'is_existing_tag': bool(re.match(r'^\{\{\s*[a-zA-Z0-9_]+\s*\}\}$', token.strip())),
            })

        # Nếu là ô bảng chữ ký (ví dụ "ĐẠI DIỆN BÊN A" hoặc "ĐẠI DIỆN BÊN B") mà chưa có chỗ trống bên dưới
        if not matches and '_c_' in base_key:
            lowered = text.lower()
            if 'đại diện bên a' in lowered:
                slots.append({
                    'slot_key': f'{base_key}_sig_a',
                    'location_label': label,
                    'context_text': f'[Chèn vùng ký Bên A dưới dòng]: {text.strip()[:70]}',
                    'raw_token': '__APPEND_SIGN_A__',
                    'guessed_code': 'signature_company',
                    'is_existing_tag': False,
                })
            elif 'đại diện bên b' in lowered:
                slots.append({
                    'slot_key': f'{base_key}_sig_b',
                    'location_label': label,
                    'context_text': f'[Chèn vùng ký Bên B dưới dòng]: {text.strip()[:70]}',
                    'raw_token': '__APPEND_SIGN_B__',
                    'guessed_code': 'signature_collaborator',
                    'is_existing_tag': False,
                })

    return slots


def _replace_match_in_paragraph(paragraph, match_index, replacement_text):
    """Thay thế đúng vị trí khớp thứ match_index trong đoạn văn bản mà vẫn giữ nguyên w:rPr của vị trí đó."""
    _merge_adjacent_runs(paragraph)
    full_text = paragraph.text or ''
    matches = [
        m for m in SLOT_PATTERN.finditer(full_text)
        if m.group(0) not in ('[[TH_SIGN_A]]', '[[TH_SIGN_B]]')
    ]
    if match_index >= len(matches):
        return False

    target = matches[match_index]
    t_start, t_end = target.start(), target.end()

    # Ánh xạ từng run theo khoảng vị trí ký tự [r_start, r_end)
    pos = 0
    replaced = False
    for run in list(paragraph.runs):
        r_text = run.text or ''
        r_start = pos
        r_end = pos + len(r_text)
        pos = r_end

        if r_end <= t_start or r_start >= t_end:
            continue

        # Run giao với vùng cần thay thế
        keep_left = r_text[:max(0, t_start - r_start)]
        keep_right = r_text[max(0, t_end - r_start):]
        if not replaced:
            run.text = keep_left + replacement_text + keep_right
            replaced = True
        else:
            run.text = keep_left + keep_right

    return replaced


def _append_signature_anchor_paragraph(paragraph, placeholder_tag):
    """Chèn thêm đoạn chứa thẻ chữ ký ngay bên dưới đoạn tiêu đề trong cùng ô bảng."""
    parent = paragraph._p.getparent()
    idx = list(parent).index(paragraph._p)

    new_p = OxmlElement('w:p')
    ppr = OxmlElement('w:pPr')
    spacing = OxmlElement('w:spacing')
    spacing.set(qn('w:before'), '120')
    spacing.set(qn('w:after'), '120')
    ppr.append(spacing)
    jc = OxmlElement('w:jc')
    jc.set(qn('w:val'), 'center')
    ppr.append(jc)
    keep_together = OxmlElement('w:keepTogether')
    ppr.append(keep_together)
    new_p.append(ppr)

    new_r = OxmlElement('w:r')
    new_t = OxmlElement('w:t')
    new_t.text = placeholder_tag
    new_r.append(new_t)
    new_p.append(new_r)

    parent.insert(idx + 1, new_p)


def apply_mapping_to_docx(docx_bytes, mapping_items):
    """Ghi các thẻ trộn dữ liệu đã chọn vào đúng vị trí trong file .docx gốc."""
    _require_docx_libs()
    doc = Document(io.BytesIO(docx_bytes))
    para_map = {base_key: p for base_key, _lbl, p in _iter_all_paragraphs(doc)}

    # Gom ánh xạ theo đoạn văn bản và thay từ cuối lên đầu để không làm lệch chỉ số ký tự
    per_para_edits = {}
    append_edits = []
    for item in mapping_items:
        code = item.get('field_code')
        slot_key = item.get('slot_key', '')
        raw_token = item.get('raw_token', '')
        if not code or not slot_key:
            continue

        if raw_token in ('__APPEND_SIGN_A__', '__APPEND_SIGN_B__'):
            base_key = slot_key.rsplit('_sig_', 1)[0]
            append_edits.append((base_key, f'{{{{ {code} }}}}'))
        elif '_m_' in slot_key:
            base_key, idx_str = slot_key.rsplit('_m_', 1)
            per_para_edits.setdefault(base_key, []).append((int(idx_str), f'{{{{ {code} }}}}'))

    for base_key, edits in per_para_edits.items():
        paragraph = para_map.get(base_key)
        if not paragraph:
            continue
        for match_idx, repl in sorted(edits, key=lambda x: x[0], reverse=True):
            _replace_match_in_paragraph(paragraph, match_idx, repl)

    for base_key, tag in append_edits:
        paragraph = para_map.get(base_key)
        if paragraph:
            # Bật keep_with_next cho dòng tiêu đề để tránh tách trang với khung chữ ký
            paragraph.paragraph_format.keep_with_next = True
            _append_signature_anchor_paragraph(paragraph, tag)

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def check_docx_signature_tags(docx_bytes):
    """Kiểm tra file .docx đã có đủ thẻ chữ ký Bên A và Bên B hay chưa."""
    _require_docx_libs()
    doc = Document(io.BytesIO(docx_bytes))
    all_text = []
    for _k, _lbl, p in _iter_all_paragraphs(doc):
        _merge_adjacent_runs(p)
        all_text.append(p.text or '')
    joined = '\n'.join(all_text)
    has_a = bool(re.search(r'\{\{\s*signature_company\s*\}\}|\[\[TH_SIGN_A\]\]', joined))
    has_b = bool(re.search(r'\{\{\s*signature_collaborator\s*\}\}|\[\[TH_SIGN_B\]\]', joined))
    return has_a, has_b


def _style_signature_anchor_runs(doc):
    """Đặt cỡ chữ 4pt và màu trắng #FFFFFF cho riêng ký hiệu neo [[TH_SIGN_A]] và [[TH_SIGN_B]] sau khi trộn."""
    markers = ('[[TH_SIGN_A]]', '[[TH_SIGN_B]]')
    for _k, _lbl, paragraph in _iter_all_paragraphs(doc):
        _merge_adjacent_runs(paragraph)
        if not any(m in (paragraph.text or '') for m in markers):
            continue
        paragraph.paragraph_format.keep_together = True
        for run in list(paragraph.runs):
            r_text = run.text or ''
            for marker in markers:
                if marker in r_text:
                    # Nếu run chỉ chứa đúng marker thì đổi style trực tiếp; nếu lẫn chữ khác thì tách phần marker
                    if r_text == marker:
                        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                        run.font.size = Pt(4)
                    else:
                        before, _sep, after = r_text.partition(marker)
                        run.text = before
                        p_el = paragraph._p
                        r_idx = list(p_el).index(run._r)
                        m_run = paragraph.add_run(marker)
                        m_run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                        m_run.font.size = Pt(4)
                        p_el.remove(m_run._r)
                        p_el.insert(r_idx + 1, m_run._r)
                        if after:
                            a_run = paragraph.add_run(after)
                            p_el.remove(a_run._r)
                            p_el.insert(r_idx + 2, a_run._r)


def render_docx_template(docx_bytes, context_vals):
    """Trộn dữ liệu vào file .docx bằng docxtpl và định dạng ký hiệu neo chữ ký màu trắng 4pt."""
    _require_docx_libs()
    tpl = DocxTemplate(io.BytesIO(docx_bytes))
    ctx = dict(context_vals or {})
    ctx['signature_company'] = '[[TH_SIGN_A]]'
    ctx['signature_collaborator'] = '[[TH_SIGN_B]]'
    tpl.render(ctx)

    mid_buf = io.BytesIO()
    tpl.save(mid_buf)
    mid_buf.seek(0)
    doc = Document(mid_buf)
    _style_signature_anchor_runs(doc)

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def find_libreoffice_binary(custom_path=None):
    """Tìm đường dẫn tệp thực thi soffice của LibreOffice trên Windows hoặc Linux."""
    candidates = []
    if custom_path:
        candidates.append(custom_path)
    for cmd in ('soffice', 'libreoffice'):
        found = shutil.which(cmd)
        if found:
            candidates.append(found)
    candidates.extend([
        r'C:\Program Files\LibreOffice\program\soffice.exe',
        r'C:\Program Files (x86)\LibreOffice\program\soffice.exe',
        '/usr/bin/soffice',
        '/usr/bin/libreoffice',
    ])
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return False


def convert_docx_to_pdf(docx_bytes, custom_soffice_path=None):
    """Chuyển đổi tệp .docx sang PDF thông qua LibreOffice Headless với profile cô lập cho đa tiến trình."""
    soffice_bin = find_libreoffice_binary(custom_soffice_path)
    if not soffice_bin:
        raise UserError(_(
            'Không tìm thấy phần mềm LibreOffice (soffice) trên máy chủ để kết xuất PDF từ file Word. '
            'Vui lòng cài đặt LibreOffice hoặc cấu hình tham số hệ thống "th_collaborator.libreoffice_path".'
        ))

    with tempfile.TemporaryDirectory(prefix='th_docx2pdf_') as tmp_dir:
        in_path = os.path.join(tmp_dir, 'contract.docx')
        profile_dir = os.path.join(tmp_dir, 'lo_profile')
        os.makedirs(profile_dir, exist_ok=True)
        with open(in_path, 'wb') as f:
            f.write(docx_bytes)

        profile_uri = 'file:///' + profile_dir.replace('\\', '/').lstrip('/')
        cmd = [
            soffice_bin,
            f'-env:UserInstallation={profile_uri}',
            '--headless',
            '--norestore',
            '--nolockcheck',
            '--convert-to', 'pdf',
            '--outdir', tmp_dir,
            in_path,
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=60,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise UserError(_('Quá thời gian chuyển đổi tệp Word sang PDF qua LibreOffice (60 giây).'))

        pdf_path = os.path.join(tmp_dir, 'contract.pdf')
        if proc.returncode != 0 or not os.path.isfile(pdf_path):
            err_msg = (proc.stderr or proc.stdout or b'').decode('utf-8', errors='replace')
            _logger.error('Lỗi LibreOffice khi chuyển PDF (mã %s): %s', proc.returncode, err_msg)
            raise UserError(_('Không thể chuyển file Word sang PDF: %s') % (err_msg[:300] or 'Lỗi không xác định'))

        with open(pdf_path, 'rb') as f:
            return f.read()


def _render_paragraph_html(paragraph):
    """Chuyển một đoạn văn bản Word sang thẻ HTML giữ nguyên căn lề, chữ đậm/nghiêng và khoảng trắng/tab."""
    _merge_adjacent_runs(paragraph)
    align = _get_alignment_name(paragraph)
    run_parts = []
    for run in paragraph.runs:
        txt = (run.text or '').replace('[[TH_SIGN_A]]', '').replace('[[TH_SIGN_B]]', '')
        if not txt:
            continue
        styles = []
        if run.bold:
            styles.append('font-weight: bold')
        if run.italic:
            styles.append('font-style: italic')
        if run.underline:
            styles.append('text-decoration: underline')
        if run.font and run.font.size:
            styles.append(f'font-size: {round(run.font.size.pt, 1)}pt')
        style_attr = f' style="{"; ".join(styles)}"' if styles else ''
        run_parts.append(f'<span{style_attr}>{html.escape(txt)}</span>')

    inner = ''.join(run_parts) if run_parts else '&nbsp;'
    return (
        f'<p style="margin: 3px 0; text-align: {align}; white-space: pre-wrap; tab-size: 6;">'
        f'{inner}</p>'
    )


def _table_has_visible_borders(tbl):
    """Kiểm tra bảng trong Word có đường viền hiển thị hay là bảng căn bố cục không viền."""
    tbl_pr = tbl._tbl.find(qn('w:tblPr'))
    if tbl_pr is None:
        return False
    borders = tbl_pr.find(qn('w:tblBorders'))
    if borders is not None:
        for edge in borders:
            val = edge.get(qn('w:val'))
            if val and val not in ('none', 'nil'):
                return True
        return False
    # Nếu bảng dùng tblStyle kiểu TableGrid thì mặc định có viền
    tbl_style = tbl_pr.find(qn('w:tblStyle'))
    if tbl_style is not None:
        style_val = (tbl_style.get(qn('w:val')) or '').lower()
        if 'grid' in style_val:
            return True
    return False


def extract_docx_preview_html(docx_bytes):
    """Trích xuất bản xem trước HTML giữ căn lề, định dạng chữ và trạng thái viền bảng từ tệp .docx."""
    _require_docx_libs()
    doc = Document(io.BytesIO(docx_bytes))
    parts = [
        '<div style="font-family: \'Times New Roman\', serif; font-size: 13pt; line-height: 1.45; '
        'color: #000; background: #fff; padding: 24px 32px; border: 1px solid #e2e8f0; border-radius: 6px;">'
    ]

    p_by_el = {p._p: p for p in doc.paragraphs}
    tbl_by_el = {tbl._tbl: tbl for tbl in doc.tables}
    seen_tcs = set()

    for child in doc.element.body.iterchildren():
        tag = child.tag.split('}')[-1]
        if tag == 'p' and child in p_by_el:
            parts.append(_render_paragraph_html(p_by_el[child]))
        elif tag == 'tbl' and child in tbl_by_el:
            tbl = tbl_by_el[child]
            has_border = _table_has_visible_borders(tbl)
            td_border = 'border: 1px solid #475569;' if has_border else 'border: none;'
            col_widths = _get_table_col_widths_pct(tbl)
            colgroup_html = ''
            if col_widths:
                cols = ''.join(f'<col style="width: {w}%;"/>' for w in col_widths)
                colgroup_html = f'<colgroup>{cols}</colgroup>'
            parts.append(
                f'<table style="width: 100%; border-collapse: collapse; margin: 8px 0; table-layout: fixed;">'
                f'{colgroup_html}'
            )
            for row in tbl.rows:
                parts.append('<tr>')
                for cell in row.cells:
                    if cell._tc in seen_tcs:
                        continue
                    seen_tcs.add(cell._tc)
                    cell_html = ''.join(_render_paragraph_html(cp) for cp in cell.paragraphs)
                    parts.append(
                        f'<td style="padding: 3px 6px; vertical-align: top; {td_border}">'
                        f'{cell_html or "&nbsp;"}</td>'
                    )
                parts.append('</tr>')
            parts.append('</table>')

    parts.append('</div>')
    return ''.join(parts)


def _get_alignment_name(paragraph):
    """Quy đổi thuộc tính căn lề của đoạn Word sang tên căn lề CSS."""
    align_val = paragraph.alignment
    if align_val is None:
        return 'left'
    mapping = {0: 'left', 1: 'center', 2: 'right', 3: 'justify'}
    return mapping.get(int(align_val), 'left')


def _get_table_col_widths_pct(tbl):
    """Đọc tỷ lệ phần trăm độ rộng các cột từ w:tblGrid của bảng trong Word."""
    tbl_grid = tbl._tbl.find(qn('w:tblGrid'))
    widths = []
    if tbl_grid is not None:
        for gc in tbl_grid.findall(qn('w:gridCol')):
            w_val = gc.get(qn('w:w'))
            if w_val and w_val.isdigit():
                widths.append(int(w_val))
    if not widths and tbl.columns:
        for col in tbl.columns:
            if col.width:
                widths.append(int(col.width))
    total = sum(widths)
    if total <= 0:
        return []
    return [round(w * 100.0 / total, 2) for w in widths]


def _serialize_paragraph(para_key, paragraph):
    """Chuyển một đoạn văn bản Word thành dữ liệu JSON phục vụ hiển thị và đặt thẻ tương tác."""
    _merge_adjacent_runs(paragraph)
    runs_data = []
    for run in paragraph.runs:
        r_text = run.text or ''
        if not r_text:
            continue
        size_pt = None
        if run.font and run.font.size:
            size_pt = round(run.font.size.pt, 1)
        runs_data.append({
            'text': r_text,
            'bold': bool(run.bold),
            'italic': bool(run.italic),
            'underline': bool(run.underline),
            'size_pt': size_pt,
        })
    return {
        'para_key': para_key,
        'align': _get_alignment_name(paragraph),
        'text': paragraph.text or '',
        'runs': runs_data,
    }


def _find_signature_anchor_targets(doc):
    """Tự động tìm đoạn tiêu đề ký Bên A và Bên B ở cuối tài liệu để chèn vùng neo chữ ký."""
    all_paras = list(_iter_all_paragraphs(doc))
    sig_a_key = False
    sig_b_key = False

    # Ưu tiên cụm "đại diện bên a/b" trong bảng hoặc đoạn văn, lấy lần xuất hiện cuối cùng
    for key, _lbl, p in all_paras:
        txt = (p.text or '').strip().lower()
        if not txt:
            continue
        if re.search(r'(đại\s*diện\s*bên\s*a|bên\s*a\s*ký|đại\s*diện\s*công\s*ty)', txt):
            sig_a_key = key
        if re.search(r'(đại\s*diện\s*bên\s*b|bên\s*b\s*ký|cộng\s*tác\s*viên\s*ký)', txt):
            sig_b_key = key

    # Dự phòng nếu mẫu chỉ ghi ngắn gọn "BÊN A" và "BÊN B" trong cùng một bảng ở cuối văn bản
    if (not sig_a_key or not sig_b_key) and doc.tables:
        last_tbl = doc.tables[-1]
        for r_idx, row in enumerate(last_tbl.rows):
            for c_idx, cell in enumerate(row.cells):
                for p_idx, p in enumerate(cell.paragraphs):
                    txt = (p.text or '').strip().lower()
                    if not sig_a_key and txt in ('bên a', 'đại diện bên a'):
                        sig_a_key = f't_{len(doc.tables) - 1}_r_{r_idx}_c_{c_idx}_p_{p_idx}'
                    if not sig_b_key and txt in ('bên b', 'đại diện bên b'):
                        sig_b_key = f't_{len(doc.tables) - 1}_r_{r_idx}_c_{c_idx}_p_{p_idx}'

    return sig_a_key, sig_b_key


def extract_docx_structure(docx_bytes):
    """Trích xuất toàn bộ cấu trúc đoạn văn bản, bảng và vị trí chữ ký tự động của file .docx."""
    _require_docx_libs()
    doc = Document(io.BytesIO(docx_bytes))
    all_items = list(_iter_all_paragraphs(doc))
    para_key_by_el = {p._p: key for key, _lbl, p in all_items}

    blocks = []
    seen_tcs = set()
    p_by_el = {p._p: p for p in doc.paragraphs}
    tbl_by_el = {tbl._tbl: tbl for tbl in doc.tables}

    for child in doc.element.body.iterchildren():
        tag = child.tag.split('}')[-1]
        if tag == 'p' and child in p_by_el:
            p = p_by_el[child]
            p_key = para_key_by_el.get(p._p)
            if p_key:
                blocks.append({'type': 'p', **_serialize_paragraph(p_key, p)})
        elif tag == 'tbl' and child in tbl_by_el:
            tbl = tbl_by_el[child]
            rows_data = []
            for row in tbl.rows:
                row_cells = []
                for cell in row.cells:
                    if cell._tc in seen_tcs:
                        continue
                    seen_tcs.add(cell._tc)
                    cell_paras = []
                    for cp in cell.paragraphs:
                        cp_key = para_key_by_el.get(cp._p)
                        if cp_key:
                            cell_paras.append(_serialize_paragraph(cp_key, cp))
                    row_cells.append({'paragraphs': cell_paras})
                if row_cells:
                    rows_data.append(row_cells)
            blocks.append({
                'type': 'tbl',
                'col_widths': _get_table_col_widths_pct(tbl),
                'rows': rows_data,
            })

    sig_a_key, sig_b_key = _find_signature_anchor_targets(doc)
    has_a, has_b = check_docx_signature_tags(docx_bytes)
    return {
        'blocks': blocks,
        'auto_sign_a_key': sig_a_key,
        'auto_sign_b_key': sig_b_key,
        'has_sign_a': has_a or bool(sig_a_key),
        'has_sign_b': has_b or bool(sig_b_key),
    }


def _insert_tag_at_offset(paragraph, offset, length, tag_text, auto_space=True):
    """Chèn hoặc thay thế chuỗi tại đúng vị trí ký tự offset trong đoạn Word, giữ nguyên định dạng w:rPr."""
    _merge_adjacent_runs(paragraph)
    runs = list(paragraph.runs)
    full_text = paragraph.text or ''
    offset = max(0, min(offset, len(full_text)))
    length = max(0, min(length, len(full_text) - offset))

    if auto_space:
        # Thêm khoảng trắng nhẹ nếu chèn ngay sát dấu hai chấm hoặc chữ đứng trước/sau
        left_char = full_text[offset - 1] if offset > 0 else ''
        right_char = full_text[offset + length] if (offset + length) < len(full_text) else ''
        prefix_space = ' ' if left_char and not left_char.isspace() else ''
        suffix_space = ' ' if right_char and not right_char.isspace() else ''
        final_tag = f'{prefix_space}{tag_text}{suffix_space}'
    else:
        final_tag = tag_text

    if not runs:
        paragraph.add_run(final_tag)
        return

    if length == 0 and offset == len(full_text):
        runs[-1].text = (runs[-1].text or '') + final_tag
        return

    t_start = offset
    t_end = offset + length
    pos = 0
    inserted = False
    for run in runs:
        r_text = run.text or ''
        r_start = pos
        r_end = pos + len(r_text)
        pos = r_end

        if length == 0:
            if not inserted and r_start <= t_start <= r_end:
                rel = t_start - r_start
                run.text = r_text[:rel] + final_tag + r_text[rel:]
                inserted = True
        else:
            if r_end <= t_start or r_start >= t_end:
                continue
            keep_left = r_text[:max(0, t_start - r_start)]
            keep_right = r_text[max(0, t_end - r_start):]
            if not inserted:
                run.text = keep_left + final_tag + keep_right
                inserted = True
            else:
                run.text = keep_left + keep_right

    if not inserted:
        runs[-1].text = (runs[-1].text or '') + final_tag


def update_docx_paragraph_text(docx_bytes, para_key, new_text):
    """Cập nhật lại nội dung chữ của một đoạn trong file .docx, giữ nguyên định dạng cơ bản của đoạn."""
    _require_docx_libs()
    doc = Document(io.BytesIO(docx_bytes))
    para_map = {base_key: p for base_key, _lbl, p in _iter_all_paragraphs(doc)}
    paragraph = para_map.get(para_key)
    if not paragraph:
        return docx_bytes

    _merge_adjacent_runs(paragraph)
    runs = list(paragraph.runs)
    if not runs:
        paragraph.add_run(new_text or '')
    else:
        runs[0].text = new_text or ''
        for extra_run in runs[1:]:
            extra_run._r.getparent().remove(extra_run._r)

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def apply_placements_to_docx(docx_bytes, placements, auto_sign_anchors=True):
    """Ghi các hộp trường người dùng đã đặt lên giao diện và tự động gắn hai vùng chữ ký vào file .docx."""
    _require_docx_libs()
    doc = Document(io.BytesIO(docx_bytes))
    para_map = {base_key: p for base_key, _lbl, p in _iter_all_paragraphs(doc)}

    # 1. Chèn các thẻ người dùng tự chọn/kéo thả (sắp xếp offset giảm dần trên cùng 1 đoạn)
    per_para = {}
    for item in (placements or []):
        p_key = item.get('para_key')
        code = item.get('code')
        if not p_key or not code or p_key not in para_map:
            continue
        offset = int(item.get('offset') or 0)
        length = int(item.get('length') or 0)
        if code == 'th_space_4':
            per_para.setdefault(p_key, []).append((offset, length, '    ', False))
        else:
            per_para.setdefault(p_key, []).append((offset, length, f'{{{{ {code} }}}}', True))

    for p_key, edits in per_para.items():
        paragraph = para_map[p_key]
        for offset, length, tag_text, auto_space in sorted(edits, key=lambda x: x[0], reverse=True):
            _insert_tag_at_offset(paragraph, offset, length, tag_text, auto_space=auto_space)

    # 2. Tự động gắn vùng chữ ký Bên A và Bên B nếu chưa có trong văn bản
    if auto_sign_anchors:
        has_a, has_b = check_docx_signature_tags(docx_bytes)
        placed_codes = {item.get('code') for item in (placements or [])}
        sig_a_key, sig_b_key = _find_signature_anchor_targets(doc)

        if not has_a and 'signature_company' not in placed_codes and sig_a_key and sig_a_key in para_map:
            p_a = para_map[sig_a_key]
            p_a.paragraph_format.keep_with_next = True
            _append_signature_anchor_paragraph(p_a, '{{ signature_company }}')

        if not has_b and 'signature_collaborator' not in placed_codes and sig_b_key and sig_b_key in para_map:
            p_b = para_map[sig_b_key]
            p_b.paragraph_format.keep_with_next = True
            _append_signature_anchor_paragraph(p_b, '{{ signature_collaborator }}')

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
