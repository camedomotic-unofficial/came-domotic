"""Test CAME Domotic coordinator."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

from aiocamedomotic.auth import Auth
from aiocamedomotic.models import (
    AnalogIn,
    DeviceType,
    DigitalInput,
    EnergyMeter,
    Light,
    LoadsCtrlMeter,
    LoadsCtrlRelay,
    Relay,
    ThermoZone,
    Timer,
    UpdateList,
)
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.came_domotic.api import (
    CameDomoticApiClientAuthenticationError,
    CameDomoticApiClientCommunicationError,
    CameDomoticApiClientError,
    CameDomoticApiClientTimeoutError,
)
from custom_components.came_domotic.const import (
    DOMAIN,
    RECONNECT_DELAY,
    SESSION_RECYCLE_THRESHOLD,
)
from custom_components.came_domotic.coordinator import (
    CameDomoticDataUpdateCoordinator,
)
from custom_components.came_domotic.models import CameDomoticServerData, PingResult
from custom_components.came_domotic.ping_coordinator import (
    CameDomoticPingCoordinator,
)

from .conftest import MOCK_THERMO_ZONES, _mock_server_info, _mock_topology
from .const import MOCK_CONFIG

_API_CLIENT = "custom_components.came_domotic.api.CameDomoticApiClient"

_MOCK_AUTH = create_autospec(Auth, instance=True)

# The bypass_get_data fixture patches start_long_poll; lifecycle tests restore
# the real implementation from this reference.
_REAL_START_LONG_POLL = CameDomoticDataUpdateCoordinator.start_long_poll


def _mock_update_list(*, has_plant_update=False, updates=None):
    """Return a mock UpdateList that is non-empty (len() == 1)."""
    update_list = MagicMock()
    update_list.__len__.return_value = 1
    update_list.has_plant_update = has_plant_update
    update_list.get_typed_by_device_type.return_value = updates or []
    return update_list


def _real_thermo_zone(
    act_id,
    name,
    temperature=20.0,
    set_point=21.0,
    mode=2,
    season="winter",
    status=1,
    antifreeze=50,
    floor_ind=0,
    room_ind=0,
    leaf=0,
):
    """Create a real ThermoZone with the given values (for merge tests)."""
    return ThermoZone(
        raw_data={
            "act_id": act_id,
            "name": name,
            "temp_dec": int(temperature * 10),
            "set_point": int(set_point * 10),
            "mode": mode,
            "season": season,
            "status": status,
            "antifreeze": antifreeze,
            "leaf": leaf,
            "floor_ind": floor_ind,
            "room_ind": room_ind,
        },
        auth=_MOCK_AUTH,
    )


def _real_zone_thermo_zones():
    """Return a list of real ThermoZone objects for testing."""
    return [
        _real_thermo_zone(1, "Living Room", temperature=20.0, set_point=21.0),
        _real_thermo_zone(
            52,
            "Bedroom",
            temperature=19.5,
            set_point=20.0,
            mode=1,
            floor_ind=1,
            room_ind=1,
        ),
    ]


# --- _async_update_data (initial full fetch) ---


async def test_coordinator_update_success(hass, bypass_get_data):
    """Test coordinator fetches data and stores zones from API response."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    assert coordinator.data is not None
    assert coordinator.data.server_info.keycode == "AA:BB:CC:DD:EE:FF"
    assert coordinator.data.server_info.swver == "1.2.3"

    zones = coordinator.data.thermo_zones
    assert len(zones) == 2
    assert 1 in zones
    assert zones[1].temperature == 20.0
    assert 52 in zones

    lights = coordinator.data.lights
    assert len(lights) == 3
    assert 300 in lights
    assert 301 in lights
    assert 302 in lights

    digital_inputs = coordinator.data.digital_inputs
    assert len(digital_inputs) == 2
    assert 400 in digital_inputs
    assert 401 in digital_inputs

    energy_meters = coordinator.data.energy_meters
    assert len(energy_meters) == 2
    assert 1 in energy_meters
    assert energy_meters[1].instant_power == 1500
    assert 2 in energy_meters


async def test_coordinator_skips_unsupported_features(hass):
    """Test coordinator skips fetch calls for features not in server_info."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    # Server only supports thermoregulation — no lights, openings, etc.
    mock_info = _mock_server_info(features=["thermoregulation"])

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=mock_info,
        ),
        patch(
            f"{_API_CLIENT}.async_get_thermo_zones",
            return_value=list(MOCK_THERMO_ZONES),
        ) as mock_zones,
        patch(f"{_API_CLIENT}.async_get_scenarios") as mock_scenarios,
        patch(f"{_API_CLIENT}.async_get_openings") as mock_openings,
        patch(f"{_API_CLIENT}.async_get_lights") as mock_lights,
        patch(f"{_API_CLIENT}.async_get_digital_inputs") as mock_digital,
        patch(
            f"{_API_CLIENT}.async_get_analog_sensors",
            return_value=[],
        ) as mock_analog,
        patch(f"{_API_CLIENT}.async_get_analog_inputs") as mock_analog_inputs,
        patch(f"{_API_CLIENT}.async_get_relays") as mock_relays,
        patch(f"{_API_CLIENT}.async_get_timers") as mock_timers,
        patch(f"{_API_CLIENT}.async_get_energy_meters") as mock_energy,
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_ping", return_value=10.0),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Thermo zones and analog sensors should have been fetched (thermoregulation)
    mock_zones.assert_awaited_once()
    mock_analog.assert_awaited_once()
    assert len(coordinator.data.thermo_zones) == 2

    # Everything else should NOT have been called
    mock_scenarios.assert_not_awaited()
    mock_openings.assert_not_awaited()
    mock_lights.assert_not_awaited()
    mock_digital.assert_not_awaited()
    mock_analog_inputs.assert_not_awaited()
    mock_relays.assert_not_awaited()
    mock_timers.assert_not_awaited()
    mock_energy.assert_not_awaited()

    # Data should have empty dicts for unsupported features
    assert len(coordinator.data.scenarios) == 0
    assert len(coordinator.data.openings) == 0
    assert len(coordinator.data.lights) == 0
    assert len(coordinator.data.digital_inputs) == 0
    assert len(coordinator.data.analog_inputs) == 0
    assert len(coordinator.data.relays) == 0
    assert len(coordinator.data.timers) == 0
    assert len(coordinator.data.energy_meters) == 0


async def test_coordinator_skips_all_features_when_none_supported(hass):
    """Test coordinator handles a server with no known features."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    # Server with no recognized features
    mock_info = _mock_server_info(features=["unknown_future_feature"])

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=mock_info,
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones") as mock_zones,
        patch(f"{_API_CLIENT}.async_get_scenarios") as mock_scenarios,
        patch(f"{_API_CLIENT}.async_get_openings") as mock_openings,
        patch(f"{_API_CLIENT}.async_get_lights") as mock_lights,
        patch(f"{_API_CLIENT}.async_get_digital_inputs") as mock_digital,
        patch(f"{_API_CLIENT}.async_get_analog_sensors") as mock_analog,
        patch(f"{_API_CLIENT}.async_get_analog_inputs") as mock_analog_inputs,
        patch(f"{_API_CLIENT}.async_get_relays") as mock_relays,
        patch(f"{_API_CLIENT}.async_get_timers") as mock_timers,
        patch(f"{_API_CLIENT}.async_get_energy_meters") as mock_energy,
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_ping", return_value=10.0),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # No device fetch methods should have been called
    mock_zones.assert_not_awaited()
    mock_scenarios.assert_not_awaited()
    mock_openings.assert_not_awaited()
    mock_lights.assert_not_awaited()
    mock_digital.assert_not_awaited()
    mock_analog.assert_not_awaited()
    mock_analog_inputs.assert_not_awaited()
    mock_relays.assert_not_awaited()
    mock_timers.assert_not_awaited()
    mock_energy.assert_not_awaited()

    # All device collections should be empty
    assert len(coordinator.data.thermo_zones) == 0
    assert len(coordinator.data.scenarios) == 0
    assert len(coordinator.data.openings) == 0
    assert len(coordinator.data.lights) == 0
    assert len(coordinator.data.digital_inputs) == 0
    assert len(coordinator.data.analog_sensors) == 0
    assert len(coordinator.data.analog_inputs) == 0
    assert len(coordinator.data.relays) == 0
    assert len(coordinator.data.timers) == 0


async def test_coordinator_auth_error_raises_config_entry_auth_failed(
    hass, bypass_get_data
):
    """Test coordinator raises ConfigEntryAuthFailed on auth error."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    with (
        patch.object(
            coordinator.api,
            "async_get_server_info",
            side_effect=CameDomoticApiClientAuthenticationError("Bad auth"),
        ),
        pytest.raises(ConfigEntryAuthFailed),
    ):
        await coordinator._async_update_data()


async def test_coordinator_communication_error_raises_update_failed(
    hass, bypass_get_data
):
    """Test coordinator raises UpdateFailed on communication error."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    with (
        patch.object(
            coordinator.api,
            "async_get_server_info",
            side_effect=CameDomoticApiClientCommunicationError("Timeout"),
        ),
        pytest.raises(UpdateFailed),
    ):
        await coordinator._async_update_data()


