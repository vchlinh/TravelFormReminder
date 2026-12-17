"""Prepare and format an editable trip draft."""

import re
from dataclasses import dataclass
from datetime import date, datetime, time
from email.utils import parseaddr
import unicodedata

from travel_form.schemas import (
    AITTravelForm, AccommodationBooking, BookingStatus, BookingType, EmailExtraction,
    TransportationChoice, TransportationSegment, TransportMode, WeekendPlan,
)


QUESTIONS = {
    "name": "Your Name",
    "weekend_plan": "Your Plans for the Weekend",
    "cities_and_dates": "What city or cities are you planning to travel to?",
    "accommodations": "Name of your hotel(s), hostel(s), or host(s)",
    "departure_from_budapest": "Departure date and time from Budapest",
    "return_to_budapest": "Arrival date and approximate time returning to Budapest",
    "transportation_methods": "What form of transportation will you take?",
    "transportation_numbers": "Flight / Train / Bus numbers",
    "companions": "Who are you traveling with?",
    "additional_info": "Any additional info we should be aware of?",
}
MODE_LABELS = {
    TransportMode.PLANE: "Plane", TransportMode.TRAIN: "Train",
    TransportMode.BUS: "Bus", TransportMode.OTHER: "Other (specify)",
}
DATE_TIME_FORMAT = "%m/%d/%Y %I:%M %p"
DATE_FIELDS = ("departure_from_budapest", "return_to_budapest")
PERSONAL_EMAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com",
    "icloud.com", "me.com", "mac.com", "yahoo.com", "yahoo.co.uk", "aol.com", "proton.me", "protonmail.com", "pm.me",
}
ROLE_NAME_WORDS = {"booking", "bookings", "office", "reservations", "support", "team", "ticket", "tickets"}
BookingDetails = TransportationSegment | AccommodationBooking


