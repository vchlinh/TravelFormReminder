from datetime import date, datetime, time

from travel_form.form_preparation import booking_issues, booking_records, format_answers, prepare_form
from travel_form.schemas import (
    AITTravelForm, AccommodationBooking, BookingStatus, BookingType, EmailExtraction,
    EmailFacts, EmailMetadata, FieldEvidence, TransportationSegment, TransportMode, WeekendPlan,
)


def sample(email_id, details=None, status=BookingStatus.CONFIRMED, evidence=None):
    is_stay = isinstance(details, AccommodationBooking)
    collection = "accommodations" if is_stay else "transportation"
    values = {collection: [details]} if details else {}
    return EmailExtraction(
        metadata=EmailMetadata(email_id=email_id),
        facts=EmailFacts(
            booking_type=BookingType.ACCOMMODATION if is_stay else BookingType.TRANSPORTATION,
            status=status, booking_references=["REFERENCE"], **values,
        ),
        evidence=[
            FieldEvidence(
                field=f"{collection}[0].{field}", source_email_id=email_id,
                excerpt=quote, status="matched",
            )
            for field, quote in (evidence or {}).items()
        ],
    )


def train(**changes):
    values = dict(
        departure_city="Budapest", arrival_city="Vienna", service_number="RJ 12",
        departure_date=date(2026, 9, 12), departure_time=time(10, 5),
        arrival_date=date(2026, 9, 12), arrival_time=time(12, 35), mode=TransportMode.TRAIN,
    )
    return TransportationSegment(**(values | changes))


def test_suggestions_use_selected_supported_fields_and_keep_manual_answers_blank():
    leg = train()
    ticket = sample("ticket", leg, evidence={
        key: str(value) for key, value in leg.model_dump(exclude_none=True).items()
    })
    stay = sample("stay", AccommodationBooking(name="Example Hotel", city="Vienna"), evidence={
        "name": "Example Hotel", "city": "Vienna",
    })
    selected = booking_records("ticket", ticket) + booking_records("stay", stay)
    draft, _ = prepare_form(selected, {})
    assert draft.departure_from_budapest == datetime(2026, 9, 12, 10, 5)
    assert draft.return_to_budapest is None
    assert draft.cities_and_dates == "Budapest - Vienna (09/12/2026)"
    assert draft.accommodations == "Example Hotel, Vienna"
    assert draft.transportation_numbers == "Budapest - Vienna · RJ 12"
    assert draft.transportation_methods[0].mode == TransportMode.TRAIN
    assert draft.name is draft.companions is draft.weekend_plan is None


def test_unsupported_field_and_ambiguous_numeric_date_are_withheld():
    ticket = sample("ticket", train(), evidence={
        "departure_city": "Budapest", "arrival_city": "Vienna", "departure_date": "9/12/26",
        "departure_time": "10:05",
    })
    bookings = booking_records("ticket", ticket)
    draft, notes = prepare_form(bookings, {})
    assert bookings[0].review_reason("departure_date") == "Ambiguous numeric date"
    assert draft.departure_from_budapest is None
    assert draft.transportation_numbers is None
    assert notes


def test_cancellation_blocks_its_own_details_and_matching_confirmation():
    cancelled = sample("notice", train(), BookingStatus.CANCELLED)
    confirmed = sample("ticket", train(), evidence={"mode": "train"})
    records = booking_records("notice", cancelled) + booking_records("ticket", confirmed)
    issues = booking_issues(records, {"notice": cancelled, "ticket": confirmed})
    draft, notes = prepare_form(records, issues)
    assert not records[0].selectable
    assert "Possible cancellation" in issues[records[1].key][0]
    assert draft.transportation_methods == []
    assert notes


def test_conflicting_confirmation_or_unresolved_schedule_change_blocks_suggestions():
    confirmed = sample("ticket", train())
    opposing = sample("other", train(departure_time=time(11, 5)))
    extractions = {"ticket": confirmed, "other": opposing}
    records = [booking for key, result in extractions.items() for booking in booking_records(key, result)]
    issues = booking_issues(records, extractions)
    assert "Conflicting booking details" in " ".join(issues[records[0].key])

    notice = sample("change", train(itinerary_version="original"), BookingStatus.SCHEDULE_CHANGED)
    extractions["notice"] = notice
    records += booking_records("notice", notice)
    issues = booking_issues(records, extractions)
    assert "Schedule change needs review" in " ".join(issues[records[0].key])
    assert not records[2].selectable

    revised = sample("change", train(
        itinerary_version="revised", departure_time=time(11, 5),
    ), BookingStatus.SCHEDULE_CHANGED)
    extractions["notice"] = revised
    records = records[:2] + booking_records("notice", revised)
    issues = booking_issues(records, extractions)
    assert records[2].selectable
    assert records[2].key not in issues


def test_staying_export_only_uses_visible_questions():
    form = AITTravelForm(name="Alex", weekend_plan=WeekendPlan.STAYING, cities_and_dates="Vienna")
    assert format_answers(form) == "Your Name\nAlex\n\nYour Plans for the Weekend\nI am staying in Budapest\n"
