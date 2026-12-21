/** @odoo-module **/

import { Component, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { useService } from "@web/core/utils/hooks";

const FIELD_GROUPS = [
    {
        group: "1. Thông tin Cộng tác viên",
        items: [
            { code: "ctv_name", label: "Họ và tên CTV" },
            { code: "ctv_birthday", label: "Ngày sinh" },
            { code: "ctv_cccd", label: "Số CCCD" },
            { code: "ctv_cccd_date", label: "Ngày cấp CCCD" },
            { code: "ctv_cccd_place", label: "Nơi cấp CCCD" },
            { code: "ctv_permanent_address", label: "Địa chỉ thường trú" },
            { code: "ctv_phone", label: "Số điện thoại" },
            { code: "ctv_email", label: "Email CTV" },
            { code: "ctv_tax_code", label: "Mã số thuế" },
            { code: "ctv_bank_account", label: "Số tài khoản" },
            { code: "ctv_bank_name", label: "Tại ngân hàng" },
            { code: "ctv_bank_branch", label: "Chi nhánh ngân hàng" },
        ],
    },
    {
        group: "2. Thông tin Hợp đồng",
        items: [
            { code: "contract_code", label: "Mã hợp đồng" },
            { code: "contract_name", label: "Tên hợp đồng" },
            { code: "contract_type", label: "Loại hợp đồng" },
            { code: "date_start", label: "Ngày bắt đầu" },
            { code: "date_end", label: "Ngày kết thúc" },
            { code: "program", label: "Chương trình / Dự án" },
            { code: "current_day", label: "Ngày hiện tại" },
            { code: "current_month", label: "Tháng hiện tại" },
            { code: "current_year", label: "Năm hiện tại" },
            { code: "contract_day", label: "Ngày lập HĐ" },
            { code: "contract_month", label: "Tháng lập HĐ" },
            { code: "contract_year", label: "Năm lập HĐ" },
        ],
    },
    {
        group: "3. Căn chỉnh",
        items: [
            { code: "th_space_4", label: "Khoảng trắng" },
        ],
    },
    {
        group: "4. Vị trí chữ ký",
        items: [
            { code: "signature_company", label: "Chữ ký Bên A" },
            { code: "signature_collaborator", label: "Chữ ký Bên B" },
        ],
    },
];

const LABEL_BY_CODE = {};
for (const grp of FIELD_GROUPS) {
    for (const item of grp.items) {
        LABEL_BY_CODE[item.code] = item.label;
    }
}
LABEL_BY_CODE["signature_company"] = "Chữ ký Bên A";
LABEL_BY_CODE["signature_collaborator"] = "Chữ ký Bên B";


export class ThDocxMapperField extends Component {
    setup() {
        this.orm = useService("orm");
        this.fieldGroups = FIELD_GROUPS;
        this.state = useState({
            activeCursor: null,
            hoverParaKey: null,
            draggingField: null,
            editingParaKey: null,
            editingText: "",
            isSavingPara: false,
            structureVersion: 0,
        });
        this._cachedStructureRaw = null;
        this._cachedStructure = null;
        this._cachedPlacementsRaw = null;
        this._cachedPlacements = [];
    }

    get structure() {
        void this.state.structureVersion;
        const raw = this.props.record.data.th_docx_structure_json;
        if (this._localStructureOverride) {
            if (raw === this._localStructureBaseRaw) {
                return this._localStructureOverride;
            }
            this._localStructureOverride = null;
            this._localStructureBaseRaw = null;
        }
        if (raw === this._cachedStructureRaw) {
            return this._cachedStructure;
        }
        this._cachedStructureRaw = raw;
        if (!raw) {
            this._cachedStructure = null;
            return null;
        }
        try {
            this._cachedStructure = JSON.parse(raw);
        } catch (_e) {
            this._cachedStructure = null;
        }
        return this._cachedStructure;
    }

    get placements() {
        const raw = this.props.value;
        if (raw === this._cachedPlacementsRaw) {
            return this._cachedPlacements;
        }
        this._cachedPlacementsRaw = raw;
        if (!raw) {
            this._cachedPlacements = [];
            return [];
        }
        try {
            const parsed = JSON.parse(raw);
            this._cachedPlacements = Array.isArray(parsed) ? parsed : [];
        } catch (_e) {
            this._cachedPlacements = [];
        }
        return this._cachedPlacements;
    }

    getFieldLabel(code) {
        return LABEL_BY_CODE[code] || code;
    }

    getParagraphSegments(para) {
        const text = para.text || "";
        const runs = para.runs && para.runs.length ? para.runs : [{ text, bold: false, italic: false, underline: false }];
        const paraPlacements = this.placements
            .filter((p) => p.para_key === para.para_key)
            .sort((a, b) => a.offset - b.offset);

        const charStyles = [];
        for (const r of runs) {
            const rText = r.text || "";
            for (let i = 0; i < rText.length; i++) {
                charStyles.push({
                    ch: rText[i],
                    bold: Boolean(r.bold),
                    italic: Boolean(r.italic),
                    underline: Boolean(r.underline),
                });
            }
        }
        while (charStyles.length < text.length) {
            charStyles.push({ ch: text[charStyles.length], bold: false, italic: false, underline: false });
        }

        const segments = [];
        let cursor = 0;

        const pushStyledText = (startIdx, endIdx) => {
            if (endIdx <= startIdx) {
                return;
            }
            let segStart = startIdx;
            while (segStart < endIdx) {
                const st = charStyles[segStart];
                let segEnd = segStart + 1;
                while (
                    segEnd < endIdx &&
                    charStyles[segEnd].bold === st.bold &&
                    charStyles[segEnd].italic === st.italic &&
                    charStyles[segEnd].underline === st.underline
                ) {
                    segEnd++;
                }
                segments.push({
                    kind: "text",
                    key: `t_${segStart}_${segEnd}`,
                    start: segStart,
                    end: segEnd,
                    text: text.slice(segStart, segEnd),
                    bold: st.bold,
                    italic: st.italic,
                    underline: st.underline,
                });
                segStart = segEnd;
            }
        };

        for (const pl of paraPlacements) {
            const safeOff = Math.max(cursor, Math.min(pl.offset, text.length));
            pushStyledText(cursor, safeOff);
            segments.push({
                kind: "chip",
                key: `c_${pl.id}`,
                placement: pl,
                label: pl.label || this.getFieldLabel(pl.code),
            });
            const skipLen = Math.max(0, pl.length || 0);
            cursor = Math.min(text.length, safeOff + skipLen);
        }
        pushStyledText(cursor, text.length);

        if (!segments.length) {
            segments.push({
                kind: "empty",
                key: "empty_0",
                start: 0,
                end: 0,
                text: "\u00A0",
            });
        }
        return segments;
    }

    _resolvePointOffset(clientX, clientY, paraEl, para) {
        const text = para.text || "";
        let range = null;
        if (document.caretRangeFromPoint) {
            range = document.caretRangeFromPoint(clientX, clientY);
        } else if (document.caretPositionFromPoint) {
            const pos = document.caretPositionFromPoint(clientX, clientY);
            if (pos) {
                range = document.createRange();
                range.setStart(pos.offsetNode, pos.offset);
            }
        }
        if (range && paraEl.contains(range.startContainer)) {
            let node = range.startContainer;
            if (node.nodeType === Node.TEXT_NODE) {
                node = node.parentElement;
            }
            const segEl = node ? node.closest("[data-seg-start]") : null;
            if (segEl) {
                const segStart = parseInt(segEl.dataset.segStart || "0", 10);
                const innerOff = range.startContainer.nodeType === Node.TEXT_NODE ? range.startOffset : 0;
                return Math.max(0, Math.min(segStart + innerOff, text.length));
            }
        }
        return text.length;
    }

    _detectBlankReplacement(text, offset) {
        const dotRegex = /(…+\.*|\.{2,}|_{2,})/g;
        let match;
        while ((match = dotRegex.exec(text)) !== null) {
            if (offset >= match.index && offset <= match.index + match[0].length) {
                return { offset: match.index, length: match[0].length };
            }
        }
        const spaceRegex = /([ \t]{2,})/g;
        while ((match = spaceRegex.exec(text)) !== null) {
            if (offset >= match.index && offset <= match.index + match[0].length) {
                return { offset: match.index, length: match[0].length };
            }
        }
        return { offset, length: 0 };
    }

    onParaClick(ev, para) {
        if (this.props.readonly) {
            return;
        }
        if (ev.target.closest(".th_docx_chip") || ev.target.closest(".th_docx_inline_edit")) {
            return;
        }
        const paraEl = ev.currentTarget;
        const rawOffset = this._resolvePointOffset(ev.clientX, ev.clientY, paraEl, para);
        const target = this._detectBlankReplacement(para.text || "", rawOffset);
        const snippet = (para.text || "").slice(Math.max(0, target.offset - 25), target.offset).trim();
        this.state.activeCursor = {
            para_key: para.para_key,
            offset: target.offset,
            length: target.length,
            text: para.text || "",
            preview: snippet || "(đầu dòng)",
        };
    }

    startEditSelectedPara() {
        if (this.props.readonly || !this.state.activeCursor) {
            return;
        }
        this.state.editingParaKey = this.state.activeCursor.para_key;
        this.state.editingText = this.state.activeCursor.text || "";
    }

    cancelEditPara() {
        this.state.editingParaKey = null;
        this.state.editingText = "";
    }

    async saveEditPara() {
        const paraKey = this.state.editingParaKey;
        const newText = this.state.editingText;
        if (!paraKey || !this.props.record.resId || this.state.isSavingPara) {
            return;
        }
        const unsavedPlacements = this.placements.filter((p) => p.para_key !== paraKey);
        const hadPlacementChanges = JSON.stringify(unsavedPlacements) !== JSON.stringify(this.placements);
        this.state.isSavingPara = true;
        try {
            const res = await this.orm.call(
                this.props.record.resModel,
                "action_update_docx_paragraph_text",
                [[this.props.record.resId], paraKey, newText]
            );
            this.state.editingParaKey = null;
            this.state.editingText = "";
            this.state.activeCursor = null;
            if (res && res.structure) {
                this._localStructureBaseRaw = this.props.record.data.th_docx_structure_json;
                this._localStructureOverride = res.structure;
                this._cachedStructure = res.structure;
                this.state.structureVersion += 1;
            }
            const nextPlacements = (res && Array.isArray(res.placements)) ? res.placements : unsavedPlacements;
            if (hadPlacementChanges || JSON.stringify(nextPlacements) !== (this.props.value || "[]")) {
                await this.props.update(JSON.stringify(nextPlacements));
            }
            if (this.props.record.load) {
                await this.props.record.load();
            }
        } finally {
            this.state.isSavingPara = false;
        }
    }

    onFieldDragStart(ev, field) {
        if (this.props.readonly) {
            return;
        }
        this.state.draggingField = field;
        if (ev.dataTransfer) {
            ev.dataTransfer.effectAllowed = "copy";
            ev.dataTransfer.setData("text/plain", field.code);
        }
    }

    onFieldDragEnd() {
        this.state.draggingField = null;
        this.state.hoverParaKey = null;
    }

    onParaDragOver(ev, para) {
        if (this.props.readonly) {
            return;
        }
        ev.preventDefault();
        if (this.state.hoverParaKey !== para.para_key) {
            this.state.hoverParaKey = para.para_key;
        }
    }

    onParaDrop(ev, para) {
        if (this.props.readonly) {
            return;
        }
        ev.preventDefault();
        this.state.hoverParaKey = null;

        let code = this.state.draggingField ? this.state.draggingField.code : null;
        if (!code && ev.dataTransfer) {
            code = ev.dataTransfer.getData("text/plain");
        }
        this.state.draggingField = null;
        if (!code || !LABEL_BY_CODE[code]) {
            return;
        }

        const rawOffset = this._resolvePointOffset(ev.clientX, ev.clientY, ev.currentTarget, para);
        if (code === "th_space_4") {
            this._insertPlacement(para.para_key, rawOffset, 0, code);
            return;
        }
        const target = this._detectBlankReplacement(para.text || "", rawOffset);
        this._insertPlacement(para.para_key, target.offset, target.length, code);
    }

    onPaletteFieldClick(field) {
        if (this.props.readonly || !this.state.activeCursor) {
            return;
        }
        const cur = this.state.activeCursor;
        const len = field.code === "th_space_4" ? 0 : cur.length;
        this._insertPlacement(cur.para_key, cur.offset, len, field.code);
    }

    _insertPlacement(paraKey, offset, length, code) {
        const list = [...this.placements];
        const newId = `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
        list.push({
            id: newId,
            para_key: paraKey,
            offset,
            length,
            code,
            label: this.getFieldLabel(code),
        });
        this.props.update(JSON.stringify(list));
        this.state.activeCursor = null;
    }

    removePlacement(placementId) {
        if (this.props.readonly) {
            return;
        }
        const list = this.placements.filter((p) => p.id !== placementId);
        this.props.update(JSON.stringify(list));
    }

    clearAllPlacements() {
        if (this.props.readonly) {
            return;
        }
        this.props.update("[]");
        this.state.activeCursor = null;
    }
}

ThDocxMapperField.template = "th_collaborator.ThDocxMapperField";
ThDocxMapperField.supportedTypes = ["text", "char"];
ThDocxMapperField.props = {
    ...standardFieldProps,
};

registry.category("fields").add("th_docx_mapper", ThDocxMapperField);
