"""Test CAME Domotic sensor platform."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from aiocamedomotic.models import AnalogSensorType
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    PERCENTAGE,
    STATE_UNKNOWN,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
)
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.came_domotic.const import DOMAIN
from custom_components.came_domotic.models import CameDomoticServerData, PingResult

from .conftest import (
    MOCK_ANALOG_INPUTS,
    MOCK_ANALOG_SENSORS,
    MOCK_SCENARIOS,
    MOCK_THERMO_ZONES,
    _mock_analog_input,
    _mock_analog_sensor,
    _mock_energy_meter,
    _mock_scenario,
    _mock_server_info,
    _mock_thermo_zone,
    _mock_topology,
)
from .const import MOCK_CONFIG

_API_CLIENT = "custom_components.came_domotic.api.CameDomoticApiClient"

_COORDINATOR = (
    "custom_components.came_domotic.coordinator.CameDomoticDataUpdateCoordinator"
)


async def _setup_entry(
    hass,
    mock_zones=None,
    mock_analog_sensors=None,
    mock_analog_inputs=None,
    mock_scenarios=None,
    mock_energy_meters=None,
    ping_return=10.0,
):
    """Set up a config entry with the given mock device lists."""
    if mock_zones is None:
        mock_zones = list(MOCK_THERMO_ZONES)
    if mock_analog_sensors is None:
        mock_analog_sensors = list(MOCK_ANALOG_SENSORS)
    if mock_analog_inputs is None:
        mock_analog_inputs = list(MOCK_ANALOG_INPUTS)
    if mock_scenarios is None:
        mock_scenarios = []
    if mock_energy_meters is None:
        mock_energy_meters = []
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(
            f"{_API_CLIENT}.async_get_thermo_zones",
            return_value=mock_zones,
        ),
        patch(
            f"{_API_CLIENT}.async_get_scenarios",
            return_value=mock_scenarios,
        ),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_analog_sensors",
            return_value=mock_analog_sensors,
        ),
        patch(
            f"{_API_CLIENT}.async_get_analog_inputs",
            return_value=mock_analog_inputs,
        ),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_energy_meters",
            return_value=mock_energy_meters,
        ),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_ping", return_value=ping_return),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch(f"{_COORDINATOR}.start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    return config_entry


# --- Thermo zone temperature sensors ---


async def test_thermo_zone_sensors_created(hass, bypass_get_data):
    """Test that one sensor entity is created per thermo zone."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    entries = [
        e
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id and e.domain == "sensor"
    ]
    # 2 thermo zones + 1 latency + 2 analog sensors + 2 analog inputs
    # + 2 scenario status + 6 energy meter (2 meters x 3 sensors)
    # + 1 loads controller power = 16
    assert len(entries) == 16


async def test_thermo_zone_sensor_state(hass, bypass_get_data):
    """Test sensor states match zone temperatures."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    living_room = hass.states.get("sensor.living_room_living_room")
    assert living_room is not None
    assert living_room.state == "20.0"

    bedroom = hass.states.get("sensor.bedroom_bedroom")
    assert bedroom is not None
    assert bedroom.state == "19.5"


async def test_thermo_zone_sensor_attributes(hass, bypass_get_data):
    """Test sensor attributes are correctly set."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.living_room_living_room")
    assert state.attributes["device_class"] == SensorDeviceClass.TEMPERATURE
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert state.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS


