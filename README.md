# AIT Travel Form Assistant

Stage 1 extracts structured travel facts from saved booking emails using the local
`gemma3:4b` model. It processes each email independently, including historical bookings.
The results are intended for review and future use in completing the AIT Weekend
Travel Form. See the [travel form](docs/travel_form.md) and [project proposal](docs/proposal.md).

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

## Extract saved emails

```bash
python main.py --file data/sample_emails/email_01.txt
python main.py --all
python main.py --all --output-dir output
```

The CLI prints a JSON object for a single email or an array for a batch. With
`--output-dir` it also writes `<email-file-stem>.json` or `extractions.json`.
Batch processing continues after individual failures, reports them on stderr,
and exits with status 1 if any email failed. Saving again replaces the previous
file with the same name.

Save private emails under `data/private/` and pass their paths with `--file`.
Use UTF-8 plain text with one header per line, a blank line, then the body.
`Email ID` (or `Message-ID`) is required. `From`, `Subject`, and `Received` are optional.
Use an ISO 8601 timestamp for `Received`, including the time offset if known.
Keep generated files in the ignored `output/` directory, since JSON can contain
passenger names, booking references, and excerpts from private emails.

## How it works

1. `travel_form/extraction.py` reads the saved headers and body. Python retains the
   original email ID and received timestamp.
2. `travel_form/ollama.py` sends the subject and body with a prompt and a Pydantic
   JSON schema. A focused classification call checks for a specific booking.
   Relevant emails then get a separate call to extract details. The client
   validates both responses and reports connection, model, and response errors.
3. `travel_form/schemas.py` defines booking types and statuses, transportation
   segments, accommodation bookings, and checked field evidence. Schedule changes
   can retain the original and revised segments. Cancellations can retain the
   affected booking details. References are kept as text, so distinct emails can
   have the same reference.
4. Python associates evidence with the original email ID and the field path. For
   example, `transportation[0].departure_date` refers to the first leg. It checks
   quote presence after folding whitespace. Evidence is marked `matched`,
   `not_found`, `missing`, or `unknown_field` when it names a field without a populated value.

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
Stage 1 produces per-email facts. A later stage can use them to populate that draft.

## Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
RUN_OLLAMA_TESTS=1 python -m pytest -q tests/test_ollama_integration.py
```

The default run tests parsing, schemas, provenance, evidence checks, and Ollama
error handling with local mocks. The opt-in smoke tests use the installed model
for promotion, cancellation, and embedded-instruction examples. The ten sample
emails are a development dataset. Check accuracy on separate emails before
drawing conclusions about other providers or formats.

## Review and limitations

- The development run missed some itinerary legs and lodging details, and misread
  some slash-formatted ticket dates. Verify times, dates, locations, and status
  against the source.
  Matching quote text confirms presence in the email. It cannot establish that the
  model interpreted the quote correctly or attached it to the correct fact.
- Email instructions are treated as untrusted text. Structured output constrains
  the response format and Python assigns provenance. Prompt injection can still
  affect which values and excerpts the model proposes.
- The parser handles plain-text exports in the described layout. HTML, attachments,
  forwarded message parsing, and long messages can require additional handling.
  Transport times are local clock times. A missing timezone or arrival date needs
  review before comparing times across cities.
- Review schedule changes and subsequent confirmations together before selecting
  an active itinerary. Stage 1 preserves the separate records for later consolidation.
