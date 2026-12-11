from decimal import Decimal as D
from types import SimpleNamespace

from app.services.demand_marketplace import cargo_fit_problem


def truck(payload='1.500', volume='1.000', length='1.000', width='1.000', height='1.000'):
    return SimpleNamespace(maximum_payload_tonnes=D(payload), maximum_volume_m3=D(volume),
                           internal_length_m=D(length), internal_width_m=D(width), internal_height_m=D(height))


def cargo(weight='0.600', volume='3.000', length='1.000', width='0.500', height='0.500', per_package=True):
    return SimpleNamespace(weight_tonnes=D(weight), volume_m3=D(volume), length_m=D(length), width_m=D(width),
                           height_m=D(height), dimensions_are_per_package=per_package)


def test_space_shortfall_says_space_with_both_numbers():
    # 12 parcels of 1 x 0.5 x 0.5 m (3 m3, 600 kg) on a 1.5 t truck whose body was saved as 1 x 1 x 1 m.
    message = cargo_fit_problem(truck(), cargo())
    assert message.startswith("Space doesn't match: this load needs 3 m³")
    assert 'saved as only 1 m³' in message and 'edit the truck' in message
    assert 'weigh' not in message


def test_weight_shortfall_says_weight_with_both_numbers():
    message = cargo_fit_problem(truck(payload='0.500', volume='10.000'), cargo())
    assert message.startswith("Weight doesn't match: this load weighs 0.6 tonnes")
    assert 'only 0.5 tonnes' in message


def test_each_body_side_is_named():
    roomy = dict(volume='10.000', length='3.000', width='3.000', height='3.000')
    assert cargo_fit_problem(truck(**{**roomy, 'length': '1.000'}), cargo(length='2.000')).startswith(
        "Length doesn't match: each parcel in this load is 2 m long, but your truck's body is saved as only 1 m long")
    assert cargo_fit_problem(truck(**{**roomy, 'width': '0.400'}), cargo()).startswith("Width doesn't match")
    assert cargo_fit_problem(truck(**{**roomy, 'height': '0.400'}), cargo(per_package=False)).startswith(
        "Height doesn't match: this load is 0.5 m tall")


def test_load_that_fits_has_no_problem():
    assert cargo_fit_problem(truck(volume='7.000', length='2.700', width='1.600', height='1.600'), cargo()) is None


def test_missing_dimensions_do_not_block():
    item = cargo()
    item.volume_m3 = item.length_m = item.width_m = item.height_m = None
    assert cargo_fit_problem(truck(), item) is None
