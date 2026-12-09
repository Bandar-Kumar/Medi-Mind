"""Record overview page (Phase 7, workflow A): read-only, nothing saved, nothing to approve.
Lines and excerpts are untrusted text and are shown with ``st.text`` only."""

from typing import Any

import streamlit as st

from app.services import record_overview
from app.ui.safe_text import clean
from app.ui.workflow_views import SAFETY_NOTE, _attempt


def record_overview_page(patient: Any) -> None:
    st.header("Record overview")
    st.caption(SAFETY_NOTE)
    result = _attempt(lambda: record_overview.overview(patient.id))
    if result is None:
        return
    if result.issues:
        st.warning("A citation could not be checked, so the overview is withheld.")
        return
    current = None
    for line in result.lines:
        if line.section != current:
            current = line.section
            st.markdown(f"**{current}**")  # fixed section title (trusted)
        suffix = "" if line.label == "documented" else f" ({line.label})"
        st.text(f"• {line.text}{suffix}")
        if line.sources:
            with st.expander("Sources"):
                for source in line.sources:
                    st.text(f"{clean(source.document_name)}, page {source.page_number}")
                    st.text(source.excerpt)
