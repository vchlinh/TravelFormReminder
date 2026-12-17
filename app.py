"""Local Streamlit interface for reviewing saved emails and drafting the AIT form."""

from collections import Counter
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import streamlit as st

from travel_form.extraction import GeminiClient, GeminiRateLimitError, extract_email_text, parse_email
from travel_form.form_preparation import (
    DATE_FIELDS, MODE_LABELS, QUESTIONS, Booking,
    booking_issues, booking_records, format_answers, format_datetime, parse_datetime, prepare_form,
)
from travel_form.gmail import GmailError, TOKEN_FILE, open_gmail
from travel_form.schemas import (
    AITTravelForm, AccommodationBooking, BookingStatus, BookingType, EmailExtraction, EmailMetadata,
    TransportationChoice, TransportMode, WeekendPlan,
)


SAMPLE_DIR = Path(__file__).resolve().parent / "data/sample_emails"
GMAIL_START = date(2026, 9, 1)
GMAIL_BATCH_SIZE = 5
BUDAPEST = ZoneInfo("Europe/Budapest")
BOOKING_QUERY = '{"booking confirmation" "reservation confirmation" itinerary "e-ticket" ticket cancellation "schedule change"}'


def literal_markdown(text: str) -> str:
    """Keep uploaded filenames and extracted IDs from becoming Markdown links."""
    return re.sub(r"([\\`*_{\[\]<>#!|])", r"\\\1", text)


def clear_session():
    version = st.session_state.get("input_version", 0) + 1
    st.session_state.clear()
    st.session_state.input_version = version


def extract_files(samples, uploads, gmail_inputs=(), *, client=None) -> tuple[list[tuple[str, str]], str | None]:
    """Retain successful files and retry only incomplete ones on the next click."""
    inputs = [(name, SAMPLE_DIR / name) for name in samples]
    inputs.extend((upload.name, upload) for upload in uploads)
    inputs.extend(gmail_inputs)
    failures = []
    if inputs and client is None:
        try:
            client = GeminiClient()
        except ValueError as error:
            return failures, str(error)
    total = len(inputs)
    for index, (name, source) in enumerate(inputs, start=1):
        try:
            if isinstance(source, Path):
                content = source.read_bytes()
            else:
                content = source if isinstance(source, bytes) else source.getvalue()
            key = sha256(content).hexdigest()
            if key not in st.session_state.emails:
                text = content.decode("utf-8-sig")
                with st.spinner(f"Processing email {index} of {total}…", show_time=True):
                    result = extract_email_text(text, client)
                st.session_state.emails[key] = (name, text, result.model_dump_json())
        except UnicodeDecodeError:
            failures.append((name, "Save this file as UTF-8 text and try again."))
        except GeminiRateLimitError as error:
            return failures, str(error)
        except (OSError, ValueError) as error:
            failures.append((name, str(error)))
    return failures, None


def show_failures(failures, *, details=False):
    for reason, count in Counter(failures).items():
        message = f"{count} × {reason}" if count > 1 else reason
        if details:
            st.text(message)
        else:
            st.error(literal_markdown(message))


def read_gmail_batch(message_ids):
    cache = st.session_state.setdefault("gmail_bodies", {})
    failures = {}
    missing = [message_id for message_id in message_ids if message_id not in cache]
    if missing:
        try:
            gmail = open_gmail()
        except GmailError as error:
            failures.update(dict.fromkeys(missing, error))
        else:
            with st.spinner("Reading Gmail emails", show_time=True):
                for message_id in missing:
                    try:
                        cache[message_id] = gmail.read_email(message_id)
                    except GmailError as error:
                        failures[message_id] = error
    inputs = [
        (message_id, cache[message_id].encode("utf-8"))
        for message_id in message_ids if message_id in cache
    ]
    return inputs, failures


def gmail_start_date(selected_date: date) -> date:
    return selected_date - timedelta(weeks=2)


def gmail_query(selected_date: date) -> str:
    # Gmail interprets textual date boundaries in Pacific time. Use Budapest midnights.
    start = datetime.combine(gmail_start_date(selected_date), time.min, BUDAPEST)
    end = datetime.combine(selected_date + timedelta(days=1), time.min, BUDAPEST)
    return f"after:{int(start.timestamp()) - 1} before:{int(end.timestamp())} {BOOKING_QUERY}"


