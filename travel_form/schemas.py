"""Structured email facts and the separate AIT form draft."""

from datetime import date, datetime, time
from enum import Enum
from typing import Annotated, Literal

from pydantic import (
    AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, WithJsonSchema,
    model_validator,
)


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def validate_local_time(value: time) -> time:
    if value.tzinfo is not None or value.second or value.microsecond:
        raise ValueError("Expected a timezone-free local clock time at minute precision.")
    return value


# This contract describes HH:MM to Ollama and checks the parsed clock time in Python.
LocalTime = Annotated[
    time,
    AfterValidator(validate_local_time),
    WithJsonSchema({"type": "string", "pattern": "^([01][0-9]|2[0-3]):[0-5][0-9]$"}),
]



class Schema(BaseModel):
    # Reject unexpected keys and use strict type checks when reading answers.
    model_config = ConfigDict(extra="forbid", strict=True)


# read_email() fills this from the file headers and passes it back with the body text.
class EmailMetadata(Schema):
    email_id: Text
    subject: Text | None = None
    sender: Text | None = None
    received: datetime | None = None


class BookingType(str, Enum):
    TRANSPORTATION = "transportation"
    ACCOMMODATION = "accommodation"
    MIXED = "mixed"
    OTHER_TRAVEL = "other_travel"
    UNRELATED = "unrelated"


class BookingStatus(str, Enum):
    CONFIRMED = "confirmed"
    SCHEDULE_CHANGED = "schedule_changed"
    CANCELLED = "cancelled"
    PENDING = "pending"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class TransportMode(str, Enum):
    PLANE = "plane"
    TRAIN = "train"
    BUS = "bus"
    OTHER = "other"


class EvidenceQuote(Schema):
    fields: Annotated[list[Text], Field(min_length=1)]
    excerpt: Text


class SupportedFacts(Schema):
    # check_evidence() reads these proposed quotes. exclude=True leaves them out of
    # the serialized facts because the final record has a separate checked evidence list.
    evidence: list[EvidenceQuote] = Field(default_factory=list, exclude=True)


class TransportationSegment(SupportedFacts):
    mode: TransportMode | None = None
    operator: Text | None = None
    service_number: Text | None = None
    booking_reference: Text | None = None
    direction: Literal["outbound", "return"] | None = None
    itinerary_version: Literal["original", "revised"] | None = None
    status: BookingStatus | None = None
    departure_city: Text | None = None
    departure_location: Text | None = None
    departure_code: Text | None = None
    # A ticket can give a date without a time, and an overnight trip can end on a different day.
    departure_date: date | None = None
    departure_time: LocalTime | None = None
    arrival_city: Text | None = None
    arrival_location: Text | None = None
    arrival_code: Text | None = None
    arrival_date: date | None = None
    arrival_time: LocalTime | None = None


class AccommodationBooking(SupportedFacts):
    name: Text | None = None
    city: Text | None = None
    country: Text | None = None
    address: Text | None = None
    phone: Text | None = None
    email: Text | None = None
    booking_reference: Text | None = None
    status: BookingStatus | None = None
    check_in_date: date | None = None
    check_out_date: date | None = None
    check_in_from: LocalTime | None = None
    check_in_until: LocalTime | None = None
    check_out_by: LocalTime | None = None
    cancellation_deadline_date: date | None = None
    cancellation_deadline_time: LocalTime | None = None
    cancellation_deadline_timezone: Text | None = None
    guest_count: Annotated[int, Field(gt=0)] | None = None


# The detailed model call returns this object. For the hotel example, a checkout
# date goes into accommodations[0].check_out_date as a Python date.
class EmailFacts(SupportedFacts):
    """The model may propose facts and quotes. Python supplies all provenance."""

    booking_type: BookingType
    status: BookingStatus
    booking_references: list[Text] = Field(default_factory=list)
    booking_date: date | None = None
    traveler_names: list[Text] = Field(default_factory=list)
    transportation: list[TransportationSegment] = Field(default_factory=list)
    accommodations: list[AccommodationBooking] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_classification(self):
        # This rule depends on several fields, so it runs after their individual type checks.
        unrelated = self.booking_type == BookingType.UNRELATED
        if unrelated != (self.status == BookingStatus.NOT_APPLICABLE):
            raise ValueError("Only unrelated emails have not_applicable status.")
        if unrelated and (
            self.transportation or self.accommodations or self.booking_references
            or self.booking_date or self.traveler_names
        ):
            raise ValueError("Unrelated emails cannot contain booking facts.")
        return self


# The first model response gives extract_email() the flag it uses to choose its next branch.
class BookingRelevance(Schema):
    has_specific_booking: bool
    excerpt: Text | None = None


# check_evidence() turns a proposed quote into one of these entries with a field
# path, the source email ID from EmailMetadata, and the result of the quote check.
class FieldEvidence(Schema):
    field: str
    source_email_id: Text
    excerpt: Text | None = None
    status: Literal["matched", "not_found", "missing", "unknown_field"]


# extract_email() assembles these three pieces. main.py converts this record to JSON.
class EmailExtraction(Schema):
    metadata: EmailMetadata
    facts: EmailFacts
    evidence: list[FieldEvidence]


class WeekendPlan(str, Enum):
    STAYING = "I am staying in Budapest"
    TRAVELING = "I am traveling"


class TransportationChoice(Schema):
    mode: TransportMode
    other_description: Text | None = None


# This draft is for the later form-filling stage. The current CLI outputs EmailExtraction.
class AITTravelForm(Schema):
    """Editable answers in form order. Required answers may be missing in a draft."""

    name: Text | None = None
    weekend_plan: WeekendPlan | None = None
    cities_and_dates: Text | None = None
    accommodations: Text | None = None
    departure_from_budapest: datetime | None = None
    return_to_budapest: datetime | None = None
    transportation_methods: list[TransportationChoice] = Field(default_factory=list)
    transportation_numbers: Text | None = None
    companions: Text | None = None
    additional_info: Text | None = None

    def missing_required_fields(self) -> list[str]:
        # Draft fields can be empty. This method checks what's needed before form submission.
        required = ["name", "weekend_plan"]
        if self.weekend_plan == WeekendPlan.TRAVELING:
            required.extend([
                "cities_and_dates", "accommodations", "departure_from_budapest",
                "return_to_budapest", "transportation_methods", "transportation_numbers",
            ])
        missing = [field for field in required if not getattr(self, field)]
        if self.weekend_plan == WeekendPlan.TRAVELING and any(
            choice.mode == TransportMode.OTHER and not choice.other_description
            for choice in self.transportation_methods
        ):
            missing.append("transportation_methods.other_description")
        return missing