async def test_thermo_zone_sensor_unique_id(hass, bypass_get_data):
    """Test sensor unique IDs follow the expected pattern."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    unique_ids = {
        e.unique_id
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id and e.domain == "sensor"
    }
    assert unique_ids == {
        "test_thermo_zone_1_temperature",
        "test_thermo_zone_52_temperature",
        "test_ping_latency",
        "test_analog_sensor_500_analog_temperature",
        "test_analog_sensor_501_analog_humidity",
        "test_analog_input_800_analog_input_temperature",
        "test_analog_input_801_analog_input_humidity",
        "test_scenario_status_10",
        "test_scenario_status_20",
        "test_energy_meter_1_power",
        "test_energy_meter_1_energy_last_24h_avg",
        "test_energy_meter_1_energy_last_month_avg",
        "test_energy_meter_2_power",
        "test_energy_meter_2_energy_last_24h_avg",
        "test_energy_meter_2_energy_last_month_avg",
        "test_loadsctrl_100_power",
    }


async def test_no_thermo_zones(hass):
    """Test only the latency sensor is created when there are no device sensors."""
    config_entry = await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=[]
    )

    registry = er.async_get(hass)
    entries = [
        e
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id and e.domain == "sensor"
    ]
    assert len(entries) == 1


async def test_thermo_zone_sensor_zone_not_found(hass):
    """Test sensor returns unknown when zone disappears from data."""
    initial_zones = [_mock_thermo_zone(1, "Living Room", 20.0)]

    config_entry = await _setup_entry(hass, mock_zones=initial_zones)

    # Now simulate a refresh where zone 1 is gone
    coordinator = config_entry.runtime_data.coordinator
    empty_data = CameDomoticServerData(
        server_info=_mock_server_info(),
        thermo_zones={},
    )

    with (
        patch.object(
            coordinator,
            "_async_update_data",
            return_value=empty_data,
        ),
    ):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    state = hass.states.get("sensor.living_room_living_room")
    assert state is not None
    assert state.state == "unknown"


# --- Server latency sensor ---


async def test_server_latency_sensor_created(hass, bypass_get_data):
    """Test one latency sensor is created per config entry, disabled by default."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    entry = next(
        (
            e
            for e in registry.entities.values()
            if e.config_entry_id == config_entry.entry_id
            and e.unique_id == "test_ping_latency"
        ),
        None,
    )
    assert entry is not None
    assert entry.domain == "sensor"
    assert entry.disabled_by is not None  # disabled by default


async def test_server_latency_sensor_value(hass):
    """Test latency sensor reflects the round-trip time from async_ping."""
    config_entry = await _setup_entry(hass, mock_zones=[], ping_return=12.5)

    ping_coordinator = config_entry.runtime_data.ping_coordinator
    assert ping_coordinator.data is not None
    assert ping_coordinator.data.latency_ms == 12.5


async def test_server_latency_sensor_no_data_when_unreachable(hass):
    """Test latency sensor returns None when server is unreachable."""
    config_entry = await _setup_entry(hass, mock_zones=[], ping_return=10.0)

    ping_coordinator = config_entry.runtime_data.ping_coordinator
    ping_coordinator.async_set_updated_data(
        PingResult(connected=False, latency_ms=None)
    )
    await hass.async_block_till_done()

    assert ping_coordinator.data.latency_ms is None


def test_server_latency_native_value():
    """Test CameDomoticServerLatencySensor.native_value reads from coordinator data."""
    from custom_components.came_domotic.sensor import CameDomoticServerLatencySensor

    coordinator = MagicMock()
    coordinator.data = PingResult(connected=True, latency_ms=25.0)
    entity = CameDomoticServerLatencySensor(coordinator, "test_entry")
    assert entity.native_value == 25.0

    coordinator.data = PingResult(connected=False, latency_ms=None)
    assert entity.native_value is None


# --- Analog sensor tests ---


async def test_analog_sensor_created(hass):
    """Test analog sensor entities are created."""
    config_entry = await _setup_entry(hass, mock_zones=[])

    registry = er.async_get(hass)
    entries = [
        e
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id
        and e.domain == "sensor"
        and "analog_sensor" in e.unique_id
    ]
    assert len(entries) == 2


async def test_analog_sensor_state(hass):
    """Test analog sensor states match sensor values."""
    await _setup_entry(hass, mock_zones=[])

    state = hass.states.get("sensor.outdoor_temperature")
    assert state is not None
    assert state.state == "15.5"

    state = hass.states.get("sensor.indoor_humidity")
    assert state is not None
    assert state.state == "45.0"


async def test_analog_sensor_temperature_attributes(hass):
    """Test temperature analog sensor attributes are correctly set."""
    await _setup_entry(hass, mock_zones=[])

    state = hass.states.get("sensor.outdoor_temperature")
    assert state.attributes["device_class"] == SensorDeviceClass.TEMPERATURE
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert state.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS


async def test_analog_sensor_humidity_attributes(hass):
    """Test humidity analog sensor attributes are correctly set."""
    await _setup_entry(hass, mock_zones=[])

    state = hass.states.get("sensor.indoor_humidity")
    assert state.attributes["device_class"] == SensorDeviceClass.HUMIDITY
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert state.attributes["unit_of_measurement"] == PERCENTAGE


