"""Local Streamlit interface for reviewing saved emails and drafting the AIT form."""

from datetime import date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import streamlit as st

from travel_form.extraction import GeminiClient, GeminiRateLimitError, extract_email_text
from travel_form.form_preparation import (
    DATE_FIELDS, MODE_LABELS, QUESTIONS, Booking,
    booking_issues, booking_records, format_answers, format_datetime, parse_datetime, prepare_form,
)
from travel_form.gmail import GmailError, TOKEN_FILE, open_gmail
from travel_form.schemas import (
    AITTravelForm, AccommodationBooking, BookingStatus, BookingType, EmailMetadata,
    TransportationChoice, TransportMode, WeekendPlan,
)


SAMPLE_DIR = Path(__file__).resolve().parent / "data/sample_emails"
GMAIL_START = date(2026, 9, 1)
BUDAPEST = ZoneInfo("Europe/Budapest")
BOOKING_QUERY = '{"booking confirmation" "reservation confirmation" itinerary "e-ticket" ticket cancellation "schedule change"}'


def literal_markdown(text: str) -> str:
    """Keep uploaded filenames and extracted IDs from becoming Markdown links."""
    return re.sub(r"([\\`*_{\[\]<>#!|])", r"\\\1", text)


def clear_session():
    version = st.session_state.get("input_version", 0) + 1
    st.session_state.clear()
    st.session_state.input_version = version


def store_email(key, name, text, client):
    st.session_state.email_results[key] = (name, text, extract_email_text(text, client))


def extract_files(samples, uploads):
    inputs = [(name, SAMPLE_DIR / name) for name in samples] + [(upload.name, upload) for upload in uploads]
    errors = []
    try:
        client = GeminiClient()
    except ValueError as error:
        return [str(error)]
    for name, source in inputs:
        try:
            content = source.read_bytes() if isinstance(source, Path) else source.getvalue()
            key = sha256(content).hexdigest()
            if key not in st.session_state.email_results:
                with st.spinner(f"Processing {literal_markdown(name)}…", show_time=True):
                    store_email(key, name, content.decode("utf-8-sig"), client)
        except UnicodeDecodeError:
            errors.append(f"{name} · Save as UTF-8 text and try again.")
        except GeminiRateLimitError as error:
            errors.append(str(error))
            break
        except (OSError, ValueError) as error:
            errors.append(f"{name} · {error}")
    return errors


def gmail_start_date(selected_date: date) -> date:
    return selected_date - timedelta(weeks=2)


def gmail_query(selected_date: date) -> str:
    # Gmail interprets textual date boundaries in Pacific time. Use Budapest midnights.
    start = datetime.combine(gmail_start_date(selected_date), time.min, BUDAPEST)
    end = datetime.combine(selected_date + timedelta(days=1), time.min, BUDAPEST)
    return f"after:{int(start.timestamp()) - 1} before:{int(end.timestamp())} {BOOKING_QUERY}"


def unchecked_ids(scan, emails):
    return [message_id for message_id in scan["ids"] if f"gmail:{message_id}" not in emails]


def scan_gmail(selected_date):
    state = st.session_state
    try:
        gmail = open_gmail()
        scan = state.get("gmail_scan")
        if scan is None or not unchecked_ids(scan, state.email_results):
            with st.spinner("Finding booking emails…"):
                query = gmail_query(selected_date)
                message_ids, token = gmail.search_emails(query)
                while token:
                    page, token = gmail.search_emails(query, token)
                    message_ids.extend(page)
                scan = {"ids": list(dict.fromkeys(message_ids)), "errors": {}}
            state.gmail_scan = scan
        pending = unchecked_ids(scan, state.email_results)
        if not pending:
            return
        client = GeminiClient(request_interval=6)
    except (GmailError, ValueError) as error:
        st.error(literal_markdown(str(error)))
        return

    progress = st.empty()
    for index, message_id in enumerate(pending, start=1):
        progress.text(f"Checking email {index} of {len(pending)}…")
        try:
            text = gmail.read_email(message_id)
        except GmailError as error:
            scan["errors"][message_id] = (error.subject, f"Gmail read failed · {error}")
            continue
        try:
            store_email(f"gmail:{message_id}", message_id, text, client)
        except ValueError as error:
            headers = text.partition("\n\n")[0].splitlines()
            subject = next((line.removeprefix("Subject: ") for line in headers if line.startswith("Subject: ")), None)
            scan["errors"][message_id] = (subject, f"Extraction failed · {error}")
            if isinstance(error, GeminiRateLimitError):
                st.warning(literal_markdown(str(error)))
                break
        else:
            scan["errors"].pop(message_id, None)
    progress.empty()


