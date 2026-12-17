from datetime import date, datetime, time

from travel_form.form_preparation import booking_issues, booking_records, format_answers, prepare_form
from travel_form.schemas import (
    AITTravelForm, AccommodationBooking, BookingStatus, BookingType, EmailExtraction,
    EmailFacts, EmailMetadata, TransportationSegment, TransportMode, WeekendPlan,
)


def sample(email_id, details=None, status=BookingStatus.CONFIRMED, *, sender=None):
    is_stay = isinstance(details, AccommodationBooking)
    collection = "accommodations" if is_stay else "transportation"
    values = {collection: [details]} if details else {}
    return EmailExtraction(
        metadata=EmailMetadata(email_id=email_id, sender=sender),
        facts=EmailFacts(
            booking_type=BookingType.ACCOMMODATION if is_stay else BookingType.TRANSPORTATION,
            status=status, booking_references=["REFERENCE"], **values,
        ),
    )


def train(**changes):
    values = dict(
        departure_city="Budapest", arrival_city="Vienna", service_number="RJ 12",
        departure_date=date(2026, 9, 12), departure_time=time(10, 5),
        arrival_date=date(2026, 9, 12), arrival_time=time(12, 35), mode=TransportMode.TRAIN,
    )
    return TransportationSegment(**(values | changes))


def test_suggestions_use_selected_fields_and_keep_manual_answers_blank():
    ticket = sample("ticket", train())
    stay = sample("stay", AccommodationBooking(name="Example Hotel", city="Vienna"))
    selected = booking_records("ticket", ticket) + booking_records("stay", stay)
    draft, _ = prepare_form(selected, {})
    assert draft.departure_from_budapest == datetime(2026, 9, 12, 10, 5)
    assert draft.return_to_budapest is None
    assert draft.cities_and_dates == "Budapest - Vienna (09/12/2026)"
    assert draft.accommodations == "Example Hotel, Vienna"
    assert draft.transportation_numbers == "Budapest - Vienna · RJ 12"
    assert draft.transportation_methods[0].mode == TransportMode.TRAIN
    assert draft.name is draft.companions is None
    assert draft.weekend_plan == WeekendPlan.TRAVELING


def test_missing_fields_stay_blank_and_are_flagged_for_review():
    ticket = sample("ticket", train(departure_date=None, service_number=None))
    draft, notes = prepare_form(booking_records("ticket", ticket), {})
    assert draft.departure_from_budapest is None
    assert draft.transportation_numbers is None
    assert notes


def test_partial_bookings_keep_known_details_in_the_draft():
    ticket = sample("ticket", train(arrival_city=None, departure_date=None, arrival_date=None))
    stay = sample("stay", AccommodationBooking(city="Vienna", address="7 Example Street"))
    selected = booking_records("ticket", ticket) + booking_records("stay", stay)
    draft, notes = prepare_form(selected, {})

    assert draft.cities_and_dates == "Budapest"
    assert draft.transportation_numbers == "Budapest · RJ 12"
    assert draft.accommodations == "Vienna, 7 Example Street"
    assert draft.departure_from_budapest is draft.return_to_budapest is None
    assert len(notes) == 2


def test_companions_come_from_named_personal_senders_on_usable_bookings():
    senders = [
        "Alex Kim <alex.kim@gmail.com>", "Alex Kim <alex.kim@gmail.com>",
        "Sam Lee <sam@outlook.com>", "Ádám Nagy <anagy@school.example>",
        "Ticket Office <ticket.office@rail.example>",
        "Booking Bot <no-reply@gmail.com>", "nameless@gmail.com",
    ]
    bookings = [
        booking_records(str(index), sample(str(index), train(), sender=sender))[0]
        for index, sender in enumerate(senders)
    ]
    blocked = booking_records("blocked", sample("blocked", train(), sender="Pat <pat@icloud.com>"))[0]
    draft, _ = prepare_form([*bookings, blocked], {blocked.key: ["Conflicting booking"]})
    assert draft.companions == "Alex Kim\nSam Lee\nÁdám Nagy"


def test_cancellation_blocks_its_own_details_and_matching_confirmation():
    cancelled = sample("notice", train(), BookingStatus.CANCELLED)
    confirmed = sample("ticket", train())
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