async def test_analog_sensor_unique_ids(hass):
    """Test analog sensor unique IDs follow the expected pattern."""
    config_entry = await _setup_entry(hass, mock_zones=[])

    registry = er.async_get(hass)
    unique_ids = {
        e.unique_id
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id and "analog_sensor" in e.unique_id
    }
    assert unique_ids == {
        "test_analog_sensor_500_analog_temperature",
        "test_analog_sensor_501_analog_humidity",
    }


async def test_no_analog_sensors(hass):
    """Test no analog sensor entities when list is empty."""
    config_entry = await _setup_entry(hass, mock_zones=[], mock_analog_sensors=[])

    registry = er.async_get(hass)
    entries = [
        e
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id and "analog_sensor" in e.unique_id
    ]
    assert len(entries) == 0


async def test_analog_sensor_disappears(hass):
    """Test analog sensor returns unknown when sensor disappears from data."""
    initial = [_mock_analog_sensor(500, "Outdoor Temperature", 15.5)]
    config_entry = await _setup_entry(hass, mock_zones=[], mock_analog_sensors=initial)

    coordinator = config_entry.runtime_data.coordinator
    empty_data = CameDomoticServerData(server_info=_mock_server_info())

    with patch.object(coordinator, "_async_update_data", return_value=empty_data):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    state = hass.states.get("sensor.outdoor_temperature")
    assert state is not None
    assert state.state == "unknown"


async def test_analog_sensor_unknown_type(hass):
    """Test UNKNOWN sensor type creates a generic sensor entity."""
    sensors = [
        _mock_analog_sensor(
            600,
            "Mystery Sensor",
            42.0,
            unit="ppm",
            sensor_type=AnalogSensorType.UNKNOWN,
        )
    ]
    await _setup_entry(hass, mock_zones=[], mock_analog_sensors=sensors)

    state = hass.states.get("sensor.mystery_sensor")
    assert state is not None
    assert state.state == "42.0"
    assert state.attributes.get("device_class") is None
    assert state.attributes["unit_of_measurement"] == "ppm"


async def test_analog_sensor_pressure(hass):
    """Test pressure analog sensor attributes."""
    sensors = [
        _mock_analog_sensor(
            700,
            "Barometer",
            1013.25,
            unit="hPa",
            sensor_type=AnalogSensorType.PRESSURE,
        )
    ]
    await _setup_entry(hass, mock_zones=[], mock_analog_sensors=sensors)

    state = hass.states.get("sensor.barometer")
    assert state is not None
    assert state.state == "1013.25"
    assert state.attributes["device_class"] == SensorDeviceClass.ATMOSPHERIC_PRESSURE
    assert state.attributes["unit_of_measurement"] == UnitOfPressure.HPA


# --- Analog input tests ---


async def test_analog_input_created(hass):
    """Test analog input entities are created."""
    config_entry = await _setup_entry(hass, mock_zones=[], mock_analog_sensors=[])

    registry = er.async_get(hass)
    entries = [
        e
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id
        and e.domain == "sensor"
        and "analog_input" in e.unique_id
    ]
    assert len(entries) == 2


async def test_analog_input_state(hass):
    """Test analog input states match sensor values."""
    await _setup_entry(hass, mock_zones=[], mock_analog_sensors=[])

    state = hass.states.get("sensor.garden_thermometer")
    assert state is not None
    assert state.state == "22.5"

    state = hass.states.get("sensor.basement_hygrometer")
    assert state is not None
    assert state.state == "65.0"


async def test_analog_input_temperature_attributes(hass):
    """Test temperature analog input attributes are correctly set."""
    await _setup_entry(hass, mock_zones=[], mock_analog_sensors=[])

    state = hass.states.get("sensor.garden_thermometer")
    assert state.attributes["device_class"] == SensorDeviceClass.TEMPERATURE
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert state.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS


async def test_analog_input_humidity_attributes(hass):
    """Test humidity analog input attributes are correctly set."""
    await _setup_entry(hass, mock_zones=[], mock_analog_sensors=[])

    state = hass.states.get("sensor.basement_hygrometer")
    assert state.attributes["device_class"] == SensorDeviceClass.HUMIDITY
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert state.attributes["unit_of_measurement"] == PERCENTAGE


