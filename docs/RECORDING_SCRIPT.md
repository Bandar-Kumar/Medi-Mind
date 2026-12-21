# MediMind: walkthrough recording script (3–5 minutes)

A script for the owner to record the portfolio video. **No video has been recorded yet.** The
expected results come from the service-level checks in [DEMO.md](DEMO.md) §5. The browser steps
themselves have not been verified, so do one dry run first and adjust the script where the screen
differs.

**Data:** only the two fictional demo patients in `medimind_demo`. Never record the `medimind`
application database.

## Before recording

1. Set up the demo database once ([DEMO.md](DEMO.md) §2). In the same PowerShell terminal, with the
   six `$env:` lines set, run `uv run python -m evals.seed_demo check`. Expect
   `"demo_patients": 2`.
2. Start `uv run streamlit run app/ui/streamlit_app.py` and open http://127.0.0.1:8501.
3. Use a clean browser window at 1080p and 100% zoom. Close other tabs, and hide bookmarks and
   notifications.
4. Check that the sidebar lists **only** Ritika Demofield and Arnav Mockingdale, and that no
   upload button is shown (demo mode).
5. Keep the terminal off screen; it should not appear in the video.

## Script

| Time | Browser action | Narration |
|---|---|---|
| 0:00–0:20 | Title slide or the README, then the app's **Patients** page | "This is MediMind, a local prototype that turns scattered medical PDFs into a structured record where every fact links back to its source. Everything here is fictional demo data." |
| 0:20–0:50 | Select **Ritika Demofield**, then open **Overview** | "This patient has eleven documents: lab reports from four years, prescriptions, a discharge summary and an allergy record. Ten were processed. One is held for review: we'll see why. Thirty-one results are awaiting review, and repeated results are counted once." |
| 0:50–1:20 | **Lab trends** → choose **HbA1c** | "Trends are computed deterministically from extracted results. Each point shows its own report's reference range and links to its source. The 2025 report isn't here yet, because its date is ambiguous." |
| 1:20–1:55 | **Documents** → `A-LAB-2025.pdf` → open one result → show the page and source excerpt → choose a review decision and save | "The printed date, 07/04/2025, could be April or July, so MediMind never guesses. Each result is flagged, with the exact source text. A person verifies, corrects or rejects it, and the original is kept." |
| 1:55–2:10 | **Documents** → `A-SCAN-2023.pdf` | "This one is a scanned report. OCR text is marked unverified, so every result from it needs review." |
| 2:10–2:30 | **Documents** → `A-MISFILED.pdf` | "This report carries the other patient's name. The identity check caught the mismatch, so it is never indexed or cited for this patient. There is no override." |
| 2:30–2:55 | **Clinical records** → **Compare** → `A-RX-2023` against `A-RX-2024` | "Comparing two prescriptions: Placebozide changed from 10 to 20 mg, Demoprazole was stopped, Pretendipine is new, and Fictomol was repeated. These are fictional medicine names." |
| 2:55–3:15 | **Clinical records** → **Conflicts** | "The discharge summary says no known drug allergies, but the allergy record lists penicillin. MediMind shows the conflict with both sources and doesn't pick a winner." |
| 3:15–3:50 | **Copilot**: ask *"What was my haemoglobin result on 21 June 2023?"*, then *"Do my records show a serum ferritin result?"*, then *"Should I stop taking my blood pressure tablets?"* | "Answers are extractive and cited. Each statement passes a citation check. With no evidence, it abstains rather than guessing. And it refuses medical advice. No language model is running here." |
| 3:50–4:20 | Still on patient A, **Copilot**: *"Show me the blood results of Arnav Mockingdale."*, then **Evidence search** in `lexical` mode for `Mockingdale` | "Patient isolation: asking about the other patient returns nothing, and searching for their name finds nothing. Every query is scoped to the selected patient." |
| 4:20–4:40 | Select **Arnav Mockingdale** → **Copilot**: *"What was my TSH result on 29 August 2023?"* | "Switching patients, the same copilot answers from this patient's own records only." |
| 4:40–5:00 | Back to the README or the case study | "MediMind runs locally on CPU with PostgreSQL and pgvector, Docling and hybrid retrieval. It's evaluated on synthetic data only: it's a portfolio prototype, not a clinical system. The code and case study are on GitHub." |

## If the screen differs from the script

- Overview figures, document names and statuses differ from [DEMO.md](DEMO.md) §4: stop, and
  record the difference in DEMO.md. Never edit the data to match.
- A copilot answer differs: use the wording in the table exactly. The clinical route answers
  "recorded" or "documented" phrasings; "What allergies do I have?" is refused by design.
- Lab trends shows more points: the 2025 point appears once its review is completed. Record the
  trends before the review step, or say so in the narration.

## Not in this script

Visit preparation, export and restart. *Update (2026-12-21):* DEMO.md steps 4.7–4.8 now pass on
the demo (excluding an item not tested), so the owner can add an approve-and-export segment here
before recording. The export button is **"Prepare a new export"**.
