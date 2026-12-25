# -*- coding: utf-8 -*-
import html
import io
import logging
import re
import zipfile
from copy import deepcopy

from jinja2.sandbox import SandboxedEnvironment
from odoo import _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

try:
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor
    from docx.table import _Cell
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
    'contract_day',
    'contract_month',
    'contract_year',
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
    spacing.set(qn('w:before'), '1200')
    spacing.set(qn('w:after'), '240')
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


_BULLET_CHAR_MAP = {
    '\uf0b7': '•',
    '\uf0a7': '▪',
    '\uf071': '❑',
    '\uf0d8': '➢',
    '\uf0fc': '✓',
    '\uf076': '❖',
    '\uf0a8': '♦',
    '\uf06e': '■',
    '\uf0e0': '➔',
    'o': '◦',
}


def _xml_val(el, attr='w:val'):
    """Lấy giá trị thuộc tính XML theo namespace WordProcessingML nếu phần tử tồn tại."""
    if el is None:
        return None
    return el.get(qn(attr))


def _xml_flag(el):
    """Đọc giá trị boolean từ thẻ cờ OOXML (như w:b, w:i, w:isLgl)."""
    if el is None:
        return None
    val = el.get(qn('w:val'))
    if val is None:
        return True
    return str(val).strip().lower() not in ('0', 'false', 'off', 'none')