async def test_analog_input_unique_ids(hass):
    """Test analog input unique IDs follow the expected pattern."""
    config_entry = await _setup_entry(hass, mock_zones=[], mock_analog_sensors=[])

    registry = er.async_get(hass)
    unique_ids = {
        e.unique_id
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id and "analog_input" in e.unique_id
    }
    assert unique_ids == {
        "test_analog_input_800_analog_input_temperature",
        "test_analog_input_801_analog_input_humidity",
    }


async def test_no_analog_inputs(hass):
    """Test no analog input entities when list is empty."""
    config_entry = await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=[]
    )

    registry = er.async_get(hass)
    entries = [
        e
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id and "analog_input" in e.unique_id
    ]
    assert len(entries) == 0


async def test_analog_input_disappears(hass):
    """Test analog input returns unknown when sensor disappears from data."""
    initial = [_mock_analog_input(800, "Garden Thermometer", 22.5)]
    config_entry = await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=initial
    )

    coordinator = config_entry.runtime_data.coordinator
    empty_data = CameDomoticServerData(server_info=_mock_server_info())

    with patch.object(coordinator, "_async_update_data", return_value=empty_data):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    state = hass.states.get("sensor.garden_thermometer")
    assert state is not None
    assert state.state == "unknown"


async def test_analog_input_generic_unit(hass):
    """Test unknown unit creates a generic sensor with raw unit string."""
    inputs = [_mock_analog_input(900, "Air Quality", 42.0, unit="ppm")]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=inputs
    )

    state = hass.states.get("sensor.air_quality")
    assert state is not None
    assert state.state == "42.0"
    assert state.attributes.get("device_class") is None
    assert state.attributes["unit_of_measurement"] == "ppm"


async def test_analog_input_empty_unit(hass):
    """Test empty unit string creates sensor with no unit of measurement."""
    inputs = [_mock_analog_input(901, "Raw Sensor", 100.0, unit="")]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=inputs
    )

    state = hass.states.get("sensor.raw_sensor")
    assert state is not None
    assert state.state == "100.0"
    assert state.attributes.get("device_class") is None
    assert state.attributes.get("unit_of_measurement") is None


async def test_analog_input_pressure(hass):
    """Test pressure analog input attributes."""
    inputs = [_mock_analog_input(902, "Barometer Input", 1013.25, unit="hPa")]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=inputs
    )

    state = hass.states.get("sensor.barometer_input")
    assert state is not None
    assert state.state == "1013.25"
    assert state.attributes["device_class"] == SensorDeviceClass.ATMOSPHERIC_PRESSURE
    assert state.attributes["unit_of_measurement"] == UnitOfPressure.HPA


# --- Scenario status sensor tests ---


async def test_scenario_status_sensor_created(hass):
    """Test scenario status sensor entities are created."""
    scenarios = list(MOCK_SCENARIOS)
    config_entry = await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_scenarios=scenarios,
    )

    registry = er.async_get(hass)
    entries = [
        e
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id
        and "scenario_status" in e.unique_id
    ]
    assert len(entries) == 2


async def test_scenario_status_sensor_state(hass):
    """Test scenario status sensor state reflects scenario_status."""
    scenarios = [_mock_scenario(10, "Good Morning", scenario_status="OFF")]
    await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_scenarios=scenarios,
    )

    state = hass.states.get("sensor.came_server_good_morning_status")
    assert state is not None
    assert state.state == "OFF"


async def test_scenario_status_sensor_attributes(hass):
    """Test scenario status sensor exposes allowed_values and last_triggered."""
    scenarios = [_mock_scenario(10, "Good Morning", scenario_status="OFF")]
    await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_scenarios=scenarios,
    )

    state = hass.states.get("sensor.came_server_good_morning_status")
    assert state is not None
    assert state.attributes["allowed_values"] == [
        "OFF",
        "TRIGGERED",
        "ACTIVE",
        "UNKNOWN",
    ]
    assert state.attributes["last_triggered"] is None


