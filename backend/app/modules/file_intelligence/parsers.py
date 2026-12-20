"""Stage 11: File & Document Intelligence — document & image metadata parsers with source references."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from html.parser import HTMLParser
from typing import Any

from app.modules.file_intelligence.security import (
    BLOCKED_EXECUTABLE_EXTENSIONS,
    detect_macros_or_scripts,
    get_extension,
    sanitize_document_content,
)
from app.modules.file_intelligence.types import (
    DocumentChunk,
    ExtractedDocument,
    FileIntelStatus,
)

# Optional heavy dependencies (auto-used on Windows when installed)
def detect_document_capabilities() -> dict[str, bool]:
    caps: dict[str, bool] = {}
    for key, mod in (
        ("pypdf", "pypdf"),
        ("pymupdf", "fitz"),
        ("python_docx", "docx"),
        ("openpyxl", "openpyxl"),
        ("python_pptx", "pptx"),
        ("pillow", "PIL"),
        ("pytesseract", "pytesseract"),
        ("reportlab", "reportlab"),
    ):
        try:
            __import__(mod)
            caps[key] = True
        except ImportError:
            caps[key] = False
    return caps


class _TextExtractorHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.chunks: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript"}:
            self._skip = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript"}:
            self._skip = False

    def handle_data(self, data: str) -> None:
        if not self._skip:
            cleaned = data.strip()
            if cleaned:
                self.chunks.append(cleaned)


def chunk_text_with_refs(
    *,
    file_id: str,
    sections: list[tuple[str, str]],
    chunk_size: int = 1200,
    overlap: int = 150,
) -> list[DocumentChunk]:
    """Split extracted (source_ref, text) sections into bounded overlapping chunks."""
    chunks: list[DocumentChunk] = []
    idx = 0
    step = max(200, chunk_size - overlap)
    for ref, text in sections:
        cleaned = (text or "").strip()
        if not cleaned:
            continue
        if len(cleaned) <= chunk_size:
            chunks.append(
                DocumentChunk(
                    chunk_id=f"{file_id}-c{idx}",
                    file_id=file_id,
                    chunk_index=idx,
                    source_ref=ref,
                    text=cleaned,
                )
            )
            idx += 1
        else:
            pos = 0
            part = 1
            while pos < len(cleaned):
                slice_text = cleaned[pos : pos + chunk_size].strip()
                if slice_text:
                    chunks.append(
                        DocumentChunk(
                            chunk_id=f"{file_id}-c{idx}",
                            file_id=file_id,
                            chunk_index=idx,
                            source_ref=f"{ref}#part:{part}",
                            text=slice_text,
                        )
                    )
                    idx += 1
                    part += 1
                pos += step
    return chunks


def _build_doc(
    *,
    file_id: str,
    filename: str,
    ext: str,
    category: str,
    status: FileIntelStatus,
    sections: list[tuple[str, str]],
    metadata: dict[str, Any] | None = None,
    pages: list[dict[str, Any]] | None = None,
    sheets: list[dict[str, Any]] | None = None,
    slides: list[dict[str, Any]] | None = None,
    tables: list[dict[str, Any]] | None = None,
    formulas: list[dict[str, str]] | None = None,
    warnings: list[str] | None = None,
    has_macros: bool = False,
    needs_ocr: bool = False,
    engine: str = "stdlib",
    error_message: str = "",
) -> ExtractedDocument:
    meta = dict(metadata or {})
    combined_raw = "\n\n".join(f"[{ref}]\n{txt}" for ref, txt in sections if txt.strip())
    sanitized, inj_detected, inj_warnings = sanitize_document_content(filename, combined_raw)
    all_warnings = list(warnings or []) + inj_warnings
    if has_macros:
        all_warnings.append("Document contains embedded script or macro markers. SAYRON will never execute them.")
    chunks = chunk_text_with_refs(file_id=file_id, sections=sections)
    meta.setdefault("char_count", len(combined_raw))
    meta.setdefault("word_count", len(combined_raw.split()))
    meta.setdefault("chunk_count", len(chunks))
    return ExtractedDocument(
        file_id=file_id,
        filename=filename,
        extension=ext,
        category=category,
        status=status,
        raw_text=combined_raw,
        sanitized_text=sanitized,
        chunks=chunks,
        metadata=meta,
        pages=pages or [],
        sheets=sheets or [],
        slides=slides or [],
        tables=tables or [],
        formulas=formulas or [],
        warnings=all_warnings,
        prompt_injection_detected=inj_detected,
        has_macros_or_scripts=has_macros,
        needs_ocr=needs_ocr,
        engine=engine,
        error_message=error_message,
    )


def _decode_text_bytes(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "utf-16", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _extract_pdf_literal_strings(stream_text: str) -> str:
    """Extract PDF Tj / TJ text operator strings honestly without executing PDF code."""
    parts: list[str] = []
    # Match (text) Tj or [(text) -20 (more)] TJ
    for match in re.finditer(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", stream_text):
        parts.append(_unescape_pdf_string(match.group(1)))
    for arr_match in re.finditer(r"\[(.*?)\]\s*TJ", stream_text, re.DOTALL):
        seg = []
        for s_match in re.finditer(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)", arr_match.group(1)):
            seg.append(_unescape_pdf_string(s_match.group(1)))
        if seg:
            parts.append("".join(seg))
    return "\n".join(p.strip() for p in parts if p.strip())


def _unescape_pdf_string(s: str) -> str:
    return (
        s.replace("\\n", "\n")
        .replace("\\r", "\r")
        .replace("\\t", "\t")
        .replace("\\(", "(")
        .replace("\\)", ")")
        .replace("\\\\", "\\")
    )


def parse_pdf(file_id: str, filename: str, data: bytes) -> ExtractedDocument:
    """Parse PDF page-by-page using pypdf when installed, else pure-Python stream reader."""
    if not data.startswith(b"%PDF-"):
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".pdf",
            category="pdf",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message="File does not have a valid PDF header (%PDF-).",
        )

    raw_latin = data.decode("latin-1", errors="ignore")
    has_macros = detect_macros_or_scripts(raw_latin)

    # Encrypted / password-protected detection
    if b"/Encrypt" in data:
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".pdf",
            category="pdf",
            status=FileIntelStatus.ENCRYPTED,
            sections=[],
            metadata={"size_bytes": len(data), "encrypted": True},
            has_macros=has_macros,
            warnings=["PDF is encrypted or password-protected. Provide an unlocked copy to extract text."],
            error_message="PDF is password-protected or encrypted.",
        )

    # Try pypdf if installed on Windows
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            return _build_doc(
                file_id=file_id,
                filename=filename,
                ext=".pdf",
                category="pdf",
                status=FileIntelStatus.ENCRYPTED,
                sections=[],
                metadata={"size_bytes": len(data), "encrypted": True},
                error_message="PDF is password-protected or encrypted.",
            )
        pages: list[dict[str, Any]] = []
        sections: list[tuple[str, str]] = []
        for i, page in enumerate(reader.pages, start=1):
            txt = (page.extract_text() or "").strip()
            pages.append({"page": i, "text": txt, "char_count": len(txt)})
            if txt:
                sections.append((f"page:{i}", txt))
        needs_ocr = len(reader.pages) > 0 and not sections
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".pdf",
            category="pdf",
            status=FileIntelStatus.NEEDS_OCR if needs_ocr else FileIntelStatus.READY,
            sections=sections,
            metadata={"size_bytes": len(data), "page_count": len(reader.pages)},
            pages=pages,
            has_macros=has_macros,
            needs_ocr=needs_ocr,
            engine="pypdf",
            warnings=(["PDF appears scanned or image-only; OCR is required."] if needs_ocr else []),
        )
    except ImportError:
        pass
    except Exception as exc:
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".pdf",
            category="pdf",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message=f"Could not parse PDF: {exc}",
        )

    # Pure-Python page/stream extraction fallback (supports SAYRON-generated and standard text PDFs)
    page_objs = re.findall(rb"/Type\s*/Page\b(?!s)", data)
    page_count = max(1, len(page_objs))
    extracted_pages: list[str] = []
    for stream_match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        blob = stream_match.group(1)
        decompressed = blob
        try:
            decompressed = zlib.decompress(blob)
        except Exception:
            pass
        text_stream = decompressed.decode("latin-1", errors="ignore")
        txt = _extract_pdf_literal_strings(text_stream)
        if txt:
            extracted_pages.append(txt)

    pages_out: list[dict[str, Any]] = []
    sections_out: list[tuple[str, str]] = []
    for i, txt in enumerate(extracted_pages, start=1):
        pages_out.append({"page": i, "text": txt, "char_count": len(txt)})
        sections_out.append((f"page:{i}", txt))

    if not sections_out and (b"/Image" in data or b"/DCTDecode" in data):
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".pdf",
            category="pdf",
            status=FileIntelStatus.NEEDS_OCR,
            sections=[],
            metadata={"size_bytes": len(data), "page_count": page_count},
            has_macros=has_macros,
            needs_ocr=True,
            engine="stdlib_pdf",
            warnings=["PDF appears scanned or image-based. Install pytesseract/Pillow/pypdf or enable OCR on Windows."],
        )

    if not sections_out and b"%%EOF" not in data:
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".pdf",
            category="pdf",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            engine="stdlib_pdf",
            error_message="PDF appears truncated or corrupted (missing %%EOF marker).",
        )

    return _build_doc(
        file_id=file_id,
        filename=filename,
        ext=".pdf",
        category="pdf",
        status=FileIntelStatus.READY,
        sections=sections_out,
        metadata={"size_bytes": len(data), "page_count": max(page_count, len(extracted_pages))},
        pages=pages_out,
        has_macros=has_macros,
        engine="stdlib_pdf",
    )


def _strip_xml_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def parse_docx(file_id: str, filename: str, data: bytes) -> ExtractedDocument:
    """Parse OOXML .docx paragraphs, tables, metadata, and macro markers via stdlib zipfile."""
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".docx",
            category="docx",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message="File is not a valid DOCX/OOXML archive.",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            names = zf.namelist()
            has_macros = detect_macros_or_scripts(" ".join(names))
            if any(info.flag_bits & 0x1 for info in zf.infolist()):
                return _build_doc(
                    file_id=file_id,
                    filename=filename,
                    ext=".docx",
                    category="docx",
                    status=FileIntelStatus.ENCRYPTED,
                    sections=[],
                    metadata={"size_bytes": len(data), "encrypted": True},
                    error_message="DOCX archive is password-protected.",
                )
            if "word/document.xml" not in names:
                return _build_doc(
                    file_id=file_id,
                    filename=filename,
                    ext=".docx",
                    category="docx",
                    status=FileIntelStatus.CORRUPTED,
                    sections=[],
                    metadata={"size_bytes": len(data)},
                    error_message="DOCX archive is missing word/document.xml.",
                )
            root = ET.fromstring(zf.read("word/document.xml"))
            paragraphs: list[str] = []
            tables_out: list[dict[str, Any]] = []
            for elem in root.iter():
                local = _strip_xml_ns(elem.tag)
                if local == "p":
                    texts = [t.text for t in elem.iter() if _strip_xml_ns(t.tag) == "t" and t.text]
                    line = "".join(texts).strip()
                    if line:
                        paragraphs.append(line)
                elif local == "tbl":
                    rows: list[list[str]] = []
                    for tr in elem:
                        if _strip_xml_ns(tr.tag) == "tr":
                            row_cells: list[str] = []
                            for tc in tr:
                                if _strip_xml_ns(tc.tag) == "tc":
                                    cell_txt = "".join(
                                        t.text for t in tc.iter() if _strip_xml_ns(t.tag) == "t" and t.text
                                    ).strip()
                                    row_cells.append(cell_txt)
                            if row_cells:
                                rows.append(row_cells)
                    if rows:
                        tables_out.append({"table_index": len(tables_out) + 1, "rows": rows})

            meta: dict[str, Any] = {
                "size_bytes": len(data),
                "paragraph_count": len(paragraphs),
                "table_count": len(tables_out),
            }
            if "docProps/core.xml" in names:
                try:
                    core_root = ET.fromstring(zf.read("docProps/core.xml"))
                    for child in core_root:
                        tag = _strip_xml_ns(child.tag)
                        if tag in {"title", "creator", "subject", "created", "modified"} and child.text:
                            meta[tag] = child.text.strip()
                except Exception:
                    pass

            sections = [(f"paragraph:{i}", p) for i, p in enumerate(paragraphs, start=1)]
            return _build_doc(
                file_id=file_id,
                filename=filename,
                ext=".docx",
                category="docx",
                status=FileIntelStatus.READY,
                sections=sections,
                metadata=meta,
                tables=tables_out,
                has_macros=has_macros,
                engine="stdlib_ooxml",
            )
    except Exception as exc:
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".docx",
            category="docx",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message=f"Could not parse DOCX: {exc}",
        )


def _xlsx_col_to_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def parse_xlsx(file_id: str, filename: str, data: bytes) -> ExtractedDocument:
    """Parse OOXML .xlsx sheets, rows, formulas, and numeric summary stats via stdlib zipfile."""
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".xlsx",
            category="spreadsheet",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message="File is not a valid XLSX/OOXML archive.",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            names = zf.namelist()
            has_macros = detect_macros_or_scripts(" ".join(names))
            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root:
                    if _strip_xml_ns(si.tag) == "si":
                        txt = "".join(t.text for t in si.iter() if _strip_xml_ns(t.tag) == "t" and t.text)
                        shared_strings.append(txt)

            sheet_names: list[tuple[str, str]] = []
            if "xl/workbook.xml" in names:
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                idx = 1
                for el in wb_root.iter():
                    if _strip_xml_ns(el.tag) == "sheet":
                        name = el.attrib.get("name", f"Sheet{idx}")
                        path = f"xl/worksheets/sheet{idx}.xml"
                        if path in names:
                            sheet_names.append((name, path))
                        idx += 1
            if not sheet_names:
                for n in sorted(names):
                    if re.match(r"xl/worksheets/sheet\d+\.xml$", n):
                        sheet_names.append((os.path.basename(n).replace(".xml", ""), n))

            sheets_out: list[dict[str, Any]] = []
            tables_out: list[dict[str, Any]] = []
            formulas_out: list[dict[str, str]] = []
            sections: list[tuple[str, str]] = []
            numeric_values: list[float] = []

            for s_name, s_path in sheet_names:
                s_root = ET.fromstring(zf.read(s_path))
                rows: list[list[str]] = []
                for row_el in s_root.iter():
                    if _strip_xml_ns(row_el.tag) != "row":
                        continue
                    r_num = row_el.attrib.get("r", str(len(rows) + 1))
                    row_vals: dict[int, str] = {}
                    max_col = -1
                    for c_el in row_el:
                        if _strip_xml_ns(c_el.tag) != "c":
                            continue
                        ref = c_el.attrib.get("r", "")
                        col_idx = _xlsx_col_to_index(ref) if ref else max_col + 1
                        max_col = max(max_col, col_idx)
                        ctype = c_el.attrib.get("t", "")
                        val = ""
                        for child in c_el:
                            ctag = _strip_xml_ns(child.tag)
                            if ctag == "f" and child.text:
                                formulas_out.append({"sheet": s_name, "cell": ref, "formula": f"={child.text}"})
                            elif ctag == "v" and child.text is not None:
                                raw_v = child.text
                                if ctype == "s":
                                    try:
                                        val = shared_strings[int(raw_v)]
                                    except (ValueError, IndexError):
                                        val = raw_v
                                else:
                                    val = raw_v
                                    if ctype != "str":
                                        try:
                                            numeric_values.append(float(raw_v))
                                        except ValueError:
                                            pass
                            elif ctag == "is":
                                val = "".join(t.text for t in child.iter() if _strip_xml_ns(t.tag) == "t" and t.text)
                        row_vals[col_idx] = val
                    if max_col >= 0:
                        row_list = [row_vals.get(i, "") for i in range(max_col + 1)]
                        rows.append(row_list)
                        line = " | ".join(row_list)
                        if line.strip(" |"):
                            sections.append((f"sheet:{s_name}!row:{r_num}", line))

                sheets_out.append({"name": s_name, "row_count": len(rows), "rows": rows[:100]})
                if rows:
                    tables_out.append({"sheet": s_name, "headers": rows[0], "row_count": max(0, len(rows) - 1)})

            stats: dict[str, Any] = {}
            if numeric_values:
                stats = {
                    "numeric_cell_count": len(numeric_values),
                    "sum": round(sum(numeric_values), 4),
                    "min": min(numeric_values),
                    "max": max(numeric_values),
                    "avg": round(sum(numeric_values) / len(numeric_values), 4),
                }

            return _build_doc(
                file_id=file_id,
                filename=filename,
                ext=".xlsx",
                category="spreadsheet",
                status=FileIntelStatus.READY,
                sections=sections,
                metadata={
                    "size_bytes": len(data),
                    "sheet_count": len(sheets_out),
                    "formula_count": len(formulas_out),
                    "numeric_stats": stats,
                },
                sheets=sheets_out,
                tables=tables_out,
                formulas=formulas_out,
                has_macros=has_macros,
                engine="stdlib_ooxml",
            )
    except Exception as exc:
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".xlsx",
            category="spreadsheet",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message=f"Could not parse XLSX: {exc}",
        )


def parse_pptx(file_id: str, filename: str, data: bytes) -> ExtractedDocument:
    """Parse OOXML .pptx slide-by-slide text and speaker notes via stdlib zipfile."""
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".pptx",
            category="presentation",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message="File is not a valid PPTX/OOXML archive.",
        )
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
            names = zf.namelist()
            has_macros = detect_macros_or_scripts(" ".join(names))
            slide_files = sorted(
                (n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                key=lambda x: int(re.findall(r"\d+", x)[-1]),
            )
            if not slide_files:
                return _build_doc(
                    file_id=file_id,
                    filename=filename,
                    ext=".pptx",
                    category="presentation",
                    status=FileIntelStatus.CORRUPTED,
                    sections=[],
                    metadata={"size_bytes": len(data)},
                    error_message="PPTX archive contains no slide XML files.",
                )

            slides_out: list[dict[str, Any]] = []
            sections: list[tuple[str, str]] = []
            for idx, sf in enumerate(slide_files, start=1):
                root = ET.fromstring(zf.read(sf))
                texts = [t.text.strip() for t in root.iter() if _strip_xml_ns(t.tag) == "t" and t.text and t.text.strip()]
                notes_text = ""
                notes_path = f"ppt/notesSlides/notesSlide{idx}.xml"
                if notes_path in names:
                    n_root = ET.fromstring(zf.read(notes_path))
                    n_texts = [t.text.strip() for t in n_root.iter() if _strip_xml_ns(t.tag) == "t" and t.text and t.text.strip()]
                    notes_text = "\n".join(n_texts)
                joined = "\n".join(texts)
                title = texts[0] if texts else f"Slide {idx}"
                slides_out.append({"slide": idx, "title": title, "text": joined, "notes": notes_text})
                if joined or notes_text:
                    sec_text = joined + (f"\n[Speaker Notes]: {notes_text}" if notes_text else "")
                    sections.append((f"slide:{idx}", sec_text))

            return _build_doc(
                file_id=file_id,
                filename=filename,
                ext=".pptx",
                category="presentation",
                status=FileIntelStatus.READY,
                sections=sections,
                metadata={"size_bytes": len(data), "slide_count": len(slides_out)},
                slides=slides_out,
                has_macros=has_macros,
                engine="stdlib_ooxml",
            )
    except Exception as exc:
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=".pptx",
            category="presentation",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message=f"Could not parse PPTX: {exc}",
        )


def parse_csv(file_id: str, filename: str, data: bytes, *, ext: str = ".csv") -> ExtractedDocument:
    text = _decode_text_bytes(data)
    delimiter = "\t" if ext == ".tsv" else ","
    try:
        sample = text[:4096]
        if ext != ".tsv" and sample.count(";") > sample.count(",") * 2:
            delimiter = ";"
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        rows = [row for row in reader if any(cell.strip() for cell in row)]
    except Exception as exc:
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=ext,
            category="spreadsheet",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message=f"Could not parse CSV/TSV: {exc}",
        )

    headers = rows[0] if rows else []
    data_rows = rows[1:] if len(rows) > 1 else []
    col_stats: dict[str, dict[str, Any]] = {}
    for c_idx, h in enumerate(headers):
        nums: list[float] = []
        for r in data_rows:
            if c_idx < len(r):
                try:
                    nums.append(float(r[c_idx].replace(",", "").strip()))
                except ValueError:
                    pass
        if nums:
            col_stats[h or f"col_{c_idx+1}"] = {
                "count": len(nums),
                "sum": round(sum(nums), 4),
                "min": min(nums),
                "max": max(nums),
                "avg": round(sum(nums) / len(nums), 4),
            }

    sections = [(f"row:{i}", " | ".join(r)) for i, r in enumerate(rows, start=1)]
    return _build_doc(
        file_id=file_id,
        filename=filename,
        ext=ext,
        category="spreadsheet",
        status=FileIntelStatus.READY,
        sections=sections,
        metadata={
            "size_bytes": len(data),
            "delimiter": delimiter,
            "row_count": len(data_rows),
            "column_count": len(headers),
            "columns": headers,
            "numeric_stats": col_stats,
        },
        sheets=[{"name": "data", "row_count": len(rows), "rows": rows[:100]}],
        tables=[{"headers": headers, "row_count": len(data_rows)}],
        engine="stdlib_csv",
    )


def _inspect_image_dimensions(data: bytes, ext: str) -> dict[str, Any]:
    meta: dict[str, Any] = {"size_bytes": len(data), "format": ext.lstrip(".").upper()}
    if ext == ".png" and len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        w, h = struct.unpack(">II", data[16:24])
        meta["width"], meta["height"] = int(w), int(h)
    elif ext in {".jpg", ".jpeg"} and data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in {0xC0, 0xC1, 0xC2}:
                h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                meta["width"], meta["height"] = int(w), int(h)
                break
            length = struct.unpack(">H", data[i + 2 : i + 4])[0]
            i += 2 + length
    elif ext == ".webp" and len(data) >= 30 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        meta["format"] = "WEBP"
    return meta


def parse_image_doc(file_id: str, filename: str, data: bytes, ext: str) -> ExtractedDocument:
    meta = _inspect_image_dimensions(data, ext)
    valid_magic = (
        (ext == ".png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
        or (ext in {".jpg", ".jpeg"} and data.startswith(b"\xff\xd8"))
        or (ext == ".webp" and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        or (ext == ".bmp" and data.startswith(b"BM"))
    )
    if not valid_magic:
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=ext,
            category="image",
            status=FileIntelStatus.CORRUPTED,
            sections=[],
            metadata=meta,
            error_message=f"Image file header does not match '{ext}' format.",
        )

    # Optional OCR if Pillow + pytesseract installed
    ocr_text = ""
    engine = "stdlib_image_header"
    try:
        from PIL import Image  # type: ignore
        import pytesseract  # type: ignore

        img = Image.open(io.BytesIO(data))
        meta["width"], meta["height"] = img.size
        meta["mode"] = img.mode
        ocr_text = (pytesseract.image_to_string(img) or "").strip()
        engine = "pytesseract"
    except Exception:
        pass

    sections = [("image:ocr", ocr_text)] if ocr_text else []
    warnings = [] if ocr_text else ["No OCR text extracted (pytesseract/Pillow not installed in this runtime)."]
    return _build_doc(
        file_id=file_id,
        filename=filename,
        ext=ext,
        category="image",
        status=FileIntelStatus.READY if ocr_text else FileIntelStatus.NEEDS_OCR,
        sections=sections,
        metadata=meta,
        needs_ocr=not bool(ocr_text),
        engine=engine,
        warnings=warnings,
    )


def parse_document(file_id: str, filename: str, data: bytes) -> ExtractedDocument:
    """Dispatch document bytes to the appropriate real parser with honest error detection."""
    ext = get_extension(filename)
    sha256 = hashlib.sha256(data).hexdigest()

    if ext in BLOCKED_EXECUTABLE_EXTENSIONS:
        return _build_doc(
            file_id=file_id,
            filename=filename,
            ext=ext,
            category="blocked",
            status=FileIntelStatus.UNSUPPORTED,
            sections=[],
            metadata={"size_bytes": len(data), "sha256": sha256},
            error_message=f"Executable/macro-enabled type '{ext}' is blocked for safety.",
        )

    if ext == ".pdf":
        doc = parse_pdf(file_id, filename, data)
    elif ext == ".docx":
        doc = parse_docx(file_id, filename, data)
    elif ext == ".xlsx":
        doc = parse_xlsx(file_id, filename, data)
    elif ext == ".pptx":
        doc = parse_pptx(file_id, filename, data)
    elif ext in {".csv", ".tsv"}:
        doc = parse_csv(file_id, filename, data, ext=ext)
    elif ext in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
        doc = parse_image_doc(file_id, filename, data, ext)
    elif ext in {".doc", ".xls", ".ppt"}:
        doc = _build_doc(
            file_id=file_id,
            filename=filename,
            ext=ext,
            category="legacy",
            status=FileIntelStatus.UNSUPPORTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            warnings=[
                f"Legacy binary Office format '{ext}' requires LibreOffice/Microsoft Office conversion "
                f"to modern OOXML (.docx/.xlsx/.pptx) for reliable extraction."
            ],
            error_message=f"Legacy format '{ext}' is not directly supported without LibreOffice.",
        )
    elif ext == ".json":
        text = _decode_text_bytes(data)
        try:
            parsed = json.loads(text)
            pretty = json.dumps(parsed, indent=2, ensure_ascii=False)
            doc = _build_doc(
                file_id=file_id,
                filename=filename,
                ext=ext,
                category="structured",
                status=FileIntelStatus.READY,
                sections=[("json:root", pretty)],
                metadata={"size_bytes": len(data), "root_type": type(parsed).__name__},
                engine="stdlib_json",
            )
        except json.JSONDecodeError as exc:
            doc = _build_doc(
                file_id=file_id,
                filename=filename,
                ext=ext,
                category="structured",
                status=FileIntelStatus.CORRUPTED,
                sections=[],
                metadata={"size_bytes": len(data)},
                error_message=f"Invalid JSON: {exc}",
            )
    elif ext == ".xml":
        text = _decode_text_bytes(data)
        has_macros = detect_macros_or_scripts(text)
        try:
            # Disallow DTD/entity expansion attacks by rejecting <!DOCTYPE / <!ENTITY
            if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.IGNORECASE):
                return _build_doc(
                    file_id=file_id,
                    filename=filename,
                    ext=ext,
                    category="structured",
                    status=FileIntelStatus.UNSUPPORTED,
                    sections=[],
                    metadata={"size_bytes": len(data), "sha256": sha256},
                    error_message="XML DTD/ENTITY declarations are rejected for security.",
                )
            root = ET.fromstring(text)
            values = [el.text.strip() for el in root.iter() if el.text and el.text.strip()]
            doc = _build_doc(
                file_id=file_id,
                filename=filename,
                ext=ext,
                category="structured",
                status=FileIntelStatus.READY,
                sections=[("xml:body", "\n".join(values))],
                metadata={"size_bytes": len(data), "root_tag": _strip_xml_ns(root.tag)},
                has_macros=has_macros,
                engine="stdlib_xml",
            )
        except ET.ParseError as exc:
            doc = _build_doc(
                file_id=file_id,
                filename=filename,
                ext=ext,
                category="structured",
                status=FileIntelStatus.CORRUPTED,
                sections=[],
                metadata={"size_bytes": len(data)},
                error_message=f"Malformed XML: {exc}",
            )
    elif ext in {".html", ".htm"}:
        text = _decode_text_bytes(data)
        has_macros = detect_macros_or_scripts(text)
        parser = _TextExtractorHTMLParser()
        parser.feed(text)
        body = "\n".join(parser.chunks)
        doc = _build_doc(
            file_id=file_id,
            filename=filename,
            ext=ext,
            category="structured",
            status=FileIntelStatus.READY,
            sections=[("html:body", body)],
            metadata={"size_bytes": len(data)},
            has_macros=has_macros,
            engine="stdlib_html",
        )
    elif ext in {".txt", ".md", ".markdown", ".yaml", ".yml", ".log", ".rtf"}:
        text = _decode_text_bytes(data)
        lines = text.splitlines()
        sections = []
        block_size = 60
        for start in range(0, max(1, len(lines)), block_size):
            slice_lines = lines[start : start + block_size]
            if slice_lines:
                sections.append((f"lines:{start + 1}-{start + len(slice_lines)}", "\n".join(slice_lines)))
        doc = _build_doc(
            file_id=file_id,
            filename=filename,
            ext=ext,
            category="text",
            status=FileIntelStatus.READY,
            sections=sections,
            metadata={"size_bytes": len(data), "line_count": len(lines)},
            has_macros=detect_macros_or_scripts(text),
            engine="stdlib_text",
        )
    else:
        doc = _build_doc(
            file_id=file_id,
            filename=filename,
            ext=ext,
            category="unknown",
            status=FileIntelStatus.UNSUPPORTED,
            sections=[],
            metadata={"size_bytes": len(data)},
            error_message=f"File extension '{ext or '(none)'}' is not currently supported by File Intelligence.",
        )

    doc.metadata["sha256"] = sha256
    return doc
