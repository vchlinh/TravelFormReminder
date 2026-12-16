"""Local Streamlit interface for reviewing saved emails and drafting the AIT form."""

from collections import Counter
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo

import streamlit as st

from travel_form.extraction import GeminiClient, GeminiRateLimitError, extract_email_text
from travel_form.form_preparation import (
    DATE_FIELDS, MODE_LABELS, QUESTIONS, Booking,
    booking_issues, booking_records, format_answers, format_datetime, parse_datetime, prepare_form,
)
from travel_form.gmail import GmailError, open_gmail
from travel_form.schemas import (
    AITTravelForm, AccommodationBooking, BookingStatus, EmailExtraction, EmailMetadata,
    TransportationChoice, TransportMode, WeekendPlan,
)


SAMPLE_DIR = Path(__file__).resolve().parent / "data/sample_emails"
GMAIL_START = date(2026, 9, 1)
GMAIL_BATCH_SIZE = 5
BUDAPEST = ZoneInfo("Europe/Budapest")
BOOKING_QUERY = '{"booking confirmation" "reservation confirmation" itinerary "e-ticket" ticket cancellation "schedule change"}'
LEG_FIELDS = {
    "departure_city": "Departure city", "departure_location": "Departure station or airport",
    "departure_date": "Departure date", "departure_time": "Departure time",
    "arrival_city": "Arrival city", "arrival_location": "Arrival station or airport",
    "arrival_date": "Arrival date", "arrival_time": "Arrival time",
    "mode": "Transportation", "operator": "Operator", "service_number": "Service number",
}
STAY_FIELDS = {
    "name": "Property", "city": "City", "country": "Country", "address": "Address",
    "check_in_date": "Check-in date", "check_out_date": "Check-out date",
    "phone": "Phone", "email": "Email", "guest_count": "Guests",
}


def literal_markdown(text: str) -> str:
    """Keep uploaded filenames and extracted IDs from becoming Markdown links."""
    return re.sub(r"([\\`*_{\[\]<>#!|])", r"\\\1", text)


def clear_session():
    version = st.session_state.get("input_version", 0) + 1
    st.session_state.clear()
    st.session_state.input_version = version


def extract_files(samples, uploads, gmail_inputs=(), failures=None, *, client=None):
    """Retain successful files and retry only incomplete ones on the next click."""
    inputs = [(name, SAMPLE_DIR / name) for name in samples]
    inputs.extend((upload.name, upload) for upload in uploads)
    inputs.extend(gmail_inputs)
    failures = list(failures or [])
    if inputs and client is None:
        try:
            client = GeminiClient()
        except ValueError as error:
            st.session_state.failures = [*failures, str(error)]
            return False
    total = len(inputs) + len(failures)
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
            failures.append(f"{name} · Save this file as UTF-8 text and try again.")
        except GeminiRateLimitError as error:
            st.session_state.failures = [*failures, str(error)]
            return None
        except (OSError, ValueError) as error:
            failures.append(f"{name} · {error}")
    if failures:
        st.error(f"Batch finished · {len(failures)} of {total} failed")
    else:
        st.success("Batch finished")
    st.session_state.failures = failures
    return not failures


def show_failures(failures):
    for reason, count in Counter(failure.rsplit(" · ", 1)[-1] for failure in failures).items():
        st.error(literal_markdown(f"{count} × {reason}" if count > 1 else reason))


def read_gmail_selection(selected, results):
    cache = st.session_state.setdefault("gmail_bodies", {})
    failures = []
    missing = [message_id for message_id in selected if message_id not in cache]
    if missing:
        try:
            gmail = open_gmail()
        except GmailError as error:
            failures.extend(f"{results[message_id].subject or message_id} · {error}" for message_id in missing)
        else:
            with st.spinner("Reading selected Gmail emails…", show_time=True):
                for message_id in missing:
                    try:
                        cache[message_id] = gmail.read_email(message_id)
                    except GmailError as error:
                        failures.append(f"{results[message_id].subject or message_id} · {error}")
    inputs = [
        (f"Gmail · {results[message_id].subject or message_id}", cache[message_id].encode("utf-8"))
        for message_id in selected if message_id in cache
    ]
    return inputs, failures


def gmail_start_date(selected_date: date) -> date:
    return selected_date - timedelta(weeks=2)