async def test_scenario_status_sensor_unique_id(hass):
    """Test scenario status sensor unique IDs follow the expected pattern."""
    scenarios = list(MOCK_SCENARIOS)
    config_entry = await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_scenarios=scenarios,
    )

    registry = er.async_get(hass)
    unique_ids = {
        e.unique_id
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id
        and "scenario_status" in e.unique_id
    }
    assert unique_ids == {
        "test_scenario_status_10",
        "test_scenario_status_20",
    }


async def test_scenario_status_sensor_disappears(hass):
    """Test scenario status sensor returns unknown when scenario disappears."""
    scenarios = [_mock_scenario(10, "Good Morning")]
    config_entry = await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_scenarios=scenarios,
    )

    coordinator = config_entry.runtime_data.coordinator
    empty_data = CameDomoticServerData(server_info=_mock_server_info())

    with patch.object(coordinator, "_async_update_data", return_value=empty_data):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    state = hass.states.get("sensor.came_server_good_morning_status")
    assert state is not None
    assert state.state == "unknown"
    assert "allowed_values" not in state.attributes


async def test_scenario_status_sensor_last_triggered_on_transition(hass):
    """Test last_triggered updates when status transitions to TRIGGERED."""
    scenarios = [_mock_scenario(10, "Good Morning", scenario_status="OFF")]
    config_entry = await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_scenarios=scenarios,
    )

    # Verify initially None
    state = hass.states.get("sensor.came_server_good_morning_status")
    assert state.attributes["last_triggered"] is None

    # Simulate status change to TRIGGERED
    coordinator = config_entry.runtime_data.coordinator
    triggered_scenario = _mock_scenario(10, "Good Morning", scenario_status="TRIGGERED")
    updated_data = CameDomoticServerData(
        server_info=_mock_server_info(),
        scenarios={triggered_scenario.id: triggered_scenario},
    )

    with patch.object(coordinator, "_async_update_data", return_value=updated_data):
        await coordinator.async_refresh()
        await hass.async_block_till_done()

    state = hass.states.get("sensor.came_server_good_morning_status")
    assert state.state == "TRIGGERED"
    assert state.attributes["last_triggered"] is not None


@pytest.mark.parametrize(
    ("initial", "new", "incremental", "expect_triggered"),
    [
        # Server updates are snapshots: TRIGGERED may be skipped entirely
        ("OFF", "ACTIVE", True, True),
        # ...but a full refresh cannot tell when the scenario was activated
        ("OFF", "ACTIVE", False, False),
        ("TRIGGERED", "ACTIVE", True, False),
        ("ACTIVE", "ACTIVE", True, False),
        ("ACTIVE", "OFF", True, False),
        ("OFF", "TRIGGERED", False, True),
    ],
)
async def test_scenario_status_sensor_last_triggered_snapshot(
    hass, initial, new, incremental, expect_triggered
):
    """Test last_triggered on the first update after setup.

    The previous status is seeded from the initial fetch, so the very first
    coordinator update is compared against the real starting state.
    """
    scenarios = [_mock_scenario(10, "Good Morning", scenario_status=initial)]
    config_entry = await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_scenarios=scenarios,
    )
    coordinator = config_entry.runtime_data.coordinator

    scenario = _mock_scenario(10, "Good Morning", scenario_status=new)
    new_data = CameDomoticServerData(
        server_info=_mock_server_info(), scenarios={scenario.id: scenario}
    )
    if incremental:
        coordinator.data = new_data
        coordinator._async_publish_incremental_update()
    else:
        coordinator.async_set_updated_data(new_data)
    await hass.async_block_till_done()

    assert coordinator.last_update_incremental is False
    state = hass.states.get("sensor.came_server_good_morning_status")
    assert state.state == new
    if expect_triggered:
        assert state.attributes["last_triggered"] is not None
    else:
        assert state.attributes["last_triggered"] is None


async def test_no_scenario_status_sensors(hass):
    """Test no scenario status sensors created when there are no scenarios."""
    config_entry = await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_scenarios=[],
    )

    registry = er.async_get(hass)
    entries = [
        e
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id
        and "scenario_status" in e.unique_id
    ]
    assert len(entries) == 0


# --- Energy meter sensors ---


