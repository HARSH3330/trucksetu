from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.core.config import settings
from app.core.time import INDIA, utc_datetime
from app.services.support import BODY_MAX, clean_body


class StopCreate(BaseModel):
    address: str = Field(min_length=3, max_length=500)
    activity: str | None = Field(default=None, max_length=30)
    instructions: str | None = Field(default=None, max_length=1000)
    contact_name: str | None = Field(default=None, max_length=100)


class CargoCreate(BaseModel):
    category: str = Field(min_length=2, max_length=100)
    description: str = Field(min_length=3, max_length=2000)
    weight_tonnes: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    packages: int | None = Field(default=None, ge=1)
    length_m: Decimal = Field(gt=0, le=30, max_digits=7, decimal_places=3)
    width_m: Decimal = Field(gt=0, le=10, max_digits=7, decimal_places=3)
    height_m: Decimal = Field(gt=0, le=10, max_digits=7, decimal_places=3)
    packaging_type: str | None = Field(default=None, max_length=100)
    dimensions_are_per_package: bool = False
    volume_m3: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=3)
    fragile: bool = False
    perishable: bool = False
    high_value: bool = False
    stackable: bool = True
    hazardous: bool = False
    temperature_controlled: bool = False
    loading_assistance: bool = False
    unloading_assistance: bool = False
    pickup_floor: int | None = Field(default=None, ge=0, le=100)
    pickup_has_lift: bool | None = None
    vehicle_body_requirement: str | None = Field(default=None, pattern="^(open|closed|container|any)$")
    delivery_instructions: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def compute_and_validate_volume(self) -> "CargoCreate":
        multiplier = self.packages if self.dimensions_are_per_package else 1
        if self.dimensions_are_per_package and not self.packages:
            raise ValueError("Package count is required when dimensions are per package")
        computed = (self.length_m * self.width_m * self.height_m * Decimal(multiplier)).quantize(Decimal("0.001"))
        if self.volume_m3 is not None and abs(self.volume_m3 - computed) > Decimal("0.01"):
            raise ValueError("Provided volume does not match the supplied dimensions")
        self.volume_m3 = computed
        return self


class TransportRequestCreate(BaseModel):
    available_route_id: uuid.UUID | None = None
    pickup_address: str = Field(min_length=3, max_length=500)
    pickup_city: str = Field(min_length=2, max_length=100)
    destination_address: str = Field(min_length=3, max_length=500)
    destination_city: str = Field(min_length=2, max_length=100)
    booking_mode: str = Field(pattern="^(FULL_VEHICLE|SHARED_CAPACITY|EITHER)$")
    schedule_mode: str = Field(pattern="^(NOW|SCHEDULED)$")
    pickup_date: date
    pickup_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    flexible_schedule: bool = False
    earliest_pickup_at: datetime | None = None
    latest_pickup_at: datetime | None = None
    delivery_deadline_at: datetime | None = None
    maximum_added_time_minutes: int | None = Field(default=None, ge=0, le=1440)
    vehicle_category_id: uuid.UUID | None = None
    vehicle_count: int = Field(default=1, ge=1, le=100)
    budget_amount: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    special_instructions: str | None = Field(default=None, max_length=2000)
    stops: list[StopCreate] = Field(default_factory=list, max_length=20)
    cargo: CargoCreate
    publish: bool = False

    @field_validator("earliest_pickup_at", "latest_pickup_at", "delivery_deadline_at")
    @classmethod
    def normalize_schedule(cls, value: datetime | None) -> datetime | None:
        return utc_datetime(value) if value else None

    @model_validator(mode="after")
    def validate_pilot_request(self) -> "TransportRequestCreate":
        if self.available_route_id and (self.booking_mode != 'SHARED_CAPACITY' or self.vehicle_count != 1):
            raise ValueError('A selected shared route requires one shared-capacity request')
        restricted_terms = {"chemical", "chemicals", "fuel", "explosive", "explosives", "animal", "animals", "loose bulk"}
        if self.cargo.hazardous or self.cargo.temperature_controlled or self.cargo.category.strip().casefold() in restricted_terms:
            raise ValueError("This cargo needs specialist handling and is not available in the controlled pilot")
        if self.schedule_mode == "SCHEDULED":
            if not (self.earliest_pickup_at and self.latest_pickup_at and self.delivery_deadline_at):
                raise ValueError("Scheduled transport requires pickup window and delivery deadline")
            if not self.earliest_pickup_at < self.latest_pickup_at <= self.delivery_deadline_at:
                raise ValueError("Pickup window and delivery deadline must be in chronological order")
            if self.earliest_pickup_at < datetime.now(UTC) + timedelta(minutes=settings.SCHEDULE_MIN_LEAD_MINUTES):
                raise ValueError("Scheduled pickup must allow the configured minimum lead time")
            if self.pickup_date != self.earliest_pickup_at.astimezone(INDIA).date():
                raise ValueError("Pickup date must match the pickup window in India time")
        elif any((self.earliest_pickup_at, self.latest_pickup_at)):
            raise ValueError("Immediate transport uses a system-estimated pickup window")
        elif self.delivery_deadline_at and self.delivery_deadline_at <= datetime.now(UTC) + timedelta(minutes=settings.NOW_PICKUP_WINDOW_MINUTES):
            raise ValueError("Immediate delivery deadline must be after the estimated pickup window")
        if self.booking_mode in {"SHARED_CAPACITY", "EITHER"} and self.maximum_added_time_minutes is None:
            raise ValueError("Shared-capacity requests require a maximum acceptable added time")
        return self


