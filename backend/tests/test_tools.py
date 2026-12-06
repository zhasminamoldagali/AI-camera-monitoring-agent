"""Database-level checks for the safe monitoring tools (no LLM/API needed)."""

from pathlib import Path
import unittest

from app.config import settings
from app.schema_context import describe_database
from app.tools.entity_tools import EntityTools
from app.tools.generic_tools import GenericQueryTools
from app.tools.monitoring_tools import CameraMonitoringTools

DATABASE = settings.database_path


class MonitoringToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tools = CameraMonitoringTools(DATABASE)

    def test_unavailable_cameras_at_metallurgical_site(self) -> None:
        cameras = self.tools.search_cameras(site="Металлургическом комбинате")
        unavailable = [item["name"] for item in cameras if self.tools.get_camera_status(item["id"])["availability"] == 0]
        self.assertEqual(unavailable, ["Камера загрузочной зоны", "Камера склада сырья №1"])

    def test_missing_data_camera(self) -> None:
        stale = self.tools.get_cameras_with_missing_data()
        self.assertEqual([item["camera_name"] for item in stale], ["Камера северного периметра"])
        self.assertEqual(stale[0]["age_minutes"], 105)

    def test_open_incidents(self) -> None:
        incidents = self.tools.get_incidents(status="open")
        self.assertEqual(len(incidents), 4)
        self.assertEqual({item["incident_type"] for item in incidents}, {"unavailable", "data_missing"})

    def test_data_missing_and_available_are_independent(self) -> None:
        camera = self.tools.search_cameras(name="северного периметра")[0]
        status = self.tools.get_camera_status(camera["id"])
        self.assertEqual(status["availability"], 1)
        self.assertIn("data_missing", status["open_incident_types"])


class SchemaContextTests(unittest.TestCase):
    def test_schema_lists_tables_columns_and_foreign_keys(self) -> None:
        schema = describe_database(DATABASE)
        self.assertIn("### monitoring_history (108 rows)", schema)
        self.assertIn("- slug TEXT NOT NULL", schema)
        self.assertIn("- area_id INTEGER NOT NULL → FK areas.id", schema)
        self.assertIn("- PRIMARY KEY (project_id, camera_id)", schema)
        self.assertIn("CHECK (incident_type IN ('unavailable', 'data_missing'))", schema)


class GenericToolsTests(unittest.TestCase):
    """The 10 questions from the task, answered with get_rows / get_aggregate chains."""

    def setUp(self) -> None:
        self.tools = GenericQueryTools(DATABASE)

    def test_history_counts(self) -> None:
        self.assertEqual(self.tools.get_aggregate("monitoring_history")["rows"], [{"count": 108}])
        top = self.tools.get_aggregate(
            "monitoring_history", group_by=["camera_id"], order_by=[{"column": "count", "direction": "desc"}], limit=1
        )["rows"][0]
        self.assertEqual(top, {"camera_id": 3, "count": 15})
        camera = self.tools.get_rows("cameras", ["name"], [{"column": "id", "op": "=", "value": top["camera_id"]}])
        self.assertEqual(camera["rows"], [{"name": "Камера склада сырья №1"}])
        unavailable = [{"column": "availability", "op": "=", "value": 0}]
        self.assertEqual(self.tools.get_aggregate("monitoring_history", filters=unavailable)["rows"][0]["count"], 19)
        on_day = [*unavailable, {"column": "observed_at", "op": "starts_with", "value": "2026-09-15"}]
        self.assertEqual(self.tools.get_aggregate("monitoring_history", filters=on_day)["rows"][0]["count"], 16)

    def test_always_available_cameras_and_share(self) -> None:
        always = self.tools.get_aggregate(
            "monitoring_history",
            aggregates=[{"func": "min", "column": "availability", "alias": "worst"}],
            group_by=["camera_id"],
            having=[{"column": "worst", "op": "=", "value": 1}],
        )
        self.assertEqual([row["camera_id"] for row in always["rows"]], [1, 5, 6, 8, 10])
        share = self.tools.get_aggregate(
            "monitoring_history",
            aggregates=[{"func": "count"}, {"func": "sum", "column": "availability", "alias": "available"}],
            filters=[{"column": "camera_id", "op": "=", "value": 3}],
        )
        self.assertEqual(share["rows"], [{"count": 15, "available": 7}])

    def test_point_in_time_and_first_failure(self) -> None:
        record = self.tools.get_rows(
            "monitoring_history",
            ["availability", "availability_note"],
            [{"column": "camera_id", "op": "=", "value": 4}, {"column": "observed_at", "op": "=", "value": "2026-09-15T05:00:00Z"}],
        )
        self.assertEqual(record["rows"], [{"availability": 0, "availability_note": "Перезагрузка камеры"}])
        first = self.tools.get_rows(
            "monitoring_history",
            ["observed_at"],
            [{"column": "camera_id", "op": "=", "value": 2}, {"column": "availability", "op": "=", "value": 0}],
            [{"column": "observed_at"}],
            limit=1,
        )
        self.assertEqual(first["rows"], [{"observed_at": "2026-09-15T10:00:00Z"}])

    def test_slug_and_area_id(self) -> None:
        project = self.tools.get_rows("projects", ["slug"], [{"column": "name", "op": "contains", "value": "периметр"}])
        self.assertEqual(project["rows"], [{"slug": "perimeter-control"}])
        area = self.tools.get_rows("areas", ["id"], [{"column": "name", "op": "=", "value": "Периметр"}])
        self.assertEqual(area["rows"], [{"id": 6}])

    def test_rejects_unknown_identifiers(self) -> None:
        with self.assertRaises(ValueError):
            self.tools.get_rows("cameras; DROP TABLE cameras")
        with self.assertRaises(ValueError):
            self.tools.get_rows("cameras", ["name FROM sites --"])
        with self.assertRaises(ValueError):
            self.tools.get_aggregate("incidents", order_by=[{"column": "id"}])