async def test_topology_comm_error_continues_without_area_data(hass, bypass_get_data):
    """Test that a comm error fetching topology does not abort the update."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    previous_topology = coordinator.data.topology

    with patch.object(
        coordinator.api,
        "async_get_topology",
        side_effect=CameDomoticApiClientCommunicationError("Timeout"),
    ):
        data = await coordinator._async_update_data()

    # Update succeeds, previous topology is preserved as fallback
    assert data.topology is previous_topology
    assert len(data.thermo_zones) > 0


async def test_topology_auth_error_raises_config_entry_auth_failed(
    hass, bypass_get_data
):
    """Test that an auth error fetching topology still triggers reauth."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    with (
        patch.object(
            coordinator.api,
            "async_get_topology",
            side_effect=CameDomoticApiClientAuthenticationError("Bad auth"),
        ),
        pytest.raises(ConfigEntryAuthFailed),
    ):
        await coordinator._async_update_data()


async def test_camera_auth_error_raises_config_entry_auth_failed(hass, bypass_get_data):
    """Test that an auth error fetching cameras triggers reauth."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    with (
        patch.object(
            coordinator.api,
            "async_get_cameras",
            side_effect=CameDomoticApiClientAuthenticationError("Bad auth"),
        ),
        pytest.raises(ConfigEntryAuthFailed),
    ):
        await coordinator._async_update_data()


async def test_maps_fetched_in_update_data(hass, bypass_get_data):
    """Test that map pages are included in coordinator data after setup."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    assert len(coordinator.data.maps) == 2
    assert 0 in coordinator.data.maps
    assert 1 in coordinator.data.maps


async def test_maps_comm_error_continues(hass, bypass_get_data):
    """Test that a comm error fetching maps does not abort the update."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    with patch.object(
        coordinator.api,
        "async_get_map_pages",
        side_effect=CameDomoticApiClientCommunicationError("Timeout"),
    ):
        data = await coordinator._async_update_data()

    # Update succeeds with empty maps
    assert data.maps == {}
    assert len(data.thermo_zones) > 0


async def test_maps_auth_error_raises_config_entry_auth_failed(hass, bypass_get_data):
    """Test that an auth error fetching maps triggers reauth."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    with (
        patch.object(
            coordinator.api,
            "async_get_map_pages",
            side_effect=CameDomoticApiClientAuthenticationError("Bad auth"),
        ),
        pytest.raises(ConfigEntryAuthFailed),
    ):
        await coordinator._async_update_data()


# --- start_long_poll / stop_long_poll ---


async def test_start_and_stop_long_poll(hass):
    """Test long-poll task creation and cancellation."""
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
            return_value=list(MOCK_THERMO_ZONES),
        ),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(
            CameDomoticDataUpdateCoordinator,
            "_async_long_poll_loop",
            new_callable=AsyncMock,
        ),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        coordinator = config_entry.runtime_data.coordinator
        # start_long_poll was called during setup, task should exist
        assert coordinator._long_poll_task is not None

        await coordinator.stop_long_poll()
        assert coordinator._long_poll_task is None


async def _block_forever(*args, **kwargs):
    """Stand-in for a long-poll loop that runs until cancelled."""
    await asyncio.Event().wait()


async def test_start_long_poll_already_running(hass):
    """Test that starting long-poll when already running logs warning."""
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
            return_value=list(MOCK_THERMO_ZONES),
        ),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(
            CameDomoticDataUpdateCoordinator,
            "_async_long_poll_loop",
            side_effect=_block_forever,
        ),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        coordinator = config_entry.runtime_data.coordinator
        first_task = coordinator._long_poll_task
        assert not first_task.done()

        # Starting again should not create a second task
        coordinator.start_long_poll()
        assert coordinator._long_poll_task is first_task

        await coordinator.stop_long_poll()


async def test_stop_long_poll_when_not_running(hass, bypass_get_data):
    """Test that stopping long-poll when not running is safe."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    # Should not raise
    await coordinator.stop_long_poll()


class _PollTracker:
    """Fake async_get_updates that blocks and tracks concurrent polls."""

    def __init__(self, cleanup_delay: float = 0) -> None:
        self.active = 0
        self.max_active = 0
        self.started = 0
        self.cleanup_delay = cleanup_delay
        self.poll_started = asyncio.Event()

    async def __call__(self, *args, **kwargs):
        self.active += 1
        self.started += 1
        self.max_active = max(self.max_active, self.active)
        self.poll_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            # Simulate slow cleanup of the cancelled HTTP request
            if self.cleanup_delay:
                await asyncio.sleep(self.cleanup_delay)
            self.active -= 1


async def _wait_for_poll(tracker: _PollTracker) -> None:
    """Wait until the tracker sees a new poll start."""
    await asyncio.wait_for(tracker.poll_started.wait(), timeout=2)
    tracker.poll_started.clear()


async def test_restart_while_stopping_never_overlaps_polls(hass, bypass_get_data):
    """Test that a restart during a pending stop waits for the old poll to end."""
    tracker = _PollTracker(cleanup_delay=0.05)
    with (
        patch.object(
            CameDomoticDataUpdateCoordinator, "start_long_poll", _REAL_START_LONG_POLL
        ),
        patch(f"{_API_CLIENT}.async_get_updates", new=tracker),
    ):
        config_entry = await _setup_entry(hass)
        coordinator = config_entry.runtime_data.coordinator
        await _wait_for_poll(tracker)
        first_task = coordinator._long_poll_task

        # Stop is in progress (old poll still cleaning up) when start is called
        stop = hass.async_create_task(coordinator.stop_long_poll())
        await asyncio.sleep(0)
        assert coordinator._long_poll_task is None
        coordinator.start_long_poll()
        second_task = coordinator._long_poll_task
        assert second_task is not None
        assert second_task is not first_task

        await stop
        assert first_task.done()
        await _wait_for_poll(tracker)

        # The new poller took over, and two polls never ran at the same time
        assert tracker.started == 2
        assert tracker.active == 1
        assert tracker.max_active == 1

        await hass.config_entries.async_unload(config_entry.entry_id)
        await hass.async_block_till_done()

    assert second_task.done()
    assert tracker.active == 0


async def test_second_stop_waits_for_stop_in_progress(hass, bypass_get_data):
    """Test that stop_long_poll() waits for a stop already in progress.

    E.g. a failed ping schedules a stop, and the entry is unloaded before the
    cancelled poll has finished: the unload must not dispose the API client
    while that poll is still unwinding.
    """
    tracker = _PollTracker(cleanup_delay=0.05)
    with (
        patch.object(
            CameDomoticDataUpdateCoordinator, "start_long_poll", _REAL_START_LONG_POLL
        ),
        patch(f"{_API_CLIENT}.async_get_updates", new=tracker),
    ):
        config_entry = await _setup_entry(hass)
        coordinator = config_entry.runtime_data.coordinator
        await _wait_for_poll(tracker)
        first_task = coordinator._long_poll_task

        first_stop = hass.async_create_task(coordinator.stop_long_poll())
        await asyncio.sleep(0)
        assert coordinator._long_poll_task is None
        assert not first_task.done()

        await coordinator.stop_long_poll()
        assert first_task.done()
        assert tracker.active == 0
        await first_stop


async def test_stop_while_waiting_for_previous_task(hass, bypass_get_data):
    """Test that a task cancelled while waiting for the previous one outlives it.

    Whoever waits for the newer task (here stop_long_poll) must not resume
    before the older poll has finished too.
    """
    tracker = _PollTracker(cleanup_delay=0.05)
    with (
        patch.object(
            CameDomoticDataUpdateCoordinator, "start_long_poll", _REAL_START_LONG_POLL
        ),
        patch(f"{_API_CLIENT}.async_get_updates", new=tracker),
    ):
        config_entry = await _setup_entry(hass)
        coordinator = config_entry.runtime_data.coordinator
        await _wait_for_poll(tracker)
        first_task = coordinator._long_poll_task

        first_stop = hass.async_create_task(coordinator.stop_long_poll())
        await asyncio.sleep(0)
        coordinator.start_long_poll()
        second_task = coordinator._long_poll_task
        await asyncio.sleep(0)

        # Stop the new task while it still waits for the old one to end
        await coordinator.stop_long_poll()
        assert second_task.done()
        assert first_task.done()
        assert tracker.active == 0
        assert tracker.started == 1
        await first_stop


async def test_start_long_poll_restarts_finished_task(hass, bypass_get_data):
    """Test that a loop that exited on its own (e.g. auth error) can restart."""
    with patch.object(
        CameDomoticDataUpdateCoordinator, "start_long_poll", _REAL_START_LONG_POLL
    ):
        with patch(
            f"{_API_CLIENT}.async_get_updates",
            side_effect=CameDomoticApiClientAuthenticationError("Bad auth"),
        ):
            config_entry = await _setup_entry(hass)
            coordinator = config_entry.runtime_data.coordinator
            first_task = coordinator._long_poll_task
            await asyncio.wait([first_task])

        tracker = _PollTracker()
        with patch(f"{_API_CLIENT}.async_get_updates", new=tracker):
            coordinator.start_long_poll()
            assert coordinator._long_poll_task is not first_task
            await _wait_for_poll(tracker)
            assert tracker.active == 1
            await coordinator.stop_long_poll()

    assert tracker.active == 0


async def test_reload_keeps_a_single_poller(hass, bypass_get_data):
    """Test that reloading the entry never runs two long polls at once."""
    tracker = _PollTracker(cleanup_delay=0.05)
    with (
        patch.object(
            CameDomoticDataUpdateCoordinator, "start_long_poll", _REAL_START_LONG_POLL
        ),
        patch(f"{_API_CLIENT}.async_get_updates", new=tracker),
    ):
        config_entry = await _setup_entry(hass)
        await _wait_for_poll(tracker)
        old_coordinator = config_entry.runtime_data.coordinator
        old_task = old_coordinator._long_poll_task

        assert await hass.config_entries.async_reload(config_entry.entry_id)
        await hass.async_block_till_done()
        await _wait_for_poll(tracker)

        # The old poll was fully stopped before the new entry started polling
        assert old_task.done()
        assert config_entry.runtime_data.coordinator is not old_coordinator
        assert tracker.started == 2
        assert tracker.active == 1
        assert tracker.max_active == 1

        await hass.config_entries.async_unload(config_entry.entry_id)
        await hass.async_block_till_done()

    assert tracker.active == 0


# --- _async_long_poll_loop ---


async def test_long_poll_loop_incremental_update(hass):
    """Test that incremental updates are merged and pushed to entities."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_zones = _real_zone_thermo_zones()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(
            f"{_API_CLIENT}.async_get_thermo_zones",
            return_value=real_zones,
        ),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Create a mock update for zone 1 with new temperature only
    mock_update = MagicMock()
    mock_update.act_id = 1
    mock_update.name = "Living Room"
    mock_update.raw_data = {"act_id": 1, "temp_dec": 225}

    mock_update_list = _mock_update_list()
    mock_update_list.has_plant_update = False
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return mock_update_list
        # Cancel the loop after first iteration
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    # Verify the temperature was updated via raw_data merge
    zone = coordinator.data.thermo_zones[1]
    assert zone.temperature == 22.5
    # Other fields should remain unchanged
    assert zone.set_point == 21.0