class TransportRequestSummary(BaseModel):
    available_route_id: uuid.UUID | None = None
    id: uuid.UUID
    public_id: str
    status: str
    booking_mode: str
    schedule_mode: str
    pickup_address: str
    pickup_city: str
    destination_address: str
    destination_city: str
    pickup_date: date
    pickup_time: str | None
    vehicle_count: int
    budget_amount: Decimal | None
    currency: str
    cargo_category: str
    cargo_weight_tonnes: Decimal
    cargo_volume_m3: Decimal | None
    stop_count: int


class VehicleCategoryRead(BaseModel):
    id: uuid.UUID
    name: str
    body_type: str
    min_capacity_tonnes: Decimal
    max_capacity_tonnes: Decimal
    internal_length_m: Decimal | None
    internal_width_m: Decimal | None
    internal_height_m: Decimal | None
    max_volume_m3: Decimal | None
    description: str | None


class QuoteCharge(BaseModel):
    label: str = Field(min_length=2, max_length=100)
    amount: Decimal = Field(ge=0, max_digits=14, decimal_places=2)


class SharedQuoteAcceptance(BaseModel):
    expected_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=8, max_length=100)
    accept_final_price: Literal[True]
    capacity_reservation_id: uuid.UUID | None = None


class QuoteCreate(BaseModel):
    available_route_id: uuid.UUID | None = None
    expires_at: datetime | None = None
    currency: Literal['INR'] = 'INR'
    price_breakdown: list[QuoteCharge] = Field(default_factory=list, max_length=30)
    provider_id: uuid.UUID
    vehicle_category_id: uuid.UUID
    service_mode: str = Field(pattern="^(FULL_VEHICLE|SHARED_CAPACITY)$")
    final_price: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    vehicles_offered: int = Field(ge=1, le=100)
    estimated_pickup: datetime
    estimated_delivery: datetime
    notes: str | None = Field(default=None, max_length=2000)
    inclusions: str | None = Field(default=None, max_length=2000)
    exclusions: str | None = Field(default=None, max_length=2000)

    @field_validator("estimated_pickup", "estimated_delivery", "expires_at")
    @classmethod
    def normalize_estimate(cls, value: datetime | None) -> datetime | None:
        return utc_datetime(value) if value else None

    @model_validator(mode="after")
    def validate_estimate(self) -> "QuoteCreate":
        if self.service_mode == 'SHARED_CAPACITY':
            if not self.available_route_id or not self.expires_at or self.expires_at <= datetime.now(UTC) or self.expires_at > self.estimated_pickup:
                raise ValueError('Shared quotation requires a selected route and future expiry no later than pickup')
            if self.vehicles_offered != 1 or not self.price_breakdown or sum(item.amount for item in self.price_breakdown) != self.final_price:
                raise ValueError('Shared quotation must identify one shipment and charges must sum to the final total')
            if self.inclusions is None or self.exclusions is None:
                raise ValueError('Declare shared quotation inclusions and exclusions (use None explicitly if none)')
        if self.estimated_pickup >= self.estimated_delivery:
            raise ValueError("Estimated delivery must be after pickup")
        return self


