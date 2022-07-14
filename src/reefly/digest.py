"""Operations digest: one cross-domain snapshot for the duty manager.

The daily digest answers "what needs attention today?" by reusing each
domain's own due/open queries -- water alerts, feeding, health checks
and doses, quarantine releases, equipment maintenance and outages,
keeper tasks and dives, events, visitor and retail money, compliance
and breeding -- rather than duplicating their SQL. Every section
carries a count and its top items.

Overall status rules, in order:

* ``critical`` -- an open critical water alert, critical life-support
  equipment down, an open critical inspection finding, or a permit
  that is suspended, expired, revoked or lapsed.
* ``attention`` -- anything else due or overdue: warning alerts, water
  tests, feeding, health checks/doses, quarantine releases,
  maintenance, overdue tasks, low retail stock, expiring products or
  permits, overdue findings, overdue hatches or low-survival cohorts.
* ``ok`` -- none of the above.

The range digest rolls a week (or any number of days) up from the
payments ledger and the dated records of each domain: revenue by kind,
alerts opened/resolved, tasks completed/overdue, visitors, specimens,
quarantine movement and findings opened/corrected.
"""

from __future__ import annotations

from datetime import date, timedelta

from reefly import (
    breeding,
    compliance,
    equipment,
    events,
    feeding,
    health,
    keepers,
    quarantine,
    retail,
    visitors,
    water,
)
from reefly.store import Row, Store
from reefly.values import format_money, parse_date, today_iso, validate_int

# Cohorts below this survival percent need a keeper's eye.
LOW_SURVIVAL_PERCENT = 50.0


def _section(items: list[Row], top: int, **extra: object) -> Row:
    section: Row = {"count": len(items), "items": items[:top]}
    section.update(extra)
    return section