async def test_energy_meter_power_sensor_state(hass, bypass_get_data):
    """Test power sensor state and attributes for energy meters."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.main_line")
    assert state is not None
    assert state.state == "1500"
    assert state.attributes["device_class"] == SensorDeviceClass.POWER
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert state.attributes["unit_of_measurement"] == UnitOfPower.WATT
    assert state.attributes["meter_type"] == "power"
    assert state.attributes["produced"] == 0

    solar = hass.states.get("sensor.solar_line")
    assert solar is not None
    assert solar.state == "250"
    assert solar.attributes["produced"] == 1


async def test_energy_meter_diagnostic_sensors_disabled_by_default(
    hass, bypass_get_data
):
    """Test the rolling average diagnostic sensors are disabled by default."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    for unique_id in (
        "test_energy_meter_1_energy_last_24h_avg",
        "test_energy_meter_1_energy_last_month_avg",
    ):
        entry = next(e for e in registry.entities.values() if e.unique_id == unique_id)
        assert entry.disabled_by is not None


async def test_energy_meter_diagnostic_sensors(
    hass, bypass_get_data, entity_registry_enabled_by_default
):
    """Test the rolling average diagnostic sensors for energy meters."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    last_24h = hass.states.get("sensor.main_line_24h_average")
    assert last_24h is not None
    assert last_24h.state == "350"
    assert last_24h.attributes["unit_of_measurement"] == UnitOfEnergy.WATT_HOUR
    assert last_24h.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert "device_class" not in last_24h.attributes

    last_month = hass.states.get("sensor.main_line_monthly_average")
    assert last_month is not None
    assert last_month.state == "420"

    registry = er.async_get(hass)
    entry = registry.async_get("sensor.main_line_24h_average")
    assert entry is not None
    assert entry.entity_category == EntityCategory.DIAGNOSTIC


async def test_energy_meter_unknown_units_passed_through(
    hass, entity_registry_enabled_by_default
):
    """Test that unrecognized meter units are passed through verbatim."""
    config_entry = await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_energy_meters=[
            _mock_energy_meter(3, "Weird Meter", unit="kW", energy_unit="kWh"),
        ],
    )
    assert config_entry is not None

    power = hass.states.get("sensor.weird_meter")
    assert power is not None
    assert power.attributes["unit_of_measurement"] == "kW"

    avg = hass.states.get("sensor.weird_meter_24h_average")
    assert avg is not None
    assert avg.attributes["unit_of_measurement"] == "kWh"


async def test_energy_meter_sensors_meter_not_found(
    hass, bypass_get_data, entity_registry_enabled_by_default
):
    """Test sensors return unknown when the meter disappears from data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    coordinator.data.energy_meters.clear()
    coordinator.async_set_updated_data(coordinator.data)
    await hass.async_block_till_done()

    power = hass.states.get("sensor.main_line")
    assert power.state == STATE_UNKNOWN
    assert "meter_type" not in power.attributes

    avg = hass.states.get("sensor.main_line_24h_average")
    assert avg.state == STATE_UNKNOWN


async def test_energy_meter_push_update_refreshes_state(
    hass, entity_registry_enabled_by_default
):
    """Test that a pushed data update is reflected in the sensor states."""
    config_entry = await _setup_entry(
        hass,
        mock_zones=[],
        mock_analog_sensors=[],
        mock_analog_inputs=[],
        mock_energy_meters=[_mock_energy_meter(1, "Main Line")],
    )

    coordinator = config_entry.runtime_data.coordinator
    meter = coordinator.data.energy_meters[1]
    meter.instant_power = 1800
    meter.last_24h_avg = 375
    coordinator.async_set_updated_data(coordinator.data)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.main_line").state == "1800"
    assert hass.states.get("sensor.main_line_24h_average").state == "375"


# --- Loads controller power sensor ---


async def test_loadsctrl_power_sensor_state(hass, bypass_get_data):
    """Test the loads controller power sensor state and attributes."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.load_control_load_controller")
    assert state is not None
    assert state.state == "1200"
    assert state.attributes["device_class"] == SensorDeviceClass.POWER
    assert state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert state.attributes["unit_of_measurement"] == UnitOfPower.WATT
    assert state.attributes["max_power"] == 3300
    assert state.attributes["hysteresis"] == 200
    assert state.attributes["meter_id"] == 1


async def test_loadsctrl_power_sensor_controller_not_found(hass, bypass_get_data):
    """Test the power sensor returns unknown when the controller disappears."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    coordinator.data.loadsctrl_meters.clear()
    coordinator.async_set_updated_data(coordinator.data)
    await hass.async_block_till_done()

    state = hass.states.get("sensor.load_control_load_controller")
    assert state.state == STATE_UNKNOWN
    assert "max_power" not in state.attributes


