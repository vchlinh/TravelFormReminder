from contextlib import contextmanager
from datetime import date
from pathlib import Path
from runpy import run_path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from travel_form import schemas
from travel_form.extraction import GeminiClient
from travel_form.schemas import BookingRelevance, EmailExtraction, EmailFacts, WeekendPlan


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(("serialized", "stale_schema"), [(True, False), (False, False), (True, True)])
def test_cancelled_accommodation_survives_schema_reload(serialized, stale_schema, monkeypatch):
    # A separate load creates distinct Pydantic classes, like a Streamlit reload.
    previous = run_path(str(ROOT / "travel_form/schemas.py"))

    class PreviousMetadata(previous["Schema"]):
        email_id: str
        subject: str | None = None
        sender: str | None = None
        received: str | None = None

    class PreviousExtraction(previous["EmailExtraction"]):
        metadata: PreviousMetadata
        evidence: list[dict[str, str]]

    saved = PreviousExtraction.model_validate_json("""
        {
          "metadata": {"email_id": "sample_009", "subject": "Your reservation has been cancelled"},
          "facts": {
            "booking_type": "accommodation", "status": "cancelled",
            "accommodations": [{"name": "Central City Hostel", "city": "Vienna"}]
          },
          "evidence": [{
            "field": "accommodations[0].name", "source_email_id": "sample_009",
            "excerpt": "Central City Hostel", "status": "matched"
          }]
        }
    """)
    assert not isinstance(saved, EmailExtraction)
    if stale_schema:
        # A stale schema module supplies a consistent set of booking types to the app.
        class StaleExtraction(EmailExtraction):
            metadata: PreviousMetadata
            evidence: list[dict[str, str]]

        monkeypatch.setattr(schemas, "EmailExtraction", StaleExtraction)
        monkeypatch.setattr(schemas, "EmailMetadata", PreviousMetadata)

    app = AppTest.from_file(str(ROOT / "app.py"))
    original = (ROOT / "data/sample_emails/email_09.txt").read_text(encoding="utf-8")
    if serialized:
        saved = saved.model_dump_json()
    app.session_state["emails"] = {"saved": ("email_09.txt", original, saved)}
    app.session_state["edits"] = {
        "name": "Alex",
        "weekend_plan": previous["WeekendPlan"].TRAVELING,
        "transportation_methods": [previous["TransportMode"].TRAIN],
    }

    for _ in range(2):
        app.run()
        assert not app.exception
        assert any("Central City Hostel" in item.value for item in app.markdown)
        assert not app.checkbox
        assert app.radio(key="answer:weekend_plan").value is WeekendPlan.TRAVELING
        assert app.text_input(key="answer:name").value == "Alex"

    name, source, serialized = app.session_state["emails"]["saved"]
    assert name == "email_09.txt" and source == original
    if stale_schema:
        assert serialized == saved
        monkeypatch.undo()
        app.run()
        assert not app.exception
        assert app.text_input(key="answer:name").value == "Alex"
        _, _, serialized = app.session_state["emails"]["saved"]
    assert EmailExtraction.model_validate_json(serialized).facts.accommodations[0].name == "Central City Hostel"
    assert not app.get("link_button")


def test_booking_card_shows_source_metadata_without_gmail_ids_or_links():
    saved = EmailExtraction.model_validate_json("""
        {
          "metadata": {
            "email_id": "saved-1", "subject": "Your reservation", "sender": "hotel@example.com",
            "received": "2026-12-10T10:30:00+01:00", "gmail_message_id": "18fd3a9ba9c80872"
          },
          "facts": {
            "booking_type": "accommodation", "status": "confirmed",
            "accommodations": [{"name": "Central City Hostel", "city": "Vienna", "address": "7 Example Street",
                                "check_in_date": "2026-12-10"}]
          }
        }
    """)
    app = AppTest.from_file(str(ROOT / "app.py"))
    original = "Gmail Message ID: 18fd3a9ba9c80872\nSubject: Your reservation\n\nOriginal booking text"
    app.session_state["emails"] = {"saved": ("Gmail · 18fd3a9ba9c80872", original, saved.model_dump_json())}
    app.run()

    assert not app.exception
    assert {item.value for item in app.text} >= {
        "Subject · Your reservation", "From · hotel@example.com",
        "Received · 2026-12-10 10:30:00+01:00",
    }
    assert not app.get("link_button")
    assert any(heading.value == "Source Email 1" for heading in app.subheader)
    assert sum(expander.label == "Original email" for expander in app.expander) == 1
    assert app.code[0].value == "Subject: Your reservation\n\nOriginal booking text"
    assert any("Check-in" in item.value and "2026-12-10" in item.value for item in app.markdown)
    assert all("7 Example Street" not in item.value for item in app.markdown)
    assert all("No matching quote" not in item.value for item in app.markdown)


