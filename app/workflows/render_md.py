"""Markdown export ``export-md-1``: header, body and their hashes (D8, D26, D28, D29).

Two kinds of text, never confused:
- the ORIGINAL excerpt (exact stored slice) is used only by ``validate`` and the fingerprint;
- the RENDERED excerpt is an escaped copy made here, at the last step, and is never validated.

Every value that comes from a document (names, units, excerpts, file names) is placed inside a
code span or a fenced code block whose fence is longer than any backtick run in the value, so it
cannot become a link, an image, HTML or formatting (CommonMark: nothing inside code is parsed).
Control characters are removed and line breaks flattened; fixed template text is trusted.

- ``body_hash``    = SHA-256("medimind/export-body/1\\n" + body bytes): the summary without header.
- ``content_hash`` = SHA-256(complete export bytes): header + body. The header carries the export
  id and ``verified_at``, so every export has its own ``content_hash`` even when bodies are equal.
"""

import datetime as dt
import hashlib
import re
import uuid
from typing import Final

from app.workflows.contracts import Draft, Label
from app.workflows.evidence import EvidenceSnapshot
from app.workflows.templates import SECTION_TITLES, render_line

BODY_PREFIX: Final = b"medimind/export-body/1\n"
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")


def clean(value: str) -> str:
    return _CONTROL.sub("", value)


def _longest_backticks(value: str) -> int:
    runs = re.findall(r"`+", value)
    return max((len(r) for r in runs), default=0)


def code_span(value: str) -> str:
    text = " ".join(clean(value).split())
    if not text:
        return "` `"
    fence = "`" * (_longest_backticks(text) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def fenced(value: str) -> str:
    text = clean(value).replace("\r\n", "\n").replace("\r", "\n")
    fence = "`" * max(3, _longest_backticks(text) + 1)
    return f"{fence}text\n{text}\n{fence}"


def render_body(draft: Draft, snapshot: EvidenceSnapshot) -> str:
    names = snapshot.names()
    out: list[str] = ["# Appointment preparation summary", ""]
    out.append(
        "Information management only: this summary lists what your documents say. It does not "
        "diagnose, recommend treatment or say which medicines are being taken now."
    )
    out.append("")
    for section in draft.sections:
        out.append(f"## {SECTION_TITLES[section.key.value]}")
        out.append("")
        if not section.lines:
            out.append("- Nothing to show for this period.")
            out.append("")
            continue
        sources: list[tuple[int, str, int, str]] = []
        for line in section.lines:
            refs = []
            for citation in line.citations:
                fact = snapshot.fact(citation.fact_id)
                excerpt = fact.excerpt if fact else ""
                sources.append(
                    (len(sources) + 1, citation.document_id, citation.page_number, excerpt)
                )
                refs.append(f"[S{len(sources)}]")
            label = "" if line.label == Label.DOCUMENTED else f" ({line.label.value})"
            sentence = render_line(line, names, wrap=code_span)
            out.append(f"- {sentence}{label} {' '.join(refs)}".rstrip())
        out.append("")
        for number, document_id, page, excerpt in sources:
            out.append(f"S{number}. {code_span(names.get(document_id, 'document'))}, page {page}:")
            out.append("")
            out.append(fenced(excerpt))
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def render_header(export_id: uuid.UUID, verified_at: dt.datetime, format_version: str) -> str:
    stamp = verified_at.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    return (
        "# Approved summary (snapshot)\n\n"
        f"- Export ref: {str(export_id)[:8]} (full id {export_id})\n"
        f"- Snapshot of your records as verified on {stamp}. Records added or changed after this "
        "time are not included.\n"
        f"- Format: {format_version}\n\n"
        "---\n\n"
    )


def export_bytes(header: str, body: str) -> bytes:
    return (header + body).encode("utf-8")


def body_hash(body: str) -> str:
    return hashlib.sha256(BODY_PREFIX + body.encode("utf-8")).hexdigest()


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