def gmail_query(keywords: str, selected_date: date) -> str:
    # Gmail interprets textual date boundaries in Pacific time. Use Budapest midnights.
    start = datetime.combine(gmail_start_date(selected_date), time.min, BUDAPEST)
    end = datetime.combine(selected_date + timedelta(days=1), time.min, BUDAPEST)
    return f"after:{int(start.timestamp()) - 1} before:{int(end.timestamp())} {keywords.strip() or BOOKING_QUERY}"


def show_gmail(version, selected_date):
    state = st.session_state
    selection_key = f"gmail_selection:{version}"

    def load_page(query, page_token=None):
        try:
            with st.spinner("Searching Gmail…"):
                rows, next_page = open_gmail().search_emails(query, page_token)
        except GmailError as error:
            st.error(str(error))
            return
        if page_token is None:
            state.gmail_results = {}
            state.gmail_query_used = query.strip()
            state.pop(selection_key, None)
            state.pop("gmail_previews", None)
        state.gmail_results.update({email.email_id: email for email in rows})
        state.gmail_next_page = next_page

    if st.button("Connect Gmail", help="Authorize or reconnect in your browser."):
        try:
            with st.spinner("Waiting for Google authorization…"):
                open_gmail(authorize=True)
        except GmailError as error:
            st.error(str(error))
        else:
            for key in ("gmail_results", "gmail_next_page", "gmail_bodies", "gmail_previews", selection_key):
                state.pop(key, None)
            state.pop("checked_gmail_date", None)
            state.pop("gmail_weekend_scan", None)
            st.success("Gmail connected with read-only access.")

    with st.form(f"gmail_search:{version}"):
        keywords = st.text_input("Gmail search", value=BOOKING_QUERY)
        find = st.form_submit_button("Find weekend travel", type="primary", disabled=selected_date is None)
        search = st.form_submit_button("Search Gmail", disabled=selected_date is None)
    if find and selected_date:
        state.pop("checked_gmail_date", None)
        state.pop("gmail_weekend_scan", None)
        try:
            with st.spinner("Finding booking emails…"):
                gmail = open_gmail()
                query = gmail_query(keywords, selected_date)
                rows, token = gmail.search_emails(query, headers=False)
                results = {email.email_id: email for email in rows}
                while token:
                    rows, token = gmail.search_emails(query, token, headers=False)
                    results.update({email.email_id: email for email in rows})
        except GmailError as error:
            st.error(str(error))
        else:
            state.gmail_weekend_scan = {"results": results, "offset": 0, "failed": False}
            state.failures = []
    scan = state.get("gmail_weekend_scan")
    if scan is not None:
        results = scan["results"]
        progress = st.empty()
        resume = state.pop("resume_gmail_scan", False)
        if scan["offset"] < len(results) and (find or resume):
            try:
                client = GeminiClient(request_interval=6)
            except ValueError as error:
                state.failures = [str(error)]
            else:
                ids = list(results)
                previous_failures = scan.setdefault("failures", [])
                status = st.empty()
                while (start := scan["offset"]) < len(ids):
                    batch = ids[start:start + GMAIL_BATCH_SIZE]
                    progress.markdown(f"**Checking emails {start + 1}–{start + len(batch)} out of {len(ids)} candidates.**")
                    with status.container():
                        inputs, failures = read_gmail_selection(batch, results)
                        outcome = extract_files([], [], inputs, failures, client=client)
                    if outcome is None:
                        state.failures = previous_failures + state.failures
                        break
                    previous_failures.extend(state.failures)
                    scan["offset"] += len(batch)
                    scan["failed"] |= not outcome
                else:
                    state.failures = previous_failures.copy()
                status.empty()
        if scan["offset"] == len(results):
            if not scan["failed"]:
                state.checked_gmail_date = selected_date
                progress.markdown(f"**Scan complete · {len(results)} candidates checked**")
            else:
                progress.markdown(f"**Scan finished with errors · {len(results)} candidates attempted**")
                st.warning("Some candidates could not be checked. Run Find weekend travel again to retry them.")
        else:
            start = scan["offset"]
            end = min(start + GMAIL_BATCH_SIZE, len(results))
            progress.markdown(f"**Scan paused**\n\nResume with candidates {start + 1}–{end} of {len(results)}.")
            st.button("Continue weekend scan", on_click=state.update, args=({"resume_gmail_scan": True},))
    if search and selected_date:
        load_page(gmail_query(keywords, selected_date))
    if state.get("gmail_next_page") and st.button("Load more Gmail results"):
        load_page(state.gmail_query_used, state.gmail_next_page)

    results = state.get("gmail_results")
    if not results:
        if results is not None:
            st.info("No matching Gmail emails on this page.")
        return

    def search_label(message_id):
        email = results[message_id]
        received = email.received.date().isoformat() if email.received else None
        return " · ".join(part for part in (email.subject or "No subject", email.sender, received) if part)

    selected = st.multiselect("Select Gmail emails", list(results), format_func=search_label, key=selection_key)
    if st.button("Preview selected Gmail emails", disabled=not selected):
        _, failures = read_gmail_selection(selected, results)
        state.gmail_previews = selected
        show_failures(failures)
    for message_id in state.get("gmail_previews", []):
        if message_id in selected and message_id in state.gmail_bodies:
            with st.expander(literal_markdown(search_label(message_id)), expanded=True):
                st.code(state.gmail_bodies[message_id], language=None, wrap_lines=True)
    if st.button("Extract selected Gmail emails", disabled=not selected):
        inputs, failures = read_gmail_selection(selected, results)
        extract_files([], [], inputs, failures)


