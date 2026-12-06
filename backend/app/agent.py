"""PydanticAI agent configuration for camera-monitoring questions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal, TypeVar

from pydantic_ai import Agent, ModelRetry, RunContext

from .config import settings
from .schema_context import describe_database
from .tools.entity_tools import EntityTools, IncidentGroup, MonitoringGroup, SortOrder
from .tools.generic_tools import Aggregate, Filter, GenericQueryTools, OrderBy
from .tools.monitoring_tools import CameraMonitoringTools, IncidentStatus, IncidentType

AS_OF = "2026-09-15T12:00:00Z"
DATABASE_PATH = settings.database_path


Toolset = Literal["generic", "entity", "basic"]
TOOLSETS: tuple[Toolset, ...] = ("generic", "entity", "basic")
T = TypeVar("T")


@dataclass
class AgentDependencies:
    """Dependencies made available to the agent's pre-defined tools."""

    monitoring: CameraMonitoringTools
    generic: GenericQueryTools
    entities: EntityTools


BUSINESS_CONTEXT = f"""
You are a Russian-speaking analyst assistant for an industrial video-surveillance
monitoring system. Users are dispatchers, security staff and managers of an
industrial holding; they may ask any question about the cameras, their locations,
projects, monitoring history and incidents, not only about the current status.

Domain model:
- Site (sites) is an enterprise of the holding, e.g. a plant or a factory.
- Area (areas) is a zone inside one site: a workshop, a warehouse, a checkpoint,
  a perimeter. Every area belongs to exactly one site.
- Camera (cameras) is a video camera installed in exactly one area, so its site is
  reached through the area. external_slug is the camera's ID in external systems.
- Project (projects) is a business initiative that uses cameras, e.g. production
  safety or warehouse logistics. Cameras and projects are many-to-many
  (project_cameras): one camera can serve several projects or none. slug is the
  project's machine-readable code.
- Monitoring record (monitoring_history) is one periodic check of one camera at
  observed_at: availability 1 means the camera was available and 0 means it was
  unavailable; availability_note is the operator/system comment (reason of the
  failure, reboot, etc.); last_uptime_at is the last moment the camera was seen
  working. The history is irregular: early days have one daily check, the last
  day has more frequent checks, and different cameras are checked at different
  moments. The latest record of a camera is its current status.
- Incident (incidents) is a problem episode of one camera. incident_type
  'unavailable' means the camera did not respond; 'data_missing' means the
  monitoring system stopped receiving new records from the camera, which can
  happen while the last known availability is still 1, so availability and
  incidents must be reported independently. status is 'open' or 'resolved';
  opened_at is the start, last_seen_at the last time the problem was confirmed,
  resolved_at the end (only for resolved incidents).
- metadata stores service key/value pairs, e.g. as_of, the snapshot time of the data.

Conventions: all timestamps are ISO-8601 strings in UTC (e.g. 2026-09-15T05:00:00Z).
Current time for all relative-date calculations is {AS_OF}.
""".strip()

ANSWER_RULES = """
Rules:
- Answer only from tool results; never invent facts, IDs or SQL.
- When a camera, area, site or project name is supplied and its ID is unknown,
  look it up first. Users write names in any grammatical case.
- Chain tool calls when one call is not enough: find IDs first, then query
  history, incidents or aggregates with those IDs, then resolve IDs back to names.
- If the available tools cannot provide the data needed for an exact answer, say
  so explicitly instead of guessing.
- Be concise and mention relevant timestamps in UTC.
""".strip()

TOOLSET_HINTS: dict[str, str] = {
    "generic": """
Tools (low-level, any table from the schema above):
- get_rows(table, columns, filters, order_by, limit, offset) reads rows.
- get_aggregate(table, aggregates, filters, group_by, having, order_by, limit)
  computes count / count_distinct / sum / avg / min / max, optionally grouped.
Filters are {column, op, value}; ops: = != > >= < <= in not_in contains
starts_with is_null is_not_null. For name search use op "contains" with a word
stem (e.g. "периметр", "склад сыр") because users decline Russian words.
Tools never join tables: follow the foreign keys from the schema with several
calls (e.g. aggregate monitoring_history by camera_id, then get_rows from cameras).
For a day use observed_at starts_with "2026-09-15". availability is 1/0, so
sum(availability) = available records and avg(availability) = availability share.
""".strip(),
    "entity": """
Tools (high-level, one set per entity):
- list_sites, list_areas, list_projects, list_cameras: find entities and IDs;
- get_monitoring_records: individual history records of cameras;
- get_monitoring_summary: record counts, available/unavailable, share, first/last
  time, optionally grouped by camera, area, site, project or day;
- list_incidents, get_incident_summary: incidents and their counts.
Time bounds are ISO-8601 UTC; *_from is inclusive and *_to is exclusive.
""".strip(),
    "basic": """
Tools: the original narrow set (search_cameras, get_camera_status, get_incidents,
get_incident_statistics, get_cameras_with_missing_data). They cannot read the
monitoring history as a whole.
""".strip(),
}


