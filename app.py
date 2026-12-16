"""Local Streamlit interface for reviewing saved emails and drafting the AIT form."""

from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import quote

import streamlit as st

from travel_form.extraction import extract_email_text
from travel_form.form_preparation import (
    DATE_FIELDS, MODE_LABELS, QUESTIONS, SUGGESTED_FIELDS, Booking,
    booking_issues, booking_records, format_answers, format_datetime, parse_datetime, prepare_form,
)
from travel_form.ollama import OllamaClient, OllamaError
from travel_form.schemas import (
    AITTravelForm, AccommodationBooking, BookingStatus, EmailExtraction, EmailMetadata,
    TransportationChoice, TransportMode, WeekendPlan,
)


SAMPLE_DIR = Path(__file__).resolve().parent / "data/sample_emails"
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


def extract_files(samples, uploads):
    """Retain successful files and retry only incomplete ones on the next click."""
    inputs = [(name, SAMPLE_DIR / name) for name in samples]
    inputs.extend((upload.name, upload) for upload in uploads)
    client = OllamaClient()
    failures = []
    total = len(inputs)
    activity = st.status("Preparing emails…", state="running")
    progress = st.progress(0, text=f"0 of {total} emails finished")
    for index, (name, source) in enumerate(inputs, start=1):
        activity.update(label=f"Processing email {index} of {total}…")
        try:
            content = source.read_bytes() if isinstance(source, Path) else source.getvalue()
            key = sha256(content).hexdigest()
            if key not in st.session_state.emails:
                text = content.decode("utf-8-sig")
                progress.progress((index - 1) / total, text=f"Email {index} of {total} · Checking for a booking…")
                details_started = partial(
                    progress.progress, (index - 0.5) / total,
                    text=f"Email {index} of {total} · Extracting booking details…",
                )
                with st.spinner("Ollama is running…", show_time=True):
                    result = extract_email_text(text, client, on_details_started=details_started)
                st.session_state.emails[key] = (name, text, result.model_dump_json())
        except UnicodeDecodeError:
            failures.append(f"{name} · Save this file as UTF-8 text and try again.")
        except (OSError, ValueError, OllamaError) as error:
            failures.append(f"{name} · {error}")
        progress.progress(index / total, text=f"{index} of {total} emails finished")
    activity.update(
        label=f"Extraction finished · {len(failures)} of {total} failed" if failures else "Extraction finished",
        state="error" if failures else "complete",
    )
    st.session_state.failures = failures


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


def show_booking(booking: Booking, issues: list[str]):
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
        if booking.selectable:
            st.checkbox("Include in this trip", key=f"select:{booking.key}")


def show_emails():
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
    st.header("Review bookings")
    if not extractions:
        st.info("Extract an email to review its bookings here.")
    else:
        st.write("Check the extracted details against the source email, then select the legs and stays that belong to this trip.")
    for key, (name, original, _) in st.session_state.emails.items():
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
            show_booking(booking, issues.get(booking.key, []))
        with st.expander("Original email"):
            if not grouped[key]:
                show_source(result.metadata)
            st.text(f"Source email ID · {result.metadata.email_id}")
            st.code(original, language=None, wrap_lines=True)

    selected = [
        booking for booking in bookings
        if booking.selectable and st.session_state.get(f"select:{booking.key}", False)
    ]
    return prepare_form(selected, issues)


def keep_edit(field: str):
    st.session_state.edits[field] = st.session_state[f"answer:{field}"]


def reset_suggestions():
    for field in SUGGESTED_FIELDS:
        st.session_state.edits.pop(field, None)


def answer_widget(field: str, widget, fallback, **kwargs):
    key = f"answer:{field}"
    value = st.session_state.edits.get(field, fallback)
    if field == "weekend_plan" and value is not None:
        value = WeekendPlan(value)
    elif field == "transportation_methods":
        value = [TransportMode(mode) for mode in value]
    st.session_state[key] = value
    return widget(
        QUESTIONS.get(field, "Specify other transportation"), key=key,
        on_change=keep_edit, args=(field,), **kwargs,
    )


def optional_text(value: str) -> str | None:
    return value.strip() or None


def show_form(suggestions: AITTravelForm, notes: list[str]):
    st.header("Edit travel form")
    for note in notes:
        st.warning(literal_markdown(note))
    st.button("Reset suggestions", on_click=reset_suggestions)
    name = answer_widget("name", st.text_input, "")
    weekend_plan = answer_widget(
        "weekend_plan", st.radio, None, options=list(WeekendPlan),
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
        labels = [QUESTIONS.get(field, "Specify other transportation") for field in missing]
        st.info("Required answers to complete · " + " · ".join(labels))
    if not missing and not invalid_dates:
        answers = format_answers(form)
        st.code(answers, language=None, wrap_lines=True)
        st.download_button(
            "Download answers", answers, "ait-travel-answers.txt", "text/plain", on_click="ignore",
        )


def main():
    st.set_page_config(page_title="AIT Travel Form Assistant", layout="centered")
    st.session_state.setdefault("emails", {})
    st.session_state.setdefault("failures", [])
    st.session_state.setdefault("edits", {})
    version = st.session_state.get("input_version", 0)

    st.title("AIT Travel Form Assistant")
    st.header("Add emails")
    with st.container(border=True):
        samples = st.multiselect("Choose sample emails", sorted(path.name for path in SAMPLE_DIR.glob("*.txt")),
                                 key=f"samples:{version}")
        uploads = st.file_uploader("Upload saved emails", type=["txt"], accept_multiple_files=True,
                                   key=f"uploads:{version}")
        if st.button("Extract bookings", type="primary", disabled=not (samples or uploads)):
            extract_files(samples, uploads)
        st.button("Clear session", on_click=clear_session)
    for failure in st.session_state.failures:
        st.error(literal_markdown(failure))

    suggestions, notes = show_emails()
    show_form(suggestions, notes)


if __name__ == "__main__":
    main()