def daily_digest(store: Store, *, on: str | None = None, top: int = 5) -> Row:
    day = parse_date(on, "on") if on else today_iso()
    top = validate_int(top, "top", minimum=1, maximum=50)

    alerts = water.list_alerts(store, status="open") + water.list_alerts(
        store, status="acknowledged"
    )
    alerts.sort(key=lambda a: (a["severity"] != "critical", int(a["id"])))
    critical_alerts = [a for a in alerts if a["severity"] == "critical"]
    warning_alerts = [a for a in alerts if a["severity"] == "warning"]
    tests_due = water.due_tests(store, on=day)

    feeding_due = feeding.due_plans(store, on=day)
    checks_due = health.checks_due(store, on=day)
    doses_due = health.doses_due(store, on=day)

    releases_due: list[Row] = []
    for status in ("observing", "cleared"):
        for case in quarantine.list_cases(store, status=status):
            earliest = quarantine.earliest_clearance(case)
            case["earliest_clearance_on"] = earliest
            if status == "cleared" or earliest <= day:
                releases_due.append(case)

    maintenance_due = equipment.maintenance_due(store, on=day)
    down = equipment.list_equipment(store, status="down")
    critical_down = [u for u in down if u["critical"]]

    tasks_overdue = keepers.list_tasks(store, overdue_as_of=day)
    tasks_due_today = [
        t
        for t in keepers.list_tasks(store)
        if str(t["due_on"]) == day and t["status"] in ("open", "in-progress", "blocked")
    ]
    dives_today = [
        d
        for d in keepers.list_dives(store, status="planned")
        if str(d["dive_date"]) == day
    ]

    events_today = events.list_events(
        store, status="scheduled", date_from=day, date_to=day
    )
    admissions = visitors.admissions_summary(store, on=day)
    revenue = visitors.revenue_report(store, date_from=day, date_to=day)
    tickets_sold = int(
        store.scalar(
            "SELECT COALESCE(SUM(quantity), 0) FROM ticket_sales"
            " WHERE sold_on = ? AND status != 'refunded'",
            (day,),
        )
        or 0
    )
    memberships_sold = int(
        store.scalar("SELECT COUNT(*) FROM members WHERE joined_on = ?", (day,)) or 0
    )

    retail_report = retail.sales_report(store, date_from=day, date_to=day)
    low_stock = retail.low_stock(store)
    expiring = retail.expiring_products(store, days=7, as_of=day)

    compliance_status = compliance.compliance_status(store, day)
    expiring_permits = compliance.expiring_permits(store, day)
    overdue_findings = compliance.list_findings(store, overdue_as_of=day)
    open_critical_findings = compliance.list_findings(
        store, status="open", severity="critical"
    )
    bad_permits = store.all(
        "SELECT code, status, expires_on FROM permits"
        " WHERE status IN ('suspended', 'expired', 'revoked')"
        "    OR (status = 'active' AND expires_on < ?) ORDER BY code",
        (day,),
    )

    overdue_hatches = breeding.overdue_hatches(store, on=day)
    low_survival = [
        c
        for c in breeding.list_cohorts(store)
        if c["stage"] in ("larva", "fry", "juvenile")
        and float(c["survival_percent"]) < LOW_SURVIVAL_PERCENT
    ]

    critical_reasons: list[str] = []
    if critical_alerts:
        critical_reasons.append(f"{len(critical_alerts)} open critical water alert(s)")
    if critical_down:
        critical_reasons.append(
            "critical equipment down: "
            + ", ".join(str(u["code"]) for u in critical_down)
        )
    if open_critical_findings:
        critical_reasons.append(
            f"{len(open_critical_findings)} open critical finding(s)"
        )
    if bad_permits:
        critical_reasons.append(
            "permit(s) not live: "
            + ", ".join(f"{p['code']} ({p['status']})" for p in bad_permits)
        )

    attention_reasons: list[str] = []
    checks: list[tuple[list[Row], str]] = [
        (warning_alerts, "open warning water alert(s)"),
        (tests_due, "tank(s) due a water test"),
        (feeding_due, "feeding plan(s) due"),
        (checks_due, "health check(s) due"),
        (doses_due, "treatment dose(s) due"),
        (releases_due, "quarantine release(s) due"),
        (maintenance_due, "equipment maintenance due"),
        (tasks_overdue, "keeper task(s) overdue"),
        (low_stock, "product(s) at or below reorder level"),
        (list(expiring["expiring"]), "product(s) expiring within 7 days"),
        (list(expiring["expired"]), "expired product(s) still in stock"),
        (expiring_permits, "permit(s) inside renewal lead time"),
        (overdue_findings, "finding(s) overdue"),
        (overdue_hatches, "hatch(es) overdue"),
        (low_survival, "cohort(s) below 50% survival"),
    ]
    for items, label in checks:
        if items:
            attention_reasons.append(f"{len(items)} {label}")

    status = (
        "critical" if critical_reasons else "attention" if attention_reasons else "ok"
    )
    return {
        "date": day,
        "status": status,
        "critical_reasons": critical_reasons,
        "attention_reasons": attention_reasons,
        "sections": {
            "water_alerts": _section(
                alerts,
                top,
                critical=len(critical_alerts),
                warning=len(warning_alerts),
            ),
            "water_tests_due": _section(tests_due, top),
            "feeding_due": _section(
                feeding_due,
                top,
                overdue=sum(1 for p in feeding_due if int(p["days_overdue"]) > 0),
            ),
            "health_checks_due": _section(checks_due, top),
            "treatment_doses_due": _section(doses_due, top),
            "quarantine_releases_due": _section(releases_due, top),
            "equipment_maintenance_due": _section(maintenance_due, top),
            "equipment_down": _section(down, top, critical=len(critical_down)),
            "tasks_overdue": _section(tasks_overdue, top),
            "tasks_due_today": _section(tasks_due_today, top),
            "dives_planned": _section(dives_today, top),
            "events_today": _section(events_today, top),
            "visitors": {
                "admitted": admissions["admitted"],
                "capacity": admissions["capacity"],
                "tickets_sold": tickets_sold,
                "memberships_sold": memberships_sold,
                "revenue_cents": revenue["net_cents"],
                "revenue": revenue["net"],
                "revenue_by_kind": revenue["by_kind"],
            },
            "retail": {
                "units_sold": retail_report["units"],
                "revenue_cents": retail_report["revenue_cents"],
                "revenue": retail_report["revenue"],
                "margin_cents": retail_report["margin_cents"],
                "low_stock_count": len(low_stock),
                "low_stock": low_stock[:top],
                "expiring_count": len(expiring["expiring"]),
                "expired_count": len(expiring["expired"]),
            },
            "compliance": {
                "compliant": compliance_status["compliant"],
                "problems": compliance_status["problems"],
                "permits_expiring": _section(expiring_permits, top),
                "findings_overdue": _section(overdue_findings, top),
                "open_critical_findings": len(open_critical_findings),
            },
            "breeding": {
                "overdue_hatches": _section(overdue_hatches, top),
                "low_survival_cohorts": _section(low_survival, top),
            },
        },
    }


