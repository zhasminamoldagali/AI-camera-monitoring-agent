"""Auto-generate a description of the SQLite schema for the agent's system prompt.

The description is built from SQLite's own catalog (``sqlite_master`` and
``PRAGMA`` calls), so it stays correct when tables, columns or foreign keys
change: no manual edits of the prompt are needed.
"""

from __future__ import annotations

from pathlib import Path
import re
import sqlite3


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _check_constraints(create_sql: str) -> list[str]:
    """Extract ``CHECK (...)`` expressions from a CREATE TABLE statement."""
    checks: list[str] = []
    for match in re.finditer(r"CHECK\s*\(", create_sql, flags=re.IGNORECASE):
        depth, start = 1, match.end()
        position = start
        while position < len(create_sql) and depth:
            depth += {"(": 1, ")": -1}.get(create_sql[position], 0)
            position += 1
        checks.append(" ".join(create_sql[start : position - 1].split()))
    return checks


def _unique_constraints(connection: sqlite3.Connection, table: str) -> list[list[str]]:
    """Return column lists of UNIQUE constraints/indexes (primary keys excluded)."""
    result: list[list[str]] = []
    for index in connection.execute(f"PRAGMA index_list({_quote(table)})"):
        if index["unique"] and index["origin"] != "pk":
            columns = [row["name"] for row in connection.execute(f"PRAGMA index_info({_quote(index['name'])})")]
            result.append(columns)
    return result


def describe_database(database_path: str | Path) -> str:
    """Return a Markdown description of all tables, columns, keys and relations."""
    path = Path(database_path).resolve()
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        tables = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
        ).fetchall()

        foreign_keys: dict[str, list[sqlite3.Row]] = {
            table["name"]: connection.execute(f"PRAGMA foreign_key_list({_quote(table['name'])})").fetchall()
            for table in tables
        }
        referenced_by: dict[str, list[str]] = {}
        for table, keys in foreign_keys.items():
            for key in keys:
                referenced_by.setdefault(key["table"], []).append(f"{table}.{key['from']}")

        lines = ["## Database schema (SQLite, auto-generated)", ""]
        for table in tables:
            name = table["name"]
            count = connection.execute(f"SELECT COUNT(*) FROM {_quote(name)}").fetchone()[0]
            lines.append(f"### {name} ({count} rows)")

            fk_by_column = {key["from"]: key for key in foreign_keys[name]}
            columns_info = connection.execute(f"PRAGMA table_info({_quote(name)})").fetchall()
            primary_key = [column["name"] for column in sorted(columns_info, key=lambda c: c["pk"]) if column["pk"]]
            for column in columns_info:
                parts = [f"- {column['name']} {column['type'] or 'ANY'}"]
                if len(primary_key) == 1 and column["pk"]:
                    parts.append("PRIMARY KEY")
                if column["notnull"] and not column["pk"]:
                    parts.append("NOT NULL")
                if column["dflt_value"] is not None:
                    parts.append(f"DEFAULT {column['dflt_value']}")
                key = fk_by_column.get(column["name"])
                if key is not None:
                    parts.append(f"→ FK {key['table']}.{key['to']} (ON DELETE {key['on_delete']})")
                lines.append(" ".join(parts))

            if len(primary_key) > 1:
                lines.append(f"- PRIMARY KEY ({', '.join(primary_key)})")
            for columns in _unique_constraints(connection, name):
                lines.append(f"- UNIQUE ({', '.join(columns)})")
            for check in _check_constraints(table["sql"] or ""):
                lines.append(f"- CHECK ({check})")
            if name in referenced_by:
                lines.append(f"- Referenced by: {', '.join(referenced_by[name])}")
            lines.append("")
        return "\n".join(lines).rstrip()
    finally:
        connection.close()


if __name__ == "__main__":
    print(describe_database(Path(__file__).with_name("camera_monitoring.sqlite3")))
