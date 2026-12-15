"""Test CAME Domotic plausibility checks."""

from __future__ import annotations

import logging

import pytest

from custom_components.came_domotic.validation import (
    plausible_humidity,
    plausible_temperature,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (21.5, 21.5),
        (-10.0, -10.0),
        (0.0, 0.0),
        (-50.0, -50.0),
        (110.0, 110.0),
        (-50.1, None),
        (110.1, None),
        (6116.6, None),  # raw 0xEEEE: thermostat unreachable
        (None, None),
    ],
)
def test_plausible_temperature(value, expected):
    """Test temperatures outside -50..110 °C are discarded."""
    assert plausible_temperature(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (45.0, 45.0),
        (0.0, 0.0),
        (100.0, 100.0),
        (-0.1, None),
        (100.1, None),
        (None, None),
    ],
)
def test_plausible_humidity(value, expected):
    """Test humidity outside 0..100 % is discarded."""
    assert plausible_humidity(value) == expected


def test_implausible_value_is_logged(caplog):
    """Test a discarded reading is logged at debug level."""
    with caplog.at_level(logging.DEBUG, logger="custom_components.came_domotic"):
        plausible_temperature(6116.6)
    assert "Ignoring implausible temperature reading: 6116.6" in caplog.text