class QuoteUpdate(BaseModel):
    expires_at: datetime | None = None
    price_breakdown: list[QuoteCharge] | None = Field(default=None, max_length=30)
    inclusions: str | None = Field(default=None, max_length=2000)
    exclusions: str | None = Field(default=None, max_length=2000)
    final_price: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    vehicles_offered: int = Field(ge=1, le=100)
    notes: str | None = Field(default=None, max_length=2000)


class QuoteRead(BaseModel):
    request_id: uuid.UUID | None = None
    available_route_id: uuid.UUID | None = None
    expires_at: datetime | None = None
    currency: str = 'INR'
    price_breakdown: list[dict] = Field(default_factory=list)
    inclusions: str | None = None
    exclusions: str | None = None
    id: uuid.UUID
    service_mode: str
    provider_name: str
    verified: bool
    rating: Decimal
    completed_trips: int
    cancellation_percent: Decimal
    vehicle_name: str
    final_price: Decimal
    vehicles_offered: int
    status: str
    version: int
    notes: str | None


class CounterOfferCreate(BaseModel):
    sender_role: str = Field(pattern="^(customer|provider)$")
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    message: str | None = Field(default=None, max_length=1000)


class AllocationCreate(BaseModel):
    quote_id: uuid.UUID
    trucks: int = Field(ge=1, le=100)


class BookingCreate(BaseModel):
    allocations: list[AllocationCreate] = Field(min_length=1, max_length=100)
    capacity_reservation_id: uuid.UUID | None = None


class DriverAssignment(BaseModel):
    driver_id: uuid.UUID
    carrier_vehicle_id: uuid.UUID


class DriverLinkCreate(BaseModel):
    email: EmailStr
    licence_number: str = Field(min_length=5, max_length=50, pattern=r"^[A-Za-z0-9 -]+$")
    licence_expires_on: date

    @field_validator("licence_expires_on")
    @classmethod
    def licence_must_be_current(cls, value: date) -> date:
        if value < date.today():
            raise ValueError("This driving licence has expired.")
        return value


class CarrierVehicleCreate(BaseModel):
    provider_id: uuid.UUID
    vehicle_category_id: uuid.UUID
    registration_number: str = Field(min_length=5, max_length=30, pattern=r"^[A-Za-z0-9 -]+$")
    body_type: str = Field(pattern="^(open|closed|container)$")
    maximum_payload_tonnes: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    internal_length_m: Decimal = Field(gt=0, le=30, max_digits=7, decimal_places=3)
    internal_width_m: Decimal = Field(gt=0, le=10, max_digits=7, decimal_places=3)
    internal_height_m: Decimal = Field(gt=0, le=10, max_digits=7, decimal_places=3)
    maximum_volume_m3: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=3)
    permit_territories: list[str] = Field(min_length=1, max_length=50)
    service_areas: list[str] = Field(min_length=1, max_length=50)
    rc_expires_on: date
    insurance_expires_on: date
    fitness_expires_on: date
    pollution_expires_on: date
    permit_expires_on: date

    @model_validator(mode="after")
    def validate_vehicle_volume(self) -> "CarrierVehicleCreate":
        computed = (self.internal_length_m * self.internal_width_m * self.internal_height_m).quantize(Decimal("0.001"))
        if self.maximum_volume_m3 is None:
            self.maximum_volume_m3 = computed
        elif self.maximum_volume_m3 > computed:
            raise ValueError("The load space can't be bigger than the truck body's length × width × height.")
        return self