def range_digest(store: Store, *, end: str | None = None, days: int = 7) -> Row:
    days = validate_int(days, "days", minimum=1, maximum=366)
    last = parse_date(end, "end") if end else today_iso()
    first = (date.fromisoformat(last) - timedelta(days=days - 1)).isoformat()

    def count(sql: str, params: tuple[object, ...] = (first, last)) -> int:
        return int(store.scalar(sql, params) or 0)

    revenue = visitors.revenue_report(store, date_from=first, date_to=last)
    by_kind = revenue["by_kind"]
    labels = {
        "ticket": "tickets",
        "membership": "memberships",
        "event": "events",
        "retail": "retail",
        "donation": "donations",
        "group-deposit": "group_deposits",
        "refund": "refunds",
    }
    revenue_by_kind = {
        labels.get(kind, kind): values["total_cents"]
        for kind, values in by_kind.items()
    }
    # Due strictly before the last day: a task due on the last day is
    # due, not yet overdue, matching the daily digest.
    overdue_at_end = keepers.list_tasks(store, overdue_as_of=last)
    retail_report = retail.sales_report(store, date_from=first, date_to=last)
    return {
        "from": first,
        "to": last,
        "days": days,
        "revenue_by_kind_cents": revenue_by_kind,
        "revenue_by_kind": {
            kind: format_money(cents) for kind, cents in revenue_by_kind.items()
        },
        "net_revenue_cents": revenue["net_cents"],
        "net_revenue": revenue["net"],
        "water_alerts_opened": count(
            "SELECT COUNT(*) FROM water_alerts"
            " WHERE substr(created_at, 1, 10) BETWEEN ? AND ?"
        ),
        "water_alerts_resolved": count(
            "SELECT COUNT(*) FROM water_alerts"
            " WHERE resolved_at IS NOT NULL"
            " AND substr(resolved_at, 1, 10) BETWEEN ? AND ?"
        ),
        "water_tests": count(
            "SELECT COUNT(*) FROM water_tests WHERE tested_at BETWEEN ? AND ?"
        ),
        "tasks_completed": count(
            "SELECT COUNT(*) FROM keeper_tasks" " WHERE completed_on BETWEEN ? AND ?"
        ),
        "tasks_overdue_at_end": len(overdue_at_end),
        "visitors_admitted": count(
            "SELECT COALESCE(SUM(party_size), 0) FROM admissions"
            " WHERE admitted_on BETWEEN ? AND ?"
        ),
        "tickets_sold": count(
            "SELECT COALESCE(SUM(quantity), 0) FROM ticket_sales"
            " WHERE sold_on BETWEEN ? AND ? AND status != 'refunded'"
        ),
        "memberships_sold": count(
            "SELECT COUNT(*) FROM members WHERE joined_on BETWEEN ? AND ?"
        ),
        "events_held": count(
            "SELECT COUNT(*) FROM events WHERE event_date BETWEEN ? AND ?"
            " AND status != 'cancelled'"
        ),
        "retail_units_sold": retail_report["units"],
        "retail_margin_cents": retail_report["margin_cents"],
        "donations_received": count(
            "SELECT COUNT(*) FROM donations WHERE donated_on BETWEEN ? AND ?"
            " AND status = 'received'"
        ),
        "new_specimens": count(
            "SELECT COALESCE(SUM(quantity), 0) FROM specimens"
            " WHERE acquired_on BETWEEN ? AND ?"
        ),
        "specimen_deaths": count(
            "SELECT COALESCE(SUM(quantity), 0) FROM mortality_records"
            " WHERE died_on BETWEEN ? AND ?"
        ),
        "quarantine_intakes": count(
            "SELECT COUNT(*) FROM quarantine_cases" " WHERE intake_on BETWEEN ? AND ?"
        ),
        "quarantine_releases": count(
            "SELECT COUNT(*) FROM quarantine_cases" " WHERE released_on BETWEEN ? AND ?"
        ),
        "findings_opened": count(
            "SELECT COUNT(*) FROM inspection_findings"
            " WHERE raised_on BETWEEN ? AND ?"
        ),
        "findings_corrected": count(
            "SELECT COUNT(*) FROM inspection_findings"
            " WHERE corrected_on BETWEEN ? AND ?"
        ),
    }


# -- rendering ---------------------------------------------------------------


def _item_line(item: Row) -> str:
    keys = (
        "code",
        "sku",
        "specimen_code",
        "tank_code",
        "title",
        "parameter",
        "severity",
        "status",
        "due_on",
        "next_due_on",
        "next_maintenance_on",
        "expires_on",
        "event_date",
        "start_time",
        "message",
        "name",
    )
    parts = [f"{key}={item[key]}" for key in keys if item.get(key) not in (None, "")]
    return ", ".join(parts) if parts else str(item.get("id", ""))


def render_daily(digest: Row) -> str:
    lines = [f"Reefly digest {digest['date']}: {str(digest['status']).upper()}"]
    for reason in digest["critical_reasons"]:
        lines.append(f"  CRITICAL: {reason}")
    for reason in digest["attention_reasons"]:
        lines.append(f"  attention: {reason}")
    sections = digest["sections"]
    for name, section in sections.items():
        if isinstance(section, dict) and "count" in section:
            lines.append(f"{name}: {section['count']}")
            for item in section["items"]:
                lines.append(f"  - {_item_line(item)}")
        elif isinstance(section, dict):
            summary = ", ".join(
                f"{key}={value}"
                for key, value in section.items()
                if not isinstance(value, dict | list)
            )
            lines.append(f"{name}: {summary}")
            for key, value in section.items():
                if isinstance(value, dict) and "count" in value:
                    lines.append(f"  {key}: {value['count']}")
                    for item in value["items"]:
                        lines.append(f"    - {_item_line(item)}")
    return "\n".join(lines)


def render_range(digest: Row) -> str:
    lines = [
        f"Reefly digest {digest['from']}..{digest['to']}" f" ({digest['days']} days)"
    ]
    for key, value in digest.items():
        if key in ("from", "to", "days") or isinstance(value, dict):
            continue
        lines.append(f"{key}: {value}")
    if digest["revenue_by_kind"]:
        lines.append("revenue_by_kind:")
        for kind, amount in sorted(digest["revenue_by_kind"].items()):
            lines.append(f"  {kind}: {amount}")
    return "\n".join(lines)