async def test_long_poll_loop_plant_update_triggers_full_refresh(hass, bypass_get_data):
    """Test that a plant update triggers a full data refresh."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update_list = _mock_update_list()
    mock_update_list.has_plant_update = True

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return mock_update_list
        raise asyncio.CancelledError

    mock_update_data = AsyncMock(return_value=coordinator.data)
    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(coordinator, "_async_update_data", mock_update_data),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    mock_update_data.assert_awaited_once()


async def test_long_poll_loop_auth_error_triggers_reauth(hass, bypass_get_data):
    """Test that auth error in long-poll loop triggers reauth and exits."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    with (
        patch.object(
            coordinator.api,
            "async_get_updates",
            side_effect=CameDomoticApiClientAuthenticationError("Bad auth"),
        ),
        patch.object(config_entry, "async_start_reauth") as mock_reauth,
    ):
        # Should return (not raise) when auth error occurs
        await coordinator._async_long_poll_loop()

    mock_reauth.assert_called_once_with(hass)


async def _setup_entry(hass):
    """Set up a config entry (with bypass_get_data active) and return it."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry


async def test_long_poll_loop_empty_result_has_no_side_effects(
    hass, bypass_get_data, caplog
):
    """Test that an empty UpdateList (idle plant) just re-polls."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator
    count_before = coordinator._long_poll_count
    data_before = coordinator.data
    caplog.clear()

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count <= 2:
            return UpdateList()
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(coordinator, "_async_update_data") as mock_update_data,
        patch.object(coordinator, "async_set_updated_data") as mock_set_data,
        patch.object(config_entry, "async_start_reauth") as mock_reauth,
        patch("custom_components.came_domotic.coordinator.asyncio.sleep") as mock_sleep,
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    # Re-polled immediately: no back-off, no throttle, no refresh, no push
    assert call_count == 3
    mock_sleep.assert_not_called()
    mock_update_data.assert_not_called()
    mock_set_data.assert_not_called()
    mock_reauth.assert_not_called()
    assert coordinator.data is data_before
    # Availability is untouched (the ping coordinator owns it)
    assert coordinator.server_available is True
    # Each empty window is a completed call: it counts toward session recycling
    assert coordinator._long_poll_count == count_before + 2
    assert not [
        r
        for r in caplog.records
        if r.levelno >= logging.WARNING and r.name.startswith("custom_components")
    ]


async def test_long_poll_loop_empty_results_trigger_session_recycle(
    hass, bypass_get_data
):
    """Test that empty results alone eventually trigger session recycling."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator
    coordinator._long_poll_count = SESSION_RECYCLE_THRESHOLD - 1

    mock_recycle = AsyncMock(side_effect=asyncio.CancelledError)
    with (
        patch.object(coordinator.api, "async_get_updates", return_value=UpdateList()),
        patch.object(coordinator, "_async_recycle_session", mock_recycle),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    # The empty result pushed the count to the threshold, triggering the recycle
    mock_recycle.assert_awaited_once()


@pytest.mark.parametrize(
    "error",
    [
        CameDomoticApiClientTimeoutError("server did not answer"),
        CameDomoticApiClientCommunicationError("Connection lost"),
        CameDomoticApiClientError("Generic error"),
    ],
    ids=["server_timeout", "communication", "generic"],
)
async def test_long_poll_loop_error_backs_off_then_resyncs(
    hass, bypass_get_data, caplog, error
):
    """Test that a long-poll error backs off, does a full refresh, and resumes."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator
    count_before = coordinator._long_poll_count

    events: list[str] = []
    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        events.append("poll")
        if call_count == 1:
            raise error
        raise asyncio.CancelledError

    async def _fake_sleep(delay):
        events.append(f"sleep({delay})")

    async def _fake_update_data():
        events.append("refresh")
        return coordinator.data

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(coordinator, "_async_update_data", side_effect=_fake_update_data),
        patch.object(coordinator, "async_set_updated_data") as mock_set_data,
        patch(
            "custom_components.came_domotic.coordinator.asyncio.sleep",
            side_effect=_fake_sleep,
        ),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    # Short back-off (well under the ~25s update retention), then resync,
    # then polling resumes
    assert events == ["poll", f"sleep({RECONNECT_DELAY})", "refresh", "poll"]
    assert RECONNECT_DELAY < 25
    mock_set_data.assert_called_once_with(coordinator.data)
    # A failed call does not count toward session recycling
    assert coordinator._long_poll_count == count_before
    assert "Long-poll failed" in caplog.text
    assert any(
        r.levelno == logging.WARNING and "Long-poll failed" in r.getMessage()
        for r in caplog.records
    )


async def test_long_poll_loop_resync_failure_keeps_polling(hass, bypass_get_data):
    """Test that a failed resync keeps stale data and polling continues."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator
    data_before = coordinator.data

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise CameDomoticApiClientTimeoutError("server did not answer")
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(
            coordinator, "_async_update_data", side_effect=UpdateFailed("down")
        ),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    assert call_count == 2
    assert coordinator.data is data_before


async def test_long_poll_loop_repeated_failures_warn_once(
    hass, bypass_get_data, caplog
):
    """Test that a series of failures logs one warning, then a recovery."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count <= 3:
            raise CameDomoticApiClientCommunicationError("connection refused")
        if call_count == 4:
            return []
        raise asyncio.CancelledError

    caplog.set_level(logging.DEBUG, logger="custom_components.came_domotic")
    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(
            coordinator.api,
            "async_get_server_info",
            side_effect=CameDomoticApiClientCommunicationError("down"),
        ),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    def _count(level, text):
        return sum(
            1 for r in caplog.records if r.levelno == level and text in r.getMessage()
        )

    assert call_count == 5
    assert _count(logging.WARNING, "Long-poll failed") == 1
    assert _count(logging.DEBUG, "Long-poll failed") == 2
    assert _count(logging.WARNING, "Full refresh (after long-poll error)") == 1
    assert _count(logging.DEBUG, "Full refresh (after long-poll error)") == 2
    # The refresh failure itself is reported once per attempt, not twice
    assert _count(logging.WARNING, "Error updating data") == 0
    assert _count(logging.INFO, "Long-poll recovered after 3 failed") == 1
    assert coordinator._long_poll_failures == 0


async def test_long_poll_loop_resync_auth_failure_triggers_reauth(
    hass, bypass_get_data
):
    """Test that an auth failure during the resync triggers reauth and exits."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator

    with (
        patch.object(
            coordinator.api,
            "async_get_updates",
            side_effect=CameDomoticApiClientTimeoutError("server did not answer"),
        ) as mock_get_updates,
        patch.object(
            coordinator, "_async_update_data", side_effect=ConfigEntryAuthFailed("x")
        ),
        patch.object(config_entry, "async_start_reauth") as mock_reauth,
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
    ):
        # Returns (does not raise) after starting reauth
        await coordinator._async_long_poll_loop()

    mock_reauth.assert_called_once_with(hass)
    assert mock_get_updates.await_count == 1


async def test_long_poll_loop_throttle_between_updates(hass, bypass_get_data):
    """Test that 1s throttle delay is applied between update iterations."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update_list = _mock_update_list()
    mock_update_list.has_plant_update = False
    mock_update_list.get_typed_by_device_type.return_value = []

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return mock_update_list
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep") as mock_sleep,
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    # Verify throttle delay (1s) was called after processing the update
    mock_sleep.assert_any_call(1)