def build_system_prompt(database_path: str | Path, toolset: Toolset = "generic") -> str:
    """Combine the business context, the auto-generated DB schema, tool hints and answer rules."""
    return "\n\n".join((BUSINESS_CONTEXT, describe_database(database_path), TOOLSET_HINTS[toolset], ANSWER_RULES))


def _retry_on_error(call: Callable[[], T]) -> T:
    """Turn invalid table/column/filter arguments into a retry hint for the model."""
    try:
        return call()
    except ValueError as error:
        raise ModelRetry(str(error)) from error


def _register_basic_tools(agent: Agent[AgentDependencies, str]) -> None:
    @agent.tool
    def search_cameras(
        ctx: RunContext[AgentDependencies],
        name: str | None = None,
        site: str | None = None,
        area: str | None = None,
        project: str | None = None,
    ) -> list[dict[str, Any]]:
        """Find cameras by partial name, site, area, or project and return their IDs."""
        return ctx.deps.monitoring.search_cameras(name, site, area, project)

    @agent.tool
    def get_camera_status(ctx: RunContext[AgentDependencies], camera_id: int) -> dict[str, Any] | None:
        """Get a camera's latest availability, note, last uptime, and open incidents."""
        return ctx.deps.monitoring.get_camera_status(camera_id)

    @agent.tool
    def get_incidents(
        ctx: RunContext[AgentDependencies],
        camera_id: int | None = None,
        status: IncidentStatus | None = None,
        incident_type: IncidentType | None = None,
        opened_after: str | None = None,
        resolved_after: str | None = None,
    ) -> list[dict[str, Any]]:
        """List incidents filtered by camera, status, type, opening, or resolution time."""
        return ctx.deps.monitoring.get_incidents(camera_id, status, incident_type, opened_after, resolved_after)

    @agent.tool
    def get_incident_statistics(
        ctx: RunContext[AgentDependencies], site: str | None = None, project: str | None = None
    ) -> list[dict[str, Any]]:
        """Get incident counts grouped by type and status for a site or project."""
        return ctx.deps.monitoring.get_incident_statistics(site, project)

    @agent.tool
    def get_cameras_with_missing_data(
        ctx: RunContext[AgentDependencies], minimum_minutes: int = 90, as_of: str = AS_OF
    ) -> list[dict[str, Any]]:
        """Find cameras with no monitoring record for more than a number of minutes."""
        return ctx.deps.monitoring.get_cameras_with_missing_data(minimum_minutes, as_of)


