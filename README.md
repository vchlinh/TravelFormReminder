# AIT Travel Form Assistant

A personal Streamlit app that turns booking emails into an editable AIT Weekend
Travel Form. It uses Google Gemini for extraction and can read booking emails
through Gmail's read-only API.

## Run locally

Use Python 3.11 or later.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Set `GEMINI_API_KEY` in the ignored `.env` file before extracting emails. The
default model is `gemini-3.5-flash-lite`. Set `GEMINI_MODEL` to use another model.

1. Choose a date in the sidebar. The form covers Friday through Sunday of that week.
2. Click **Find weekend travel**, or open **Sample emails and uploads** to
   try the bundled samples or upload a saved email.
3. Review the booking cards and their **Original email** sections. Deselect any
   bookings that do not belong in the draft. Check cancellation and change notices
   against the original confirmation.
4. Edit the form, then choose **Download answers** or turn on **Show copyable
   answers**. The app can suggest a companion from a personal sender's name.
   The weekend-plan answer stays blank when nothing can be prefilled.

A text upload should be UTF-8 with an `Email ID` or `Message-ID` header and a
blank line before the body. `Subject`, `From`, and an ISO 8601 `Received` header
are optional. The app keeps the draft in the browser session's server memory.
Restarting Streamlit or opening a new session starts a new draft.

### Connect Gmail

1. [Enable the Gmail API and create a Desktop OAuth client](https://developers.google.com/workspace/gmail/api/quickstart/python)
   in Google Cloud. If your consent screen is in Testing, add your account as
   a test user. Use the `https://www.googleapis.com/auth/gmail.readonly` scope.
2. Save the client as `credentials.json` in the project root and run Streamlit on
   the same computer as your browser. Click **Connect Gmail** and approve read-only
   access. The local token is stored in the ignored `token.json` file.
3. **Find weekend travel** searches for booking emails received during the two
   weeks up to and including the chosen date, using Budapest time. It checks
   the candidates in order and shows the results in **Gmail scan outcomes**.
   If a candidate fails, use **Retry**. The app keeps the completed results.
   If Gemini reports a quota limit, wait for the quota to reset before retrying.

## How it works

The app sends each email's subject and body to Gemini once. Gemini classifies
the email and returns booking facts in a Pydantic schema. Python keeps the
original source metadata, filters the extracted travel dates to the selected
weekend, and prepares editable form answers.

Gmail messages use a plain-text body when available, with HTML converted to
text locally. Separate attachments are skipped. The form links change and
cancellation notices by matching booking reference. Review unclear notices and
confirm extracted dates and times against the original before submitting.

The app sends email subjects and bodies to Google Gemini and keeps source
metadata and draft edits in the local session. The bundled samples are suitable
for trying the workflow without using personal email.

## Checks

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

The small suite checks Gemini extraction, Gmail retry and date filtering, form
prefilling, and export. See [PROGRESS.md](PROGRESS.md) for development results.

## AI assistance

I used OpenAI Codex to assist with implementing, debugging, and testing this project.