async def test_long_poll_loop_plant_update_auth_failure(hass, bypass_get_data):
    """Test that auth failure during plant update full refresh exits the loop."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update_list = _mock_update_list()
    mock_update_list.has_plant_update = True

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return mock_update_list
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(
            coordinator,
            "_async_update_data",
            side_effect=ConfigEntryAuthFailed("Bad auth"),
        ),
        patch.object(config_entry, "async_start_reauth") as mock_reauth,
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
    ):
        # Should return (exit loop) on auth failure, not raise
        await coordinator._async_long_poll_loop()

    # Only one call to get_updates — loop exited after starting reauth
    assert call_count == 1
    mock_reauth.assert_called_once_with(hass)


async def test_long_poll_loop_plant_update_refresh_failure(hass, bypass_get_data):
    """Test that UpdateFailed during plant refresh keeps stale data and continues."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update_list = _mock_update_list()
    mock_update_list.has_plant_update = True

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return mock_update_list
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(
            coordinator,
            "_async_update_data",
            side_effect=UpdateFailed("Comm error"),
        ),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    # Loop continued after the failed refresh (call_count == 2)
    assert call_count == 2


async def test_stop_long_poll_cancels_running_task(hass):
    """Test that stop_long_poll properly cancels a running background task."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    loop_started = asyncio.Event()

    async def _blocking_loop():
        """Simulate a long-running loop that blocks until cancelled."""
        loop_started.set()
        try:
            await asyncio.sleep(3600)  # Will be cancelled
        except asyncio.CancelledError:
            raise

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(
            f"{_API_CLIENT}.async_get_thermo_zones",
            return_value=list(MOCK_THERMO_ZONES),
        ),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(
            CameDomoticDataUpdateCoordinator,
            "_async_long_poll_loop",
            side_effect=_blocking_loop,
        ),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        coordinator = config_entry.runtime_data.coordinator
        # Wait for the loop to start
        await asyncio.wait_for(loop_started.wait(), timeout=2)
        assert coordinator._long_poll_task is not None

        await coordinator.stop_long_poll()
        assert coordinator._long_poll_task is None


# --- _merge_updates ---


async def test_merge_updates_known_zone(hass):
    """Test merging an update for a known zone updates its state."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_zones = _real_zone_thermo_zones()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(
            f"{_API_CLIENT}.async_get_thermo_zones",
            return_value=real_zones,
        ),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Create a partial update for zone 1 (only temperature changed)
    mock_update = MagicMock()
    mock_update.act_id = 1
    mock_update.name = "Living Room"
    mock_update.raw_data = {"act_id": 1, "temp_dec": 250}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    zone = coordinator.data.thermo_zones[1]
    assert zone.temperature == 25.0
    # Original set_point should be preserved
    assert zone.set_point == 21.0


async def test_merge_updates_unknown_zone_ignored(hass):
    """Test that updates for unknown zones are silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_zones = _real_zone_thermo_zones()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(
            f"{_API_CLIENT}.async_get_thermo_zones",
            return_value=real_zones,
        ),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.act_id = 999  # unknown zone

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    # All original zones should still be present
    assert len(coordinator.data.thermo_zones) == 2


async def test_merge_updates_preserves_fields_not_in_update(hass):
    """Test that partial updates only overwrite keys present in raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_zones = _real_zone_thermo_zones()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(
            f"{_API_CLIENT}.async_get_thermo_zones",
            return_value=real_zones,
        ),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Update only contains temp_dec — everything else should be preserved
    mock_update = MagicMock()
    mock_update.act_id = 1
    mock_update.name = "Living Room"
    mock_update.raw_data = {"act_id": 1, "temp_dec": 300}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)
    zone = coordinator.data.thermo_zones[1]

    assert zone.temperature == 30.0
    assert zone.set_point == 21.0  # preserved
    assert zone.antifreeze == 5.0  # preserved
    assert zone.name == "Living Room"  # preserved
    assert zone.floor_ind == 0  # preserved


# --- _merge_updates (scenarios) ---


async def test_merge_updates_known_scenario(hass):
    """Test merging an update for a known scenario updates its raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    mock_scenario = MagicMock()
    mock_scenario.id = 10
    mock_scenario.name = "Good Morning"
    mock_scenario.scenario_status.name = "OFF"
    mock_scenario.user_defined = 1
    mock_scenario.raw_data = {"id": 10, "name": "Good Morning", "status": 0}

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_scenarios",
            return_value=[mock_scenario],
        ),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Create a scenario update changing status
    mock_update = MagicMock()
    mock_update.id = 10
    mock_update.name = "Good Morning"
    mock_update.raw_data = {"id": 10, "status": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    scenario = coordinator.data.scenarios[10]
    # Status should be updated
    assert scenario.raw_data["status"] == 1
    # Name should be preserved
    assert scenario.raw_data["name"] == "Good Morning"


async def test_merge_updates_unknown_scenario_ignored(hass):
    """Test that updates for unknown scenarios are silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    mock_scenario = MagicMock()
    mock_scenario.id = 10
    mock_scenario.name = "Good Morning"
    mock_scenario.scenario_status.name = "OFF"
    mock_scenario.user_defined = 1
    mock_scenario.raw_data = {"id": 10, "name": "Good Morning", "status": 0}

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_scenarios",
            return_value=[mock_scenario],
        ),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.id = 999  # unknown scenario

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    # Original scenario should still be present
    assert len(coordinator.data.scenarios) == 1
    assert 10 in coordinator.data.scenarios


# --- Session recycling ---


async def test_session_recycle_after_threshold(hass, bypass_get_data):
    """Test that session is recycled after reaching the long-poll threshold."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    coordinator._long_poll_count = SESSION_RECYCLE_THRESHOLD

    mock_update_list = _mock_update_list()
    mock_update_list.has_plant_update = False
    mock_update_list.get_typed_by_device_type.return_value = []

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return mock_update_list
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(
            coordinator.api, "async_reconnect", new_callable=AsyncMock
        ) as mock_reconnect,
        patch.object(
            coordinator,
            "_async_update_data",
            new_callable=AsyncMock,
            return_value=coordinator.data,
        ) as mock_update_data,
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    mock_reconnect.assert_awaited_once()
    mock_update_data.assert_awaited_once()
    # Counter was reset to 0 by recycle, then incremented by the successful call
    assert coordinator._long_poll_count == 1


async def test_session_recycle_auth_error_triggers_reauth(hass, bypass_get_data):
    """Test that auth error during session recycle triggers reauth and exits."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    coordinator._long_poll_count = SESSION_RECYCLE_THRESHOLD

    with (
        patch.object(coordinator.api, "async_dispose", new_callable=AsyncMock),
        patch.object(
            coordinator.api,
            "async_connect",
            side_effect=CameDomoticApiClientAuthenticationError("Bad auth"),
        ),
        patch.object(config_entry, "async_start_reauth") as mock_reauth,
    ):
        # Should return (not raise) when auth error occurs
        await coordinator._async_long_poll_loop()

    mock_reauth.assert_called_once_with(hass)


async def test_session_recycle_comm_error_keeps_session(hass, bypass_get_data):
    """Test that a failed session recycle keeps polling on the old session.

    The counter is reset, so the next attempt comes after another full cycle
    instead of on every iteration, and no resync is requested.
    """
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    coordinator._long_poll_count = SESSION_RECYCLE_THRESHOLD

    mock_update_list = _mock_update_list()
    updates_call_count = 0

    async def _fake_get_updates():
        nonlocal updates_call_count
        updates_call_count += 1
        if updates_call_count == 1:
            return mock_update_list
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api,
            "async_connect",
            side_effect=CameDomoticApiClientCommunicationError("Connection lost"),
        ) as mock_connect,
        patch.object(
            coordinator, "_async_update_data", new_callable=AsyncMock
        ) as mock_update_data,
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    mock_connect.assert_awaited_once()
    mock_update_data.assert_not_awaited()
    assert coordinator._resync_reason is None
    # Reset by the failed recycle, then incremented by the successful poll
    assert coordinator._long_poll_count == 1


async def test_no_recycle_below_threshold(hass, bypass_get_data):
    """Test that no recycling occurs when count is below threshold."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    coordinator._long_poll_count = SESSION_RECYCLE_THRESHOLD - 2

    mock_update_list = _mock_update_list()
    mock_update_list.has_plant_update = False
    mock_update_list.get_typed_by_device_type.return_value = []

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return mock_update_list
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(
            coordinator.api, "async_reconnect", new_callable=AsyncMock
        ) as mock_reconnect,
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    mock_reconnect.assert_not_called()
    # Count incremented by 1 successful call, still below threshold
    assert coordinator._long_poll_count == SESSION_RECYCLE_THRESHOLD - 1


async def test_long_poll_count_only_increments_on_success(hass, bypass_get_data):
    """Test that long-poll count only increments on successful calls."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update_list = _mock_update_list()
    mock_update_list.has_plant_update = False
    mock_update_list.get_typed_by_device_type.return_value = []

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise CameDomoticApiClientCommunicationError("Connection lost")
        if call_count == 2:
            return mock_update_list
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    # Only the successful call (call 2) incremented the counter
    assert coordinator._long_poll_count == 1


