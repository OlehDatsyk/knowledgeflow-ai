from __future__ import annotations

import pytest

from app.services.chunking import chunk_sections, validate_chunking
from app.services.extraction import (
    ExtractionError,
    FileValidationError,
    Section,
    detect_file_type,
    extract,
    normalize_text,
    sanitize_filename,
)
from tests.docs import HANDBOOK, make_docx, make_macro_docx, make_pdf, make_xlsx, make_zip_bomb_docx

# --------------------------------------------------------------------------- validation


def test_rejects_unsupported_and_spoofed_files() -> None:
    with pytest.raises(FileValidationError, match="Unsupported"):
        detect_file_type("malware.exe", b"MZ\x90\x00")
    with pytest.raises(FileValidationError, match="Unsupported"):
        detect_file_type("page.html", b"<script>alert(1)</script>")
    with pytest.raises(FileValidationError, match="signature"):
        detect_file_type("report.pdf", b"This is not a PDF")
    with pytest.raises(FileValidationError, match="binary"):
        detect_file_type("notes.txt", b"MZ\x90\x00\x03\x00binary")  # exe renamed to .txt
    with pytest.raises(FileValidationError, match="binary"):
        detect_file_type("notes.txt", make_pdf(["hello"]))  # PDF renamed to .txt
    with pytest.raises(FileValidationError, match="signature"):
        detect_file_type("sheet.xlsx", b"col1,col2\n1,2")
    with pytest.raises(FileValidationError, match="not a valid .xlsx"):
        detect_file_type("sheet.xlsx", make_docx([("A", ["b"])]))  # docx renamed to xlsx
    with pytest.raises(FileValidationError, match="empty"):
        detect_file_type("empty.txt", b"")


def test_rejects_zip_bombs_and_macros() -> None:
    with pytest.raises(FileValidationError, match="compression ratio|expands"):
        detect_file_type("bomb.docx", make_zip_bomb_docx())
    with pytest.raises(FileValidationError, match="Macro"):
        detect_file_type("macro.docx", make_macro_docx())


def test_rejects_oversized(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "max_upload_mb", 1)
    with pytest.raises(FileValidationError, match="1 MB"):
        detect_file_type("big.txt", b"a" * (1024 * 1024 + 1))


def test_sanitize_filename_blocks_traversal() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..\\..\\windows\\win.ini") == "win.ini"
    assert sanitize_filename('a<b>:"c|?*.txt') == "abc.txt"
    assert sanitize_filename("...") == "document"


# --------------------------------------------------------------------------- extraction


def test_pdf_extraction_keeps_page_numbers() -> None:
    data = make_pdf(
        ["Alpha page talks about apples.", "Beta page talks about bananas.", "Gamma page cherries."]
    )
    assert detect_file_type("fruit.pdf", data) == "pdf"
    result = extract("pdf", data)
    assert [s.page_number for s in result.sections] == [1, 2, 3]
    assert "bananas" in result.sections[1].text
    assert result.page_label == "page"


def test_corrupt_pdf_fails_cleanly() -> None:
    with pytest.raises(ExtractionError):
        extract("pdf", b"%PDF-1.7\n garbage garbage")


def test_docx_sections_and_tables() -> None:
    data = make_docx([("Pricing", ["Our plans are simple."]), ("Support", ["Support is available 24/7."])])
    result = extract("docx", data)
    titles = [s.title for s in result.sections]
    assert "Pricing" in titles and "Support" in titles
    assert any("Starter | 12 EUR" in s.text for s in result.sections)


def test_markdown_sections_by_heading() -> None:
    result = extract("md", HANDBOOK.encode())
    titles = [s.title for s in result.sections]
    # The heading-only "# Employee Handbook" section is merged into the next one as context.
    assert titles == ["Vacation policy", "Remote work", "Expense reimbursement"]
    assert result.sections[0].text.startswith("# Employee Handbook\n\n## Vacation policy")


def test_csv_and_xlsx_rows_are_labelled() -> None:
    csv_result = extract("csv", b"sku,name,stock\nA1,Widget,5\nB2,Gadget,0\n")
    assert "sku: A1; name: Widget; stock: 5" in csv_result.sections[0].text
    assert csv_result.sections[0].title == "Table rows 2-3"
    xlsx = make_xlsx([["sku", "name"], ["A1", "Widget"], [None, None], ["C3", "Doohickey"]])
    x_result = extract("xlsx", xlsx)
    assert x_result.sections[0].title == "Inventory rows 2-4"  # real row numbers, blank row skipped
    assert "name: Doohickey" in x_result.sections[0].text


def test_text_without_content_fails() -> None:
    with pytest.raises(ExtractionError, match="No extractable text"):
        extract("txt", b"   \n\n  ")


def test_normalize_text() -> None:
    raw = "Hel\x00lo\r\nwor-\nld\t\t  spaced\n\n\n\nend​"
    assert normalize_text(raw) == "Hello\nworld spaced\n\nend"


# --------------------------------------------------------------------------- chunking


def _sections() -> list[Section]:
    para = " ".join(f"Sentence number {i} explains a detail of the policy." for i in range(40))
    para2 = " ".join(f"Clause {i} describes an exception to the rule." for i in range(40))
    return [Section(1, "Page 1", para + "\n\n" + para2), Section(2, "Page 2", "Short second page text.")]


def test_chunks_respect_size_offsets_and_pages() -> None:
    sections = _sections()
    chunks = chunk_sections(sections, chunk_size=500, chunk_overlap=100)
    assert all(len(c.text) <= 500 for c in chunks)
    for c in chunks:
        source = sections[c.page_number - 1].text
        assert source[c.char_start : c.char_end] == c.text  # offsets are exact
    assert chunks[-1].page_number == 2 and chunks[-1].text == "Short second page text."
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_chunk_overlap_and_boundaries() -> None:
    chunks = [c for c in chunk_sections(_sections(), 500, 100) if c.page_number == 1]
    for a, b in zip(chunks, chunks[1:], strict=False):
        assert b.char_start < a.char_end  # overlap exists
        assert a.text.rstrip().endswith(".")  # sentence boundary, not mid-word


def test_duplicate_chunks_are_removed() -> None:
    footer = "Confidential - Example Corp"
    sections = [Section(i, f"Page {i}", f"Unique content for page {i}.\n\n{footer}") for i in range(1, 4)]
    chunks = chunk_sections(sections, chunk_size=200, chunk_overlap=0)
    assert sum(1 for c in chunks if c.text == footer) <= 1


def test_chunking_validation() -> None:
    with pytest.raises(ValueError):
        validate_chunking(100, 0)
    with pytest.raises(ValueError):
        validate_chunking(1000, 600)
    validate_chunking(1000, 200)


def test_very_long_word_runs_are_split() -> None:
    text = "".join(str(i) for i in range(1100))  # 3290 characters without any whitespace
    chunks = chunk_sections([Section(1, "P", text)], chunk_size=1000, chunk_overlap=0)
    assert len(chunks) == 4 and all(len(c.text) <= 1000 for c in chunks)
    assert "".join(c.text for c in chunks) == text
