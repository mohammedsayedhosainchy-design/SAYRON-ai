"""Stage 11: File & Document Intelligence — real stdlib creators & converters for DOCX, XLSX, PPTX, PDF, CSV, JSON, TXT, MD, HTML."""

from __future__ import annotations

import csv
import html
import io
import json
import zipfile
from typing import Any
from xml.sax.saxutils import escape as xml_escape


def create_text_bytes(content: str) -> bytes:
    return (content or "").encode("utf-8")


def create_csv_bytes(rows: list[list[Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    for row in rows:
        writer.writerow(["" if v is None else str(v) for v in row])
    return buf.getvalue().encode("utf-8")


def create_json_bytes(data: Any) -> bytes:
    return json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")


def create_html_report_bytes(title: str, sections: list[dict[str, str]]) -> bytes:
    body_parts = [f"<h1>{html.escape(title)}</h1>"]
    for sec in sections:
        heading = sec.get("heading") or ""
        text = sec.get("content") or ""
        if heading:
            body_parts.append(f"<h2>{html.escape(heading)}</h2>")
        body_parts.append(f"<p>{html.escape(text).replace(chr(10), '<br/>')}</p>")
    doc = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title></head>"
        f"<body>{''.join(body_parts)}</body></html>"
    )
    return doc.encode("utf-8")


def create_docx_bytes(title: str, paragraphs: list[str], *, author: str = "SAYRON") -> bytes:
    """Create a valid minimal OOXML .docx document using Python stdlib zipfile."""
    p_xml_parts: list[str] = []
    if title:
        p_xml_parts.append(
            f'<w:p><w:r><w:rPr><w:b/><w:sz w:val="32"/></w:rPr>'
            f'<w:t xml:space="preserve">{xml_escape(title)}</w:t></w:r></w:p>'
        )
    for p in paragraphs:
        p_xml_parts.append(
            f'<w:p><w:r><w:t xml:space="preserve">{xml_escape(str(p))}</w:t></w:r></w:p>'
        )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(p_xml_parts)}<w:sectPr/></w:body></w:document>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
        'Target="docProps/core.xml"/>'
        '</Relationships>'
    )
    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:title>{xml_escape(title or "Document")}</dc:title>'
        f'<dc:creator>{xml_escape(author)}</dc:creator>'
        '</cp:coreProperties>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("docProps/core.xml", core)
        zf.writestr("word/document.xml", document_xml)
    return buf.getvalue()


def _col_letter(idx: int) -> str:
    res = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def create_xlsx_bytes(sheets: list[dict[str, Any]]) -> bytes:
    """Create a valid minimal OOXML .xlsx workbook supporting text, numbers, and formulas."""
    if not sheets:
        sheets = [{"name": "Sheet1", "rows": []}]

    wb_sheets_xml: list[str] = []
    wb_rels_xml: list[str] = []
    ct_overrides: list[str] = []
    sheet_files: list[tuple[str, str]] = []

    for s_idx, sheet in enumerate(sheets, start=1):
        name = xml_escape(str(sheet.get("name") or f"Sheet{s_idx}")[:31])
        wb_sheets_xml.append(f'<sheet name="{name}" sheetId="{s_idx}" r:id="rId{s_idx}"/>')
        wb_rels_xml.append(
            f'<Relationship Id="rId{s_idx}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{s_idx}.xml"/>'
        )
        ct_overrides.append(
            f'<Override PartName="/xl/worksheets/sheet{s_idx}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )

        rows_xml: list[str] = []
        for r_idx, row in enumerate(sheet.get("rows") or [], start=1):
            cells_xml: list[str] = []
            for c_idx, val in enumerate(row):
                ref = f"{_col_letter(c_idx)}{r_idx}"
                if isinstance(val, str) and val.startswith("="):
                    formula = xml_escape(val[1:])
                    cells_xml.append(f'<c r="{ref}"><f>{formula}</f></c>')
                elif isinstance(val, (int, float)) and not isinstance(val, bool):
                    cells_xml.append(f'<c r="{ref}"><v>{val}</v></c>')
                else:
                    s_val = xml_escape("" if val is None else str(val))
                    cells_xml.append(f'<c r="{ref}" t="inlineStr"><is><t>{s_val}</t></is></c>')
            rows_xml.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')

        ws_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(rows_xml)}</sheetData></worksheet>'
        )
        sheet_files.append((f"xl/worksheets/sheet{s_idx}.xml", ws_xml))

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets>{"".join(wb_sheets_xml)}</sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'{"".join(wb_rels_xml)}</Relationships>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        f'{"".join(ct_overrides)}</Types>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        for path, xml_body in sheet_files:
            zf.writestr(path, xml_body)
    return buf.getvalue()


