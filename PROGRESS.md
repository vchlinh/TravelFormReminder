# Project progress

## Stage 1 — Extract booking details from saved emails

**Status:** Implemented and tested on the development samples. Extracted details still need review.

### What we accomplished

- Built a command that uses local Gemma through Ollama to turn saved emails into JSON. Each email gets its own record with booking facts, the original email ID, and evidence checks.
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
- A matching quote shows that the text appears in the email. Check that it supports the extracted detail.

## Stage 2 — Review bookings and edit the travel form

**Status:** Implemented. Manual browser review is pending.

- Run `python -m streamlit run app.py` with local Ollama running.
- Select sample emails or upload text files. Review each booking and its source,
  then select the legs and stays that belong to your trip.
- Edit the suggested answers and copy or download the completed form. Cancelled
  bookings stay out of suggestions. Missing, unsupported, or conflicting details
  need manual review.
- Passed 24 default tests and 3 live Ollama smoke tests. Local Streamlit startup
  and headless checks for partial failures, edits, reset, and session clearing
  also passed.
- Stage 1 extraction gaps still apply. The session keeps edits in memory and can
  lose them when the browser reloads or closes.
