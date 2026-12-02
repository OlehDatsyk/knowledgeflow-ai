"""Upload validation and text extraction.

Uploaded files are *never* executed. Validation checks the extension allow-list, the real file
signature (to defeat MIME spoofing), ZIP-container safety (entry count, uncompressed size and
compression ratio, to defeat zip bombs) and rejects macro-enabled Office files. Extraction enforces
page, row and character limits so a hostile document cannot exhaust worker memory.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass

from app.config import get_settings

EXTENSIONS = {
    ".pdf": "pdf",
    ".docx": "docx",
    ".txt": "txt",
    ".text": "txt",
    ".md": "md",
    ".markdown": "md",
    ".csv": "csv",
    ".xlsx": "xlsx",
}

MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/markdown",
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

TEXT_TYPES = {"txt", "md", "csv"}

# Signatures of binary formats that must never be accepted as "text".
_BINARY_SIGNATURES = (
    b"%PDF-",
    b"PK\x03\x04",
    b"MZ",
    b"\x7fELF",
    b"\xd0\xcf\x11\xe0",
    b"\x89PNG",
    b"\xff\xd8\xff",
    b"GIF8",
)

ROWS_PER_SECTION = 40
TEXT_SECTION_CHARS = 6000


class FileValidationError(Exception):
    pass


class ExtractionError(Exception):
    pass


@dataclass
class Section:
    page_number: int  # 1-based page (PDF) or section ordinal (other formats)
    title: str
    text: str


@dataclass
class Extracted:
    sections: list[Section]
    page_label: str  # "page" or "section"

    @property
    def char_count(self) -> int:
        return sum(len(s.text) for s in self.sections)


# --------------------------------------------------------------------------- validation


def sanitize_filename(filename: str) -> str:
    name = filename.replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '<>:"|?*').strip(" .")
    return (name or "document")[:200]


def detect_file_type(filename: str, data: bytes) -> str:
    """Return the canonical file type or raise FileValidationError."""
    settings = get_settings()
    name = sanitize_filename(filename).lower()
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    file_type = EXTENSIONS.get(ext)
    if not file_type:
        allowed = ", ".join(sorted(EXTENSIONS))
        raise FileValidationError(f"Unsupported file type {ext or '(none)'}. Allowed: {allowed}")
    if not data:
        raise FileValidationError("The file is empty.")
    if len(data) > settings.max_upload_bytes:
        raise FileValidationError(f"The file exceeds the {settings.max_upload_mb} MB upload limit.")

    if file_type == "pdf":
        if not data.lstrip()[:5] == b"%PDF-":
            raise FileValidationError("The file does not look like a valid PDF (signature mismatch).")
    elif file_type in ("docx", "xlsx"):
        if data[:4] != b"PK\x03\x04":
            raise FileValidationError(
                f"The file does not look like a valid .{file_type} (signature mismatch)."
            )
        _check_office_zip(data, file_type)
    else:
        _check_text(data)
    return file_type


def _check_office_zip(data: bytes, file_type: str) -> None:
    settings = get_settings()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > settings.max_zip_entries:
                raise FileValidationError("The document contains too many internal parts.")
            total = 0
            names = set()
            for info in infos:
                names.add(info.filename)
                total += info.file_size
                if (
                    info.file_size > 10 * 1024 * 1024
                    and info.compress_size
                    and (info.file_size / info.compress_size > 150)
                ):
                    raise FileValidationError("The document has a suspicious compression ratio (zip bomb?).")
            if total > settings.max_zip_uncompressed_mb * 1024 * 1024:
                raise FileValidationError("The document expands to more data than allowed.")
    except zipfile.BadZipFile as exc:
        raise FileValidationError("The file is not a valid Office document (corrupt archive).") from exc
    if "[Content_Types].xml" not in names:
        raise FileValidationError("The file is not a valid Office Open XML document.")
    required = "word/document.xml" if file_type == "docx" else "xl/workbook.xml"
    if required not in names:
        raise FileValidationError(f"The file is not a valid .{file_type} document.")
    if any(n.lower().endswith("vbaproject.bin") for n in names):
        raise FileValidationError("Macro-enabled documents are not accepted.")


def _check_text(data: bytes) -> None:
    head = data[:8192]
    if any(head.startswith(sig) for sig in _BINARY_SIGNATURES):
        raise FileValidationError("The file content is binary, not text (extension/content mismatch).")
    if b"\x00" in head and not (head.startswith(b"\xff\xfe") or head.startswith(b"\xfe\xff")):
        raise FileValidationError("The file content is binary, not text.")


def decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


# --------------------------------------------------------------------------- normalisation

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏  ﻿]")
_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_SPACES = re.compile(r"[ \t ]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    text = _SPACES.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    text = _BLANK_LINES.sub("\n\n", text)
    return text.strip()


# --------------------------------------------------------------------------- extraction


def extract(file_type: str, data: bytes) -> Extracted:
    extractor = {
        "pdf": _extract_pdf,
        "docx": _extract_docx,
        "txt": _extract_txt,
        "md": _extract_markdown,
        "csv": _extract_csv,
        "xlsx": _extract_xlsx,
    }.get(file_type)
    if extractor is None:
        raise ExtractionError(f"No extractor for {file_type}")
    result = extractor(data)
    sections = [s for s in result.sections if s.text.strip()]
    if not sections:
        hint = " (scanned PDFs need OCR, which is not supported)" if file_type == "pdf" else ""
        raise ExtractionError(f"No extractable text was found in the document{hint}.")
    if sum(len(s.text) for s in sections) > get_settings().max_extracted_chars:
        raise ExtractionError("The document contains more text than the configured extraction limit.")
    return Extracted(sections=sections, page_label=result.page_label)


def _guard_chars(total: int) -> None:
    if total > get_settings().max_extracted_chars:
        raise ExtractionError("The document contains more text than the configured extraction limit.")


def _extract_pdf(data: bytes) -> Extracted:
    import pdfplumber
    from pdfminer.pdfdocument import PDFPasswordIncorrect
    from pdfplumber.utils.exceptions import PdfminerException

    settings = get_settings()
    sections: list[Section] = []
    total = 0
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > settings.max_pdf_pages:
                raise ExtractionError(f"The PDF has more than {settings.max_pdf_pages} pages.")
            for index, page in enumerate(pdf.pages, start=1):
                raw = page.extract_text() or ""
                page.close()
                text = normalize_text(raw)
                total += len(text)
                _guard_chars(total)
                sections.append(Section(page_number=index, title=f"Page {index}", text=text))
    except ExtractionError:
        raise
    except (PDFPasswordIncorrect, PdfminerException) as exc:
        cause = exc.args[0] if exc.args else exc
        if isinstance(cause, PDFPasswordIncorrect) or "password" in str(exc).lower():
            raise ExtractionError("Password-protected PDFs are not supported.") from exc
        raise ExtractionError("The PDF could not be parsed (it may be corrupt or malformed).") from exc
    except Exception as exc:
        raise ExtractionError("The PDF could not be parsed (it may be corrupt or malformed).") from exc
    return Extracted(sections=sections, page_label="page")


def _extract_docx(data: bytes) -> Extracted:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError("The Word document could not be parsed.") from exc

    sections: list[Section] = []
    title = "Introduction"
    buffer: list[str] = []
    has_body = [False]
    total = 0

    def flush() -> None:
        if not has_body[0]:
            return  # heading-only: carry the heading(s) into the next section as context
        text = normalize_text("\n".join(buffer))
        if text:
            sections.append(Section(page_number=len(sections) + 1, title=title[:300], text=text))
        buffer.clear()
        has_body[0] = False

    for block in document.iter_inner_content():
        if isinstance(block, Paragraph):
            style = (block.style.name or "").lower() if block.style is not None else ""
            content = block.text.strip()
            if style.startswith("heading") or style == "title":
                if content:
                    flush()
                    title = content
                    buffer.append(content)
                continue
            if content:
                buffer.append(content)
                has_body[0] = True
                total += len(content)
        elif isinstance(block, Table):
            for row in block.rows:
                cells = [c.text.strip() for c in row.cells]
                line = " | ".join(c for c in cells if c)
                if line:
                    buffer.append(line)
                    has_body[0] = True
                    total += len(line)
        _guard_chars(total)
    if not sections and buffer:
        has_body[0] = True  # a document made only of headings still has text worth indexing
    flush()
    return Extracted(sections=sections, page_label="section")


def _split_plain(text: str, base_title: str) -> list[Section]:
    paragraphs = text.split("\n\n")
    sections: list[Section] = []
    current: list[str] = []
    size = 0
    for para in paragraphs:
        if size + len(para) > TEXT_SECTION_CHARS and current:
            sections.append(
                Section(len(sections) + 1, f"{base_title} {len(sections) + 1}", "\n\n".join(current))
            )
            current, size = [], 0
        current.append(para)
        size += len(para) + 2
    if current:
        sections.append(Section(len(sections) + 1, f"{base_title} {len(sections) + 1}", "\n\n".join(current)))
    return sections


def _extract_txt(data: bytes) -> Extracted:
    text = normalize_text(decode_text(data))
    _guard_chars(len(text))
    return Extracted(sections=_split_plain(text, "Part"), page_label="section")


_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


def _extract_markdown(data: bytes) -> Extracted:
    text = normalize_text(decode_text(data))
    _guard_chars(len(text))
    sections: list[Section] = []
    title = "Introduction"
    buffer: list[str] = []
    in_code = False

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body and all(_MD_HEADING.match(line) or not line.strip() for line in buffer):
            return  # heading-only section: keep the heading as context for the next section
        if body:
            for part in (
                _split_plain(body, title) if len(body) > TEXT_SECTION_CHARS else [Section(0, title, body)]
            ):
                sections.append(Section(len(sections) + 1, part.title[:300], part.text))
        buffer.clear()

    for line in text.split("\n"):
        if line.startswith("```"):
            in_code = not in_code
        match = None if in_code else _MD_HEADING.match(line)
        if match:
            heading_only = all(_MD_HEADING.match(b) or not b.strip() for b in buffer)
            flush()
            if not heading_only:
                buffer.clear()
            title = match.group(2).strip()
        buffer.append(line)
    flush()
    return Extracted(sections=sections, page_label="section")


def _rows_to_sections(rows: list[tuple[int, list[str]]], header: list[str], label: str) -> list[Section]:
    """``rows`` holds (1-based source row number, cells) so section labels cite real row numbers."""
    sections: list[Section] = []
    for start in range(0, len(rows), ROWS_PER_SECTION):
        block = rows[start : start + ROWS_PER_SECTION]
        lines = []
        for _row_number, row in block:
            pairs = []
            for i, value in enumerate(row):
                value = str(value).strip()
                if not value:
                    continue
                col = header[i] if i < len(header) and header[i] else f"Column {i + 1}"
                pairs.append(f"{col}: {value}")
            if pairs:
                lines.append("; ".join(pairs))
        if lines:
            row_from, row_to = block[0][0], block[-1][0]
            sections.append(Section(0, f"{label} rows {row_from}-{row_to}", normalize_text("\n".join(lines))))
    return sections


def _extract_csv(data: bytes) -> Extracted:
    settings = get_settings()
    text = decode_text(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    rows: list[list[str]] = []
    try:
        for row in reader:
            rows.append(row)
            if len(rows) > settings.max_spreadsheet_rows + 1:
                raise ExtractionError(f"The CSV has more than {settings.max_spreadsheet_rows} rows.")
    except csv.Error as exc:
        raise ExtractionError("The CSV file could not be parsed.") from exc
    if not rows:
        return Extracted(sections=[], page_label="section")
    header = rows[0]
    body = [(number, row) for number, row in enumerate(rows[1:], start=2)]
    sections = _rows_to_sections(body, header, "Table")
    if not body:
        sections = [Section(1, "Header", ", ".join(header))]
    for i, s in enumerate(sections, start=1):
        s.page_number = i
    return Extracted(sections=sections, page_label="section")


def _extract_xlsx(data: bytes) -> Extracted:
    import openpyxl

    settings = get_settings()
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ExtractionError("The spreadsheet could not be parsed.") from exc
    sections: list[Section] = []
    total_rows = 0
    try:
        for ws in wb.worksheets:
            rows: list[tuple[int, list[str]]] = []
            header: list[str] | None = None
            for row_number, values in enumerate(ws.iter_rows(values_only=True), start=1):
                cells = ["" if v is None else str(v) for v in values]
                if not any(c.strip() for c in cells):
                    continue
                if header is None:
                    header = cells
                    continue
                rows.append((row_number, cells))
                total_rows += 1
                if total_rows > settings.max_spreadsheet_rows:
                    raise ExtractionError(f"The workbook has more than {settings.max_spreadsheet_rows} rows.")
            if header is not None:
                if rows:
                    sections.extend(_rows_to_sections(rows, header, ws.title))
                else:
                    sections.append(Section(0, ws.title, ", ".join(c for c in header if c)))
    finally:
        wb.close()
    for i, s in enumerate(sections, start=1):
        s.page_number = i
    return Extracted(sections=sections, page_label="section")
