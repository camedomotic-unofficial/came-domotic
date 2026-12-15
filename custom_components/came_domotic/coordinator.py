"""Push-based DataUpdateCoordinator for CAME Domotic.

Uses a background long-polling task to receive incremental device state
updates from the CAME server. The coordinator performs a full data fetch
on initial setup (one API call per device type), then switches to
long-polling for real-time updates via async_get_updates().
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from aiocamedomotic.models import DeviceType, ServerFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    CameDomoticApiClient,
    CameDomoticApiClientAuthenticationError,
    CameDomoticApiClientError,
)
from .const import (
    DOMAIN,
    RECONNECT_DELAY,
    RESYNC_RETRY_DELAY,
    SESSION_RECYCLE_THRESHOLD,
    UPDATE_THROTTLE_DELAY,
)
from .models import CameDomoticServerData

if TYPE_CHECKING:
    from .ping_coordinator import CameDomoticPingCoordinator

_LOGGER: logging.Logger = logging.getLogger(__name__)


class CameDomoticDataUpdateCoordinator(DataUpdateCoordinator[CameDomoticServerData]):
    """Coordinator that manages push-based data updates via long polling.

    On first refresh, performs a full data fetch from the CAME server.
    After that, a background task long-polls for incremental updates
    and pushes them to entities via async_set_updated_data().
    """

    config_entry: ConfigEntry
    data: CameDomoticServerData

    def __init__(
        self,
        hass: HomeAssistant,
        client: CameDomoticApiClient,
        config_entry: ConfigEntry,
    ) -> None:
        """Initialize the push-based coordinator.

        Args:
            hass: The Home Assistant instance.
            client: The API client for communicating with the CAME server.
            config_entry: The config entry associated with this coordinator.
        """
        self.api = client
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} ({config_entry.unique_id})",
            config_entry=config_entry,
            # No update_interval: this is a push-based coordinator.
        )
        self._long_poll_task: asyncio.Task[None] | None = None
        # A long-poll task that has been cancelled but may not have finished
        # yet. A newly started task waits for it before its first poll, so two
        # polls never overlap on the same API session (which would duplicate
        # updates, and makes aiocamedomotic raise RuntimeError).
        self._stopping_long_poll_task: asyncio.Task[None] | None = None
        # Tracks successful long-poll calls to trigger periodic session recycling.
        # See _async_recycle_session() for why this is needed.
        self._long_poll_count: int = 0
        # Consecutive failed long-poll calls. Only the first one of a series
        # is logged as a warning: until the ping coordinator notices that the
        # server is down, the loop retries every RECONNECT_DELAY seconds.
        self._long_poll_failures: int = 0
        # True only while listeners are being notified of an incremental
        # long-poll update (as opposed to a full refresh). Entities that
        # infer events from state transitions use it to ignore transitions
        # that a resync reveals after the fact.
        self.last_update_incremental: bool = False
        # Tracks whether the server was reachable on the last long-poll attempt.
        # Set to False on communication errors so entities report unavailable.
        self._server_available: bool = True
        # True when the entry was set up while the server was offline.
        # On first successful ping, the entry is reloaded to discover devices.
        self._started_offline: bool = False
        # Reason of a pending full resync, or None. Set when updates may have
        # been lost (long-poll error, failed refresh, new session); only a
        # successful full refresh clears it. The long-poll loop retries it
        # between polls, at most every RESYNC_RETRY_DELAY seconds.
        self._resync_reason: str | None = None
        self._resync_retry_at: float = 0.0
        # Consecutive failed resync attempts: only the first one is a warning.
        self._resync_failures: int = 0
        # Incremented on each resync request, so that a refresh only clears
        # the requests made before it started.
        self._resync_seq: int = 0
        # Incremented each time a full refresh is published. A refresh that
        # runs alongside the long-poll loop is dropped if a newer one was
        # published while it was fetching.
        self._refresh_generation: int = 0
        # One buffer per full refresh running alongside the long-poll loop:
        # incremental updates received meanwhile are replayed on top of its
        # snapshot, which may be older than them.
        self._replay_buffers: list[list] = []
        # Set when the entry unloads: no long-poll task may start afterwards.
        self._closed: bool = False
        _LOGGER.debug("Coordinator initialized (push-based, no polling interval)")

    @property
    def server_available(self) -> bool:
        """Return True if the ping coordinator last reported the server as reachable."""
        return self._server_available

    def attach_ping_coordinator(
        self, ping_coordinator: CameDomoticPingCoordinator
    ) -> None:
        """Subscribe to the ping coordinator to drive availability and long-poll.

        The ping coordinator is the single authority on server connectivity:
        - When ping fails: the long-poll loop is stopped and entities are marked
          unavailable until the server comes back.
        - When ping recovers: the long-poll loop is restarted and entities become
          available again.

        This way the long-poll loop only handles data updates, not connectivity.
        """

        @callback
        def _on_ping_update() -> None:
            connected = ping_coordinator.data.connected
            if connected and not self._server_available:
                if self._started_offline:
                    # First successful connection after offline startup.
                    # Reload the entry so platforms discover all devices.
                    _LOGGER.info(
                        "CAME server now reachable after offline startup; "
                        "reloading config entry to discover devices"
                    )
                    self.hass.async_create_task(
                        self.hass.config_entries.async_reload(
                            self.config_entry.entry_id
                        )
                    )
                    return
                _LOGGER.info(
                    "CAME server reachable again; "
                    "refreshing data before resuming long-poll"
                )
                self._server_available = True
                # Tied to the entry, so it is cancelled when the entry unloads
                self.config_entry.async_create_background_task(
                    self.hass,
                    self._async_refresh_and_resume(),
                    name=f"{DOMAIN}_resume_{self.config_entry.entry_id}",
                )
            elif not connected and self._server_available:
                _LOGGER.warning(
                    "CAME server unreachable (ping failed); pausing long-poll"
                )
                self._server_available = False
                self.async_update_listeners()
                if self._long_poll_task is not None:
                    self.hass.async_create_task(self.stop_long_poll())

        self.config_entry.async_on_unload(
            ping_coordinator.async_add_listener(_on_ping_update)
        )

    async def _async_refresh_and_resume(self) -> None:
        """Perform a full data refresh, then start the long-poll loop.

        Called when the server becomes reachable again after a disconnection.
        A full refresh ensures we pick up any state changes that occurred
        while the server was unreachable.
        """
        if not await self._async_full_refresh("after reconnect"):
            return
        if self._server_available:
            self.start_long_poll()
        else:
            _LOGGER.debug(
                "Server went unavailable during refresh; not starting long-poll"
            )

    async def _async_update_data(self) -> CameDomoticServerData:
        """Perform a full data fetch from the CAME server.

        Called during initial setup (async_config_entry_first_refresh) and
        when a plant configuration change is detected.

        Only fetches device types that the server advertises in its
        ``server_info.features`` list. This avoids sending unsupported
        commands to servers that lack certain device categories.
        """
        try:
            server_info = await self.api.async_get_server_info()
            features = server_info.features

            thermo_zones: list = []
            analog_sensors: list = []
            if ServerFeature.THERMOREGULATION in features:
                thermo_zones = await self.api.async_get_thermo_zones()
                analog_sensors = await self.api.async_get_analog_sensors()

            scenarios: list = []
            if ServerFeature.SCENARIOS in features:
                scenarios = await self.api.async_get_scenarios()

            openings: list = []
            if ServerFeature.OPENINGS in features:
                openings = await self.api.async_get_openings()

            lights: list = []
            if ServerFeature.LIGHTS in features:
                lights = await self.api.async_get_lights()

            digital_inputs: list = []
            if ServerFeature.DIGITALIN in features:
                digital_inputs = await self.api.async_get_digital_inputs()

            analog_inputs: list = []
            if ServerFeature.ANALOGIN in features:
                analog_inputs = await self.api.async_get_analog_inputs()

            relays: list = []
            if ServerFeature.RELAYS in features:
                relays = await self.api.async_get_relays()

            timers: list = []
            if ServerFeature.TIMERS in features:
                timers = await self.api.async_get_timers()

            energy_meters: list = []
            if ServerFeature.ENERGY in features:
                energy_meters = await self.api.async_get_energy_meters()

            loadsctrl_meters: list = []
            loadsctrl_relays: list = []
            if ServerFeature.LOADSCTRL in features:
                loadsctrl_meters = await self.api.async_get_loadsctrl_meters()
                for controller in loadsctrl_meters:
                    relays_of_controller = await self.api.async_get_loadsctrl_relays(
                        controller
                    )
                    loadsctrl_relays.extend(relays_of_controller)
        # Callers log these failures (Home Assistant's refresh cycle,
        # _async_full_refresh, async_resync callers), so only DEBUG here.
        except CameDomoticApiClientAuthenticationError as exception:
            _LOGGER.debug("Authentication failed during data update")
            raise ConfigEntryAuthFailed(exception) from exception
        except CameDomoticApiClientError as exception:
            _LOGGER.debug("Error updating data: %s", exception)
            raise UpdateFailed(exception) from exception

        # Cameras are fetched best-effort: the TVCC feature is not advertised
        # in server_info.features, and the API is marked as unverified, so
        # failures here must not abort the entire data update.
        cameras: list = []
        try:
            cameras = await self.api.async_get_cameras()
        except CameDomoticApiClientAuthenticationError as exception:
            _LOGGER.warning("Authentication failed fetching cameras")
            raise ConfigEntryAuthFailed(exception) from exception
        except CameDomoticApiClientError as err:
            _LOGGER.debug("Cameras not available on this server: %s", err)

        # Topology (floors/rooms) is structural metadata — fetch best-effort
        # so failures here don't abort the entire data update.
        # Preserve previous topology as fallback for transient failures.
        topology = getattr(self, "data", None) and self.data.topology
        try:
            topology = await self.api.async_get_topology()
        except CameDomoticApiClientAuthenticationError as exception:
            _LOGGER.warning("Authentication failed fetching topology")
            raise ConfigEntryAuthFailed(exception) from exception
        except CameDomoticApiClientError as err:
            _LOGGER.warning(
                "Failed to fetch topology, %s: %s",
                "keeping previous area data"
                if topology
                else "continuing without area data",
                err,
            )

        # Maps (floor plans) are structural metadata — fetch best-effort
        # so failures here don't abort the entire data update.
        maps_pages: list = []
        try:
            maps_pages = await self.api.async_get_map_pages()
        except CameDomoticApiClientAuthenticationError as exception:
            _LOGGER.warning("Authentication failed fetching maps")
            raise ConfigEntryAuthFailed(exception) from exception
        except CameDomoticApiClientError as err:
            _LOGGER.debug("Maps not available on this server: %s", err)

        _LOGGER.debug(
            "Full data fetch complete (features=%s): %d thermo zone(s), "
            "%d scenario(s), %d opening(s), %d light(s), "
            "%d digital input(s), %d analog sensor(s), %d analog input(s), "
            "%d relay(s), %d timer(s), %d energy meter(s), "
            "%d loads controller(s) with %d load(s), %d camera(s), "
            "%d map page(s), topology=%s",
            features,
            len(thermo_zones),
            len(scenarios),
            len(openings),
            len(lights),
            len(digital_inputs),
            len(analog_sensors),
            len(analog_inputs),
            len(relays),
            len(timers),
            len(energy_meters),
            len(loadsctrl_meters),
            len(loadsctrl_relays),
            len(cameras),
            len(maps_pages),
            f"{len(topology.floors)} floor(s)" if topology else "unavailable",
        )
        return CameDomoticServerData(
            server_info=server_info,
            thermo_zones={z.act_id: z for z in thermo_zones},
            scenarios={s.id: s for s in scenarios},
            openings={o.open_act_id: o for o in openings},
            lights={lt.act_id: lt for lt in lights},
            digital_inputs={di.act_id: di for di in digital_inputs},
            analog_sensors={s.act_id: s for s in analog_sensors},
            analog_inputs={ai.act_id: ai for ai in analog_inputs},
            relays={r.act_id: r for r in relays},
            timers={t.id: t for t in timers},
            cameras={c.id: c for c in cameras},
            maps={p.page_id: p for p in maps_pages},
            energy_meters={m.id: m for m in energy_meters},
            loadsctrl_meters={c.id: c for c in loadsctrl_meters},
            loadsctrl_relays={r.id: r for r in loadsctrl_relays},
            topology=topology,
        )

    def _request_resync(self, reason: str, *, delay: float = 0) -> None:
        """Mark a full resync as needed, to run in the long-poll loop.

        Args:
            reason: Short description of why, for logging.
            delay: Seconds to wait before the loop attempts it.
        """
        self._resync_reason = reason
        self._resync_retry_at = self.hass.loop.time() + delay
        self._resync_seq += 1

    async def _async_fetch_and_publish(self, reason: str, *, concurrent: bool) -> None:
        """Fetch the full state from the server and push it to entities.

        Args:
            reason: Short description of why the refresh runs.
            concurrent: True when the long-poll loop may be polling meanwhile.
                Incremental updates it receives during the fetch are then
                replayed on top of the (possibly older) snapshot, and the
                snapshot is dropped if a newer full refresh was published.
                When False (the loop is paused or not running), a failure
                leaves a resync pending, which the loop retries.

        Raises:
            ConfigEntryAuthFailed: Authentication failed (reauth is started).
            UpdateFailed: The fetch failed; the current data is kept.
        """
        generation = self._refresh_generation
        resync_seq = self._resync_seq
        replay: list = []
        if concurrent:
            self._replay_buffers.append(replay)
        try:
            try:
                new_data = await self._async_update_data()
            finally:
                if concurrent:
                    self._replay_buffers.remove(replay)
        except ConfigEntryAuthFailed:
            self.config_entry.async_start_reauth(self.hass)
            raise
        except UpdateFailed:
            if not concurrent:
                self._request_resync(reason, delay=RESYNC_RETRY_DELAY)
            raise

        if concurrent and generation != self._refresh_generation:
            _LOGGER.debug(
                "Full data refresh (%s) superseded by a newer one; discarded",
                reason,
            )
            return
        self._refresh_generation += 1
        # Updates lost before this fetch started are covered by it: clear
        # the pending resync unless a new one was requested meanwhile.
        if self._resync_seq == resync_seq:
            self._resync_reason = None
        self._resync_failures = 0
        if replay:
            _LOGGER.debug(
                "Replaying %d update batch(es) received during the refresh",
                len(replay),
            )
            self.data = new_data
            for update_list in replay:
                self._merge_updates(update_list)
        self.async_set_updated_data(new_data)
        _LOGGER.debug("Full data refresh (%s) succeeded", reason)

    async def async_resync(self, reason: str) -> None:
        """Fetch the full state while the long-poll loop keeps running.

        Use this instead of async_refresh() or async_request_refresh(): those
        would let the snapshot overwrite updates received during the fetch,
        and a failure would mark every entity unavailable.

        Args:
            reason: Short description of why the refresh runs, for logging.

        Raises:
            ConfigEntryAuthFailed: Authentication failed (reauth is started).
            UpdateFailed: The fetch failed; the current data is kept.
        """
        await self._async_fetch_and_publish(reason, concurrent=True)

    async def _async_full_refresh(self, reason: str) -> bool:
        """Resynchronize while no long-poll is in flight, logging failures.

        Used after a reconnect, a plant change or a long-poll anomaly. On an
        auth failure the reauth flow is started. On other failures the stale
        data is kept and the resync stays pending: the long-poll loop retries
        it. Availability is decided by the ping coordinator.

        Args:
            reason: Short description of why the refresh runs, for logging.

        Returns:
            False if authentication failed (callers should stop), else True.
        """
        try:
            await self._async_fetch_and_publish(reason, concurrent=False)
        except ConfigEntryAuthFailed:
            _LOGGER.warning(
                "Authentication failed during full refresh (%s), triggering reauth",
                reason,
            )
            return False
        except UpdateFailed as err:
            self._resync_failures += 1
            _LOGGER.log(
                logging.DEBUG if self._resync_failures > 1 else logging.WARNING,
                "Full refresh (%s) failed: %s. Keeping stale data, retrying in %ds",
                reason,
                err,
                RESYNC_RETRY_DELAY,
            )
        return True

    def start_long_poll(self) -> None:
        """Start the background long-polling task.

        Creates an asyncio task that continuously long-polls the CAME server
        for device state changes. Must be called after the initial data fetch.

        At most one task runs per coordinator (and therefore per API client).
        If a previous task is still being cancelled, the new one waits for it
        to finish before polling. Does nothing once the entry is unloading.
        """
        if self._closed:
            _LOGGER.debug("Coordinator closed, not starting the long-poll task")
            return
        if self._long_poll_task is not None and not self._long_poll_task.done():
            _LOGGER.warning("Long-poll task already running, not starting another")
            return
        self._long_poll_task = self.config_entry.async_create_background_task(
            self.hass,
            self._async_run_long_poll(self._stopping_long_poll_task),
            name=f"{DOMAIN}_long_poll_{self.config_entry.entry_id}",
        )
        _LOGGER.info("Long-poll background task started")

    async def async_close(self) -> None:
        """Stop the long-poll task for good (the entry is unloading)."""
        self._closed = True
        await self.stop_long_poll()

    async def stop_long_poll(self) -> None:
        """Stop the background long-polling task.

        Detaches and cancels the task, then waits for it to finish. Safe to
        call even if the task is not running. Because the task is detached
        first, start_long_poll() may be called while this is still waiting.
        """
        task = self._long_poll_task
        if task is None:
            # A stop may already be in progress (e.g. triggered by a failed
            # ping): wait for it too, so callers such as the entry unload
            # never dispose the API client while the task is still unwinding.
            stopping = self._stopping_long_poll_task
            if stopping is not None and not stopping.done():
                await asyncio.wait([stopping])
            return
        self._long_poll_task = None
        self._stopping_long_poll_task = task
        task.cancel()
        # asyncio.wait never raises the task's CancelledError, but still
        # propagates the cancellation of the caller.
        await asyncio.wait([task])
        if self._stopping_long_poll_task is task:
            self._stopping_long_poll_task = None
        _LOGGER.debug("Long-poll background task stopped")

    async def _async_run_long_poll(
        self, previous_task: asyncio.Task[None] | None
    ) -> None:
        """Wait for a previous long-poll task to end, then run the loop."""
        if previous_task is not None and not previous_task.done():
            _LOGGER.debug("Waiting for the previous long-poll task to finish")
            try:
                await asyncio.wait([previous_task])
            except asyncio.CancelledError:
                # Do not end before the previous task: whoever waits for this
                # task (stop_long_poll, a newer task) relies on that. The
                # previous task is already cancelled, so this is short.
                await asyncio.wait([previous_task])
                raise
        await self._async_long_poll_loop()

    async def _async_recycle_session(self) -> bool:
        """Replace the API session with a fresh login.

        aiocamedomotic numbers commands (cseq) with a per-session counter
        that only resets on login. Since Home Assistant runs continuously for
        weeks or months, a single session would live for a very long time and
        its counter would grow very large. The server is likely not designed
        for such long-running sessions, so the session is periodically
        replaced to keep it fresh.

        Updates queued on the old session are lost, so a full resync is
        requested. If the login fails, the old session is kept and the next
        attempt comes after another SESSION_RECYCLE_THRESHOLD polls.

        Runs inside the long-poll loop, so no poll is in flight meanwhile.

        Returns:
            False if authentication failed (the loop should stop), else True.
        """
        _LOGGER.info(
            "Recycling API session after %d long-poll calls",
            self._long_poll_count,
        )
        self._long_poll_count = 0
        try:
            await self.api.async_reconnect()
        except CameDomoticApiClientAuthenticationError:
            _LOGGER.warning(
                "Authentication failed during session recycle, triggering reauth"
            )
            self.config_entry.async_start_reauth(self.hass)
            return False
        except CameDomoticApiClientError as err:
            _LOGGER.warning(
                "Session recycle failed: %s. Keeping the current session", err
            )
            return True
        self._request_resync("after session recycle")
        _LOGGER.debug("Session recycled successfully")
        return True

    async def _async_long_poll_loop(self) -> None:
        """Run the long-polling loop in a background task.

        Continuously calls async_get_updates() to receive device state
        changes from the CAME server. Each call waits up to 25 seconds on
        the server side and returns as soon as there are updates.

        Outcomes of each call:
        - Empty UpdateList: normal on an idle plant; re-polls immediately.
        - Updates: applied as the devices' current state (snapshots), then
          waits UPDATE_THROTTLE_DELAY before the next poll. A plant
          configuration change triggers a full refresh instead.
        - Auth errors: triggers the reauth flow and exits the loop.
        - Any other error (including a server timeout, i.e. the server did
          not answer at all): updates may have been lost, so it backs off
          RECONNECT_DELAY, does a full refresh, and resumes polling.
          Persistent unreachability is handled by the ping coordinator,
          which stops this loop.
        - Unexpected exceptions: logged, then handled like an error, so the
          loop never dies silently while the server is reachable.
        - Cancellation: re-raised for clean shutdown.

        A resync that fails stays pending and is retried between polls
        (at most every RESYNC_RETRY_DELAY seconds) until it succeeds.

        The server discards unread updates after about 30 seconds, so all
        work between two polls is kept short. The full refresh after a plant
        change or an error runs inline on purpose: running it concurrently
        would let its snapshot overwrite updates received meanwhile.
        """
        _LOGGER.debug("Long-poll loop started")
        self._long_poll_failures = 0
        while True:
            try:
                if not await self._async_long_poll_iteration():
                    return
            except Exception:
                _LOGGER.exception(
                    "Unexpected error in long-poll loop; resynchronizing in %ds",
                    RECONNECT_DELAY,
                )
                self._request_resync("after unexpected error")
                await asyncio.sleep(RECONNECT_DELAY)

    async def _async_long_poll_iteration(self) -> bool:
        """Run one iteration of the long-poll loop.

        Returns:
            False if the loop should stop (authentication failed), else True.
        """
        if (
            self._long_poll_count >= SESSION_RECYCLE_THRESHOLD
            and not await self._async_recycle_session()
        ):
            return False

        if (
            self._resync_reason is not None
            and self.hass.loop.time() >= self._resync_retry_at
            and not await self._async_full_refresh(self._resync_reason)
        ):
            return False

        _LOGGER.debug("Long-poll iteration #%d", self._long_poll_count + 1)
        try:
            update_list = await self.api.async_get_updates()
        except CameDomoticApiClientAuthenticationError:
            _LOGGER.warning(
                "Authentication failed in long-poll loop, triggering reauth"
            )
            self.config_entry.async_start_reauth(self.hass)
            return False
        except CameDomoticApiClientError as err:
            self._long_poll_failures += 1
            _LOGGER.log(
                logging.DEBUG if self._long_poll_failures > 1 else logging.WARNING,
                "Long-poll failed: %s. Updates may have been lost; "
                "resynchronizing in %ds",
                err,
                RECONNECT_DELAY,
            )
            await asyncio.sleep(RECONNECT_DELAY)
            self._request_resync("after long-poll error")
            return True

        if self._long_poll_failures:
            _LOGGER.info(
                "Long-poll recovered after %d failed attempt(s)",
                self._long_poll_failures,
            )
            self._long_poll_failures = 0
        self._long_poll_count += 1

        if not update_list:
            # Idle plant: nothing changed within the server window.
            _LOGGER.debug("Long-poll window elapsed with no updates")
            return True

        if update_list.has_plant_update:
            # Plant configuration changed: requires a full refresh
            _LOGGER.info("Plant configuration changed, performing full data refresh")
            if not await self._async_full_refresh("after plant update"):
                return False
        else:
            # Incremental update: apply device snapshots to current state,
            # and keep them for refreshes running alongside (see async_resync)
            for buffer in self._replay_buffers:
                buffer.append(update_list)
            self._merge_updates(update_list)
            self._async_publish_incremental_update()

        # Throttle before next long-poll call
        await asyncio.sleep(UPDATE_THROTTLE_DELAY)
        return True

    @callback
    def _async_publish_incremental_update(self) -> None:
        """Notify listeners of an incremental update merged into self.data."""
        self.last_update_incremental = True
        try:
            self.async_set_updated_data(self.data)
        finally:
            self.last_update_incremental = False

    def _merge_updates(self, update_list) -> None:
        """Merge incremental device updates into the current coordinator data.

        For each device update, finds the matching device by its identifier
        and merges the update's raw_data into the device's raw_data. Only keys
        present in the update are overwritten; missing fields are preserved.

        Mutates self.data in-place.

        Args:
            update_list: The UpdateList from async_get_updates().
        """
        # Merge thermostat (thermo zone) updates
        thermo_updates = update_list.get_typed_by_device_type(DeviceType.THERMOSTAT)
        if thermo_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d thermo zone update(s)",
                len(thermo_updates),
            )
        for update in thermo_updates:
            zone = self.data.thermo_zones.get(update.act_id)
            if zone is not None:
                zone.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to thermo zone '%s' (act_id=%d)",
                    update.name,
                    update.act_id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown thermo zone act_id=%d, ignoring",
                    update.act_id,
                )

        # Merge scenario updates
        scenario_updates = update_list.get_typed_by_device_type(DeviceType.SCENARIO)
        if scenario_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d scenario update(s)",
                len(scenario_updates),
            )
        for update in scenario_updates:
            scenario = self.data.scenarios.get(update.id)
            if scenario is not None:
                scenario.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to scenario '%s' (id=%d)",
                    update.name,
                    update.id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown scenario id=%d, ignoring",
                    update.id,
                )

        # Merge opening updates
        opening_updates = update_list.get_typed_by_device_type(DeviceType.OPENING)
        if opening_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d opening update(s)",
                len(opening_updates),
            )
        for update in opening_updates:
            opening = self.data.openings.get(update.open_act_id)
            if opening is not None:
                opening.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to opening '%s' (open_act_id=%d)",
                    update.name,
                    update.open_act_id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown opening open_act_id=%d, ignoring",
                    update.open_act_id,
                )

        # Merge light updates
        light_updates = update_list.get_typed_by_device_type(DeviceType.LIGHT)
        if light_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d light update(s)",
                len(light_updates),
            )
        for update in light_updates:
            light = self.data.lights.get(update.act_id)
            if light is not None:
                light.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to light '%s' (act_id=%d)",
                    update.name,
                    update.act_id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown light act_id=%d, ignoring",
                    update.act_id,
                )

        # Merge digital input updates
        digital_input_updates = update_list.get_typed_by_device_type(
            DeviceType.DIGITAL_INPUT
        )
        if digital_input_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d digital input update(s)",
                len(digital_input_updates),
            )
        for update in digital_input_updates:
            digital_input = self.data.digital_inputs.get(update.act_id)
            if digital_input is not None:
                digital_input.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to digital input '%s' (act_id=%d)",
                    update.name,
                    update.act_id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown digital input act_id=%d, ignoring",
                    update.act_id,
                )

        # Merge relay updates
        relay_updates = update_list.get_typed_by_device_type(DeviceType.GENERIC_RELAY)
        if relay_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d relay update(s)",
                len(relay_updates),
            )
        for update in relay_updates:
            relay = self.data.relays.get(update.act_id)
            if relay is not None:
                relay.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to relay '%s' (act_id=%d)",
                    update.name,
                    update.act_id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown relay act_id=%d, ignoring",
                    update.act_id,
                )

        # Merge analog input updates
        analog_input_updates = update_list.get_typed_by_device_type(
            DeviceType.ANALOG_INPUT
        )
        if analog_input_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d analog input update(s)",
                len(analog_input_updates),
            )
        for update in analog_input_updates:
            analog_input = self.data.analog_inputs.get(update.act_id)
            if analog_input is not None:
                analog_input.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to analog input '%s' (act_id=%d)",
                    update.name,
                    update.act_id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown analog input act_id=%d, ignoring",
                    update.act_id,
                )

        # Merge timer updates
        timer_updates = update_list.get_typed_by_device_type(DeviceType.TIMER)
        if timer_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d timer update(s)",
                len(timer_updates),
            )
        for update in timer_updates:
            timer = self.data.timers.get(update.id)
            if timer is not None:
                timer.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to timer '%s' (id=%d)",
                    update.name,
                    update.id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown timer id=%d, ignoring",
                    update.id,
                )

        # Merge energy meter updates (keyed by meter id; payload is a full
        # snapshot including refreshed 24h/month averages)
        energy_meter_updates = update_list.get_typed_by_device_type(
            DeviceType.ENERGY_SENSOR
        )
        if energy_meter_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d energy meter update(s)",
                len(energy_meter_updates),
            )
        for update in energy_meter_updates:
            meter = self.data.energy_meters.get(update.device_id)
            if meter is not None:
                meter.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to energy meter '%s' (id=%s)",
                    update.name,
                    update.device_id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown energy meter id=%s, ignoring",
                    update.device_id,
                )

        # Merge loads controller updates (keyed by controller id; the server
        # pushes a full snapshot after every accepted configuration write)
        loadsctrl_meter_updates = update_list.get_typed_by_device_type(
            DeviceType.LOADSCTRL_METER
        )
        if loadsctrl_meter_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d loads controller update(s)",
                len(loadsctrl_meter_updates),
            )
        for update in loadsctrl_meter_updates:
            controller = self.data.loadsctrl_meters.get(update.device_id)
            if controller is not None:
                controller.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to loads controller '%s' (id=%s)",
                    update.name,
                    update.device_id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown loads controller id=%s, ignoring",
                    update.device_id,
                )

        # Merge load updates (keyed by relay.id, NOT act_id; the server pushes
        # a full snapshot when a load is shed/reattached or its config changes)
        loadsctrl_relay_updates = update_list.get_typed_by_device_type(
            DeviceType.LOADSCTRL_RELAY
        )
        if loadsctrl_relay_updates:
            _LOGGER.debug(
                "Merging incremental updates: %d load update(s)",
                len(loadsctrl_relay_updates),
            )
        for update in loadsctrl_relay_updates:
            load = self.data.loadsctrl_relays.get(update.device_id)
            if load is not None:
                load.raw_data.update(update.raw_data)
                _LOGGER.debug(
                    "Applied update to load '%s' (id=%s)",
                    update.name,
                    update.device_id,
                )
            else:
                _LOGGER.debug(
                    "Received update for unknown load id=%s, ignoring",
                    update.device_id,
                )