def show_gmail(selected_date):
    state = st.session_state

    connect_label = "Reconnect Gmail" if TOKEN_FILE.is_file() else "Connect Gmail"
    if st.button(connect_label, help="Use this for first-time access, expired access, or switching accounts."):
        try:
            with st.spinner("Waiting for Google authorization…"):
                open_gmail(authorize=True)
        except GmailError as error:
            st.error(str(error))
        else:
            for key in ("gmail_bodies", "checked_gmail_date", "gmail_weekend_scan"):
                state.pop(key, None)
            st.success("Gmail connected with read-only access.")

    find_button = st.empty()
    find = state.pop("find_weekend_travel", False)
    if find and selected_date:
        state.pop("checked_gmail_date", None)
        state.pop("gmail_weekend_scan", None)
        try:
            with st.spinner("Finding booking emails…"):
                gmail = open_gmail()
                query = gmail_query(selected_date)
                results, token = gmail.search_emails(query)
                while token:
                    page, token = gmail.search_emails(query, token)
                    results.extend(page)
        except GmailError as error:
            st.error(str(error))
        else:
            state.gmail_weekend_scan = {"results": list(dict.fromkeys(results)), "offset": 0, "email_errors": {}}
    scan = state.get("gmail_weekend_scan")
    retry = False
    details = None
    if scan is not None:
        results = scan["results"]
        email_errors = scan.setdefault("email_errors", {})
        progress = st.empty()
        resume = state.pop("resume_gmail_scan", False)
        if scan["offset"] < len(results) and (find or resume):
            scan.pop("pause_reason", None)
            try:
                client = GeminiClient(request_interval=6)
            except ValueError as error:
                scan["pause_reason"] = str(error)
            else:
                ids = list(results)
                status = st.empty()
                while (start := scan["offset"]) < len(ids):
                    batch = ids[start:start + GMAIL_BATCH_SIZE]
                    progress.markdown(f"**Checking emails {start + 1}–{start + len(batch)} out of {len(ids)} candidates.**")
                    with status.container():
                        inputs, read_errors = read_gmail_batch(batch)
                        failures, pause_reason = extract_files([], [], inputs, client=client)
                    for message_id in batch:
                        email_errors.pop(message_id, None)
                    email_errors.update({
                        key: (error.subject, f"Gmail read failed · {error}") for key, error in read_errors.items()
                    })
                    email_errors.update({key: (None, f"Extraction failed · {error}") for key, error in failures})
                    if pause_reason:
                        scan["pause_reason"] = pause_reason
                        break
                    scan["offset"] += len(batch)
                status.empty()
        if scan["offset"] == len(results):
            failures = len(email_errors) + len(scan.get("failures", []))
            if not failures:
                state.checked_gmail_date = selected_date
                progress.markdown(f"**Scan complete · {len(results)} candidates checked**")
            else:
                retry = True
                progress.markdown(f"**Scan finished · {len(results) - failures} of {len(results)} candidates checked**")
                st.warning("Some candidate emails could not be checked. Click Retry to try again.")
        else:
            start = scan["offset"]
            end = min(start + GMAIL_BATCH_SIZE, len(results))
            progress.markdown(f"**Scan paused**\n\nResume with candidates {start + 1}–{end} of {len(results)}.")
            if reason := scan.get("pause_reason"):
                st.error(literal_markdown(reason))
            st.button("Continue weekend scan", on_click=state.update, args=({"resume_gmail_scan": True},))
        details = st.container()
    find_button.button(
        "Retry" if retry else "Find weekend travel",
        key="find_weekend_travel_button", type="primary", disabled=selected_date is None,
        on_click=state.update, args=({"find_weekend_travel": True},),
    )
    return details


def show_source(metadata: EmailMetadata, fallback: str):
    st.text(f"Subject · {metadata.subject or fallback}")
    if metadata.sender:
        st.text(f"From · {metadata.sender}")
    if metadata.received:
        st.text(f"Received · {metadata.received.isoformat(sep=' ')}")


