"""CAME Domotic API Client."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
import functools
import logging
import time
from typing import Any

from aiocamedomotic import CameDomoticAPI
from aiocamedomotic.errors import (
    CameDomoticAuthError,
    CameDomoticError,
    CameDomoticServerError,
    CameDomoticServerNotFoundError,
    CameDomoticServerTimeoutError,
)
from aiocamedomotic.models import (
    AnalogIn,
    AnalogSensor,
    Camera,
    DigitalInput,
    EnergyMeter,
    Light,
    LightStatus,
    LoadsCtrlMeter,
    LoadsCtrlRelay,
    MapPage,
    Opening,
    OpeningStatus,
    PlantTopology,
    Relay,
    RelayStatus,
    Scenario,
    ServerDateTime,
    ServerInfo,
    TerminalGroup,
    ThermoZone,
    ThermoZoneFanSpeed,
    ThermoZoneMode,
    ThermoZoneSeason,
    Timer,
    UpdateList,
    User,
)
import aiohttp

from .const import RECONNECT_DRAIN_TIMEOUT

_LOGGER: logging.Logger = logging.getLogger(__package__)


class CameDomoticApiClientError(Exception):
    """Base exception for API client errors."""


class CameDomoticApiClientCommunicationError(
    CameDomoticApiClientError,
):
    """Exception for communication errors."""


class CameDomoticApiClientAuthenticationError(
    CameDomoticApiClientError,
):
    """Exception for authentication errors."""


class CameDomoticApiClientTimeoutError(
    CameDomoticApiClientCommunicationError,
):
    """Exception for request timeouts (the server did not answer at all).

    For long-poll calls this is an anomaly, not an idle plant: since
    aiocamedomotic 1.16 a quiet long-poll window returns an empty
    UpdateList instead. Updates may have been lost, so callers should
    resynchronize the full state before polling again.
    """


def _translate_errors[T](
    func: Callable[..., Coroutine[Any, Any, T]],
) -> Callable[..., Coroutine[Any, Any, T]]:
    """Translate aiocamedomotic errors to integration errors."""

    @functools.wraps(func)
    async def wrapper(self: CameDomoticApiClient, *args: Any, **kwargs: Any) -> T:
        api = self._api
        if api is None:
            raise CameDomoticApiClientError("Not initialized")
        # Track the call on the session it uses, so async_reconnect() can let
        # it finish before logging that session out.
        done: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        in_flight = self._in_flight.setdefault(api, set())
        in_flight.add(done)
        try:
            return await func(self, *args, **kwargs)
        except CameDomoticAuthError as err:
            raise CameDomoticApiClientAuthenticationError(
                "Invalid credentials",
            ) from err
        except CameDomoticServerTimeoutError as err:
            raise CameDomoticApiClientTimeoutError(
                f"Request timed out: {err}",
            ) from err
        except CameDomoticServerError as err:
            raise CameDomoticApiClientCommunicationError(
                f"Server error: {err}",
            ) from err
        except CameDomoticError as err:
            raise CameDomoticApiClientError(
                f"Error: {err}",
            ) from err
        finally:
            done.set_result(None)
            in_flight.discard(done)
            if not in_flight and self._in_flight.get(api) is in_flight:
                del self._in_flight[api]

    return wrapper


class CameDomoticApiClient:
    """CAME Domotic API Client wrapping aiocamedomotic."""

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        websession: aiohttp.ClientSession,
    ) -> None:
        """Initialize the API client."""
        self._host = host
        self._username = username
        self._password = password
        self._websession = websession
        self._api: CameDomoticAPI | None = None
        # Calls still running, per session (see _translate_errors)
        self._in_flight: dict[CameDomoticAPI, set[asyncio.Future[None]]] = {}

    @property
    def is_connected(self) -> bool:
        """Return True if the API client has an active connection."""
        return self._api is not None

    async def async_connect(self) -> None:
        """Create the CameDomoticAPI instance (validates host reachability)."""
        _LOGGER.debug("Connecting to CAME server at %s", self._host)
        try:
            self._api = await CameDomoticAPI.async_create(
                self._host,
                self._username,
                self._password,
                websession=self._websession,
                close_websession_on_disposal=False,
            )
        except CameDomoticServerNotFoundError as err:
            _LOGGER.debug("Server not found at %s", self._host)
            raise CameDomoticApiClientCommunicationError(
                f"Unable to reach server at {self._host}",
            ) from err
        except CameDomoticError as err:
            _LOGGER.debug("Error connecting to server at %s: %s", self._host, err)
            raise CameDomoticApiClientError(
                f"Error connecting to server at {self._host}",
            ) from err
        _LOGGER.debug("Successfully connected to CAME server at %s", self._host)

    @_translate_errors
    async def async_get_server_info(self) -> ServerInfo:
        """Get server info (triggers lazy auth on first call)."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching server info from %s", self._host)
        return await self._api.async_get_server_info()

    @_translate_errors
    async def async_get_thermo_zones(self) -> list[ThermoZone]:
        """Fetch thermoregulation zones from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching thermo zones from %s", self._host)
        zones = await self._api.async_get_thermo_zones()
        _LOGGER.debug("Fetched %d thermo zone(s)", len(zones))
        return zones

    @_translate_errors
    async def async_get_openings(self) -> list[Opening]:
        """Fetch openings from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching openings from %s", self._host)
        openings = await self._api.async_get_openings()
        _LOGGER.debug("Fetched %d opening(s)", len(openings))
        return openings

    @_translate_errors
    async def async_set_opening_status(
        self, opening: Opening, status: OpeningStatus
    ) -> None:
        """Set the status (motor direction) of an opening.

        Args:
            opening: The Opening object to control.
            status: The desired OpeningStatus (STOPPED, OPENING, CLOSING,
                    SLAT_OPEN, SLAT_CLOSE).
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Setting opening '%s' (open_act_id=%d) to %s",
            opening.name,
            opening.open_act_id,
            status.name,
        )
        await opening.async_set_status(status)

    @_translate_errors
    async def async_get_lights(self) -> list[Light]:
        """Fetch lights from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching lights from %s", self._host)
        lights = await self._api.async_get_lights()
        _LOGGER.debug("Fetched %d light(s)", len(lights))
        return lights

    @_translate_errors
    async def async_get_digital_inputs(self) -> list[DigitalInput]:
        """Fetch digital inputs from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching digital inputs from %s", self._host)
        digital_inputs = await self._api.async_get_digital_inputs()
        _LOGGER.debug("Fetched %d digital input(s)", len(digital_inputs))
        return digital_inputs

    @_translate_errors
    async def async_get_analog_sensors(self) -> list[AnalogSensor]:
        """Fetch analog sensors from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching analog sensors from %s", self._host)
        sensors = await self._api.async_get_analog_sensors()
        _LOGGER.debug("Fetched %d analog sensor(s)", len(sensors))
        return sensors

    @_translate_errors
    async def async_get_analog_inputs(self) -> list[AnalogIn]:
        """Fetch analog inputs from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching analog inputs from %s", self._host)
        inputs = await self._api.async_get_analog_inputs()
        _LOGGER.debug("Fetched %d analog input(s)", len(inputs))
        return inputs

    @_translate_errors
    async def async_get_relays(self) -> list[Relay]:
        """Fetch relays from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching relays from %s", self._host)
        relays = await self._api.async_get_relays()
        _LOGGER.debug("Fetched %d relay(s)", len(relays))
        return relays

    @_translate_errors
    async def async_get_energy_meters(self) -> list[EnergyMeter]:
        """Fetch energy meters from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching energy meters from %s", self._host)
        meters = await self._api.async_get_energy_meters()
        _LOGGER.debug("Fetched %d energy meter(s)", len(meters))
        return meters

    @_translate_errors
    async def async_get_loadsctrl_meters(self) -> list[LoadsCtrlMeter]:
        """Fetch load shedding controllers from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching loads control meters from %s", self._host)
        controllers = await self._api.async_get_loadsctrl_meters()
        _LOGGER.debug("Fetched %d loads control meter(s)", len(controllers))
        return controllers

    @_translate_errors
    async def async_get_loadsctrl_relays(
        self, controller: LoadsCtrlMeter
    ) -> list[LoadsCtrlRelay]:
        """Fetch the loads managed by a load shedding controller."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Fetching loads for controller '%s' (id=%d) from %s",
            controller.name,
            controller.id,
            self._host,
        )
        relays = await controller.async_get_relays()
        _LOGGER.debug("Fetched %d load(s)", len(relays))
        return relays

    @_translate_errors
    async def async_set_loadsctrl_relay_enabled(
        self, relay: LoadsCtrlRelay, *, enabled: bool
    ) -> None:
        """Set whether a load participates in load shedding.

        Note: loadsctrl commands key on ``relay.id``, not ``act_id``.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Setting load '%s' (id=%d) shedding participation to %s",
            relay.name,
            relay.id,
            enabled,
        )
        await relay.async_set_enabled(enabled)

    @_translate_errors
    async def async_get_cameras(self) -> list[Camera]:
        """Fetch TVCC cameras from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching cameras from %s", self._host)
        cameras = await self._api.async_get_cameras()
        _LOGGER.debug("Fetched %d camera(s)", len(cameras))
        return cameras

    @_translate_errors
    async def async_get_map_pages(self) -> list[MapPage]:
        """Fetch map pages (floor plans) from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching map pages from %s", self._host)
        pages = await self._api.async_get_map_pages()
        _LOGGER.debug("Fetched %d map page(s)", len(pages))
        return pages

    @_translate_errors
    async def async_set_relay_status(self, relay: Relay, status: RelayStatus) -> None:
        """Set the status of a relay.

        Args:
            relay: The Relay object to control.
            status: The desired RelayStatus (ON, OFF).
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Setting relay '%s' (act_id=%d) to %s",
            relay.name,
            relay.act_id,
            status.name,
        )
        await relay.async_set_status(status)

    @_translate_errors
    async def async_get_timers(self) -> list[Timer]:
        """Fetch timers from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching timers from %s", self._host)
        timers = await self._api.async_get_timers()
        _LOGGER.debug("Fetched %d timer(s)", len(timers))
        return timers

    @_translate_errors
    async def async_enable_timer(self, timer: Timer) -> None:
        """Enable a timer globally.

        Args:
            timer: The Timer object to enable.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Enabling timer '%s' (id=%d)", timer.name, timer.id)
        await timer.async_enable()

    @_translate_errors
    async def async_disable_timer(self, timer: Timer) -> None:
        """Disable a timer globally.

        Args:
            timer: The Timer object to disable.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Disabling timer '%s' (id=%d)", timer.name, timer.id)
        await timer.async_disable()

    @_translate_errors
    async def async_enable_timer_day(self, timer: Timer, day: int) -> None:
        """Enable a timer for a specific day of the week.

        Args:
            timer: The Timer object to modify.
            day: Day index (0=Monday through 6=Sunday).
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Enabling day %d for timer '%s' (id=%d)", day, timer.name, timer.id
        )
        await timer.async_enable_day(day)

    @_translate_errors
    async def async_disable_timer_day(self, timer: Timer, day: int) -> None:
        """Disable a timer for a specific day of the week.

        Args:
            timer: The Timer object to modify.
            day: Day index (0=Monday through 6=Sunday).
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Disabling day %d for timer '%s' (id=%d)", day, timer.name, timer.id
        )
        await timer.async_disable_day(day)

    @_translate_errors
    async def async_set_timer_timetable(
        self, timer: Timer, slots: list[tuple[int, int, int] | None]
    ) -> None:
        """Set the timetable slots for a timer.

        Args:
            timer: The Timer object to modify.
            slots: Exactly 4 entries — each a (hour, min, sec) tuple or None.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Setting timetable for timer '%s' (id=%d): %s",
            timer.name,
            timer.id,
            slots,
        )
        await timer.async_set_timetable(slots)

    @_translate_errors
    async def async_set_light_status(
        self,
        light: Light,
        status: LightStatus,
        brightness: int | None = None,
        rgb: list[int] | None = None,
    ) -> None:
        """Set the status of a light.

        Args:
            light: The Light object to control.
            status: The desired LightStatus (ON, OFF).
            brightness: Optional brightness percentage (0-100) for dimmers/RGB.
            rgb: Optional [R, G, B] color values (0-255) for RGB lights.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Setting light '%s' (act_id=%d) to %s (brightness=%s, rgb=%s)",
            light.name,
            light.act_id,
            status.name,
            brightness,
            rgb,
        )
        await light.async_set_status(status, brightness=brightness, rgb=rgb)

    @_translate_errors
    async def async_get_scenarios(self) -> list[Scenario]:
        """Fetch scenarios from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching scenarios from %s", self._host)
        scenarios = await self._api.async_get_scenarios()
        _LOGGER.debug("Fetched %d scenario(s)", len(scenarios))
        return scenarios

    @_translate_errors
    async def async_activate_scenario(self, scenario: Scenario) -> None:
        """Activate a scenario on the CAME Domotic server.

        Args:
            scenario: The Scenario object to activate.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Activating scenario '%s' (id=%d)", scenario.name, scenario.id)
        await scenario.async_activate()

    @_translate_errors
    async def async_start_scenario_recording(self, name: str) -> None:
        """Start recording a new custom scenario on the CAME Domotic server.

        Args:
            name: Name for the new scenario (must be non-empty).
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Starting recording of scenario '%s'", name)
        await self._api.async_start_scenario_recording(name)

    @_translate_errors
    async def async_stop_scenario_recording(self) -> Scenario | None:
        """Stop the ongoing scenario recording and save the new scenario.

        Returns:
            The newly created Scenario, or None if it could not be identified.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Stopping scenario recording")
        scenario = await self._api.async_stop_scenario_recording()
        if scenario is not None:
            _LOGGER.debug(
                "Scenario recording saved as '%s' (id=%d)", scenario.name, scenario.id
            )
        return scenario

    @_translate_errors
    async def async_rename_scenario(self, scenario: Scenario, name: str) -> None:
        """Rename a scenario on the CAME Domotic server.

        Args:
            scenario: The Scenario object to rename.
            name: The new name for the scenario (must be non-empty).
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Renaming scenario '%s' (id=%d) to '%s'", scenario.name, scenario.id, name
        )
        await scenario.async_rename(name)

    @_translate_errors
    async def async_delete_scenario(self, scenario: Scenario) -> None:
        """Delete a scenario from the CAME Domotic server (irreversible).

        Args:
            scenario: The Scenario object to delete.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Deleting scenario '%s' (id=%d)", scenario.name, scenario.id)
        await scenario.async_delete()

    @_translate_errors
    async def async_reset_energy_counters(self) -> None:
        """Reset the stored energy history of all meters (irreversible)."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Resetting energy counters on %s", self._host)
        await self._api.async_reset_energy_counters()

    @_translate_errors
    async def async_get_server_datetime(self) -> ServerDateTime:
        """Get the current date, time, and timezone of the CAME server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching server datetime from %s", self._host)
        return await self._api.async_get_server_datetime()

    @_translate_errors
    async def async_get_topology(self) -> PlantTopology:
        """Fetch the plant topology (floors and rooms) from the CAME server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching topology from %s", self._host)
        topology = await self._api.async_get_topology()
        total_rooms = sum(len(f.rooms) for f in topology.floors)
        _LOGGER.debug(
            "Fetched topology: %d floor(s), %d room(s)",
            len(topology.floors),
            total_rooms,
        )
        return topology

    @_translate_errors
    async def async_set_thermo_season(self, season: ThermoZoneSeason) -> None:
        """Set the global thermoregulation season."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Setting thermo season to %s", season.name)
        await self._api.async_set_thermo_season(season)

    @_translate_errors
    async def async_set_thermo_zone_mode(
        self, zone: ThermoZone, mode: ThermoZoneMode
    ) -> None:
        """Set the operating mode of a thermo zone.

        Args:
            zone: The ThermoZone object to control.
            mode: The desired ThermoZoneMode (OFF, MANUAL, AUTO, JOLLY).
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Setting thermo zone '%s' (act_id=%d) mode to %s",
            zone.name,
            zone.act_id,
            mode.name,
        )
        await zone.async_set_mode(mode)

    @_translate_errors
    async def async_set_thermo_zone_config(
        self,
        zone: ThermoZone,
        mode: ThermoZoneMode,
        set_point: float,
        *,
        fan_speed: ThermoZoneFanSpeed | None = None,
    ) -> None:
        """Set mode, target temperature, and optionally fan speed of a thermo zone.

        Args:
            zone: The ThermoZone object to control.
            mode: The desired ThermoZoneMode.
            set_point: The target temperature in degrees Celsius.
            fan_speed: Optional fan speed setting.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Setting thermo zone '%s' (act_id=%d) config: "
            "mode=%s, set_point=%.1f, fan_speed=%s",
            zone.name,
            zone.act_id,
            mode.name,
            set_point,
            fan_speed.name if fan_speed else None,
        )
        await zone.async_set_config(mode, set_point, fan_speed=fan_speed)

    @_translate_errors
    async def async_set_thermo_zone_fan_speed(
        self, zone: ThermoZone, fan_speed: ThermoZoneFanSpeed
    ) -> None:
        """Set the fan speed of a thermo zone.

        Args:
            zone: The ThermoZone object to control.
            fan_speed: The desired ThermoZoneFanSpeed.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Setting thermo zone '%s' (act_id=%d) fan speed to %s",
            zone.name,
            zone.act_id,
            fan_speed.name,
        )
        await zone.async_set_fan_speed(fan_speed)

    @_translate_errors
    async def async_get_users(self) -> list[User]:
        """Fetch users from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching users from %s", self._host)
        users = await self._api.async_get_users()
        _LOGGER.debug("Fetched %d user(s)", len(users))
        return users

    @_translate_errors
    async def async_add_user(
        self, username: str, password: str, group: str = "*"
    ) -> User:
        """Create a new user on the CAME Domotic server.

        Args:
            username: Login name for the new user.
            password: Initial password for the new user.
            group: Permission group name (e.g., "ETI/Domo"). Defaults to "*".
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug(
            "Creating user '%s' with group '%s' on %s", username, group, self._host
        )
        user = await self._api.async_add_user(username, password, group=group)
        _LOGGER.debug("User '%s' created successfully", username)
        return user

    @_translate_errors
    async def async_delete_user(self, user: User) -> None:
        """Delete a user from the CAME Domotic server.

        Args:
            user: The User object to delete.

        Raises:
            ValueError: If attempting to delete the currently authenticated user.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Deleting user '%s' on %s", user.name, self._host)
        await user.async_delete()
        _LOGGER.debug("User '%s' deleted successfully", user.name)

    @_translate_errors
    async def async_change_user_password(
        self, user: User, current_password: str, new_password: str
    ) -> None:
        """Change a user's password on the CAME Domotic server.

        Args:
            user: The User object whose password to change.
            current_password: The user's current password.
            new_password: The desired new password.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Changing password for user '%s' on %s", user.name, self._host)
        await user.async_change_password(current_password, new_password)
        _LOGGER.debug("Password changed for user '%s'", user.name)

    @_translate_errors
    async def async_get_terminal_groups(self) -> list[TerminalGroup]:
        """Fetch terminal groups from the CAME Domotic server."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Fetching terminal groups from %s", self._host)
        groups = await self._api.async_get_terminal_groups()
        _LOGGER.debug("Fetched %d terminal group(s)", len(groups))
        return groups

    @_translate_errors
    async def async_ping(self) -> float:
        """Ping the CAME server and return round-trip latency in milliseconds."""
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Pinging CAME server at %s", self._host)
        latency_ms = await self._api.async_ping()
        _LOGGER.debug("Ping response from %s: %.1f ms", self._host, latency_ms)
        return latency_ms

    @_translate_errors
    async def async_get_updates(self) -> UpdateList:
        """Long-poll the CAME server for device state changes.

        Uses the library defaults: the server holds the request open for up
        to 25 seconds and answers as soon as at least one update exists, with
        a 40-second HTTP timeout. If nothing changes within the window, an
        empty UpdateList is returned: the normal outcome on an idle plant.

        Only one call at a time may run on the underlying CameDomoticAPI
        instance (a concurrent call raises RuntimeError).

        Returns:
            An UpdateList with the pending device updates, possibly empty.
        """
        assert self._api is not None  # noqa: S101  # nosec B101
        _LOGGER.debug("Starting long-poll for updates")
        start = time.monotonic()
        result = await self._api.async_get_updates()
        elapsed = time.monotonic() - start
        _LOGGER.debug(
            "Long-poll returned %d update(s) after %.1fs", len(result), elapsed
        )
        return result

    async def async_reconnect(self) -> None:
        """Replace the API session with a fresh one (new login).

        The new session is created before the old one is disposed, so new
        calls from other callers (e.g. the ping coordinator) never see a
        disconnected client. Calls still running on the old session are given
        up to RECONNECT_DRAIN_TIMEOUT seconds to finish before it is logged
        out. If connecting fails, the old session is kept.
        """
        _LOGGER.debug("Reconnecting to CAME server at %s", self._host)
        old_api = self._api
        await self.async_connect()
        if old_api is None:
            return
        pending = self._in_flight.pop(old_api, set())
        if pending:
            _LOGGER.debug(
                "Waiting for %d call(s) on the old session to finish", len(pending)
            )
            await asyncio.wait(pending, timeout=RECONNECT_DRAIN_TIMEOUT)
        # Never raises: aiocamedomotic logs and swallows logout errors
        await old_api.async_dispose()

    async def async_dispose(self) -> None:
        """Clean up the API connection."""
        _LOGGER.debug("Disposing API connection")
        if self._api:
            await self._api.async_dispose()
            self._api = None