def normalize(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


def source_label(extraction: EmailExtraction) -> str:
    source = extraction.metadata
    if getattr(source, "gmail_message_id", None):
        return source.subject or "a Gmail email"
    return source.email_id


def unique_lines(lines: list[str]) -> str | None:
    return "\n".join(dict.fromkeys(lines)) or None


def personal_sender_name(sender: str | None) -> str | None:
    name, address = parseaddr(sender or "")
    name = " ".join(name.split())
    mailbox, _, domain = address.lower().rpartition("@")
    if not domain or not mailbox or not name or "@" in name:
        return None
    mailbox = re.sub(r"[._-]", "", mailbox.split("+", 1)[0])
    if mailbox.startswith(("noreply", "donotreply", "notification")):
        return None
    if domain not in PERSONAL_EMAIL_DOMAINS:
        plain_name = unicodedata.normalize("NFKD", name.casefold()).encode("ascii", "ignore").decode()
        parts = plain_name.split()
        if len(parts) < 2 or ROLE_NAME_WORDS.intersection(parts):
            return None
        if mailbox.rstrip("0123456789") not in {"".join(parts), parts[0][0] + parts[-1]}:
            return None
    return name


@dataclass(frozen=True)
class Booking:
    source_key: str
    extraction: EmailExtraction
    path: str
    details: BookingDetails

    @property
    def key(self) -> str:
        return f"{self.source_key}:{self.path}"

    @property
    def selectable(self) -> bool:
        facts = self.extraction.facts
        if facts.booking_type == BookingType.UNRELATED or BookingStatus.CANCELLED in (
            facts.status, self.details.status,
        ):
            return False
        if isinstance(self.details, TransportationSegment):
            if self.details.itinerary_version == "original" and BookingStatus.SCHEDULE_CHANGED in (
                facts.status, self.details.status,
            ):
                return False
            if BookingStatus.SCHEDULE_CHANGED in (
                facts.status, self.details.status,
            ) and self.details.itinerary_version != "revised":
                return False
        return True

    @property
    def references(self) -> set[str]:
        if self.details.booking_reference:
            return {normalize(self.details.booking_reference)}
        return {normalize(value) for value in self.extraction.facts.booking_references}


def booking_records(source_key: str, extraction: EmailExtraction) -> list[Booking]:
    return [
        Booking(source_key, extraction, f"{kind}[{index}]", details)
        for kind in ("transportation", "accommodations")
        for index, details in enumerate(getattr(extraction.facts, kind))
    ]


def _notice_reason(booking: Booking, extractions: dict[str, EmailExtraction]) -> str | None:
    for source_key, extraction in extractions.items():
        if source_key == booking.source_key:
            continue
        compatible = (
            extraction.facts.transportation if isinstance(booking.details, TransportationSegment)
            else extraction.facts.accommodations
        )
        other_type = (
            BookingType.ACCOMMODATION if isinstance(booking.details, TransportationSegment)
            else BookingType.TRANSPORTATION
        )
        if extraction.facts.booking_type == other_type:
            continue
        shared = booking.references.intersection(
            normalize(ref) for ref in extraction.facts.booking_references
        )
        related = [
            record for record in compatible
            if normalize(record.booking_reference) in booking.references
            or _same_dated_booking(booking.details, record)
        ]
        relevant_statuses = {record.status for record in related}
        if shared or related:
            relevant_statuses.add(extraction.facts.status)
        if BookingStatus.CANCELLED in relevant_statuses:
            return f"Possible cancellation in {source_label(extraction)}"
        if (
            BookingStatus.SCHEDULE_CHANGED in relevant_statuses
            and isinstance(booking.details, TransportationSegment)
            and booking.details.itinerary_version != "revised"
        ):
            return f"Schedule change needs review in {source_label(extraction)}"
    return None


def _same_dated_booking(first: BookingDetails, second: BookingDetails) -> bool:
    if isinstance(first, TransportationSegment) and isinstance(second, TransportationSegment):
        return bool(
            first.service_number and normalize(first.service_number) == normalize(second.service_number)
            and first.departure_date and first.departure_date == second.departure_date
        )
    if isinstance(first, AccommodationBooking) and isinstance(second, AccommodationBooking):
        return _same_service_or_route(first, second) and bool(
            first.check_in_date and first.check_in_date == second.check_in_date
        )
    return False


def _same_service_or_route(first: BookingDetails, second: BookingDetails) -> bool:
    if isinstance(first, TransportationSegment) and isinstance(second, TransportationSegment):
        service = normalize(first.service_number)
        route = tuple(normalize(city) for city in (first.departure_city, first.arrival_city))
        return bool(
            (service and service == normalize(second.service_number))
            or (all(route) and route == tuple(
                normalize(city) for city in (second.departure_city, second.arrival_city)
            ))
        )
    if isinstance(first, AccommodationBooking) and isinstance(second, AccommodationBooking):
        return bool(
            first.name and normalize(first.name) == normalize(second.name)
            and first.city and normalize(first.city) == normalize(second.city)
        )
    return False


def _conflicting_details(first: BookingDetails, second: BookingDetails) -> bool:
    fields = (
        ("service_number", "departure_city", "arrival_city",
         "departure_date", "departure_time", "arrival_date", "arrival_time")
        if isinstance(first, TransportationSegment)
        else ("name", "city", "address", "check_in_date", "check_out_date")
    )
    for field in fields:
        left, right = getattr(first, field), getattr(second, field)
        if left is not None and right is not None and normalize(str(left)) != normalize(str(right)):
            return True
    return False


def booking_issues(
    bookings: list[Booking], extractions: dict[str, EmailExtraction],
) -> dict[str, list[str]]:
    """Identify possible updates and disagreements without combining records."""
    candidates = [booking for booking in bookings if booking.selectable]
    issues = {
        booking.key: [notice] for booking in candidates
        if (notice := _notice_reason(booking, extractions))
    }
    # Compare current candidates only. A superseded confirmation can differ from its revision.
    current = [booking for booking in candidates if booking.key not in issues]
    for index, booking in enumerate(current):
        for other in current[index + 1:]:
            if (
                booking.references & other.references
                and _same_service_or_route(booking.details, other.details)
                and _conflicting_details(booking.details, other.details)
            ):
                issues.setdefault(booking.key, []).append(
                    f"Conflicting booking details in {source_label(other.extraction)}"
                )
                issues.setdefault(other.key, []).append(
                    f"Conflicting booking details in {source_label(booking.extraction)}"
                )
    return issues


def prepare_form(
    selected: list[Booking], issues: dict[str, list[str]],
) -> tuple[AITTravelForm, list[str]]:
    """Use values from explicitly selected, usable bookings."""
    legs, stays = [], []
    notes = []
    for booking in selected:
        label = f"{source_label(booking.extraction)} · {booking.path}"
        if not booking.selectable:
            notes.append(f"{label} is unavailable for suggestions.")
        elif booking.key in issues:
            notes.extend(f"{label} · {issue}" for issue in issues[booking.key])
        elif isinstance(booking.details, TransportationSegment):
            legs.append(booking)
        else:
            stays.append(booking)

    legs.sort(key=lambda leg: (leg.details.departure_date or date.max, leg.details.departure_time or time.max, leg.key))
    stays.sort(key=lambda stay: (stay.details.check_in_date or date.max, stay.key))
    city_lines: list[tuple[date, time, str]] = []
    lodging_lines, services = [], []
    modes = []
    departures, returns = [], []
    for leg in legs:
        origin = leg.details.departure_city
        destination = leg.details.arrival_city
        start = leg.details.departure_date
        end = leg.details.arrival_date
        departure_time = leg.details.departure_time
        arrival_time = leg.details.arrival_time
        number = leg.details.service_number
        mode = leg.details.mode
        if not (origin and destination and start and end and departure_time and arrival_time and number and mode):
            notes.append(f"Review incomplete transportation details in {source_label(leg.extraction)}.")
        if start and end and end < start:
            notes.append("A travel leg has an arrival date before its departure date. Check the source.")
            start = end = None
        route = f"{origin} - {destination}" if origin and destination else origin or destination
        if route:
            when = start or end
            dates = f"{when:%m/%d/%Y}" if when else ""
            if start and end and end != start:
                dates += f" - {end:%m/%d/%Y}"
            city_lines.append((when or date.max, departure_time or time.max, f"{route} ({dates})" if dates else route))
        if number:
            services.append(f"{route} · {number}" if route else number)
        if mode and mode not in modes:
            modes.append(mode)
        if normalize(leg.details.departure_city) == "budapest":
            departures.append(datetime.combine(start, departure_time) if origin and start and departure_time else None)
        if normalize(leg.details.arrival_city) == "budapest":
            returns.append(datetime.combine(end, arrival_time) if destination and end and arrival_time else None)

    for stay in stays:
        name, city = stay.details.name, stay.details.city
        start, end = stay.details.check_in_date, stay.details.check_out_date
        address = stay.details.address
        if not (name and city and address and start and end):
            notes.append(f"Review incomplete accommodation details in {source_label(stay.extraction)}.")
        if start and end and end < start:
            notes.append("A stay has a checkout date before check-in. Check the source.")
            start = end = None
        if city and (when := start or end):
            dates = f"{start:%m/%d/%Y} - {end:%m/%d/%Y}" if start and end else f"{when:%m/%d/%Y}"
            city_lines.append((when, time.max, f"{city} ({dates})"))
        details = [name, city, address, stay.details.phone, stay.details.email]
        if details := [value for value in details if value]:
            lodging_lines.append(", ".join(details))

    def unambiguous(values: list[datetime | None], label: str) -> datetime | None:
        options = set(values)
        if len(options) > 1:
            notes.append(f"Multiple possible values for {label}. Confirm the correct time.")
        return next(iter(options)) if len(options) == 1 else None

    departure = unambiguous(departures, "departure from Budapest")
    arrival = unambiguous(returns, "return to Budapest")
    if departure and arrival and arrival < departure:
        notes.append("The Budapest return is before the departure. Confirm both times.")
        departure = arrival = None
    draft = AITTravelForm(
        weekend_plan=WeekendPlan.TRAVELING if legs or stays else None,
        cities_and_dates=unique_lines([line for _, _, line in sorted(city_lines)]),
        accommodations=unique_lines(lodging_lines),
        departure_from_budapest=departure,
        return_to_budapest=arrival,
        transportation_methods=[TransportationChoice(mode=mode) for mode in modes],
        transportation_numbers=unique_lines(services),
        companions=unique_lines([name for booking in legs + stays
                                 if (name := personal_sender_name(booking.extraction.metadata.sender))]),
    )
    return draft, list(dict.fromkeys(notes))


def format_datetime(value: datetime) -> str:
    return value.strftime(DATE_TIME_FORMAT)


def parse_datetime(value: str) -> datetime:
    if not re.fullmatch(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2} [AP]M", value, re.I):
        raise ValueError("Use MM/DD/YYYY hh:mm AM/PM.")
    return datetime.strptime(value.upper(), DATE_TIME_FORMAT)


def format_answers(form: AITTravelForm, *, include_questions: bool = True) -> str:
    fields = list(QUESTIONS) if form.weekend_plan == WeekendPlan.TRAVELING else list(QUESTIONS)[:2]
    answers = []
    for field in fields:
        value = getattr(form, field)
        if isinstance(value, datetime):
            value = format_datetime(value)
        if isinstance(value, WeekendPlan):
            value = value.value
        if field == "transportation_methods":
            value = ", ".join(
                f"Other ({choice.other_description})" if choice.mode == TransportMode.OTHER
                else MODE_LABELS[choice.mode]
                for choice in value
            )
        if value:
            answers.append(f"{QUESTIONS[field]}\n{value}" if include_questions else value)
    return "\n\n".join(answers) + "\n"