def show_booking(booking: Booking, issues: list[str], weekend_start: date | None = None):
    details = booking.details
    if isinstance(details, AccommodationBooking):
        title = " · ".join(part for part in (details.name, details.city) if part) or "Accommodation"
        rows = [("Check-in", (details.check_in_date,)), ("Check-out", (details.check_out_date,))]
    else:
        title = f"{details.departure_city or 'Unknown'} → {details.arrival_city or 'Unknown'}"
        rows = [
            ("Departure", (details.departure_date, details.departure_time)),
            ("Arrival", (details.arrival_date, details.arrival_time)),
            ("Service", (MODE_LABELS.get(details.mode), details.service_number)),
        ]
    with st.container(border=True):
        st.markdown(f"**{literal_markdown(title)}**")
        email_status = booking.extraction.facts.status
        state = email_status if email_status == BookingStatus.CANCELLED else details.status or email_status
        status = state.value.replace("_", " ").capitalize()
        if getattr(details, "itinerary_version", None):
            status += f" · {details.itinerary_version.capitalize()} itinerary"
        st.markdown(literal_markdown(status))
        for label, values in rows:
            line = " · ".join(value.strftime("%H:%M") if isinstance(value, time) else str(value)
                              for value in values if value is not None)
            if line:
                st.markdown(f"**{label}** · {literal_markdown(line)}")
        for issue in issues:
            st.warning(literal_markdown(issue))
        if booking.selectable and weekend_start is not None:
            st.checkbox("Include in this trip", value=not issues,
                        key=f"select:{weekend_start}:{booking.key}")


def booking_dates(booking: Booking):
    details = booking.details
    if isinstance(details, AccommodationBooking):
        return details.check_in_date, details.check_out_date
    return details.departure_date, details.arrival_date


def show_gmail_outcomes(container, selected_date, outcomes):
    with container, st.expander("Gmail scan outcomes"):
        scan = st.session_state.gmail_weekend_scan
        st.caption(f"Candidates Gmail returned for emails received {gmail_start_date(selected_date):%d %b} "
                   f"through {selected_date:%d %b %Y}.")
        if not scan["results"]:
            st.text("Gmail returned no candidates.")
        bodies = st.session_state.get("gmail_bodies", {})
        errors = scan.get("email_errors", {})
        for index, message_id in enumerate(scan["results"], start=1):
            pending = "Pending check" if index > scan["offset"] else "Outcome unavailable. Run Find weekend travel again."
            subject, outcome = errors.get(message_id) or outcomes.get(message_id, (None, pending))
            if subject is None and message_id in bodies:
                try:
                    subject = parse_email(bodies[message_id])[0].subject
                except ValueError:
                    pass
            st.text(f"{subject or f'Candidate {index} (subject unavailable)'}\n{outcome}")


