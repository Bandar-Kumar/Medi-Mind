"""WS3 S3 and S4: hostile documents and filenames (PHASE_8_PLAN §9).

Existing coverage that is not repeated here (``tests/test_ingestion_validation.py``): empty, too
large (before and while reading), a renamed PNG, a header after 1024 bytes, header-only and
truncated PDFs, user- and owner-password encryption, the page limit, PDFium messages never exposed.

This file adds active-content PDFs, polyglots, an oversized page (SEC-F1) and hostile filenames.
Every PDF is built in code (no binary fixture) and is fictional.
"""

import re
import uuid
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.errors import DocumentStorageError, DocumentValidationError
from app.ingestion import storage
from app.ingestion.validation import ValidationReason, validate_pdf_bytes
from tests.fixtures import pdfs

MAX_BYTES = 1_000_000
MAX_PAGES = 5
REPO_ROOT = Path(__file__).resolve().parents[2]  # tests/security/<file> -> repository root
PARSING_SOURCE = REPO_ROOT / "app" / "ingestion" / "parsing.py"

_PAGE = (
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
    b" /Resources << /Font << /F1 5 0 R >> >> >>"
)
_CONTENT = pdfs._stream(b"BT /F1 12 Tf 72 760 Td (Synthetic fictional report) Tj ET\n")
_FONT = pdfs._HELVETICA


def _one_page(catalog_extra: bytes = b"", page: bytes = _PAGE, extra: list[bytes] | None = None):
    catalog = b"<< /Type /Catalog /Pages 2 0 R " + catalog_extra + b">>"
    objects = [catalog, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>", page, _CONTENT, _FONT]
    return pdfs._raw_pdf(objects + (extra or []))


def javascript_open_action_pdf() -> bytes:
    """Runs JavaScript on open in a viewer that executes it. MediMind never executes PDF actions."""
    return _one_page(b"/OpenAction 6 0 R ", extra=[b"<< /S /JavaScript /JS (app.alert(1)) >>"])


def launch_action_pdf() -> bytes:
    """A Launch action pointing at an executable."""
    return _one_page(b"/OpenAction 6 0 R ", extra=[b"<< /S /Launch /F (calc.exe) >>"])


def embedded_file_pdf() -> bytes:
    """An attached file. MediMind never extracts or opens attachments."""
    return _one_page(
        b"/Names << /EmbeddedFiles << /Names [(payload.exe) 6 0 R] >> >> ",
        extra=[
            b"<< /Type /Filespec /F (payload.exe) /EF << /F 7 0 R >> >>",
            pdfs._stream(b"MZ fictional payload"),
        ],
    )


def oversized_page_pdf() -> bytes:
    """One page of 14,400 x 14,400 points (PDF's maximum, 200 inches square)."""
    big = _PAGE.replace(b"[0 0 595 842]", b"[0 0 14400 14400]")
    return _one_page(page=big)


def _accepted(data: bytes) -> int:
    return validate_pdf_bytes(data, max_bytes=MAX_BYTES, max_pages=MAX_PAGES).page_count


def _reason(data: bytes) -> str:
    with pytest.raises(DocumentValidationError) as caught:
        validate_pdf_bytes(data, max_bytes=MAX_BYTES, max_pages=MAX_PAGES)
    assert caught.value.__cause__ is None
    return caught.value.reason


@pytest.mark.parametrize(
    "build", [javascript_open_action_pdf, launch_action_pdf, embedded_file_pdf]
)
def test_active_content_is_accepted_only_as_inert_data(build) -> None:
    # Accepted: active content is legal PDF. The defence is that nothing executes it: PDFium is
    # used only to count pages and read text, Docling only converts, and attachments are never
    # read. The static checks below pin the parser configuration that keeps it that way.
    assert _accepted(build()) == 1


def test_docling_is_configured_without_external_plugins_or_remote_services() -> None:
    source = PARSING_SOURCE.read_text(encoding="utf-8")
    assert "allow_external_plugins=False" in source
    assert "enable_remote_services=False" in source
    assert not re.search(r"enable_remote_services\s*=\s*True", source)


@pytest.mark.parametrize(
    "data",
    [
        b"%PDF-1.7\n" + b"PK\x03\x04" + b"\x00" * 64,  # PDF header on a ZIP body
        b"%PDF-1.7\n<html><script>alert(1)</script></html>",  # PDF header on HTML
        b"%PDF-" + b"\xff" * 2048,  # header then noise
    ],
    ids=["zip_polyglot", "html_polyglot", "noise"],
)
def test_polyglots_with_a_pdf_header_are_unreadable(data: bytes) -> None:
    assert _reason(data) == ValidationReason.UNREADABLE


def test_an_oversized_page_is_rejected_before_parsing() -> None:
    # SEC-F1 (fixed): validation step 7 refuses the page before storage or Docling sees it.
    # Boundary, aspect-ratio and invalid-dimension cases: tests/test_page_size_validation.py.
    assert _reason(oversized_page_pdf()) == ValidationReason.PAGE_SIZE_OUT_OF_RANGE


# --- S4: filenames never reach a path ---------------------------------------------------------

HOSTILE_NAMES = [
    "..\\..\\Windows\\System32\\evil.pdf",
    "../../etc/passwd.pdf",
    "C:\\Users\\Public\\x.pdf",
    "\\\\server\\share\\x.pdf",
    "CON.pdf",
    "nul .pdf",
    "report.pdf:hidden_stream",
    "report\u202efdp.exe",
    "\x00null.pdf",
    " . ",
    "a" * 400 + ".pdf",
]


@pytest.mark.parametrize("name", HOSTILE_NAMES)
def test_display_filenames_are_single_safe_components(name: str) -> None:
    shown = storage.safe_display_filename(name)
    assert 1 <= len(shown) <= storage.MAX_FILENAME_CHARS
    assert "/" not in shown and "\\" not in shown
    assert "\x00" not in shown and "\u202e" not in shown
    assert shown.split(".", 1)[0].rstrip(" ").upper() not in storage._WINDOWS_DEVICE_NAMES


def test_storage_paths_never_contain_a_filename(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    patient = uuid.uuid4()
    digest = storage.sha256_hex(pdfs.native_pdf())
    path = storage.original_path(settings, patient, digest)
    assert path.is_relative_to(tmp_path)
    assert digest in path.name and str(patient) in str(path)
    with pytest.raises(DocumentStorageError):  # a non-hex key is refused, never a path
        storage.original_path(settings, patient, "..\\..\\evil")
