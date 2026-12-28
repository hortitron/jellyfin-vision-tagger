"""Remembers the result of every video in a small SQLite file: statuses for the admin page, times for the forecast."""

import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .config import home_folder

DONE = "done"
REFUSED = "refused"
FAILED = "failed"

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS results (
    path TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    model TEXT NOT NULL,
    message TEXT NOT NULL,
    seconds REAL NOT NULL,
    frames INTEGER NOT NULL,
    two_pass INTEGER NOT NULL,
    finished_at REAL NOT NULL
)
"""

# When the user has cleared the list of finished jobs. The results stay: the forecast needs them.
CREATE_CLEARED = "CREATE TABLE IF NOT EXISTS cleared (cleared_at REAL NOT NULL)"


@dataclass(frozen=True)
class Result:
    path: Path
    # DONE, REFUSED or FAILED
    status: str
    model: str
    message: str = ""
    seconds: float = 0
    frames: int = 0
    two_pass: bool = False


class Store:
    def __init__(self, path: Path | None = None):
        path = path or home_folder() / "state.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        # The worker thread writes, web requests read: one connection behind a lock is enough.
        self._lock = threading.Lock()
        self._connection = sqlite3.connect(path, check_same_thread=False)
        self._connection.execute(CREATE_TABLE)
        self._connection.execute(CREATE_CLEARED)
        self._connection.commit()

    def save(self, result: Result) -> None:
        row = (
            str(result.path),
            result.status,
            result.model,
            result.message,
            result.seconds,
            result.frames,
            int(result.two_pass),
            time.time(),
        )
        with self._lock:
            self._connection.execute("INSERT OR REPLACE INTO results VALUES (?, ?, ?, ?, ?, ?, ?, ?)", row)
            self._connection.commit()

    def forget(self, path: Path) -> None:
        with self._lock:
            self._connection.execute("DELETE FROM results WHERE path = ?", (str(path),))
            self._connection.commit()

    def clear_recent(self) -> None:
        with self._lock:
            self._connection.execute("DELETE FROM cleared")
            self._connection.execute("INSERT INTO cleared VALUES (?)", (time.time(),))
            self._connection.commit()

    def problems(self) -> list[Result]:
        """Refused and failed videos, the newest first."""
        query = """
            SELECT path, status, model, message, seconds, frames, two_pass FROM results
            WHERE status != ? ORDER BY finished_at DESC
        """
        with self._lock:
            rows = self._connection.execute(query, (DONE,)).fetchall()
        return [to_result(row) for row in rows]

    def recent(self, limit: int) -> list[Result]:
        """Videos finished since the list was cleared, the newest first."""
        query = """
            SELECT path, status, model, message, seconds, frames, two_pass FROM results
            WHERE finished_at > (SELECT COALESCE(MAX(cleared_at), 0) FROM cleared)
            ORDER BY finished_at DESC LIMIT ?
        """
        with self._lock:
            rows = self._connection.execute(query, (limit,)).fetchall()
        return [to_result(row) for row in rows]

    def seconds_per_frame(self, model: str, two_pass: bool) -> float | None:
        """Average of the last videos, None when this model has not worked yet."""
        query = """
            SELECT SUM(seconds) / SUM(frames) FROM (
                SELECT seconds, frames FROM results
                WHERE status = ? AND model = ? AND two_pass = ? AND frames > 0
                ORDER BY finished_at DESC LIMIT 20
            )
        """
        with self._lock:
            row = self._connection.execute(query, (DONE, model, int(two_pass))).fetchone()
        return row[0]


def to_result(row: tuple) -> Result:
    path, status, model, message, seconds, frames, two_pass = row
    return Result(Path(path), status, model, message, seconds, frames, bool(two_pass))
