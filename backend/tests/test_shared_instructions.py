"""Owner decision 2026-12-23: verified truck owners read "Other requirements" before bidding, only on
requirements published or edited through the form that says so. Older notes were promised to stay private."""
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from app.models import TransportRequest
from app.services.demand_marketplace import demand_view
from app.services.demand_schemas import DemandInput

CARGO = ['category', 'description', 'weight_tonnes', 'length_m', 'width_m', 'height_m', 'packages', 'packaging_type',
         'dimensions_are_per_package', 'loading_assistance', 'unloading_assistance', 'fragile', 'volume_m3']


def requirement(shared, notes='Truck must have ropes. Call 9876543210'):
    stop = SimpleNamespace(position=1, address='Stop lane', activity='drop', instructions='Back gate', contact_name='Fictional')
    return SimpleNamespace(id=uuid.uuid4(), public_id='synthetic', stops=[stop], revision=1, status='published', pickup_city='Delhi',
                           destination_city='Noida', pickup_date=datetime.now(UTC).date(), earliest_pickup_at=None, latest_pickup_at=None,
                           delivery_deadline_at=None, flexible_schedule=False, budget_amount=None, cargo=SimpleNamespace(**dict.fromkeys(CARGO)),
                           pickup_address='Pickup', destination_address='Drop', special_instructions=notes, instructions_shared=shared,
                           pickup_location=None, destination_location=None)


def test_verified_truck_owner_reads_shared_notes_without_contact_details():
    view = demand_view(requirement(True), exact_location=True)
    assert view['special_instructions'] == 'Truck must have ropes. Call [contact removed]'
    assert view['stops'] == [{'address': 'Stop lane', 'activity': 'drop'}]


def test_notes_written_under_the_private_promise_stay_hidden():
    assert 'special_instructions' not in demand_view(requirement(False), exact_location=True)


def test_truck_owner_under_review_never_sees_notes():
    assert 'special_instructions' not in demand_view(requirement(True))


def test_customer_always_sees_their_own_notes():
    assert demand_view(requirement(False), True)['special_instructions'].startswith('Truck must have ropes')


def test_sharing_is_off_unless_the_new_form_asks_for_it():
    assert DemandInput.model_fields['share_instructions'].default is False
    column = TransportRequest.__table__.c.instructions_shared
    assert not column.nullable and column.server_default.arg == 'false'