class CarrierVehicleUpdate(BaseModel):
    """Provider-editable vehicle fields. Identity, ownership, status and document expiries are not editable."""

    model_config = ConfigDict(extra="forbid")

    vehicle_category_id: uuid.UUID | None = None
    body_type: str | None = Field(default=None, pattern="^(open|closed|container)$")
    maximum_payload_tonnes: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=3)
    internal_length_m: Decimal | None = Field(default=None, gt=0, le=30, max_digits=7, decimal_places=3)
    internal_width_m: Decimal | None = Field(default=None, gt=0, le=10, max_digits=7, decimal_places=3)
    internal_height_m: Decimal | None = Field(default=None, gt=0, le=10, max_digits=7, decimal_places=3)
    maximum_volume_m3: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=3)
    permit_territories: list[str] | None = Field(default=None, min_length=1, max_length=50)
    service_areas: list[str] | None = Field(default=None, min_length=1, max_length=50)

    @model_validator(mode="after")
    def require_a_change(self) -> "CarrierVehicleUpdate":
        if not self.model_fields_set:
            raise ValueError("Provide at least one field to update")
        if any(getattr(self, name) is None for name in self.model_fields_set):
            raise ValueError("Vehicle fields cannot be cleared")
        return self


class VehicleReview(BaseModel):
    status: str = Field(pattern="^(approved|suspended|rejected)$")
    reason: str = Field(min_length=10, max_length=2000)


class TripStatusUpdate(BaseModel):
    target: str
    notes: str | None = Field(default=None, max_length=1000)
    location_text: str | None = Field(default=None, max_length=250)


class OtpVerify(BaseModel):
    otp_type: str = Field(pattern="^(pickup|delivery)$")
    code: str = Field(pattern=r"^\d{6}$")


class PaymentIntentCreate(BaseModel):
    payment_type: str = Field(pattern="^(advance|balance)$")
    idempotency_key: str = Field(min_length=12, max_length=100)


class OfflinePaymentCreate(BaseModel):
    payment_type: str = Field(pattern="^(advance|balance)$")
    method: str = Field(pattern="^(cash|bank_transfer|direct_upi)$")
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    reference: str | None = Field(default=None, max_length=100)
    idempotency_key: str = Field(min_length=12, max_length=100)