def test_selecting_a_booking_fills_the_editable_travel_draft():
    saved = EmailExtraction.model_validate_json('''{
      "metadata": {"email_id": "sample", "sender": "Alex Kim <alex.kim@gmail.com>"},
      "facts": {"booking_type": "transportation", "status": "confirmed", "transportation": [{
        "departure_city": "Budapest", "arrival_city": "Venice", "departure_date": "2026-10-25",
        "departure_time": "05:55", "arrival_time": "07:15", "mode": "plane", "service_number": "FR 629"
      }]}
    }''')
    app = AppTest.from_file(str(ROOT / "app.py"))
    app.session_state["emails"] = {"sample": ("sample.txt", "Flight to Venice", saved.model_dump_json())}
    app.run()
    assert app.text_input(key="answer:name").value == "Linh Vu"
    assert app.radio(key="answer:weekend_plan").value is None
    assert all(item.value != "Form updated" for item in app.success)

    def fields_with_required_labels():
        return {
            widget.key for widget in [*app.text_input, *app.text_area, *app.radio, *app.multiselect]
            if widget.label.endswith(" :small[:red[Required]]")
        }

    assert not fields_with_required_labels()
    app.date_input[0].set_value(date(2026, 10, 23)).run()

    assert not app.exception
    assert [item.value for item in app.success].count("Form updated") == 1
    assert all("Review incomplete transportation details" not in text.value for text in app.warning)
    assert app.radio(key="answer:weekend_plan").value is WeekendPlan.TRAVELING
    assert app.text_input(key="answer:departure_from_budapest").value == "10/25/2026 05:55 AM"
    assert app.text_area(key="answer:transportation_numbers").value == "Budapest - Venice · FR 629"
    assert not app.text_input(key="answer:return_to_budapest").value
    assert app.text_area(key="answer:companions").value == "Alex Kim"
    assert fields_with_required_labels() == {
        "answer:accommodations", "answer:return_to_budapest",
    }

    app.text_input(key="answer:name").set_value("Alex").run()
    app.text_input(key="answer:return_to_budapest").set_value("10/25/2026 09:00 AM").run()
    assert fields_with_required_labels() == {"answer:accommodations"}

    app.text_area(key="answer:companions").set_value("Sam Lee").run()
    assert app.text_area(key="answer:companions").value == "Sam Lee"

    app.radio(key="answer:weekend_plan").set_value(WeekendPlan.STAYING).run()
    assert app.radio(key="answer:weekend_plan").value is WeekendPlan.STAYING
    assert not app.text_area
    assert not fields_with_required_labels()
    assert app.get("download_button")


def test_manually_started_form_has_no_required_labels():
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    assert [heading.value for heading in app.sidebar.subheader] == ["AIT Travel Form Assistant"]
    assert len(app.sidebar.date_input) == 1
    assert not app.main.date_input
    assert app.text_input(key="answer:name").value == "Linh Vu"
    assert not app.toggle(key="show_copyable_answers").value
    assert not app.code
    layout, preview, *_ = app.main.get("flex_container")
    assert layout.proto.flex_container.justify == layout.proto.flex_container.JUSTIFY_CENTER
    assert preview.proto.id.endswith("-ait-form-preview")
    assert preview.proto.flex_container.border
    assert preview.proto.width_config.pixel_width == 760
    assert all(button.label != "Reset suggestions" for button in app.button)

    app.radio(key="answer:weekend_plan").set_value(WeekendPlan.TRAVELING).run()
    assert all(":red[Required]" not in widget.label for widget in [*app.text_input, *app.text_area, *app.multiselect])
    assert not app.get("download_button")
    assert all("Required answers to complete" not in item.value for item in app.info)

    app.text_input(key="answer:name").set_value("Alex").run()
    app.radio(key="answer:weekend_plan").set_value(WeekendPlan.STAYING).run()
    assert not app.get("html")
    assert app.get("download_button")
    assert not app.code
    elements = list(app)
    assert next(i for i, element in enumerate(elements) if element.type == "download_button") < elements.index(
        app.toggle(key="show_copyable_answers")
    )
    app.toggle(key="show_copyable_answers").set_value(True).run()
    assert app.code[0].value == "Alex\n\nI am staying in Budapest"
    app.toggle(key="show_copyable_answers").set_value(False).run()
    assert not app.code


def test_one_timed_spinner_wraps_each_email(monkeypatch):
    events = []
    spinner = st.spinner

    @contextmanager
    def track_spinner(text, *, show_time=False):
        events.append((text, show_time))
        with spinner(text, show_time=show_time):
            yield
        events.append("finished")

    def extract(self, prompt, content, schema):
        events.append(schema)
        if schema is BookingRelevance:
            return BookingRelevance(has_specific_booking=True)
        return EmailFacts(booking_type=schemas.BookingType.TRANSPORTATION, status=schemas.BookingStatus.CONFIRMED)

    monkeypatch.setattr(st, "spinner", track_spinner)
    monkeypatch.setattr(GeminiClient, "__init__", lambda self: None)
    monkeypatch.setattr(GeminiClient, "extract", extract)
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    app.date_input[0].set_value(date(2026, 11, 20)).run()
    app.multiselect[0].set_value(["email_01.txt", "email_02.txt"]).run()
    next(button for button in app.button if button.label == "Extract bookings").click().run()

    assert not app.exception
    assert not app.get("progress")
    assert events == [
        ("Processing email 1 of 2…", True), BookingRelevance, EmailFacts, "finished",
        ("Processing email 2 of 2…", True), BookingRelevance, EmailFacts, "finished",
    ]
