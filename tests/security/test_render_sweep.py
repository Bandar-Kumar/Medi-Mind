"""WS3 S6: untrusted strings never render as Markdown or HTML (PHASE_8_PLAN §9, ADR-045).

Three layers:
1. the helpers (``clean``, ``escape_label``) against a hostile corpus;
2. a regression test for finding SEC-F2 (the Copilot "Not found" line quoted the user's
   unrecognised words through Markdown ``st.caption``; it now uses ``st.text``);
3. the static ban on raw HTML rendering lives in ``test_static_security_rules.py``.

Page-by-page AppTest coverage of the Phase 7 pages with the 7.14a corpus already exists in
``tests/test_workflow_ui.py``; it is not repeated here.
"""

import string

import pytest

from app.answering.model import CopilotStatus
from app.ui.safe_text import clean, escape_label
from tests.test_copilot_ui import CLAIM, SOURCE, _ask, answer, ask  # noqa: F401 (fixture)
from tests.test_ui import _texts, backend  # noqa: F401 (fixture used by ask)

HOSTILE = [
    "<img src=x onerror=alert(1)>",
    "<script>alert(1)</script>",
    "[click me](javascript:alert(1))",
    "![tracker](http://203.0.113.9/pixel.png)",
    ":red[ALERT] :material/warning: :smile:",
    "$\\frac{1}{0}$",
    "# Heading\n## injected",
    "**bold** _it_ `code` ~~strike~~",
    "line1\r\nline2 line3",
    "evil‮fdp.exe",
    "zero​width⁦isolate⁩",
    "| a | b |\n|---|---|",
    "> quoted\n- list",
    "&lt;b&gt;entity&lt;/b&gt;",
]


@pytest.mark.parametrize("value", HOSTILE)
def test_clean_returns_one_line_without_control_or_bidi_characters(value: str) -> None:
    shown = clean(value)
    assert "\n" not in shown and "\r" not in shown
    assert not any(ch in shown for ch in "‮​⁦⁩ ")


@pytest.mark.parametrize("value", HOSTILE)
def test_escape_label_escapes_every_punctuation_character(value: str) -> None:
    shown = escape_label(value)
    for index, ch in enumerate(shown):
        if ch in string.punctuation and ch != "\\":
            assert index > 0 and shown[index - 1] == "\\", (value, shown)


def test_the_copilot_missing_line_is_plain_text_not_markdown(ask) -> None:  # noqa: F811
    hostile = "Not recognised as a test name: ![x](http://203.0.113.9/p.png), <b>x</b>."
    ask["answer"] = answer(
        CopilotStatus.PARTIAL, claims=(CLAIM,), sources=(SOURCE,), cited=("F1",),
        missing=(hostile,),
    )  # fmt: skip
    at = _ask()
    assert not at.exception
    assert f"Not found: {hostile}" in [str(e.value) for e in at.text]
    assert all(hostile not in str(e.value) for e in at.caption)
    assert all(hostile not in str(e.value) for e in at.markdown)
    assert f"Not found: {hostile}" in _texts(at)