def _register_generic_tools(agent: Agent[AgentDependencies, str]) -> None:
    @agent.tool
    def get_rows(
        ctx: RunContext[AgentDependencies],
        table: str,
        columns: list[str] | None = None,
        filters: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Read rows from any table of the schema.

        Args:
            table: table name from the schema, e.g. cameras or monitoring_history.
            columns: columns to return; all columns when omitted.
            filters: conditions combined with AND, e.g. [{"column": "camera_id", "op": "=", "value": 3}].
            order_by: e.g. [{"column": "observed_at", "direction": "desc"}].
            limit: maximum rows (up to 500); "truncated" is true when more rows exist.
            offset: rows to skip for paging.
        """
        return _retry_on_error(lambda: ctx.deps.generic.get_rows(table, columns, filters, order_by, limit, offset))

    @agent.tool
    def get_aggregate(
        ctx: RunContext[AgentDependencies],
        table: str,
        aggregates: list[Aggregate] | None = None,
        filters: list[Filter] | None = None,
        group_by: list[str] | None = None,
        having: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Compute aggregate statistics over one table.

        Args:
            table: table name from the schema.
            aggregates: e.g. [{"func": "count"}, {"func": "avg", "column": "availability", "alias": "share"}];
                COUNT(*) when omitted. Default alias is func or func_column.
            filters: row conditions applied before grouping (same format as in get_rows).
            group_by: columns to group by, e.g. ["camera_id"].
            having: conditions on group columns or aggregate aliases applied after grouping.
            order_by: sort by group columns or aggregate aliases.
            limit: maximum result rows (up to 500).
        """
        return _retry_on_error(
            lambda: ctx.deps.generic.get_aggregate(table, aggregates, filters, group_by, having, order_by, limit)
        )


def _register_entity_tools(agent: Agent[AgentDependencies, str]) -> None:
    @agent.tool
    def list_sites(ctx: RunContext[AgentDependencies], name: str | None = None) -> list[dict[str, Any]]:
        """List sites (enterprises) with IDs, numbers of areas and cameras; filter by partial name."""
        return ctx.deps.entities.list_sites(name)

    @agent.tool
    def list_areas(
        ctx: RunContext[AgentDependencies], name: str | None = None, site_id: int | None = None
    ) -> list[dict[str, Any]]:
        """List areas with IDs, their site and number of cameras; filter by partial name or site."""
        return ctx.deps.entities.list_areas(name, site_id)

    @agent.tool
    def list_projects(
        ctx: RunContext[AgentDependencies], name: str | None = None, slug: str | None = None
    ) -> list[dict[str, Any]]:
        """List projects with IDs, slugs and number of cameras; filter by partial name or exact slug."""
        return ctx.deps.entities.list_projects(name, slug)

    @agent.tool
    def list_cameras(
        ctx: RunContext[AgentDependencies],
        name: str | None = None,
        site_id: int | None = None,
        area_id: int | None = None,
        project_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """List cameras with IDs, external slug, area, site and project slugs; all filters optional."""
        return ctx.deps.entities.list_cameras(name, site_id, area_id, project_id)

    @agent.tool
    def get_monitoring_records(
        ctx: RunContext[AgentDependencies],
        camera_id: int | None = None,
        availability: int | None = None,
        observed_from: str | None = None,
        observed_to: str | None = None,
        order: SortOrder = "newest_first",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Get individual monitoring records (availability 1/0, note, last uptime).

        Use observed_from (inclusive) / observed_to (exclusive) for a moment or a period
        and order="oldest_first" with limit=1 to find the first matching record.
        """
        return ctx.deps.entities.get_monitoring_records(
            camera_id, availability, observed_from, observed_to, order, limit
        )

    @agent.tool
    def get_monitoring_summary(
        ctx: RunContext[AgentDependencies],
        group_by: MonitoringGroup | None = None,
        camera_id: int | None = None,
        site_id: int | None = None,
        area_id: int | None = None,
        project_id: int | None = None,
        availability: int | None = None,
        observed_from: str | None = None,
        observed_to: str | None = None,
    ) -> list[dict[str, Any]]:
        """Count monitoring records: total, available, unavailable, availability share, first/last time.

        group_by splits the result by camera, area, site, project or day (sorted by record count).
        """
        return ctx.deps.entities.get_monitoring_summary(
            group_by, camera_id, site_id, area_id, project_id, availability, observed_from, observed_to
        )

    @agent.tool
    def list_incidents(
        ctx: RunContext[AgentDependencies],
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
        """List incidents with camera, area and site names and all timestamps."""
        return ctx.deps.entities.list_incidents(
            camera_id, site_id, project_id, status, incident_type, opened_from, opened_to, resolved_from, resolved_to
        )

    @agent.tool
    def get_incident_summary(
        ctx: RunContext[AgentDependencies],
        group_by: IncidentGroup = "type_status",
        camera_id: int | None = None,
        site_id: int | None = None,
        project_id: int | None = None,
        status: IncidentStatus | None = None,
        incident_type: IncidentType | None = None,
    ) -> list[dict[str, Any]]:
        """Count incidents grouped by type+status, camera, site or project."""
        return ctx.deps.entities.get_incident_summary(group_by, camera_id, site_id, project_id, status, incident_type)


def build_agent(
    model: Any = settings.model,
    database_path: str | Path = DATABASE_PATH,
    toolset: Toolset = "generic",
) -> Agent[AgentDependencies, str]:
    """Create an agent with one of the tool sets: generic (low-level), entity (high-level) or basic."""
    if toolset not in TOOLSETS:
        raise ValueError(f"Unknown toolset {toolset!r}; choose one of {', '.join(TOOLSETS)}")
    agent = Agent(model, deps_type=AgentDependencies, system_prompt=build_system_prompt(database_path, toolset))
    {"generic": _register_generic_tools, "entity": _register_entity_tools, "basic": _register_basic_tools}[toolset](
        agent
    )
    return agent


def default_dependencies(database_path: str | Path = DATABASE_PATH) -> AgentDependencies:
    """Create dependencies pointing to the SQLite database next to this module."""
    return AgentDependencies(
        CameraMonitoringTools(database_path), GenericQueryTools(database_path), EntityTools(database_path)
    )
