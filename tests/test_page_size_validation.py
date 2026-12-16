"""SEC-F1 regression tests: page-size limits in ``app/ingestion/validation.py`` (step 7).

Limits: each side between ``MIN_PAGE_SIDE_PT`` (2 in) and ``MAX_PAGE_SIDE_PT`` (594 mm), and the
area at most twice A4. Real PDFs are built in code with reportlab (fictional, no content of
interest). Sizes PDFium cannot produce from a real file (NaN, infinity, a failed measurement) are
injected by replacing ``PdfDocument.get_page_size`` for the duration of one test.
"""

import io
import math

import pypdfium2
import pytest
from reportlab.lib.pagesizes import A2, A3, A4, LETTER, landscape
from reportlab.pdfgen import canvas

from app.core.errors import DocumentValidationError
from app.ingestion.validation import (
    MAX_PAGE_AREA_PT2,
    MAX_PAGE_SIDE_PT,
    MIN_PAGE_SIDE_PT,
    ValidationReason,
    page_size_problem,
    validate_pdf_bytes,
)
from tests.fixtures import pdfs

MAX_BYTES = 1_000_000
MAX_PAGES = 5
INVALID = ValidationReason.INVALID_PAGE_SIZE
OUT_OF_RANGE = ValidationReason.PAGE_SIZE_OUT_OF_RANGE


def _pdf(*sizes: tuple[float, float]) -> bytes:
    """One page per (width, height) in points, each with a line of fictional text."""
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=sizes[0], invariant=1)
    for width, height in sizes:
        pdf.setPageSize((width, height))
        pdf.drawString(10, 10, "Synthetic fictional page")
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _validate(data: bytes):  # noqa: ANN202
    return validate_pdf_bytes(data, max_bytes=MAX_BYTES, max_pages=MAX_PAGES)


def _rejected(data: bytes, reason: ValidationReason) -> DocumentValidationError:
    with pytest.raises(DocumentValidationError) as caught:
        _validate(data)
    assert caught.value.reason == reason
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    return caught.value


# --- the pure rule -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("width", "height", "expected"),
    [
        (*A4, None),
        (*landscape(A4), None),
        (*LETTER, None),
        (*A3, None),  # exactly twice A4
        (*landscape(A3), None),
        (595.0, MAX_PAGE_SIDE_PT, None),  # A4 width, longest allowed side, area under the cap
        (MIN_PAGE_SIDE_PT, 1000.0, None),  # narrowest allowed side
        (*A2, OUT_OF_RANGE),  # four times A4
        (1190.0, 1191.0, OUT_OF_RANGE),  # both sides allowed, area nearly three times A4
        (14400.0, 14400.0, OUT_OF_RANGE),  # PDF's maximum page size
        (MAX_PAGE_SIDE_PT + 1, 300.0, OUT_OF_RANGE),  # too long, even with a small area
        (MIN_PAGE_SIDE_PT - 1, 800.0, OUT_OF_RANGE),  # too narrow
        (10.0, 1600.0, OUT_OF_RANGE),  # a 160 : 1 strip
        (1600.0, 10.0, OUT_OF_RANGE),  # the same strip, landscape
        (0.0, 842.0, INVALID),
        (595.0, 0.0, INVALID),
        (-595.0, 842.0, INVALID),
        (595.0, -842.0, INVALID),
        (math.nan, 842.0, INVALID),
        (595.0, math.inf, INVALID),
        (-math.inf, 842.0, INVALID),
        ("595", 842.0, INVALID),
        (True, 842.0, INVALID),
    ],
)
def test_page_size_rule(width, height, expected) -> None:
    assert page_size_problem(width, height) == expected


def test_the_limits_are_twice_a4_and_bound_the_aspect_ratio() -> None:
    a4_area = A4[0] * A4[1]
    assert 2 * a4_area <= MAX_PAGE_AREA_PT2 <= 2 * a4_area + 1.0
    assert MAX_PAGE_SIDE_PT / MIN_PAGE_SIDE_PT < 12  # the widest accepted aspect ratio


# --- real PDFs through validate_pdf_bytes --------------------------------------------------------


@pytest.mark.parametrize("size", [A4, landscape(A4), LETTER, A3, landscape(A3)])
def test_ordinary_page_sizes_are_accepted(size) -> None:
    assert _validate(_pdf(size)).page_count == 1


def test_existing_fixture_pdfs_are_still_accepted() -> None:
    assert _validate(pdfs.native_pdf(3)).page_count == 3


@pytest.mark.parametrize("size", [(14400.0, 14400.0), A2, (1190.0, 1191.0)])
def test_an_oversized_page_is_rejected(size) -> None:
    error = _rejected(_pdf(size), OUT_OF_RANGE)
    assert "Page 1" in str(error) and "twice the area of A4" in str(error)


@pytest.mark.parametrize(
    "size", [(100.0, 1500.0), (1500.0, 100.0), (300.0, 1800.0), (MAX_PAGE_SIDE_PT + 20, 200.0)]
)
def test_an_extreme_aspect_ratio_is_rejected(size) -> None:
    _rejected(_pdf(size), OUT_OF_RANGE)


def test_one_bad_page_among_good_ones_is_reported_by_number() -> None:
    error = _rejected(_pdf(A4, A4, (14400.0, 14400.0), A4), OUT_OF_RANGE)
    assert "Page 3" in str(error)


def test_the_page_limit_is_checked_before_any_page_is_measured(monkeypatch) -> None:
    measured = []
    original = pypdfium2.PdfDocument.get_page_size
    monkeypatch.setattr(
        pypdfium2.PdfDocument,
        "get_page_size",
        lambda self, index: measured.append(index) or original(self, index),
    )
    _rejected(_pdf(*[A4] * (MAX_PAGES + 1)), ValidationReason.TOO_MANY_PAGES)
    assert measured == []


@pytest.mark.parametrize(
    "reported",
    [(0.0, 0.0), (0.0, 842.0), (-595.0, 842.0), (math.nan, 842.0), (595.0, math.inf)],
)
def test_invalid_dimensions_reported_by_pdfium_are_rejected(monkeypatch, reported) -> None:
    monkeypatch.setattr(pypdfium2.PdfDocument, "get_page_size", lambda self, index: reported)
    error = _rejected(_pdf(A4), INVALID)
    assert "nan" not in str(error).lower() and "inf" not in str(error).lower()


def test_a_page_pdfium_cannot_measure_is_rejected_without_its_message(monkeypatch) -> None:
    def fail(self, index):  # noqa: ANN001, ANN202
        raise pypdfium2.PdfiumError("SENTINEL-pdfium-detail")

    monkeypatch.setattr(pypdfium2.PdfDocument, "get_page_size", fail)
    error = _rejected(_pdf(A4), INVALID)
    assert "SENTINEL" not in str(error)


def test_validation_never_changes_the_source_bytes() -> None:
    data = _pdf(A4, A3)
    assert _validate(data).data == data