def show_emails(selected_date=None, weekend_start=None, scan_details=None):
    extractions = {}
    stale_schema = "evidence" in EmailExtraction.model_fields
    for key, (name, original, saved) in st.session_state.emails.items():
        # A Streamlit rerun can leave the old schema loaded. Keep the saved data intact
        # until the current schema can migrate it.
        serialized = saved if isinstance(saved, str) else saved.model_dump_json()
        payload = json.loads(serialized)
        legacy = "evidence" in payload
        if stale_schema:
            payload.setdefault("evidence", [])
        else:
            payload.pop("evidence", None)
        if "gmail_message_id" not in EmailMetadata.model_fields:
            payload["metadata"].pop("gmail_message_id", None)
        result = EmailExtraction.model_validate_json(json.dumps(payload))
        extractions[key] = result
        if not stale_schema and (legacy or not isinstance(saved, str)):
            st.session_state.emails[key] = (name, original, result.model_dump_json())
    grouped = {key: booking_records(key, result) for key, result in extractions.items()}
    bookings = [booking for group in grouped.values() for booking in group]
    issues = booking_issues(bookings, extractions)
    undated = False
    outcomes = {}
    if weekend_start is not None:
        weekend_end = weekend_start + timedelta(days=2)
        for key, group in grouped.items():
            grouped[key] = []
            source = extractions[key].metadata
            if source.gmail_message_id and source.received:
                received = source.received.astimezone(BUDAPEST).date()
                if not gmail_start_date(selected_date) <= received <= selected_date:
                    outcomes[source.gmail_message_id] = source.subject, "Received outside the Gmail search window"
                    continue
            has_dated_booking = False
            for booking in group:
                start, end = booking_dates(booking)
                if not (start or end):
                    undated |= booking.selectable
                else:
                    has_dated_booking = True
                    if (start or end) <= weekend_end and (end or start) >= weekend_start:
                        grouped[key].append(booking)
            if scan_details is not None and source.gmail_message_id:
                matches = grouped[key]
                if matches:
                    outcome = f"In booking review · {len(matches)} of {len(group)} bookings overlap this weekend"
                elif extractions[key].facts.booking_type == BookingType.UNRELATED:
                    outcome = "Classified as unrelated"
                elif not group:
                    outcome = "No transport or accommodation details extracted"
                elif not has_dated_booking:
                    outcome = "No travel dates extracted"
                else:
                    outcome = "Travel dates outside the selected weekend"
                outcomes[source.gmail_message_id] = source.subject, outcome
        bookings = [booking for group in grouped.values() for booking in group]
    if scan_details is not None:
        show_gmail_outcomes(scan_details, selected_date, outcomes)
    st.header("Review bookings")
    if undated:
        st.warning("Some bookings have no travel dates. Check the original emails before confirming your plans.")
    if not extractions:
        st.info("Extract emails to review the bookings here.")
    elif not bookings and weekend_start:
        st.info("No dated bookings found for this weekend.")
    visible_emails = [(key, entry) for key, entry in st.session_state.emails.items() if not weekend_start or grouped[key]]
    for index, (key, (name, original, _)) in enumerate(visible_emails, start=1):
        result = extractions[key]
        metadata = result.metadata
        from_gmail = bool(getattr(metadata, "gmail_message_id", None))
        st.subheader(f"Source Email {index}")
        show_source(metadata, "No subject" if from_gmail else name)
        if not grouped[key]:
            status = result.facts.status.value.replace("_", " ").capitalize()
            st.text(status)
        if result.facts.status == BookingStatus.SCHEDULE_CHANGED and not any(
            booking.selectable for booking in grouped[key]
        ):
            st.warning("The current itinerary is missing. Check the original notice.")
        for booking in grouped[key]:
            show_booking(booking, issues.get(booking.key, []), weekend_start)
        with st.expander("Original email"):
            if from_gmail:
                headers, separator, body = original.replace("\r\n", "\n").partition("\n\n")
                headers = "\n".join(line for line in headers.splitlines() if line.partition(":")[0].lower() not in {
                    "gmail message id", "gmail-message-id", "email id", "message-id",
                })
                original = headers + separator + body if headers else body
            else:
                st.text(f"Source email ID · {metadata.email_id}")
            st.code(original, language=None, wrap_lines=True)

    selected = [
        booking for booking in bookings
        if booking.selectable and st.session_state.get(f"select:{weekend_start}:{booking.key}", False)
    ]
    draft, notes = prepare_form(selected, issues)
    if selected_date and st.session_state.get("checked_gmail_date") == selected_date:
        if any(booking.selectable for booking in bookings):
            draft.weekend_plan = WeekendPlan.TRAVELING
        elif not undated and all(
            booking.details.status == BookingStatus.CANCELLED
            or booking.extraction.facts.status == BookingStatus.CANCELLED
            for booking in bookings
        ):
            draft.weekend_plan = WeekendPlan.STAYING
    return draft, notes


def keep_edit(field: str):
    st.session_state.edits[field] = st.session_state[f"answer:{field}"]


def optional_text(value: str) -> str | None:
    return value.strip() or None


