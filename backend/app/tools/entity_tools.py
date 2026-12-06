"""Approach 2: high-level tools, one small set per domain entity.

Each entity (site, area, project, camera, monitoring record, incident) has its
own typed tools with business filters. The agent chains them by IDs, e.g.
``list_cameras`` -> ``get_monitoring_summary`` -> ``get_monitoring_records``.
All queries are pre-written, parameterized and run on a read-only connection.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any, Literal

from .monitoring_tools import CameraMonitoringTools, IncidentStatus, IncidentType


SortOrder = Literal["oldest_first", "newest_first"]
MonitoringGroup = Literal["camera", "area", "site", "project", "day"]
IncidentGroup = Literal["type_status", "camera", "site", "project"]

MAX_LIMIT = 500

_CAMERA_JOINS = """
    JOIN cameras AS c ON c.id = {alias}.camera_id
    JOIN areas AS a ON a.id = c.area_id
    JOIN sites AS s ON s.id = a.site_id
"""


class EntityTools:
    """Typed read access to every business entity of the monitoring database."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path).resolve()

    def _connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(f"file:{self.database_path.as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        connection.create_function("CASEFOLD", 1, lambda value: value.casefold() if value else value)
        return connection

    def _rows(self, query: str, params: list[Any]) -> list[dict[str, Any]]:
        with self._connection() as connection:
            return [dict(row) for row in connection.execute(query, params)]

    @staticmethod
    def _where(conditions: list[tuple[str, Any]]) -> tuple[str, list[Any]]:
        """Build WHERE from (sql_with_one_placeholder, value) pairs, skipping None values."""
        used = [(sql, value) for sql, value in conditions if value is not None]
        if not used:
            return "", []
        return " WHERE " + " AND ".join(sql for sql, _ in used), [value for _, value in used]

    @staticmethod
    def _like(value: str | None) -> str | None:
        return CameraMonitoringTools._text_pattern(value) if value else None

    @staticmethod
    def _project_filter(alias: str) -> str:
        return f"{alias}.camera_id IN (SELECT camera_id FROM project_cameras WHERE project_id = ?)"

    # ------------------------------------------------------------ dictionaries
    def list_sites(self, name: str | None = None) -> list[dict[str, Any]]:
        """Sites with their IDs and numbers of areas and cameras."""
        where, params = self._where([("CASEFOLD(s.name) LIKE ?", self._like(name))])
        return self._rows(
            f"""
            SELECT s.id, s.name, COUNT(DISTINCT a.id) AS areas_count, COUNT(c.id) AS cameras_count
            FROM sites AS s
            LEFT JOIN areas AS a ON a.site_id = s.id
            LEFT JOIN cameras AS c ON c.area_id = a.id
            {where}
            GROUP BY s.id ORDER BY s.id
            """,
            params,
        )

    def list_areas(self, name: str | None = None, site_id: int | None = None) -> list[dict[str, Any]]:
        """Areas with their IDs, site and number of cameras."""
        where, params = self._where([("CASEFOLD(a.name) LIKE ?", self._like(name)), ("a.site_id = ?", site_id)])
        return self._rows(
            f"""
            SELECT a.id, a.name, a.site_id, s.name AS site, COUNT(c.id) AS cameras_count
            FROM areas AS a
            JOIN sites AS s ON s.id = a.site_id
            LEFT JOIN cameras AS c ON c.area_id = a.id
            {where}
            GROUP BY a.id ORDER BY a.id
            """,
            params,
        )

    def list_projects(self, name: str | None = None, slug: str | None = None) -> list[dict[str, Any]]:
        """Projects with their IDs, slugs and number of cameras."""
        where, params = self._where([("CASEFOLD(p.name) LIKE ?", self._like(name)), ("p.slug = ?", slug)])
        return self._rows(
            f"""
            SELECT p.id, p.name, p.slug, COUNT(pc.camera_id) AS cameras_count
            FROM projects AS p
            LEFT JOIN project_cameras AS pc ON pc.project_id = p.id
            {where}
            GROUP BY p.id ORDER BY p.id
            """,
            params,
        )

    def list_cameras(
        self,
        name: str | None = None,
        site_id: int | None = None,
        area_id: int | None = None,
        project_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Cameras with IDs, external slug, area/site IDs and names, and project slugs."""
        where, params = self._where(
            [
                ("CASEFOLD(c.name) LIKE ?", self._like(name)),
                ("a.site_id = ?", site_id),
                ("c.area_id = ?", area_id),
                ("c.id IN (SELECT camera_id FROM project_cameras WHERE project_id = ?)", project_id),
            ]
        )
        return self._rows(
            f"""
            SELECT c.id, c.name, c.external_slug, c.area_id, a.name AS area, a.site_id, s.name AS site,
                   COALESCE(GROUP_CONCAT(p.slug), '') AS project_slugs
            FROM cameras AS c
            JOIN areas AS a ON a.id = c.area_id
            JOIN sites AS s ON s.id = a.site_id
            LEFT JOIN project_cameras AS pc ON pc.camera_id = c.id
            LEFT JOIN projects AS p ON p.id = pc.project_id
            {where}
            GROUP BY c.id ORDER BY c.id
            """,
            params,
        )

    # ------------------------------------------------------- monitoring history
    def get_monitoring_records(
        self,
        camera_id: int | None = None,
        availability: int | None = None,
        observed_from: str | None = None,
        observed_to: str | None = None,
        order: SortOrder = "newest_first",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Individual monitoring records; ``observed_from`` inclusive, ``observed_to`` exclusive."""
        where, params = self._where(
            [
                ("h.camera_id = ?", camera_id),
                ("h.availability = ?", availability),
                ("h.observed_at >= ?", observed_from),
                ("h.observed_at < ?", observed_to),
            ]
        )
        direction = "ASC" if order == "oldest_first" else "DESC"
        return self._rows(
            f"""
            SELECT h.id, h.camera_id, c.name AS camera_name, h.observed_at, h.availability,
                   h.availability_note, h.last_uptime_at
            FROM monitoring_history AS h
            {_CAMERA_JOINS.format(alias="h")}
            {where}
            ORDER BY h.observed_at {direction}, h.camera_id
            LIMIT ?
            """,
            [*params, max(1, min(limit, MAX_LIMIT))],
        )

    def get_monitoring_summary(
        self,
        group_by: MonitoringGroup | None = None,
        camera_id: int | None = None,
        site_id: int | None = None,
        area_id: int | None = None,
        project_id: int | None = None,
        availability: int | None = None,
        observed_from: str | None = None,
        observed_to: str | None = None,
    ) -> list[dict[str, Any]]:
        """Counts of monitoring records, available/unavailable split, share and time range."""
        group_columns = {
            None: ("", ""),
            "camera": ("c.id AS camera_id, c.name AS camera_name,", "c.id"),
            "area": ("a.id AS area_id, a.name AS area,", "a.id"),
            "site": ("s.id AS site_id, s.name AS site,", "s.id"),
            "project": ("p.id AS project_id, p.name AS project,", "p.id"),
            "day": ("substr(h.observed_at, 1, 10) AS day,", "day"),
        }
        select_group, group_key = group_columns[group_by]
        project_join = (
            "JOIN project_cameras AS pc ON pc.camera_id = c.id JOIN projects AS p ON p.id = pc.project_id"
            if group_by == "project"
            else ""
        )
        where, params = self._where(
            [
                ("h.camera_id = ?", camera_id),
                ("a.site_id = ?", site_id),
                ("c.area_id = ?", area_id),
                (self._project_filter("h"), project_id),
                ("h.availability = ?", availability),
                ("h.observed_at >= ?", observed_from),
                ("h.observed_at < ?", observed_to),
            ]
        )
        group_sql = f"GROUP BY {group_key} ORDER BY records_count DESC, {group_key}" if group_key else ""
        return self._rows(
            f"""
            SELECT {select_group}
                   COUNT(*) AS records_count,
                   COALESCE(SUM(h.availability), 0) AS available_count,
                   COUNT(*) - COALESCE(SUM(h.availability), 0) AS unavailable_count,
                   ROUND(AVG(h.availability), 4) AS availability_share,
                   MIN(h.observed_at) AS first_observed_at,
                   MAX(h.observed_at) AS last_observed_at
            FROM monitoring_history AS h
            {_CAMERA_JOINS.format(alias="h")}
            {project_join}
            {where}
            {group_sql}
            """,
            params,
        )

    # ---------------------------------------------------------------- incidents
    def list_incidents(
        self,
        camera_id: int | None = None,
        site_id: int | None = None,
        project_id: int | None = None,
        status: IncidentStatus | None = None,
        incident_type: IncidentType | None = None,
        opened_from: str | None = None,
        opened_to: str | None = None,
        resolved_from: str | None = None,
        resolved_to: str | None = None,
    ) -> list[dict[str, Any]]:
        """Incidents with camera/area/site names; time bounds are from-inclusive, to-exclusive."""
        where, params = self._where(
            [
                ("i.camera_id = ?", camera_id),
                ("a.site_id = ?", site_id),
                (self._project_filter("i"), project_id),
                ("i.status = ?", status),
                ("i.incident_type = ?", incident_type),
                ("i.opened_at >= ?", opened_from),
                ("i.opened_at < ?", opened_to),
                ("i.resolved_at >= ?", resolved_from),
                ("i.resolved_at < ?", resolved_to),
            ]
        )
        return self._rows(
            f"""
            SELECT i.id, i.camera_id, c.name AS camera_name, a.name AS area, s.name AS site,
                   i.incident_type, i.status, i.opened_at, i.last_seen_at, i.resolved_at
            FROM incidents AS i
            {_CAMERA_JOINS.format(alias="i")}
            {where}
            ORDER BY i.opened_at DESC
            """,
            params,
        )

    def get_incident_summary(
        self,
        group_by: IncidentGroup = "type_status",
        camera_id: int | None = None,
        site_id: int | None = None,
        project_id: int | None = None,
        status: IncidentStatus | None = None,
        incident_type: IncidentType | None = None,
    ) -> list[dict[str, Any]]:
        """Incident counts grouped by type+status, camera, site or project."""
        group_columns = {
            "type_status": ("i.incident_type, i.status,", "i.incident_type, i.status"),
            "camera": ("c.id AS camera_id, c.name AS camera_name,", "c.id"),
            "site": ("s.id AS site_id, s.name AS site,", "s.id"),
            "project": ("p.id AS project_id, p.name AS project,", "p.id"),
        }
        select_group, group_key = group_columns[group_by]
        project_join = (
            "JOIN project_cameras AS pc ON pc.camera_id = c.id JOIN projects AS p ON p.id = pc.project_id"
            if group_by == "project"
            else ""
        )
        where, params = self._where(
            [
                ("i.camera_id = ?", camera_id),
                ("a.site_id = ?", site_id),
                (self._project_filter("i"), project_id),
                ("i.status = ?", status),
                ("i.incident_type = ?", incident_type),
            ]
        )
        return self._rows(
            f"""
            SELECT {select_group} COUNT(*) AS incidents_count
            FROM incidents AS i
            {_CAMERA_JOINS.format(alias="i")}
            {project_join}
            {where}
            GROUP BY {group_key}
            ORDER BY incidents_count DESC, {group_key}
            """,
            params,
        )
