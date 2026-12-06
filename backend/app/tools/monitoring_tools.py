"""Typed, read-only access layer for the camera-monitoring SQLite database.

The functions in :class:`CameraMonitoringTools` are deliberately narrow: the
LLM can request business data but never gets a SQL execution capability.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any, Literal


IncidentStatus = Literal["open", "resolved"]
IncidentType = Literal["unavailable", "data_missing"]


class CameraMonitoringTools:
    """Run only pre-defined, parameterized read queries against monitoring data."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path).resolve()

    def _connection(self) -> sqlite3.Connection:
        """Open the database in SQLite read-only mode."""
        connection = sqlite3.connect(f"file:{self.database_path.as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        connection.create_function("CASEFOLD", 1, lambda value: value.casefold() if value else value)
        return connection

    @staticmethod
    def _rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
        return [dict(row) for row in cursor.fetchall()]

    @staticmethod
    def _text_pattern(value: str) -> str:
        """Make a forgiving LIKE pattern for common Russian case endings."""
        endings = ("иями", "ями", "ого", "ему", "ому", "ами", "ями", "ией", "ией", "ием", "ом", "ем", "ой", "ий", "ый", "ая", "ое", "е", "а", "у", "ы", "и")
        stems: list[str] = []
        for token in value.split():
            lowered = token.lower()
            ending = next((item for item in endings if lowered.endswith(item) and len(lowered) > len(item) + 3), "")
            stems.append(lowered[: -len(ending)] if ending else lowered)
        return "%" + "%".join(stems) + "%"

    def search_cameras(
        self,
        name: str | None = None,
        site: str | None = None,
        area: str | None = None,
        project: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find cameras by a partial name, site, area, or project name.

        Omit filters that are not known. Returns camera IDs, names and their
        site, area, and projects; use the ID with ``get_camera_status``.
        """
        clauses: list[str] = []
        params: list[str] = []
        for column, value in (("c.name", name), ("s.name", site), ("a.name", area), ("p.name", project)):
            if value:
                clauses.append(f"CASEFOLD({column}) LIKE ?")
                params.append(self._text_pattern(value))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"""
            SELECT c.id, c.name, c.external_slug, s.name AS site, a.name AS area,
                   COALESCE(GROUP_CONCAT(DISTINCT p.name), '') AS projects
            FROM cameras AS c
            JOIN areas AS a ON a.id = c.area_id
            JOIN sites AS s ON s.id = a.site_id
            LEFT JOIN project_cameras AS pc ON pc.camera_id = c.id
            LEFT JOIN projects AS p ON p.id = pc.project_id
            {where}
            GROUP BY c.id
            ORDER BY c.name
        """
        with self._connection() as connection:
            return self._rows(connection.execute(query, params))

    def get_camera_status(self, camera_id: int) -> dict[str, Any] | None:
        """Get the latest known availability and open incidents for one camera.

        Returns ``None`` if the camera does not exist. A camera can be
        available while it has an open ``data_missing`` incident, so callers
        must report availability and incidents independently.
        """
        query = """
            SELECT c.id, c.name, s.name AS site, a.name AS area,
                   h.observed_at, h.availability, h.availability_note, h.last_uptime_at,
                   COALESCE(GROUP_CONCAT(DISTINCT i.incident_type), '') AS open_incident_types
            FROM cameras AS c
            JOIN areas AS a ON a.id = c.area_id
            JOIN sites AS s ON s.id = a.site_id
            LEFT JOIN monitoring_history AS h ON h.id = (
                SELECT mh.id FROM monitoring_history AS mh
                WHERE mh.camera_id = c.id ORDER BY mh.observed_at DESC LIMIT 1
            )
            LEFT JOIN incidents AS i ON i.camera_id = c.id AND i.status = 'open'
            WHERE c.id = ?
            GROUP BY c.id
        """
        with self._connection() as connection:
            row = connection.execute(query, (camera_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["open_incident_types"] = [item for item in result["open_incident_types"].split(",") if item]
        return result

    def get_incidents(
        self,
        camera_id: int | None = None,
        status: IncidentStatus | None = None,
        incident_type: IncidentType | None = None,
        opened_after: str | None = None,
        resolved_after: str | None = None,
    ) -> list[dict[str, Any]]:
        """Get incidents filtered by camera, status, type, or ISO-8601 timestamp.

        ``opened_after`` filters by opening time and ``resolved_after`` by
        closure time. Returns incident metadata together with camera, site,
        and area names.
        """
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (("i.camera_id", camera_id), ("i.status", status), ("i.incident_type", incident_type)):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        if opened_after:
            clauses.append("i.opened_at >= ?")
            params.append(opened_after)
        if resolved_after:
            clauses.append("i.resolved_at >= ?")
            params.append(resolved_after)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"""
            SELECT i.id, i.camera_id, c.name AS camera_name, s.name AS site, a.name AS area,
                   i.incident_type, i.status, i.opened_at, i.last_seen_at, i.resolved_at
            FROM incidents AS i
            JOIN cameras AS c ON c.id = i.camera_id
            JOIN areas AS a ON a.id = c.area_id
            JOIN sites AS s ON s.id = a.site_id
            {where}
            ORDER BY i.opened_at DESC
        """
        with self._connection() as connection:
            return self._rows(connection.execute(query, params))

    def get_incident_statistics(
        self,
        site: str | None = None,
        project: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return incident counts grouped by type and status, optionally by site or project.

        Use this for summary questions such as the number of open unavailable
        or data-missing incidents. Each item has ``incident_type``, ``status``
        and ``count``.
        """
        clauses: list[str] = []
        params: list[str] = []
        if site:
            clauses.append("CASEFOLD(s.name) LIKE ?")
            params.append(self._text_pattern(site))
        if project:
            clauses.append("CASEFOLD(p.name) LIKE ?")
            params.append(self._text_pattern(project))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"""
            SELECT i.incident_type, i.status, COUNT(DISTINCT i.id) AS count
            FROM incidents AS i
            JOIN cameras AS c ON c.id = i.camera_id
            JOIN areas AS a ON a.id = c.area_id
            JOIN sites AS s ON s.id = a.site_id
            LEFT JOIN project_cameras AS pc ON pc.camera_id = c.id
            LEFT JOIN projects AS p ON p.id = pc.project_id
            {where}
            GROUP BY i.incident_type, i.status
            ORDER BY i.incident_type, i.status
        """
        with self._connection() as connection:
            return self._rows(connection.execute(query, params))

    def get_cameras_with_missing_data(
        self,
        minimum_minutes: int = 90,
        as_of: str = "2026-09-15T12:00:00Z",
    ) -> list[dict[str, Any]]:
        """Find cameras whose latest monitoring record is older than the threshold.

        ``as_of`` is an ISO-8601 UTC timestamp. Returns the latest record and
        its age in minutes, ordered from the stalest camera to the freshest.
        """
        query = """
            WITH latest AS (
                SELECT h.camera_id, h.observed_at, h.availability, h.availability_note,
                       ROW_NUMBER() OVER (PARTITION BY h.camera_id ORDER BY h.observed_at DESC) AS rank
                FROM monitoring_history AS h
            )
            SELECT c.id AS camera_id, c.name AS camera_name, s.name AS site, a.name AS area,
                   l.observed_at, l.availability, l.availability_note,
                   CAST(ROUND((julianday(?) - julianday(l.observed_at)) * 24 * 60) AS INTEGER) AS age_minutes
            FROM latest AS l
            JOIN cameras AS c ON c.id = l.camera_id
            JOIN areas AS a ON a.id = c.area_id
            JOIN sites AS s ON s.id = a.site_id
            WHERE l.rank = 1
              AND (julianday(?) - julianday(l.observed_at)) * 24 * 60 > ?
            ORDER BY age_minutes DESC, c.name
        """
        with self._connection() as connection:
            return self._rows(connection.execute(query, (as_of, as_of, minimum_minutes)))