def plain_value(value) -> str:
    if isinstance(value, TransportMode):
        return MODE_LABELS[value]
    return "—" if value is None else str(value)


def show_source(metadata: EmailMetadata):
    st.text(f"Source email · {metadata.subject or 'No subject'}")
    if metadata.sender:
        st.text(f"From · {metadata.sender}")
    if metadata.received:
        st.text(f"Received · {metadata.received.isoformat(sep=' ')}")
    if gmail_message_id := getattr(metadata, "gmail_message_id", None):
        st.text(f"Gmail message ID · {gmail_message_id}")
        message_id = quote(gmail_message_id, safe="")
        st.link_button("Open in Gmail", f"https://mail.google.com/mail/u/0/#all/{message_id}")


def show_booking(booking: Booking, issues: list[str], weekend_start: date | None = None):
    details = booking.details
    if isinstance(details, AccommodationBooking):
        title = details.name or details.city or "Accommodation"
        fields = STAY_FIELDS
    else:
        title = f"{details.departure_city or 'Unknown'} → {details.arrival_city or 'Unknown'}"
        fields = LEG_FIELDS
    with st.container(border=True):
        st.markdown(f"**{literal_markdown(title)}**")
        email_status = booking.extraction.facts.status
        state = email_status if email_status == BookingStatus.CANCELLED else details.status or email_status
        status = state.value.replace("_", " ").capitalize()
        if getattr(details, "itinerary_version", None):
            status += f" · {details.itinerary_version.capitalize()} itinerary"
        if details.booking_reference:
            status += f" · Reference {details.booking_reference}"
        st.markdown(literal_markdown(status))
        for field, label in fields.items():
            value = getattr(details, field)
            if value is None and field in {
                "operator", "departure_location", "arrival_location", "phone", "email", "guest_count",
            }:
                continue
            line = "— · Missing value" if value is None else plain_value(value)
            st.markdown(f"**{label}** · {literal_markdown(line)}")
        show_source(booking.extraction.metadata)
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


