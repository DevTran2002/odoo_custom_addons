# -*- coding: utf-8 -*-
import html
import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from copy import deepcopy
from pathlib import Path

from jinja2.sandbox import SandboxedEnvironment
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

MAX_DOCX_FILE_BYTES = 20 * 1024 * 1024
MAX_DOCX_UNCOMPRESSED_BYTES = 80 * 1024 * 1024

ALLOWED_PLACEHOLDER_CODES = {
    'ctv_name',
    'ctv_birthday',
    'ctv_cccd',
    'ctv_cccd_date',
    'ctv_cccd_place',
    'ctv_permanent_address',
    'ctv_phone',
    'ctv_email',
    'ctv_tax_code',
    'ctv_bank_account',
    'ctv_bank_name',
    'ctv_bank_branch',
    'contract_code',
    'contract_name',
    'contract_type',
    'date_start',
    'date_end',
    'program',
    'current_day',
    'current_month',
    'current_year',
    'th_space_4',
    'signature_company',
    'signature_collaborator',
}


def _require_docx_libs():
    """Kiểm tra thư viện python-docx và docxtpl đã được cài đặt trong môi trường Python."""
    if not HAS_DOCX_LIBS:
        raise UserError(_(
            'Máy chủ chưa cài đặt thư viện python-docx và docxtpl. '
            'Vui lòng cài đặt bằng lệnh: pip install python-docx docxtpl'
        ))


def _validate_docx_bytes(docx_bytes):
    """Kiểm tra tệp Word hợp lệ về magic bytes ZIP, giới hạn dung lượng và chống giải nén quá cỡ (ZIP bomb)."""
    if not docx_bytes or len(docx_bytes) < 4 or not docx_bytes[:4] == b'PK\x03\x04':
        raise UserError(_('Tệp tải lên không đúng định dạng Word (.docx) hợp lệ.'))
    if len(docx_bytes) > MAX_DOCX_FILE_BYTES:
        raise UserError(_('Tệp Word (.docx) vượt quá dung lượng tối đa cho phép (20 MB).'))
    try:
        with zipfile.ZipFile(io.BytesIO(docx_bytes), 'r') as zf:
            names = zf.namelist()
            if 'word/document.xml' not in names:
                raise UserError(_('Tệp .docx thiếu cấu trúc word/document.xml hợp lệ.'))
            total_uncompressed = sum(info.file_size for info in zf.infolist())
            if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                raise UserError(_('Dung lượng nội dung giải nén của tệp Word vượt ngưỡng an toàn cho phép.'))
            for info in zf.infolist():
                if info.filename.lower().endswith('.xml'):
                    chunk = zf.read(info.filename)[:4096].upper()
                    if b'<!DOCTYPE' in chunk or b'<!ENTITY' in chunk:
                        raise UserError(_('Tệp Word (.docx) chứa khai báo thực thể XML không an toàn.'))
    except zipfile.BadZipFile:
        raise UserError(_('Tệp Word (.docx) bị hỏng hoặc không phải tệp nén hợp lệ.'))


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
        if prev_el.getnext() is not cur_el:
            prev_run = cur_run
            continue

        prev_rpr = prev_el.find(qn('w:rPr'))
        cur_rpr = cur_el.find(qn('w:rPr'))
        prev_xml = prev_rpr.xml if prev_rpr is not None else ''
        cur_xml = cur_rpr.xml if cur_rpr is not None else ''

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


def _check_doc_signature_tags(doc):
    """Kiểm tra đối tượng Document đã mở có đủ thẻ chữ ký Bên A và Bên B hay chưa."""
    all_text = []
    for _k, _lbl, p in _iter_all_paragraphs(doc):
        _merge_adjacent_runs(p)
        all_text.append(p.text or '')
    joined = '\n'.join(all_text)
    has_a = bool(re.search(r'\{\{\s*signature_company\s*\}\}|\[\[TH_SIGN_A\]\]', joined))
    has_b = bool(re.search(r'\{\{\s*signature_collaborator\s*\}\}|\[\[TH_SIGN_B\]\]', joined))
    return has_a, has_b


def check_docx_signature_tags(docx_bytes):
    """Kiểm tra file .docx đã có đủ thẻ chữ ký Bên A và Bên B hay chưa."""
    _require_docx_libs()
    _validate_docx_bytes(docx_bytes)
    doc = Document(io.BytesIO(docx_bytes))
    return _check_doc_signature_tags(doc)


def _copy_run_rpr(src_run, dst_run):
    """Sao chép định dạng chữ w:rPr từ run gốc sang run mới tách."""
    rpr = src_run._r.find(qn('w:rPr'))
    if rpr is not None:
        dst_rpr = dst_run._r.find(qn('w:rPr'))
        if dst_rpr is not None:
            dst_run._r.remove(dst_rpr)
        dst_run._r.insert(0, deepcopy(rpr))


def _style_signature_anchor_runs(doc):
    """Đặt cỡ chữ 4pt và màu trắng #FFFFFF cho riêng ký hiệu neo [[TH_SIGN_A]] và [[TH_SIGN_B]] sau khi trộn."""
    markers = ('[[TH_SIGN_A]]', '[[TH_SIGN_B]]')
    for _k, _lbl, paragraph in _iter_all_paragraphs(doc):
        _merge_adjacent_runs(paragraph)
        if not any(m in (paragraph.text or '') for m in markers):
            continue
        paragraph.paragraph_format.keep_together = True
        for marker in markers:
            for run in list(paragraph.runs):
                r_text = run.text or ''
                if marker not in r_text:
                    continue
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
                        _copy_run_rpr(run, a_run)
                        p_el.remove(a_run._r)
                        p_el.insert(r_idx + 2, a_run._r)


