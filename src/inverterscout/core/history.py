"""Per-poll battery and consumption history (plain SQLite in the data directory).

One row per successful inverter reading: time, SOC, battery charge/discharge,
house load, PV and whether the grid / a generator was available. The data is not
secret (no credentials or personal data), so it lives in its own SQLite file next
to the encrypted store instead of inside it; that keeps per-minute writes cheap.

It feeds future forecast models (e.g. an hour-of-day consumption profile) that
need dense data; the Telegram history only has a reading when a message was sent.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_RETENTION_DAYS = 180
_PRUNE_EVERY_SECONDS = 24 * 3600

_SCHEMA = """
CREATE TABLE IF NOT EXISTS polls (
    ts INTEGER NOT NULL,
    soc INTEGER NOT NULL,
    battery_charge_w INTEGER NOT NULL,
    battery_discharge_w INTEGER NOT NULL,
    house_w INTEGER NOT NULL,
    pv_w INTEGER NOT NULL,
    on_battery INTEGER NOT NULL,
    generator_on INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS polls_ts ON polls (ts);
"""


def default_path() -> Path:
    """history.db next to the encrypted store (same data directory)."""
    from inverterscout.storage.encrypted import DATA_DIR

    return Path(DATA_DIR) / "history.db"


class PollHistory:
    """Append-only per-poll history with periodic pruning."""

    def __init__(self, path: Path | None = None, retention_days: int = DEFAULT_RETENTION_DAYS):
        self.path = Path(path) if path else default_path()
        self.retention_days = retention_days
        self._last_prune = 0.0
        self._ready = False

    def _connect(self) -> sqlite3.Connection:
        if not self._ready:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=5)
        if not self._ready:
            conn.executescript(_SCHEMA)
            self._ready = True
        return conn

    def record(self, data, ts: float | None = None) -> None:
        """Store one reading. Never raises: history must not break polling."""
        now = ts if ts is not None else time.time()
        try:
            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "INSERT INTO polls VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            int(now),
                            int(data.soc),
                            int(data.battery_charge),
                            int(data.battery_discharge),
                            int(data.house_power),
                            int(data.total_pv_power),
                            int(bool(data.on_battery)),
                            int(bool(data.generator_on)),
                        ),
                    )
                    if now - self._last_prune >= _PRUNE_EVERY_SECONDS:
                        cutoff = int(now - self.retention_days * 86400)
                        conn.execute("DELETE FROM polls WHERE ts < ?", (cutoff,))
                        self._last_prune = now
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - history is best effort
            logger.warning("Poll history write failed: %s", type(exc).__name__)

    def rows(self, since: float = 0) -> list[tuple]:
        """Rows with ts >= since, oldest first (for analysis and tests)."""
        try:
            conn = self._connect()
            try:
                return conn.execute(
                    "SELECT * FROM polls WHERE ts >= ? ORDER BY ts", (int(since),)
                ).fetchall()
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Poll history read failed: %s", type(exc).__name__)
            return []
