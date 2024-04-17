"""Shared rendering helpers for the CLI command modules."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

from reefly.render import key_values, table
from reefly.store import Row

#: The subparsers action each area module registers its commands on.
if TYPE_CHECKING:
    SubParsers = argparse._SubParsersAction[argparse.ArgumentParser]
else:  # _SubParsersAction is not subscriptable at runtime
    SubParsers = argparse._SubParsersAction

#: What a command handler returns: (JSON payload, human text).
Result = tuple[object, str]


def _rows(rows: list[Row], columns: list[tuple[str, str]]) -> tuple[object, str]:
    return rows, table(rows, columns)


def _one(row: Row) -> tuple[object, str]:
    return row, key_values([(k, v) for k, v in row.items()])


def _sale(row: Row) -> tuple[object, str]:
    head = key_values(
        [
            (k, v)
            for k, v in row.items()
            if k not in ("lines",) and not isinstance(v, list | dict)
        ]
    )
    lines = row.get("lines") or []
    body = table(
        lines,
        [
            ("sku", "SKU"),
            ("name", "NAME"),
            ("quantity", "QTY"),
            ("refunded_quantity", "REFUNDED"),
            ("unit_price_cents", "UNIT_CENTS"),
            ("line_total_cents", "LINE_CENTS"),
        ],
    )
    return row, f"{head}\n{body}"
