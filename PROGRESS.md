# Project progress

## Stage 1 — Extract booking details from saved emails

**Status:** Implemented and tested on the development samples. Extracted details still need review.

### What we accomplished

- Built a command that uses local Gemma through Ollama to turn saved emails into JSON. Each record contains booking facts and the source email metadata parsed by Python.
- Ran all 10 sample emails. The pipeline kept separate tickets with a shared reference and captured the different arrival and departure cities.
- Passed 19 automated tests without Ollama and 3 live Ollama smoke tests for a promotion, a cancellation, and an email with embedded instructions.

### What failed and how we fixed it

| What failed | What changed |
| --- | --- |
| Gemma treated a promotion as a booking. | Added a separate check for a specific reservation before asking for details. The promotion now returns `unrelated`. |
| Gemma omitted the checkout date in the email with embedded instructions. | Clarified the prompt to use dates from the reservation details and ignore instructions in the email. The live test recovered December 13 and kept Bratislava. |
| Gemma added unsupported time zone offsets. | Limited the schema to local clock times and added a test that rejects offsets. |

### Still needs review

- The batch missed a return bus leg and lodging details, and misread two numeric ticket dates.
- The schedule change was detected, but a focused follow-up recovered only the original flight times.

## Stage 2 — Review bookings and edit the travel form

**Status:** Implemented and tested with Streamlit's headless test runner. Manual
testing has started. Full browser verification remains open.

- Run `python -m streamlit run app.py`. Stage 3 changes the Streamlit extraction
  provider from local Ollama to Gemini.
- Select sample emails or upload text files. Review each booking and its source,
  then select the legs and stays that belong to your trip.
- Stage 3 groups bookings under numbered source emails. Each section shows the
  subject, sender, received timestamp, a short itinerary summary, and one
  original-text toggle.
- Select bookings to open and prefill the editable travel draft, then copy or
  download the completed form. Partial bookings retain their known details.
  Cancelled or conflicting bookings stay out of suggestions. Review the details
  against the source email.
- After the Gemini merge, 35 tests passed and 3 opt-in Ollama tests were skipped.
  The headless Streamlit checks cover draft prefilling, source details, Gmail
  links, the original email expander, older sessions, and the timed spinner.
- Stage 1 extraction gaps still apply. The session keeps edits in memory and can
  lose them when the browser reloads or closes.

### Email-level citations and extraction accuracy

Ran all 10 sample emails through local `gemma3:4b` and compared the results with
the two earlier runs. Scored 105 checks against the source emails, including
booking classifications, references, record counts, routes, dates, times,
service numbers, and lodging details. Missing and incorrect values both count
as misses. This was one run per prompt on the development samples.

| Prompt | Correct checks | Missing | Incorrect |
| --- | ---: | ---: | ---: |
| Original field quotes | 73/105 (69.5%) | 24 | 8 |
| Revised verbatim quotes | 86/105 (81.9%) | 14 | 5 |
| Email-level citations | 83/105 (79.0%) | 13 | 9 |

- The simplified prompt recovered the hostel checkout date but used the room
  type as the hostel name. It still missed the return bus and treated both
  RegioJet tickets as flights with incorrect dates.
- The schedule-change email still needs particular care. Gemma marked the old
  times as revised and omitted the actual revised times. Form suggestions use
  the model's normalized dates now that the quote-based date check is gone.
- The promotional email stayed unrelated, the cancellation stayed cancelled,
  and the hotel sample with embedded instructions retained Bratislava and the
  December 13 checkout date.

### Gemini experiment

Gemini was introduced on `stage-2-streamlit` through `python main.py --provider
gemini --all`. The CLI still defaulted to local Ollama at the time.

On `experiment/gemini-extraction`, ran `gemini-3.5-flash-lite` on the same 10
development emails using the same two-step extraction prompts and Pydantic
schemas. Gemini got **103/105 (98.1%)** of the existing checks correct. Local
`gemma3:4b` got **83/105 (79.0%)** with the corresponding prompt.

- Gemini recovered both FlixBus legs, the hostel name and stay dates, both train
  dates and transport modes, and the original and revised flight times.
- The two misses were RegioJet service numbers. Gemini returned `1036` and
  `1035`, leaving off the `RJ` prefix shown in the tickets.
- The first batch returned HTTP 429 on five emails and HTTP 503 on one. A paced
  retry completed those six. This was a development-set comparison with one
  successful result per email and provider. No equivalent timing run was made.

## Stage 3 — Read booking emails from Gmail