def create_pptx_bytes(slides: list[dict[str, Any]]) -> bytes:
    """Create a valid minimal OOXML .pptx presentation with slide text and optional speaker notes."""
    if not slides:
        slides = [{"title": "Slide 1", "body": ""}]

    sld_ids_xml: list[str] = []
    pres_rels_xml: list[str] = []
    ct_overrides: list[str] = []
    files_to_write: list[tuple[str, str]] = []

    for i, slide in enumerate(slides, start=1):
        title = str(slide.get("title") or f"Slide {i}")
        body = str(slide.get("body") or "")
        notes = str(slide.get("notes") or "")
        sld_ids_xml.append(f'<p:sldId id="{255 + i}" r:id="rId{i}"/>')
        pres_rels_xml.append(
            f'<Relationship Id="rId{i}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
            f'Target="slides/slide{i}.xml"/>'
        )
        ct_overrides.append(
            f'<Override PartName="/ppt/slides/slide{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        )

        text_lines = [title] + [ln for ln in body.splitlines() if ln.strip()]
        paras_xml = "".join(
            f'<a:p><a:r><a:t>{xml_escape(line)}</a:t></a:r></a:p>' for line in text_lines
        )
        slide_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            f'<p:cSld><p:spTree><p:sp><p:txBody>{paras_xml}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
        )
        files_to_write.append((f"ppt/slides/slide{i}.xml", slide_xml))

        if notes:
            ct_overrides.append(
                f'<Override PartName="/ppt/notesSlides/notesSlide{i}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>'
            )
            notes_xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                f'<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{xml_escape(notes)}</a:t></a:r></a:p>'
                '</p:txBody></p:sp></p:spTree></p:cSld></p:notes>'
            )
            files_to_write.append((f"ppt/notesSlides/notesSlide{i}.xml", notes_xml))

    pres_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<p:sldIdLst>{"".join(sld_ids_xml)}</p:sldIdLst></p:presentation>'
    )
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'{"".join(pres_rels_xml)}</Relationships>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="ppt/presentation.xml"/></Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        f'{"".join(ct_overrides)}</Types>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("ppt/presentation.xml", pres_xml)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        for path, body_xml in files_to_write:
            zf.writestr(path, body_xml)
    return buf.getvalue()


def _escape_pdf_text(text: str) -> str:
    safe = (text or "").encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def create_pdf_report_bytes(title: str, lines: list[str], *, lines_per_page: int = 44) -> bytes:
    """Create a valid, readable %PDF-1.4 multi-page report using pure Python stdlib."""
    all_lines = [title, ""] + [str(ln) for ln in lines]
    wrapped: list[str] = []
    for ln in all_lines:
        if len(ln) <= 92:
            wrapped.append(ln)
        else:
            for i in range(0, len(ln), 92):
                wrapped.append(ln[i : i + 92])

    pages_lines = [wrapped[i : i + lines_per_page] for i in range(0, max(1, len(wrapped)), lines_per_page)]
    objects: list[bytes] = []

    # 1: Catalog, 2: Pages, 3: Font
    page_obj_nums: list[int] = []
    content_obj_nums: list[int] = []
    next_num = 4
    for _ in pages_lines:
        page_obj_nums.append(next_num)
        content_obj_nums.append(next_num + 1)
        next_num += 2

    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    kids = " ".join(f"{n} 0 R" for n in page_obj_nums)
    objects.append(f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {len(page_obj_nums)} >>\nendobj\n".encode("ascii"))
    objects.append(b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")

    for p_num, c_num, p_lines in zip(page_obj_nums, content_obj_nums, pages_lines):
        stream_ops = ["BT", "/F1 11 Tf", "50 760 Td", "15 TL"]
        for ln in p_lines:
            stream_ops.append(f"({_escape_pdf_text(ln)}) Tj T*")
        stream_ops.append("ET")
        stream_bytes = "\n".join(stream_ops).encode("latin-1")
        objects.append(
            f"{p_num} 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {c_num} 0 R >>\nendobj\n".encode("ascii")
        )
        objects.append(
            f"{c_num} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        )

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(out.tell())
        out.write(obj)
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return out.getvalue()