class InvoiceCreate(BaseModel):
    legal_name: str = Field(min_length=2, max_length=200)
    gstin: str | None = Field(default=None, pattern=r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
    billing_address: str = Field(min_length=10, max_length=1000)


class ManualRefundCreate(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    method: str = Field(pattern="^(bank_transfer|upi|cash|razorpay)$")
    reference: str = Field(min_length=3, max_length=100)
    idempotency_key: str = Field(min_length=12, max_length=100)


class AvailableRouteCreate(BaseModel):
    provider_id: uuid.UUID
    vehicle_category_id: uuid.UUID
    carrier_vehicle_id: uuid.UUID
    driver_id: uuid.UUID | None = None
    vehicle_registration: str | None = Field(default=None, min_length=5, max_length=30)
    origin_address: str = Field(min_length=3, max_length=500)
    origin_city: str = Field(min_length=2, max_length=100)
    destination_address: str = Field(min_length=3, max_length=500)
    destination_city: str = Field(min_length=2, max_length=100)
    intermediate_cities: list[str] = Field(default_factory=list, max_length=20)
    departure_at: datetime
    departure_window_end: datetime
    expected_arrival_at: datetime
    route_geometry: str | None = Field(default=None, max_length=20000)
    repeat_schedule: dict | None = None
    maximum_deviation_km: Decimal = Field(ge=0, le=200, max_digits=8, decimal_places=2)
    maximum_added_time_minutes: int = Field(ge=0, le=1440)
    total_capacity_tonnes: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    available_capacity_tonnes: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    total_volume_m3: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    available_volume_m3: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    minimum_booking_tonnes: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    allowed_cargo_types: list[str] = Field(min_length=1, max_length=50)
    price_amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    price_basis: str = Field(pattern="^(per_tonne|per_kg|complete_capacity|negotiated)$")
    minimum_acceptable_earning: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    service_areas: list[str] = Field(default_factory=list, max_length=50)
    permit_territories: list[str] = Field(default_factory=list, max_length=50)
    notes: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_capacity(self) -> AvailableRouteCreate:
        if self.available_capacity_tonnes > self.total_capacity_tonnes:
            raise ValueError("Available capacity cannot exceed total vehicle capacity")
        if self.minimum_booking_tonnes > self.available_capacity_tonnes:
            raise ValueError("Minimum booking cannot exceed available capacity")
        if self.available_volume_m3 > self.total_volume_m3:
            raise ValueError("Available volume cannot exceed total vehicle volume")
        self.departure_at = utc_datetime(self.departure_at)
        self.departure_window_end = utc_datetime(self.departure_window_end)
        self.expected_arrival_at = utc_datetime(self.expected_arrival_at)
        if not self.departure_at < self.departure_window_end <= self.expected_arrival_at:
            raise ValueError("Route departure and arrival windows must be in chronological order")
        if self.departure_at < datetime.now(UTC) + timedelta(minutes=settings.SCHEDULE_MIN_LEAD_MINUTES):
            raise ValueError("Route departure must allow the configured minimum lead time")
        return self


class CapacityReservationCreate(BaseModel):
    cargo_type: str = Field(min_length=2, max_length=100)
    weight_tonnes: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    volume_m3: Decimal = Field(gt=0, max_digits=10, decimal_places=3)
    match_evaluation_id: uuid.UUID
    idempotency_key: str = Field(min_length=12, max_length=100)


class SharedMatchMetrics(BaseModel):
    added_distance_km: Decimal = Field(ge=0, le=500, max_digits=8, decimal_places=2)
    added_time_minutes: int = Field(ge=0, le=1440)
    pickup_window_feasible: bool
    delivery_deadline_feasible: bool
    existing_commitments_feasible: bool
    route_fit_percent: Decimal = Field(ge=0, le=100, max_digits=5, decimal_places=2)
    additional_toll_permit_cost: Decimal = Field(default=Decimal("0"), ge=0, max_digits=14, decimal_places=2)
    handling_waiting_allowance: Decimal = Field(default=Decimal("0"), ge=0, max_digits=14, decimal_places=2)
    dedicated_comparable_price: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    proposed_shared_price: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    source: str = Field(default="admin_review", pattern="^(admin_review|routing_provider)$")


class MatchOverride(BaseModel):
    eligible: bool
    reason: str = Field(min_length=20, max_length=2000)


class ReviewCreate(BaseModel):
    target_id: uuid.UUID
    target_role: str = Field(pattern="^(customer|provider)$")
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=10)


class DisputeCreate(BaseModel):
    category: str = Field(min_length=2, max_length=50)
    description: str = Field(min_length=20, max_length=5000)
    attachment_keys: list[str] = Field(default_factory=list, max_length=10)


class DisputeMessageCreate(BaseModel):
    message: str = Field(min_length=1, max_length=5000)
    attachment_keys: list[str] = Field(default_factory=list, max_length=10)


class CancellationCreate(BaseModel):
    reason_code: str = Field(min_length=2, max_length=50)
    reason_detail: str | None = Field(default=None, max_length=2000)


class SafetyReportCreate(BaseModel):
    subject_user_id: uuid.UUID
    booking_id: uuid.UUID | None = None
    category: str = Field(min_length=2, max_length=50)
    description: str = Field(min_length=20, max_length=5000)


class NotificationPreferenceUpdate(BaseModel):
    in_app: bool = True
    email: bool = True
    sms: bool = True
    whatsapp: bool = False
    quiet_hours_start: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    quiet_hours_end: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class ConversationCreate(BaseModel):
    booking_id: uuid.UUID


class MessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    attachment_keys: list[str] = Field(default_factory=list, max_length=10)


class NaturalLanguageRequirement(BaseModel):
    text: str = Field(min_length=10, max_length=3000)


class MatchCandidate(BaseModel):
    id: str
    route_score: int = Field(ge=0, le=100)
    capacity_fit: bool
    rating: Decimal = Field(ge=0, le=5)
    cancellation_percent: Decimal = Field(ge=0, le=100)
    completed_trips: int = Field(ge=0)
    price_index: Decimal = Field(gt=0)


class SmartMatchRequest(BaseModel):
    candidates: list[MatchCandidate] = Field(max_length=500)


class FairPriceRequest(BaseModel):
    historical_prices: list[Decimal] = Field(default_factory=list, max_length=1000)
    fallback_per_km_tonne: Decimal | None = Field(default=None, gt=0)
    distance_km: Decimal | None = Field(default=None, gt=0)
    weight_tonnes: Decimal | None = Field(default=None, gt=0)


class RiskCheckRequest(BaseModel):
    quote_id: uuid.UUID | None = None
    price: Decimal = Field(gt=0)
    fair_low: Decimal = Field(gt=0)
    fair_high: Decimal = Field(gt=0)
    cancellation_percent: Decimal = Field(ge=0, le=100)
    dispute_count: int = Field(ge=0)


class AnalyticsEventCreate(BaseModel):
    event_name: str = Field(pattern="^(visitor|signup|kyc_completed|request_posted|quote_submitted|quote_accepted|booking_created|payment_completed|booking_cancelled|trip_completed|repeat_booking)$")
    anonymous_id: str | None = Field(default=None, max_length=100)
    entity_type: str | None = Field(default=None, max_length=50)
    entity_id: uuid.UUID | None = None
    properties: dict = Field(default_factory=dict)


# ── Support chat (contract 2026-12-08) ───────────────────────────────────────
SupportTopic = Literal['booking', 'payment', 'verification', 'account', 'other']


def _support_text(value: str) -> str:
    cleaned = clean_body(value)
    if not 1 <= len(cleaned) <= BODY_MAX:
        raise ValueError(f'Message must be 1 to {BODY_MAX} characters')
    return cleaned


class SupportThreadCreate(BaseModel):
    topic: SupportTopic
    booking_id: uuid.UUID | None = None
    # Raw input cap; the cleaned text must be 1-2000 characters.
    message: str = Field(max_length=4000)

    @field_validator('message')
    @classmethod
    def clean_message(cls, value: str) -> str:
        return _support_text(value)


class SupportMessageCreate(BaseModel):
    body: str = Field(max_length=4000)

    @field_validator('body')
    @classmethod
    def clean_text(cls, value: str) -> str:
        return _support_text(value)


class SupportStatusUpdate(BaseModel):
    status: Literal['resolved', 'closed', 'open']
    reason: str | None = Field(default=None, max_length=1000)

    @field_validator('reason')
    @classmethod
    def clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = ' '.join(clean_body(value).split())
        if not 3 <= len(cleaned) <= 500:
            raise ValueError('Reason must be 3 to 500 characters')
        return cleaned

    @model_validator(mode='after')
    def closing_needs_reason(self) -> 'SupportStatusUpdate':
        if self.status == 'closed' and not self.reason:
            raise ValueError('A reason is required to close a conversation')
        return self