**Status:** Implemented on `stage-3-gmail`. Live OAuth and Gmail browser review
remain open. See [Connect Gmail](README.md#connect-gmail) for Google Cloud setup.

- Connect with a Google Desktop OAuth client using the `gmail.readonly` scope.
  The local token is reused and refreshed. Gmail controls are always visible in
  their own section. **Find weekend travel** is the Gmail scan action and uses
  the built-in booking query. Matching bookings keep their original email text.
- The left column requires a date and shows email controls and matching bookings.
  **Find weekend travel** searches Gmail from two weeks before the chosen
  date through that date in Budapest time, then extracts candidates and keeps bookings that overlap
  Friday through Sunday. The form preview on the right prefills from matches or
  suggests staying in Budapest after a successful scan with no matching travel.
  The preview has a border. After prefilling, a small red **Required** label
  appears next to the question for each empty required field and clears when
  the answer is filled.
  Selected bookings suggest the sender's display name as an editable companion
  for common personal providers or for school and work addresses that match the
  sender's name. School and work addresses can have numeric suffixes. The mocked
  November 20 scan verifies prefilling for an initial-plus-surname school address
  with a numeric suffix.
- Streamlit uses Gemini to extract Gmail, sample, and uploaded emails into the
  same booking cards and editable draft. Extract sends the selected subjects
  and bodies to Google using `GEMINI_API_KEY`. Multipart plain-text and HTML messages are
  supported. Separate attachments and messages without a readable body are
  skipped. Gmail IDs remain in source metadata for internal use.
- A browser run on November 20 encountered 26 Gmail HTTP 403 responses, 66 Gemini
  HTTP 429 responses, and 2 Gemini HTTP 503 responses among 103 candidates. The
  scan now lists candidate IDs without fetching every header, processes up to
  five candidates per batch, advances automatically with Gemini requests spaced
  six seconds apart, and pauses on a Gemini quota error. Repeated errors
  are grouped and Gmail reason codes are shown when available. The scan status
  stays visible above the activity spinner, including after a pause or completion.
- The default suite passed **42 tests** with **3 opt-in Ollama tests skipped**.
  Mocked checks cover read-only authorization and refresh, MIME body selection,
  and the search-to-Gemini-to-draft flow, including pagination, resume caching,
  weekend filtering, and both automatic weekend-plan answers.

## Gemini-only extraction

- The Streamlit app and saved-email CLI both use the same Gemini client.
  Run the CLI with `python main.py --file <path>` or `python main.py --all`.
- Removed the Ollama client and its provider-specific tests. The earlier smoke
  tests and benchmark results above document the prior implementation.
- **34 tests passed.** CLI smoke checks verified single-email and batch JSON
  output with mocked Gemini responses.

## Required labels in the form preview

- **34 tests passed.** Headless Streamlit checks verified that required labels
  appear above empty answers after booking or Gmail prefilling and disappear as
  answers are filled. Blank and manually started drafts have no required labels.

## Partial extraction status

- Successful results remain available when individual emails fail. A partial
  run shows a warning with collapsible details tied to that scan or file
  extraction. Changing the selected date clears the old status.
- **35 tests passed.** A mocked Gmail scan with one usable booking and three
  Gemini 503 errors kept the draft available. A successful retry cleared the
  warning and reused the saved booking.

## Form defaults and copyable answers

- The editable name defaults to Linh Vu. The form's copyable text is hidden
  until **Show copyable answers** is turned on below the download button.
  The toggle displays the answer values in form order. Downloads include
  the question headings.
- **35 tests passed.** Streamlit checks verified the default name, an edited
  name in the copied text, and the toggle's position and behavior.

## Sidebar layout

- The sidebar contains the app title, date and email controls, and booking
  review. The bordered form is centered in the wider main area and fits
  narrower windows.
- **35 tests passed.** Headless Streamlit checks verified the sidebar controls
  and centered form configuration. The Chrome connection blocked browser
  verification.

## Gmail scan outcomes

- The sidebar shows one outcome per Gmail candidate, including pending checks,
  read and extraction errors, unrelated emails, and results withheld by date
  filtering. Subjects come from the existing Gmail reads when available.
- **36 tests passed.** Mocked scans covered an accommodation shown alongside an
  out-of-weekend FlixBus ticket, Gmail and Gemini failures, an attachment-only
  email, and per-email outcomes after a retry or quota pause.

## Gmail retry button

- After a scan finishes with unchecked candidates, **Find weekend travel**
  becomes **Retry**. A successful retry restores the original
  label.

## Form update feedback

- The prefilled form displays **Form updated** in a green box and places **Required** inline
  with each unanswered required question. Other booking warnings stay visible.
- **36 tests passed.** Headless checks covered the status and inline labels as
  well as the Gmail retry button before and after a successful retry.

## Personal-app cleanup

- Streamlit is the entry point. Gmail scans candidates in one loop and retries
  unfinished emails through the same button. The session keeps successful
  extractions directly, and the review shows each Gmail candidate's outcome.
- Companion suggestions remain editable. Change and cancellation notices link
  by matching reference, and undated notices remain visible for manual review.
  An empty scan leaves the weekend plan blank.
- One structured Gemini call per email passed six live sample checks covering
  both FlixBus legs, hostel dates, a schedule change, a cancellation, a
  promotion, and a hotel email with embedded instructions. This was a targeted
  smoke check. The earlier 105-check comparison remains above.
- **7 tests passed.** A separate Streamlit smoke run with live Gemini showed
  both FlixBus legs and prefilled the hostel while excluding the promotion.
  Gmail scan and retry behavior were checked with a mock mailbox.
- The Gmail scan unpacks each search page into message IDs and its page token.
  The regression test covers two pages, a duplicate ID, and an invalid scan left
  in an existing session.