async def test_plant_update_does_not_reset_long_poll_count(hass, bypass_get_data):
    """Test that a plant update does NOT reset the long-poll count.

    Only session recycling resets the counter, because a plant update
    does not clear the cseq on the remote server.
    """
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    coordinator._long_poll_count = 500

    mock_update_list = _mock_update_list()
    mock_update_list.has_plant_update = True

    call_count = 0

    async def _fake_get_updates():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return mock_update_list
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(
            coordinator,
            "_async_update_data",
            new_callable=AsyncMock,
            return_value=coordinator.data,
        ),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    # Counter was incremented (not reset) — only recycle resets it
    assert coordinator._long_poll_count == 501


# --- _merge_updates (openings) ---


def _real_opening(
    open_act_id,
    close_act_id,
    name,
    status=0,
    opening_type=0,
    floor_ind=0,
    room_ind=0,
):
    """Create a real Opening with the given values (for merge tests)."""
    from aiocamedomotic.models import Opening

    return Opening(
        raw_data={
            "open_act_id": open_act_id,
            "close_act_id": close_act_id,
            "name": name,
            "status": status,
            "type": opening_type,
            "floor_ind": floor_ind,
            "room_ind": room_ind,
        },
        auth=_MOCK_AUTH,
    )


def _real_openings():
    """Return a list of real Opening objects for testing."""
    return [
        _real_opening(100, 101, "Living Room Shutter"),
        _real_opening(200, 201, "Bedroom Shutter", floor_ind=1, room_ind=1),
    ]


async def test_merge_updates_known_opening(hass):
    """Test merging an update for a known opening updates its raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_opens = _real_openings()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=real_opens),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Create a partial update for opening 100 (status changed to OPENING)
    mock_update = MagicMock()
    mock_update.open_act_id = 100
    mock_update.name = "Living Room Shutter"
    mock_update.raw_data = {"open_act_id": 100, "status": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    opening = coordinator.data.openings[100]
    assert opening.status.value == 1  # OPENING
    # Original name should be preserved
    assert opening.name == "Living Room Shutter"


async def test_merge_updates_unknown_opening_ignored(hass):
    """Test that updates for unknown openings are silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_opens = _real_openings()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=real_opens),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.open_act_id = 999  # unknown opening

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    # All original openings should still be present
    assert len(coordinator.data.openings) == 2


async def test_merge_updates_preserves_opening_fields_not_in_update(hass):
    """Test that partial updates only overwrite keys present in raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_opens = _real_openings()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=real_opens),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Update only contains status — everything else should be preserved
    mock_update = MagicMock()
    mock_update.open_act_id = 100
    mock_update.name = "Living Room Shutter"
    mock_update.raw_data = {"open_act_id": 100, "status": 2}  # CLOSING

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)
    opening = coordinator.data.openings[100]

    assert opening.status.value == 2  # CLOSING
    assert opening.close_act_id == 101  # preserved
    assert opening.name == "Living Room Shutter"  # preserved
    assert opening.floor_ind == 0  # preserved


# --- _merge_updates (lights) ---


def _real_light(
    act_id,
    name,
    status=0,
    light_type="STEP_STEP",
    perc=0,
    floor_ind=0,
    room_ind=0,
):
    """Create a real Light with the given values (for merge tests)."""
    return Light(
        raw_data={
            "act_id": act_id,
            "name": name,
            "status": status,
            "type": light_type,
            "perc": perc,
            "floor_ind": floor_ind,
            "room_ind": room_ind,
        },
        auth=_MOCK_AUTH,
    )


def _real_lights():
    """Return a list of real Light objects for testing."""
    return [
        _real_light(300, "Hallway Light"),
        _real_light(301, "Living Room Dimmer", light_type="DIMMER", perc=75),
    ]


async def test_merge_updates_known_light(hass):
    """Test merging an update for a known light updates its raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_lts = _real_lights()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=real_lts),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Create a partial update for light 300 (status changed to ON)
    mock_update = MagicMock()
    mock_update.act_id = 300
    mock_update.name = "Hallway Light"
    mock_update.raw_data = {"act_id": 300, "status": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    light = coordinator.data.lights[300]
    assert light.status.value == 1  # ON
    # Original name should be preserved
    assert light.name == "Hallway Light"


async def test_merge_updates_unknown_light_ignored(hass):
    """Test that updates for unknown lights are silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_lts = _real_lights()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=real_lts),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.act_id = 999  # unknown light

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    # All original lights should still be present
    assert len(coordinator.data.lights) == 2


async def test_merge_updates_preserves_light_fields_not_in_update(hass):
    """Test that partial updates only overwrite keys present in raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_lts = _real_lights()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=real_lts),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Update only contains status — everything else should be preserved
    mock_update = MagicMock()
    mock_update.act_id = 301
    mock_update.name = "Living Room Dimmer"
    mock_update.raw_data = {"act_id": 301, "status": 1}  # ON

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)
    light = coordinator.data.lights[301]

    assert light.status.value == 1  # ON
    assert light.perc == 75  # preserved
    assert light.name == "Living Room Dimmer"  # preserved
    assert light.floor_ind == 0  # preserved


# --- _merge_updates: digital inputs ---


def _real_digital_input(
    act_id,
    name,
    status=1,
    input_type=1,
    addr=0,
    utc_time=0,
):
    """Create a real DigitalInput with the given values (for merge tests)."""
    return DigitalInput(
        raw_data={
            "act_id": act_id,
            "name": name,
            "status": status,
            "type": input_type,
            "addr": addr,
            "utc_time": utc_time,
        },
        auth=_MOCK_AUTH,
    )


def _real_digital_inputs():
    """Return a list of real digital inputs for merge tests."""
    return [
        _real_digital_input(400, "Front Door Sensor", status=1),
        _real_digital_input(401, "Window Contact", status=0, utc_time=1700000000),
    ]


async def test_merge_updates_known_digital_input(hass):
    """Test merging a digital input update for a known device."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_dis = _real_digital_inputs()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=real_dis),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Simulate status change from IDLE (1) to ACTIVE (0)
    mock_update = MagicMock()
    mock_update.act_id = 400
    mock_update.name = "Front Door Sensor"
    mock_update.raw_data = {"act_id": 400, "status": 0, "utc_time": 1700000001}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)
    di = coordinator.data.digital_inputs[400]

    assert di.status.value == 0  # ACTIVE
    assert di.utc_time == 1700000001


async def test_merge_updates_unknown_digital_input_ignored(hass):
    """Test that updates for unknown digital inputs are silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_dis = _real_digital_inputs()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=real_dis),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.act_id = 999  # unknown digital input

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    # All original digital inputs should still be present
    assert len(coordinator.data.digital_inputs) == 2


async def test_merge_updates_preserves_digital_input_fields_not_in_update(hass):
    """Test that partial updates only overwrite keys present in raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_dis = _real_digital_inputs()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=real_dis),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Update only contains status — everything else should be preserved
    mock_update = MagicMock()
    mock_update.act_id = 400
    mock_update.name = "Front Door Sensor"
    mock_update.raw_data = {"act_id": 400, "status": 0}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)
    di = coordinator.data.digital_inputs[400]

    assert di.status.value == 0  # ACTIVE (updated)
    assert di.name == "Front Door Sensor"  # preserved
    assert di.addr == 0  # preserved
    assert di.utc_time == 0  # preserved (was 0 initially)


# --- CameDomoticPingCoordinator ---


async def test_ping_coordinator_success(hass):
    """Test ping coordinator returns PingResult with latency on success."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    client = AsyncMock()
    client.async_ping.return_value = 7.3

    coordinator = CameDomoticPingCoordinator(hass, client, config_entry)
    result = await coordinator._async_update_data()

    assert result == PingResult(connected=True, latency_ms=7.3)


async def test_ping_coordinator_comm_error_returns_disconnected(hass):
    """Test ping coordinator returns PingResult(connected=False) on comm error."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    client = AsyncMock()
    client.async_ping.side_effect = CameDomoticApiClientCommunicationError("timeout")

    coordinator = CameDomoticPingCoordinator(hass, client, config_entry)
    result = await coordinator._async_update_data()

    assert result == PingResult(connected=False, latency_ms=None)


async def test_ping_coordinator_base_error_returns_disconnected(hass):
    """Test ping coordinator returns PingResult(connected=False) on base API error."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    client = AsyncMock()
    client.async_ping.side_effect = CameDomoticApiClientError("not initialized")

    coordinator = CameDomoticPingCoordinator(hass, client, config_entry)
    result = await coordinator._async_update_data()

    assert result == PingResult(connected=False, latency_ms=None)


async def test_ping_coordinator_auth_error_raises(hass):
    """Test ping coordinator raises ConfigEntryAuthFailed on auth error."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    client = AsyncMock()
    client.async_ping.side_effect = CameDomoticApiClientAuthenticationError("bad creds")

    coordinator = CameDomoticPingCoordinator(hass, client, config_entry)

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


# --- attach_ping_coordinator ---


async def test_attach_ping_coordinator_disconnect_stops_long_poll(hass):
    """Test that a ping failure pauses the long-poll and marks entities unavailable."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch(f"{_API_CLIENT}.async_ping", return_value=5.0),
        patch.object(
            CameDomoticDataUpdateCoordinator,
            "_async_long_poll_loop",
            new_callable=AsyncMock,
        ),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        coordinator = config_entry.runtime_data.coordinator
        ping_coordinator = config_entry.runtime_data.ping_coordinator

        assert coordinator.server_available is True
        assert coordinator._long_poll_task is not None

        # Simulate a ping failure
        ping_coordinator.async_set_updated_data(
            PingResult(connected=False, latency_ms=None)
        )
        await hass.async_block_till_done()

        assert coordinator.server_available is False
        assert coordinator._long_poll_task is None