# --- Unavailable readings ---


async def test_thermo_zone_sensor_unavailable_temperature(hass):
    """Test an unavailable zone temperature (raw 0xEEEE) is reported as unknown."""
    zones = [_mock_thermo_zone(1, "Zone A", None)]
    await _setup_entry(hass, mock_zones=zones, mock_analog_sensors=[])

    state = hass.states.get("sensor.living_room_zone_a")
    assert state is not None
    assert state.state == STATE_UNKNOWN


async def test_analog_sensors_unavailable_values(hass):
    """Test unavailable analog sensor readings are reported as unknown."""
    sensors = [
        _mock_analog_sensor(500, "Outdoor Temperature", None),
        _mock_analog_sensor(
            501,
            "Indoor Humidity",
            None,
            unit="%",
            sensor_type=AnalogSensorType.HUMIDITY,
        ),
    ]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=sensors, mock_analog_inputs=[]
    )

    assert hass.states.get("sensor.outdoor_temperature").state == STATE_UNKNOWN
    assert hass.states.get("sensor.indoor_humidity").state == STATE_UNKNOWN


async def test_analog_inputs_unavailable_values(hass):
    """Test unavailable analog input readings are reported as unknown."""
    inputs = [
        _mock_analog_input(800, "Garden Thermometer", None),
        _mock_analog_input(801, "Basement Hygrometer", None, unit="%"),
    ]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=inputs
    )

    assert hass.states.get("sensor.garden_thermometer").state == STATE_UNKNOWN
    assert hass.states.get("sensor.basement_hygrometer").state == STATE_UNKNOWN


# --- Implausible readings ---


async def test_thermo_zone_sensor_implausible_temperature(hass):
    """Test an out-of-range zone temperature is reported as unknown."""
    zones = [_mock_thermo_zone(1, "Zone A", 150.0)]
    await _setup_entry(hass, mock_zones=zones, mock_analog_sensors=[])

    state = hass.states.get("sensor.living_room_zone_a")
    assert state is not None
    assert state.state == STATE_UNKNOWN


async def test_analog_sensors_implausible_values(hass):
    """Test implausible analog sensor readings are reported as unknown."""
    sensors = [
        _mock_analog_sensor(500, "Outdoor Temperature", 100.5),
        _mock_analog_sensor(
            501,
            "Indoor Humidity",
            120.0,
            unit="%",
            sensor_type=AnalogSensorType.HUMIDITY,
        ),
    ]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=sensors, mock_analog_inputs=[]
    )

    assert hass.states.get("sensor.outdoor_temperature").state == STATE_UNKNOWN
    assert hass.states.get("sensor.indoor_humidity").state == STATE_UNKNOWN


async def test_analog_inputs_implausible_values(hass):
    """Test implausible analog input readings are reported as unknown."""
    inputs = [
        _mock_analog_input(800, "Garden Thermometer", -60.0),
        _mock_analog_input(801, "Basement Hygrometer", -5.0, unit="%"),
    ]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=inputs
    )

    assert hass.states.get("sensor.garden_thermometer").state == STATE_UNKNOWN
    assert hass.states.get("sensor.basement_hygrometer").state == STATE_UNKNOWN


async def test_analog_input_negative_temperature(hass):
    """Test a plausible negative temperature is reported as is."""
    inputs = [_mock_analog_input(800, "Garden Thermometer", -12.5)]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=inputs
    )

    assert hass.states.get("sensor.garden_thermometer").state == "-12.5"


async def test_analog_pressure_implausible_values(hass):
    """Test out-of-range pressure readings are reported as unknown."""
    sensors = [
        _mock_analog_sensor(
            700, "Barometer", 5.0, unit="hPa", sensor_type=AnalogSensorType.PRESSURE
        )
    ]
    inputs = [_mock_analog_input(902, "Barometer Input", 6116.6, unit="hPa")]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=sensors, mock_analog_inputs=inputs
    )

    assert hass.states.get("sensor.barometer").state == STATE_UNKNOWN
    assert hass.states.get("sensor.barometer_input").state == STATE_UNKNOWN