def render_docx_template(docx_bytes, context_vals):
    """Trộn dữ liệu vào file .docx bằng docxtpl với SandboxedEnvironment và định dạng thẻ neo chữ ký."""
    _require_docx_libs()
    _validate_docx_bytes(docx_bytes)
    tpl = DocxTemplate(io.BytesIO(docx_bytes))
    ctx = dict(context_vals or {})
    ctx['signature_company'] = '[[TH_SIGN_A]]'
    ctx['signature_collaborator'] = '[[TH_SIGN_B]]'
    sandbox_env = SandboxedEnvironment()
    tpl.render(ctx, jinja_env=sandbox_env)

    mid_buf = io.BytesIO()
    tpl.save(mid_buf)
    mid_buf.seek(0)
    doc = Document(mid_buf)
    _style_signature_anchor_runs(doc)

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def find_libreoffice_binary(custom_path=None):
    """Tìm đường dẫn tệp thực thi soffice của LibreOffice trên Windows hoặc Linux (kiểm tra tên tệp hợp lệ)."""
    candidates = []
    if custom_path:
        base_name = os.path.basename(str(custom_path).strip()).lower()
        if base_name in ('soffice', 'soffice.exe', 'libreoffice', 'libreoffice.exe'):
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
    _validate_docx_bytes(docx_bytes)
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

        profile_uri = Path(profile_dir).resolve().as_uri()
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
            _logger.error('Lỗi LibreOffice khi chuyển PDF (mã %s): %s', proc.returncode, repr(err_msg)[:300])
            raise UserError(_('Không thể chuyển file Word sang PDF bằng LibreOffice. Vui lòng kiểm tra cấu hình hoặc định dạng tệp.'))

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
    tbl_style = tbl_pr.find(qn('w:tblStyle'))
    if tbl_style is not None:
        style_val = (tbl_style.get(qn('w:val')) or '').lower()
        if 'grid' in style_val:
            return True
    return False


def extract_docx_preview_html(docx_bytes):
    """Trích xuất bản xem trước HTML giữ căn lề, định dạng chữ và trạng thái viền bảng từ tệp .docx."""
    _require_docx_libs()
    _validate_docx_bytes(docx_bytes)
    doc = Document(io.BytesIO(docx_bytes))
    parts = [
        '<div style="font-family: \'Times New Roman\', serif; font-size: 13pt; line-height: 1.45; '
        'color: #000; background: #fff; padding: 24px 32px;">'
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

    for key, _lbl, p in all_paras:
        txt = (p.text or '').strip().lower()
        if not txt:
            continue
        if re.search(r'(đại\s*diện\s*bên\s*a|bên\s*a\s*ký|đại\s*diện\s*công\s*ty)', txt):
            sig_a_key = key
        if re.search(r'(đại\s*diện\s*bên\s*b|bên\s*b\s*ký|cộng\s*tác\s*viên\s*ký)', txt):
            sig_b_key = key

    if (not sig_a_key or not sig_b_key) and doc.tables:
        last_tbl = doc.tables[-1]
        tbl_idx = len(doc.tables) - 1
        seen_tcs = set()
        for r_idx, row in enumerate(last_tbl.rows):
            for c_idx, cell in enumerate(row.cells):
                if cell._tc in seen_tcs:
                    continue
                seen_tcs.add(cell._tc)
                for p_idx, p in enumerate(cell.paragraphs):
                    txt = (p.text or '').strip().lower()
                    if not sig_a_key and txt in ('bên a', 'đại diện bên a'):
                        sig_a_key = f't_{tbl_idx}_r_{r_idx}_c_{c_idx}_p_{p_idx}'
                    if not sig_b_key and txt in ('bên b', 'đại diện bên b'):
                        sig_b_key = f't_{tbl_idx}_r_{r_idx}_c_{c_idx}_p_{p_idx}'

    return sig_a_key, sig_b_key


def extract_docx_structure(docx_bytes):
    """Trích xuất toàn bộ cấu trúc đoạn văn bản, bảng và vị trí chữ ký tự động của file .docx."""
    _require_docx_libs()
    _validate_docx_bytes(docx_bytes)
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
    has_a, has_b = _check_doc_signature_tags(doc)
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
    _validate_docx_bytes(docx_bytes)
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
    """Ghi các hộp trường hợp lệ đã đặt trên giao diện và tự động gắn hai vùng chữ ký vào file .docx."""
    _require_docx_libs()
    _validate_docx_bytes(docx_bytes)
    doc = Document(io.BytesIO(docx_bytes))
    para_map = {base_key: p for base_key, _lbl, p in _iter_all_paragraphs(doc)}

    per_para = {}
    for item in (placements or []):
        if not isinstance(item, dict):
            continue
        p_key = item.get('para_key')
        code = item.get('code')
        if not p_key or not code or p_key not in para_map or code not in ALLOWED_PLACEHOLDER_CODES:
            continue
        try:
            offset = max(0, int(item.get('offset') or 0))
            length = max(0, int(item.get('length') or 0))
        except (ValueError, TypeError):
            continue
        if code == 'th_space_4':
            per_para.setdefault(p_key, []).append((offset, length, '    ', False))
        else:
            per_para.setdefault(p_key, []).append((offset, length, f'{{{{ {code} }}}}', True))

    for p_key, edits in per_para.items():
        paragraph = para_map[p_key]
        for offset, length, tag_text, auto_space in sorted(edits, key=lambda x: x[0], reverse=True):
            _insert_tag_at_offset(paragraph, offset, length, tag_text, auto_space=auto_space)

    if auto_sign_anchors:
        has_a, has_b = _check_doc_signature_tags(doc)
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
