import json
from datetime import date, time
from pathlib import Path
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from travel_form.extraction import extract_email, read_email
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


def test_source_id_and_evidence_statuses(tmp_path):
    path = tmp_path / "saved.txt"
    path.write_text(
        "Email ID: original-123\nSubject: Booking Confirmation\n\n"
        "Property: Riverside Hotel\n\nCity: Bratislava\n",
        encoding="utf-8",
    )
    client = Mock(spec=OllamaClient)
    facts = EmailFacts.model_validate_json(json.dumps({
        "booking_type": "accommodation",
        "status": "confirmed",
        "evidence": [{"fields": ["status"], "excerpt": "Booking Confirmation"}],
        "accommodations": [{
            "name": "Riverside Hotel",
            "city": "Bratislava",
            "country": "Slovakia",
            "evidence": [
                {"fields": ["name", "city"], "excerpt": "Riverside Hotel City: Bratislava"},
                {"fields": ["country"], "excerpt": "Country: Slovakia"},
                {"fields": ["source_email_id"], "excerpt": "Riverside Hotel"},
            ],
        }],
    }))
    client.extract.side_effect = [BookingRelevance(has_specific_booking=True), facts]
    result = extract_email(path, client)
    assert result.metadata.email_id == "original-123"
    assert result.metadata.received is None
    assert all(item.source_email_id == "original-123" for item in result.evidence)
    assert {item.field: item.status for item in result.evidence} == {
        "booking_type": "missing",
        "status": "matched",
        "accommodations[0].name": "matched",
        "accommodations[0].city": "matched",
        "accommodations[0].country": "not_found",
        "accommodations[0].source_email_id": "unknown_field",
    }
    assert "original-123" not in client.extract.call_args.args[1]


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
    client.extract.return_value = BookingRelevance(
        has_specific_booking=False, excerpt="Low fares from Budapest",
    )
    result = extract_email(SAMPLES / "email_08.txt", client)
    assert result.facts.booking_type.value == "unrelated"
    assert result.facts.status.value == "not_applicable"
    assert all(item.status == "matched" for item in result.evidence)
    assert client.extract.call_count == 1


def test_transportation_time_cannot_have_a_guessed_offset():
    with pytest.raises(ValidationError, match="timezone-free"):
        EmailFacts.model_validate_json(
            '{"booking_type":"transportation","status":"confirmed",'
            '"transportation":[{"departure_time":"06:45:00-03:00"}]}'
        )