def show_emails(selected_date=None, weekend_start=None):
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
    if weekend_start is not None:
        weekend_end = weekend_start + timedelta(days=2)
        for key, group in grouped.items():
            grouped[key] = []
            source = extractions[key].metadata
            if source.gmail_message_id and source.received:
                received = source.received.astimezone(BUDAPEST).date()
                if not gmail_start_date(selected_date) <= received <= selected_date:
                    continue
            for booking in group:
                start, end = booking_dates(booking)
                if not (start or end):
                    undated |= booking.selectable
                elif (start or end) <= weekend_end and (end or start) >= weekend_start:
                    grouped[key].append(booking)
        bookings = [booking for group in grouped.values() for booking in group]
    st.header("Review bookings")
    if undated:
        st.warning("Some bookings have no travel dates. Check the original emails before confirming your plans.")
    if not extractions:
        st.info("Extract emails to review the bookings here.")
    elif not bookings and weekend_start:
        st.info("No dated bookings found for this weekend.")
    else:
        st.write("Check the details against the source email, then select the legs and stays to fill your travel draft.")
    for key, (name, original, _) in st.session_state.emails.items():
        if weekend_start and not grouped[key]:
            continue
        result = extractions[key]
        st.subheader(literal_markdown(name))
        kind = result.facts.booking_type.value.replace("_", " ").capitalize()
        status = result.facts.status.value.replace("_", " ").capitalize()
        st.text(f"{kind} · {status}")
        if result.facts.booking_references:
            st.text(f"References · {', '.join(result.facts.booking_references)}")
        if result.facts.status == BookingStatus.SCHEDULE_CHANGED and not any(
            booking.selectable for booking in grouped[key]
        ):
            st.warning("The current itinerary is missing. Check the original notice.")
        for booking in grouped[key]:
            show_booking(booking, issues.get(booking.key, []), weekend_start)
        with st.expander("Original email"):
            if not grouped[key]:
                show_source(result.metadata)
            st.text(f"Source email ID · {result.metadata.email_id}")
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


def answer_widget(field: str, widget, fallback, **kwargs):
    key = f"answer:{field}"
    value = st.session_state.edits.get(field, fallback)
    if field == "weekend_plan" and value is not None:
        value = WeekendPlan(value)
    elif field == "transportation_methods":
        value = [TransportMode(mode) for mode in value]
    st.session_state[key] = value
    with st.container(key=f"answer-field-{field}"):
        return widget(
            QUESTIONS.get(field, "Specify other transportation"), key=key,
            on_change=keep_edit, args=(field,), **kwargs,
        )


def optional_text(value: str) -> str | None:
    return value.strip() or None


def show_form(suggestions: AITTravelForm, notes: list[str]):
    st.header("AIT form preview")
    for note in notes:
        st.warning(literal_markdown(note))
    name = answer_widget("name", st.text_input, "")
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
    if missing:
        fields = ", ".join(f".st-key-answer-field-{field.rsplit('.', 1)[-1]}" for field in missing)
        st.html(f"""<style>
            :is({fields}) :is([data-baseweb="input"], [data-baseweb="textarea"],
                                [data-baseweb="select"], [role="radiogroup"]) {{
                outline: 2px solid #b63832;
                outline-offset: -1px;
            }}
        </style>""")
    answers = format_answers(form)
    if answers.strip():
        st.code(answers, language=None, wrap_lines=True)
    if not missing and not invalid_dates:
        st.download_button(
            "Download answers", answers, "ait-travel-answers.txt", "text/plain", on_click="ignore",
        )


def main():
    st.set_page_config(page_title="AIT Travel Form Assistant", layout="wide")
    st.session_state.setdefault("emails", {})
    st.session_state.setdefault("failures", [])
    st.session_state.setdefault("edits", {})
    version = st.session_state.get("input_version", 0)

    st.title("AIT Travel Form Assistant")
    controls, preview = st.columns([1, 2])
    with controls:
        st.header("Add emails")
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
            for key in ("gmail_results", "gmail_next_page", "gmail_previews", "checked_gmail_date", "gmail_weekend_scan", f"gmail_selection:{version}"):
                st.session_state.pop(key, None)
            st.session_state.active_date = selected_date

        st.caption("Extraction sends the candidate emails’ subjects and bodies to Google Gemini.")
        with st.expander("Add from Gmail", expanded=True):
            show_gmail(version, selected_date)
        with st.expander("Sample emails and uploads"):
            samples = st.multiselect("Choose sample emails", sorted(path.name for path in SAMPLE_DIR.glob("*.txt")),
                                     key=f"samples:{version}")
            uploads = st.file_uploader("Upload saved emails", type=["txt"], accept_multiple_files=True,
                                       key=f"uploads:{version}")
            if st.button("Extract bookings", disabled=not (selected_date and (samples or uploads))):
                extract_files(samples, uploads)
        st.button("Clear session", on_click=clear_session)
        show_failures(st.session_state.failures)
        suggestions, notes = show_emails(selected_date, weekend_start)
    with preview, st.container(border=True, key="ait-form-preview"):
        show_form(suggestions, notes)


if __name__ == "__main__":
    main()