async def test_attach_ping_coordinator_reconnect_resumes_long_poll(hass):
    """Test that ping recovery restarts the long-poll and marks entities available."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch(f"{_API_CLIENT}.async_ping", return_value=5.0),
        patch.object(
            CameDomoticDataUpdateCoordinator,
            "_async_long_poll_loop",
            new_callable=AsyncMock,
        ),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        coordinator = config_entry.runtime_data.coordinator
        ping_coordinator = config_entry.runtime_data.ping_coordinator

        # Force server into unavailable state (simulates a prior disconnect)
        ping_coordinator.async_set_updated_data(
            PingResult(connected=False, latency_ms=None)
        )
        await hass.async_block_till_done()
        assert coordinator.server_available is False
        assert coordinator._long_poll_task is None

        # Simulate ping recovery
        ping_coordinator.async_set_updated_data(
            PingResult(connected=True, latency_ms=3.0)
        )
        await hass.async_block_till_done()

        assert coordinator.server_available is True
        assert coordinator._long_poll_task is not None

        await coordinator.stop_long_poll()


async def test_reconnect_refresh_auth_error_triggers_reauth(hass):
    """Test that auth error during reconnect refresh triggers reauth, no long-poll."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch(f"{_API_CLIENT}.async_ping", return_value=5.0),
        patch.object(
            CameDomoticDataUpdateCoordinator,
            "_async_long_poll_loop",
            new_callable=AsyncMock,
        ),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        coordinator = config_entry.runtime_data.coordinator
        ping_coordinator = config_entry.runtime_data.ping_coordinator

        # Force server into unavailable state
        ping_coordinator.async_set_updated_data(
            PingResult(connected=False, latency_ms=None)
        )
        await hass.async_block_till_done()
        assert coordinator.server_available is False
        await coordinator.stop_long_poll()

        # Make the full refresh raise auth error on reconnect
        with patch(
            f"{_API_CLIENT}.async_get_server_info",
            side_effect=CameDomoticApiClientAuthenticationError("auth fail"),
        ):
            ping_coordinator.async_set_updated_data(
                PingResult(connected=True, latency_ms=3.0)
            )
            await hass.async_block_till_done()

        # Auth error should prevent long-poll from starting
        assert coordinator._long_poll_task is None


async def test_reconnect_refresh_comm_error_resumes_long_poll(hass):
    """Test that comm error during reconnect refresh still resumes long-poll."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch(f"{_API_CLIENT}.async_ping", return_value=5.0),
        patch.object(
            CameDomoticDataUpdateCoordinator,
            "_async_long_poll_loop",
            new_callable=AsyncMock,
        ),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        coordinator = config_entry.runtime_data.coordinator
        ping_coordinator = config_entry.runtime_data.ping_coordinator

        # Force server into unavailable state
        ping_coordinator.async_set_updated_data(
            PingResult(connected=False, latency_ms=None)
        )
        await hass.async_block_till_done()
        assert coordinator.server_available is False
        await coordinator.stop_long_poll()

        # Make the full refresh raise comm error on reconnect
        with patch(
            f"{_API_CLIENT}.async_get_server_info",
            side_effect=CameDomoticApiClientCommunicationError("timeout"),
        ):
            ping_coordinator.async_set_updated_data(
                PingResult(connected=True, latency_ms=3.0)
            )
            await hass.async_block_till_done()

        # Long-poll should still start despite refresh failure
        assert coordinator._long_poll_task is not None

        await coordinator.stop_long_poll()


async def test_reconnect_skips_long_poll_if_server_went_unavailable(hass):
    """Test that refresh_and_resume skips long-poll if server went unavailable."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch(f"{_API_CLIENT}.async_ping", return_value=5.0),
        patch.object(
            CameDomoticDataUpdateCoordinator,
            "_async_long_poll_loop",
            new_callable=AsyncMock,
        ),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

        coordinator = config_entry.runtime_data.coordinator
        await coordinator.stop_long_poll()

        # Mark server as unavailable (simulates a fast flap where a new
        # disconnect arrives while _async_refresh_and_resume is running)
        coordinator._server_available = False

        # Call _async_refresh_and_resume directly — it should NOT start long-poll
        await coordinator._async_refresh_and_resume()

        assert coordinator._long_poll_task is None


async def test_ping_coordinator_attempts_connect_when_not_connected(hass):
    """Test ping coordinator tries async_connect when API is not connected."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    client = AsyncMock()
    client.is_connected = False
    client.async_connect.side_effect = CameDomoticApiClientCommunicationError("offline")

    coordinator = CameDomoticPingCoordinator(hass, client, config_entry)
    result = await coordinator._async_update_data()

    client.async_connect.assert_awaited_once()
    assert result == PingResult(connected=False, latency_ms=None)


async def test_ping_coordinator_connect_auth_error_raises(hass):
    """Test ping coordinator raises ConfigEntryAuthFailed on auth error during connect."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    client = AsyncMock()
    client.is_connected = False
    client.async_connect.side_effect = CameDomoticApiClientAuthenticationError(
        "bad creds"
    )

    coordinator = CameDomoticPingCoordinator(hass, client, config_entry)

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()

    client.async_connect.assert_awaited_once()


async def test_ping_coordinator_successful_reconnect(hass):
    """Test ping coordinator connects and pings successfully after offline."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    client = AsyncMock()
    client.is_connected = False
    client.async_connect.return_value = None
    client.async_ping.return_value = 5.0

    coordinator = CameDomoticPingCoordinator(hass, client, config_entry)
    result = await coordinator._async_update_data()

    client.async_connect.assert_awaited_once()
    client.async_ping.assert_awaited_once()
    assert result == PingResult(connected=True, latency_ms=5.0)


async def test_attach_ping_coordinator_offline_start_reloads_entry(hass):
    """Test that ping recovery after offline startup triggers config entry reload."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    with (
        patch(
            f"{_API_CLIENT}.async_connect",
            side_effect=CameDomoticApiClientCommunicationError("Timeout"),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch(f"{_API_CLIENT}.async_ping", return_value=10.0),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator
    ping_coordinator = config_entry.runtime_data.ping_coordinator

    assert coordinator._started_offline is True
    assert coordinator.server_available is False

    # Simulate ping detecting server is back online
    with patch.object(
        hass.config_entries, "async_reload", return_value=None
    ) as mock_reload:
        ping_coordinator.async_set_updated_data(
            PingResult(connected=True, latency_ms=5.0)
        )
        await hass.async_block_till_done()

        mock_reload.assert_called_once_with(config_entry.entry_id)


# --- _merge_updates (relays) ---


def _real_relay(
    act_id,
    name,
    status=0,
    floor_ind=0,
    room_ind=0,
):
    """Create a real Relay with the given values (for merge tests)."""
    return Relay(
        raw_data={
            "act_id": act_id,
            "name": name,
            "status": status,
            "floor_ind": floor_ind,
            "room_ind": room_ind,
        },
        auth=_MOCK_AUTH,
    )


def _real_relays():
    """Return a list of real Relay objects for testing."""
    return [
        _real_relay(600, "Pump Control"),
        _real_relay(601, "Heating Relay"),
    ]


async def test_merge_updates_known_relay(hass):
    """Test merging an update for a known relay updates its raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_rls = _real_relays()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=real_rls),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Create a partial update for relay 600 (status changed to ON)
    mock_update = MagicMock()
    mock_update.act_id = 600
    mock_update.name = "Pump Control"
    mock_update.raw_data = {"act_id": 600, "status": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    relay = coordinator.data.relays[600]
    assert relay.status.value == 1  # ON
    # Original name should be preserved
    assert relay.name == "Pump Control"


async def test_merge_updates_unknown_relay_ignored(hass):
    """Test that updates for unknown relays are silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_rls = _real_relays()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=real_rls),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.act_id = 999  # unknown relay

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    # All original relays should still be present
    assert len(coordinator.data.relays) == 2


async def test_merge_updates_preserves_relay_fields_not_in_update(hass):
    """Test that partial updates only overwrite keys present in raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_rls = _real_relays()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=real_rls),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Update only contains status — everything else should be preserved
    mock_update = MagicMock()
    mock_update.act_id = 601
    mock_update.name = "Heating Relay"
    mock_update.raw_data = {"act_id": 601, "status": 1}  # ON

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)
    relay = coordinator.data.relays[601]

    assert relay.status.value == 1  # ON
    assert relay.name == "Heating Relay"  # preserved
    assert relay.floor_ind == 0  # preserved


# --- _merge_updates (analog inputs) ---


def _real_analog_input(act_id, name, value=100, unit="C"):
    """Create a real AnalogIn object (for merge tests)."""
    return AnalogIn(
        raw_data={"act_id": act_id, "name": name, "value": value, "unit": unit}
    )


def _real_analog_inputs():
    """Return a list of real AnalogIn objects for testing."""
    return [
        _real_analog_input(800, "Garden Thermometer", value=225, unit="C"),
        _real_analog_input(801, "Basement Hygrometer", value=65, unit="%"),
    ]


async def test_merge_updates_known_analog_input(hass):
    """Test incremental update merges into a known analog input."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_ais = _real_analog_inputs()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=real_ais),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Verify initial state (value 225 -> 22.5 °C after library conversion)
    assert coordinator.data.analog_inputs[800].value == 22.5

    # Simulate an incremental update changing the value
    mock_update = MagicMock()
    mock_update.act_id = 800
    mock_update.name = "Garden Thermometer"
    mock_update.raw_data = {"act_id": 800, "value": 250}  # 25.0 °C

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    # Value should now reflect the update (250 / 10 = 25.0)
    assert coordinator.data.analog_inputs[800].value == 25.0


