"""Constants for CAME Domotic."""

from __future__ import annotations

from datetime import timedelta
import hashlib

# Base component constants
NAME = "CAME Domotic"
DOMAIN = "came_domotic"

ATTRIBUTION = "Data provided by CAME Domotic"
MANUFACTURER = "CAME"

# Stored server info keys (persisted in config entry data)
CONF_SERVER_INFO = "server_info"
CONF_TOPOLOGY_IMPORTED = "topology_imported"

# Icons
ICON = "mdi:home-automation"

# Long-polling. The server/HTTP timeouts use the aiocamedomotic defaults (25s
# server window, 40s HTTP timeout). The server discards unread updates after
# about 30s, so every pause between two long-poll calls must stay well below
# ~25s.
RECONNECT_DELAY = 5  # seconds to back off after a long-poll error, before resync
RESYNC_RETRY_DELAY = 30  # seconds between attempts of a failed full resync
UPDATE_THROTTLE_DELAY = 1  # seconds to wait after a non-empty batch of updates

# Session recycling: the library numbers commands (cseq) with a per-session
# counter that only resets on login. HA sessions can run for weeks/months, and
# the server is likely not built for such long-running sessions, so we
# periodically log in again to keep the session (and its counter) fresh.
SESSION_RECYCLE_THRESHOLD = 900  # recycle API session after this many long-poll calls
# Max seconds a session recycle waits for calls on the old session to finish
RECONNECT_DRAIN_TIMEOUT = 10

# Ping coordinator: interval between server connectivity/latency checks.
# A shorter interval is used when the server is unreachable so we recover faster.
PING_UPDATE_INTERVAL: timedelta = timedelta(seconds=60)
PING_UPDATE_INTERVAL_DISCONNECTED: timedelta = timedelta(seconds=10)

# Active discovery: factory-default IP addresses for CAME ETI/Domo servers
DEFAULT_CANDIDATE_HOSTS: tuple[str, ...] = ("192.168.1.3", "192.168.0.3")
DISCOVERY_PROBE_TIMEOUT = 2  # seconds — local servers respond in ms


def hash_keycode(keycode: str) -> str:
    """Return the SHA-256 hex digest of a server keycode."""
    return hashlib.sha256(keycode.encode()).hexdigest()
