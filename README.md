# AIT Travel Form Assistant

Review saved booking emails and prepare an editable AIT Weekend Travel Form.
Stage 1 extracts facts from each email using local `gemma3:4b`. Stage 2 adds a
Streamlit interface for reviewing those facts and drafting answers. See the
[travel form](docs/travel_form.md), [project proposal](docs/proposal.md), and
[progress log](PROGRESS.md).

## Setup

Use Python 3.11 or later and install [Ollama](https://ollama.com/download).

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

With Ollama running, download the model once.

```bash
ollama pull gemma3:4b
```

The client sends email content to Ollama on `127.0.0.1:11434` and uses the installed
local model. To run the server with cloud features disabled, start it with
`OLLAMA_NO_CLOUD=1 ollama serve`, or configure an existing Ollama app or service
using the [Ollama local-only instructions](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features).

## Run the Streamlit app

```bash
python -m streamlit run app.py
```

Open `http://127.0.0.1:8501` with Ollama running.

1. Select sample emails or upload saved UTF-8 `.txt` emails. Click **Extract bookings**.
   A spinner shows which email is processing and how long it has been running.
   If a file fails, correct it and click again. Successful results stay in the session.
2. Read the booking cards and their source email details. Expand **Original
   email** or follow **Open in Gmail** when available. Select the legs and stays
   that belong to one trip.
3. Selecting bookings opens the travel draft and fills the available answers.
   Review the suggestions, confirm your weekend plans, and fill in missing answers.
   **Reset suggestions** clears your edits to fields that can be prefilled. Your
   name, weekend choice, companions, additional information, and any description
   of other transportation stay as entered.
4. Once the visible required answers are complete, copy the text from the preview
   or choose **Download answers**. **Clear session** clears the current session's
   selections, uploads, results, and edits.

The app keeps uploaded text and drafts in server memory for the current browser
session. Edits survive normal Streamlit reruns. Reloading or closing the session
can lose them, so download the answers before leaving if you want to keep them.

## Extract saved emails from the CLI

```bash
python main.py --file data/sample_emails/email_01.txt
python main.py --all
python main.py --all --output-dir output
```

### Try Gemini on the experiment branch

Set `GEMINI_API_KEY` in the ignored `.env` file and install `requirements.txt`.
Run `python main.py --provider gemini --all --output-dir output/gemini` to test
the repository samples. Set `GEMINI_MODEL` in `.env` to override the default
`gemini-3.5-flash-lite`. Gemini sends the email subject and body to Google's API.
The Streamlit app and CLI default use local Ollama.

### Output and saved email format

The CLI prints a JSON object for a single email or an array for a batch. With
`--output-dir` it also writes `<email-file-stem>.json` or `extractions.json`.
Batch processing continues after individual failures, reports them on stderr,
and exits with status 1 if any email failed. Saving again replaces the previous
file with the same name.

Save private emails under `data/private/` and pass their paths with `--file`.
Use UTF-8 plain text with one header per line, a blank line, then the body.
Include `Email ID`, `Message-ID`, or `Gmail Message ID`. `From`, `Subject`, and
`Received` are optional. Provide `Gmail Message ID` with the Gmail API message ID
to show an **Open in Gmail** link for the signed-in Gmail account.
Use an ISO 8601 timestamp for `Received`, including the time offset if known.
Keep generated files in the ignored `output/` directory, since JSON can contain
passenger names, booking references, and source email metadata.

## How it works

1. `travel_form/extraction.py` reads the saved headers and body. Python attaches
   the original email ID, subject, sender, received timestamp, and Gmail message ID
   when available to each email's extraction.
2. `travel_form/ollama.py` sends the subject and body with a prompt and a Pydantic
   JSON schema. A focused classification call checks for a specific booking.
   Relevant emails then get a separate call to extract details. The client
   validates both responses and reports connection, model, and response errors.
3. `travel_form/schemas.py` defines booking types and statuses, transportation
   segments, and accommodation bookings. Schedule changes
   can retain the original and revised segments. Cancellations can retain the
   affected booking details. References are kept as text, so distinct emails can
   have the same reference.

### What bookings can tell us

| AIT form fields | Source and review |
| --- | --- |
| 1–2. Name and weekend plans | Confirm with the student. A passenger or email recipient may be a different person. |
| 3. Cities and travel dates | Use segment endpoints and stay dates. Review connections, visits absent from bookings, and trips that arrive and depart in different cities. |
| 4. Accommodation and host details | Use property names, addresses, and contact details where shown. Enter informal stays and missing host contact details manually. |
| 5–6. Departure from and return to Budapest | Use the departure and arrival endpoints of the relevant legs. Confirm missing times, overnight dates, and changes. |
| 7–8. Modes and service numbers | Use the booked legs. Provide missing numbers or details for “Other” transportation. |
| 9–10. Companions and additional information | Passenger lists are clues. Confirm who is traveling with the student and what additional information belongs on the form. |

`AITTravelForm` is an editable draft schema in form order. Its required-field
check follows the weekend-plan choice. The AIT form expects the two Budapest
date/time answers as `MM/DD/YYYY hh:mm AM/PM`. The draft stores Python datetimes.
`travel_form/form_preparation.py` prepares suggestions from the selected bookings.
It uses extracted values, leaves missing answers blank, and withholds details
from records with conflicts, possible cancellations, or unresolved schedule changes.
Review suggestions against the source before submitting. The app keeps suggestions
and manual edits separate from the original extraction.

## Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
RUN_OLLAMA_TESTS=1 python -m pytest -q tests/test_ollama_integration.py
```

The default run tests parsing, schemas, source metadata, booking cards, Ollama
error handling with local mocks, and form preparation. The opt-in smoke tests use the installed model
for promotion, cancellation, and embedded-instruction examples. The ten sample
emails are a development dataset. Check accuracy on separate emails before
drawing conclusions about other providers or formats.

## Review and limitations

- The development run missed some itinerary legs and lodging details, and misread
  some slash-formatted ticket dates. Verify times, dates, locations, and status
  against the source.
- Email instructions are treated as untrusted text. Structured output constrains
  the response format and Python assigns provenance. Prompt injection can still
  affect which values the model proposes.
- The parser handles plain-text exports in the described layout. HTML, attachments,
  forwarded message parsing, and long messages can require additional handling.
  Transport times are local clock times. A missing timezone or arrival date needs
  review before comparing times across cities.
- Review schedule changes and subsequent confirmations together before selecting
  an active itinerary. The interface flags possible links using shared references
  and matching booking details. Check notices manually when references are
  missing or incorrect.