def show_gmail(selected_date):
    state = st.session_state
    scan = state.get("gmail_scan")
    if scan is not None and any(not isinstance(message_id, str) for message_id in scan["ids"]):
        state.pop("gmail_scan", None)

    connect_label = "Reconnect Gmail" if TOKEN_FILE.is_file() else "Connect Gmail"
    if st.button(connect_label, help="Use this for first-time access, expired access, or switching accounts."):
        try:
            with st.spinner("Waiting for Google authorization…"):
                open_gmail(authorize=True)
        except GmailError as error:
            st.error(str(error))
        else:
            state.pop("gmail_scan", None)
            state.email_results = {
                key: email for key, email in state.email_results.items() if not key.startswith("gmail:")
            }
            st.success("Gmail connected with read-only access.")

    find_button = st.empty()
    if state.pop("find_weekend_travel", False) and selected_date:
        scan_gmail(selected_date)
    scan = state.get("gmail_scan")
    remaining = len(unchecked_ids(scan, state.email_results)) if scan is not None else 0
    find_button.button(
        "Retry" if remaining else "Find weekend travel",
        key="find_weekend_travel_button", type="primary", disabled=selected_date is None,
        on_click=state.update, args=({"find_weekend_travel": True},),
    )
    if scan is not None:
        total = len(scan["ids"])
        st.caption(f"{total - remaining} of {total} Gmail candidates checked.")
        if remaining:
            st.warning("Some candidate emails could not be checked. Click Retry to try again.")
        return st.container()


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
        scan = st.session_state.gmail_scan
        st.caption(f"Candidates Gmail returned for emails received {gmail_start_date(selected_date):%d %b} "
                   f"through {selected_date:%d %b %Y}.")
        if not scan["ids"]:
            st.text("Gmail returned no candidates.")
        for index, message_id in enumerate(scan["ids"], start=1):
            subject, outcome = scan["errors"].get(message_id) or outcomes.get(message_id, (None, "Pending check"))
            st.text(f"{subject or f'Candidate {index} (subject unavailable)'}\n{outcome}")


def show_emails(selected_date=None, weekend_start=None, scan_details=None):
    extractions = {key: result for key, (_, _, result) in st.session_state.email_results.items()}
    grouped = {key: booking_records(key, result) for key, result in extractions.items()}
    bookings = [booking for group in grouped.values() for booking in group]
    issues = booking_issues(bookings, extractions)
    undated = False
    outcomes = {}
    manual_review = set()
    if weekend_start is not None:
        weekend_end = weekend_start + timedelta(days=2)
        for key, group in grouped.items():
            grouped[key] = []
            result = extractions[key]
            source = result.metadata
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
            if not has_dated_booking and result.facts.status in {BookingStatus.CANCELLED, BookingStatus.SCHEDULE_CHANGED}:
                manual_review.add(key)
            if scan_details is not None and source.gmail_message_id:
                matches = grouped[key]
                if matches:
                    outcome = f"In booking review · {len(matches)} of {len(group)} bookings overlap this weekend"
                elif result.facts.booking_type == BookingType.UNRELATED:
                    outcome = "Classified as unrelated"
                elif key in manual_review:
                    outcome = "Undated notice · review the original email"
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
    visible_emails = [(key, entry) for key, entry in st.session_state.email_results.items()
                      if not weekend_start or grouped[key] or key in manual_review]
    for index, (key, (name, original, _)) in enumerate(visible_emails, start=1):
        result = extractions[key]
        metadata = result.metadata
        from_gmail = bool(metadata.gmail_message_id)
        st.subheader(f"Source Email {index}")
        show_source(metadata, "No subject" if from_gmail else name)
        if not grouped[key]:
            status = result.facts.status.value.replace("_", " ").capitalize()
            st.text(status)
        if key in manual_review:
            st.warning("Review this notice against the original booking.")
        elif result.facts.status == BookingStatus.SCHEDULE_CHANGED and not any(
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
    return prepare_form(selected, issues)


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
    st.session_state.setdefault("email_results", {})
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
            for key in ("gmail_scan", "file_errors"):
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
                st.session_state.file_errors = extract_files(samples, uploads)
            for error in st.session_state.get("file_errors", []):
                st.warning(literal_markdown(error))
        st.button("Clear session", on_click=clear_session,
                  help="Reset the date, selections, results, and draft edits in this session. Gmail stays connected.")
        suggestions, notes = show_emails(selected_date, weekend_start, scan_details)
    with st.container(horizontal=True, horizontal_alignment="center"), st.container(
        border=True, width=760, key="ait-form-preview",
    ):
        show_form(suggestions, notes)


if __name__ == "__main__":
    main()
