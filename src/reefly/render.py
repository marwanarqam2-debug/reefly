"""Plain-text and JSON rendering for CLI output."""

from __future__ import annotations

import json
from typing import Any

from reefly.store import Row


def to_json(payload: Any) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, default=str)


def table(rows: list[Row], columns: list[tuple[str, str]]) -> str:
    """Render rows as an aligned table; ``columns`` is (key, heading)."""
    if not rows:
        return "(none)"
    widths = [len(heading) for _, heading in columns]
    rendered: list[list[str]] = []
    for row in rows:
        cells = [_cell(row.get(key)) for key, _ in columns]
        rendered.append(cells)
        for i, cell in enumerate(cells):
            widths[i] = max(widths[i], len(cell))
    lines = [
        "  ".join(h.ljust(w) for (_, h), w in zip(columns, widths, strict=True)),
        "  ".join("-" * w for w in widths),
    ]
    for cells in rendered:
        lines.append("  ".join(c.ljust(w) for c, w in zip(cells, widths, strict=True)))
    return "\n".join(lines)


def key_values(pairs: list[tuple[str, Any]]) -> str:
    width = max((len(k) for k, _ in pairs), default=0)
    return "\n".join(f"{k.ljust(width)}  {_cell(v)}" for k, v in pairs)


def lot_exposure(row: Row) -> str:
    """Headline fields plus the per-tank exposure table."""
    head = key_values(
        [
            (k, v)
            for k, v in row.items()
            if k != "exposed_tanks" and not isinstance(v, list | dict)
        ]
    )
    tanks = [
        {**tank, "resident_specimens": ", ".join(tank["resident_specimens"])}
        for tank in row.get("exposed_tanks") or []
    ]
    body = table(
        tanks,
        [
            ("tank_code", "TANK"),
            ("grams", "GRAMS"),
            ("feedings", "FEEDINGS"),
            ("first_fed_on", "FIRST_FED"),
            ("last_fed_on", "LAST_FED"),
            ("resident_count", "RESIDENTS"),
            ("resident_specimens", "SPECIMENS"),
        ],
    )
    return f"{head}\n{body}"


def _cell(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)
