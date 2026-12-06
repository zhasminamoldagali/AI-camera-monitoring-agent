"""Approach 1: low-level, table-agnostic read tools (get_rows / get_aggregate).

The agent picks the table, columns, filters, grouping and ordering itself and
chains several calls (e.g. aggregate -> look up names). SQL is still never
accepted from the model: every table and column name is checked against the
real schema read from SQLite, values go through placeholders and the database
is opened read-only.
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any, Literal

from typing_extensions import NotRequired, TypedDict


FilterOperator = Literal[
    "=", "!=", ">", ">=", "<", "<=", "in", "not_in", "contains", "starts_with", "is_null", "is_not_null"
]
AggregateFunction = Literal["count", "count_distinct", "sum", "avg", "min", "max"]
SortDirection = Literal["asc", "desc"]

MAX_LIMIT = 500


class Filter(TypedDict):
    """One condition; all filters of a call are combined with AND."""

    column: str
    op: FilterOperator
    value: NotRequired[str | int | float | list[str | int | float] | None]


class Aggregate(TypedDict):
    """One aggregate expression; ``column`` may be omitted only for ``count``."""

    func: AggregateFunction
    column: NotRequired[str | None]
    alias: NotRequired[str | None]


class OrderBy(TypedDict):
    column: str
    direction: NotRequired[SortDirection]


class GenericQueryTools:
    """Run validated, parameterized SELECTs against any table of the database."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path).resolve()
        with self._connection() as connection:
            tables = [
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
                )
            ]
            self.columns: dict[str, list[str]] = {
                table: [row["name"] for row in connection.execute(f'PRAGMA table_info("{table}")')]
                for table in tables
            }

    def _connection(self) -> sqlite3.Connection:
        connection = sqlite3.connect(f"file:{self.database_path.as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        connection.create_function("CASEFOLD", 1, lambda value: value.casefold() if isinstance(value, str) else value)
        return connection

    # ----------------------------------------------------------------- checks
    def _table(self, table: str) -> str:
        if table not in self.columns:
            raise ValueError(f"Unknown table {table!r}. Available tables: {', '.join(self.columns)}")
        return table

    @staticmethod
    def _check(column: str, allowed: list[str], where: str) -> str:
        if column in allowed:
            return column
        raise ValueError(f"Unknown column {column!r} for {where}. Allowed: {', '.join(allowed)}")

    def _column(self, table: str, column: str) -> str:
        return self._check(column, self.columns[table], repr(table))

    @staticmethod
    def _quote(identifier: str) -> str:
        return '"' + identifier + '"'

    def _where(self, allowed: list[str], filters: list[Filter] | None, where: str) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        for item in filters or []:
            column = self._quote(self._check(item["column"], allowed, where))
            op = item["op"]
            value = item.get("value")
            if op == "is_null":
                clauses.append(f"{column} IS NULL")
            elif op == "is_not_null":
                clauses.append(f"{column} IS NOT NULL")
            elif op in ("in", "not_in"):
                values = value if isinstance(value, list) else [value]
                if not values:
                    raise ValueError(f"Filter {op!r} on {item['column']!r} needs a non-empty list value")
                placeholders = ", ".join("?" for _ in values)
                clauses.append(f"{column} {'IN' if op == 'in' else 'NOT IN'} ({placeholders})")
                params.extend(values)
            elif op in ("contains", "starts_with"):
                if value is None or isinstance(value, list):
                    raise ValueError(f"Filter {op!r} on {item['column']!r} needs a string value")
                pattern = f"%{str(value).casefold()}%" if op == "contains" else f"{str(value).casefold()}%"
                clauses.append(f"CASEFOLD({column}) LIKE ?")
                params.append(pattern)
            elif op in ("=", "!=", ">", ">=", "<", "<="):
                if value is None or isinstance(value, list):
                    raise ValueError(f"Filter {op!r} on {item['column']!r} needs a scalar value; use is_null for NULL")
                clauses.append(f"{column} {op} ?")
                params.append(value)
            else:
                raise ValueError(f"Unknown filter operator {op!r}")
        return (f" WHERE {' AND '.join(clauses)}" if clauses else ""), params

    def _order(self, allowed: list[str], order_by: list[OrderBy] | None, where: str) -> str:
        parts = []
        for item in order_by or []:
            direction = item.get("direction", "asc")
            if direction not in ("asc", "desc"):
                raise ValueError("direction must be 'asc' or 'desc'")
            parts.append(f"{self._quote(self._check(item['column'], allowed, where))} {direction.upper()}")
        return f" ORDER BY {', '.join(parts)}" if parts else ""

    @staticmethod
    def _limit(limit: int) -> int:
        if limit < 1:
            raise ValueError("limit must be positive")
        return min(limit, MAX_LIMIT)

    # ------------------------------------------------------------------ tools
    def get_rows(
        self,
        table: str,
        columns: list[str] | None = None,
        filters: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Return rows of one table with optional column list, filters, ordering and paging."""
        table = self._table(table)
        selected = [self._column(table, column) for column in (columns or self.columns[table])]
        where, params = self._where(self.columns[table], filters, repr(table))
        query = (
            f"SELECT {', '.join(map(self._quote, selected))} FROM {self._quote(table)}{where}"
            f"{self._order(self.columns[table], order_by, repr(table))} LIMIT ? OFFSET ?"
        )
        limit = self._limit(limit)
        with self._connection() as connection:
            rows = [dict(row) for row in connection.execute(query, [*params, limit + 1, max(offset, 0)])]
        return {"rows": rows[:limit], "truncated": len(rows) > limit}

    def get_aggregate(
        self,
        table: str,
        aggregates: list[Aggregate] | None = None,
        filters: list[Filter] | None = None,
        group_by: list[str] | None = None,
        having: list[Filter] | None = None,
        order_by: list[OrderBy] | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Compute COUNT/SUM/AVG/MIN/MAX over one table, optionally grouped."""
        table = self._table(table)
        group_columns = [self._column(table, column) for column in (group_by or [])]
        expressions: list[str] = []
        aliases: list[str] = []
        for item in aggregates or [{"func": "count"}]:
            func = item["func"]
            column = item.get("column")
            if column is None and func != "count":
                raise ValueError(f"Aggregate {func!r} needs a column")
            target = "*" if column is None else self._quote(self._column(table, column))
            if func == "count_distinct":
                sql = f"COUNT(DISTINCT {target})"
            elif func in ("count", "sum", "avg", "min", "max"):
                sql = f"{func.upper()}({target})"
            else:
                raise ValueError(f"Unknown aggregate function {func!r}")
            alias = item.get("alias") or (func if column is None else f"{func}_{column}")
            if not alias.replace("_", "").isalnum() or alias in aliases:
                raise ValueError(f"Invalid or duplicate alias {alias!r}")
            expressions.append(f"{sql} AS {self._quote(alias)}")
            aliases.append(alias)

        where, params = self._where(self.columns[table], filters, repr(table))
        query = f"SELECT {', '.join([*map(self._quote, group_columns), *expressions])} FROM {self._quote(table)}{where}"
        if group_columns:
            query += f" GROUP BY {', '.join(map(self._quote, group_columns))}"
        if having:
            # Wrap the grouped query so HAVING filters can use group columns and aggregate aliases.
            having_sql, having_params = self._where([*group_columns, *aliases], having, "having")
            query = f"SELECT * FROM ({query}) AS result{having_sql}"
            params += having_params
        query += self._order([*group_columns, *aliases], order_by, "aggregate result") + " LIMIT ?"
        limit = self._limit(limit)
        with self._connection() as connection:
            rows = [dict(row) for row in connection.execute(query, [*params, limit + 1])]
        return {"rows": rows[:limit], "truncated": len(rows) > limit}