async def test_merge_updates_unknown_analog_input_ignored(hass):
    """Test update for unknown analog input act_id is silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_ais = _real_analog_inputs()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=real_ais),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Update for an act_id that doesn't exist in our data
    mock_update = MagicMock()
    mock_update.act_id = 999
    mock_update.name = "Unknown Sensor"
    mock_update.raw_data = {"act_id": 999, "value": 50}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    # Original data should be unchanged
    assert 999 not in coordinator.data.analog_inputs
    assert coordinator.data.analog_inputs[800].value == 22.5


async def test_merge_updates_preserves_analog_input_fields_not_in_update(hass):
    """Test partial update only overwrites supplied keys, preserving others."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_ais = _real_analog_inputs()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=real_ais),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Update only contains value — everything else should be preserved
    mock_update = MagicMock()
    mock_update.act_id = 801
    mock_update.name = "Basement Hygrometer"
    mock_update.raw_data = {"act_id": 801, "value": 70}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)
    ai = coordinator.data.analog_inputs[801]

    assert ai.value == 70.0  # updated
    assert ai.name == "Basement Hygrometer"  # preserved
    assert ai.unit == "%"  # preserved


# --- Timer merge tests ---


def _real_timer(timer_id, name, enabled=1, days=0b0011111, bars=1):
    """Create a real Timer with the given values (for merge tests)."""
    return Timer(
        raw_data={
            "id": timer_id,
            "name": name,
            "enabled": enabled,
            "days": days,
            "bars": bars,
        },
        auth=_MOCK_AUTH,
    )


def _real_timers():
    """Return a list of real Timer objects for testing."""
    return [
        _real_timer(900, "Morning Timer"),
        _real_timer(901, "Weekend Timer", enabled=0, days=0b1100000),
    ]


