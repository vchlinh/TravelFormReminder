from datetime import date, datetime, time

from travel_form.form_preparation import booking_issues, booking_records, format_answers, prepare_form
from travel_form.schemas import (
    AITTravelForm, AccommodationBooking, BookingStatus, BookingType, EmailExtraction,
    EmailFacts, EmailMetadata, TransportationSegment, TransportMode, WeekendPlan,
)


def test_draft_prefills_transport_lodging_and_companion():
    ticket = EmailExtraction(
        metadata=EmailMetadata(email_id="ticket", sender="Alex Kim <akim@school.example>"),
        facts=EmailFacts(
            booking_type=BookingType.TRANSPORTATION, status=BookingStatus.CONFIRMED,
            transportation=[TransportationSegment(
                departure_city="Budapest", arrival_city="Vienna", departure_date=date(2026, 9, 12),
                departure_time=time(10, 5), mode=TransportMode.TRAIN, service_number="RJ 12",
            )],
        ),
    )
    stay = EmailExtraction(
        metadata=EmailMetadata(email_id="stay"),
        facts=EmailFacts(
            booking_type=BookingType.ACCOMMODATION, status=BookingStatus.CONFIRMED,
            accommodations=[AccommodationBooking(name="Example Hotel", city="Vienna")],
        ),
    )
    draft, _ = prepare_form(booking_records("ticket", ticket) + booking_records("stay", stay), {})

    assert draft.weekend_plan == WeekendPlan.TRAVELING
    assert draft.departure_from_budapest == datetime(2026, 9, 12, 10, 5)
    assert draft.return_to_budapest is None
    assert draft.accommodations == "Example Hotel, Vienna"
    assert draft.transportation_numbers == "Budapest - Vienna · RJ 12"
    assert draft.companions == "Alex Kim"


def test_only_a_matching_reference_links_a_cancellation():
    ticket = EmailExtraction(
        metadata=EmailMetadata(email_id="ticket"),
        facts=EmailFacts(
            booking_type=BookingType.TRANSPORTATION, status=BookingStatus.CONFIRMED,
            booking_references=["REFERENCE"],
            transportation=[TransportationSegment(mode=TransportMode.TRAIN)],
        ),
    )
    notice = EmailExtraction(
        metadata=EmailMetadata(email_id="notice"),
        facts=EmailFacts(booking_type=BookingType.TRANSPORTATION, status=BookingStatus.CANCELLED),
    )
    records = booking_records("ticket", ticket)
    extractions = {"ticket": ticket, "notice": notice}
    assert booking_issues(records, extractions) == {}

    notice.facts.booking_references = ["REFERENCE"]
    issues = booking_issues(records, extractions)
    draft, _ = prepare_form(records, issues)
    assert draft.transportation_methods == []


def test_export_and_copy_use_visible_answers():
    form = AITTravelForm(name="Alex", weekend_plan=WeekendPlan.STAYING, cities_and_dates="Vienna")
    assert format_answers(form) == "Your Name\nAlex\n\nYour Plans for the Weekend\nI am staying in Budapest\n"
    assert format_answers(form, include_questions=False) == "Alex\n\nI am staying in Budapest\n"
