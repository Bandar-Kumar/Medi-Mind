"""Safe display of untrusted strings in Streamlit (Phase 7 Task 7.14a; ADR-045).

Untrusted: patient display names, document file names, excerpts, printed values, anything stored
from a document or typed by a user. Rules:
- standalone untrusted text goes to ``st.text`` (never Markdown);
- where Streamlit needs a Markdown string (``st.markdown``/``st.caption``/``st.write`` with fixed
  text around a value, widget and expander labels, radio options), the value goes through
  ``escape_label``: every ASCII punctuation character is backslash-escaped (CommonMark allows this
  for all of them), which also neutralises Streamlit's own directives (``:red[...]``,
  ``:material/...:``, emoji shortcodes, ``$...$`` maths), links, images and raw HTML. Line breaks
  become spaces and control/bidi characters are removed.
Stored data is never changed; only the displayed copy is escaped.
(Per the Streamlit 1.67 docstrings, ``st.selectbox`` option labels are not Markdown, while widget
labels and ``st.radio`` options are.)
"""

import re
import string

_CONTROL = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]")
_PUNCTUATION = frozenset(string.punctuation)


def clean(value: object) -> str:
    """One line of text: control and bidi characters removed, whitespace collapsed."""
    return " ".join(_CONTROL.sub(" ", str(value)).split())


def escape_label(value: object) -> str:
    """A Markdown-inert copy of an untrusted value for Markdown-rendering Streamlit strings."""
    return "".join(f"\\{c}" if c in _PUNCTUATION else c for c in clean(value))