async def test_merge_updates_known_timer(hass):
    """Test merging an update for a known timer updates its raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_tms = _real_timers()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=real_tms),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Create a partial update for timer 900 (enabled changed to 0)
    mock_update = MagicMock()
    mock_update.id = 900
    mock_update.name = "Morning Timer"
    mock_update.raw_data = {"id": 900, "enabled": 0}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    timer = coordinator.data.timers[900]
    assert timer.enabled is False
    # Original name should be preserved
    assert timer.name == "Morning Timer"


async def test_merge_updates_unknown_timer_ignored(hass):
    """Test that updates for unknown timers are silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_tms = _real_timers()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=real_tms),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Update for an unknown timer id
    mock_update = MagicMock()
    mock_update.id = 999
    mock_update.name = "Unknown Timer"
    mock_update.raw_data = {"id": 999, "enabled": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    # Should not raise
    coordinator._merge_updates(mock_update_list)

    # Known timers remain unchanged
    assert coordinator.data.timers[900].enabled is True
    assert len(coordinator.data.timers) == 2


async def test_merge_updates_preserves_timer_fields_not_in_update(hass):
    """Test that partial updates only overwrite keys present in raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    real_tms = _real_timers()

    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=real_tms),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    coordinator = config_entry.runtime_data.coordinator

    # Update only contains enabled — everything else should be preserved
    mock_update = MagicMock()
    mock_update.id = 901
    mock_update.name = "Weekend Timer"
    mock_update.raw_data = {"id": 901, "enabled": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)
    timer = coordinator.data.timers[901]

    assert timer.enabled is True  # updated
    assert timer.name == "Weekend Timer"  # preserved
    assert timer.days == 0b1100000  # preserved


# --- _merge_updates: energy meters ---


def _real_energy_meters():
    """Return a list of real EnergyMeter objects for testing."""
    return [
        EnergyMeter(
            raw_data={
                "id": 1,
                "name": "Main Line",
                "meter_type": 1,
                "instant_power": 1500,
                "unit": "W",
                "energy_unit": "Wh",
                "last_24h_avg": 350,
                "last_month_avg": 420,
                "produced": 0,
            }
        ),
        EnergyMeter(
            raw_data={
                "id": 2,
                "name": "Solar Line",
                "meter_type": 1,
                "instant_power": 250,
                "unit": "W",
                "energy_unit": "Wh",
                "last_24h_avg": 100,
                "last_month_avg": 90,
                "produced": 1,
            }
        ),
    ]


async def _setup_entry_with_energy_meters(hass, config_entry):
    """Set up a config entry with only real energy meters."""
    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_energy_meters",
            return_value=_real_energy_meters(),
        ),
        patch(f"{_API_CLIENT}.async_get_loadsctrl_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()


async def test_merge_updates_known_energy_meter(hass):
    """Test merging an update for a known energy meter updates its raw_data."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await _setup_entry_with_energy_meters(hass, config_entry)

    coordinator = config_entry.runtime_data.coordinator

    # Full-snapshot update for meter 1 with new power and refreshed averages
    mock_update = MagicMock()
    mock_update.device_id = 1
    mock_update.name = "Main Line"
    mock_update.raw_data = {
        "id": 1,
        "name": "Main Line",
        "instant_power": 2000,
        "last_24h_avg": 400,
        "last_month_avg": 430,
    }

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    meter = coordinator.data.energy_meters[1]
    assert meter.instant_power == 2000
    assert meter.last_24h_avg == 400
    assert meter.last_month_avg == 430
    # Fields not present in the update should be preserved
    assert meter.unit == "W"
    assert meter.name == "Main Line"


async def test_merge_updates_unknown_energy_meter_ignored(hass):
    """Test that updates for unknown energy meters are silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await _setup_entry_with_energy_meters(hass, config_entry)

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.device_id = 999
    mock_update.name = "Unknown Meter"
    mock_update.raw_data = {"id": 999, "instant_power": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    # Should not raise
    coordinator._merge_updates(mock_update_list)

    # Known meters remain unchanged
    assert coordinator.data.energy_meters[1].instant_power == 1500
    assert len(coordinator.data.energy_meters) == 2


# --- _merge_updates: loads control ---


def _real_loadsctrl_meters():
    """Return a list of real LoadsCtrlMeter objects for testing."""
    return [
        LoadsCtrlMeter(
            raw_data={
                "id": 100,
                "name": "Load Controller",
                "power": 1200,
                "max_power": 3300,
                "hysteresis": 200,
                "meter_id": 1,
            },
            auth=_MOCK_AUTH,
        ),
    ]


def _real_loadsctrl_relays():
    """Return a list of real LoadsCtrlRelay objects for testing."""
    return [
        LoadsCtrlRelay(
            raw_data={
                "id": 201,
                "act_id": 1201,
                "name": "Oven",
                "enabled": 1,
                "detached": 0,
                "priority": 1,
                "status": 1,
            },
            auth=_MOCK_AUTH,
        ),
        LoadsCtrlRelay(
            raw_data={
                "id": 202,
                "act_id": 1202,
                "name": "Heat Pump",
                "enabled": 0,
                "detached": 1,
                "priority": 2,
                "status": 0,
            },
            auth=_MOCK_AUTH,
        ),
    ]


async def _setup_entry_with_loadsctrl(hass, config_entry):
    """Set up a config entry with only real loads control devices."""
    with (
        patch(f"{_API_CLIENT}.async_connect"),
        patch(
            f"{_API_CLIENT}.async_get_server_info",
            return_value=_mock_server_info(),
        ),
        patch(f"{_API_CLIENT}.async_get_thermo_zones", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_scenarios", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_openings", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_lights", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_digital_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_sensors", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_analog_inputs", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_relays", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_timers", return_value=[]),
        patch(f"{_API_CLIENT}.async_get_energy_meters", return_value=[]),
        patch(
            f"{_API_CLIENT}.async_get_loadsctrl_meters",
            return_value=_real_loadsctrl_meters(),
        ),
        patch(
            f"{_API_CLIENT}.async_get_loadsctrl_relays",
            return_value=_real_loadsctrl_relays(),
        ),
        patch(
            f"{_API_CLIENT}.async_get_topology",
            return_value=_mock_topology(),
        ),
        patch(f"{_API_CLIENT}.async_dispose"),
        patch.object(CameDomoticDataUpdateCoordinator, "start_long_poll"),
    ):
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()


async def test_loadsctrl_relays_fetched_per_controller(hass):
    """Test loads are fetched per controller and keyed by relay id."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await _setup_entry_with_loadsctrl(hass, config_entry)

    coordinator = config_entry.runtime_data.coordinator
    assert set(coordinator.data.loadsctrl_meters) == {100}
    assert set(coordinator.data.loadsctrl_relays) == {201, 202}
    # Relays are keyed by relay.id, never act_id
    assert coordinator.data.loadsctrl_relays[201].act_id == 1201


async def test_merge_updates_known_loadsctrl_meter(hass):
    """Test merging an update for a known loads controller."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await _setup_entry_with_loadsctrl(hass, config_entry)

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.device_id = 100
    mock_update.name = "Load Controller"
    mock_update.raw_data = {"id": 100, "power": 2500}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    controller = coordinator.data.loadsctrl_meters[100]
    assert controller.power == 2500
    # Fields not present in the update should be preserved
    assert controller.max_power == 3300
    assert controller.name == "Load Controller"


async def test_merge_updates_unknown_loadsctrl_meter_ignored(hass):
    """Test that updates for unknown loads controllers are ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await _setup_entry_with_loadsctrl(hass, config_entry)

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.device_id = 999
    mock_update.name = "Unknown Controller"
    mock_update.raw_data = {"id": 999, "power": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    # Should not raise
    coordinator._merge_updates(mock_update_list)

    assert coordinator.data.loadsctrl_meters[100].power == 1200


async def test_merge_updates_known_loadsctrl_relay(hass):
    """Test merging an update for a known load (shed event)."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await _setup_entry_with_loadsctrl(hass, config_entry)

    coordinator = config_entry.runtime_data.coordinator

    # Full-snapshot update: the controller shed the oven
    mock_update = MagicMock()
    mock_update.device_id = 201
    mock_update.name = "Oven"
    mock_update.raw_data = {"id": 201, "detached": 1, "enabled": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    coordinator._merge_updates(mock_update_list)

    load = coordinator.data.loadsctrl_relays[201]
    assert load.detached is True
    # Fields not present in the update should be preserved
    assert load.priority == 1
    assert load.name == "Oven"


async def test_merge_updates_unknown_loadsctrl_relay_ignored(hass):
    """Test that updates for unknown loads are silently ignored."""
    config_entry = MockConfigEntry(domain=DOMAIN, data=MOCK_CONFIG, entry_id="test")
    config_entry.add_to_hass(hass)

    await _setup_entry_with_loadsctrl(hass, config_entry)

    coordinator = config_entry.runtime_data.coordinator

    mock_update = MagicMock()
    mock_update.device_id = 999
    mock_update.name = "Unknown Load"
    mock_update.raw_data = {"id": 999, "detached": 1}

    mock_update_list = _mock_update_list()
    mock_update_list.get_typed_by_device_type.return_value = [mock_update]

    # Should not raise
    coordinator._merge_updates(mock_update_list)

    assert coordinator.data.loadsctrl_relays[201].detached is False
    assert len(coordinator.data.loadsctrl_relays) == 2


# --- Pending resync, unexpected errors, concurrent refreshes, close ---


async def test_failed_resync_stays_pending_and_is_retried(
    hass, bypass_get_data, caplog
):
    """Test that a resync that fails is retried after the delay, not dropped."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator

    polls = 0

    async def _fake_get_updates():
        nonlocal polls
        polls += 1
        if polls == 1:
            raise CameDomoticApiClientTimeoutError("no answer")
        if polls == 2:
            # The failed resync is pending, but not due yet
            assert coordinator._resync_reason == "after long-poll error"
            return UpdateList()
        if polls == 3:
            # Not retried before RESYNC_RETRY_DELAY: let the delay elapse
            assert update_data.await_count == 1
            coordinator._resync_retry_at = 0
            return UpdateList()
        raise asyncio.CancelledError

    update_data = AsyncMock(side_effect=[UpdateFailed("busy"), coordinator.data])
    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(coordinator, "_async_update_data", update_data),
        patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    assert update_data.await_count == 2
    assert coordinator._resync_reason is None
    assert coordinator._resync_failures == 0
    assert "Full refresh (after long-poll error) failed: busy" in caplog.text


async def test_repeated_resync_failures_log_once(hass, bypass_get_data, caplog):
    """Test that only the first of consecutive resync failures is a warning."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator

    with patch.object(
        coordinator, "_async_update_data", side_effect=UpdateFailed("busy")
    ):
        caplog.set_level(logging.DEBUG)
        assert await coordinator._async_full_refresh("first")
        assert await coordinator._async_full_refresh("second")

    levels = {
        r.getMessage().split(" failed")[0]: r.levelno
        for r in caplog.records
        if "Full refresh (" in r.getMessage()
    }
    assert levels == {
        "Full refresh (first)": logging.WARNING,
        "Full refresh (second)": logging.DEBUG,
    }
    assert coordinator._resync_reason == "second"


async def test_resync_requested_during_refresh_stays_pending(hass, bypass_get_data):
    """Test that a refresh only clears the resync requests made before it."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator
    data = coordinator.data

    async def _fetch():
        coordinator._request_resync("requested meanwhile")
        return data

    with patch.object(coordinator, "_async_update_data", side_effect=_fetch):
        assert await coordinator._async_full_refresh("first")

    assert coordinator._resync_reason == "requested meanwhile"


async def test_long_poll_loop_survives_unexpected_error(hass, bypass_get_data, caplog):
    """Test that an unexpected exception is logged and followed by a resync."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator

    polls = 0

    async def _fake_get_updates():
        nonlocal polls
        polls += 1
        if polls == 1:
            raise RuntimeError("boom")
        raise asyncio.CancelledError

    with (
        patch.object(
            coordinator.api, "async_get_updates", side_effect=_fake_get_updates
        ),
        patch.object(
            coordinator,
            "_async_update_data",
            new_callable=AsyncMock,
            return_value=coordinator.data,
        ) as update_data,
        patch("custom_components.came_domotic.coordinator.asyncio.sleep") as mock_sleep,
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator._async_long_poll_loop()

    assert "Unexpected error in long-poll loop" in caplog.text
    mock_sleep.assert_awaited_once_with(RECONNECT_DELAY)
    update_data.assert_awaited_once()
    assert polls == 2


async def test_session_recycle_requests_resync(hass, bypass_get_data):
    """Test that a successful recycle leaves a resync for the loop."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator
    coordinator._long_poll_count = SESSION_RECYCLE_THRESHOLD

    with patch.object(coordinator.api, "async_reconnect", new_callable=AsyncMock):
        assert await coordinator._async_recycle_session()

    assert coordinator._long_poll_count == 0
    assert coordinator._resync_reason == "after session recycle"


def _thermo_only(update):
    """Return an UpdateList mock holding one thermo zone update."""
    update_list = _mock_update_list()
    update_list.get_typed_by_device_type.side_effect = lambda device_type: (
        [update] if device_type == DeviceType.THERMOSTAT else []
    )
    return update_list


async def test_async_resync_replays_updates_received_meanwhile(hass, bypass_get_data):
    """Test that a concurrent refresh does not overwrite newer updates."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator
    coordinator.data.thermo_zones = {1: _real_thermo_zone(1, "Living Room")}

    # Snapshot taken before the update below reaches the long-poll loop
    snapshot = CameDomoticServerData(
        thermo_zones={1: _real_thermo_zone(1, "Living Room", temperature=20.0)}
    )
    update = MagicMock()
    update.act_id = 1
    update.raw_data = {"act_id": 1, "temp_dec": 225}

    async def _slow_fetch():
        # The long-poll loop receives an update while the fetch is running
        with (
            patch.object(
                coordinator.api,
                "async_get_updates",
                return_value=_thermo_only(update),
            ),
            patch("custom_components.came_domotic.coordinator.asyncio.sleep"),
        ):
            assert await coordinator._async_long_poll_iteration()
        assert coordinator.data.thermo_zones[1].temperature == 22.5
        return snapshot

    with patch.object(coordinator, "_async_update_data", side_effect=_slow_fetch):
        await coordinator.async_resync("test")

    assert coordinator.data is snapshot
    assert coordinator.data.thermo_zones[1].temperature == 22.5
    assert coordinator._replay_buffers == []


async def test_async_resync_discarded_when_superseded(hass, bypass_get_data):
    """Test that a concurrent refresh is dropped if a newer one was published."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator
    current = coordinator.data

    async def _slow_fetch():
        # An inline refresh (e.g. after a plant update) completes meanwhile
        coordinator._refresh_generation += 1
        return CameDomoticServerData()

    with patch.object(coordinator, "_async_update_data", side_effect=_slow_fetch):
        await coordinator.async_resync("test")

    assert coordinator.data is current


async def test_async_resync_failures(hass, bypass_get_data):
    """Test that async_resync raises, starts reauth, and keeps the data."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator
    current = coordinator.data

    with (
        patch.object(
            coordinator, "_async_update_data", side_effect=UpdateFailed("busy")
        ),
        pytest.raises(UpdateFailed),
    ):
        await coordinator.async_resync("test")
    # The long-poll loop keeps delivering updates: no resync is needed
    assert coordinator._resync_reason is None
    assert coordinator.data is current
    assert coordinator.last_update_success

    with (
        patch.object(
            coordinator,
            "_async_update_data",
            side_effect=ConfigEntryAuthFailed("bad creds"),
        ),
        patch.object(config_entry, "async_start_reauth") as mock_reauth,
        pytest.raises(ConfigEntryAuthFailed),
    ):
        await coordinator.async_resync("test")
    mock_reauth.assert_called_once_with(hass)
    assert coordinator._replay_buffers == []


async def test_start_long_poll_after_close_is_ignored(hass, bypass_get_data):
    """Test that no long-poll task starts once the entry is unloading."""
    config_entry = await _setup_entry(hass)
    coordinator = config_entry.runtime_data.coordinator

    await coordinator.async_close()
    _REAL_START_LONG_POLL(coordinator)

    assert coordinator._long_poll_task is None