def _to_int(val, default=None):
    """Chuyển đổi an toàn chuỗi XML sang số nguyên."""
    if val is None:
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def _to_roman(num, upper=True):
    """Quy đổi số nguyên dương sang chữ số La Mã chuẩn."""
    if num <= 0 or num >= 4000:
        return str(num)
    table = (
        (1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'),
        (100, 'C'), (90, 'XC'), (50, 'L'), (40, 'XL'),
        (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I'),
    )
    res = []
    rem = num
    for val, sym in table:
        while rem >= val:
            res.append(sym)
            rem -= val
    out = ''.join(res)
    return out if upper else out.lower()


def _to_alpha(num, upper=True):
    """Quy đổi số nguyên dương sang ký tự chữ cái theo quy ước đánh số của Word."""
    if num <= 0:
        return str(num)
    base = ord('A') if upper else ord('a')
    idx = (num - 1) % 26
    repeat = ((num - 1) // 26) + 1
    return chr(base + idx) * repeat


def _format_number_value(val, num_fmt):
    """Định dạng giá trị bộ đếm theo kiểu đánh số numFmt của OOXML."""
    if num_fmt == 'none':
        return ''
    if num_fmt == 'decimalZero':
        return f'{val:02d}'
    if num_fmt == 'upperRoman':
        return _to_roman(val, upper=True)
    if num_fmt == 'lowerRoman':
        return _to_roman(val, upper=False)
    if num_fmt == 'upperLetter':
        return _to_alpha(val, upper=True)
    if num_fmt == 'lowerLetter':
        return _to_alpha(val, upper=False)
    if num_fmt == 'ordinal':
        mod100 = val % 100
        if 11 <= mod100 <= 13:
            suffix = 'th'
        else:
            suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(val % 10, 'th')
        return f'{val}{suffix}'
    return str(val)


def _normalize_bullet_text(lvl_text):
    """Chuẩn hóa ký tự bullet từ bảng mã Symbol/Wingdings sang Unicode hiển thị chuẩn trên web và PDF."""
    if not lvl_text:
        return '•'
    mapped = []
    for ch in lvl_text:
        if ch in _BULLET_CHAR_MAP:
            mapped.append(_BULLET_CHAR_MAP[ch])
        elif 0xF000 <= ord(ch) <= 0xF8FF:
            mapped.append('•')
        else:
            mapped.append(ch)
    return ''.join(mapped)


def _parse_rpr_formatting(rpr_el):
    """Trích xuất thuộc tính đậm, nghiêng, gạch chân và cỡ chữ từ thẻ w:rPr."""
    if rpr_el is None:
        return {'bold': None, 'italic': None, 'underline': None, 'size_pt': None}
    u_el = rpr_el.find(qn('w:u'))
    underline = None
    if u_el is not None:
        u_val = (_xml_val(u_el) or 'single').lower()
        underline = u_val not in ('none', '0', 'false')
    sz_val = _to_int(_xml_val(rpr_el.find(qn('w:sz'))))
    return {
        'bold': _xml_flag(rpr_el.find(qn('w:b'))),
        'italic': _xml_flag(rpr_el.find(qn('w:i'))),
        'underline': underline,
        'size_pt': round(sz_val / 2.0, 1) if sz_val else None,
    }


def _parse_ind_twips(ppr_el):
    """Đọc các thông số thụt lề (left, hanging, firstLine) tính bằng twips từ thẻ w:pPr."""
    if ppr_el is None:
        return {'left': None, 'hanging': None, 'firstLine': None}
    ind_el = ppr_el.find(qn('w:ind'))
    if ind_el is None:
        return {'left': None, 'hanging': None, 'firstLine': None}
    left = _to_int(_xml_val(ind_el, 'w:left'))
    if left is None:
        left = _to_int(_xml_val(ind_el, 'w:start'))
    return {
        'left': left,
        'hanging': _to_int(_xml_val(ind_el, 'w:hanging')),
        'firstLine': _to_int(_xml_val(ind_el, 'w:firstLine')),
    }


class _DocxNumberingResolver:
    """Bộ phân giải đánh số đầu mục tự động (w:numPr, numbering.xml và styles.xml) theo chuẩn OOXML."""

    def __init__(self, doc):
        """Khởi tạo bảng tra style, cấu trúc abstractNum/num và bộ đếm theo từng numId."""
        self.styles = {}
        self.abstract_nums = {}
        self.nums = {}
        self.pstyle_to_num_level = {}
        self.counters = {}
        self._load_styles(doc)
        self._load_numbering(doc)

    def _find_part_root(self, doc, rel_suffix):
        """Tìm phần tử XML gốc của một part phụ trợ (styles/numbering) mà không tạo mới quan hệ trong tệp."""
        for rel in doc.part.rels.values():
            if rel.reltype.endswith(rel_suffix):
                return rel.target_part.element
        return None

    def _load_styles(self, doc):
        """Đọc thông tin kế thừa, numPr, rPr và thụt lề từ word/styles.xml."""
        root = self._find_part_root(doc, '/styles')
        if root is None:
            return
        for st_el in root.findall(qn('w:style')):
            if st_el.get(qn('w:type')) != 'paragraph':
                continue
            style_id = st_el.get(qn('w:styleId'))
            if not style_id:
                continue
            ppr = st_el.find(qn('w:pPr'))
            num_pr = ppr.find(qn('w:numPr')) if ppr is not None else None
            num_id = _xml_val(num_pr.find(qn('w:numId'))) if num_pr is not None else None
            ilvl = _to_int(_xml_val(num_pr.find(qn('w:ilvl')))) if num_pr is not None else None
            self.styles[style_id] = {
                'basedOn': _xml_val(st_el.find(qn('w:basedOn'))),
                'numId': num_id,
                'ilvl': ilvl,
                'rPr': _parse_rpr_formatting(st_el.find(qn('w:rPr'))),
                'ind': _parse_ind_twips(ppr),
            }

    def _parse_level(self, lvl_el):
        """Phân tích cấu hình của một cấp đánh số w:lvl trong numbering.xml."""
        ilvl = _to_int(lvl_el.get(qn('w:ilvl')), 0)
        ppr = lvl_el.find(qn('w:pPr'))
        lvl_txt_el = lvl_el.find(qn('w:lvlText'))
        lvl_text = _xml_val(lvl_txt_el)
        if lvl_text is None or (lvl_txt_el is not None and _xml_val(lvl_txt_el, 'w:null') in ('1', 'true')):
            lvl_text = ''
        return ilvl, {
            'start': _to_int(_xml_val(lvl_el.find(qn('w:start'))), 1),
            'numFmt': _xml_val(lvl_el.find(qn('w:numFmt'))) or 'decimal',
            'lvlText': lvl_text,
            'suff': _xml_val(lvl_el.find(qn('w:suff'))) or 'tab',
            'lvlRestart': _to_int(_xml_val(lvl_el.find(qn('w:lvlRestart')))),
            'isLgl': bool(_xml_flag(lvl_el.find(qn('w:isLgl')))),
            'pStyle': _xml_val(lvl_el.find(qn('w:pStyle'))),
            'rPr': _parse_rpr_formatting(lvl_el.find(qn('w:rPr'))),
            'ind': _parse_ind_twips(ppr),
        }

    def _load_numbering(self, doc):
        """Đọc các định nghĩa abstractNum, num và lvlOverride từ word/numbering.xml."""
        root = self._find_part_root(doc, '/numbering')
        if root is None:
            return
        style_linked_abstracts = {}
        for an_el in root.findall(qn('w:abstractNum')):
            aid = an_el.get(qn('w:abstractNumId'))
            if aid is None:
                continue
            levels = {}
            for lvl_el in an_el.findall(qn('w:lvl')):
                ilvl, lvl_def = self._parse_level(lvl_el)
                levels[ilvl] = lvl_def
            style_link = _xml_val(an_el.find(qn('w:styleLink')))
            num_style_link = _xml_val(an_el.find(qn('w:numStyleLink')))
            self.abstract_nums[aid] = {
                'levels': levels,
                'numStyleLink': num_style_link,
            }
            if style_link:
                style_linked_abstracts[style_link] = aid

        for aid, an_data in self.abstract_nums.items():
            if not an_data['levels'] and an_data['numStyleLink']:
                target_aid = style_linked_abstracts.get(an_data['numStyleLink'])
                if target_aid and target_aid in self.abstract_nums:
                    an_data['levels'] = deepcopy(self.abstract_nums[target_aid]['levels'])

        for num_el in root.findall(qn('w:num')):
            num_id = num_el.get(qn('w:numId'))
            aid = _xml_val(num_el.find(qn('w:abstractNumId')))
            if not num_id or aid is None or aid not in self.abstract_nums:
                continue
            levels = deepcopy(self.abstract_nums[aid]['levels'])
            for ov_el in num_el.findall(qn('w:lvlOverride')):
                ov_ilvl = _to_int(ov_el.get(qn('w:ilvl')))
                if ov_ilvl is None:
                    continue
                lvl_el = ov_el.find(qn('w:lvl'))
                if lvl_el is not None:
                    _, lvl_def = self._parse_level(lvl_el)
                    levels[ov_ilvl] = lvl_def
                start_ov = _to_int(_xml_val(ov_el.find(qn('w:startOverride'))))
                if start_ov is not None and ov_ilvl in levels:
                    levels[ov_ilvl]['start'] = start_ov
            self.nums[num_id] = levels
            for ilvl, lvl_def in levels.items():
                p_style = lvl_def.get('pStyle')
                if p_style and p_style not in self.pstyle_to_num_level:
                    self.pstyle_to_num_level[p_style] = (num_id, ilvl)

    def _get_style_chain(self, style_id):
        """Trả về chuỗi style kế thừa từ style hiện tại lên style gốc, tránh vòng lặp."""
        chain = []
        visited = set()
        curr = style_id
        while curr and curr not in visited and curr in self.styles:
            visited.add(curr)
            st = self.styles[curr]
            chain.append(st)
            curr = st.get('basedOn')
        return chain

    def _resolve_num_ref(self, p_el):
        """Xác định cặp (numId, ilvl) và chuỗi style áp dụng cho một đoạn văn bản."""
        ppr = p_el.find(qn('w:pPr'))
        p_style_id = _xml_val(ppr.find(qn('w:pStyle'))) if ppr is not None else None
        style_chain = self._get_style_chain(p_style_id)

        num_pr = ppr.find(qn('w:numPr')) if ppr is not None else None
        num_id = _xml_val(num_pr.find(qn('w:numId'))) if num_pr is not None else None
        ilvl = _to_int(_xml_val(num_pr.find(qn('w:ilvl')))) if num_pr is not None else None

        if num_id == '0':
            return None, None, style_chain

        for st in style_chain:
            if num_id is None and st.get('numId') is not None:
                if st['numId'] == '0':
                    return None, None, style_chain
                num_id = st['numId']
            if ilvl is None and st.get('ilvl') is not None:
                ilvl = st['ilvl']

        if num_id is None and p_style_id in self.pstyle_to_num_level:
            mapped_num_id, mapped_ilvl = self.pstyle_to_num_level[p_style_id]
            num_id = mapped_num_id
            if ilvl is None:
                ilvl = mapped_ilvl

        if not num_id or num_id == '0' or num_id not in self.nums:
            return None, None, style_chain

        return num_id, (ilvl if ilvl is not None else 0), style_chain

    def _merge_prefix_formatting(self, level_def, p_el, style_chain, paragraph):
        """Tổng hợp định dạng chữ của nhãn đầu mục theo thứ tự ưu tiên lvl -> pPr -> style -> runs."""
        ppr = p_el.find(qn('w:pPr'))
        p_rpr = _parse_rpr_formatting(ppr.find(qn('w:rPr')) if ppr is not None else None)
        sources = [level_def['rPr'], p_rpr] + [st['rPr'] for st in style_chain]

        result = {'bold': None, 'italic': None, 'underline': None, 'size_pt': None}
        for key in result:
            for src in sources:
                if src.get(key) is not None:
                    result[key] = src[key]
                    break

        if result['bold'] is None:
            non_empty_runs = [r for r in paragraph.runs if (r.text or '').strip()]
            if non_empty_runs and all(r.bold is True for r in non_empty_runs):
                result['bold'] = True
        return result

    def _merge_indent_pt(self, level_def, p_el, style_chain):
        """Tính khoảng thụt lề trái và thụt dòng treo theo đơn vị pt cho đoạn thuộc danh sách."""
        ppr = p_el.find(qn('w:pPr'))
        sources = [_parse_ind_twips(ppr)] + [st['ind'] for st in style_chain] + [level_def['ind']]
        merged = {'left': None, 'hanging': None, 'firstLine': None}
        for key in merged:
            for src in sources:
                if src.get(key) is not None:
                    merged[key] = src[key]
                    break

        left_pt = round(merged['left'] / 20.0, 1) if merged['left'] is not None else 0.0
        hanging_pt = round(merged['hanging'] / 20.0, 1) if merged['hanging'] is not None else 0.0
        first_line_pt = round(merged['firstLine'] / 20.0, 1) if merged['firstLine'] is not None else 0.0

        if hanging_pt > 0:
            if left_pt < hanging_pt:
                left_pt = hanging_pt
            text_indent_pt = -hanging_pt
        elif first_line_pt > 0:
            text_indent_pt = first_line_pt
        else:
            text_indent_pt = 0.0

        return left_pt, text_indent_pt

    def resolve_paragraph(self, paragraph):
        """Tính toán chuỗi nhãn đầu mục và định dạng hiển thị cho một đoạn văn bản theo đúng thứ tự duyệt."""
        if not self.nums:
            return None
        p_el = paragraph._p
        num_id, ilvl, style_chain = self._resolve_num_ref(p_el)
        if num_id is None:
            return None

        levels = self.nums.get(num_id)
        if not levels or ilvl not in levels:
            return None

        level_def = levels[ilvl]
        num_counters = self.counters.setdefault(num_id, {})

        if num_counters.get(ilvl) is None:
            num_counters[ilvl] = level_def['start']
        else:
            num_counters[ilvl] += 1

        for sub_lvl, sub_def in levels.items():
            if sub_lvl <= ilvl:
                continue
            restart_lvl = sub_def.get('lvlRestart')
            if restart_lvl == 0:
                continue
            if restart_lvl is None or ilvl < restart_lvl:
                num_counters[sub_lvl] = None

        if level_def['numFmt'] == 'bullet':
            label_text = _normalize_bullet_text(level_def['lvlText'])
        elif level_def['numFmt'] == 'none':
            label_text = ''
        else:
            def _replace_token(match):
                token_ilvl = int(match.group(1)) - 1
                target_def = levels.get(token_ilvl)
                if not target_def:
                    return ''
                if num_counters.get(token_ilvl) is None:
                    num_counters[token_ilvl] = target_def['start']
                val = num_counters[token_ilvl]
                target_fmt = 'decimal' if (level_def['isLgl'] and token_ilvl != ilvl) else target_def['numFmt']
                return _format_number_value(val, target_fmt)

            label_text = re.sub(r'%([1-9])', _replace_token, level_def['lvlText'])

        fmt = self._merge_prefix_formatting(level_def, p_el, style_chain, paragraph)
        padding_left_pt, text_indent_pt = self._merge_indent_pt(level_def, p_el, style_chain)

        return {
            'text': label_text,
            'suffix_kind': level_def['suff'],
            'bold': bool(fmt['bold']),
            'italic': bool(fmt['italic']),
            'underline': bool(fmt['underline']),
            'size_pt': fmt['size_pt'],
            'padding_left_pt': padding_left_pt,
            'text_indent_pt': text_indent_pt,
        }


def _build_signature_preview_html(marker):
    """Tạo khung HTML mô phỏng chữ ký số VNPT SmartCA (190pt x 105pt) để căn chỉnh trên bản xem thử mẫu."""
    if marker == '[[TH_SIGN_A]]':
        left_title = 'CÔNG TY CỔ PHẦN TƯ VẤN DỊCH VỤ ĐÀO TẠO AUM VIỆT NAM'
        info_lines = (
            'Ký bởi: Công ty Cổ phần Tư vấn Dịch vụ Đào tạo AUM Việt Nam<br/>'
            'DN: C=VN, ST=Hà Nội, CN=Công ty Cổ phần Tư vấn Dịch vụ Đào tạo AUM Việt Nam<br/>'
            'Ngày ký: 21/12/2026 10:30:00<br/>'
            'Xác thực: VNPT Certification Authority'
        )
    else:
        left_title = 'NGUYỄN VĂN MẪU'
        info_lines = (
            'Ký bởi: Nguyễn Văn Mẫu<br/>'
            'DN: User ID: CCCD:001095012345, Common Name: Nguyễn Văn Mẫu<br/>'
            'Ngày ký: 21/12/2026 10:35:00<br/>'
            'Xác thực: VNPT Certification Authority'
        )
    return (
        '<table style="width: 190pt; height: 105pt; margin: 0 auto; border-collapse: collapse; '
        'border: 1px dashed #94a3b8; background: #f8fafc; table-layout: fixed;">'
        '<tr>'
        '<td style="width: 46%; vertical-align: middle; text-align: center; padding: 4pt; border: none; '
        'font-family: \'Times New Roman\', serif; font-size: 9.5pt; line-height: 1.25; color: #111827;">'
        f'{left_title}</td>'
        '<td style="width: 54%; vertical-align: middle; text-align: left; padding: 4pt; border: none; '
        'font-family: \'Times New Roman\', serif; font-size: 6.5pt; line-height: 1.3; color: #334155;">'
        f'{info_lines}</td>'
        '</tr></table>'
    )


def _build_signature_placeholder_html(marker):
    """Tạo hộp giữ chỗ 190pt x 105pt kèm thẻ neo liên kết nội bộ để định vị chính xác trên PDF mọi hệ điều hành."""
    anchor_id = 'TH_SIGN_A' if marker == '[[TH_SIGN_A]]' else 'TH_SIGN_B'
    return (
        '<table class="th-sign-box" style="width: 190pt; height: 105pt; margin: 0 auto; border-collapse: collapse; '
        'border: none; table-layout: fixed; page-break-inside: avoid;">'
        '<tr>'
        '<td style="height: 105pt; padding: 0; border: none; vertical-align: middle; text-align: center;">'
        f'<a id="{anchor_id}" name="{anchor_id}" href="#{anchor_id}" class="th-sign-anchor" '
        'style="display: block; width: 190pt; height: 105pt; line-height: 105pt; '
        f'text-decoration: none; color: #ffffff; font-size: 6pt;">{marker}</a>'
        '</td>'
        '</tr></table>'
    )


def ensure_signature_anchor_links(html_str):
    """Nâng cấp các thẻ neo chữ ký dạng span/text cũ trong HTML hợp đồng sang thẻ liên kết nội bộ giữ chỗ 190pt x 105pt."""
    if not html_str:
        return html_str
    result = html_str
    for marker, anchor_id in (('[[TH_SIGN_A]]', 'TH_SIGN_A'), ('[[TH_SIGN_B]]', 'TH_SIGN_B')):
        if marker not in result:
            continue
        if re.search(rf'href=["\'][^"\']*#{anchor_id}["\']', result, flags=re.IGNORECASE):
            continue
        anchor_tag = (
            f'<a id="{anchor_id}" name="{anchor_id}" href="#{anchor_id}" class="th-sign-anchor" '
            'style="display: block; width: 190pt; height: 105pt; line-height: 105pt; '
            f'text-decoration: none; color: #ffffff; font-size: 6pt;">{marker}</a>'
        )
        has_box = bool(re.search(
            rf'<table[^>]*height:\s*105pt[^>]*>(?:(?!</table).)*?{re.escape(marker)}(?:(?!</table).)*?</table>',
            result,
            flags=re.IGNORECASE | re.DOTALL,
        ))
        replacement = anchor_tag if has_box else _build_signature_placeholder_html(marker)
        span_pat = re.compile(rf'<span[^>]*>\s*{re.escape(marker)}\s*</span>', flags=re.IGNORECASE)
        if span_pat.search(result):
            result = span_pat.sub(lambda _m, rep=replacement: rep, result)
        else:
            result = result.replace(marker, replacement)
    return result


def _render_paragraph_html(paragraph, numbering_info=None, show_signature_preview=False):
    """Chuyển một đoạn văn bản Word sang thẻ HTML giữ căn lề, đánh số đầu mục, định dạng chữ và khoảng trắng/tab."""
    _merge_adjacent_runs(paragraph)
    align = _get_alignment_name(paragraph)

    prefix_html = ''
    if numbering_info and numbering_info.get('text'):
        p_styles = []
        if numbering_info.get('bold'):
            p_styles.append('font-weight: bold')
        if numbering_info.get('italic'):
            p_styles.append('font-style: italic')
        if numbering_info.get('underline'):
            p_styles.append('text-decoration: underline')
        if numbering_info.get('size_pt'):
            p_styles.append(f'font-size: {numbering_info["size_pt"]}pt')
        suffix_kind = numbering_info.get('suffix_kind') or 'tab'
        suffix_space = ' ' if suffix_kind in ('space', 'tab') else ''
        if suffix_kind == 'tab':
            p_styles.append('padding-right: 4pt')
        p_style_attr = f' style="{"; ".join(p_styles)}"' if p_styles else ''
        prefix_html = f'<span{p_style_attr}>{html.escape(numbering_info["text"] + suffix_space)}</span>'

    run_parts = []
    has_sig_table = False
    marker_re = re.compile(r'(\[\[TH_SIGN_[AB]\]\])')
    for run in paragraph.runs:
        raw_txt = run.text or ''
        if not raw_txt:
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
        for chunk in marker_re.split(raw_txt):
            if not chunk:
                continue
            if chunk in ('[[TH_SIGN_A]]', '[[TH_SIGN_B]]'):
                has_sig_table = True
                if show_signature_preview:
                    run_parts.append(_build_signature_preview_html(chunk))
                else:
                    run_parts.append(_build_signature_placeholder_html(chunk))
            else:
                run_parts.append(f'<span{style_attr}>{html.escape(chunk)}</span>')

    inner = (prefix_html + ''.join(run_parts)) if (prefix_html or run_parts) else '&nbsp;'
    if has_sig_table:
        return f'<div style="margin: 0; text-align: {align}; page-break-inside: avoid;">{inner}</div>'
    para_styles = ['margin: 0', f'text-align: {align}', 'white-space: pre-wrap', 'tab-size: 6']
    if numbering_info and align in ('left', 'justify'):
        pad_left = numbering_info.get('padding_left_pt') or 0.0
        txt_indent = numbering_info.get('text_indent_pt') or 0.0
        if pad_left > 0:
            para_styles.append(f'padding-left: {pad_left}pt')
        if txt_indent != 0:
            para_styles.append(f'text-indent: {txt_indent}pt')
    return f'<p style="{"; ".join(para_styles)};">{inner}</p>'


def _table_has_visible_borders(tbl):
    """Kiểm tra bảng trong Word có đường viền hiển thị hay là bảng căn bố cục không viền."""
    tbl_pr = tbl._tbl.find(qn('w:tblPr'))
    if tbl_pr is not None:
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
    for row in tbl.rows:
        for cell in row.cells:
            tc_pr = cell._tc.find(qn('w:tcPr'))
            if tc_pr is None:
                continue
            tc_borders = tc_pr.find(qn('w:tcBorders'))
            if tc_borders is None:
                continue
            for edge in tc_borders:
                val = edge.get(qn('w:val'))
                if val and val not in ('none', 'nil'):
                    return True
    return False


def _is_empty_docx_paragraph(paragraph):
    """Kiểm tra đoạn văn bản Word có hoàn toàn rỗng (không chữ, không neo chữ ký, không hình ảnh) hay không."""
    txt = (paragraph.text or '').strip()
    if txt:
        return False
    p_el = paragraph._p
    return p_el.find('.//' + qn('w:drawing')) is None and p_el.find('.//' + qn('w:pict')) is None


def strip_trailing_empty_html_paragraphs(html_str):
    """Loại bỏ các thẻ đoạn văn bản rỗng (&nbsp;, <br>, khoảng trắng) nằm ở cuối chuỗi HTML trước khi kết xuất PDF."""
    if not html_str:
        return html_str
    cleaned = html_str.strip()
    has_outer_div = cleaned.startswith('<div') and cleaned.endswith('</div>')
    outer_open = ''
    if has_outer_div:
        end_tag_idx = cleaned.find('>')
        if end_tag_idx != -1:
            outer_open = cleaned[:end_tag_idx + 1]
            cleaned = cleaned[end_tag_idx + 1:-6].strip()

    empty_p_tail_re = re.compile(
        r'(?:<p(?:\s[^>]*)?>\s*(?:&nbsp;|&#160;|<br\s*/?>|\s|<span[^>]*>\s*(?:&nbsp;|&#160;|<br\s*/?>|\s)*</span>)*\s*</p>\s*)+$',
        re.IGNORECASE,
    )
    cleaned = empty_p_tail_re.sub('', cleaned).strip()

    if outer_open:
        return f'{outer_open}{cleaned}</div>'
    return cleaned


def _extract_table_rows_with_spans(tbl):
    """Đọc các dòng bảng từ OOXML và tính chính xác colspan (w:gridSpan) cùng rowspan (w:vMerge)."""
    rows = []
    active_vmerge = {}
    for tr_el in tbl._tbl.findall(qn('w:tr')):
        row_items = []
        col_idx = 0
        seen_in_row = set()
        for tc_el in tr_el.findall(qn('w:tc')):
            tc_pr = tc_el.find(qn('w:tcPr'))
            grid_span_el = tc_pr.find(qn('w:gridSpan')) if tc_pr is not None else None
            colspan = _to_int(_xml_val(grid_span_el), 1) or 1
            if colspan < 1:
                colspan = 1

            vmerge_el = tc_pr.find(qn('w:vMerge')) if tc_pr is not None else None
            if vmerge_el is not None:
                vm_val = (_xml_val(vmerge_el) or 'continue').lower()
                if vm_val == 'restart':
                    item = {
                        'cell': _Cell(tc_el, tbl),
                        'colspan': colspan,
                        'rowspan': 1,
                    }
                    active_vmerge[col_idx] = item
                    seen_in_row.add(col_idx)
                    row_items.append(item)
                else:
                    origin = active_vmerge.get(col_idx)
                    if origin is not None:
                        origin['rowspan'] += 1
                        seen_in_row.add(col_idx)
            else:
                active_vmerge.pop(col_idx, None)
                row_items.append({
                    'cell': _Cell(tc_el, tbl),
                    'colspan': colspan,
                    'rowspan': 1,
                })
            col_idx += colspan
        for key in list(active_vmerge.keys()):
            if key not in seen_in_row:
                active_vmerge.pop(key, None)
        rows.append(row_items)
    return rows


def extract_docx_preview_html(docx_bytes, show_signature_preview=False):
    """Trích xuất bản xem trước HTML giữ căn lề, đánh số đầu mục, định dạng chữ và trạng thái viền bảng từ tệp .docx."""
    _require_docx_libs()
    _validate_docx_bytes(docx_bytes)
    doc = Document(io.BytesIO(docx_bytes))
    numbering_resolver = _DocxNumberingResolver(doc)
    parts = [
        '<div style="font-family: \'Times New Roman\', serif; font-size: 13pt; line-height: 1.5; '
        'color: #000; background: #fff;">'
    ]

    p_by_el = {p._p: p for p in doc.paragraphs}
    tbl_by_el = {tbl._tbl: tbl for tbl in doc.tables}

    body_children = [
        (child.tag.split('}')[-1], child)
        for child in doc.element.body.iterchildren()
        if (child.tag.split('}')[-1] == 'p' and child in p_by_el)
        or (child.tag.split('}')[-1] == 'tbl' and child in tbl_by_el)
    ]
    while body_children and body_children[-1][0] == 'p' and _is_empty_docx_paragraph(p_by_el[body_children[-1][1]]):
        body_children.pop()

    for tag, child in body_children:
        if tag == 'p':
            p = p_by_el[child]
            parts.append(_render_paragraph_html(p, numbering_resolver.resolve_paragraph(p), show_signature_preview=show_signature_preview))
        elif tag == 'tbl':
            tbl = tbl_by_el[child]
            has_border = _table_has_visible_borders(tbl)
            td_border = 'border: 1px solid #475569;' if has_border else 'border: none;'
            col_widths = _get_table_col_widths_pct(tbl)
            colgroup_html = ''
            if col_widths:
                cols = ''.join(f'<col style="width: {w}%;"/>' for w in col_widths)
                colgroup_html = f'<colgroup>{cols}</colgroup>'
            parts.append(
                f'<table style="width: 100%; border-collapse: collapse; margin: 0; table-layout: fixed;">'
                f'{colgroup_html}'
            )
            for row_items in _extract_table_rows_with_spans(tbl):
                parts.append('<tr>')
                for item in row_items:
                    cell = item['cell']
                    cell_html = ''.join(
                        _render_paragraph_html(cp, numbering_resolver.resolve_paragraph(cp), show_signature_preview=show_signature_preview)
                        for cp in cell.paragraphs
                    )
                    span_attrs = ''
                    if item['colspan'] > 1:
                        span_attrs += f' colspan="{item["colspan"]}"'
                    if item['rowspan'] > 1:
                        span_attrs += f' rowspan="{item["rowspan"]}"'
                    parts.append(
                        f'<td{span_attrs} style="padding: 3px 6px; vertical-align: top; {td_border}">'
                        f'{cell_html or "&nbsp;"}</td>'
                    )
                parts.append('</tr>')
            parts.append('</table>')

    parts.append('</div>')
    return strip_trailing_empty_html_paragraphs(''.join(parts))


def _get_alignment_name(paragraph):
    """Quy đổi thuộc tính căn lề của đoạn Word (gồm kế thừa từ style) sang tên căn lề CSS."""
    align_val = paragraph.alignment
    if align_val is None:
        visited = set()
        style = getattr(paragraph, 'style', None)
        while style is not None and id(style) not in visited:
            visited.add(id(style))
            p_fmt = getattr(style, 'paragraph_format', None)
            if p_fmt is not None and p_fmt.alignment is not None:
                align_val = p_fmt.alignment
                break
            style = getattr(style, 'base_style', None)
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


def _serialize_paragraph(para_key, paragraph, numbering_info=None):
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
    data = {
        'para_key': para_key,
        'align': _get_alignment_name(paragraph),
        'text': paragraph.text or '',
        'runs': runs_data,
    }
    if numbering_info and numbering_info.get('text'):
        suffix_kind = numbering_info.get('suffix_kind') or 'tab'
        data.update({
            'list_prefix': numbering_info['text'],
            'list_suffix': ' ' if suffix_kind in ('space', 'tab') else '',
            'list_prefix_bold': bool(numbering_info.get('bold')),
            'list_prefix_italic': bool(numbering_info.get('italic')),
            'list_prefix_underline': bool(numbering_info.get('underline')),
            'list_padding_left_pt': numbering_info.get('padding_left_pt') or 0.0,
            'list_text_indent_pt': numbering_info.get('text_indent_pt') or 0.0,
        })
    return data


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
    numbering_resolver = _DocxNumberingResolver(doc)
    all_items = list(_iter_all_paragraphs(doc))
    para_key_by_el = {p._p: key for key, _lbl, p in all_items}

    blocks = []
    p_by_el = {p._p: p for p in doc.paragraphs}
    tbl_by_el = {tbl._tbl: tbl for tbl in doc.tables}

    for child in doc.element.body.iterchildren():
        tag = child.tag.split('}')[-1]
        if tag == 'p' and child in p_by_el:
            p = p_by_el[child]
            p_key = para_key_by_el.get(p._p)
            if p_key:
                blocks.append({'type': 'p', **_serialize_paragraph(p_key, p, numbering_resolver.resolve_paragraph(p))})
        elif tag == 'tbl' and child in tbl_by_el:
            tbl = tbl_by_el[child]
            rows_data = []
            for row_items in _extract_table_rows_with_spans(tbl):
                row_cells = []
                for item in row_items:
                    cell = item['cell']
                    cell_paras = []
                    for cp in cell.paragraphs:
                        cp_key = para_key_by_el.get(cp._p)
                        if cp_key:
                            cell_paras.append(_serialize_paragraph(cp_key, cp, numbering_resolver.resolve_paragraph(cp)))
                    cell_data = {'paragraphs': cell_paras}
                    if item['colspan'] > 1:
                        cell_data['colspan'] = item['colspan']
                    if item['rowspan'] > 1:
                        cell_data['rowspan'] = item['rowspan']
                    row_cells.append(cell_data)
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