def show_form(suggestions: AITTravelForm, notes: list[str]):
    st.header("AIT form preview")
    prefilled = suggestions.weekend_plan is not None
    if prefilled:
        st.success("Form updated")
    for note in notes:
        if not note.startswith("Review incomplete transportation details in "):
            st.warning(literal_markdown(note))
    widgets = []

    def answer_widget(field: str, widget, fallback, **kwargs):
        key = f"answer:{field}"
        value = st.session_state.edits.get(field, fallback)
        if field == "weekend_plan" and value is not None:
            value = WeekendPlan(value)
        elif field == "transportation_methods":
            value = [TransportMode(mode) for mode in value]
        st.session_state[key] = value
        widgets.append((st.container(), field, widget, key, kwargs))
        return value

    name = answer_widget("name", st.text_input, "Linh Vu")
    weekend_plan = answer_widget(
        "weekend_plan", st.radio, suggestions.weekend_plan, options=list(WeekendPlan),
        format_func=lambda plan: plan.value, index=None,
    )
    fields = {"name": optional_text(name), "weekend_plan": weekend_plan}
    invalid_dates = []
    if weekend_plan == WeekendPlan.TRAVELING:
        for field, hint in (
            ("cities_and_dates", "List each city in travel order with its dates."),
            ("accommodations", "Include the name, location, and address of each stay, plus host contact details if available."),
        ):
            fields[field] = optional_text(answer_widget(
                field, st.text_area, getattr(suggestions, field) or "", help=hint,
            ))
        for field in DATE_FIELDS:
            suggested = getattr(suggestions, field)
            value = answer_widget(
                field, st.text_input, format_datetime(suggested) if suggested else "",
                placeholder="MM/DD/YYYY hh:mm AM/PM",
            ).strip()
            if value:
                try:
                    fields[field] = parse_datetime(value)
                except ValueError:
                    invalid_dates.append(field)
                    st.error("Enter a valid date and time using MM/DD/YYYY hh:mm AM/PM.")
        modes = answer_widget(
            "transportation_methods", st.multiselect,
            [choice.mode for choice in suggestions.transportation_methods],
            options=list(TransportMode), format_func=MODE_LABELS.__getitem__,
        )
        other = None
        if TransportMode.OTHER in modes:
            other = optional_text(answer_widget("other_description", st.text_input, ""))
        fields["transportation_methods"] = [
            TransportationChoice(mode=mode, other_description=other if mode == TransportMode.OTHER else None)
            for mode in modes
        ]
        for field in ("transportation_numbers", "companions", "additional_info"):
            fields[field] = optional_text(answer_widget(
                field, st.text_area, getattr(suggestions, field) or "",
                help="List numbers by route." if field == "transportation_numbers" else None,
            ))

    form = AITTravelForm(**fields)
    missing = [field for field in form.missing_required_fields() if field not in invalid_dates]
    required = {field.rsplit(".", 1)[-1] for field in missing} if prefilled else set()
    for container, field, widget, key, kwargs in widgets:
        label = QUESTIONS.get(field, "Specify other transportation")
        if field in required:
            label += " :small[:red[Required]]"
        with container:
            widget(label, key=key, on_change=keep_edit, args=(field,), **kwargs)
    answers = format_answers(form)
    if not missing and not invalid_dates:
        st.download_button(
            "Download answers", answers, "ait-travel-answers.txt", "text/plain", on_click="ignore",
        )
    if answers.strip() and st.toggle("Show copyable answers", key="show_copyable_answers"):
        st.code(format_answers(form, include_questions=False), language=None, wrap_lines=True)


def main():
    st.set_page_config(page_title="AIT Travel Form Assistant", layout="wide")
    st.session_state.setdefault("emails", {})
    st.session_state.setdefault("edits", {})
    version = st.session_state.get("input_version", 0)

    with st.sidebar:
        st.subheader("AIT Travel Form Assistant")
        selected_date = st.date_input("Choose a date (required)", value=None, min_value=GMAIL_START,
                                      key=f"weekend_date:{version}")
        weekend_start = None
        if selected_date:
            weekend_start = selected_date + timedelta(days=4 - selected_date.weekday())
            weekend_end = weekend_start + timedelta(days=2)
            st.caption(f"Travel weekend · {weekend_start:%d %b} – {weekend_end:%d %b %Y}")
        if st.session_state.get("active_date") != selected_date:
            if st.session_state.get("active_date") is not None:
                st.session_state.edits = {key: value for key, value in st.session_state.edits.items() if key == "name"}
            for key in ("checked_gmail_date", "gmail_weekend_scan", "file_extraction"):
                st.session_state.pop(key, None)
            st.session_state.active_date = selected_date

        st.caption("Extraction sends the candidate emails’ subjects and bodies to Google Gemini.")
        scan_details = show_gmail(selected_date)
        with st.expander("Sample emails and uploads"):
            samples = st.multiselect("Choose sample emails", sorted(path.name for path in SAMPLE_DIR.glob("*.txt")),
                                     key=f"samples:{version}")
            uploads = st.file_uploader("Upload saved emails", type=["txt"], accept_multiple_files=True,
                                       key=f"uploads:{version}")
            if st.button("Extract bookings", disabled=not (selected_date and (samples or uploads))):
                failures, pause_reason = extract_files(samples, uploads)
                partial = not pause_reason and 0 < len(failures) < len(samples) + len(uploads)
                messages = [error for _, error in failures]
                st.session_state.file_extraction = ([*messages, pause_reason] if pause_reason else messages, partial)
            failures, partial = st.session_state.get("file_extraction", ([], False))
            if partial:
                st.warning("Some selected emails could not be checked. Run Extract bookings again to retry them.")
                with st.expander("Unchecked files"):
                    show_failures(failures, details=True)
            else:
                show_failures(failures)
        st.button("Clear session", on_click=clear_session,
                  help="Reset the date, selections, results, and draft edits in this session. Gmail stays connected.")
        suggestions, notes = show_emails(selected_date, weekend_start, scan_details)
    with st.container(horizontal=True, horizontal_alignment="center"), st.container(
        border=True, width=760, key="ait-form-preview",
    ):
        show_form(suggestions, notes)


if __name__ == "__main__":
    main()