class EntityToolsTests(unittest.TestCase):
    """The same questions answered with the high-level per-entity tools."""

    def setUp(self) -> None:
        self.tools = EntityTools(DATABASE)

    def test_monitoring_summary(self) -> None:
        total = self.tools.get_monitoring_summary()[0]
        self.assertEqual((total["records_count"], total["unavailable_count"]), (108, 19))
        by_camera = self.tools.get_monitoring_summary(group_by="camera")
        self.assertEqual((by_camera[0]["camera_name"], by_camera[0]["records_count"]), ("Камера склада сырья №1", 15))
        self.assertEqual(
            [row["camera_id"] for row in by_camera if row["unavailable_count"] == 0], [1, 5, 6, 8, 10]
        )
        self.assertEqual(self.tools.get_monitoring_summary(camera_id=3)[0]["available_count"], 7)
        day = self.tools.get_monitoring_summary(availability=0, observed_from="2026-09-15", observed_to="2026-09-16")
        self.assertEqual(day[0]["records_count"], 16)

    def test_records_chain(self) -> None:
        camera = self.tools.list_cameras(name="главного КПП")[0]
        record = self.tools.get_monitoring_records(
            camera["id"], observed_from="2026-09-15T05:00:00Z", observed_to="2026-09-15T05:00:01Z"
        )[0]
        self.assertEqual((record["availability"], record["availability_note"]), (0, "Перезагрузка камеры"))
        loading = self.tools.list_cameras(name="загрузочной зоны")[0]
        first = self.tools.get_monitoring_records(loading["id"], availability=0, order="oldest_first", limit=1)
        self.assertEqual(first[0]["observed_at"], "2026-09-15T10:00:00Z")

    def test_dictionaries(self) -> None:
        self.assertEqual(self.tools.list_projects(name="Контроль периметра")[0]["slug"], "perimeter-control")
        self.assertEqual(self.tools.list_areas(name="Периметр")[0]["id"], 6)
        self.assertEqual(len(self.tools.list_incidents(status="open")), 4)


class AgentBuildTests(unittest.TestCase):
    def test_every_toolset_builds(self) -> None:
        from app.agent import TOOLSETS, build_agent, build_system_prompt

        for toolset in TOOLSETS:
            with self.subTest(toolset=toolset):
                self.assertIn("## Database schema", build_system_prompt(DATABASE, toolset))
                build_agent("test", toolset=toolset)


if __name__ == "__main__":
    unittest.main()
