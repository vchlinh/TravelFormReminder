import json
from datetime import date, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from travel_form import extraction
from travel_form.extraction import extract_email, parse_email, read_email
from travel_form.ollama import OllamaClient
from travel_form.schemas import AITTravelForm, BookingRelevance, EmailFacts, WeekendPlan


SAMPLES = Path(__file__).resolve().parents[1] / "data/sample_emails"


def test_invalid_date_is_rejected():
    with pytest.raises(ValidationError, match="check_in_date"):
        EmailFacts.model_validate_json(
            '{"booking_type":"accommodation","status":"confirmed",'
            '"accommodations":[{"check_in_date":"2026-02-31"}]}'
        )


def test_missing_details_and_iso_normalization():
    facts = EmailFacts.model_validate_json(
        '{"booking_type":"transportation","status":"confirmed","transportation":'
        '[{"departure_date":"2026-10-25","departure_time":"05:55"}]}'
    )
    segment = facts.transportation[0]
    assert segment.departure_date == date(2026, 10, 25)
    assert segment.departure_time == time(5, 55)
    assert segment.arrival_date is None
    assert segment.service_number is None
    assert facts.accommodations == []


def test_form_required_fields_depend_on_weekend_plans():
    staying = AITTravelForm(name="Student A", weekend_plan=WeekendPlan.STAYING)
    assert staying.missing_required_fields() == []
    traveling = AITTravelForm(name="Student A", weekend_plan=WeekendPlan.TRAVELING)
    assert len(traveling.missing_required_fields()) == 6


def test_source_metadata_comes_from_headers(tmp_path):
    path = tmp_path / "saved.txt"
    path.write_text(
        "Email ID: original-123\nSubject: Booking Confirmation\n"
        "From: reservations@example.com\nReceived: 2026-09-10T10:05:00+02:00\n"
        "Gmail Message ID: 18fd3a9ba9c80872\n\nProperty: Riverside Hotel\n",
        encoding="utf-8",
    )
    client = Mock(spec=OllamaClient)
    facts = EmailFacts.model_validate_json(json.dumps({
        "booking_type": "accommodation", "status": "confirmed",
        "accommodations": [{"name": "Riverside Hotel"}],
    }))
    client.extract.side_effect = [BookingRelevance(has_specific_booking=True), facts]
    result = extract_email(path, client)
    assert result.metadata.model_dump(mode="json") == {
        "email_id": "original-123", "subject": "Booking Confirmation",
        "sender": "reservations@example.com", "received": "2026-09-10T10:05:00+02:00",
        "gmail_message_id": "18fd3a9ba9c80872",
    }
    assert client.extract.call_args.args[1] == (
        "Subject: Booking Confirmation\n\nBody:\nProperty: Riverside Hotel\n"
    )
    assert result.facts.accommodations[0].name == "Riverside Hotel"
    assert set(result.model_dump()) == {"metadata", "facts"}


def test_gmail_id_is_explicit_and_can_identify_a_saved_email():
    gmail, _ = parse_email("Gmail-Message-ID: 18fd3a9ba9c80872\n\nBooking confirmed")
    assert gmail.email_id == gmail.gmail_message_id == "18fd3a9ba9c80872"
    standard, _ = parse_email("Message-ID: <reservation@example.com>\n\nBooking confirmed")
    assert standard.email_id == "<reservation@example.com>"
    assert standard.gmail_message_id is None


def test_model_cannot_supply_provenance_fields():
    with pytest.raises(ValidationError, match="source_email_id"):
        EmailFacts.model_validate_json(
            '{"booking_type":"accommodation","status":"confirmed","source_email_id":"fake"}'
        )


@pytest.mark.parametrize(("filename", "payload", "expected"), [
    ("email_08.txt", '{"booking_type":"unrelated","status":"not_applicable"}', "not_applicable"),
    ("email_09.txt", '{"booking_type":"accommodation","status":"cancelled",'
     '"booking_references":["CANCEL123"]}', "cancelled"),
])
def test_pipeline_preserves_classification(filename, payload, expected):
    client = Mock(spec=OllamaClient)
    client.extract.side_effect = [
        BookingRelevance(has_specific_booking=expected != "not_applicable"),
        EmailFacts.model_validate_json(payload),
    ]
    result = extract_email(SAMPLES / filename, client)
    assert result.facts.status.value == expected


def test_unrelated_email_cannot_carry_booking_details():
    with pytest.raises(ValidationError, match="Unrelated emails"):
        EmailFacts.model_validate_json(
            '{"booking_type":"unrelated","status":"not_applicable",'
            '"transportation":[{"departure_city":"Budapest"}]}'
        )


def test_metadata_preserves_offset_and_missing_timezone():
    with_offset, _ = read_email(SAMPLES / "email_03.txt")
    without_offset, _ = read_email(SAMPLES / "email_07.txt")
    assert with_offset.received.isoformat() == "2026-09-29T10:44:48+02:00"
    assert without_offset.received.tzinfo is None


def test_promotions_skip_booking_extraction():
    client = Mock(spec=OllamaClient)
    client.extract.return_value = BookingRelevance(has_specific_booking=False)
    result = extract_email(SAMPLES / "email_08.txt", client)
    assert result.facts.booking_type.value == "unrelated"
    assert result.facts.status.value == "not_applicable"
    assert client.extract.call_count == 1


def test_transportation_time_cannot_have_a_guessed_offset():
    with pytest.raises(ValidationError, match="timezone-free"):
        EmailFacts.model_validate_json(
            '{"booking_type":"transportation","status":"confirmed",'
            '"transportation":[{"departure_time":"06:45:00-03:00"}]}'
        )


def test_gemini_requires_a_key(monkeypatch):
    monkeypatch.setattr(extraction, "load_dotenv", lambda _: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        extraction.GeminiClient()


@pytest.mark.parametrize("content", ['{"has_specific_booking":true}', '{"has_specific_booking":"true"}'])
def test_gemini_requests_and_validates_the_output_schema(monkeypatch, content):
    monkeypatch.setattr(extraction, "load_dotenv", lambda _: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    factory = Mock()
    monkeypatch.setattr(extraction, "OpenAI", factory)
    create = factory.return_value.chat.completions.create
    create.return_value = SimpleNamespace(choices=[SimpleNamespace(
        finish_reason="stop", message=SimpleNamespace(content=content),
    )])
    client = extraction.GeminiClient()

    if content == '{"has_specific_booking":true}':
        assert client.extract("Classify the booking", "Test email", BookingRelevance).has_specific_booking
    else:
        with pytest.raises(ValueError, match="invalid BookingRelevance JSON"):
            client.extract("Classify the booking", "Test email", BookingRelevance)

    request = create.call_args.kwargs
    assert request["model"] == "test-model"
    assert request["response_format"]["json_schema"]["schema"] == BookingRelevance.model_json_schema()
    assert request["messages"][1] == {"role": "user", "content": "Test email"}