async def test_analog_pressure_unavailable_values(hass):
    """Test unavailable pressure readings (raw 0xEEEE) are reported as unknown."""
    sensors = [
        _mock_analog_sensor(
            700, "Barometer", None, unit="hPa", sensor_type=AnalogSensorType.PRESSURE
        )
    ]
    inputs = [_mock_analog_input(902, "Barometer Input", None, unit="hPa")]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=sensors, mock_analog_inputs=inputs
    )

    assert hass.states.get("sensor.barometer").state == STATE_UNKNOWN
    assert hass.states.get("sensor.barometer_input").state == STATE_UNKNOWN


@pytest.mark.parametrize(
    ("unit", "raw_value", "expected"),
    [
        ("\u00b0C", 215.0, "21.5"),
        ("c", 85.0, "8.5"),
        (" C ", -125.0, "-12.5"),
        ("\u00b0C", None, STATE_UNKNOWN),
        ("\u00b0C", 6116.6, STATE_UNKNOWN),
    ],
)
async def test_analog_input_temperature_unit_variant(hass, unit, raw_value, expected):
    """Test temperature unit variants are scaled from tenths of a degree.

    aiocamedomotic only scales the exact unit 'C', so for variants the value
    it returns is still in tenths.
    """
    inputs = [_mock_analog_input(903, "Probe", raw_value, unit=unit)]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=[], mock_analog_inputs=inputs
    )

    state = hass.states.get("sensor.probe")
    assert state.state == expected
    assert state.attributes["device_class"] == SensorDeviceClass.TEMPERATURE
    assert state.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS


async def test_analog_sensor_unknown_type_celsius(hass):
    """Test an unknown-type sensor with unit 'C' is exposed as a temperature.

    aiocamedomotic already scales it to °C; the unique ID keeps the
    'analog_unknown' key so existing entities are preserved.
    """
    sensors = [
        _mock_analog_sensor(
            600, "Mystery Probe", 21.5, unit="C", sensor_type=AnalogSensorType.UNKNOWN
        ),
        _mock_analog_sensor(
            601, "Stuck Probe", 6116.6, unit="C", sensor_type=AnalogSensorType.UNKNOWN
        ),
    ]
    config_entry = await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=sensors, mock_analog_inputs=[]
    )

    state = hass.states.get("sensor.mystery_probe")
    assert state.state == "21.5"
    assert state.attributes["device_class"] == SensorDeviceClass.TEMPERATURE
    assert state.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS
    assert hass.states.get("sensor.stuck_probe").state == STATE_UNKNOWN

    registry = er.async_get(hass)
    unique_ids = {
        e.unique_id
        for e in registry.entities.values()
        if e.config_entry_id == config_entry.entry_id and "analog_sensor" in e.unique_id
    }
    assert unique_ids == {
        "test_analog_sensor_600_analog_unknown",
        "test_analog_sensor_601_analog_unknown",
    }


@pytest.mark.parametrize(
    ("unit", "raw_value", "expected"),
    [
        ("°C", 215.0, "21.5"),
        ("c", 85.0, "8.5"),
        (" C ", -125.0, "-12.5"),
        ("°C", None, STATE_UNKNOWN),
        ("°C", 6116.6, STATE_UNKNOWN),
    ],
)
async def test_analog_sensor_unknown_type_celsius_unit_variant(
    hass, unit, raw_value, expected
):
    """Test an unknown-type sensor with a 'C' variant is a scaled temperature.

    aiocamedomotic only scales the exact unit 'C', so for variants the value
    it returns is still in tenths.
    """
    sensors = [
        _mock_analog_sensor(
            602, "Probe", raw_value, unit=unit, sensor_type=AnalogSensorType.UNKNOWN
        )
    ]
    await _setup_entry(
        hass, mock_zones=[], mock_analog_sensors=sensors, mock_analog_inputs=[]
    )

    state = hass.states.get("sensor.probe")
    assert state.state == expected
    assert state.attributes["device_class"] == SensorDeviceClass.TEMPERATURE
    assert state.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS
