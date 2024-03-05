"""Command-line interface.

Global options (``--db``, ``--actor``, ``--json``) come before the
subcommand. Exit codes: 0 answered, 1 negative answer, 2 unusable
input. Mutating commands require an actor (``--actor`` or the
``REEFLY_ACTOR`` environment variable) so the audit log always names
who made a change.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable

from reefly import (
    __version__,
    acoustics,
    air,
    biosecurity,
    breeding,
    census,
    chemicals,
    coldchain,
    collection,
    compliance,
    cultures,
    digest,
    diveops,
    education,
    effluent,
    emergency,
    enrichment,
    equipment,
    events,
    exhibits,
    feedback,
    feeding,
    genetics,
    giving,
    groups,
    habitat,
    health,
    keepers,
    lab,
    lighting,
    media,
    ops,
    pests,
    propagation,
    quarantine,
    renovation,
    research,
    retail,
    safety,
    seawater,
    signage,
    species,
    specimens,
    tanks,
    timed_entry,
    training,
    transport,
    utilities,
    venue,
    visitors,
    volunteers,
    waste,
    water,
    watercare,
    welfare,
)
from reefly.errors import NotFoundError, ReeflyError
from reefly.render import key_values, table, to_json
from reefly.schema import LATEST_VERSION
from reefly.store import Row, Store
from reefly.values import today_iso

Handler = Callable[[Store, argparse.Namespace], tuple[object, str]]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reefly",
        description="Public aquarium operations: exhibits, tanks, species,"
        " specimens, quarantine, water chemistry and life support.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument(
        "--db",
        default=os.environ.get("REEFLY_DB", "reefly.db"),
        help="database path (default: $REEFLY_DB or reefly.db)",
    )
    parser.add_argument(
        "--actor",
        default=os.environ.get("REEFLY_ACTOR"),
        help="who is making changes (default: $REEFLY_ACTOR)",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create/migrate the database")
    sub.add_parser("health", help="check database integrity and schema")

    exhibit = sub.add_parser("exhibit", help="exhibits/galleries")
    exhibit_sub = exhibit.add_subparsers(dest="action", required=True)
    create = exhibit_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--theme", default="")
    create.add_argument("--visitor-capacity", type=int, default=0)
    create.add_argument("--opened-on")
    create.add_argument("--notes", default="")
    listing = exhibit_sub.add_parser("list")
    listing.add_argument("--status")
    show = exhibit_sub.add_parser("show")
    show.add_argument("code")
    status = exhibit_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    tank = sub.add_parser("tank", help="tanks and systems")
    tank_sub = tank.add_subparsers(dest="action", required=True)
    create = tank_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--exhibit", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--volume-litres", type=float, required=True)
    create.add_argument("--salinity-class", required=True)
    create.add_argument("--temp-min-c", type=float, required=True)
    create.add_argument("--temp-max-c", type=float, required=True)
    create.add_argument("--bioload-capacity-kg", type=float, required=True)
    create.add_argument("--status", default="active")
    create.add_argument("--commissioned-on")
    create.add_argument("--notes", default="")
    listing = tank_sub.add_parser("list")
    listing.add_argument("--exhibit")
    listing.add_argument("--status")
    listing.add_argument("--salinity-class")
    show = tank_sub.add_parser("show")
    show.add_argument("code")
    status = tank_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    sp = sub.add_parser("species", help="species profiles")
    sp_sub = sp.add_subparsers(dest="action", required=True)
    create = sp_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--common-name", required=True)
    create.add_argument("--scientific-name", required=True)
    create.add_argument("--salinity-class", required=True)
    create.add_argument("--temp-min-c", type=float, required=True)
    create.add_argument("--temp-max-c", type=float, required=True)
    create.add_argument("--ph-min", type=float, required=True)
    create.add_argument("--ph-max", type=float, required=True)
    create.add_argument("--salinity-min-ppt", type=float, required=True)
    create.add_argument("--salinity-max-ppt", type=float, required=True)
    create.add_argument("--diet", required=True)
    create.add_argument("--temperament", required=True)
    create.add_argument("--adult-size-cm", type=float, required=True)
    create.add_argument("--conservation-status", default="least-concern")
    create.add_argument("--min-group-size", type=int, default=1)
    create.add_argument("--bioload-kg", type=float, default=0.1)
    create.add_argument("--notes", default="")
    listing = sp_sub.add_parser("list")
    listing.add_argument("--salinity-class")
    listing.add_argument("--conservation-status")
    show = sp_sub.add_parser("show")
    show.add_argument("code")
    incompatible = sp_sub.add_parser("incompatible")
    incompatible.add_argument("species_a")
    incompatible.add_argument("species_b")
    incompatible.add_argument("--reason", default="")
    compatible = sp_sub.add_parser("compatible")
    compatible.add_argument("species_a")
    compatible.add_argument("species_b")

    specimen = sub.add_parser("specimen", help="individual animals and groups")
    specimen_sub = specimen.add_subparsers(dest="action", required=True)
    create = specimen_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--species", required=True)
    create.add_argument("--tank", required=True)
    create.add_argument("--quantity", type=int, default=1)
    create.add_argument("--name", default="")
    create.add_argument("--sex", default="unknown")
    create.add_argument("--life-stage", default="adult")
    create.add_argument("--acquired-on")
    create.add_argument("--source", default="")
    create.add_argument("--notes", default="")
    create.add_argument("--quarantine-days", type=int)
    listing = specimen_sub.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--species")
    listing.add_argument("--status")
    show = specimen_sub.add_parser("show")
    show.add_argument("code")
    transfer = specimen_sub.add_parser("transfer")
    transfer.add_argument("code")
    transfer.add_argument("--to", required=True)
    transfer.add_argument("--reason", default="")
    death = specimen_sub.add_parser("death")
    death.add_argument("code")
    death.add_argument("--quantity", type=int, default=1)
    death.add_argument("--died-on")
    death.add_argument("--cause", default="")
    death.add_argument("--necropsy", default="")

    qt = sub.add_parser("quarantine", help="quarantine intake and release")
    qt_sub = qt.add_subparsers(dest="action", required=True)
    listing = qt_sub.add_parser("list")
    listing.add_argument("--status")
    symptoms = qt_sub.add_parser("symptoms")
    symptoms.add_argument("specimen")
    symptoms.add_argument("--symptoms", required=True)
    clear = qt_sub.add_parser("clear")
    clear.add_argument("specimen")
    clear.add_argument("--cleared-on")
    clear.add_argument("--notes", default="")
    release = qt_sub.add_parser("release")
    release.add_argument("specimen")
    release.add_argument("--to", required=True)
    release.add_argument("--released-on")
    reject = qt_sub.add_parser("reject")
    reject.add_argument("specimen")
    reject.add_argument("--reason", default="")

    water_cmd = sub.add_parser("water", help="water chemistry tests and alerts")
    water_sub = water_cmd.add_subparsers(dest="action", required=True)
    record = water_sub.add_parser("record")
    record.add_argument("tank")
    record.add_argument("--tested-on")
    record.add_argument("--temperature", type=float)
    record.add_argument("--ph", type=float)
    record.add_argument("--ammonia", type=float)
    record.add_argument("--nitrite", type=float)
    record.add_argument("--nitrate", type=float)
    record.add_argument("--salinity", type=float)
    record.add_argument("--alkalinity", type=float)
    record.add_argument("--calcium", type=float)
    record.add_argument("--dissolved-oxygen", type=float)
    record.add_argument("--notes", default="")
    listing = water_sub.add_parser("list")
    listing.add_argument("tank")
    listing.add_argument("--limit", type=int, default=20)
    alerts = water_sub.add_parser("alerts")
    alerts.add_argument("--tank")
    alerts.add_argument("--status")
    alerts.add_argument("--severity")
    ack = water_sub.add_parser("ack")
    ack.add_argument("alert_id", type=int)
    resolve = water_sub.add_parser("resolve")
    resolve.add_argument("alert_id", type=int)
    resolve.add_argument("--resolution", required=True)
    trend = water_sub.add_parser("trend")
    trend.add_argument("tank")
    trend.add_argument("parameter")
    trend.add_argument("--days", type=int, default=30)
    water_sub.add_parser("due")

    feed = sub.add_parser("feed", help="feed stock")
    feed_sub = feed.add_subparsers(dest="action", required=True)
    create = feed_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--stock-grams", type=float, default=0)
    create.add_argument("--reorder-grams", type=float, default=0)
    create.add_argument("--expires-on")
    create.add_argument("--supplier", default="")
    create.add_argument("--notes", default="")
    listing = feed_sub.add_parser("list")
    listing.add_argument("--kind")
    restock = feed_sub.add_parser("restock")
    restock.add_argument("code")
    restock.add_argument("--grams", type=float, required=True)
    restock.add_argument("--expires-on")
    restock.add_argument("--supplier", default="")
    feed_sub.add_parser("stock-report")

    plan = sub.add_parser("feeding", help="feeding plans and events")
    plan_sub = plan.add_subparsers(dest="action", required=True)
    create = plan_sub.add_parser("plan")
    create.add_argument("--tank", required=True)
    create.add_argument("--feed", required=True)
    create.add_argument("--ration-grams", type=float, required=True)
    create.add_argument("--interval-days", type=int, default=1)
    create.add_argument("--specimen")
    create.add_argument("--starts-on")
    create.add_argument("--notes", default="")
    listing = plan_sub.add_parser("plans")
    listing.add_argument("--tank")
    listing.add_argument("--status")
    status = plan_sub.add_parser("status")
    status.add_argument("plan_id", type=int)
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    record = plan_sub.add_parser("record")
    record.add_argument("plan_id", type=int)
    record.add_argument("--grams", type=float)
    record.add_argument("--fed-on")
    record.add_argument("--notes", default="")
    plan_sub.add_parser("due")
    history = plan_sub.add_parser("history")
    history.add_argument("--tank")
    history.add_argument("--limit", type=int, default=50)
    suggest = plan_sub.add_parser("suggest")
    suggest.add_argument("tank")

    med = sub.add_parser("medication", help="medication stock")
    med_sub = med.add_subparsers(dest="action", required=True)
    create = med_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--unit", default="ml")
    create.add_argument("--stock", type=float, default=0)
    create.add_argument("--reorder", type=float, default=0)
    create.add_argument("--expires-on")
    create.add_argument("--withdrawal-days", type=int, default=0)
    create.add_argument("--notes", default="")
    med_sub.add_parser("list")
    restock = med_sub.add_parser("restock")
    restock.add_argument("code")
    restock.add_argument("--amount", type=float, required=True)
    restock.add_argument("--expires-on")

    hl = sub.add_parser("health-check", help="animal health and treatment")
    hl_sub = hl.add_subparsers(dest="action", required=True)
    check = hl_sub.add_parser("record")
    check.add_argument("specimen")
    check.add_argument("--condition", required=True)
    check.add_argument("--kind", default="routine")
    check.add_argument("--checked-on")
    check.add_argument("--weight-kg", type=float)
    check.add_argument("--length-cm", type=float)
    check.add_argument("--findings", default="")
    check.add_argument("--next-check-days", type=int)
    listing = hl_sub.add_parser("list")
    listing.add_argument("specimen")
    hl_sub.add_parser("due")
    summary = hl_sub.add_parser("summary")
    summary.add_argument("specimen")
    prescribe = hl_sub.add_parser("prescribe")
    prescribe.add_argument("--specimen", required=True)
    prescribe.add_argument("--medication", required=True)
    prescribe.add_argument("--dose-basis", required=True)
    prescribe.add_argument("--dose-rate", type=float, required=True)
    prescribe.add_argument("--interval-days", type=int, default=1)
    prescribe.add_argument("--total-doses", type=int, default=1)
    prescribe.add_argument("--starts-on")
    prescribe.add_argument("--diagnosis", default="")
    prescribe.add_argument("--notes", default="")
    courses = hl_sub.add_parser("courses")
    courses.add_argument("--specimen")
    courses.add_argument("--status")
    administer = hl_sub.add_parser("administer")
    administer.add_argument("course_id", type=int)
    administer.add_argument("--given-on")
    administer.add_argument("--notes", default="")
    stop = hl_sub.add_parser("stop")
    stop.add_argument("course_id", type=int)
    stop.add_argument("--reason", required=True)
    hl_sub.add_parser("doses-due")

    eq = sub.add_parser("equipment", help="life-support equipment")
    eq_sub = eq.add_subparsers(dest="action", required=True)
    create = eq_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--tank")
    create.add_argument("--exhibit")
    create.add_argument("--manufacturer", default="")
    create.add_argument("--model", default="")
    create.add_argument("--installed-on")
    create.add_argument("--maintenance-interval-days", type=int)
    create.add_argument("--critical", action="store_true", default=None)
    create.add_argument("--purchase-cost")
    create.add_argument("--notes", default="")
    listing = eq_sub.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    show = eq_sub.add_parser("show")
    show.add_argument("code")
    status = eq_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    reading = eq_sub.add_parser("reading")
    reading.add_argument("code")
    reading.add_argument("--kind", required=True)
    reading.add_argument("--value", type=float, required=True)
    reading.add_argument("--expected-min", type=float)
    reading.add_argument("--expected-max", type=float)
    reading.add_argument("--read-on")
    reading.add_argument("--notes", default="")
    readings = eq_sub.add_parser("readings")
    readings.add_argument("code")
    readings.add_argument("--kind")
    maint = eq_sub.add_parser("maintain")
    maint.add_argument("code")
    maint.add_argument("--kind", required=True)
    maint.add_argument("--done-on")
    maint.add_argument("--cost")
    maint.add_argument("--downtime-hours", type=float, default=0)
    maint.add_argument("--notes", default="")
    maint.add_argument("--no-return", action="store_true")
    history = eq_sub.add_parser("history")
    history.add_argument("code")
    eq_sub.add_parser("due")
    eq_sub.add_parser("risk")

    tt = sub.add_parser("ticket-type", help="ticket types and prices")
    tt_sub = tt.add_subparsers(dest="action", required=True)
    create = tt_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--category", required=True)
    create.add_argument("--price", required=True)
    create.add_argument("--valid-days", type=int, default=1)
    create.add_argument("--notes", default="")
    listing = tt_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--category")
    show = tt_sub.add_parser("show")
    show.add_argument("code")
    status = tt_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    price = tt_sub.add_parser("price")
    price.add_argument("code")
    price.add_argument("--price", required=True)
    price.add_argument("--reason", default="")

    plan_cmd = sub.add_parser("membership-plan", help="membership plans")
    plan_sub = plan_cmd.add_subparsers(dest="action", required=True)
    create = plan_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--price", required=True)
    create.add_argument("--duration-days", type=int, default=365)
    create.add_argument("--max-household", type=int, default=2)
    create.add_argument("--guest-passes", type=int, default=0)
    create.add_argument("--ticket-discount-percent", type=int, default=0)
    create.add_argument("--notes", default="")
    listing = plan_sub.add_parser("list")
    listing.add_argument("--status")
    show = plan_sub.add_parser("show")
    show.add_argument("code")
    status = plan_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    member = sub.add_parser("member", help="members and admission")
    member_sub = member.add_subparsers(dest="action", required=True)
    join = member_sub.add_parser("join")
    join.add_argument("code")
    join.add_argument("--plan", required=True)
    join.add_argument("--name", required=True)
    join.add_argument("--email", default="")
    join.add_argument("--household-size", type=int, default=1)
    join.add_argument("--joined-on")
    join.add_argument("--method", default="card")
    join.add_argument("--notes", default="")
    listing = member_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--plan")
    listing.add_argument("--expiring-within-days", type=int)
    show = member_sub.add_parser("show")
    show.add_argument("code")
    renew = member_sub.add_parser("renew")
    renew.add_argument("code")
    renew.add_argument("--renewed-on")
    renew.add_argument("--plan")
    renew.add_argument("--method", default="card")
    status = member_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    lapse = member_sub.add_parser("lapse-expired")
    lapse.add_argument("--on")
    admit = member_sub.add_parser("admit")
    admit.add_argument("code")
    admit.add_argument("--party-size", type=int, default=1)
    admit.add_argument("--on")
    admit.add_argument("--exhibit")
    admit.add_argument("--notes", default="")

    ticket = sub.add_parser("ticket", help="ticket sales and admission")
    ticket_sub = ticket.add_subparsers(dest="action", required=True)
    sell = ticket_sub.add_parser("sell")
    sell.add_argument("--type", required=True, dest="ticket_type")
    sell.add_argument("--quantity", type=int, default=1)
    sell.add_argument("--sold-on")
    sell.add_argument("--valid-from")
    sell.add_argument("--channel", default="walkup")
    sell.add_argument("--buyer-name", default="")
    sell.add_argument("--member")
    sell.add_argument("--method", default="card")
    listing = ticket_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--from", dest="sold_from")
    listing.add_argument("--to", dest="sold_to")
    listing.add_argument("--member")
    listing.add_argument("--limit", type=int, default=100)
    show = ticket_sub.add_parser("show")
    show.add_argument("sale_id", type=int)
    admit = ticket_sub.add_parser("admit")
    admit.add_argument("sale_id", type=int)
    admit.add_argument("--party-size", type=int, default=1)
    admit.add_argument("--on")
    admit.add_argument("--exhibit")
    admit.add_argument("--notes", default="")
    refund = ticket_sub.add_parser("refund")
    refund.add_argument("sale_id", type=int)
    refund.add_argument("--on")
    refund.add_argument("--reason", required=True)
    refund.add_argument("--method", default="card")

    group = sub.add_parser("group", help="group bookings")
    group_sub = group.add_subparsers(dest="action", required=True)
    create = group_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--organisation", required=True)
    create.add_argument("--visit-on", required=True)
    create.add_argument("--adults", type=int, required=True)
    create.add_argument("--children", type=int, default=0)
    create.add_argument("--adult-price", default="0")
    create.add_argument("--child-price", default="0")
    create.add_argument("--contact-name", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--exhibit")
    create.add_argument("--notes", default="")
    listing = group_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--from", dest="visit_from")
    listing.add_argument("--to", dest="visit_to")
    show = group_sub.add_parser("show")
    show.add_argument("code")
    deposit = group_sub.add_parser("deposit")
    deposit.add_argument("code")
    deposit.add_argument("--amount", required=True)
    deposit.add_argument("--paid-on")
    deposit.add_argument("--method", default="transfer")
    status = group_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--on")
    status.add_argument("--actual-party-size", type=int)
    status.add_argument("--reason", default="")

    visitor = sub.add_parser("visitor", help="admissions and revenue")
    visitor_sub = visitor.add_subparsers(dest="action", required=True)
    summary = visitor_sub.add_parser("summary")
    summary.add_argument("--on")
    listing = visitor_sub.add_parser("admissions")
    listing.add_argument("--on")
    listing.add_argument("--kind")
    listing.add_argument("--limit", type=int, default=100)
    comp = visitor_sub.add_parser("comp")
    comp.add_argument("--party-size", type=int, default=1)
    comp.add_argument("--on")
    comp.add_argument("--reason", required=True)
    comp.add_argument("--exhibit")
    revenue = visitor_sub.add_parser("revenue")
    revenue.add_argument("--from", dest="date_from")
    revenue.add_argument("--to", dest="date_to")
    payments = visitor_sub.add_parser("payments")
    payments.add_argument("--kind")
    payments.add_argument("--limit", type=int, default=100)

    event = sub.add_parser("event", help="events, shows and bookings")
    event_sub = event.add_subparsers(dest="action", required=True)
    create = event_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--title", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--date", required=True, dest="event_date")
    create.add_argument("--start-time", required=True)
    create.add_argument("--duration-minutes", type=int, default=45)
    create.add_argument("--capacity", type=int, default=50)
    create.add_argument("--price", default="0")
    create.add_argument("--member-price")
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--presenter", default="")
    create.add_argument("--min-age", type=int, default=0)
    create.add_argument("--description", default="")
    series = event_sub.add_parser("series")
    series.add_argument("code_prefix")
    series.add_argument("--occurrences", type=int, required=True)
    series.add_argument("--interval-days", type=int, default=7)
    series.add_argument("--title", required=True)
    series.add_argument("--kind", required=True)
    series.add_argument("--date", required=True, dest="event_date")
    series.add_argument("--start-time", required=True)
    series.add_argument("--duration-minutes", type=int, default=45)
    series.add_argument("--capacity", type=int, default=50)
    series.add_argument("--price", default="0")
    series.add_argument("--member-price")
    series.add_argument("--exhibit")
    series.add_argument("--tank")
    series.add_argument("--presenter", default="")
    series.add_argument("--min-age", type=int, default=0)
    series.add_argument("--description", default="")
    listing = event_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--exhibit")
    listing.add_argument("--presenter")
    listing.add_argument("--from", dest="date_from")
    listing.add_argument("--to", dest="date_to")
    upcoming = event_sub.add_parser("upcoming")
    upcoming.add_argument("--on")
    upcoming.add_argument("--days", type=int, default=14)
    show = event_sub.add_parser("show")
    show.add_argument("code")
    reschedule = event_sub.add_parser("reschedule")
    reschedule.add_argument("code")
    reschedule.add_argument("--date", required=True, dest="event_date")
    reschedule.add_argument("--start-time")
    reschedule.add_argument("--reason", default="")
    cancel = event_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    complete = event_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--on")
    book = event_sub.add_parser("book")
    book.add_argument("code")
    book.add_argument("--party-size", type=int, default=1)
    book.add_argument("--name", default="")
    book.add_argument("--email", default="")
    book.add_argument("--member")
    book.add_argument("--booked-on")
    book.add_argument("--no-waitlist", action="store_true")
    book.add_argument("--method", default="card")
    bookings = event_sub.add_parser("bookings")
    bookings.add_argument("--event")
    bookings.add_argument("--status")
    bookings.add_argument("--member")
    cancel_booking = event_sub.add_parser("cancel-booking")
    cancel_booking.add_argument("booking_id", type=int)
    cancel_booking.add_argument("--on")
    cancel_booking.add_argument("--reason", default="")
    check_in = event_sub.add_parser("check-in")
    check_in.add_argument("booking_id", type=int)
    check_in.add_argument("--on")
    check_in.add_argument("--actual-party-size", type=int)
    report = event_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")

    breed = sub.add_parser("breeding", help="breeding groups and spawning")
    breed_sub = breed.add_subparsers(dest="action", required=True)
    create = breed_sub.add_parser("group")
    create.add_argument("code")
    create.add_argument("--species", required=True)
    create.add_argument("--tank", required=True)
    create.add_argument("--male")
    create.add_argument("--female")
    create.add_argument("--group-specimen")
    create.add_argument("--rest-days", type=int, default=30)
    create.add_argument("--started-on")
    create.add_argument("--notes", default="")
    listing = breed_sub.add_parser("groups")
    listing.add_argument("--status")
    listing.add_argument("--species")
    listing.add_argument("--tank")
    show = breed_sub.add_parser("show")
    show.add_argument("code")
    status = breed_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    spawn = breed_sub.add_parser("spawn")
    spawn.add_argument("code")
    spawn.add_argument("--spawned-on")
    spawn.add_argument("--method", default="natural")
    spawn.add_argument("--egg-count", type=int)
    spawn.add_argument("--fertilisation-percent", type=float)
    spawn.add_argument("--incubation-days", type=int, default=7)
    spawn.add_argument("--notes", default="")
    spawnings = breed_sub.add_parser("spawnings")
    spawnings.add_argument("--group")
    spawnings.add_argument("--status")
    hatch = breed_sub.add_parser("hatch")
    hatch.add_argument("spawning_id", type=int)
    hatch.add_argument("--larval-tank", required=True)
    hatch.add_argument("--initial-count", type=int, required=True)
    hatch.add_argument("--hatched-on")
    hatch.add_argument("--notes", default="")
    fail = breed_sub.add_parser("fail")
    fail.add_argument("spawning_id", type=int)
    fail.add_argument("--status", default="failed")
    fail.add_argument("--reason", required=True)
    breed_sub.add_parser("overdue-hatches")
    breed_sub.add_parser("report")

    cohort = sub.add_parser("cohort", help="larval cohorts")
    cohort_sub = cohort.add_subparsers(dest="action", required=True)
    listing = cohort_sub.add_parser("list")
    listing.add_argument("--stage")
    listing.add_argument("--species")
    listing.add_argument("--tank")
    show = cohort_sub.add_parser("show")
    show.add_argument("cohort_id", type=int)
    advance = cohort_sub.add_parser("advance")
    advance.add_argument("cohort_id", type=int)
    advance.add_argument("--stage", required=True)
    advance.add_argument("--on")
    advance.add_argument("--notes", default="")
    adjust = cohort_sub.add_parser("adjust")
    adjust.add_argument("cohort_id", type=int)
    adjust.add_argument("--kind", required=True)
    adjust.add_argument("--quantity", type=int, required=True)
    adjust.add_argument("--on")
    adjust.add_argument("--reason", required=True)
    graduate = cohort_sub.add_parser("graduate")
    graduate.add_argument("cohort_id", type=int)
    graduate.add_argument("--specimen", required=True)
    graduate.add_argument("--to", required=True)
    graduate.add_argument("--quantity", type=int)
    graduate.add_argument("--on")

    keeper = sub.add_parser("keeper", help="keepers, roles and certifications")
    keeper_sub = keeper.add_subparsers(dest="action", required=True)
    create = keeper_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--role", default="keeper")
    create.add_argument("--hired-on")
    create.add_argument("--dive-cert-level", default="none")
    create.add_argument("--dive-cert-expires-on")
    create.add_argument("--first-aid-expires-on")
    create.add_argument("--max-weekly-hours", type=float, default=40.0)
    create.add_argument("--notes", default="")
    listing = keeper_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--role")
    show = keeper_sub.add_parser("show")
    show.add_argument("code")
    status = keeper_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    renew = keeper_sub.add_parser("renew-dive-cert")
    renew.add_argument("code")
    renew.add_argument("--level", required=True)
    renew.add_argument("--expires-on", required=True)
    expiring = keeper_sub.add_parser("expiring-certs")
    expiring.add_argument("--within-days", type=int, default=30)
    expiring.add_argument("--as-of")

    shift = sub.add_parser("shift", help="keeper shifts and roster")
    shift_sub = shift.add_subparsers(dest="action", required=True)
    schedule = shift_sub.add_parser("schedule")
    schedule.add_argument("--keeper", required=True)
    schedule.add_argument("--date", required=True)
    schedule.add_argument("--start-time", required=True)
    schedule.add_argument("--end-time", required=True)
    schedule.add_argument("--kind", default="day")
    schedule.add_argument("--exhibit")
    schedule.add_argument("--notes", default="")
    listing = shift_sub.add_parser("list")
    listing.add_argument("--keeper")
    listing.add_argument("--date")
    listing.add_argument("--status")
    show = shift_sub.add_parser("show")
    show.add_argument("shift_id", type=int)
    status = shift_sub.add_parser("status")
    status.add_argument("shift_id", type=int)
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    roster = shift_sub.add_parser("roster")
    roster.add_argument("--date")
    hours = shift_sub.add_parser("hours")
    hours.add_argument("--date")

    task = sub.add_parser("task", help="keeper tasks")
    task_sub = task.add_subparsers(dest="action", required=True)
    create = task_sub.add_parser("create")
    create.add_argument("--title", required=True)
    create.add_argument("--kind", default="general")
    create.add_argument("--priority", default="normal")
    create.add_argument("--keeper")
    create.add_argument("--tank")
    create.add_argument("--exhibit")
    create.add_argument("--due-on")
    create.add_argument("--due-time")
    create.add_argument("--recurrence-days", type=int)
    create.add_argument("--notes", default="")
    listing = task_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--keeper")
    listing.add_argument("--tank")
    listing.add_argument("--kind")
    overdue = task_sub.add_parser("overdue")
    overdue.add_argument("--as-of")
    show = task_sub.add_parser("show")
    show.add_argument("task_id", type=int)
    assign = task_sub.add_parser("assign")
    assign.add_argument("task_id", type=int)
    assign.add_argument("--keeper")
    status = task_sub.add_parser("status")
    status.add_argument("task_id", type=int)
    status.add_argument("new_status")
    status.add_argument("--completed-by")
    status.add_argument("--completed-on")
    status.add_argument("--reason", default="")
    workload = task_sub.add_parser("workload")
    workload.add_argument("--as-of")

    dive = sub.add_parser("dive", help="dive and in-tank cleaning sessions")
    dive_sub = dive.add_subparsers(dest="action", required=True)
    plan = dive_sub.add_parser("plan")
    plan.add_argument("--tank", required=True)
    plan.add_argument("--keeper", required=True)
    plan.add_argument("--date", required=True)
    plan.add_argument("--start-time", required=True)
    plan.add_argument("--duration-minutes", type=int, default=60)
    plan.add_argument("--purpose", default="cleaning")
    plan.add_argument("--buddy")
    plan.add_argument("--notes", default="")
    listing = dive_sub.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--keeper")
    listing.add_argument("--status")
    show = dive_sub.add_parser("show")
    show.add_argument("dive_id", type=int)
    complete = dive_sub.add_parser("complete")
    complete.add_argument("dive_id", type=int)
    complete.add_argument("--visibility-m", type=float)
    complete.add_argument("--water-temp-c", type=float)
    complete.add_argument("--findings", default="")
    complete.add_argument("--actual-duration-minutes", type=int)
    abort = dive_sub.add_parser("abort")
    abort.add_argument("dive_id", type=int)
    abort.add_argument("--reason", required=True)
    report = dive_sub.add_parser("report")
    report.add_argument("--since")

    donor = sub.add_parser("donor", help="donors")
    donor_sub = donor.add_subparsers(dest="action", required=True)
    create = donor_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", default="individual")
    create.add_argument("--email", default="")
    create.add_argument("--phone", default="")
    create.add_argument("--anonymous", action="store_true")
    create.add_argument("--joined-on")
    create.add_argument("--notes", default="")
    listing = donor_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    show = donor_sub.add_parser("show")
    show.add_argument("code")
    status = donor_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    campaign = sub.add_parser("campaign", help="fundraising campaigns")
    campaign_sub = campaign.add_subparsers(dest="action", required=True)
    create = campaign_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--goal", required=True)
    create.add_argument("--starts-on")
    create.add_argument("--ends-on")
    create.add_argument("--purpose", default="")
    create.add_argument("--notes", default="")
    listing = campaign_sub.add_parser("list")
    listing.add_argument("--status")
    show = campaign_sub.add_parser("show")
    show.add_argument("code")
    status = campaign_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    donation = sub.add_parser("donation", help="donations and receipts")
    donation_sub = donation.add_subparsers(dest="action", required=True)
    record = donation_sub.add_parser("record")
    record.add_argument("--amount", required=True)
    record.add_argument("--donor")
    record.add_argument("--campaign")
    record.add_argument("--on")
    record.add_argument("--method", default="card")
    record.add_argument("--notes", default="")
    listing = donation_sub.add_parser("list")
    listing.add_argument("--donor")
    listing.add_argument("--campaign")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    show = donation_sub.add_parser("show")
    show.add_argument("donation_id", type=int)
    refund = donation_sub.add_parser("refund")
    refund.add_argument("donation_id", type=int)
    refund.add_argument("--reason", required=True)
    refund.add_argument("--on")
    refund.add_argument("--method", default="card")

    pledge = sub.add_parser("pledge", help="pledges paid in instalments")
    pledge_sub = pledge.add_subparsers(dest="action", required=True)
    create = pledge_sub.add_parser("create")
    create.add_argument("--donor", required=True)
    create.add_argument("--total", required=True)
    create.add_argument("--instalment", required=True)
    create.add_argument("--frequency", default="monthly")
    create.add_argument("--campaign")
    create.add_argument("--starts-on")
    create.add_argument("--notes", default="")
    listing = pledge_sub.add_parser("list")
    listing.add_argument("--donor")
    listing.add_argument("--status")
    show = pledge_sub.add_parser("show")
    show.add_argument("pledge_id", type=int)
    pay = pledge_sub.add_parser("pay")
    pay.add_argument("pledge_id", type=int)
    pay.add_argument("--amount")
    pay.add_argument("--on")
    pay.add_argument("--method", default="card")
    status = pledge_sub.add_parser("status")
    status.add_argument("pledge_id", type=int)
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    overdue = pledge_sub.add_parser("overdue")
    overdue.add_argument("--as-of")

    sponsorship = sub.add_parser(
        "sponsorship", help="specimen, tank and exhibit sponsorships"
    )
    sponsorship_sub = sponsorship.add_subparsers(dest="action", required=True)
    create = sponsorship_sub.add_parser("create")
    create.add_argument("--donor", required=True)
    create.add_argument("--monthly", required=True)
    create.add_argument("--specimen")
    create.add_argument("--tank")
    create.add_argument("--exhibit")
    create.add_argument("--term-months", type=int, default=12)
    create.add_argument("--starts-on")
    create.add_argument("--exclusive", action="store_true")
    create.add_argument("--recognition-name", default="")
    create.add_argument("--notes", default="")
    listing = sponsorship_sub.add_parser("list")
    listing.add_argument("--donor")
    listing.add_argument("--status")
    listing.add_argument("--due-before")
    show = sponsorship_sub.add_parser("show")
    show.add_argument("sponsorship_id", type=int)
    pay = sponsorship_sub.add_parser("pay")
    pay.add_argument("sponsorship_id", type=int)
    pay.add_argument("--months", type=int, default=1)
    pay.add_argument("--on")
    pay.add_argument("--method", default="card")
    renew = sponsorship_sub.add_parser("renew")
    renew.add_argument("sponsorship_id", type=int)
    renew.add_argument("--term-months", type=int, default=12)
    renew.add_argument("--on")
    cancel = sponsorship_sub.add_parser("cancel")
    cancel.add_argument("sponsorship_id", type=int)
    cancel.add_argument("--reason", required=True)
    lapse = sponsorship_sub.add_parser("lapse-overdue")
    lapse.add_argument("--as-of")

    giving_cmd = sub.add_parser("giving", help="giving reports")
    giving_sub = giving_cmd.add_subparsers(dest="action", required=True)
    report = giving_sub.add_parser("report")
    report.add_argument("--since")
    report.add_argument("--until")

    permit = sub.add_parser("permit", help="permits and licences")
    permit_sub = permit.add_subparsers(dest="action", required=True)
    create = permit_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--authority", required=True)
    create.add_argument("--reference", required=True)
    create.add_argument("--issued-on", required=True)
    create.add_argument("--expires-on", required=True)
    create.add_argument("--exhibit")
    create.add_argument("--renewal-lead-days", type=int, default=60)
    create.add_argument("--notes", default="")
    listing = permit_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    show = permit_sub.add_parser("show")
    show.add_argument("code")
    status = permit_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    renew = permit_sub.add_parser("renew")
    renew.add_argument("code")
    renew.add_argument("--expires-on", required=True)
    renew.add_argument("--reference")
    expiring = permit_sub.add_parser("expiring")
    expiring.add_argument("--as-of")
    expire = permit_sub.add_parser("expire-lapsed")
    expire.add_argument("--as-of")

    inspection = sub.add_parser("inspection", help="inspections and audits")
    inspection_sub = inspection.add_subparsers(dest="action", required=True)
    schedule = inspection_sub.add_parser("schedule")
    schedule.add_argument("--kind", required=True)
    schedule.add_argument("--inspector", required=True)
    schedule.add_argument("--date", required=True)
    schedule.add_argument("--organisation", default="")
    schedule.add_argument("--exhibit")
    schedule.add_argument("--permit")
    schedule.add_argument("--notes", default="")
    listing = inspection_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--due-before")
    show = inspection_sub.add_parser("show")
    show.add_argument("inspection_id", type=int)
    start = inspection_sub.add_parser("start")
    start.add_argument("inspection_id", type=int)
    complete = inspection_sub.add_parser("complete")
    complete.add_argument("inspection_id", type=int)
    complete.add_argument("--result", required=True)
    complete.add_argument("--on")
    complete.add_argument("--score", type=float)
    complete.add_argument("--summary", default="")
    cancel = inspection_sub.add_parser("cancel")
    cancel.add_argument("inspection_id", type=int)
    cancel.add_argument("--reason", required=True)

    finding = sub.add_parser("finding", help="inspection findings")
    finding_sub = finding.add_subparsers(dest="action", required=True)
    add = finding_sub.add_parser("add")
    add.add_argument("inspection_id", type=int)
    add.add_argument("--severity", required=True)
    add.add_argument("--area", required=True)
    add.add_argument("--description", required=True)
    add.add_argument("--tank")
    add.add_argument("--due-on")
    add.add_argument("--raised-on")
    listing = finding_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--severity")
    listing.add_argument("--inspection", type=int)
    overdue = finding_sub.add_parser("overdue")
    overdue.add_argument("--as-of")
    show = finding_sub.add_parser("show")
    show.add_argument("finding_id", type=int)
    correct = finding_sub.add_parser("correct")
    correct.add_argument("finding_id", type=int)
    correct.add_argument("--evidence", required=True)
    correct.add_argument("--corrected-by", required=True)
    correct.add_argument("--on")
    extend = finding_sub.add_parser("extend")
    extend.add_argument("finding_id", type=int)
    extend.add_argument("--days", type=int, required=True)
    extend.add_argument("--reason", required=True)
    accept = finding_sub.add_parser("accept-risk")
    accept.add_argument("finding_id", type=int)
    accept.add_argument("--reason", required=True)
    finding_sub.add_parser("repeats")

    compliance_cmd = sub.add_parser("compliance", help="compliance roll-up")
    compliance_sub = compliance_cmd.add_subparsers(dest="action", required=True)
    status = compliance_sub.add_parser("status")
    status.add_argument("--as-of")
    report = compliance_sub.add_parser("report")
    report.add_argument("--as-of")

    product = sub.add_parser("product", help="retail and cafe products")
    product_sub = product.add_subparsers(dest="action", required=True)
    create = product_sub.add_parser("create")
    create.add_argument("sku")
    create.add_argument("--name", required=True)
    create.add_argument("--category", default="retail")
    create.add_argument("--price", required=True)
    create.add_argument("--cost", default="0")
    create.add_argument("--stock", type=int, default=0)
    create.add_argument("--reorder-level", type=int, default=0)
    create.add_argument("--expires-on")
    create.add_argument(
        "--perishable", action=argparse.BooleanOptionalAction, default=None
    )
    create.add_argument("--notes", default="")
    listing = product_sub.add_parser("list")
    listing.add_argument("--category")
    listing.add_argument(
        "--active", action=argparse.BooleanOptionalAction, default=None
    )
    show = product_sub.add_parser("show")
    show.add_argument("sku")
    price = product_sub.add_parser("price")
    price.add_argument("sku")
    price.add_argument("--price")
    price.add_argument("--cost")
    restock = product_sub.add_parser("restock")
    restock.add_argument("sku")
    restock.add_argument("--quantity", type=int, required=True)
    restock.add_argument("--reason", required=True)
    restock.add_argument("--on")
    restock.add_argument("--expires-on")
    adjust = product_sub.add_parser("adjust")
    adjust.add_argument("sku")
    adjust.add_argument("--delta", type=int, required=True)
    adjust.add_argument("--kind", default="correction")
    adjust.add_argument("--reason", required=True)
    adjust.add_argument("--on")
    deactivate = product_sub.add_parser("deactivate")
    deactivate.add_argument("sku")
    deactivate.add_argument("--reason", default="")
    activate = product_sub.add_parser("activate")
    activate.add_argument("sku")
    activate.add_argument("--reason", default="")
    adjustments = product_sub.add_parser("adjustments")
    adjustments.add_argument("--sku")
    adjustments.add_argument("--kind")
    adjustments.add_argument("--limit", type=int, default=100)

    sale = sub.add_parser("sale", help="retail and cafe sales")
    sale_sub = sale.add_subparsers(dest="action", required=True)
    create = sale_sub.add_parser("create")
    create.add_argument("--line", action="append", required=True, dest="lines")
    create.add_argument("--on")
    create.add_argument("--member")
    create.add_argument("--discount-percent", type=int)
    create.add_argument("--discount-reason", default="")
    create.add_argument("--method", default="card")
    create.add_argument("--notes", default="")
    listing = sale_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--from", dest="date_from")
    listing.add_argument("--to", dest="date_to")
    listing.add_argument("--limit", type=int, default=100)
    show = sale_sub.add_parser("show")
    show.add_argument("sale_id", type=int)
    refund = sale_sub.add_parser("refund")
    refund.add_argument("sale_id", type=int)
    refund.add_argument("--line", action="append", dest="lines")
    refund.add_argument("--reason", required=True)
    refund.add_argument("--on")
    refund.add_argument("--method", default="card")

    retail_cmd = sub.add_parser("retail", help="retail and cafe reports")
    retail_sub = retail_cmd.add_subparsers(dest="action", required=True)
    report = retail_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")
    retail_sub.add_parser("low-stock")
    expiring = retail_sub.add_parser("expiring")
    expiring.add_argument("--days", type=int, default=14)
    expiring.add_argument("--as-of")
    waste = retail_sub.add_parser("waste")
    waste.add_argument("--from", dest="date_from")
    waste.add_argument("--to", dest="date_to")

    institution = sub.add_parser("institution", help="partner institutions")
    institution_sub = institution.add_subparsers(dest="action", required=True)
    create = institution_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", default="aquarium")
    create.add_argument("--country", default="")
    create.add_argument("--contact-name", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--accreditation-expires-on")
    create.add_argument("--notes", default="")
    listing = institution_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    show = institution_sub.add_parser("show")
    show.add_argument("code")
    status = institution_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")

    acquisition = sub.add_parser("acquisition", help="animal acquisitions")
    acquisition_sub = acquisition.add_subparsers(dest="action", required=True)
    propose = acquisition_sub.add_parser("propose")
    propose.add_argument("--species", required=True)
    propose.add_argument("--quantity", type=int, default=1)
    propose.add_argument("--source-kind", default="purchase")
    propose.add_argument("--institution")
    propose.add_argument("--unit-cost")
    propose.add_argument("--transport-cost")
    propose.add_argument("--destination-tank")
    propose.add_argument("--quarantine-tank")
    propose.add_argument("--expected-on")
    propose.add_argument("--permit-reference", default="")
    propose.add_argument("--rationale", default="")
    propose.add_argument("--return-due-on")
    propose.add_argument("--on")
    propose.add_argument("--notes", default="")
    listing = acquisition_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--species")
    listing.add_argument("--institution")
    listing.add_argument("--overdue-as-of")
    show = acquisition_sub.add_parser("show")
    show.add_argument("acquisition_id", type=int)
    for verb in ("approve", "reject", "cancel"):
        cmd = acquisition_sub.add_parser(verb)
        cmd.add_argument("acquisition_id", type=int)
        cmd.add_argument("--reason", default="")
        cmd.add_argument("--on")
    for verb in ("order", "complete"):
        cmd = acquisition_sub.add_parser(verb)
        cmd.add_argument("acquisition_id", type=int)
        cmd.add_argument("--on")
    ship = acquisition_sub.add_parser("ship")
    ship.add_argument("acquisition_id", type=int)
    ship.add_argument("--on")
    ship.add_argument("--expected-on")
    receive = acquisition_sub.add_parser("receive")
    receive.add_argument("acquisition_id", type=int)
    receive.add_argument("--specimen", required=True)
    receive.add_argument("--quarantine-tank")
    receive.add_argument("--quarantine-days", type=int)
    receive.add_argument("--sex", default="unknown")
    receive.add_argument("--life-stage", default="adult")
    receive.add_argument("--name", default="")
    receive.add_argument("--on")

    deaccession = sub.add_parser("deaccession", help="animals leaving")
    deaccession_sub = deaccession.add_subparsers(dest="action", required=True)
    propose = deaccession_sub.add_parser("propose")
    propose.add_argument("--specimen", required=True)
    propose.add_argument("--kind", default="transfer-out")
    propose.add_argument("--quantity", type=int)
    propose.add_argument("--institution")
    propose.add_argument("--reason", required=True)
    propose.add_argument("--permit-reference", default="")
    propose.add_argument("--transport-cost")
    propose.add_argument("--scheduled-on")
    propose.add_argument("--return-due-on")
    propose.add_argument("--on")
    propose.add_argument("--notes", default="")
    listing = deaccession_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--specimen")
    listing.add_argument("--institution")
    show = deaccession_sub.add_parser("show")
    show.add_argument("deaccession_id", type=int)
    for verb in ("approve", "reject", "cancel"):
        cmd = deaccession_sub.add_parser(verb)
        cmd.add_argument("deaccession_id", type=int)
        cmd.add_argument("--reason", default="")
        cmd.add_argument("--on")
    schedule = deaccession_sub.add_parser("schedule")
    schedule.add_argument("deaccession_id", type=int)
    schedule.add_argument("--scheduled-on", required=True)
    schedule.add_argument("--on")
    depart = deaccession_sub.add_parser("depart")
    depart.add_argument("deaccession_id", type=int)
    depart.add_argument("--on")
    return_cmd = deaccession_sub.add_parser("return")
    return_cmd.add_argument("deaccession_id", type=int)
    return_cmd.add_argument("--quarantine-tank", required=True)
    return_cmd.add_argument("--quarantine-days", type=int)
    return_cmd.add_argument("--on")

    collection_cmd = sub.add_parser("collection", help="collection reports")
    collection_sub = collection_cmd.add_subparsers(dest="action", required=True)
    report = collection_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")
    report.add_argument("--as-of")
    loans = collection_sub.add_parser("overdue-loans")
    loans.add_argument("--as-of")

    incident = sub.add_parser("incident", help="safety incidents")
    incident_sub = incident.add_subparsers(dest="action", required=True)
    create = incident_sub.add_parser("report")
    create.add_argument("--kind", required=True)
    create.add_argument("--severity", required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--description", default="")
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--specimen")
    create.add_argument("--equipment")
    create.add_argument("--on")
    create.add_argument("--time", default="")
    create.add_argument("--animals-affected", type=int, default=0)
    create.add_argument("--people-affected", type=int, default=0)
    create.add_argument("--estimated-cost")
    create.add_argument("--regulatory", action="store_true")
    create.add_argument("--follow-up-due-on")
    create.add_argument("--notes", default="")
    listing = incident_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--severity")
    listing.add_argument("--exhibit")
    listing.add_argument("--tank")
    listing.add_argument("--open", action="store_true", dest="open_only")
    listing.add_argument("--as-of")
    show = incident_sub.add_parser("show")
    show.add_argument("incident_id", type=int)
    contain = incident_sub.add_parser("contain")
    contain.add_argument("incident_id", type=int)
    contain.add_argument("--containment", required=True)
    contain.add_argument("--on")
    investigate = incident_sub.add_parser("investigate")
    investigate.add_argument("incident_id", type=int)
    investigate.add_argument("--note", default="")
    investigate.add_argument("--on")
    resolve = incident_sub.add_parser("resolve")
    resolve.add_argument("incident_id", type=int)
    resolve.add_argument("--root-cause", required=True)
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--estimated-cost")
    resolve.add_argument("--on")
    regulatory = incident_sub.add_parser("regulatory")
    regulatory.add_argument("incident_id", type=int)
    regulatory.add_argument("--on")
    close = incident_sub.add_parser("close")
    close.add_argument("incident_id", type=int)
    close.add_argument("--note", default="")
    close.add_argument("--on")
    action_add = incident_sub.add_parser("action-add")
    action_add.add_argument("incident_id", type=int)
    action_add.add_argument("--title", required=True)
    action_add.add_argument("--due-on", required=True)
    action_add.add_argument("--owner-keeper")
    action_add.add_argument("--owner-name", default="")
    actions = incident_sub.add_parser("actions")
    actions.add_argument("--incident", type=int)
    actions.add_argument("--status")
    actions.add_argument("--owner-keeper")
    actions.add_argument("--overdue-as-of")
    for verb in ("action-start", "action-done", "action-cancel"):
        cmd = incident_sub.add_parser(verb)
        cmd.add_argument("action_id", type=int)
        cmd.add_argument("--note", default="")
        cmd.add_argument("--on")
    overdue = incident_sub.add_parser("overdue")
    overdue.add_argument("--as-of")

    drill = sub.add_parser("drill", help="safety drills")
    drill_sub = drill.add_subparsers(dest="action", required=True)
    schedule = drill_sub.add_parser("schedule")
    schedule.add_argument("--kind", required=True)
    schedule.add_argument("--on", required=True)
    schedule.add_argument("--exhibit")
    schedule.add_argument("--notes", default="")
    listing = drill_sub.add_parser("list")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--exhibit")
    show = drill_sub.add_parser("show")
    show.add_argument("drill_id", type=int)
    complete = drill_sub.add_parser("complete")
    complete.add_argument("drill_id", type=int)
    complete.add_argument("--result", required=True)
    complete.add_argument("--participants", type=int, default=0)
    complete.add_argument("--duration-minutes", type=int)
    complete.add_argument("--findings", default="")
    complete.add_argument("--on")
    cancel = drill_sub.add_parser("cancel")
    cancel.add_argument("drill_id", type=int)
    cancel.add_argument("--reason", required=True)
    compliance_cmd = drill_sub.add_parser("compliance")
    compliance_cmd.add_argument("--as-of")

    hazard = sub.add_parser("hazard", help="hazard register")
    hazard_sub = hazard.add_subparsers(dest="action", required=True)
    create = hazard_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--category", required=True)
    create.add_argument("--description", required=True)
    create.add_argument("--likelihood", type=int, required=True)
    create.add_argument("--severity", type=int, required=True)
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--controls", default="")
    create.add_argument("--owner-keeper")
    create.add_argument("--on")
    create.add_argument("--review-due-on")
    create.add_argument("--notes", default="")
    listing = hazard_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--category")
    listing.add_argument("--exhibit")
    listing.add_argument("--band")
    listing.add_argument("--as-of")
    show = hazard_sub.add_parser("show")
    show.add_argument("code")
    review = hazard_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--residual-likelihood", type=int, required=True)
    review.add_argument("--residual-severity", type=int, required=True)
    review.add_argument("--controls", default="")
    review.add_argument("--on")
    review.add_argument("--review-due-on")
    close = hazard_sub.add_parser("close")
    close.add_argument("code")
    close.add_argument("--reason", required=True)
    close.add_argument("--on")

    safety_cmd = sub.add_parser("safety", help="safety reports")
    safety_sub = safety_cmd.add_subparsers(dest="action", required=True)
    report = safety_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")
    report.add_argument("--as-of")
    overdue = safety_sub.add_parser("overdue")
    overdue.add_argument("--as-of")

    water_change = sub.add_parser("water-change", help="water changes")
    wc_sub = water_change.add_subparsers(dest="action", required=True)
    schedule = wc_sub.add_parser("schedule")
    schedule.add_argument("--tank", required=True)
    schedule.add_argument("--percent", type=float, required=True)
    schedule.add_argument("--interval-days", type=int, required=True)
    schedule.add_argument("--first-due-on")
    schedule.add_argument("--source-salinity", type=float)
    schedule.add_argument("--source-temp", type=float)
    schedule.add_argument("--notes", default="")
    schedules = wc_sub.add_parser("schedules")
    schedules.add_argument("--tank")
    schedules.add_argument("--due-as-of")
    schedules.add_argument("--active", action="store_true", dest="active_only")
    wc_sub.add_parser("due").add_argument("--as-of")
    for verb in ("activate", "deactivate"):
        cmd = wc_sub.add_parser(verb)
        cmd.add_argument("schedule_id", type=int)
        cmd.add_argument("--reason", default="")
    calculate = wc_sub.add_parser("calculate")
    calculate.add_argument("--tank", required=True)
    calculate.add_argument("--percent", type=float, required=True)
    calculate.add_argument("--source-salinity", type=float)
    calculate.add_argument("--source-temp", type=float)
    calculate.add_argument("--nitrate", type=float)
    calculate.add_argument("--salinity", type=float)
    calculate.add_argument("--temperature", type=float)
    record = wc_sub.add_parser("record")
    record.add_argument("--tank", required=True)
    record.add_argument("--percent", type=float)
    record.add_argument("--volume-litres", type=float)
    record.add_argument("--kind", default="routine")
    record.add_argument("--schedule", type=int)
    record.add_argument("--on")
    record.add_argument("--source-salinity", type=float)
    record.add_argument("--source-temp", type=float)
    record.add_argument("--salinity-before", type=float)
    record.add_argument("--salinity-after", type=float)
    record.add_argument("--temperature-before", type=float)
    record.add_argument("--temperature-after", type=float)
    record.add_argument("--nitrate-before", type=float)
    record.add_argument("--reason", default="")
    record.add_argument("--no-salt-stock", action="store_true")
    record.add_argument("--notes", default="")
    history = wc_sub.add_parser("history")
    history.add_argument("--tank")
    history.add_argument("--kind")
    history.add_argument("--from", dest="date_from")
    history.add_argument("--to", dest="date_to")
    history.add_argument("--limit", type=int, default=100)

    dosing = sub.add_parser("dosing", help="chemical dosing")
    dosing_sub = dosing.add_subparsers(dest="action", required=True)
    create = dosing_sub.add_parser("product-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--parameter", required=True)
    create.add_argument("--potency", type=float, required=True)
    create.add_argument("--unit", default="ml")
    create.add_argument("--stock", type=float, default=0.0)
    create.add_argument("--reorder-level", type=float, default=0.0)
    create.add_argument("--expires-on")
    create.add_argument("--notes", default="")
    products = dosing_sub.add_parser("products")
    products.add_argument("--parameter")
    products.add_argument("--low-stock", action="store_true")
    show = dosing_sub.add_parser("product")
    show.add_argument("code")
    restock = dosing_sub.add_parser("restock")
    restock.add_argument("code")
    restock.add_argument("--amount", type=float, required=True)
    restock.add_argument("--expires-on")
    for verb in ("activate", "deactivate"):
        cmd = dosing_sub.add_parser(verb)
        cmd.add_argument("code")
        cmd.add_argument("--reason", default="")
    calculate = dosing_sub.add_parser("calculate")
    calculate.add_argument("--tank", required=True)
    calculate.add_argument("--product", required=True)
    calculate.add_argument("--current", type=float, required=True)
    calculate.add_argument("--target", type=float, required=True)
    plan = dosing_sub.add_parser("plan-create")
    plan.add_argument("--tank", required=True)
    plan.add_argument("--product", required=True)
    plan.add_argument("--target", type=float, required=True)
    plan.add_argument("--dose-amount", type=float, required=True)
    plan.add_argument("--interval-days", type=int, default=1)
    plan.add_argument("--first-due-on")
    plan.add_argument("--notes", default="")
    plans = dosing_sub.add_parser("plans")
    plans.add_argument("--tank")
    plans.add_argument("--due-as-of")
    plans.add_argument("--active", action="store_true", dest="active_only")
    dosing_sub.add_parser("due").add_argument("--as-of")
    for verb in ("plan-activate", "plan-deactivate"):
        cmd = dosing_sub.add_parser(verb)
        cmd.add_argument("plan_id", type=int)
        cmd.add_argument("--reason", default="")
    record = dosing_sub.add_parser("record")
    record.add_argument("--tank")
    record.add_argument("--product")
    record.add_argument("--amount", type=float)
    record.add_argument("--plan", type=int)
    record.add_argument("--on")
    record.add_argument("--value-before", type=float)
    record.add_argument("--measured-after", type=float)
    record.add_argument("--notes", default="")
    history = dosing_sub.add_parser("history")
    history.add_argument("--tank")
    history.add_argument("--product")
    history.add_argument("--from", dest="date_from")
    history.add_argument("--to", dest="date_to")
    history.add_argument("--limit", type=int, default=100)

    salt = sub.add_parser("salt", help="salt mix stock")
    salt_sub = salt.add_subparsers(dest="action", required=True)
    salt_sub.add_parser("show")
    restock = salt_sub.add_parser("restock")
    restock.add_argument("--kg", type=float, required=True)
    restock.add_argument("--reorder-kg", type=float)

    watercare_cmd = sub.add_parser("watercare", help="water care reports")
    watercare_sub = watercare_cmd.add_subparsers(dest="action", required=True)
    report = watercare_sub.add_parser("report")
    report.add_argument("--from", dest="date_from")
    report.add_argument("--to", dest="date_to")
    report.add_argument("--as-of")

    lighting_cmd = sub.add_parser("lighting", help="lighting and photoperiod")
    lighting_sub = lighting_cmd.add_subparsers(dest="action", required=True)
    create = lighting_sub.add_parser("fixture-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--kind", default="led")
    create.add_argument("--wattage", type=float, required=True)
    create.add_argument("--par", type=float, required=True)
    create.add_argument("--kelvin", type=int, default=10000)
    create.add_argument("--installed-on")
    create.add_argument("--lamp-life-hours", type=float)
    create.add_argument("--notes", default="")
    fixtures = lighting_sub.add_parser("fixtures")
    fixtures.add_argument("--tank")
    fixtures.add_argument("--status")
    fixtures.add_argument("--kind")
    fixtures.add_argument("--lamp-due", action="store_true")
    show = lighting_sub.add_parser("fixture")
    show.add_argument("code")
    status = lighting_sub.add_parser("fixture-status")
    status.add_argument("code")
    status.add_argument("status")
    status.add_argument("--reason", default="")
    log_hours = lighting_sub.add_parser("log-hours")
    log_hours.add_argument("code")
    log_hours.add_argument("--hours", type=float, required=True)
    log_hours.add_argument("--on")
    replace = lighting_sub.add_parser("replace-lamp")
    replace.add_argument("code")
    replace.add_argument("--on")
    replace.add_argument("--reason", default="scheduled")
    replace.add_argument("--cost", default="0")
    replace.add_argument("--notes", default="")
    replacements = lighting_sub.add_parser("replacements")
    replacements.add_argument("--fixture")
    replacements.add_argument("--limit", type=int, default=100)
    schedule = lighting_sub.add_parser("schedule-create")
    schedule.add_argument("--tank", required=True)
    schedule.add_argument("--name", required=True)
    schedule.add_argument("--lights-on", required=True)
    schedule.add_argument("--lights-off", required=True)
    schedule.add_argument("--ramp-minutes", type=int, default=30)
    schedule.add_argument("--peak-percent", type=float, default=100.0)
    schedule.add_argument("--moonlight-percent", type=float, default=0.0)
    schedule.add_argument("--seasonal", action="store_true")
    schedule.add_argument("--no-activate", action="store_true")
    schedule.add_argument("--effective-from")
    schedule.add_argument("--notes", default="")
    schedules = lighting_sub.add_parser("schedules")
    schedules.add_argument("--tank")
    schedules.add_argument("--active", action="store_true", dest="active_only")
    for verb in ("schedule-activate", "schedule-deactivate"):
        cmd = lighting_sub.add_parser(verb)
        cmd.add_argument("schedule_id", type=int)
    reading = lighting_sub.add_parser("reading")
    reading.add_argument("--tank", required=True)
    reading.add_argument("--par", type=float, required=True)
    reading.add_argument("--fixture")
    reading.add_argument("--depth-cm", type=float, default=0.0)
    reading.add_argument("--position", default="")
    reading.add_argument("--on")
    reading.add_argument("--notes", default="")
    readings = lighting_sub.add_parser("readings")
    readings.add_argument("--tank")
    readings.add_argument("--from", dest="date_from")
    readings.add_argument("--to", dest="date_to")
    readings.add_argument("--limit", type=int, default=100)
    need = lighting_sub.add_parser("species-need")
    need.add_argument("species")
    need.add_argument("--par-min", type=float, required=True)
    need.add_argument("--par-max", type=float, required=True)
    need.add_argument("--photoperiod-min", type=float, required=True)
    need.add_argument("--photoperiod-max", type=float, required=True)
    need.add_argument("--notes", default="")
    lighting_sub.add_parser("species-needs")
    audit = lighting_sub.add_parser("audit")
    audit.add_argument("tank")
    audit.add_argument("--depth-cm", type=float, default=50.0)
    audit.add_argument("--on")
    report = lighting_sub.add_parser("report")
    report.add_argument("--as-of")

    welfare_cmd = sub.add_parser("welfare", help="animal welfare")
    welfare_sub = welfare_cmd.add_subparsers(dest="action", required=True)
    observe = welfare_sub.add_parser("observe")
    observe.add_argument("specimen")
    observe.add_argument("--behavior", required=True)
    observe.add_argument("--duration-minutes", type=float, default=0.0)
    observe.add_argument("--intensity", type=int, default=3)
    observe.add_argument("--context", default="")
    observe.add_argument("--on")
    observe.add_argument("--notes", default="")
    observations = welfare_sub.add_parser("observations")
    observations.add_argument("--specimen")
    observations.add_argument("--behavior")
    observations.add_argument("--from", dest="date_from")
    observations.add_argument("--to", dest="date_to")
    observations.add_argument("--limit", type=int, default=100)
    summary = welfare_sub.add_parser("behavior-summary")
    summary.add_argument("specimen")
    summary.add_argument("--days", type=int, default=30)
    summary.add_argument("--as-of")
    item = welfare_sub.add_parser("item-create")
    item.add_argument("code")
    item.add_argument("--name", required=True)
    item.add_argument("--kind", required=True)
    item.add_argument("--tank")
    item.add_argument("--rotation-days", type=int, default=14)
    item.add_argument("--introduced-on")
    item.add_argument("--notes", default="")
    items = welfare_sub.add_parser("items")
    items.add_argument("--tank")
    items.add_argument("--status")
    items.add_argument("--rotation-due", action="store_true")
    items.add_argument("--as-of")
    rotate = welfare_sub.add_parser("item-rotate")
    rotate.add_argument("code")
    rotate.add_argument("--on")
    rotate.add_argument("--tank")
    item_status = welfare_sub.add_parser("item-status")
    item_status.add_argument("code")
    item_status.add_argument("status")
    item_status.add_argument("--reason", default="")
    session = welfare_sub.add_parser("session")
    session.add_argument("--item", required=True)
    session.add_argument("--engagement", type=int, required=True)
    session.add_argument("--specimen")
    session.add_argument("--tank")
    session.add_argument("--duration-minutes", type=float, default=0.0)
    session.add_argument("--outcome", default="engaged")
    session.add_argument("--on")
    session.add_argument("--notes", default="")
    sessions = welfare_sub.add_parser("sessions")
    sessions.add_argument("--item")
    sessions.add_argument("--specimen")
    sessions.add_argument("--limit", type=int, default=100)
    assess = welfare_sub.add_parser("assess")
    assess.add_argument("specimen")
    assess.add_argument("--nutrition", type=int, required=True)
    assess.add_argument("--environment", type=int, required=True)
    assess.add_argument("--health", type=int, required=True)
    assess.add_argument("--behavior", type=int, required=True)
    assess.add_argument("--mental-state", type=int, required=True)
    assess.add_argument("--on")
    assess.add_argument("--owner", default="")
    assess.add_argument("--notes", default="")
    assessments = welfare_sub.add_parser("assessments")
    assessments.add_argument("--specimen")
    assessments.add_argument("--grade")
    assessments.add_argument("--limit", type=int, default=100)
    overdue = welfare_sub.add_parser("overdue-assessments")
    overdue.add_argument("--as-of")
    action = welfare_sub.add_parser("action-add")
    action.add_argument("--specimen", required=True)
    action.add_argument("--title", required=True)
    action.add_argument("--due-on", required=True)
    action.add_argument("--owner", default="")
    action.add_argument("--notes", default="")
    actions = welfare_sub.add_parser("actions")
    actions.add_argument("--specimen")
    actions.add_argument("--status")
    actions.add_argument("--overdue", action="store_true", dest="overdue_only")
    actions.add_argument("--as-of")
    for verb in ("action-done", "action-cancel"):
        cmd = welfare_sub.add_parser(verb)
        cmd.add_argument("action_id", type=int)
        cmd.add_argument("--on")
        cmd.add_argument("--notes", default="")
    report = welfare_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=30)

    utility = sub.add_parser("utility", help="utilities and energy")
    utility_sub = utility.add_subparsers(dest="action", required=True)
    create = utility_sub.add_parser("meter-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--unit")
    create.add_argument("--exhibit")
    create.add_argument("--tariff-cents", type=float, default=0.0)
    create.add_argument("--emission-kg", type=float)
    create.add_argument("--dial-digits", type=int, default=0)
    create.add_argument("--installed-on")
    create.add_argument("--initial-reading", type=float)
    create.add_argument("--notes", default="")
    meters = utility_sub.add_parser("meters")
    meters.add_argument("--kind")
    meters.add_argument("--status")
    meters.add_argument("--exhibit")
    show = utility_sub.add_parser("meter")
    show.add_argument("code")
    status = utility_sub.add_parser("meter-status")
    status.add_argument("code")
    status.add_argument("status")
    status.add_argument("--reason", default="")
    tariff = utility_sub.add_parser("tariff")
    tariff.add_argument("code")
    tariff.add_argument("--tariff-cents", type=float, required=True)
    tariff.add_argument("--on")
    tariff.add_argument("--notes", default="")
    reading = utility_sub.add_parser("reading")
    reading.add_argument("meter")
    reading.add_argument("--value", type=float, required=True)
    reading.add_argument("--on")
    reading.add_argument("--estimated", action="store_true")
    reading.add_argument("--baseline", action="store_true")
    reading.add_argument("--notes", default="")
    readings = utility_sub.add_parser("readings")
    readings.add_argument("--meter")
    readings.add_argument("--from", dest="date_from")
    readings.add_argument("--to", dest="date_to")
    readings.add_argument("--limit", type=int, default=100)
    anomaly = utility_sub.add_parser("anomaly")
    anomaly.add_argument("meter")
    budget = utility_sub.add_parser("budget-set")
    budget.add_argument("--kind", required=True)
    budget.add_argument("--month", required=True)
    budget.add_argument("--budget", required=True)
    budget.add_argument("--budget-units", type=float)
    budget.add_argument("--notes", default="")
    budget_status = utility_sub.add_parser("budget-status")
    budget_status.add_argument("--month", required=True)
    consumption = utility_sub.add_parser("consumption")
    consumption.add_argument("--from", dest="date_from", required=True)
    consumption.add_argument("--to", dest="date_to", required=True)
    report = utility_sub.add_parser("report")
    report.add_argument("--month")

    air_cmd = sub.add_parser("air", help="air, ventilation and indoor climate")
    air_sub = air_cmd.add_subparsers(dest="action", required=True)
    create = air_sub.add_parser("zone-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", default="gallery")
    create.add_argument("--exhibit")
    create.add_argument("--volume-m3", type=float, default=1000.0)
    create.add_argument("--temp-min-c", type=float, default=20.0)
    create.add_argument("--temp-max-c", type=float, default=26.0)
    create.add_argument("--rh-min", type=float, default=40.0)
    create.add_argument("--rh-max", type=float, default=65.0)
    create.add_argument("--co2-max", type=float, default=1000.0)
    create.add_argument("--ammonia-max", type=float, default=25.0)
    create.add_argument("--ach-target", type=float, default=6.0)
    create.add_argument("--notes", default="")
    zones = air_sub.add_parser("zones")
    zones.add_argument("--kind")
    zones.add_argument("--status")
    show = air_sub.add_parser("zone")
    show.add_argument("code")
    status = air_sub.add_parser("zone-status")
    status.add_argument("code")
    status.add_argument("status")
    status.add_argument("--reason", default="")
    create = air_sub.add_parser("unit-create")
    create.add_argument("code")
    create.add_argument("--zone", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--kind", default="ahu")
    create.add_argument("--airflow-m3h", type=float, default=0.0)
    create.add_argument("--capacity-kw", type=float, default=0.0)
    create.add_argument("--filter-grade", default="G4")
    create.add_argument("--filter-interval-days", type=int, default=90)
    create.add_argument("--installed-on")
    create.add_argument("--notes", default="")
    units = air_sub.add_parser("units")
    units.add_argument("--zone")
    units.add_argument("--status")
    status = air_sub.add_parser("unit-status")
    status.add_argument("code")
    status.add_argument("status")
    status.add_argument("--reason", default="")
    reading = air_sub.add_parser("reading")
    reading.add_argument("zone")
    reading.add_argument("--temperature", type=float)
    reading.add_argument("--rh", type=float)
    reading.add_argument("--co2", type=float)
    reading.add_argument("--ammonia", type=float)
    reading.add_argument("--on")
    reading.add_argument("--notes", default="")
    readings = air_sub.add_parser("readings")
    readings.add_argument("--zone")
    readings.add_argument("--from", dest="date_from")
    readings.add_argument("--to", dest="date_to")
    readings.add_argument("--limit", type=int, default=100)
    alerts = air_sub.add_parser("alerts")
    alerts.add_argument("--zone")
    alerts.add_argument("--status")
    ack = air_sub.add_parser("alert-ack")
    ack.add_argument("alert_id", type=int)
    resolve = air_sub.add_parser("alert-resolve")
    resolve.add_argument("alert_id", type=int)
    resolve.add_argument("--resolution", required=True)
    audit = air_sub.add_parser("audit")
    audit.add_argument("zone")
    audit.add_argument("--as-of")
    due = air_sub.add_parser("filters-due")
    due.add_argument("--as-of")
    due.add_argument("--within-days", type=int, default=14)
    change = air_sub.add_parser("filter-change")
    change.add_argument("code")
    change.add_argument("--on")
    change.add_argument("--cost")
    change.add_argument("--notes", default="")
    report = air_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=30)

    effluent_cmd = sub.add_parser(
        "effluent", help="effluent, discharge permits and waste"
    )
    effluent_sub = effluent_cmd.add_subparsers(dest="action", required=True)
    create = effluent_sub.add_parser("point-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--kind", default="sewer")
    create.add_argument("--permit-ref", default="")
    create.add_argument("--max-daily-litres", type=float, default=0.0)
    create.add_argument("--ph-min", type=float, default=6.0)
    create.add_argument("--ph-max", type=float, default=9.0)
    create.add_argument("--bod-max", type=float)
    create.add_argument("--tss-max", type=float)
    create.add_argument("--ammonia-max", type=float)
    create.add_argument("--chlorine-max", type=float)
    create.add_argument("--temp-max", type=float)
    create.add_argument("--notes", default="")
    points = effluent_sub.add_parser("points")
    points.add_argument("--kind")
    points.add_argument("--status")
    show = effluent_sub.add_parser("point")
    show.add_argument("code")
    status = effluent_sub.add_parser("point-status")
    status.add_argument("code")
    status.add_argument("status")
    status.add_argument("--reason", default="")
    test = effluent_sub.add_parser("test")
    test.add_argument("point")
    test.add_argument("--ph", type=float)
    test.add_argument("--bod", type=float)
    test.add_argument("--tss", type=float)
    test.add_argument("--ammonia", type=float)
    test.add_argument("--chlorine", type=float)
    test.add_argument("--temperature", type=float)
    test.add_argument("--on")
    test.add_argument("--notes", default="")
    tests = effluent_sub.add_parser("tests")
    tests.add_argument("--point")
    tests.add_argument("--limit", type=int, default=100)
    exceedances = effluent_sub.add_parser("exceedances")
    exceedances.add_argument("--point")
    exceedances.add_argument("--status")
    ack = effluent_sub.add_parser("exceedance-ack")
    ack.add_argument("exceedance_id", type=int)
    resolve = effluent_sub.add_parser("exceedance-resolve")
    resolve.add_argument("exceedance_id", type=int)
    resolve.add_argument("--resolution", required=True)
    discharge = effluent_sub.add_parser("discharge")
    discharge.add_argument("point")
    discharge.add_argument("--volume-litres", type=float, required=True)
    discharge.add_argument("--kind", default="water-change")
    discharge.add_argument("--tank")
    discharge.add_argument("--on")
    discharge.add_argument("--notes", default="")
    compliance = effluent_sub.add_parser("compliance")
    compliance.add_argument("point")
    compliance.add_argument("--from", dest="date_from")
    compliance.add_argument("--to", dest="date_to")
    create = effluent_sub.add_parser("batch-create")
    create.add_argument("code")
    create.add_argument("--kind", required=True)
    create.add_argument("--weight-kg", type=float, required=True)
    create.add_argument("--exhibit")
    create.add_argument("--generated-on")
    create.add_argument("--contractor", default="")
    create.add_argument("--manifest-ref", default="")
    create.add_argument("--notes", default="")
    batches = effluent_sub.add_parser("batches")
    batches.add_argument("--kind")
    batches.add_argument("--status")
    advance = effluent_sub.add_parser("batch-advance")
    advance.add_argument("code")
    advance.add_argument("--on")
    advance.add_argument("--contractor")
    advance.add_argument("--manifest-ref")
    advance.add_argument("--cost")
    stored = effluent_sub.add_parser("stored-too-long")
    stored.add_argument("--as-of")
    stored.add_argument("--max-days", type=int, default=30)
    report = effluent_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=30)

    research_cmd = sub.add_parser("research", help="research and conservation projects")
    research_sub = research_cmd.add_subparsers(dest="action", required=True)
    create = research_sub.add_parser("project-create")
    create.add_argument("code")
    create.add_argument("--title", required=True)
    create.add_argument("--kind", default="conservation")
    create.add_argument("--lead", default="")
    create.add_argument("--institution")
    create.add_argument("--no-animals", action="store_true")
    create.add_argument("--budget")
    create.add_argument("--starts-on")
    create.add_argument("--ends-on")
    create.add_argument("--notes", default="")
    projects = research_sub.add_parser("projects")
    projects.add_argument("--status")
    projects.add_argument("--kind")
    show = research_sub.add_parser("project")
    show.add_argument("code")
    status = research_sub.add_parser("project-status")
    status.add_argument("code")
    status.add_argument("status")
    status.add_argument("--reason", default="")
    status.add_argument("--on")
    approval = research_sub.add_parser("approval")
    approval.add_argument("project")
    approval.add_argument("--body", required=True)
    approval.add_argument("--reference", required=True)
    approval.add_argument("--scope", default="non-invasive")
    approval.add_argument("--covers-threatened", action="store_true")
    approval.add_argument("--approved-on")
    approval.add_argument("--expires-on")
    approval.add_argument("--notes", default="")
    approvals = research_sub.add_parser("approvals")
    approvals.add_argument("project")
    expiring = research_sub.add_parser("expiring-approvals")
    expiring.add_argument("--as-of")
    expiring.add_argument("--within-days", type=int, default=60)
    sample = research_sub.add_parser("sample")
    sample.add_argument("project")
    sample.add_argument("--kind", required=True)
    sample.add_argument("--specimen")
    sample.add_argument("--quantity", type=float, default=1.0)
    sample.add_argument("--unit", default="sample")
    sample.add_argument("--supervisor", default="")
    sample.add_argument("--on")
    sample.add_argument("--notes", default="")
    samples = research_sub.add_parser("samples")
    samples.add_argument("--project")
    samples.add_argument("--kind")
    samples.add_argument("--limit", type=int, default=100)
    milestone = research_sub.add_parser("milestone-add")
    milestone.add_argument("project")
    milestone.add_argument("--title", required=True)
    milestone.add_argument("--due-on", required=True)
    milestone.add_argument("--notes", default="")
    milestone_status = research_sub.add_parser("milestone-status")
    milestone_status.add_argument("milestone_id", type=int)
    milestone_status.add_argument("status")
    milestone_status.add_argument("--on")
    milestones = research_sub.add_parser("milestones")
    milestones.add_argument("--project")
    milestones.add_argument("--overdue-as-of")
    expense = research_sub.add_parser("expense")
    expense.add_argument("project")
    expense.add_argument("--amount", required=True)
    expense.add_argument("--category", required=True)
    expense.add_argument("--on")
    expense.add_argument("--notes", default="")
    output = research_sub.add_parser("output")
    output.add_argument("project")
    output.add_argument("--kind", required=True)
    output.add_argument("--title", required=True)
    output.add_argument("--reference", default="")
    output.add_argument("--on")
    output.add_argument("--notes", default="")
    outputs = research_sub.add_parser("outputs")
    outputs.add_argument("--project")
    report = research_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    genetics_cmd = sub.add_parser(
        "genetics", help="studbook, kinship and population management"
    )
    genetics_sub = genetics_cmd.add_subparsers(dest="action", required=True)
    parents = genetics_sub.add_parser("parents")
    parents.add_argument("specimen")
    parents.add_argument("--sire")
    parents.add_argument("--dam")
    parents.add_argument("--certainty", default="confirmed")
    parents.add_argument("--notes", default="")
    pedigree = genetics_sub.add_parser("pedigree")
    pedigree.add_argument("specimen")
    ancestors = genetics_sub.add_parser("ancestors")
    ancestors.add_argument("specimen")
    ancestors.add_argument("--generations", type=int, default=3)
    descendants = genetics_sub.add_parser("descendants")
    descendants.add_argument("specimen")
    kinship = genetics_sub.add_parser("kinship")
    kinship.add_argument("specimen_a")
    kinship.add_argument("specimen_b")
    plan_set = genetics_sub.add_parser("plan-set")
    plan_set.add_argument("species")
    plan_set.add_argument("--target-males", type=int, default=0)
    plan_set.add_argument("--target-females", type=int, default=0)
    plan_set.add_argument("--max-inbreeding", type=float, default=0.125)
    plan_set.add_argument("--min-gene-diversity", type=float, default=0.9)
    plan_set.add_argument("--notes", default="")
    plan = genetics_sub.add_parser("plan")
    plan.add_argument("species")
    assess = genetics_sub.add_parser("assess")
    assess.add_argument("male")
    assess.add_argument("female")
    pairing_create = genetics_sub.add_parser("pairing-create")
    pairing_create.add_argument("code")
    pairing_create.add_argument("--male", required=True)
    pairing_create.add_argument("--female", required=True)
    pairing_create.add_argument("--override-reason", default="")
    pairing_create.add_argument("--notes", default="")
    pairings = genetics_sub.add_parser("pairings")
    pairings.add_argument("--status")
    pairings.add_argument("--species")
    pairing_status = genetics_sub.add_parser("pairing-status")
    pairing_status.add_argument("code")
    pairing_status.add_argument("status")
    pairing_status.add_argument("--reason", default="")
    population = genetics_sub.add_parser("population")
    population.add_argument("species")
    report = genetics_sub.add_parser("report")

    culture_cmd = sub.add_parser("culture", help="live-food cultures and harvests")
    culture_sub = culture_cmd.add_subparsers(dest="action", required=True)
    vessel_create = culture_sub.add_parser("vessel-create")
    vessel_create.add_argument("code")
    vessel_create.add_argument("--name", required=True)
    vessel_create.add_argument("--kind", default="cone")
    vessel_create.add_argument("--volume-litres", type=float, required=True)
    vessel_create.add_argument("--location", default="")
    vessel_create.add_argument("--notes", default="")
    vessels = culture_sub.add_parser("vessels")
    vessels.add_argument("--status")
    vessel_status = culture_sub.add_parser("vessel-status")
    vessel_status.add_argument("code")
    vessel_status.add_argument("status")
    batch_start = culture_sub.add_parser("batch-start")
    batch_start.add_argument("code")
    batch_start.add_argument("--vessel", required=True)
    batch_start.add_argument("--organism", required=True)
    batch_start.add_argument("--strain", default="")
    batch_start.add_argument("--started-on")
    batch_start.add_argument("--inoculum-density", type=float, default=0.0)
    batch_start.add_argument("--target-density", type=float, required=True)
    batch_start.add_argument("--volume-litres", type=float)
    batch_start.add_argument("--feed")
    batch_start.add_argument("--notes", default="")
    batches = culture_sub.add_parser("batches")
    batches.add_argument("--status")
    batches.add_argument("--organism")
    batches.add_argument("--vessel")
    batch = culture_sub.add_parser("batch")
    batch.add_argument("code")
    batch_end = culture_sub.add_parser("batch-end")
    batch_end.add_argument("code")
    batch_end.add_argument("--reason", required=True)
    batch_end.add_argument("--on")
    count = culture_sub.add_parser("count")
    count.add_argument("batch")
    count.add_argument("--density", type=float, required=True)
    count.add_argument("--on")
    count.add_argument("--method", default="haemocytometer")
    count.add_argument("--notes", default="")
    counts = culture_sub.add_parser("counts")
    counts.add_argument("batch")
    forecast = culture_sub.add_parser("forecast")
    forecast.add_argument("batch")
    culture_input = culture_sub.add_parser("input")
    culture_input.add_argument("batch")
    culture_input.add_argument("--kind", required=True)
    culture_input.add_argument("--amount", type=float, required=True)
    culture_input.add_argument("--unit", default="ml")
    culture_input.add_argument("--on")
    culture_input.add_argument("--notes", default="")
    inputs = culture_sub.add_parser("inputs")
    inputs.add_argument("batch")
    harvest = culture_sub.add_parser("harvest")
    harvest.add_argument("batch")
    harvest.add_argument("--volume-litres", type=float, required=True)
    harvest.add_argument("--on")
    harvest.add_argument("--tank")
    harvest.add_argument("--credit-grams", type=float, default=0.0)
    harvest.add_argument("--reserve-fraction", type=float, default=0.2)
    harvest.add_argument("--notes", default="")
    harvests = culture_sub.add_parser("harvests")
    harvests.add_argument("--batch")
    harvests.add_argument("--limit", type=int, default=100)
    demand = culture_sub.add_parser("demand")
    demand.add_argument("--as-of")
    report = culture_sub.add_parser("report")
    report.add_argument("--as-of")

    biosecurity_cmd = sub.add_parser(
        "biosecurity", help="pests, pathogens, outbreaks and fallow"
    )
    bio_sub = biosecurity_cmd.add_subparsers(dest="action", required=True)
    threat_create = bio_sub.add_parser("threat-create")
    threat_create.add_argument("code")
    threat_create.add_argument("--name", required=True)
    threat_create.add_argument("--kind", required=True)
    threat_create.add_argument("--host-scope", default="all")
    threat_create.add_argument("--severity", default="moderate")
    threat_create.add_argument("--fallow-days", type=int, default=30)
    threat_create.add_argument("--treatment-notes", default="")
    threat_create.add_argument("--notes", default="")
    threats = bio_sub.add_parser("threats")
    threats.add_argument("--kind")
    outbreak = bio_sub.add_parser("outbreak")
    outbreak.add_argument("code")
    outbreak.add_argument("--threat", required=True)
    outbreak.add_argument("--tank", required=True)
    outbreak.add_argument("--detected-on")
    outbreak.add_argument("--source", default="")
    outbreak.add_argument("--severity")
    outbreak.add_argument("--notes", default="")
    outbreaks = bio_sub.add_parser("outbreaks")
    outbreaks.add_argument("--status")
    outbreaks.add_argument("--tank")
    outbreaks.add_argument("--threat")
    outbreak_show = bio_sub.add_parser("outbreak-show")
    outbreak_show.add_argument("code")
    outbreak_status = bio_sub.add_parser("outbreak-status")
    outbreak_status.add_argument("code")
    outbreak_status.add_argument("status")
    outbreak_status.add_argument("--on")
    outbreak_status.add_argument("--reason", default="")
    observe = bio_sub.add_parser("observe")
    observe.add_argument("outbreak")
    observe.add_argument("--result", required=True)
    observe.add_argument("--on")
    observe.add_argument("--affected", type=int, default=0)
    observe.add_argument("--specimen")
    observe.add_argument("--notes", default="")
    observations = bio_sub.add_parser("observations")
    observations.add_argument("outbreak")
    treat = bio_sub.add_parser("treat")
    treat.add_argument("outbreak")
    treat.add_argument("--kind", required=True)
    treat.add_argument("--product", default="")
    treat.add_argument("--dose", default="")
    treat.add_argument("--on")
    treat.add_argument("--withdrawal-days", type=int, default=0)
    treat.add_argument("--notes", default="")
    treatments = bio_sub.add_parser("treatments")
    treatments.add_argument("outbreak")
    check_tank = bio_sub.add_parser("check-tank")
    check_tank.add_argument("tank")
    fallow_start = bio_sub.add_parser("fallow-start")
    fallow_start.add_argument("code")
    fallow_start.add_argument("--tank", required=True)
    fallow_start.add_argument("--threat", required=True)
    fallow_start.add_argument("--started-on")
    fallow_start.add_argument("--required-days", type=int)
    fallow_start.add_argument("--notes", default="")
    fallows = bio_sub.add_parser("fallows")
    fallows.add_argument("--status")
    fallows.add_argument("--tank")
    fallow_complete = bio_sub.add_parser("fallow-complete")
    fallow_complete.add_argument("code")
    fallow_complete.add_argument("--on")
    fallow_complete.add_argument("--abandon", action="store_true")
    fallow_complete.add_argument("--reason", default="")
    report = bio_sub.add_parser("report")
    report.add_argument("--as-of")

    transport_cmd = sub.add_parser(
        "transport", help="animal transport shipments and containers"
    )
    tr_sub = transport_cmd.add_subparsers(dest="action", required=True)
    container_create = tr_sub.add_parser("container-create")
    container_create.add_argument("code")
    container_create.add_argument("--name", required=True)
    container_create.add_argument("--kind", default="box")
    container_create.add_argument("--volume-litres", type=float, required=True)
    container_create.add_argument("--max-animals", type=int, default=1)
    container_create.add_argument("--oxygen-system", default="air")
    container_create.add_argument("--insulated", action="store_true")
    container_create.add_argument("--notes", default="")
    containers = tr_sub.add_parser("containers")
    containers.add_argument("--status")
    container_status = tr_sub.add_parser("container-status")
    container_status.add_argument("code")
    container_status.add_argument("status")
    container_status.add_argument("--reason", default="")
    plan = tr_sub.add_parser("plan")
    plan.add_argument("code")
    plan.add_argument("--direction", required=True)
    plan.add_argument("--purpose", required=True)
    plan.add_argument("--institution", required=True)
    plan.add_argument("--departs-on", required=True)
    plan.add_argument("--expected-arrival-on", required=True)
    plan.add_argument("--permit")
    plan.add_argument("--deaccession")
    plan.add_argument("--destination-tank")
    plan.add_argument("--carrier", default="")
    plan.add_argument("--transport-cost")
    plan.add_argument("--notes", default="")
    shipments = tr_sub.add_parser("shipments")
    shipments.add_argument("--status")
    shipments.add_argument("--direction")
    shipments.add_argument("--institution")
    shipments.add_argument("--as-of")
    shipment_show = tr_sub.add_parser("show")
    shipment_show.add_argument("code")
    shipment_show.add_argument("--as-of")
    add = tr_sub.add_parser("add")
    add.add_argument("shipment")
    add.add_argument("specimen")
    remove = tr_sub.add_parser("remove")
    remove.add_argument("shipment")
    remove.add_argument("specimen")
    pack = tr_sub.add_parser("pack")
    pack.add_argument("shipment")
    pack.add_argument("specimen")
    pack.add_argument("--container", required=True)
    pack.add_argument("--temperature", type=float, required=True)
    pack.add_argument("--ph", type=float, required=True)
    pack.add_argument("--salinity", type=float, required=True)
    pack.add_argument("--ammonia", type=float, default=0.0)
    pack.add_argument("--oxygen", type=float, default=7.0)
    pack.add_argument("--on")
    packed = tr_sub.add_parser("packed")
    packed.add_argument("shipment")
    depart = tr_sub.add_parser("depart")
    depart.add_argument("shipment")
    depart.add_argument("--on")
    checkpoint = tr_sub.add_parser("checkpoint")
    checkpoint.add_argument("shipment")
    checkpoint.add_argument("--location", required=True)
    checkpoint.add_argument("--temperature", type=float, required=True)
    checkpoint.add_argument("--oxygen-failed", action="store_true")
    checkpoint.add_argument("--on")
    checkpoint.add_argument("--notes", default="")
    checkpoints = tr_sub.add_parser("checkpoints")
    checkpoints.add_argument("shipment")
    arrive = tr_sub.add_parser("arrive")
    arrive.add_argument("shipment")
    arrive.add_argument("--on")
    condition = tr_sub.add_parser("condition")
    condition.add_argument("shipment")
    condition.add_argument("specimen")
    condition.add_argument("--condition", required=True)
    condition.add_argument("--notes", default="")
    acclimate = tr_sub.add_parser("acclimate")
    acclimate.add_argument("shipment")
    acclimate.add_argument("specimen")
    acclimate.add_argument("--bag-temperature", type=float, required=True)
    acclimate.add_argument("--tank-temperature", type=float, required=True)
    acclimate.add_argument("--bag-salinity", type=float, required=True)
    acclimate.add_argument("--tank-salinity", type=float, required=True)
    acclimate.add_argument("--minutes", type=int, default=0)
    acclimate.add_argument("--on")
    acclimate.add_argument("--notes", default="")
    acclimation = tr_sub.add_parser("acclimation")
    acclimation.add_argument("shipment")
    complete = tr_sub.add_parser("complete")
    complete.add_argument("shipment")
    complete.add_argument("--on")
    complete.add_argument("--quarantine-days", type=int)
    cancel = tr_sub.add_parser("cancel")
    cancel.add_argument("shipment")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    report = tr_sub.add_parser("report")
    report.add_argument("--as-of")

    timed_cmd = sub.add_parser(
        "timed-entry", help="timed-entry slots, reservations and waitlists"
    )
    te_sub = timed_cmd.add_subparsers(dest="action", required=True)
    slot_create = te_sub.add_parser("slot-create")
    slot_create.add_argument("code")
    slot_create.add_argument("--date", required=True)
    slot_create.add_argument("--start-time", required=True)
    slot_create.add_argument("--end-time", required=True)
    slot_create.add_argument("--capacity", type=int, required=True)
    slot_create.add_argument("--exhibit")
    slot_create.add_argument("--member-reserve-percent", type=int, default=0)
    slot_create.add_argument("--notes", default="")
    slot_generate = te_sub.add_parser("slot-generate")
    slot_generate.add_argument("code_prefix")
    slot_generate.add_argument("--date", required=True)
    slot_generate.add_argument("--first-start", required=True)
    slot_generate.add_argument("--last-start", required=True)
    slot_generate.add_argument("--interval-minutes", type=int, default=60)
    slot_generate.add_argument("--duration-minutes", type=int, default=60)
    slot_generate.add_argument("--capacity", type=int, required=True)
    slot_generate.add_argument("--exhibit")
    slot_generate.add_argument("--member-reserve-percent", type=int, default=0)
    slots = te_sub.add_parser("slots")
    slots.add_argument("--date")
    slots.add_argument("--exhibit")
    slots.add_argument("--status")
    slot_show = te_sub.add_parser("slot-show")
    slot_show.add_argument("code")
    slot_status = te_sub.add_parser("slot-status")
    slot_status.add_argument("code")
    slot_status.add_argument("status")
    slot_status.add_argument("--reason", default="")
    reserve = te_sub.add_parser("reserve")
    reserve.add_argument("code")
    reserve.add_argument("--slot", required=True)
    reserve.add_argument("--kind", required=True)
    reserve.add_argument("--party-size", type=int, default=1)
    reserve.add_argument("--sale", type=int)
    reserve.add_argument("--member")
    reserve.add_argument("--group")
    reserve.add_argument("--contact-name", default="")
    reserve.add_argument("--reason", default="")
    reserve.add_argument("--waitlist", action="store_true")
    reserve.add_argument("--reserved-on")
    reserve.add_argument("--notes", default="")
    reservations = te_sub.add_parser("reservations")
    reservations.add_argument("--slot")
    reservations.add_argument("--date")
    reservations.add_argument("--status")
    reservations.add_argument("--kind")
    reservation_show = te_sub.add_parser("reservation-show")
    reservation_show.add_argument("code")
    reservation_cancel = te_sub.add_parser("cancel")
    reservation_cancel.add_argument("code")
    reservation_cancel.add_argument("--reason", default="")
    reservation_cancel.add_argument("--on")
    check_in = te_sub.add_parser("check-in")
    check_in.add_argument("code")
    check_in.add_argument("--on")
    check_in.add_argument("--at-time")
    check_in.add_argument("--party-size", type=int)
    no_shows = te_sub.add_parser("no-shows")
    no_shows.add_argument("--as-of")
    no_shows.add_argument("--at-time")
    report = te_sub.add_parser("report")
    report.add_argument("--from-date")
    report.add_argument("--to-date")

    emergency_cmd = sub.add_parser(
        "emergency", help="life-support emergency playbooks and response"
    )
    em_sub = emergency_cmd.add_subparsers(dest="action", required=True)
    playbook_create = em_sub.add_parser("playbook-create")
    playbook_create.add_argument("code")
    playbook_create.add_argument("--name", required=True)
    playbook_create.add_argument("--trigger", required=True)
    playbook_create.add_argument("--severity", default="high")
    playbook_create.add_argument("--response-target-minutes", type=int, default=60)
    playbook_create.add_argument("--review-interval-days", type=int, default=180)
    playbook_create.add_argument("--tank")
    playbook_create.add_argument("--exhibit")
    playbook_create.add_argument("--last-reviewed-on")
    playbook_create.add_argument("--notes", default="")
    playbooks = em_sub.add_parser("playbooks")
    playbooks.add_argument("--trigger")
    playbooks.add_argument("--status")
    playbooks.add_argument("--review-due", action="store_true")
    playbooks.add_argument("--as-of")
    playbook_show = em_sub.add_parser("playbook-show")
    playbook_show.add_argument("code")
    playbook_show.add_argument("--as-of")
    step_add = em_sub.add_parser("step-add")
    step_add.add_argument("playbook")
    step_add.add_argument("--seq", type=int, required=True)
    step_add.add_argument("--title", required=True)
    step_add.add_argument("--role", default="keeper")
    step_add.add_argument("--due-minutes", type=int, default=30)
    step_add.add_argument("--critical", action="store_true")
    step_add.add_argument("--notes", default="")
    playbook_review = em_sub.add_parser("playbook-review")
    playbook_review.add_argument("code")
    playbook_review.add_argument("--on")
    playbook_review.add_argument("--notes", default="")
    playbook_retire = em_sub.add_parser("playbook-retire")
    playbook_retire.add_argument("code")
    playbook_retire.add_argument("--reason", default="")
    match = em_sub.add_parser("match")
    match.add_argument("--trigger", required=True)
    match.add_argument("--tank")
    declare = em_sub.add_parser("declare")
    declare.add_argument("code")
    declare.add_argument("--trigger", required=True)
    declare.add_argument("--tank")
    declare.add_argument("--equipment")
    declare.add_argument("--playbook")
    declare.add_argument("--incident", type=int)
    declare.add_argument("--severity")
    declare.add_argument("--on")
    declare.add_argument("--at-time")
    declare.add_argument("--summary", default="")
    declare.add_argument("--keep-equipment-running", action="store_true")
    events = em_sub.add_parser("events")
    events.add_argument("--status")
    events.add_argument("--tank")
    events.add_argument("--trigger")
    event_show = em_sub.add_parser("show")
    event_show.add_argument("code")
    respond = em_sub.add_parser("respond")
    respond.add_argument("code")
    respond.add_argument("--notes", default="")
    escalate = em_sub.add_parser("escalate")
    escalate.add_argument("code")
    escalate.add_argument("--reason", required=True)
    step_done = em_sub.add_parser("step-done")
    step_done.add_argument("event")
    step_done.add_argument("step_id", type=int)
    step_done.add_argument("--skip", action="store_true")
    step_done.add_argument("--reason", default="")
    step_done.add_argument("--on")
    step_done.add_argument("--at-time")
    step_done.add_argument("--notes", default="")
    steps = em_sub.add_parser("steps")
    steps.add_argument("event")
    overdue = em_sub.add_parser("overdue-steps")
    overdue.add_argument("--as-of")
    overdue.add_argument("--at-time")
    stabilise = em_sub.add_parser("stabilise")
    stabilise.add_argument("code")
    stabilise.add_argument("--on")
    stabilise.add_argument("--at-time")
    stabilise.add_argument("--notes", default="")
    recover = em_sub.add_parser("recover")
    recover.add_argument("code")
    recover.add_argument("--on")
    recover.add_argument("--at-time")
    recover.add_argument("--restore-equipment", action="store_true")
    recover.add_argument("--override-reason", default="")
    recover.add_argument("--notes", default="")
    impact = em_sub.add_parser("impact")
    impact.add_argument("event")
    impact.add_argument("specimen")
    impact.add_argument("--outcome", required=True)
    impact.add_argument("--destination-tank")
    impact.add_argument("--on")
    impact.add_argument("--notes", default="")
    impacts = em_sub.add_parser("impacts")
    impacts.add_argument("event")
    action_add = em_sub.add_parser("action-add")
    action_add.add_argument("event")
    action_add.add_argument("--title", required=True)
    action_add.add_argument("--due-on", required=True)
    action_add.add_argument("--owner-keeper")
    action_add.add_argument("--owner-name", default="")
    action_add.add_argument("--notes", default="")
    actions = em_sub.add_parser("actions")
    actions.add_argument("--event")
    actions.add_argument("--status")
    actions.add_argument("--overdue-as-of")
    action_status = em_sub.add_parser("action-status")
    action_status.add_argument("action_id", type=int)
    action_status.add_argument("status")
    action_status.add_argument("--on")
    action_status.add_argument("--notes", default="")
    close = em_sub.add_parser("close")
    close.add_argument("code")
    close.add_argument("--review-summary", required=True)
    close.add_argument("--on")
    report = em_sub.add_parser("report")
    report.add_argument("--as-of")

    renovation_cmd = sub.add_parser(
        "renovation", help="habitat renovation and decant projects"
    )
    ren_sub = renovation_cmd.add_subparsers(dest="action", required=True)
    create = ren_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--title", required=True)
    create.add_argument("--kind", default="refurbishment")
    create.add_argument("--budget")
    create.add_argument("--planned-start-on")
    create.add_argument("--planned-end-on")
    create.add_argument("--notes", default="")
    listing = ren_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--tank")
    listing.add_argument("--live", action="store_true")
    listing.add_argument("--as-of")
    show = ren_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    phase_add = ren_sub.add_parser("phase-add")
    phase_add.add_argument("project")
    phase_add.add_argument("--seq", type=int, required=True)
    phase_add.add_argument("--title", required=True)
    phase_add.add_argument("--kind", default="works")
    phase_add.add_argument("--depends-on-seq", type=int)
    phase_add.add_argument("--owner-keeper")
    phase_add.add_argument("--budget")
    phase_add.add_argument("--planned-start-on")
    phase_add.add_argument("--planned-due-on")
    phase_add.add_argument("--notes", default="")
    phases = ren_sub.add_parser("phases")
    phases.add_argument("project")
    phase_start = ren_sub.add_parser("phase-start")
    phase_start.add_argument("phase_id", type=int)
    phase_start.add_argument("--on")
    phase_done = ren_sub.add_parser("phase-done")
    phase_done.add_argument("phase_id", type=int)
    phase_done.add_argument("--on")
    phase_done.add_argument("--notes", default="")
    phase_skip = ren_sub.add_parser("phase-skip")
    phase_skip.add_argument("phase_id", type=int)
    phase_skip.add_argument("--reason", required=True)
    phase_skip.add_argument("--on")
    overdue = ren_sub.add_parser("overdue-phases")
    overdue.add_argument("--as-of")
    decant_plan = ren_sub.add_parser("decant-plan")
    decant_plan.add_argument("project")
    decant_plan.add_argument("specimen")
    decant_plan.add_argument("--holding-tank", required=True)
    decant_plan.add_argument("--planned-on")
    decant_plan.add_argument("--notes", default="")
    decants = ren_sub.add_parser("decants")
    decants.add_argument("project")
    decants.add_argument("--status")
    coverage = ren_sub.add_parser("decant-coverage")
    coverage.add_argument("project")
    decant_move = ren_sub.add_parser("decant-move")
    decant_move.add_argument("move_id", type=int)
    decant_move.add_argument("--on")
    decant_move.add_argument("--holding-tank")
    decant_return = ren_sub.add_parser("decant-return")
    decant_return.add_argument("move_id", type=int)
    decant_return.add_argument("--on")
    decant_waive = ren_sub.add_parser("decant-waive")
    decant_waive.add_argument("move_id", type=int)
    decant_waive.add_argument("--reason", required=True)
    decant_cancel = ren_sub.add_parser("decant-cancel")
    decant_cancel.add_argument("move_id", type=int)
    decant_cancel.add_argument("--reason", default="")
    cost = ren_sub.add_parser("cost")
    cost.add_argument("project")
    cost.add_argument("--kind", required=True)
    cost.add_argument("--description", required=True)
    cost.add_argument("--amount", required=True)
    cost.add_argument("--category", default="other")
    cost.add_argument("--phase", type=int)
    cost.add_argument("--commitment", type=int)
    cost.add_argument("--on")
    cost.add_argument("--supplier", default="")
    cost.add_argument("--reference", default="")
    cost.add_argument("--override-reason", default="")
    cost.add_argument("--notes", default="")
    costs = ren_sub.add_parser("costs")
    costs.add_argument("project")
    costs.add_argument("--kind")
    for name in (
        "start-decanting",
        "start-works",
        "start-recommissioning",
        "start-restocking",
    ):
        stage = ren_sub.add_parser(name)
        stage.add_argument("code")
        stage.add_argument("--on")
    check = ren_sub.add_parser("recommissioning-check")
    check.add_argument("code")
    check.add_argument("--on")
    check.add_argument("--notes", default="")
    checks = ren_sub.add_parser("checks")
    checks.add_argument("code")
    complete = ren_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--on")
    complete.add_argument("--waiver-reason", default="")
    cancel = ren_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    report = ren_sub.add_parser("report")
    report.add_argument("--as-of")

    volunteer_cmd = sub.add_parser(
        "volunteer", help="volunteer checks, rostering and recognition"
    )
    vol_sub = volunteer_cmd.add_subparsers(dest="action", required=True)
    create = vol_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--role", default="guide")
    create.add_argument("--email", default="")
    create.add_argument("--phone", default="")
    create.add_argument("--joined-on")
    create.add_argument("--max-weekly-hours", type=float, default=20.0)
    create.add_argument("--emergency-contact", default="")
    create.add_argument("--notes", default="")
    listing = vol_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--role")
    listing.add_argument("--eligible", action="store_true")
    listing.add_argument("--as-of")
    show = vol_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    status = vol_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--reason", default="")
    status.add_argument("--on")
    check = vol_sub.add_parser("check-record")
    check.add_argument("volunteer")
    check.add_argument("--kind", required=True)
    check.add_argument("--outcome", default="passed")
    check.add_argument("--completed-on")
    check.add_argument("--expires-on")
    check.add_argument("--reference", default="")
    check.add_argument("--notes", default="")
    checks = vol_sub.add_parser("checks")
    checks.add_argument("volunteer")
    expiring = vol_sub.add_parser("expiring-checks")
    expiring.add_argument("--within-days", type=int, default=30)
    expiring.add_argument("--as-of")
    need_create = vol_sub.add_parser("need-create")
    need_create.add_argument("code")
    need_create.add_argument("--role", required=True)
    need_create.add_argument("--supervisor", required=True)
    need_create.add_argument("--date", required=True)
    need_create.add_argument("--start-time", required=True)
    need_create.add_argument("--end-time", required=True)
    need_create.add_argument("--exhibit")
    need_create.add_argument("--event")
    need_create.add_argument("--slots", type=int, default=1)
    need_create.add_argument("--notes", default="")
    needs = vol_sub.add_parser("needs")
    needs.add_argument("--on")
    needs.add_argument("--status")
    needs.add_argument("--unfilled", action="store_true")
    needs.add_argument("--from-date")
    need_cancel = vol_sub.add_parser("need-cancel")
    need_cancel.add_argument("code")
    need_cancel.add_argument("--reason", required=True)
    roster = vol_sub.add_parser("roster")
    roster.add_argument("volunteer")
    roster.add_argument("--supervisor", required=True)
    roster.add_argument("--date", required=True)
    roster.add_argument("--start-time", required=True)
    roster.add_argument("--end-time", required=True)
    roster.add_argument("--role")
    roster.add_argument("--exhibit")
    roster.add_argument("--event")
    roster.add_argument("--need")
    roster.add_argument("--notes", default="")
    shifts = vol_sub.add_parser("shifts")
    shifts.add_argument("--volunteer")
    shifts.add_argument("--on")
    shifts.add_argument("--status")
    shifts.add_argument("--exhibit")
    shifts.add_argument("--event")
    shift_complete = vol_sub.add_parser("shift-complete")
    shift_complete.add_argument("shift_id", type=int)
    shift_complete.add_argument("--hours", type=float)
    shift_complete.add_argument("--notes", default="")
    shift_cancel = vol_sub.add_parser("shift-cancel")
    shift_cancel.add_argument("shift_id", type=int)
    shift_cancel.add_argument("--reason", required=True)
    shift_no_show = vol_sub.add_parser("shift-no-show")
    shift_no_show.add_argument("shift_id", type=int)
    shift_no_show.add_argument("--reason", default="")
    award = vol_sub.add_parser("award")
    award.add_argument("volunteer")
    award.add_argument("--milestone-hours", type=int, required=True)
    award.add_argument("--on")
    award.add_argument("--notes", default="")
    recognitions = vol_sub.add_parser("recognitions")
    recognitions.add_argument("--volunteer")
    report = vol_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--within-days", type=int, default=30)

    seawater_cmd = sub.add_parser(
        "seawater", help="artificial seawater and source-water batches"
    )
    sea_sub = seawater_cmd.add_subparsers(dest="action", required=True)
    source_create = sea_sub.add_parser("source-create")
    source_create.add_argument("code")
    source_create.add_argument("--name", required=True)
    source_create.add_argument("--kind", required=True)
    source_create.add_argument("--salinity-ppt", type=float, default=0.0)
    source_create.add_argument("--notes", default="")
    sources = sea_sub.add_parser("sources")
    sources.add_argument("--status")
    source_status = sea_sub.add_parser("source-status")
    source_status.add_argument("code")
    source_status.add_argument("new_status")
    source_status.add_argument("--reason", default="")
    storage_create = sea_sub.add_parser("storage-create")
    storage_create.add_argument("code")
    storage_create.add_argument("--name", required=True)
    storage_create.add_argument("--capacity-litres", type=float, required=True)
    storage_create.add_argument("--location", default="")
    storage_create.add_argument("--notes", default="")
    storage_list = sea_sub.add_parser("storage")
    storage_list.add_argument("--status")
    storage_status = sea_sub.add_parser("storage-status")
    storage_status.add_argument("code")
    storage_status.add_argument("new_status")
    storage_status.add_argument("--reason", default="")
    mix = sea_sub.add_parser("mix")
    mix.add_argument("code")
    mix.add_argument("--source", required=True)
    mix.add_argument("--storage", required=True)
    mix.add_argument("--kind", required=True)
    mix.add_argument("--volume-litres", type=float, required=True)
    mix.add_argument("--target-salinity-ppt", type=float, required=True)
    mix.add_argument("--mixed-on")
    mix.add_argument("--shelf-life-days", type=int)
    mix.add_argument("--no-salt-stock", action="store_true")
    mix.add_argument("--notes", default="")
    batches = sea_sub.add_parser("batches")
    batches.add_argument("--status")
    batches.add_argument("--kind")
    batches.add_argument("--usable", action="store_true")
    batches.add_argument("--as-of")
    batch_show = sea_sub.add_parser("show")
    batch_show.add_argument("code")
    batch_show.add_argument("--as-of")
    qc = sea_sub.add_parser("qc-record")
    qc.add_argument("code")
    qc.add_argument("--tested-on")
    qc.add_argument("--salinity", type=float)
    qc.add_argument("--temperature", type=float)
    qc.add_argument("--ph", type=float)
    qc.add_argument("--ammonia", type=float)
    qc.add_argument("--nitrite", type=float)
    qc.add_argument("--nitrate", type=float)
    qc.add_argument("--alkalinity", type=float)
    qc.add_argument("--calcium", type=float)
    qc.add_argument("--dissolved-oxygen", type=float)
    qc.add_argument("--notes", default="")
    qc_list = sea_sub.add_parser("qc")
    qc_list.add_argument("code")
    adjust = sea_sub.add_parser("adjust")
    adjust.add_argument("code")
    adjust.add_argument("--kind", required=True)
    adjust.add_argument("--amount", type=float, required=True)
    adjust.add_argument("--reason", required=True)
    adjust.add_argument("--on")
    adjust.add_argument("--no-salt-stock", action="store_true")
    release = sea_sub.add_parser("release")
    release.add_argument("code")
    release.add_argument("--on")
    quarantine = sea_sub.add_parser("quarantine")
    quarantine.add_argument("code")
    quarantine.add_argument("--reason", required=True)
    allocate = sea_sub.add_parser("allocate")
    allocate.add_argument("code")
    allocate.add_argument("tank")
    allocate.add_argument("--volume-litres", type=float, required=True)
    allocate.add_argument("--purpose", default="water-change")
    allocate.add_argument("--on")
    allocate.add_argument("--notes", default="")
    allocations = sea_sub.add_parser("allocations")
    allocations.add_argument("--batch")
    allocations.add_argument("--tank")
    allocations.add_argument("--recall-outstanding", action="store_true")
    recall = sea_sub.add_parser("recall")
    recall.add_argument("code")
    recall.add_argument("--reason", required=True)
    recall.add_argument("--on")
    recall_ack = sea_sub.add_parser("recall-ack")
    recall_ack.add_argument("allocation_id", type=int)
    recall_ack.add_argument("--action-taken", required=True)
    recall_ack.add_argument("--on")
    discard = sea_sub.add_parser("discard")
    discard.add_argument("code")
    discard.add_argument("--reason", required=True)
    expire = sea_sub.add_parser("expire-sweep")
    expire.add_argument("--as-of")
    report = sea_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--within-days", type=int, default=3)

    training_cmd = sub.add_parser(
        "training", help="animal training behaviours, plans and sessions"
    )
    train_sub = training_cmd.add_subparsers(dest="action", required=True)
    behavior_create = train_sub.add_parser("behavior-create")
    behavior_create.add_argument("code")
    behavior_create.add_argument("--name", required=True)
    behavior_create.add_argument("--category", required=True)
    behavior_create.add_argument("--species")
    behavior_create.add_argument("--cue", default="")
    behavior_create.add_argument("--difficulty", type=int, default=3)
    behavior_create.add_argument("--notes", default="")
    behaviors = train_sub.add_parser("behaviors")
    behaviors.add_argument("--status")
    behaviors.add_argument("--category")
    behaviors.add_argument("--species")
    behavior_retire = train_sub.add_parser("behavior-retire")
    behavior_retire.add_argument("code")
    behavior_retire.add_argument("--reason", default="")
    plan_create = train_sub.add_parser("plan-create")
    plan_create.add_argument("code")
    plan_create.add_argument("--specimen", required=True)
    plan_create.add_argument("--behavior", required=True)
    plan_create.add_argument("--trainer", required=True)
    plan_create.add_argument("--step", action="append", default=[])
    plan_create.add_argument("--criterion-percent", type=float, default=80.0)
    plan_create.add_argument("--sessions-to-advance", type=int, default=3)
    plan_create.add_argument("--session-interval-days", type=int, default=2)
    plan_create.add_argument("--started-on")
    plan_create.add_argument("--notes", default="")
    plans = train_sub.add_parser("plans")
    plans.add_argument("--status")
    plans.add_argument("--specimen")
    plans.add_argument("--trainer")
    plans.add_argument("--needs-review", action="store_true")
    plans.add_argument("--as-of")
    plan_show = train_sub.add_parser("show")
    plan_show.add_argument("code")
    plan_show.add_argument("--as-of")
    session = train_sub.add_parser("session-record")
    session.add_argument("code")
    session.add_argument("--trainer")
    session.add_argument("--on")
    session.add_argument("--start-time", default="09:00")
    session.add_argument("--duration-minutes", type=int, default=15)
    session.add_argument("--trials", type=int, default=0)
    session.add_argument("--successes", type=int, default=0)
    session.add_argument("--outcome", default="completed")
    session.add_argument("--reward-feed")
    session.add_argument("--reward-grams", type=float, default=0.0)
    session.add_argument("--notes", default="")
    sessions = train_sub.add_parser("sessions")
    sessions.add_argument("--plan")
    sessions.add_argument("--specimen")
    sessions.add_argument("--trainer")
    sessions.add_argument("--limit", type=int, default=100)
    plan_status = train_sub.add_parser("status")
    plan_status.add_argument("code")
    plan_status.add_argument("new_status")
    plan_status.add_argument("--reason", default="")
    plan_status.add_argument("--on")
    assign = train_sub.add_parser("assign-trainer")
    assign.add_argument("code")
    assign.add_argument("trainer")
    assign.add_argument("--reason", default="")
    review = train_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--decision", required=True)
    review.add_argument("--reason", required=True)
    review.add_argument("--on")
    due = train_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--within-days", type=int, default=0)
    report = train_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=30)

    census_cmd = sub.add_parser(
        "census", help="animal census counts and reconciliation"
    )
    census_sub = census_cmd.add_subparsers(dest="action", required=True)
    create = census_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--counter", required=True)
    create.add_argument("--kind", default="routine")
    create.add_argument("--scheduled-on")
    create.add_argument("--tolerance-percent", type=float, default=0.0)
    create.add_argument("--notes", default="")
    listing = census_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--tank")
    listing.add_argument("--counter")
    show = census_sub.add_parser("show")
    show.add_argument("code")
    count = census_sub.add_parser("count")
    count.add_argument("code")
    count.add_argument("--specimen")
    count.add_argument("--line-id", type=int)
    count.add_argument("--counted", type=int, required=True)
    count.add_argument("--counted-by")
    count.add_argument("--method", default="visual")
    count.add_argument("--on")
    count.add_argument("--notes", default="")
    found = census_sub.add_parser("found")
    found.add_argument("code")
    found.add_argument("--species", required=True)
    found.add_argument("--counted", type=int, required=True)
    found.add_argument("--counted-by")
    found.add_argument("--method", default="visual")
    found.add_argument("--on")
    found.add_argument("--notes", default="")
    submit = census_sub.add_parser("submit")
    submit.add_argument("code")
    submit.add_argument("--on")
    reopen = census_sub.add_parser("reopen")
    reopen.add_argument("code")
    reopen.add_argument("--reason", default="")
    resolve = census_sub.add_parser("resolve")
    resolve.add_argument("code")
    resolve.add_argument("--specimen")
    resolve.add_argument("--line-id", type=int)
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--resolved-by", required=True)
    resolve.add_argument("--note", required=True)
    resolve.add_argument("--on")
    resolve.add_argument("--new-specimen")
    reconcile = census_sub.add_parser("reconcile")
    reconcile.add_argument("code")
    reconcile.add_argument("--verifier", required=True)
    reconcile.add_argument("--on")
    cancel = census_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    variances = census_sub.add_parser("variances")
    variances.add_argument("--as-of")
    variances.add_argument("--threatened-only", action="store_true")
    due = census_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--interval-days", type=int, default=90)
    report = census_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=365)

    coral_cmd = sub.add_parser(
        "coral", help="coral propagation: colonies, frags, grow-out"
    )
    coral_sub = coral_cmd.add_subparsers(dest="action", required=True)
    colony_create = coral_sub.add_parser("colony-create")
    colony_create.add_argument("code")
    colony_create.add_argument("--specimen", required=True)
    colony_create.add_argument("--growth-form", required=True)
    colony_create.add_argument("--max-frags", type=int, default=20)
    colony_create.add_argument("--recovery-days", type=int, default=90)
    colony_create.add_argument("--health", default="stable")
    colony_create.add_argument("--enrolled-on")
    colony_create.add_argument("--notes", default="")
    colonies = coral_sub.add_parser("colonies")
    colonies.add_argument("--status")
    colonies.add_argument("--species")
    colonies.add_argument("--cuttable-only", action="store_true")
    colonies.add_argument("--as-of")
    colony_show = coral_sub.add_parser("colony-show")
    colony_show.add_argument("code")
    colony_show.add_argument("--as-of")
    colony_health = coral_sub.add_parser("colony-health")
    colony_health.add_argument("code")
    colony_health.add_argument("--health", required=True)
    colony_health.add_argument("--assessed-by", required=True)
    colony_health.add_argument("--on")
    colony_health.add_argument("--notes", default="")
    colony_retire = coral_sub.add_parser("colony-retire")
    colony_retire.add_argument("code")
    colony_retire.add_argument("--reason", required=True)
    cut = coral_sub.add_parser("cut")
    cut.add_argument("code")
    cut.add_argument("--colony", required=True)
    cut.add_argument("--keeper", required=True)
    cut.add_argument("--grow-out-tank", required=True)
    cut.add_argument("--frags", type=int, required=True)
    cut.add_argument("--method", default="bone-cutters")
    cut.add_argument("--plug-type", default="ceramic-plug")
    cut.add_argument("--on")
    cut.add_argument("--healing-days", type=int, default=21)
    cut.add_argument("--ready-size-cm", type=float, default=3.0)
    cut.add_argument("--initial-size-cm", type=float, default=2.0)
    cut.add_argument("--notes", default="")
    batches = coral_sub.add_parser("batches")
    batches.add_argument("--status")
    batches.add_argument("--colony")
    batches.add_argument("--tank")
    batches.add_argument("--as-of")
    batch_show = coral_sub.add_parser("batch-show")
    batch_show.add_argument("code")
    batch_show.add_argument("--as-of")
    frags = coral_sub.add_parser("frags")
    frags.add_argument("--batch")
    frags.add_argument("--status")
    frags.add_argument("--tank")
    frags.add_argument("--species")
    frags.add_argument("--as-of")
    frag_show = coral_sub.add_parser("frag-show")
    frag_show.add_argument("frag_id", type=int)
    frag_show.add_argument("--as-of")
    observe = coral_sub.add_parser("observe")
    observe.add_argument("frag_id", type=int)
    observe.add_argument("--keeper", required=True)
    observe.add_argument("--size-cm", type=float, required=True)
    observe.add_argument("--polyp-extension", type=int, default=3)
    observe.add_argument("--tissue-loss-percent", type=float, default=0.0)
    observe.add_argument("--algae-percent", type=float, default=0.0)
    observe.add_argument("--health", default="stable")
    observe.add_argument("--on")
    observe.add_argument("--notes", default="")
    ready = coral_sub.add_parser("ready")
    ready.add_argument("--batch")
    ready.add_argument("--frag-id", type=int)
    ready.add_argument("--as-of")
    dispose = coral_sub.add_parser("dispose")
    dispose.add_argument("frag_id", type=int)
    dispose.add_argument("--disposition", required=True)
    dispose.add_argument("--keeper", required=True)
    dispose.add_argument("--on")
    dispose.add_argument("--price")
    dispose.add_argument("--recipient", default="")
    dispose.add_argument("--reason", default="")
    due = coral_sub.add_parser("due")
    due.add_argument("--as-of")
    due.add_argument("--interval-days", type=int, default=14)
    report = coral_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=365)

    cold_cmd = sub.add_parser(
        "coldchain", help="cold chain: storage units, readings, excursions"
    )
    cold_sub = cold_cmd.add_subparsers(dest="action", required=True)
    unit_create = cold_sub.add_parser("unit-create")
    unit_create.add_argument("code")
    unit_create.add_argument("--name", required=True)
    unit_create.add_argument("--kind", required=True)
    unit_create.add_argument("--temp-min-c", type=float, required=True)
    unit_create.add_argument("--temp-max-c", type=float, required=True)
    unit_create.add_argument("--location", default="")
    unit_create.add_argument("--check-interval-days", type=int, default=1)
    unit_create.add_argument("--calibration-interval-days", type=int, default=180)
    unit_create.add_argument("--commissioned-on")
    unit_create.add_argument("--notes", default="")
    units = cold_sub.add_parser("units")
    units.add_argument("--status")
    units.add_argument("--kind")
    units.add_argument("--as-of")
    unit_show = cold_sub.add_parser("unit-show")
    unit_show.add_argument("code")
    unit_show.add_argument("--as-of")
    unit_status = cold_sub.add_parser("unit-status")
    unit_status.add_argument("code")
    unit_status.add_argument("new_status")
    unit_status.add_argument("--reason", default="")
    calibrate = cold_sub.add_parser("calibrate")
    calibrate.add_argument("code")
    calibrate.add_argument("--keeper", required=True)
    calibrate.add_argument("--on")
    calibrate.add_argument("--notes", default="")
    store_item = cold_sub.add_parser("store")
    store_item.add_argument("--unit", required=True)
    store_item.add_argument("--kind", required=True)
    store_item.add_argument("--quantity", type=float, required=True)
    store_item.add_argument("--unit-label", required=True)
    store_item.add_argument("--feed")
    store_item.add_argument("--medication")
    store_item.add_argument("--label", default="")
    store_item.add_argument("--stored-on")
    store_item.add_argument("--expires-on")
    store_item.add_argument("--notes", default="")
    items = cold_sub.add_parser("items")
    items.add_argument("--unit")
    items.add_argument("--status")
    items.add_argument("--kind")
    items.add_argument("--as-of")
    remove = cold_sub.add_parser("remove")
    remove.add_argument("item_id", type=int)
    remove.add_argument("--reason", default="")
    decide = cold_sub.add_parser("decide")
    decide.add_argument("item_id", type=int)
    decide.add_argument("--decision", required=True)
    decide.add_argument("--keeper", required=True)
    decide.add_argument("--reason", required=True)
    decide.add_argument("--on")
    reading = cold_sub.add_parser("reading")
    reading.add_argument("--unit", required=True)
    reading.add_argument("--keeper", required=True)
    reading.add_argument("--temp-c", type=float, required=True)
    reading.add_argument("--on")
    reading.add_argument("--time", default="09:00")
    reading.add_argument("--source", default="manual")
    reading.add_argument("--notes", default="")
    readings = cold_sub.add_parser("readings")
    readings.add_argument("--unit", required=True)
    readings.add_argument("--limit", type=int, default=50)
    excursions = cold_sub.add_parser("excursions")
    excursions.add_argument("--unit")
    excursions.add_argument("--status")
    excursions.add_argument("--severity")
    excursions.add_argument("--as-of")
    ack = cold_sub.add_parser("acknowledge")
    ack.add_argument("excursion_id", type=int)
    ack.add_argument("--keeper", required=True)
    ack.add_argument("--on")
    resolve = cold_sub.add_parser("resolve")
    resolve.add_argument("excursion_id", type=int)
    resolve.add_argument("--keeper", required=True)
    resolve.add_argument("--corrective-action", required=True)
    resolve.add_argument("--on")
    due = cold_sub.add_parser("due")
    due.add_argument("--as-of")
    report = cold_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    acoustic_cmd = sub.add_parser(
        "acoustic", help="acoustics: noise budgets, sensors, exceedances"
    )
    acoustic_sub = acoustic_cmd.add_subparsers(dest="action", required=True)
    profile_set = acoustic_sub.add_parser("profile-set")
    profile_set.add_argument("species")
    profile_set.add_argument("--sensitivity", required=True)
    profile_set.add_argument("--max-rms-db", type=float, required=True)
    profile_set.add_argument("--max-peak-db", type=float, required=True)
    profile_set.add_argument("--notes", default="")
    profiles = acoustic_sub.add_parser("profiles")
    profiles.add_argument("--sensitivity")
    profile_show = acoustic_sub.add_parser("profile-show")
    profile_show.add_argument("species")
    budget = acoustic_sub.add_parser("budget")
    budget.add_argument("tank")
    sensor_create = acoustic_sub.add_parser("sensor-create")
    sensor_create.add_argument("code")
    sensor_create.add_argument("--tank", required=True)
    sensor_create.add_argument("--name", required=True)
    sensor_create.add_argument("--kind", default="hydrophone")
    sensor_create.add_argument("--position", default="")
    sensor_create.add_argument("--check-interval-days", type=int, default=7)
    sensor_create.add_argument("--calibration-interval-days", type=int, default=365)
    sensor_create.add_argument("--installed-on")
    sensor_create.add_argument("--notes", default="")
    sensors = acoustic_sub.add_parser("sensors")
    sensors.add_argument("--tank")
    sensors.add_argument("--status")
    sensors.add_argument("--as-of")
    sensor_show = acoustic_sub.add_parser("sensor-show")
    sensor_show.add_argument("code")
    sensor_show.add_argument("--as-of")
    sensor_status = acoustic_sub.add_parser("sensor-status")
    sensor_status.add_argument("code")
    sensor_status.add_argument("new_status")
    sensor_status.add_argument("--reason", default="")
    calibrate = acoustic_sub.add_parser("calibrate")
    calibrate.add_argument("code")
    calibrate.add_argument("--keeper", required=True)
    calibrate.add_argument("--on")
    calibrate.add_argument("--notes", default="")
    reading = acoustic_sub.add_parser("reading")
    reading.add_argument("--sensor", required=True)
    reading.add_argument("--keeper", required=True)
    reading.add_argument("--rms-db", type=float, required=True)
    reading.add_argument("--peak-db", type=float, required=True)
    reading.add_argument("--on")
    reading.add_argument("--time", default="09:00")
    reading.add_argument("--source", default="unknown")
    reading.add_argument("--equipment")
    reading.add_argument("--notes", default="")
    readings = acoustic_sub.add_parser("readings")
    readings.add_argument("--sensor")
    readings.add_argument("--tank")
    readings.add_argument("--limit", type=int, default=50)
    exceedances = acoustic_sub.add_parser("exceedances")
    exceedances.add_argument("--sensor")
    exceedances.add_argument("--tank")
    exceedances.add_argument("--status")
    exceedances.add_argument("--severity")
    exceedances.add_argument("--as-of")
    ack = acoustic_sub.add_parser("acknowledge")
    ack.add_argument("exceedance_id", type=int)
    ack.add_argument("--keeper", required=True)
    ack.add_argument("--on")
    mitigation_add = acoustic_sub.add_parser("mitigation-add")
    mitigation_add.add_argument("exceedance_id", type=int)
    mitigation_add.add_argument("--kind", required=True)
    mitigation_add.add_argument("--description", required=True)
    mitigation_add.add_argument("--owner", required=True)
    mitigation_add.add_argument("--due-on", required=True)
    mitigation_add.add_argument("--cost-cents", type=int)
    mitigation_add.add_argument("--notes", default="")
    mitigations = acoustic_sub.add_parser("mitigations")
    mitigations.add_argument("--exceedance", type=int)
    mitigations.add_argument("--status")
    mitigations.add_argument("--as-of")
    mitigation_complete = acoustic_sub.add_parser("mitigation-complete")
    mitigation_complete.add_argument("mitigation_id", type=int)
    mitigation_complete.add_argument("--keeper", required=True)
    mitigation_complete.add_argument("--on")
    mitigation_complete.add_argument("--cost-cents", type=int)
    mitigation_complete.add_argument("--notes", default="")
    mitigation_cancel = acoustic_sub.add_parser("mitigation-cancel")
    mitigation_cancel.add_argument("mitigation_id", type=int)
    mitigation_cancel.add_argument("--reason", required=True)
    resolve = acoustic_sub.add_parser("resolve")
    resolve.add_argument("exceedance_id", type=int)
    resolve.add_argument("--keeper", required=True)
    resolve.add_argument("--mitigation", required=True)
    resolve.add_argument("--on")
    due = acoustic_sub.add_parser("due")
    due.add_argument("--as-of")
    report = acoustic_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    sign_cmd = sub.add_parser(
        "sign", help="signage: panels, accuracy review, condition issues"
    )
    sign_sub = sign_cmd.add_subparsers(dest="action", required=True)
    create = sign_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--title", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--author", required=True)
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--species")
    create.add_argument("--material", default="")
    create.add_argument("--review-interval-days", type=int, default=365)
    create.add_argument("--claimed-conservation-status")
    create.add_argument("--claimed-diet")
    create.add_argument("--claimed-adult-size-cm", type=float)
    create.add_argument("--qr-url", default="")
    create.add_argument("--replacement-cost-cents", type=int)
    create.add_argument("--notes", default="")
    listing = sign_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--exhibit")
    listing.add_argument("--tank")
    listing.add_argument("--species")
    listing.add_argument("--as-of")
    show = sign_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    claims = sign_sub.add_parser("claims")
    claims.add_argument("code")
    claims.add_argument("--claimed-conservation-status")
    claims.add_argument("--claimed-diet")
    claims.add_argument("--claimed-adult-size-cm", type=float)
    language_add = sign_sub.add_parser("language-add")
    language_add.add_argument("code")
    language_add.add_argument("--language", required=True)
    language_add.add_argument("--translator", default="")
    language_add.add_argument("--reviewed-on")
    language_remove = sign_sub.add_parser("language-remove")
    language_remove.add_argument("code")
    language_remove.add_argument("--language", required=True)
    status = sign_sub.add_parser("status")
    status.add_argument("code")
    status.add_argument("new_status")
    status.add_argument("--keeper")
    status.add_argument("--on")
    status.add_argument("--reason", default="")
    review = sign_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--reviewer", required=True)
    review.add_argument("--outcome", required=True)
    review.add_argument("--on")
    review.add_argument("--findings", default="")
    reviews = sign_sub.add_parser("reviews")
    reviews.add_argument("--sign")
    reviews.add_argument("--limit", type=int, default=50)
    issue = sign_sub.add_parser("issue")
    issue.add_argument("code")
    issue.add_argument("--kind", required=True)
    issue.add_argument("--reporter", required=True)
    issue.add_argument("--on")
    issue.add_argument("--severity", default="medium")
    issue.add_argument("--description", default="")
    issues = sign_sub.add_parser("issues")
    issues.add_argument("--sign")
    issues.add_argument("--status")
    issues.add_argument("--kind")
    issues.add_argument("--severity")
    issues.add_argument("--as-of")
    issue_start = sign_sub.add_parser("issue-start")
    issue_start.add_argument("issue_id", type=int)
    issue_resolve = sign_sub.add_parser("issue-resolve")
    issue_resolve.add_argument("issue_id", type=int)
    issue_resolve.add_argument("--keeper", required=True)
    issue_resolve.add_argument("--resolution", required=True)
    issue_resolve.add_argument("--on")
    issue_resolve.add_argument("--cost-cents", type=int)
    qr_check = sign_sub.add_parser("qr-check")
    qr_check.add_argument("code")
    qr_check.add_argument("--keeper", required=True)
    qr_check.add_argument("--result", required=True, choices=["ok", "broken"])
    qr_check.add_argument("--on")
    due = sign_sub.add_parser("due")
    due.add_argument("--as-of")
    report = sign_sub.add_parser("report")
    report.add_argument("--as-of")

    chemical_cmd = sub.add_parser(
        "chemical", help="chemicals: hazmat inventory, segregation, spills"
    )
    chemical_sub = chemical_cmd.add_subparsers(dest="action", required=True)
    create = chemical_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--hazard-class", required=True)
    create.add_argument("--unit", required=True)
    create.add_argument("--signal-word", default="warning")
    create.add_argument("--ppe", default="")
    create.add_argument("--sds-reference", default="")
    create.add_argument("--sds-reviewed-on")
    create.add_argument("--sds-review-interval-days", type=int, default=365)
    create.add_argument("--max-storage-temp-c", type=float)
    create.add_argument("--reorder-level", type=float, default=0)
    create.add_argument("--notes", default="")
    listing = chemical_sub.add_parser("list")
    listing.add_argument("--hazard-class")
    listing.add_argument("--status")
    listing.add_argument("--as-of")
    show = chemical_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    sds = chemical_sub.add_parser("sds-review")
    sds.add_argument("code")
    sds.add_argument("--keeper", required=True)
    sds.add_argument("--on")
    sds.add_argument("--sds-reference", default="")
    retire = chemical_sub.add_parser("retire")
    retire.add_argument("code")
    retire.add_argument("--reason", required=True)
    area_create = chemical_sub.add_parser("area-create")
    area_create.add_argument("code")
    area_create.add_argument("--name", required=True)
    area_create.add_argument("--location", default="")
    area_create.add_argument("--ventilated", action="store_true")
    area_create.add_argument("--bunded", action="store_true")
    area_create.add_argument("--max-temp-c", type=float)
    area_create.add_argument("--notes", default="")
    areas = chemical_sub.add_parser("areas")
    areas.add_argument("--status")
    area_close = chemical_sub.add_parser("area-close")
    area_close.add_argument("code")
    area_close.add_argument("--reason", required=True)
    receive = chemical_sub.add_parser("receive")
    receive.add_argument("--chemical", required=True)
    receive.add_argument("--area", required=True)
    receive.add_argument("--quantity", type=float, required=True)
    receive.add_argument("--on")
    receive.add_argument("--expires-on")
    receive.add_argument("--label", default="")
    receive.add_argument("--supplier", default="")
    receive.add_argument("--cost-cents", type=int)
    receive.add_argument("--notes", default="")
    containers = chemical_sub.add_parser("containers")
    containers.add_argument("--chemical")
    containers.add_argument("--area")
    containers.add_argument("--status")
    containers.add_argument("--as-of")
    container_show = chemical_sub.add_parser("container-show")
    container_show.add_argument("container_id", type=int)
    container_show.add_argument("--as-of")
    dispense = chemical_sub.add_parser("dispense")
    dispense.add_argument("container_id", type=int)
    dispense.add_argument("--keeper", required=True)
    dispense.add_argument("--quantity", type=float, required=True)
    dispense.add_argument("--on")
    dispense.add_argument("--tank")
    dispense.add_argument("--equipment")
    dispense.add_argument("--notes", default="")
    give_back = chemical_sub.add_parser("return")
    give_back.add_argument("container_id", type=int)
    give_back.add_argument("--keeper", required=True)
    give_back.add_argument("--quantity", type=float, required=True)
    give_back.add_argument("--on")
    give_back.add_argument("--notes", default="")
    transfer = chemical_sub.add_parser("transfer")
    transfer.add_argument("container_id", type=int)
    transfer.add_argument("--keeper", required=True)
    transfer.add_argument("--to-area", required=True)
    transfer.add_argument("--on")
    transfer.add_argument("--notes", default="")
    dispose = chemical_sub.add_parser("dispose")
    dispose.add_argument("container_id", type=int)
    dispose.add_argument("--keeper", required=True)
    dispose.add_argument("--method", required=True)
    dispose.add_argument("--on")
    dispose.add_argument("--reason", default="")
    spill = chemical_sub.add_parser("spill")
    spill.add_argument("container_id", type=int)
    spill.add_argument("--keeper", required=True)
    spill.add_argument("--quantity", type=float, required=True)
    spill.add_argument("--on")
    spill.add_argument("--description", default="")
    clear = chemical_sub.add_parser("clear-quarantine")
    clear.add_argument("container_id", type=int)
    clear.add_argument("--keeper", required=True)
    clear.add_argument("--reason", required=True)
    count = chemical_sub.add_parser("count")
    count.add_argument("container_id", type=int)
    count.add_argument("--keeper", required=True)
    count.add_argument("--counted", type=float, required=True)
    count.add_argument("--on")
    count.add_argument("--reason", default="")
    movements = chemical_sub.add_parser("movements")
    movements.add_argument("--container", type=int)
    movements.add_argument("--chemical")
    movements.add_argument("--kind")
    movements.add_argument("--limit", type=int, default=50)
    due = chemical_sub.add_parser("due")
    due.add_argument("--as-of")
    report = chemical_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    pest_cmd = sub.add_parser(
        "pest", help="pest management: monitors, sightings, treatments"
    )
    pest_sub = pest_cmd.add_subparsers(dest="action", required=True)
    create = pest_sub.add_parser("profile-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--category", required=True)
    create.add_argument("--risk", default="medium")
    create.add_argument("--notes", default="")
    listing = pest_sub.add_parser("profiles")
    listing.add_argument("--category")
    listing.add_argument("--risk")
    listing.add_argument("--status")
    listing.add_argument("--as-of")
    show = pest_sub.add_parser("profile-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    retire = pest_sub.add_parser("profile-retire")
    retire.add_argument("code")
    retire.add_argument("--reason", required=True)
    zone_create = pest_sub.add_parser("zone-create")
    zone_create.add_argument("code")
    zone_create.add_argument("--name", required=True)
    zone_create.add_argument("--sensitivity", required=True)
    zone_create.add_argument("--exhibit")
    zone_create.add_argument("--location", default="")
    zone_create.add_argument("--notes", default="")
    zones = pest_sub.add_parser("zones")
    zones.add_argument("--sensitivity")
    zones.add_argument("--status")
    zones.add_argument("--exhibit")
    zone_close = pest_sub.add_parser("zone-close")
    zone_close.add_argument("code")
    zone_close.add_argument("--reason", required=True)
    monitor_create = pest_sub.add_parser("monitor-create")
    monitor_create.add_argument("code")
    monitor_create.add_argument("--zone", required=True)
    monitor_create.add_argument("--kind", required=True)
    monitor_create.add_argument("--installed-on")
    monitor_create.add_argument("--check-interval-days", type=int, default=14)
    monitor_create.add_argument("--notes", default="")
    monitors = pest_sub.add_parser("monitors")
    monitors.add_argument("--zone")
    monitors.add_argument("--kind")
    monitors.add_argument("--status")
    monitors.add_argument("--as-of")
    monitor_show = pest_sub.add_parser("monitor-show")
    monitor_show.add_argument("code")
    monitor_show.add_argument("--as-of")
    monitor_remove = pest_sub.add_parser("monitor-remove")
    monitor_remove.add_argument("code")
    monitor_remove.add_argument("--reason", required=True)
    monitor_remove.add_argument("--on")
    inspect = pest_sub.add_parser("inspect")
    inspect.add_argument("code")
    inspect.add_argument("--keeper", required=True)
    inspect.add_argument("--result", required=True)
    inspect.add_argument("--on")
    inspect.add_argument("--catch-count", type=int, default=0)
    inspect.add_argument("--pest")
    inspect.add_argument("--notes", default="")
    inspections = pest_sub.add_parser("inspections")
    inspections.add_argument("--monitor")
    inspections.add_argument("--zone")
    inspections.add_argument("--result")
    inspections.add_argument("--pest")
    inspections.add_argument("--limit", type=int, default=50)
    sighting = pest_sub.add_parser("sighting-report")
    sighting.add_argument("--zone", required=True)
    sighting.add_argument("--keeper", required=True)
    sighting.add_argument("--description", required=True)
    sighting.add_argument("--severity", default="medium")
    sighting.add_argument("--pest")
    sighting.add_argument("--on")
    sightings = pest_sub.add_parser("sightings")
    sightings.add_argument("--zone")
    sightings.add_argument("--status")
    sightings.add_argument("--severity")
    sightings.add_argument("--pest")
    sightings.add_argument("--as-of")
    sighting_close = pest_sub.add_parser("sighting-close")
    sighting_close.add_argument("sighting_id", type=int)
    sighting_close.add_argument("--keeper", required=True)
    sighting_close.add_argument("--resolution", required=True)
    sighting_close.add_argument("--on")
    treat = pest_sub.add_parser("treat")
    treat.add_argument("--zone", required=True)
    treat.add_argument("--keeper", required=True)
    treat.add_argument("--method", required=True)
    treat.add_argument("--on")
    treat.add_argument("--chemical")
    treat.add_argument("--sighting", type=int)
    treat.add_argument("--area-closed", action="store_true")
    treat.add_argument("--notes", default="")
    treatments = pest_sub.add_parser("treatments")
    treatments.add_argument("--zone")
    treatments.add_argument("--method")
    treatments.add_argument("--limit", type=int, default=50)
    due = pest_sub.add_parser("due")
    due.add_argument("--as-of")
    report = pest_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    waste_cmd = sub.add_parser(
        "waste", help="waste and recycling: streams, bins, diversion"
    )
    waste_sub = waste_cmd.add_subparsers(dest="action", required=True)
    create = waste_sub.add_parser("stream-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--category", required=True)
    create.add_argument("--contamination-limit-percent", type=float, default=10)
    create.add_argument("--notes", default="")
    listing = waste_sub.add_parser("streams")
    listing.add_argument("--category")
    listing.add_argument("--status")
    show = waste_sub.add_parser("stream-show")
    show.add_argument("code")
    retire = waste_sub.add_parser("stream-retire")
    retire.add_argument("code")
    retire.add_argument("--reason", required=True)
    contractor_create = waste_sub.add_parser("contractor-create")
    contractor_create.add_argument("code")
    contractor_create.add_argument("--name", required=True)
    contractor_create.add_argument("--licence-ref", default="")
    contractor_create.add_argument("--licence-expires-on")
    contractor_create.add_argument("--licensed-hazardous", action="store_true")
    contractor_create.add_argument("--notes", default="")
    contractors = waste_sub.add_parser("contractors")
    contractors.add_argument("--status")
    contractors.add_argument("--as-of")
    contractor_status = waste_sub.add_parser("contractor-status")
    contractor_status.add_argument("code")
    contractor_status.add_argument("status")
    contractor_status.add_argument("--reason", required=True)
    bin_create = waste_sub.add_parser("bin-create")
    bin_create.add_argument("code")
    bin_create.add_argument("--stream", required=True)
    bin_create.add_argument("--location", required=True)
    bin_create.add_argument("--capacity-kg", type=float, required=True)
    bin_create.add_argument("--exhibit")
    bin_create.add_argument("--installed-on")
    bin_create.add_argument("--collection-interval-days", type=int, default=7)
    bin_create.add_argument("--notes", default="")
    bins = waste_sub.add_parser("bins")
    bins.add_argument("--stream")
    bins.add_argument("--status")
    bins.add_argument("--exhibit")
    bins.add_argument("--as-of")
    bin_show = waste_sub.add_parser("bin-show")
    bin_show.add_argument("code")
    bin_show.add_argument("--as-of")
    bin_remove = waste_sub.add_parser("bin-remove")
    bin_remove.add_argument("code")
    bin_remove.add_argument("--reason", required=True)
    bin_remove.add_argument("--on")
    collect = waste_sub.add_parser("collect")
    collect.add_argument("code")
    collect.add_argument("--contractor", required=True)
    collect.add_argument("--keeper", required=True)
    collect.add_argument("--weight-kg", type=float, required=True)
    collect.add_argument("--on")
    collect.add_argument("--contamination-percent", type=float, default=0)
    collect.add_argument("--outcome", default="accepted")
    collect.add_argument("--rejection-reason", default="")
    collect.add_argument("--manifest-ref", default="")
    collect.add_argument("--cost-cents", type=int)
    collect.add_argument("--overfill-reason", default="")
    collect.add_argument("--notes", default="")
    collections = waste_sub.add_parser("collections")
    collections.add_argument("--bin")
    collections.add_argument("--stream")
    collections.add_argument("--contractor")
    collections.add_argument("--outcome")
    collections.add_argument("--limit", type=int, default=50)
    goal = waste_sub.add_parser("goal-set")
    goal.add_argument("--month", required=True)
    goal.add_argument("--diversion-target-percent", type=float, required=True)
    goal.add_argument("--keeper", required=True)
    goal.add_argument("--notes", default="")
    waste_sub.add_parser("goals")
    due = waste_sub.add_parser("due")
    due.add_argument("--as-of")
    report = waste_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    lab_cmd = sub.add_parser(
        "lab", help="veterinary laboratory: orders, samples, results"
    )
    lab_sub = lab_cmd.add_subparsers(dest="action", required=True)
    create = lab_sub.add_parser("analyte-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--unit", required=True)
    create.add_argument("--sample-kind", required=True)
    create.add_argument("--method", default="")
    create.add_argument("--turnaround-days", type=int, default=3)
    create.add_argument("--notes", default="")
    listing = lab_sub.add_parser("analytes")
    listing.add_argument("--sample-kind")
    listing.add_argument("--status")
    retire = lab_sub.add_parser("analyte-retire")
    retire.add_argument("code")
    retire.add_argument("--reason", required=True)
    range_set = lab_sub.add_parser("range-set")
    range_set.add_argument("--analyte", required=True)
    range_set.add_argument("--species", required=True)
    range_set.add_argument("--low", type=float, required=True)
    range_set.add_argument("--high", type=float, required=True)
    range_set.add_argument("--critical-low", type=float)
    range_set.add_argument("--critical-high", type=float)
    range_set.add_argument("--life-stage", default="any")
    range_set.add_argument("--notes", default="")
    ranges = lab_sub.add_parser("ranges")
    ranges.add_argument("--analyte")
    ranges.add_argument("--species")
    order_create = lab_sub.add_parser("order-create")
    order_create.add_argument("code")
    order_create.add_argument("--specimen", required=True)
    order_create.add_argument("--keeper", required=True)
    order_create.add_argument("--reason", required=True)
    order_create.add_argument("--kind", default="diagnostic")
    order_create.add_argument("--priority", default="routine")
    order_create.add_argument("--on")
    order_create.add_argument("--notes", default="")
    orders = lab_sub.add_parser("orders")
    orders.add_argument("--specimen")
    orders.add_argument("--status")
    orders.add_argument("--priority")
    orders.add_argument("--as-of")
    show = lab_sub.add_parser("order-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    cancel = lab_sub.add_parser("order-cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    sample_add = lab_sub.add_parser("sample-add")
    sample_add.add_argument("code")
    sample_add.add_argument("--order", required=True)
    sample_add.add_argument("--analyte", required=True)
    sample_add.add_argument("--keeper", required=True)
    sample_add.add_argument("--on")
    sample_add.add_argument("--volume-ml", type=float)
    sample_add.add_argument("--location", default="")
    sample_add.add_argument("--notes", default="")
    samples = lab_sub.add_parser("samples")
    samples.add_argument("--order")
    samples.add_argument("--analyte")
    samples.add_argument("--status")
    samples.add_argument("--specimen")
    samples.add_argument("--limit", type=int, default=100)
    sample_show = lab_sub.add_parser("sample-show")
    sample_show.add_argument("code")
    receive = lab_sub.add_parser("sample-receive")
    receive.add_argument("code")
    receive.add_argument("--keeper", required=True)
    receive.add_argument("--on")
    receive.add_argument("--location", default="laboratory")
    start = lab_sub.add_parser("sample-start")
    start.add_argument("code")
    start.add_argument("--keeper", required=True)
    start.add_argument("--on")
    start.add_argument("--location", default="laboratory")
    reject = lab_sub.add_parser("sample-reject")
    reject.add_argument("code")
    reject.add_argument("--keeper", required=True)
    reject.add_argument("--reason", required=True)
    reject.add_argument("--on")
    recollect = lab_sub.add_parser("sample-recollect")
    recollect.add_argument("code")
    recollect.add_argument("--new-code", required=True)
    recollect.add_argument("--keeper", required=True)
    recollect.add_argument("--on")
    recollect.add_argument("--volume-ml", type=float)
    recollect.add_argument("--location", default="")
    recollect.add_argument("--notes", default="")
    result = lab_sub.add_parser("result-report")
    result.add_argument("code")
    result.add_argument("--value", type=float, required=True)
    result.add_argument("--keeper", required=True)
    result.add_argument("--on")
    result.add_argument("--notes", default="")
    results = lab_sub.add_parser("results")
    results.add_argument("--specimen")
    results.add_argument("--analyte")
    results.add_argument("--flag")
    results.add_argument("--unacknowledged-critical", action="store_true")
    results.add_argument("--limit", type=int, default=100)
    ack = lab_sub.add_parser("result-ack")
    ack.add_argument("result_id", type=int)
    ack.add_argument("--keeper", required=True)
    ack.add_argument("--on")
    ack.add_argument("--notes", default="")
    due = lab_sub.add_parser("due")
    due.add_argument("--as-of")
    report = lab_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    diveplan_cmd = sub.add_parser(
        "diveplan", help="dive operations: team plans, checklists, cylinders"
    )
    diveplan_sub = diveplan_cmd.add_subparsers(dest="action", required=True)
    create = diveplan_sub.add_parser("plan-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--purpose", required=True)
    create.add_argument("--on", required=True)
    create.add_argument("--start-time", required=True)
    create.add_argument("--duration-minutes", type=int, default=45)
    create.add_argument("--max-depth-m", type=float, default=6)
    create.add_argument("--notes", default="")
    plans = diveplan_sub.add_parser("plans")
    plans.add_argument("--tank")
    plans.add_argument("--status")
    plans.add_argument("--on")
    plans.add_argument("--limit", type=int, default=100)
    show = diveplan_sub.add_parser("plan-show")
    show.add_argument("code")
    team_add = diveplan_sub.add_parser("team-add")
    team_add.add_argument("code")
    team_add.add_argument("--keeper", required=True)
    team_add.add_argument("--role", required=True)
    team_remove = diveplan_sub.add_parser("team-remove")
    team_remove.add_argument("code")
    team_remove.add_argument("--keeper", required=True)
    team_remove.add_argument("--reason", required=True)
    check = diveplan_sub.add_parser("check")
    check.add_argument("code")
    check.add_argument("--item", required=True)
    check.add_argument("--keeper", required=True)
    check.add_argument("--on")
    check.add_argument("--notes", default="")
    cylinder_create = diveplan_sub.add_parser("cylinder-create")
    cylinder_create.add_argument("code")
    cylinder_create.add_argument("--size-litres", type=float, required=True)
    cylinder_create.add_argument("--last-visual-on", required=True)
    cylinder_create.add_argument("--last-hydro-on", required=True)
    cylinder_create.add_argument("--visual-interval-days", type=int, default=365)
    cylinder_create.add_argument("--hydro-interval-days", type=int, default=1825)
    cylinder_create.add_argument("--notes", default="")
    cylinders = diveplan_sub.add_parser("cylinders")
    cylinders.add_argument("--status")
    cylinders.add_argument("--as-of")
    cylinder_status = diveplan_sub.add_parser("cylinder-status")
    cylinder_status.add_argument("code")
    cylinder_status.add_argument("status")
    cylinder_status.add_argument("--reason", required=True)
    inspection = diveplan_sub.add_parser("cylinder-inspection")
    inspection.add_argument("code")
    inspection.add_argument("--kind", required=True)
    inspection.add_argument("--keeper", required=True)
    inspection.add_argument("--on")
    assign = diveplan_sub.add_parser("cylinder-assign")
    assign.add_argument("code")
    assign.add_argument("--cylinder", required=True)
    assign.add_argument("--keeper", required=True)
    assign.add_argument("--start-bar", type=float, required=True)
    end = diveplan_sub.add_parser("cylinder-end")
    end.add_argument("code")
    end.add_argument("--keeper", required=True)
    end.add_argument("--end-bar", type=float, required=True)
    approve = diveplan_sub.add_parser("approve")
    approve.add_argument("code")
    approve.add_argument("--keeper", required=True)
    approve.add_argument("--on")
    enter = diveplan_sub.add_parser("enter")
    enter.add_argument("code")
    enter.add_argument("--on")
    enter.add_argument("--start-time")
    complete = diveplan_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--duration-minutes", type=int, required=True)
    complete.add_argument("--findings", default="")
    complete.add_argument("--visibility-m", type=float)
    complete.add_argument("--water-temp-c", type=float)
    complete.add_argument("--incident")
    abort = diveplan_sub.add_parser("abort")
    abort.add_argument("code")
    abort.add_argument("--reason", required=True)
    abort.add_argument("--incident")
    cancel = diveplan_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", required=True)
    due = diveplan_sub.add_parser("due")
    due.add_argument("--as-of")
    report = diveplan_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    enrichment_cmd = sub.add_parser(
        "enrichment",
        help="enrichment programme: approvals, rotation plans, item care",
    )
    enrichment_sub = enrichment_cmd.add_subparsers(dest="action", required=True)
    approve = enrichment_sub.add_parser("approve")
    approve.add_argument("code")
    approve.add_argument("--species", required=True)
    approve.add_argument("--keeper", required=True)
    approve.add_argument("--on")
    approve.add_argument("--conditions", default="")
    approvals = enrichment_sub.add_parser("approvals")
    approvals.add_argument("--item")
    approvals.add_argument("--species")
    approvals.add_argument("--status")
    suspend = enrichment_sub.add_parser("suspend")
    suspend.add_argument("code")
    suspend.add_argument("--species", required=True)
    suspend.add_argument("--reason", required=True)
    create = enrichment_sub.add_parser("plan-create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--variety-window-days", type=int, default=7)
    create.add_argument("--min-kinds", type=int, default=3)
    create.add_argument("--min-avg-engagement", type=float, default=2.5)
    create.add_argument("--starts-on")
    create.add_argument("--notes", default="")
    plans = enrichment_sub.add_parser("plans")
    plans.add_argument("--tank")
    plans.add_argument("--status")
    plans.add_argument("--as-of")
    show = enrichment_sub.add_parser("plan-show")
    show.add_argument("code")
    show.add_argument("--as-of")
    plan_status = enrichment_sub.add_parser("plan-status")
    plan_status.add_argument("code")
    plan_status.add_argument("status")
    plan_status.add_argument("--reason", required=True)
    plan_status.add_argument("--on")
    schedule = enrichment_sub.add_parser("schedule")
    schedule.add_argument("code")
    schedule.add_argument("--item", required=True)
    schedule.add_argument("--keeper", required=True)
    schedule.add_argument("--on", required=True)
    schedule.add_argument("--notes", default="")
    slots = enrichment_sub.add_parser("slots")
    slots.add_argument("--plan")
    slots.add_argument("--item")
    slots.add_argument("--status")
    slots.add_argument("--limit", type=int, default=100)
    complete = enrichment_sub.add_parser("complete")
    complete.add_argument("slot_id", type=int)
    complete.add_argument("--keeper", required=True)
    complete.add_argument("--engagement", type=int, required=True)
    complete.add_argument("--outcome", default="engaged")
    complete.add_argument("--duration-minutes", type=float, default=30)
    complete.add_argument("--specimen")
    complete.add_argument("--on")
    complete.add_argument("--notes", default="")
    skip = enrichment_sub.add_parser("skip")
    skip.add_argument("slot_id", type=int)
    skip.add_argument("--reason", required=True)
    skip.add_argument("--on")
    care = enrichment_sub.add_parser("care")
    care.add_argument("code")
    care.add_argument("--kind", required=True)
    care.add_argument("--keeper", required=True)
    care.add_argument("--on")
    care.add_argument("--reason", default="")
    states = enrichment_sub.add_parser("item-states")
    states.add_argument("--state")
    states.add_argument("--as-of")
    item_state = enrichment_sub.add_parser("item-state")
    item_state.add_argument("code")
    item_state.add_argument("--as-of")
    due = enrichment_sub.add_parser("due")
    due.add_argument("--as-of")
    report = enrichment_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    habitat_cmd = sub.add_parser(
        "habitat",
        help="habitat/aquascape features, inspections and work",
    )
    habitat_sub = habitat_cmd.add_subparsers(dest="action", required=True)
    create = habitat_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--tank", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--material", required=True)
    create.add_argument("--footprint-m2", type=float, required=True)
    create.add_argument("--coverage-percent", type=float, required=True)
    create.add_argument("--inspection-interval-days", type=int, default=30)
    create.add_argument("--planned-on")
    create.add_argument("--notes", default="")
    listing = habitat_sub.add_parser("list")
    listing.add_argument("--tank")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--flagged", action="store_true", default=None)
    listing.add_argument("--as-of")
    show = habitat_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    install = habitat_sub.add_parser("install")
    install.add_argument("code")
    install.add_argument("--keeper", required=True)
    install.add_argument("--on")
    quarantine = habitat_sub.add_parser("quarantine")
    quarantine.add_argument("code")
    quarantine.add_argument("--keeper", required=True)
    quarantine.add_argument("--reason", required=True)
    quarantine.add_argument("--on")
    release = habitat_sub.add_parser("release")
    release.add_argument("code")
    release.add_argument("--keeper", required=True)
    release.add_argument("--on")
    inspect = habitat_sub.add_parser("inspect")
    inspect.add_argument("code")
    inspect.add_argument("--keeper", required=True)
    inspect.add_argument("--cover-percent", type=float, required=True)
    inspect.add_argument("--algae-percent", type=float, required=True)
    inspect.add_argument("--stability-score", type=float, required=True)
    inspect.add_argument("--condition-score", type=float, required=True)
    inspect.add_argument("--action-required")
    inspect.add_argument("--on")
    inspect.add_argument("--notes", default="")
    inspections = habitat_sub.add_parser("inspections")
    inspections.add_argument("--feature")
    inspections.add_argument("--limit", type=int, default=100)
    work_schedule = habitat_sub.add_parser("work-schedule")
    work_schedule.add_argument("code")
    work_schedule.add_argument("--kind", required=True)
    work_schedule.add_argument("--keeper", required=True)
    work_schedule.add_argument("--on", required=True)
    work_schedule.add_argument("--notes", default="")
    work_list = habitat_sub.add_parser("work-list")
    work_list.add_argument("--feature")
    work_list.add_argument("--status")
    work_list.add_argument("--limit", type=int, default=100)
    work_complete = habitat_sub.add_parser("work-complete")
    work_complete.add_argument("work_id", type=int)
    work_complete.add_argument("--keeper", required=True)
    work_complete.add_argument("--on")
    work_complete.add_argument("--new-coverage-percent", type=float)
    work_complete.add_argument("--notes", default="")
    work_cancel = habitat_sub.add_parser("work-cancel")
    work_cancel.add_argument("work_id", type=int)
    work_cancel.add_argument("--reason", required=True)
    work_cancel.add_argument("--on")
    remove = habitat_sub.add_parser("remove")
    remove.add_argument("code")
    remove.add_argument("--keeper", required=True)
    remove.add_argument("--reason", required=True)
    remove.add_argument("--on")
    due = habitat_sub.add_parser("due")
    due.add_argument("--as-of")
    report = habitat_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    education_cmd = sub.add_parser(
        "education",
        help="education programmes, sessions and group bookings",
    )
    education_sub = education_cmd.add_subparsers(dest="action", required=True)
    create = education_sub.add_parser("programme-create")
    create.add_argument("code")
    create.add_argument("--name", required=True)
    create.add_argument("--audience", required=True)
    create.add_argument("--age-min", type=int, required=True)
    create.add_argument("--age-max", type=int, required=True)
    create.add_argument("--capacity", type=int, required=True)
    create.add_argument("--duration-minutes", type=int, required=True)
    create.add_argument("--fee-cents", type=int, default=0)
    create.add_argument("--max-children-per-adult", type=int, default=8)
    create.add_argument("--learning-outcomes", default="")
    create.add_argument("--notes", default="")
    listing = education_sub.add_parser("programmes")
    listing.add_argument("--audience")
    listing.add_argument("--status")
    show = education_sub.add_parser("programme-show")
    show.add_argument("code")
    programme_status = education_sub.add_parser("programme-status")
    programme_status.add_argument("code")
    programme_status.add_argument("status")
    programme_status.add_argument("--reason", required=True)
    programme_status.add_argument("--on")
    schedule = education_sub.add_parser("session-schedule")
    schedule.add_argument("code")
    schedule.add_argument("--exhibit", required=True)
    schedule.add_argument("--tank")
    schedule.add_argument("--on", required=True)
    schedule.add_argument("--start-time", required=True)
    schedule.add_argument("--educator")
    schedule.add_argument("--safeguarding-lead")
    schedule.add_argument("--notes", default="")
    sessions = education_sub.add_parser("sessions")
    sessions.add_argument("--programme")
    sessions.add_argument("--status")
    sessions.add_argument("--educator")
    sessions.add_argument("--limit", type=int, default=100)
    session_show = education_sub.add_parser("session-show")
    session_show.add_argument("session_id", type=int)
    assign = education_sub.add_parser("session-assign")
    assign.add_argument("session_id", type=int)
    assign.add_argument("--educator")
    assign.add_argument("--safeguarding-lead")
    check_in = education_sub.add_parser("session-check-in")
    check_in.add_argument("session_id", type=int)
    check_in.add_argument("--on")
    complete = education_sub.add_parser("session-complete")
    complete.add_argument("session_id", type=int)
    complete.add_argument("--on")
    cancel = education_sub.add_parser("session-cancel")
    cancel.add_argument("session_id", type=int)
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    book = education_sub.add_parser("book")
    book.add_argument("session_id", type=int)
    book.add_argument("--group", required=True)
    book.add_argument("--children", type=int, default=0)
    book.add_argument("--adults", type=int, default=0)
    book.add_argument("--youngest-age", type=int)
    book.add_argument("--oldest-age", type=int)
    book.add_argument("--contact-email", default="")
    book.add_argument("--booked-on")
    book.add_argument("--no-waitlist", action="store_true")
    bookings = education_sub.add_parser("bookings")
    bookings.add_argument("--session", type=int)
    bookings.add_argument("--status")
    booking_cancel = education_sub.add_parser("booking-cancel")
    booking_cancel.add_argument("booking_id", type=int)
    booking_cancel.add_argument("--reason", required=True)
    booking_cancel.add_argument("--on")
    booking_check_in = education_sub.add_parser("booking-check-in")
    booking_check_in.add_argument("booking_id", type=int)
    attend = education_sub.add_parser("booking-attend")
    attend.add_argument("booking_id", type=int)
    attend.add_argument("--attended-children", type=int, required=True)
    attend.add_argument("--attended-adults", type=int, required=True)
    no_show = education_sub.add_parser("booking-no-show")
    no_show.add_argument("booking_id", type=int)
    feedback = education_sub.add_parser("feedback")
    feedback.add_argument("session_id", type=int)
    feedback.add_argument("--score", type=int, required=True)
    feedback.add_argument("--comment", default="")
    feedback.add_argument("--on")
    due = education_sub.add_parser("due")
    due.add_argument("--as-of")
    report = education_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    feedback_cmd = sub.add_parser(
        "feedback",
        help="visitor feedback cases and service recovery",
    )
    feedback_sub = feedback_cmd.add_subparsers(dest="action", required=True)
    create = feedback_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--channel", required=True)
    create.add_argument("--category", required=True)
    create.add_argument("--rating", type=int, required=True)
    create.add_argument("--summary", required=True)
    create.add_argument("--visit-on", required=True)
    create.add_argument("--reported-on")
    create.add_argument("--exhibit")
    create.add_argument("--event")
    create.add_argument("--contact-name", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--notes", default="")
    listing = feedback_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--category")
    listing.add_argument("--priority")
    listing.add_argument("--exhibit")
    listing.add_argument("--assignee")
    listing.add_argument("--as-of")
    listing.add_argument("--limit", type=int, default=100)
    show = feedback_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    assign = feedback_sub.add_parser("assign")
    assign.add_argument("code")
    assign.add_argument("--keeper", required=True)
    assign.add_argument("--on")
    triage = feedback_sub.add_parser("triage")
    triage.add_argument("code")
    triage.add_argument("--keeper")
    triage.add_argument("--on")
    start = feedback_sub.add_parser("start")
    start.add_argument("code")
    start.add_argument("--keeper")
    start.add_argument("--on")
    respond = feedback_sub.add_parser("respond")
    respond.add_argument("code")
    respond.add_argument("--keeper", required=True)
    respond.add_argument("--kind", required=True)
    respond.add_argument("--body", required=True)
    respond.add_argument("--on")
    responses = feedback_sub.add_parser("responses")
    responses.add_argument("code")
    compensate = feedback_sub.add_parser("compensate")
    compensate.add_argument("code")
    compensate.add_argument("--kind", required=True)
    compensate.add_argument("--amount-cents", type=int, required=True)
    compensate.add_argument("--approved-by")
    compensate.add_argument("--on")
    link = feedback_sub.add_parser("link-safety")
    link.add_argument("code")
    link.add_argument("--incident")
    link.add_argument("--reference", default="")
    link.add_argument("--on")
    resolve = feedback_sub.add_parser("resolve")
    resolve.add_argument("code")
    resolve.add_argument("--keeper")
    resolve.add_argument("--resolution-note", required=True)
    resolve.add_argument("--on")
    close = feedback_sub.add_parser("close")
    close.add_argument("code")
    close.add_argument("--keeper")
    close.add_argument("--on")
    reopen = feedback_sub.add_parser("reopen")
    reopen.add_argument("code")
    reopen.add_argument("--keeper")
    reopen.add_argument("--reason", required=True)
    reopen.add_argument("--on")
    due = feedback_sub.add_parser("due")
    due.add_argument("--as-of")
    report = feedback_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    media_cmd = sub.add_parser(
        "media",
        help="media and filming permits",
    )
    media_sub = media_cmd.add_subparsers(dest="action", required=True)
    create = media_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--outlet", required=True)
    create.add_argument("--kind", required=True)
    create.add_argument("--purpose", required=True)
    create.add_argument("--shoot-on", required=True)
    create.add_argument("--start-time", required=True)
    create.add_argument("--end-time", required=True)
    create.add_argument("--crew-size", type=int, required=True)
    create.add_argument("--contact-name", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--exhibit")
    create.add_argument("--tank")
    create.add_argument("--flash", action="store_true")
    create.add_argument("--night-work", action="store_true")
    create.add_argument("--animal-interaction", action="store_true")
    create.add_argument("--drone", action="store_true")
    create.add_argument("--insurance-reference", default="")
    create.add_argument("--insurance-expiry-on")
    create.add_argument("--notes", default="")
    create.add_argument("--on")
    listing = media_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--exhibit")
    listing.add_argument("--as-of")
    listing.add_argument("--limit", type=int, default=100)
    show = media_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    review = media_sub.add_parser("review")
    review.add_argument("code")
    review.add_argument("--reviewer", required=True)
    review.add_argument("--on")
    escort = media_sub.add_parser("escort")
    escort.add_argument("code")
    escort.add_argument("--keeper", required=True)
    escort.add_argument("--on")
    welfare = media_sub.add_parser("welfare")
    welfare.add_argument("code")
    welfare.add_argument("--keeper", required=True)
    welfare.add_argument("--on")
    waive = media_sub.add_parser("waive-fee")
    waive.add_argument("code")
    waive.add_argument("--approved-by", required=True)
    waive.add_argument("--reason", required=True)
    waive.add_argument("--on")
    insurance = media_sub.add_parser("insurance")
    insurance.add_argument("code")
    insurance.add_argument("--reference", required=True)
    insurance.add_argument("--expiry-on", required=True)
    insurance.add_argument("--on")
    pay = media_sub.add_parser("pay")
    pay.add_argument("code")
    pay.add_argument("--amount-cents", type=int, required=True)
    pay.add_argument("--on")
    approve = media_sub.add_parser("approve")
    approve.add_argument("code")
    approve.add_argument("--conditions", default="")
    approve.add_argument("--on")
    decline = media_sub.add_parser("decline")
    decline.add_argument("code")
    decline.add_argument("--reason", required=True)
    decline.add_argument("--on")
    schedule = media_sub.add_parser("schedule")
    schedule.add_argument("code")
    schedule.add_argument("--on")
    complete = media_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--on")
    cancel = media_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", default="")
    cancel.add_argument("--on")
    footage = media_sub.add_parser("footage")
    footage.add_argument("code")
    footage.add_argument("--on")
    publish = media_sub.add_parser("publish")
    publish.add_argument("code")
    publish.add_argument("--url", default="")
    publish.add_argument("--on")
    due = media_sub.add_parser("due")
    due.add_argument("--as-of")
    report = media_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    hire_cmd = sub.add_parser(
        "hire",
        help="venue hire spaces, bookings and deposits",
    )
    hire_sub = hire_cmd.add_subparsers(dest="action", required=True)
    space_create = hire_sub.add_parser("space-create")
    space_create.add_argument("code")
    space_create.add_argument("--name", required=True)
    space_create.add_argument("--kind", required=True)
    space_create.add_argument("--standing-capacity", type=int, required=True)
    space_create.add_argument("--seated-capacity", type=int, required=True)
    space_create.add_argument("--hourly-rate-cents", type=int, required=True)
    space_create.add_argument("--exhibit")
    space_create.add_argument("--min-minutes", type=int, default=120)
    space_create.add_argument("--setup-minutes", type=int, default=60)
    space_create.add_argument("--teardown-minutes", type=int, default=60)
    space_create.add_argument("--after-hours", action="store_true")
    space_create.add_argument("--notes", default="")
    space_list = hire_sub.add_parser("space-list")
    space_list.add_argument("--status")
    space_show = hire_sub.add_parser("space-show")
    space_show.add_argument("code")
    space_retire = hire_sub.add_parser("space-retire")
    space_retire.add_argument("code")
    space_retire.add_argument("--reason", default="")
    space_retire.add_argument("--on")
    create = hire_sub.add_parser("create")
    create.add_argument("code")
    create.add_argument("--space", required=True)
    create.add_argument("--client", required=True)
    create.add_argument("--client-kind", required=True)
    create.add_argument("--event-on", required=True)
    create.add_argument("--start-time", required=True)
    create.add_argument("--end-time", required=True)
    create.add_argument("--guests", type=int, required=True)
    create.add_argument("--layout", default="standing")
    create.add_argument("--charity-number", default="")
    create.add_argument("--contact-email", default="")
    create.add_argument("--notes", default="")
    create.add_argument("--on")
    listing = hire_sub.add_parser("list")
    listing.add_argument("--status")
    listing.add_argument("--space")
    listing.add_argument("--client-kind")
    listing.add_argument("--as-of")
    listing.add_argument("--limit", type=int, default=100)
    show = hire_sub.add_parser("show")
    show.add_argument("code")
    show.add_argument("--as-of")
    hold = hire_sub.add_parser("hold")
    hold.add_argument("code")
    hold.add_argument("--hold-days", type=int, default=14)
    hold.add_argument("--on")
    addon = hire_sub.add_parser("addon")
    addon.add_argument("code")
    addon.add_argument("--kind", required=True)
    addon.add_argument("--quantity", type=int, required=True)
    addon.add_argument("--unit-cents", type=int, required=True)
    addon.add_argument("--description", default="")
    addon.add_argument("--keeper")
    addon.add_argument("--on")
    addons = hire_sub.add_parser("addons")
    addons.add_argument("code")
    duty = hire_sub.add_parser("duty-manager")
    duty.add_argument("code")
    duty.add_argument("--keeper", required=True)
    duty.add_argument("--on")
    pay = hire_sub.add_parser("pay")
    pay.add_argument("code")
    pay.add_argument("--kind", required=True)
    pay.add_argument("--amount-cents", type=int, required=True)
    pay.add_argument("--on")
    confirm = hire_sub.add_parser("confirm")
    confirm.add_argument("code")
    confirm.add_argument("--on")
    complete = hire_sub.add_parser("complete")
    complete.add_argument("code")
    complete.add_argument("--actual-guests", type=int, required=True)
    complete.add_argument("--on")
    cancel = hire_sub.add_parser("cancel")
    cancel.add_argument("code")
    cancel.add_argument("--reason", default="")
    cancel.add_argument("--on")
    no_show = hire_sub.add_parser("no-show")
    no_show.add_argument("code")
    no_show.add_argument("--on")
    expire = hire_sub.add_parser("expire-holds")
    expire.add_argument("--as-of")
    due = hire_sub.add_parser("due")
    due.add_argument("--as-of")
    report = hire_sub.add_parser("report")
    report.add_argument("--as-of")
    report.add_argument("--days", type=int, default=90)

    digest_cmd = sub.add_parser("digest", help="operations digest")
    digest_cmd.add_argument("--date")
    digest_cmd.add_argument("--top", type=int, default=5)
    digest_sub = digest_cmd.add_subparsers(dest="action", required=False)
    today = digest_sub.add_parser("today")
    today.add_argument("--date")
    today.add_argument("--top", type=int, default=5)
    week = digest_sub.add_parser("week")
    week.add_argument("--days", type=int, default=7)
    week.add_argument("--to")

    backup = sub.add_parser("backup", help="database backup and restore")
    backup_sub = backup.add_subparsers(dest="action", required=True)
    create = backup_sub.add_parser("create")
    create.add_argument("path")
    create.add_argument("--force", action="store_true")
    verify = backup_sub.add_parser("verify")
    verify.add_argument("path")
    restore = backup_sub.add_parser("restore")
    restore.add_argument("path")
    restore.add_argument("--to", required=True)
    restore.add_argument("--force", action="store_true")

    export = sub.add_parser("export", help="export data as JSON")
    export.add_argument("--table")
    export.add_argument("--output")
    export.add_argument("--force", action="store_true")

    import_cmd = sub.add_parser("import", help="import a JSON export")
    import_cmd.add_argument("path")
    import_cmd.add_argument("--force", action="store_true")
    import_cmd.add_argument(
        "--dry-run",
        action="store_true",
        help="validate the import (values, foreign keys, domain"
        " invariants) without touching the database",
    )

    sub.add_parser("validate", help="check cross-entity domain invariants")

    audit = sub.add_parser("audit", help="audit trail")
    audit.add_argument("--entity")
    audit.add_argument("--code")
    audit.add_argument("--limit", type=int, default=50)
    audit_sub = audit.add_subparsers(dest="action", required=False)
    listing = audit_sub.add_parser("list")
    listing.add_argument("--actor", dest="actor_filter")
    listing.add_argument("--action", dest="audit_action")
    listing.add_argument("--entity")
    listing.add_argument("--code")
    listing.add_argument("--since")
    listing.add_argument("--until")
    listing.add_argument("--limit", type=int, default=50)
    show = audit_sub.add_parser("show")
    show.add_argument("audit_id", type=int)
    audit_sub.add_parser("summary")
    return parser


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


def dispatch(store: Store, args: argparse.Namespace) -> tuple[object, str]:
    actor = args.actor or ""
    command = args.command
    if command == "init":
        payload = {
            "database": str(store.path),
            "schema_version": store.schema_version(),
        }
        return payload, key_values(list(payload.items()))
    if command == "health":
        integrity = store.scalar("PRAGMA integrity_check")
        fk = store.all("PRAGMA foreign_key_check")
        payload = {
            "integrity": integrity,
            "foreign_key_violations": len(fk),
            "schema_version": store.schema_version(),
            "latest_schema_version": LATEST_VERSION,
            "healthy": integrity == "ok" and not fk,
        }
        return payload, key_values(list(payload.items()))
    if command == "digest":
        if getattr(args, "action", None) == "week":
            payload = digest.range_digest(store, end=args.to, days=args.days)
            return payload, digest.render_range(payload)
        payload = digest.daily_digest(store, on=args.date, top=args.top)
        return payload, digest.render_daily(payload)
    if command == "backup":
        if args.action == "create":
            return _one(ops.create_backup(store, actor, args.path, force=args.force))
        if args.action == "verify":
            return _one(ops.verify_backup(args.path))
        if args.action == "restore":
            return _one(
                ops.restore_backup(store, actor, args.path, args.to, force=args.force)
            )
    if command == "export":
        if args.output:
            return _one(
                ops.write_export(store, args.output, table=args.table, force=args.force)
            )
        payload = ops.export_data(store, table=args.table)
        return payload, to_json(payload)
    if command == "import":
        return _one(
            ops.import_file(
                store, actor, args.path, force=args.force, dry_run=args.dry_run
            )
        )
    if command == "validate":
        violations = ops.domain_violations(store)
        payload = {
            "valid": not violations,
            "violation_count": len(violations),
            "violations": violations,
            "schema_version": store.schema_version(),
        }
        return payload, key_values(list(payload.items()))
    if command == "audit":
        if getattr(args, "action", None) == "show":
            return _one(ops.get_audit(store, args.audit_id))
        if getattr(args, "action", None) == "summary":
            return _one(ops.audit_summary(store))
        rows = ops.list_audit(
            store,
            actor=getattr(args, "actor_filter", None),
            action=getattr(args, "audit_action", None),
            entity=args.entity,
            code=args.code,
            since=getattr(args, "since", None),
            until=getattr(args, "until", None),
            limit=args.limit,
        )
        return _rows(
            rows,
            [
                ("id", "ID"),
                ("at", "AT"),
                ("actor", "ACTOR"),
                ("action", "ACTION"),
                ("entity", "ENTITY"),
                ("entity_code", "CODE"),
                ("detail", "DETAIL"),
            ],
        )
    if command == "exhibit":
        if args.action == "create":
            return _one(
                exhibits.create_exhibit(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    theme=args.theme,
                    visitor_capacity=args.visitor_capacity,
                    opened_on=args.opened_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                exhibits.list_exhibits(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("status", "STATUS"),
                    ("tank_count", "TANKS"),
                    ("total_volume_litres", "VOLUME_L"),
                ],
            )
        if args.action == "show":
            return _one(exhibits.exhibit_summary(store, args.code))
        if args.action == "status":
            return _one(
                exhibits.set_exhibit_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "tank":
        if args.action == "create":
            return _one(
                tanks.create_tank(
                    store,
                    actor,
                    code=args.code,
                    exhibit_code=args.exhibit,
                    name=args.name,
                    volume_litres=args.volume_litres,
                    salinity_class=args.salinity_class,
                    temp_min_c=args.temp_min_c,
                    temp_max_c=args.temp_max_c,
                    bioload_capacity_kg=args.bioload_capacity_kg,
                    status=args.status,
                    commissioned_on=args.commissioned_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                tanks.list_tanks(
                    store,
                    exhibit_code=args.exhibit,
                    status=args.status,
                    salinity_class=args.salinity_class,
                ),
                [
                    ("code", "CODE"),
                    ("exhibit_code", "EXHIBIT"),
                    ("name", "NAME"),
                    ("salinity_class", "CLASS"),
                    ("volume_litres", "VOLUME_L"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(tanks.tank_summary(store, args.code))
        if args.action == "status":
            return _one(
                tanks.set_tank_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "species":
        if args.action == "create":
            return _one(
                species.create_species(
                    store,
                    actor,
                    code=args.code,
                    common_name=args.common_name,
                    scientific_name=args.scientific_name,
                    salinity_class=args.salinity_class,
                    temp_min_c=args.temp_min_c,
                    temp_max_c=args.temp_max_c,
                    ph_min=args.ph_min,
                    ph_max=args.ph_max,
                    salinity_min_ppt=args.salinity_min_ppt,
                    salinity_max_ppt=args.salinity_max_ppt,
                    diet=args.diet,
                    temperament=args.temperament,
                    adult_size_cm=args.adult_size_cm,
                    conservation_status=args.conservation_status,
                    min_group_size=args.min_group_size,
                    bioload_kg=args.bioload_kg,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                species.list_species(
                    store,
                    salinity_class=args.salinity_class,
                    conservation_status=args.conservation_status,
                ),
                [
                    ("code", "CODE"),
                    ("common_name", "COMMON"),
                    ("scientific_name", "SCIENTIFIC"),
                    ("salinity_class", "CLASS"),
                    ("diet", "DIET"),
                    ("conservation_status", "CONSERVATION"),
                ],
            )
        if args.action == "show":
            row = species.get_species(store, args.code)
            row["incompatible_with"] = species.incompatibilities(store, args.code)
            return _one(row)
        if args.action == "incompatible":
            return _one(
                species.add_incompatibility(
                    store, actor, args.species_a, args.species_b, reason=args.reason
                )
            )
        if args.action == "compatible":
            return _one(
                species.remove_incompatibility(
                    store, actor, args.species_a, args.species_b
                )
            )
    if command == "specimen":
        if args.action == "create":
            return _one(
                specimens.create_specimen(
                    store,
                    actor,
                    code=args.code,
                    species_code=args.species,
                    tank_code=args.tank,
                    quantity=args.quantity,
                    name=args.name,
                    sex=args.sex,
                    life_stage=args.life_stage,
                    acquired_on=args.acquired_on,
                    source=args.source,
                    notes=args.notes,
                    quarantine_days=args.quarantine_days,
                )
            )
        if args.action == "list":
            return _rows(
                specimens.list_specimens(
                    store,
                    tank_code=args.tank,
                    species_code=args.species,
                    status=args.status,
                ),
                [
                    ("code", "CODE"),
                    ("species_code", "SPECIES"),
                    ("common_name", "COMMON"),
                    ("tank_code", "TANK"),
                    ("quantity", "QTY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(specimens.specimen_history(store, args.code))
        if args.action == "transfer":
            return _one(
                specimens.transfer_specimen(
                    store, actor, args.code, args.to, reason=args.reason
                )
            )
        if args.action == "death":
            return _one(
                specimens.record_death(
                    store,
                    actor,
                    args.code,
                    quantity=args.quantity,
                    died_on=args.died_on,
                    cause=args.cause,
                    necropsy=args.necropsy,
                )
            )
    if command == "quarantine":
        if args.action == "list":
            return _rows(
                quarantine.list_cases(store, status=args.status),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("tank_code", "TANK"),
                    ("intake_on", "INTAKE"),
                    ("status", "STATUS"),
                    ("earliest_clearance_on", "CLEAR_FROM"),
                    ("days_remaining", "DAYS_LEFT"),
                ],
            )
        if args.action == "symptoms":
            return _one(
                quarantine.record_symptoms(store, actor, args.specimen, args.symptoms)
            )
        if args.action == "clear":
            return _one(
                quarantine.clear_case(
                    store,
                    actor,
                    args.specimen,
                    cleared_on=args.cleared_on,
                    notes=args.notes,
                )
            )
        if args.action == "release":
            return _one(
                quarantine.release_case(
                    store,
                    actor,
                    args.specimen,
                    args.to,
                    released_on=args.released_on,
                )
            )
        if args.action == "reject":
            return _one(
                quarantine.reject_case(store, actor, args.specimen, reason=args.reason)
            )
    if command == "water":
        if args.action == "record":
            return _one(
                water.record_test(
                    store,
                    actor,
                    args.tank,
                    tested_on=args.tested_on,
                    notes=args.notes,
                    temperature=args.temperature,
                    ph=args.ph,
                    ammonia=args.ammonia,
                    nitrite=args.nitrite,
                    nitrate=args.nitrate,
                    salinity=args.salinity,
                    alkalinity=args.alkalinity,
                    calcium=args.calcium,
                    dissolved_oxygen=args.dissolved_oxygen,
                )
            )
        if args.action == "list":
            return _rows(
                water.list_tests(store, args.tank, limit=args.limit),
                [
                    ("id", "ID"),
                    ("tested_at", "TESTED"),
                    ("tester", "TESTER"),
                    ("temperature_c", "TEMP_C"),
                    ("ph", "PH"),
                    ("ammonia_mg_l", "NH3"),
                    ("nitrite_mg_l", "NO2"),
                    ("nitrate_mg_l", "NO3"),
                    ("salinity_ppt", "SAL_PPT"),
                ],
            )
        if args.action == "alerts":
            return _rows(
                water.list_alerts(
                    store,
                    tank_code=args.tank,
                    status=args.status,
                    severity=args.severity,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("parameter", "PARAM"),
                    ("value", "VALUE"),
                    ("severity", "SEVERITY"),
                    ("species_code", "SPECIES"),
                    ("status", "STATUS"),
                    ("message", "MESSAGE"),
                ],
            )
        if args.action == "ack":
            return _one(water.acknowledge_alert(store, actor, args.alert_id))
        if args.action == "resolve":
            return _one(
                water.resolve_alert(
                    store, actor, args.alert_id, resolution=args.resolution
                )
            )
        if args.action == "trend":
            return _one(water.trend(store, args.tank, args.parameter, days=args.days))
        if args.action == "due":
            return _rows(
                water.due_tests(store),
                [
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("last_tested_on", "LAST_TEST"),
                    ("days_since_test", "DAYS_SINCE"),
                    ("interval_days", "INTERVAL_D"),
                ],
            )
    if command == "feed":
        if args.action == "create":
            return _one(
                feeding.create_feed(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    stock_grams=args.stock_grams,
                    reorder_grams=args.reorder_grams,
                    expires_on=args.expires_on,
                    supplier=args.supplier,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                feeding.list_feeds(store, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("stock_grams", "STOCK_G"),
                    ("reorder_grams", "REORDER_G"),
                    ("expires_on", "EXPIRES"),
                    ("low_stock", "LOW"),
                ],
            )
        if args.action == "restock":
            return _one(
                feeding.restock_feed(
                    store,
                    actor,
                    args.code,
                    grams=args.grams,
                    expires_on=args.expires_on,
                    supplier=args.supplier,
                )
            )
        if args.action == "stock-report":
            return _one(feeding.stock_report(store))
    if command == "feeding":
        if args.action == "plan":
            return _one(
                feeding.create_plan(
                    store,
                    actor,
                    tank_code=args.tank,
                    feed_code=args.feed,
                    ration_grams=args.ration_grams,
                    interval_days=args.interval_days,
                    specimen_code=args.specimen,
                    starts_on=args.starts_on,
                    notes=args.notes,
                )
            )
        if args.action == "plans":
            return _rows(
                feeding.list_plans(store, tank_code=args.tank, status=args.status),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("specimen_code", "SPECIMEN"),
                    ("feed_code", "FEED"),
                    ("ration_grams", "RATION_G"),
                    ("interval_days", "EVERY_D"),
                    ("status", "STATUS"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "status":
            return _one(
                feeding.set_plan_status(
                    store, actor, args.plan_id, args.new_status, reason=args.reason
                )
            )
        if args.action == "record":
            return _one(
                feeding.record_feeding(
                    store,
                    actor,
                    args.plan_id,
                    grams=args.grams,
                    fed_on=args.fed_on,
                    notes=args.notes,
                )
            )
        if args.action == "due":
            return _rows(
                feeding.due_plans(store),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("feed_code", "FEED"),
                    ("ration_grams", "RATION_G"),
                    ("next_due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                    ("stock_covers_ration", "STOCK_OK"),
                ],
            )
        if args.action == "history":
            return _rows(
                feeding.feeding_history(store, tank_code=args.tank, limit=args.limit),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("feed_code", "FEED"),
                    ("grams", "GRAMS"),
                    ("fed_on", "FED_ON"),
                    ("fed_by", "BY"),
                    ("deviation_percent", "DEV_%"),
                ],
            )
        if args.action == "suggest":
            return _one(feeding.suggested_ration_grams(store, args.tank))

    if command == "medication":
        if args.action == "create":
            return _one(
                health.create_medication(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    unit=args.unit,
                    stock_amount=args.stock,
                    reorder_amount=args.reorder,
                    expires_on=args.expires_on,
                    withdrawal_days=args.withdrawal_days,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                health.list_medications(store),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("unit", "UNIT"),
                    ("stock_amount", "STOCK"),
                    ("expires_on", "EXPIRES"),
                    ("low_stock", "LOW"),
                ],
            )
        if args.action == "restock":
            return _one(
                health.restock_medication(
                    store,
                    actor,
                    args.code,
                    amount=args.amount,
                    expires_on=args.expires_on,
                )
            )
    if command == "health-check":
        if args.action == "record":
            return _one(
                health.record_check(
                    store,
                    actor,
                    args.specimen,
                    condition=args.condition,
                    kind=args.kind,
                    checked_on=args.checked_on,
                    weight_kg=args.weight_kg,
                    length_cm=args.length_cm,
                    findings=args.findings,
                    next_check_days=args.next_check_days,
                )
            )
        if args.action == "list":
            return _rows(
                health.list_checks(store, args.specimen),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("condition", "CONDITION"),
                    ("checked_on", "CHECKED"),
                    ("weight_kg", "KG"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "due":
            return _rows(
                health.checks_due(store),
                [
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("tank_code", "TANK"),
                    ("last_condition", "LAST"),
                    ("next_due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                    ("never_checked", "NEVER"),
                ],
            )
        if args.action == "summary":
            return _one(health.specimen_health_summary(store, args.specimen))
        if args.action == "prescribe":
            return _one(
                health.prescribe(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    medication_code=args.medication,
                    dose_basis=args.dose_basis,
                    dose_rate=args.dose_rate,
                    interval_days=args.interval_days,
                    total_doses=args.total_doses,
                    starts_on=args.starts_on,
                    diagnosis=args.diagnosis,
                    notes=args.notes,
                )
            )
        if args.action == "courses":
            return _rows(
                health.list_courses(
                    store, specimen_code=args.specimen, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("medication_code", "MED"),
                    ("dose_amount", "DOSE"),
                    ("doses_given", "GIVEN"),
                    ("total_doses", "TOTAL"),
                    ("status", "STATUS"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "administer":
            return _one(
                health.administer(
                    store,
                    actor,
                    args.course_id,
                    given_on=args.given_on,
                    notes=args.notes,
                )
            )
        if args.action == "stop":
            return _one(
                health.stop_course(store, actor, args.course_id, reason=args.reason)
            )
        if args.action == "doses-due":
            return _rows(
                health.doses_due(store),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("medication_code", "MED"),
                    ("dose_amount", "DOSE"),
                    ("next_due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )

    if command == "equipment":
        if args.action == "create":
            return _one(
                equipment.create_equipment(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    tank_code=args.tank,
                    exhibit_code=args.exhibit,
                    manufacturer=args.manufacturer,
                    model=args.model,
                    installed_on=args.installed_on,
                    maintenance_interval_days=args.maintenance_interval_days,
                    critical=args.critical,
                    purchase_cost=args.purchase_cost,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                equipment.list_equipment(
                    store, tank_code=args.tank, status=args.status, kind=args.kind
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("critical", "CRITICAL"),
                    ("next_maintenance_on", "MAINT_DUE"),
                ],
            )
        if args.action == "show":
            return _one(equipment.equipment_summary(store, args.code))
        if args.action == "status":
            return _one(
                equipment.set_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
        if args.action == "reading":
            return _one(
                equipment.record_reading(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    value=args.value,
                    expected_min=args.expected_min,
                    expected_max=args.expected_max,
                    read_on=args.read_on,
                    notes=args.notes,
                )
            )
        if args.action == "readings":
            return _rows(
                equipment.list_readings(store, args.code, kind=args.kind),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("value", "VALUE"),
                    ("expected_min", "MIN"),
                    ("expected_max", "MAX"),
                    ("in_band", "IN_BAND"),
                    ("read_on", "READ_ON"),
                ],
            )
        if args.action == "maintain":
            return _one(
                equipment.record_maintenance(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    done_on=args.done_on,
                    cost=args.cost,
                    downtime_hours=args.downtime_hours,
                    notes=args.notes,
                    return_to_service=not args.no_return,
                )
            )
        if args.action == "history":
            return _rows(
                equipment.maintenance_history(store, args.code),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("done_on", "DONE"),
                    ("done_by", "BY"),
                    ("cost", "COST"),
                    ("downtime_hours", "DOWNTIME_H"),
                ],
            )
        if args.action == "due":
            return _rows(
                equipment.maintenance_due(store),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("critical", "CRITICAL"),
                    ("next_maintenance_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )
        if args.action == "risk":
            return _one(equipment.tank_risk_report(store))

    if command == "ticket-type":
        if args.action == "create":
            return _one(
                visitors.create_ticket_type(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    category=args.category,
                    price=args.price,
                    valid_days=args.valid_days,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                visitors.list_ticket_types(
                    store, status=args.status, category=args.category
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("category", "CATEGORY"),
                    ("price", "PRICE"),
                    ("valid_days", "VALID_D"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(visitors.ticket_type_summary(store, args.code))
        if args.action == "status":
            return _one(
                visitors.set_ticket_type_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "price":
            return _one(
                visitors.update_ticket_price(
                    store,
                    actor,
                    args.code,
                    price=args.price,
                    reason=args.reason,
                )
            )
    if command == "membership-plan":
        if args.action == "create":
            return _one(
                visitors.create_plan(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    price=args.price,
                    duration_days=args.duration_days,
                    max_household=args.max_household,
                    guest_passes=args.guest_passes,
                    ticket_discount_percent=args.ticket_discount_percent,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                visitors.list_plans(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("price", "PRICE"),
                    ("duration_days", "DAYS"),
                    ("max_household", "HOUSEHOLD"),
                    ("guest_passes", "GUEST_PASSES"),
                    ("ticket_discount_percent", "DISCOUNT_%"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(visitors.plan_summary(store, args.code))
        if args.action == "status":
            return _one(
                visitors.set_plan_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
    if command == "member":
        if args.action == "join":
            return _one(
                visitors.join_member(
                    store,
                    actor,
                    code=args.code,
                    plan_code=args.plan,
                    name=args.name,
                    email=args.email,
                    household_size=args.household_size,
                    joined_on=args.joined_on,
                    method=args.method,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                visitors.list_members(
                    store,
                    status=args.status,
                    plan_code=args.plan,
                    expiring_within_days=args.expiring_within_days,
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("plan_code", "PLAN"),
                    ("household_size", "HOUSEHOLD"),
                    ("expires_on", "EXPIRES"),
                    ("status", "STATUS"),
                    ("guest_passes_remaining", "GUEST_PASSES"),
                ],
            )
        if args.action == "show":
            return _one(visitors.member_summary(store, args.code))
        if args.action == "renew":
            return _one(
                visitors.renew_member(
                    store,
                    actor,
                    args.code,
                    renewed_on=args.renewed_on,
                    plan_code=args.plan,
                    method=args.method,
                )
            )
        if args.action == "status":
            return _one(
                visitors.set_member_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "lapse-expired":
            return _one(visitors.lapse_expired_members(store, actor, on=args.on))
        if args.action == "admit":
            return _one(
                visitors.admit_member(
                    store,
                    actor,
                    args.code,
                    party_size=args.party_size,
                    admitted_on_date=args.on,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
    if command == "ticket":
        if args.action == "sell":
            return _one(
                visitors.sell_tickets(
                    store,
                    actor,
                    ticket_type_code=args.ticket_type,
                    quantity=args.quantity,
                    sold_on=args.sold_on,
                    valid_from=args.valid_from,
                    channel=args.channel,
                    buyer_name=args.buyer_name,
                    member_code=args.member,
                    method=args.method,
                )
            )
        if args.action == "list":
            return _rows(
                visitors.list_sales(
                    store,
                    status=args.status,
                    sold_from=args.sold_from,
                    sold_to=args.sold_to,
                    member_code=args.member,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("ticket_type_code", "TYPE"),
                    ("quantity", "QTY"),
                    ("remaining_quantity", "LEFT"),
                    ("total", "TOTAL"),
                    ("valid_from", "FROM"),
                    ("valid_until", "UNTIL"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(visitors.sale_summary(store, args.sale_id))
        if args.action == "admit":
            return _one(
                visitors.admit_ticket(
                    store,
                    actor,
                    args.sale_id,
                    party_size=args.party_size,
                    admitted_on_date=args.on,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
        if args.action == "refund":
            return _one(
                visitors.refund_sale(
                    store,
                    actor,
                    args.sale_id,
                    refunded_on=args.on,
                    reason=args.reason,
                    method=args.method,
                )
            )
    if command == "group":
        if args.action == "create":
            return _one(
                groups.create_group(
                    store,
                    actor,
                    code=args.code,
                    organisation=args.organisation,
                    visit_on=args.visit_on,
                    adults=args.adults,
                    children=args.children,
                    adult_price=args.adult_price,
                    child_price=args.child_price,
                    contact_name=args.contact_name,
                    contact_email=args.contact_email,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                groups.list_groups(
                    store,
                    status=args.status,
                    visit_from=args.visit_from,
                    visit_to=args.visit_to,
                ),
                [
                    ("code", "CODE"),
                    ("organisation", "ORG"),
                    ("visit_on", "VISIT"),
                    ("party_size", "PARTY"),
                    ("total", "TOTAL"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(groups.group_summary(store, args.code))
        if args.action == "deposit":
            return _one(
                groups.pay_group_deposit(
                    store,
                    actor,
                    args.code,
                    amount=args.amount,
                    paid_on=args.paid_on,
                    method=args.method,
                )
            )
        if args.action == "status":
            return _one(
                groups.set_group_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    on=args.on,
                    actual_party_size=args.actual_party_size,
                    reason=args.reason,
                )
            )
    if command == "visitor":
        if args.action == "summary":
            return _one(visitors.admissions_summary(store, on=args.on))
        if args.action == "admissions":
            return _rows(
                visitors.list_admissions(
                    store, on=args.on, kind=args.kind, limit=args.limit
                ),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("party_size", "PARTY"),
                    ("admitted_on", "ON"),
                    ("member_code", "MEMBER"),
                    ("group_code", "GROUP"),
                    ("sale_id", "SALE"),
                ],
            )
        if args.action == "comp":
            return _one(
                visitors.admit_comp(
                    store,
                    actor,
                    party_size=args.party_size,
                    admitted_on_date=args.on,
                    reason=args.reason,
                    exhibit_code=args.exhibit,
                )
            )
        if args.action == "revenue":
            return _one(
                visitors.revenue_report(
                    store, date_from=args.date_from, date_to=args.date_to
                )
            )
        if args.action == "payments":
            return _rows(
                visitors.list_payments(store, kind=args.kind, limit=args.limit),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("amount", "AMOUNT"),
                    ("reference", "REF"),
                    ("paid_on", "ON"),
                    ("method", "METHOD"),
                ],
            )

    if command == "event":
        if args.action in ("create", "series"):
            kwargs = dict(
                title=args.title,
                kind=args.kind,
                event_date=args.event_date,
                start_time=args.start_time,
                duration_minutes=args.duration_minutes,
                capacity=args.capacity,
                price=args.price,
                member_price=args.member_price,
                exhibit_code=args.exhibit,
                tank_code=args.tank,
                presenter=args.presenter,
                min_age=args.min_age,
                description=args.description,
            )
            if args.action == "create":
                return _one(events.create_event(store, actor, code=args.code, **kwargs))
            return _one(
                events.create_series(
                    store,
                    actor,
                    code_prefix=args.code_prefix,
                    occurrences=args.occurrences,
                    interval_days=args.interval_days,
                    **kwargs,
                )
            )
        if args.action == "list":
            return _rows(
                events.list_events(
                    store,
                    status=args.status,
                    kind=args.kind,
                    exhibit_code=args.exhibit,
                    presenter=args.presenter,
                    date_from=args.date_from,
                    date_to=args.date_to,
                ),
                [
                    ("code", "CODE"),
                    ("title", "TITLE"),
                    ("kind", "KIND"),
                    ("event_date", "DATE"),
                    ("start_time", "START"),
                    ("presenter", "PRESENTER"),
                    ("booked_seats", "BOOKED"),
                    ("seats_left", "LEFT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "upcoming":
            return _rows(
                events.upcoming_events(store, on=args.on, days=args.days),
                [
                    ("code", "CODE"),
                    ("title", "TITLE"),
                    ("kind", "KIND"),
                    ("event_date", "DATE"),
                    ("start_time", "START"),
                    ("seats_left", "LEFT"),
                ],
            )
        if args.action == "show":
            return _one(events.event_summary(store, args.code))
        if args.action == "reschedule":
            return _one(
                events.reschedule_event(
                    store,
                    actor,
                    args.code,
                    event_date=args.event_date,
                    start_time=args.start_time,
                    reason=args.reason,
                )
            )
        if args.action == "cancel":
            return _one(
                events.cancel_event(
                    store,
                    actor,
                    args.code,
                    reason=args.reason,
                    cancelled_on=args.on,
                )
            )
        if args.action == "complete":
            return _one(events.complete_event(store, actor, args.code, on=args.on))
        if args.action == "book":
            return _one(
                events.book_event(
                    store,
                    actor,
                    event_code=args.code,
                    party_size=args.party_size,
                    name=args.name,
                    email=args.email,
                    member_code=args.member,
                    booked_on=args.booked_on,
                    allow_waitlist=not args.no_waitlist,
                    method=args.method,
                )
            )
        if args.action == "bookings":
            return _rows(
                events.list_bookings(
                    store,
                    event_code=args.event,
                    status=args.status,
                    member_code=args.member,
                ),
                [
                    ("id", "ID"),
                    ("event_code", "EVENT"),
                    ("party_size", "PARTY"),
                    ("name", "NAME"),
                    ("member_code", "MEMBER"),
                    ("total", "TOTAL"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "cancel-booking":
            return _one(
                events.cancel_booking(
                    store,
                    actor,
                    args.booking_id,
                    cancelled_on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "check-in":
            return _one(
                events.check_in_booking(
                    store,
                    actor,
                    args.booking_id,
                    on=args.on,
                    actual_party_size=args.actual_party_size,
                )
            )
        if args.action == "report":
            return _one(
                events.events_report(
                    store, date_from=args.date_from, date_to=args.date_to
                )
            )

    if command == "breeding":
        if args.action == "group":
            return _one(
                breeding.create_group(
                    store,
                    actor,
                    code=args.code,
                    species_code=args.species,
                    tank_code=args.tank,
                    male_specimen_code=args.male,
                    female_specimen_code=args.female,
                    group_specimen_code=args.group_specimen,
                    rest_days=args.rest_days,
                    started_on=args.started_on,
                    notes=args.notes,
                )
            )
        if args.action == "groups":
            return _rows(
                breeding.list_groups(
                    store,
                    status=args.status,
                    species_code=args.species,
                    tank_code=args.tank,
                ),
                [
                    ("code", "CODE"),
                    ("species_code", "SPECIES"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("last_spawned_on", "LAST_SPAWN"),
                ],
            )
        if args.action == "show":
            return _one(breeding.group_summary(store, args.code))
        if args.action == "status":
            return _one(
                breeding.set_group_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "spawn":
            return _one(
                breeding.record_spawning(
                    store,
                    actor,
                    args.code,
                    spawned_on=args.spawned_on,
                    method=args.method,
                    egg_count=args.egg_count,
                    fertilisation_percent=args.fertilisation_percent,
                    incubation_days=args.incubation_days,
                    notes=args.notes,
                )
            )
        if args.action == "spawnings":
            return _rows(
                breeding.list_spawnings(
                    store, group_code=args.group, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("group_code", "GROUP"),
                    ("species_code", "SPECIES"),
                    ("spawned_on", "SPAWNED"),
                    ("egg_count", "EGGS"),
                    ("expected_hatch_on", "HATCH_BY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "hatch":
            return _one(
                breeding.hatch_spawning(
                    store,
                    actor,
                    args.spawning_id,
                    larval_tank_code=args.larval_tank,
                    initial_count=args.initial_count,
                    hatched_on=args.hatched_on,
                    notes=args.notes,
                )
            )
        if args.action == "fail":
            return _one(
                breeding.fail_spawning(
                    store,
                    actor,
                    args.spawning_id,
                    status=args.status,
                    reason=args.reason,
                )
            )
        if args.action == "overdue-hatches":
            return _rows(
                breeding.overdue_hatches(store),
                [
                    ("id", "ID"),
                    ("group_code", "GROUP"),
                    ("species_code", "SPECIES"),
                    ("expected_hatch_on", "HATCH_BY"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )
        if args.action == "report":
            return _one(breeding.breeding_report(store))
    if command == "cohort":
        if args.action == "list":
            return _rows(
                breeding.list_cohorts(
                    store,
                    stage=args.stage,
                    species_code=args.species,
                    tank_code=args.tank,
                ),
                [
                    ("id", "ID"),
                    ("species_code", "SPECIES"),
                    ("tank_code", "TANK"),
                    ("stage", "STAGE"),
                    ("initial_count", "INITIAL"),
                    ("current_count", "NOW"),
                    ("survival_percent", "SURVIVAL_%"),
                ],
            )
        if args.action == "show":
            return _one(breeding.cohort_summary(store, args.cohort_id))
        if args.action == "advance":
            return _one(
                breeding.advance_cohort(
                    store,
                    actor,
                    args.cohort_id,
                    stage=args.stage,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "adjust":
            return _one(
                breeding.adjust_cohort_count(
                    store,
                    actor,
                    args.cohort_id,
                    kind=args.kind,
                    quantity=args.quantity,
                    on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "graduate":
            return _one(
                breeding.graduate_cohort(
                    store,
                    actor,
                    args.cohort_id,
                    specimen_code=args.specimen,
                    destination_tank_code=args.to,
                    quantity=args.quantity,
                    on=args.on,
                )
            )

    if command == "keeper":
        if args.action == "create":
            return _one(
                keepers.create_keeper(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    role=args.role,
                    hired_on=args.hired_on,
                    dive_cert_level=args.dive_cert_level,
                    dive_cert_expires_on=args.dive_cert_expires_on,
                    first_aid_expires_on=args.first_aid_expires_on,
                    max_weekly_hours=args.max_weekly_hours,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                keepers.list_keepers(store, status=args.status, role=args.role),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("role", "ROLE"),
                    ("status", "STATUS"),
                    ("dive_cert_level", "DIVE_CERT"),
                    ("dive_cert_expires_on", "CERT_EXPIRES"),
                ],
            )
        if args.action == "show":
            return _one(keepers.get_keeper(store, args.code))
        if args.action == "status":
            return _one(
                keepers.set_keeper_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
        if args.action == "renew-dive-cert":
            return _one(
                keepers.renew_dive_cert(
                    store,
                    actor,
                    args.code,
                    level=args.level,
                    expires_on=args.expires_on,
                )
            )
        if args.action == "expiring-certs":
            return _rows(
                keepers.expiring_certs(
                    store, within_days=args.within_days, as_of=args.as_of
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("dive_cert_level", "DIVE_CERT"),
                    ("dive_cert_expires_on", "DIVE_EXPIRES"),
                    ("first_aid_expires_on", "FIRST_AID_EXPIRES"),
                    ("dive_cert_expired", "DIVE_EXPIRED"),
                ],
            )
    if command == "shift":
        if args.action == "schedule":
            return _one(
                keepers.schedule_shift(
                    store,
                    actor,
                    keeper_code=args.keeper,
                    shift_date=args.date,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    kind=args.kind,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                keepers.list_shifts(
                    store,
                    keeper_code=args.keeper,
                    shift_date=args.date,
                    status=args.status,
                ),
                [
                    ("id", "ID"),
                    ("keeper_code", "KEEPER"),
                    ("shift_date", "DATE"),
                    ("starts_at", "START"),
                    ("ends_at", "END"),
                    ("kind", "KIND"),
                    ("exhibit_code", "EXHIBIT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(keepers.get_shift(store, args.shift_id))
        if args.action == "status":
            return _one(
                keepers.set_shift_status(
                    store, actor, args.shift_id, args.new_status, reason=args.reason
                )
            )
        if args.action == "roster":
            result = keepers.roster(store, args.date)
            shifts = result.pop("shifts")
            payload = dict(result)
            payload["shifts"] = shifts
            return payload, key_values(
                [(k, v) for k, v in result.items()]
            ) + "\n" + table(
                shifts,
                [
                    ("id", "ID"),
                    ("keeper_code", "KEEPER"),
                    ("starts_at", "START"),
                    ("ends_at", "END"),
                    ("kind", "KIND"),
                    ("exhibit_code", "EXHIBIT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "hours":
            return _rows(
                keepers.hours_report(store, args.date),
                [
                    ("keeper_code", "KEEPER"),
                    ("name", "NAME"),
                    ("shift_count", "SHIFTS"),
                    ("hours", "HOURS"),
                    ("max_weekly_hours", "MAX"),
                    ("utilisation_percent", "UTIL_%"),
                ],
            )
    if command == "task":
        if args.action == "create":
            return _one(
                keepers.create_task(
                    store,
                    actor,
                    title=args.title,
                    kind=args.kind,
                    priority=args.priority,
                    keeper_code=args.keeper,
                    tank_code=args.tank,
                    exhibit_code=args.exhibit,
                    due_on=args.due_on,
                    due_time=args.due_time,
                    recurrence_days=args.recurrence_days,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                keepers.list_tasks(
                    store,
                    status=args.status,
                    keeper_code=args.keeper,
                    tank_code=args.tank,
                    kind=args.kind,
                ),
                [
                    ("id", "ID"),
                    ("title", "TITLE"),
                    ("kind", "KIND"),
                    ("priority", "PRIORITY"),
                    ("status", "STATUS"),
                    ("keeper_code", "KEEPER"),
                    ("tank_code", "TANK"),
                    ("due_on", "DUE"),
                ],
            )
        if args.action == "overdue":
            return _rows(
                keepers.list_tasks(store, overdue_as_of=args.as_of or today_iso()),
                [
                    ("id", "ID"),
                    ("title", "TITLE"),
                    ("priority", "PRIORITY"),
                    ("status", "STATUS"),
                    ("keeper_code", "KEEPER"),
                    ("due_on", "DUE"),
                ],
            )
        if args.action == "show":
            return _one(keepers.get_task(store, args.task_id))
        if args.action == "assign":
            return _one(keepers.assign_task(store, actor, args.task_id, args.keeper))
        if args.action == "status":
            return _one(
                keepers.set_task_status(
                    store,
                    actor,
                    args.task_id,
                    args.new_status,
                    completed_by=args.completed_by,
                    completed_on=args.completed_on,
                    reason=args.reason,
                )
            )
        if args.action == "workload":
            return _rows(
                keepers.workload_report(store, args.as_of),
                [
                    ("keeper_code", "KEEPER"),
                    ("open_tasks", "OPEN"),
                    ("overdue_tasks", "OVERDUE"),
                    ("high_priority_tasks", "HIGH"),
                    ("blocked_tasks", "BLOCKED"),
                ],
            )
    if command == "dive":
        if args.action == "plan":
            return _one(
                keepers.plan_dive(
                    store,
                    actor,
                    tank_code=args.tank,
                    keeper_code=args.keeper,
                    dive_date=args.date,
                    start_time=args.start_time,
                    duration_minutes=args.duration_minutes,
                    purpose=args.purpose,
                    buddy_code=args.buddy,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                keepers.list_dives(
                    store,
                    tank_code=args.tank,
                    keeper_code=args.keeper,
                    status=args.status,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("keeper_code", "DIVER"),
                    ("buddy_code", "BUDDY"),
                    ("dive_date", "DATE"),
                    ("started_at", "START"),
                    ("duration_minutes", "MINUTES"),
                    ("purpose", "PURPOSE"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(keepers.get_dive(store, args.dive_id))
        if args.action == "complete":
            return _one(
                keepers.complete_dive(
                    store,
                    actor,
                    args.dive_id,
                    visibility_m=args.visibility_m,
                    water_temp_c=args.water_temp_c,
                    findings=args.findings,
                    actual_duration_minutes=args.actual_duration_minutes,
                )
            )
        if args.action == "abort":
            return _one(
                keepers.abort_dive(store, actor, args.dive_id, reason=args.reason)
            )
        if args.action == "report":
            return _rows(
                keepers.dive_report(store, since=args.since),
                [
                    ("tank_code", "TANK"),
                    ("completed", "COMPLETED"),
                    ("aborted", "ABORTED"),
                    ("planned", "PLANNED"),
                    ("hours_underwater", "HOURS"),
                    ("last_dive_on", "LAST_DIVE"),
                ],
            )

    if command == "donor":
        if args.action == "create":
            return _one(
                giving.create_donor(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    email=args.email,
                    phone=args.phone,
                    anonymous=args.anonymous,
                    joined_on=args.joined_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_donors(store, status=args.status, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("recognition_name", "NAME"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("anonymous", "ANON"),
                ],
            )
        if args.action == "show":
            return _one(giving.donor_summary(store, args.code))
        if args.action == "status":
            return _one(
                giving.set_donor_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "campaign":
        if args.action == "create":
            return _one(
                giving.create_campaign(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    goal=args.goal,
                    starts_on=args.starts_on,
                    ends_on=args.ends_on,
                    purpose=args.purpose,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_campaigns(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("status", "STATUS"),
                    ("raised", "RAISED"),
                    ("goal", "GOAL"),
                    ("percent_of_goal", "%_GOAL"),
                    ("ends_on", "ENDS"),
                ],
            )
        if args.action == "show":
            return _one(giving.campaign_summary(store, args.code))
        if args.action == "status":
            return _one(
                giving.set_campaign_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "donation":
        if args.action == "record":
            return _one(
                giving.record_donation(
                    store,
                    actor,
                    amount=args.amount,
                    donor_code=args.donor,
                    campaign_code=args.campaign,
                    donated_on=args.on,
                    method=args.method,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_donations(
                    store,
                    donor_code=args.donor,
                    campaign_code=args.campaign,
                    kind=args.kind,
                    status=args.status,
                ),
                [
                    ("id", "ID"),
                    ("receipt_number", "RECEIPT"),
                    ("donor_code", "DONOR"),
                    ("campaign_code", "CAMPAIGN"),
                    ("kind", "KIND"),
                    ("amount", "AMOUNT"),
                    ("donated_on", "ON"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(giving.get_donation(store, args.donation_id))
        if args.action == "refund":
            return _one(
                giving.refund_donation(
                    store,
                    actor,
                    args.donation_id,
                    reason=args.reason,
                    on=args.on,
                    method=args.method,
                )
            )
    if command == "pledge":
        if args.action == "create":
            return _one(
                giving.create_pledge(
                    store,
                    actor,
                    donor_code=args.donor,
                    total=args.total,
                    instalment=args.instalment,
                    frequency=args.frequency,
                    campaign_code=args.campaign,
                    starts_on=args.starts_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_pledges(store, donor_code=args.donor, status=args.status),
                [
                    ("id", "ID"),
                    ("donor_code", "DONOR"),
                    ("total_cents", "TOTAL_C"),
                    ("paid_cents", "PAID_C"),
                    ("percent_paid", "%_PAID"),
                    ("frequency", "FREQUENCY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            pledge_row = giving.get_pledge(store, args.pledge_id)
            pledge_row["schedule"] = giving.pledge_schedule(pledge_row)
            return _one(pledge_row)
        if args.action == "pay":
            return _one(
                giving.pay_pledge_instalment(
                    store,
                    actor,
                    args.pledge_id,
                    amount=args.amount,
                    on=args.on,
                    method=args.method,
                )
            )
        if args.action == "status":
            return _one(
                giving.set_pledge_status(
                    store,
                    actor,
                    args.pledge_id,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "overdue":
            return _rows(
                giving.overdue_pledges(store, args.as_of),
                [
                    ("id", "ID"),
                    ("donor_code", "DONOR"),
                    ("expected_cents", "EXPECTED_C"),
                    ("paid_cents", "PAID_C"),
                    ("shortfall", "SHORTFALL"),
                ],
            )
    if command == "sponsorship":
        if args.action == "create":
            return _one(
                giving.create_sponsorship(
                    store,
                    actor,
                    donor_code=args.donor,
                    monthly=args.monthly,
                    specimen_code=args.specimen,
                    tank_code=args.tank,
                    exhibit_code=args.exhibit,
                    term_months=args.term_months,
                    starts_on=args.starts_on,
                    exclusive=args.exclusive,
                    recognition_name_override=args.recognition_name,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                giving.list_sponsorships(
                    store,
                    donor_code=args.donor,
                    status=args.status,
                    due_before=args.due_before,
                ),
                [
                    ("id", "ID"),
                    ("donor_code", "DONOR"),
                    ("target", "TARGET"),
                    ("monthly", "MONTHLY"),
                    ("next_due_on", "NEXT_DUE"),
                    ("ends_on", "ENDS"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(giving.get_sponsorship(store, args.sponsorship_id))
        if args.action == "pay":
            return _one(
                giving.pay_sponsorship(
                    store,
                    actor,
                    args.sponsorship_id,
                    months=args.months,
                    on=args.on,
                    method=args.method,
                )
            )
        if args.action == "renew":
            return _one(
                giving.renew_sponsorship(
                    store,
                    actor,
                    args.sponsorship_id,
                    term_months=args.term_months,
                    on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                giving.cancel_sponsorship(
                    store, actor, args.sponsorship_id, reason=args.reason
                )
            )
        if args.action == "lapse-overdue":
            return _one(
                giving.lapse_overdue_sponsorships(store, actor, as_of=args.as_of)
            )
    if command == "giving":
        if args.action == "report":
            return _one(giving.giving_report(store, since=args.since, until=args.until))

    if command == "permit":
        if args.action == "create":
            return _one(
                compliance.create_permit(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    authority=args.authority,
                    reference_number=args.reference,
                    issued_on=args.issued_on,
                    expires_on=args.expires_on,
                    exhibit_code=args.exhibit,
                    renewal_lead_days=args.renewal_lead_days,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                compliance.list_permits(store, status=args.status, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("authority", "AUTHORITY"),
                    ("expires_on", "EXPIRES"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _one(compliance.get_permit(store, args.code))
        if args.action == "status":
            return _one(
                compliance.set_permit_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
        if args.action == "renew":
            return _one(
                compliance.renew_permit(
                    store,
                    actor,
                    args.code,
                    new_expires_on=args.expires_on,
                    reference_number=args.reference,
                )
            )
        if args.action == "expiring":
            return _rows(
                compliance.expiring_permits(store, args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("expires_on", "EXPIRES"),
                    ("days_left", "DAYS_LEFT"),
                    ("lapsed", "LAPSED"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "expire-lapsed":
            return _one(
                compliance.expire_lapsed_permits(store, actor, as_of=args.as_of)
            )
    if command == "inspection":
        if args.action == "schedule":
            return _one(
                compliance.schedule_inspection(
                    store,
                    actor,
                    kind=args.kind,
                    inspector_name=args.inspector,
                    scheduled_on=args.date,
                    organisation=args.organisation,
                    exhibit_code=args.exhibit,
                    permit_code=args.permit,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                compliance.list_inspections(
                    store,
                    status=args.status,
                    kind=args.kind,
                    due_before=args.due_before,
                ),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("inspector_name", "INSPECTOR"),
                    ("scheduled_on", "DATE"),
                    ("status", "STATUS"),
                    ("result", "RESULT"),
                    ("score_percent", "SCORE"),
                    ("findings_open", "OPEN_FINDINGS"),
                ],
            )
        if args.action == "show":
            return _one(compliance.get_inspection(store, args.inspection_id))
        if args.action == "start":
            return _one(compliance.start_inspection(store, actor, args.inspection_id))
        if args.action == "complete":
            return _one(
                compliance.complete_inspection(
                    store,
                    actor,
                    args.inspection_id,
                    result=args.result,
                    completed_on=args.on,
                    score_percent=args.score,
                    summary=args.summary,
                )
            )
        if args.action == "cancel":
            return _one(
                compliance.cancel_inspection(
                    store, actor, args.inspection_id, reason=args.reason
                )
            )
    if command == "finding":
        if args.action == "add":
            return _one(
                compliance.add_finding(
                    store,
                    actor,
                    args.inspection_id,
                    severity=args.severity,
                    area=args.area,
                    description=args.description,
                    tank_code=args.tank,
                    due_on=args.due_on,
                    raised_on=args.raised_on,
                )
            )
        if args.action == "list":
            return _rows(
                compliance.list_findings(
                    store,
                    status=args.status,
                    severity=args.severity,
                    inspection_id=args.inspection,
                ),
                [
                    ("id", "ID"),
                    ("inspection_id", "INSPECTION"),
                    ("severity", "SEVERITY"),
                    ("area", "AREA"),
                    ("tank_code", "TANK"),
                    ("due_on", "DUE"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "overdue":
            return _rows(
                compliance.list_findings(
                    store, overdue_as_of=args.as_of or today_iso()
                ),
                [
                    ("id", "ID"),
                    ("severity", "SEVERITY"),
                    ("area", "AREA"),
                    ("due_on", "DUE"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )
        if args.action == "show":
            return _one(compliance.get_finding(store, args.finding_id))
        if args.action == "correct":
            return _one(
                compliance.correct_finding(
                    store,
                    actor,
                    args.finding_id,
                    evidence=args.evidence,
                    corrected_by=args.corrected_by,
                    corrected_on=args.on,
                )
            )
        if args.action == "extend":
            return _one(
                compliance.extend_finding(
                    store,
                    actor,
                    args.finding_id,
                    days=args.days,
                    reason=args.reason,
                )
            )
        if args.action == "accept-risk":
            return _one(
                compliance.accept_finding_risk(
                    store, actor, args.finding_id, reason=args.reason
                )
            )
        if args.action == "repeats":
            return _rows(
                compliance.repeat_findings(store),
                [
                    ("area", "AREA"),
                    ("tank_code", "TANK"),
                    ("finding_count", "FINDINGS"),
                    ("inspection_count", "INSPECTIONS"),
                    ("open_count", "OPEN"),
                    ("last_raised_on", "LAST_RAISED"),
                ],
            )
    if command == "compliance":
        if args.action == "status":
            return _one(compliance.compliance_status(store, args.as_of))
        if args.action == "report":
            return _one(compliance.compliance_report(store, args.as_of))
    if command == "product":
        if args.action == "create":
            return _one(
                retail.create_product(
                    store,
                    actor,
                    sku=args.sku,
                    name=args.name,
                    category=args.category,
                    price=args.price,
                    cost=args.cost,
                    stock=args.stock,
                    reorder_level=args.reorder_level,
                    expires_on=args.expires_on,
                    perishable=args.perishable,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                retail.list_products(store, category=args.category, active=args.active),
                [
                    ("sku", "SKU"),
                    ("name", "NAME"),
                    ("category", "CATEGORY"),
                    ("price", "PRICE"),
                    ("stock", "STOCK"),
                    ("reorder_level", "REORDER"),
                    ("expires_on", "EXPIRES"),
                    ("active", "ACTIVE"),
                    ("low_stock", "LOW"),
                ],
            )
        if args.action == "show":
            return _one(retail.get_product(store, args.sku))
        if args.action == "price":
            return _one(
                retail.update_product_price(
                    store, actor, args.sku, price=args.price, cost=args.cost
                )
            )
        if args.action == "restock":
            return _one(
                retail.restock_product(
                    store,
                    actor,
                    args.sku,
                    quantity=args.quantity,
                    reason=args.reason,
                    on=args.on,
                    expires_on=args.expires_on,
                )
            )
        if args.action == "adjust":
            return _one(
                retail.adjust_stock(
                    store,
                    actor,
                    args.sku,
                    delta=args.delta,
                    kind=args.kind,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "deactivate":
            return _one(
                retail.set_product_active(
                    store, actor, args.sku, False, reason=args.reason
                )
            )
        if args.action == "activate":
            return _one(
                retail.set_product_active(
                    store, actor, args.sku, True, reason=args.reason
                )
            )
        if args.action == "adjustments":
            return _rows(
                retail.list_adjustments(
                    store, sku=args.sku, kind=args.kind, limit=args.limit
                ),
                [
                    ("id", "ID"),
                    ("sku", "SKU"),
                    ("kind", "KIND"),
                    ("delta", "DELTA"),
                    ("stock_after", "STOCK_AFTER"),
                    ("value", "VALUE"),
                    ("adjusted_on", "ON"),
                    ("reason", "REASON"),
                ],
            )
    if command == "sale":
        if args.action == "create":
            return _sale(
                retail.create_sale(
                    store,
                    actor,
                    lines=retail.parse_sale_lines(args.lines),
                    sold_on=args.on,
                    member_code=args.member,
                    discount_percent=args.discount_percent,
                    discount_reason=args.discount_reason,
                    method=args.method,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                retail.list_sales(
                    store,
                    status=args.status,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("receipt_number", "RECEIPT"),
                    ("sold_on", "SOLD_ON"),
                    ("units", "UNITS"),
                    ("total", "TOTAL"),
                    ("margin", "MARGIN"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "show":
            return _sale(retail.sale_summary(store, args.sale_id))
        if args.action == "refund":
            return _sale(
                retail.refund_sale(
                    store,
                    actor,
                    args.sale_id,
                    reason=args.reason,
                    lines=(retail.parse_sale_lines(args.lines) if args.lines else None),
                    on=args.on,
                    method=args.method,
                )
            )
    if command == "retail":
        if args.action == "report":
            return _one(
                retail.sales_report(
                    store, date_from=args.date_from, date_to=args.date_to
                )
            )
        if args.action == "low-stock":
            return _rows(
                retail.low_stock(store),
                [
                    ("sku", "SKU"),
                    ("name", "NAME"),
                    ("category", "CATEGORY"),
                    ("stock", "STOCK"),
                    ("reorder_level", "REORDER"),
                ],
            )
        if args.action == "expiring":
            return _one(
                retail.expiring_products(store, days=args.days, as_of=args.as_of)
            )
        if args.action == "waste":
            return _one(
                retail.waste_report(
                    store, date_from=args.date_from, date_to=args.date_to
                )
            )
    if command == "institution":
        if args.action == "create":
            return _one(
                collection.create_institution(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    country=args.country,
                    contact_name=args.contact_name,
                    contact_email=args.contact_email,
                    accreditation_expires_on=args.accreditation_expires_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                collection.list_institutions(store, status=args.status, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("accreditation_expires_on", "ACCREDITED_TO"),
                    ("open_acquisitions", "OPEN_ACQ"),
                    ("open_deaccessions", "OPEN_DEA"),
                ],
            )
        if args.action == "show":
            return _one(collection.get_institution(store, args.code))
        if args.action == "status":
            return _one(
                collection.set_institution_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
    if command == "acquisition":
        if args.action == "propose":
            return _one(
                collection.propose_acquisition(
                    store,
                    actor,
                    species_code=args.species,
                    quantity=args.quantity,
                    source_kind=args.source_kind,
                    institution_code=args.institution,
                    unit_cost=args.unit_cost,
                    transport_cost=args.transport_cost,
                    destination_tank_code=args.destination_tank,
                    quarantine_tank_code=args.quarantine_tank,
                    expected_on=args.expected_on,
                    permit_reference=args.permit_reference,
                    rationale=args.rationale,
                    return_due_on=args.return_due_on,
                    proposed_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                collection.list_acquisitions(
                    store,
                    status=args.status,
                    species_code=args.species,
                    institution_code=args.institution,
                    overdue_as_of=args.overdue_as_of,
                ),
                [
                    ("id", "ID"),
                    ("code", "CODE"),
                    ("species_code", "SPECIES"),
                    ("quantity", "QTY"),
                    ("source_kind", "SOURCE"),
                    ("institution_code", "FROM"),
                    ("status", "STATUS"),
                    ("expected_on", "EXPECTED"),
                    ("total_cost", "TOTAL"),
                ],
            )
        if args.action == "show":
            return _one(collection.get_acquisition(store, args.acquisition_id))
        if args.action in ("approve", "reject"):
            return _one(
                collection.decide_acquisition(
                    store,
                    actor,
                    args.acquisition_id,
                    approve=args.action == "approve",
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "order":
            return _one(
                collection.order_acquisition(
                    store, actor, args.acquisition_id, on=args.on
                )
            )
        if args.action == "ship":
            return _one(
                collection.ship_acquisition(
                    store,
                    actor,
                    args.acquisition_id,
                    on=args.on,
                    expected_on=args.expected_on,
                )
            )
        if args.action == "receive":
            return _one(
                collection.receive_acquisition(
                    store,
                    actor,
                    args.acquisition_id,
                    specimen_code=args.specimen,
                    quarantine_tank_code=args.quarantine_tank,
                    quarantine_days=args.quarantine_days,
                    sex=args.sex,
                    life_stage=args.life_stage,
                    name=args.name,
                    on=args.on,
                )
            )
        if args.action == "complete":
            return _one(
                collection.complete_acquisition(
                    store, actor, args.acquisition_id, on=args.on
                )
            )
        if args.action == "cancel":
            return _one(
                collection.cancel_acquisition(
                    store, actor, args.acquisition_id, reason=args.reason, on=args.on
                )
            )
    if command == "deaccession":
        if args.action == "propose":
            return _one(
                collection.propose_deaccession(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    kind=args.kind,
                    quantity=args.quantity,
                    institution_code=args.institution,
                    reason=args.reason,
                    permit_reference=args.permit_reference,
                    transport_cost=args.transport_cost,
                    scheduled_on=args.scheduled_on,
                    return_due_on=args.return_due_on,
                    proposed_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                collection.list_deaccessions(
                    store,
                    status=args.status,
                    specimen_code=args.specimen,
                    institution_code=args.institution,
                ),
                [
                    ("id", "ID"),
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("quantity", "QTY"),
                    ("kind", "KIND"),
                    ("institution_code", "TO"),
                    ("status", "STATUS"),
                    ("scheduled_on", "SCHEDULED"),
                    ("return_due_on", "RETURN_DUE"),
                ],
            )
        if args.action == "show":
            return _one(collection.get_deaccession(store, args.deaccession_id))
        if args.action in ("approve", "reject"):
            return _one(
                collection.decide_deaccession(
                    store,
                    actor,
                    args.deaccession_id,
                    approve=args.action == "approve",
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "schedule":
            return _one(
                collection.schedule_deaccession(
                    store,
                    actor,
                    args.deaccession_id,
                    scheduled_on=args.scheduled_on,
                    on=args.on,
                )
            )
        if args.action == "depart":
            return _one(
                collection.depart_deaccession(
                    store, actor, args.deaccession_id, on=args.on
                )
            )
        if args.action == "return":
            return _one(
                collection.return_loan(
                    store,
                    actor,
                    args.deaccession_id,
                    quarantine_tank_code=args.quarantine_tank,
                    quarantine_days=args.quarantine_days,
                    on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                collection.cancel_deaccession(
                    store, actor, args.deaccession_id, reason=args.reason, on=args.on
                )
            )
    if command == "collection":
        if args.action == "report":
            return _one(
                collection.collection_report(
                    store,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    as_of=args.as_of,
                )
            )
        if args.action == "overdue-loans":
            return _one(collection.overdue_loans(store, as_of=args.as_of))

    if command == "incident":
        if args.action == "report":
            return _one(
                safety.report_incident(
                    store,
                    actor,
                    kind=args.kind,
                    severity=args.severity,
                    title=args.title,
                    description=args.description,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    specimen_code=args.specimen,
                    equipment_code=args.equipment,
                    occurred_on=args.on,
                    occurred_time=args.time,
                    animals_affected=args.animals_affected,
                    people_affected=args.people_affected,
                    estimated_cost=args.estimated_cost,
                    regulatory=args.regulatory,
                    follow_up_due_on=args.follow_up_due_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                safety.list_incidents(
                    store,
                    status=args.status,
                    kind=args.kind,
                    severity=args.severity,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    open_only=args.open_only,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("occurred_on", "OCCURRED"),
                    ("title", "TITLE"),
                    ("containment_overdue", "CONTAIN_OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(safety.get_incident(store, args.incident_id))
        if args.action == "contain":
            return _one(
                safety.contain_incident(
                    store,
                    actor,
                    args.incident_id,
                    containment=args.containment,
                    on=args.on,
                )
            )
        if args.action == "investigate":
            return _one(
                safety.investigate_incident(
                    store, actor, args.incident_id, note=args.note, on=args.on
                )
            )
        if args.action == "resolve":
            return _one(
                safety.resolve_incident(
                    store,
                    actor,
                    args.incident_id,
                    root_cause=args.root_cause,
                    resolution=args.resolution,
                    estimated_cost=args.estimated_cost,
                    on=args.on,
                )
            )
        if args.action == "regulatory":
            return _one(
                safety.record_regulatory_report(
                    store, actor, args.incident_id, on=args.on
                )
            )
        if args.action == "close":
            return _one(
                safety.close_incident(
                    store, actor, args.incident_id, note=args.note, on=args.on
                )
            )
        if args.action == "action-add":
            return _one(
                safety.add_action(
                    store,
                    actor,
                    args.incident_id,
                    title=args.title,
                    due_on=args.due_on,
                    owner_keeper_code=args.owner_keeper,
                    owner_name=args.owner_name,
                )
            )
        if args.action == "actions":
            return _rows(
                safety.list_actions(
                    store,
                    incident_id=args.incident,
                    status=args.status,
                    owner_keeper_code=args.owner_keeper,
                    overdue_as_of=args.overdue_as_of,
                ),
                [
                    ("id", "ID"),
                    ("incident_code", "INCIDENT"),
                    ("title", "TITLE"),
                    ("owner_name", "OWNER"),
                    ("due_on", "DUE"),
                    ("status", "STATUS"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action in ("action-start", "action-done", "action-cancel"):
            target = {
                "action-start": "in-progress",
                "action-done": "done",
                "action-cancel": "cancelled",
            }[args.action]
            return _one(
                safety.set_action_status(
                    store, actor, args.action_id, target, note=args.note, on=args.on
                )
            )
        if args.action == "overdue":
            return _one(safety.overdue_safety(store, as_of=args.as_of))
    if command == "drill":
        if args.action == "schedule":
            return _one(
                safety.schedule_drill(
                    store,
                    actor,
                    kind=args.kind,
                    scheduled_on=args.on,
                    exhibit_code=args.exhibit,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                safety.list_drills(
                    store, kind=args.kind, status=args.status, exhibit_code=args.exhibit
                ),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("exhibit_code", "EXHIBIT"),
                    ("scheduled_on", "SCHEDULED"),
                    ("status", "STATUS"),
                    ("result", "RESULT"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "show":
            return _one(safety.get_drill(store, args.drill_id))
        if args.action == "complete":
            return _one(
                safety.complete_drill(
                    store,
                    actor,
                    args.drill_id,
                    result=args.result,
                    participants=args.participants,
                    duration_minutes=args.duration_minutes,
                    findings=args.findings,
                    on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                safety.cancel_drill(store, actor, args.drill_id, reason=args.reason)
            )
        if args.action == "compliance":
            return _rows(
                safety.drill_compliance(store, as_of=args.as_of),
                [
                    ("kind", "KIND"),
                    ("cadence_days", "CADENCE_D"),
                    ("last_completed_on", "LAST"),
                    ("last_result", "RESULT"),
                    ("next_due_on", "NEXT_DUE"),
                    ("next_scheduled_on", "SCHEDULED"),
                    ("overdue", "OVERDUE"),
                ],
            )
    if command == "hazard":
        if args.action == "create":
            return _one(
                safety.create_hazard(
                    store,
                    actor,
                    code=args.code,
                    category=args.category,
                    description=args.description,
                    likelihood=args.likelihood,
                    severity=args.severity,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    controls=args.controls,
                    owner_keeper_code=args.owner_keeper,
                    identified_on=args.on,
                    review_due_on=args.review_due_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                safety.list_hazards(
                    store,
                    status=args.status,
                    category=args.category,
                    exhibit_code=args.exhibit,
                    band=args.band,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("category", "CATEGORY"),
                    ("risk_score", "SCORE"),
                    ("risk_band", "BAND"),
                    ("residual_score", "RESIDUAL"),
                    ("status", "STATUS"),
                    ("review_due_on", "REVIEW_DUE"),
                    ("review_overdue", "OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(safety.get_hazard(store, args.code))
        if args.action == "review":
            return _one(
                safety.review_hazard(
                    store,
                    actor,
                    args.code,
                    residual_likelihood=args.residual_likelihood,
                    residual_severity=args.residual_severity,
                    controls=args.controls,
                    on=args.on,
                    review_due_on=args.review_due_on,
                )
            )
        if args.action == "close":
            return _one(
                safety.close_hazard(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
    if command == "safety":
        if args.action == "report":
            return _one(
                safety.safety_report(
                    store,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    as_of=args.as_of,
                )
            )
        if args.action == "overdue":
            return _one(safety.overdue_safety(store, as_of=args.as_of))

    if command == "water-change":
        if args.action == "schedule":
            return _one(
                watercare.create_schedule(
                    store,
                    actor,
                    tank_code=args.tank,
                    percent_change=args.percent,
                    interval_days=args.interval_days,
                    first_due_on=args.first_due_on,
                    source_salinity_ppt=args.source_salinity,
                    source_temp_c=args.source_temp,
                    notes=args.notes,
                )
            )
        if args.action in ("schedules", "due"):
            due = (
                args.due_as_of
                if args.action == "schedules"
                else (args.as_of or today_iso())
            )
            return _rows(
                watercare.list_schedules(
                    store,
                    tank_code=getattr(args, "tank", None),
                    due_as_of=due,
                    active_only=getattr(args, "active_only", False),
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("percent", "PERCENT"),
                    ("interval_days", "EVERY_D"),
                    ("next_due_on", "NEXT_DUE"),
                    ("last_done_on", "LAST_DONE"),
                    ("days_overdue", "OVERDUE_D"),
                    ("active", "ACTIVE"),
                ],
            )
        if args.action in ("activate", "deactivate"):
            return _one(
                watercare.set_schedule_active(
                    store,
                    actor,
                    args.schedule_id,
                    active=args.action == "activate",
                    reason=args.reason,
                )
            )
        if args.action == "calculate":
            return _one(
                watercare.calculate_water_change(
                    store,
                    args.tank,
                    percent_change=args.percent,
                    source_salinity_ppt=args.source_salinity,
                    source_temp_c=args.source_temp,
                    nitrate_mg_l=args.nitrate,
                    salinity_ppt=args.salinity,
                    temperature_c=args.temperature,
                )
            )
        if args.action == "record":
            return _one(
                watercare.record_water_change(
                    store,
                    actor,
                    tank_code=args.tank,
                    percent_change=args.percent,
                    volume_litres=args.volume_litres,
                    kind=args.kind,
                    schedule_id=args.schedule,
                    on=args.on,
                    source_salinity_ppt=args.source_salinity,
                    source_temp_c=args.source_temp,
                    salinity_before_ppt=args.salinity_before,
                    salinity_after_ppt=args.salinity_after,
                    temperature_before_c=args.temperature_before,
                    temperature_after_c=args.temperature_after,
                    nitrate_before_mg_l=args.nitrate_before,
                    reason=args.reason,
                    use_salt_stock=not args.no_salt_stock,
                    notes=args.notes,
                )
            )
        if args.action == "history":
            return _rows(
                watercare.list_water_changes(
                    store,
                    tank_code=args.tank,
                    kind=args.kind,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("performed_on", "ON"),
                    ("kind", "KIND"),
                    ("percent", "PERCENT"),
                    ("volume_litres", "LITRES"),
                    ("salt_kg", "SALT_KG"),
                    ("predicted_nitrate_mg_l", "PRED_NITRATE"),
                ],
            )
    if command == "dosing":
        if args.action == "product-create":
            return _one(
                watercare.create_product(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    parameter=args.parameter,
                    potency=args.potency,
                    unit=args.unit,
                    stock_amount=args.stock,
                    reorder_level=args.reorder_level,
                    expires_on=args.expires_on,
                    notes=args.notes,
                )
            )
        if args.action == "products":
            return _rows(
                watercare.list_products(
                    store, parameter=args.parameter, low_stock_only=args.low_stock
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("parameter", "PARAMETER"),
                    ("potency", "POTENCY"),
                    ("stock_amount", "STOCK"),
                    ("unit", "UNIT"),
                    ("low_stock", "LOW"),
                    ("expires_on", "EXPIRES"),
                ],
            )
        if args.action == "product":
            return _one(watercare.get_product(store, args.code))
        if args.action == "restock":
            return _one(
                watercare.restock_product(
                    store,
                    actor,
                    args.code,
                    amount=args.amount,
                    expires_on=args.expires_on,
                )
            )
        if args.action in ("activate", "deactivate"):
            return _one(
                watercare.set_product_active(
                    store,
                    actor,
                    args.code,
                    active=args.action == "activate",
                    reason=args.reason,
                )
            )
        if args.action == "calculate":
            return _one(
                watercare.calculate_dose(
                    store,
                    args.tank,
                    args.product,
                    current=args.current,
                    target=args.target,
                )
            )
        if args.action == "plan-create":
            return _one(
                watercare.create_plan(
                    store,
                    actor,
                    tank_code=args.tank,
                    product_code=args.product,
                    target_value=args.target,
                    dose_amount=args.dose_amount,
                    interval_days=args.interval_days,
                    first_due_on=args.first_due_on,
                    notes=args.notes,
                )
            )
        if args.action in ("plans", "due"):
            due = (
                args.due_as_of
                if args.action == "plans"
                else (args.as_of or today_iso())
            )
            return _rows(
                watercare.list_plans(
                    store,
                    tank_code=getattr(args, "tank", None),
                    due_as_of=due,
                    active_only=getattr(args, "active_only", False),
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("product_code", "PRODUCT"),
                    ("parameter", "PARAMETER"),
                    ("dose_amount", "DOSE"),
                    ("unit", "UNIT"),
                    ("next_due_on", "NEXT_DUE"),
                    ("days_overdue", "OVERDUE_D"),
                ],
            )
        if args.action in ("plan-activate", "plan-deactivate"):
            return _one(
                watercare.set_plan_active(
                    store,
                    actor,
                    args.plan_id,
                    active=args.action == "plan-activate",
                    reason=args.reason,
                )
            )
        if args.action == "record":
            return _one(
                watercare.record_dose(
                    store,
                    actor,
                    tank_code=args.tank,
                    product_code=args.product,
                    amount=args.amount,
                    plan_id=args.plan,
                    on=args.on,
                    value_before=args.value_before,
                    measured_after=args.measured_after,
                    notes=args.notes,
                )
            )
        if args.action == "history":
            return _rows(
                watercare.list_doses(
                    store,
                    tank_code=args.tank,
                    product_code=args.product,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("product_code", "PRODUCT"),
                    ("dosed_on", "ON"),
                    ("amount", "AMOUNT"),
                    ("expected_change", "EXPECTED_RISE"),
                    ("predicted_value", "PREDICTED"),
                    ("measured_after", "MEASURED"),
                ],
            )
    if command == "salt":
        if args.action == "show":
            return _one(watercare.salt_stock(store))
        if args.action == "restock":
            return _one(
                watercare.restock_salt(
                    store, actor, kg=args.kg, reorder_kg=args.reorder_kg
                )
            )
    if command == "watercare":
        if args.action == "report":
            return _one(
                watercare.watercare_report(
                    store,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    as_of=args.as_of,
                )
            )
    if command == "lighting":
        if args.action == "fixture-create":
            return _one(
                lighting.create_fixture(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    name=args.name,
                    kind=args.kind,
                    wattage=args.wattage,
                    par_at_surface=args.par,
                    kelvin=args.kelvin,
                    installed_on=args.installed_on,
                    lamp_life_hours=args.lamp_life_hours,
                    notes=args.notes,
                )
            )
        if args.action == "fixtures":
            return _rows(
                lighting.list_fixtures(
                    store,
                    tank_code=args.tank,
                    status=args.status,
                    kind=args.kind,
                    lamp_due=args.lamp_due,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("kind", "KIND"),
                    ("wattage", "WATTS"),
                    ("effective_par", "PAR"),
                    ("status", "STATUS"),
                    ("lamp_state", "LAMP"),
                    ("life_used_percent", "LIFE_%"),
                ],
            )
        if args.action == "fixture":
            return _one(lighting.get_fixture(store, args.code))
        if args.action == "fixture-status":
            return _one(
                lighting.set_fixture_status(
                    store, actor, args.code, status=args.status, reason=args.reason
                )
            )
        if args.action == "log-hours":
            return _one(
                lighting.log_fixture_hours(
                    store, actor, args.code, hours=args.hours, on=args.on
                )
            )
        if args.action == "replace-lamp":
            return _one(
                lighting.replace_lamp(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    reason=args.reason,
                    cost_cents=args.cost,
                    notes=args.notes,
                )
            )
        if args.action == "replacements":
            return _rows(
                lighting.list_lamp_replacements(
                    store, fixture_code=args.fixture, limit=args.limit
                ),
                [
                    ("id", "ID"),
                    ("fixture_code", "FIXTURE"),
                    ("replaced_on", "ON"),
                    ("hours_at_replacement", "HOURS"),
                    ("reason", "REASON"),
                    ("cost_cents", "COST_CENTS"),
                ],
            )
        if args.action == "schedule-create":
            return _one(
                lighting.create_schedule(
                    store,
                    actor,
                    tank_code=args.tank,
                    name=args.name,
                    lights_on=args.lights_on,
                    lights_off=args.lights_off,
                    ramp_minutes=args.ramp_minutes,
                    peak_percent=args.peak_percent,
                    moonlight_percent=args.moonlight_percent,
                    seasonal=args.seasonal,
                    activate=not args.no_activate,
                    effective_from=args.effective_from,
                    notes=args.notes,
                )
            )
        if args.action == "schedules":
            return _rows(
                lighting.list_schedules(
                    store, tank_code=args.tank, active_only=args.active_only
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("name", "NAME"),
                    ("lights_on", "ON"),
                    ("lights_off", "OFF"),
                    ("photoperiod_hours", "PHOTO_H"),
                    ("peak_percent", "PEAK_%"),
                    ("active", "ACTIVE"),
                ],
            )
        if args.action in ("schedule-activate", "schedule-deactivate"):
            return _one(
                lighting.set_schedule_active(
                    store,
                    actor,
                    args.schedule_id,
                    active=args.action == "schedule-activate",
                )
            )
        if args.action == "reading":
            return _one(
                lighting.record_reading(
                    store,
                    actor,
                    tank_code=args.tank,
                    par=args.par,
                    fixture_code=args.fixture,
                    depth_cm=args.depth_cm,
                    position=args.position,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "readings":
            return _rows(
                lighting.list_readings(
                    store,
                    tank_code=args.tank,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("measured_on", "ON"),
                    ("par", "PAR"),
                    ("depth_cm", "DEPTH_CM"),
                    ("position", "POSITION"),
                ],
            )
        if args.action == "species-need":
            return _one(
                lighting.set_species_need(
                    store,
                    actor,
                    species_code=args.species,
                    par_min=args.par_min,
                    par_max=args.par_max,
                    photoperiod_min_hours=args.photoperiod_min,
                    photoperiod_max_hours=args.photoperiod_max,
                    notes=args.notes,
                )
            )
        if args.action == "species-needs":
            return _rows(
                lighting.list_species_needs(store),
                [
                    ("species_code", "SPECIES"),
                    ("common_name", "NAME"),
                    ("par_min", "PAR_MIN"),
                    ("par_max", "PAR_MAX"),
                    ("photoperiod_min_hours", "PHOTO_MIN"),
                    ("photoperiod_max_hours", "PHOTO_MAX"),
                ],
            )
        if args.action == "audit":
            return _one(
                lighting.tank_light_audit(
                    store, args.tank, depth_cm=args.depth_cm, on=args.on
                )
            )
        if args.action == "report":
            return _one(lighting.lighting_report(store, as_of=args.as_of))
    if command == "welfare":
        if args.action == "observe":
            return _one(
                welfare.record_observation(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    behavior=args.behavior,
                    duration_minutes=args.duration_minutes,
                    intensity=args.intensity,
                    context=args.context,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "observations":
            return _rows(
                welfare.list_observations(
                    store,
                    specimen_code=args.specimen,
                    behavior=args.behavior,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("observed_on", "ON"),
                    ("behavior", "BEHAVIOR"),
                    ("duration_minutes", "MINUTES"),
                    ("intensity", "INTENSITY"),
                ],
            )
        if args.action == "behavior-summary":
            return _one(
                welfare.behavior_summary(
                    store, args.specimen, days=args.days, as_of=args.as_of
                )
            )
        if args.action == "item-create":
            return _one(
                welfare.create_item(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    tank_code=args.tank,
                    rotation_days=args.rotation_days,
                    introduced_on=args.introduced_on,
                    notes=args.notes,
                )
            )
        if args.action == "items":
            return _rows(
                welfare.list_items(
                    store,
                    tank_code=args.tank,
                    status=args.status,
                    rotation_due=args.rotation_due,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("next_rotation_on", "ROTATE_BY"),
                    ("rotation_due", "DUE"),
                    ("avg_engagement", "ENGAGEMENT"),
                ],
            )
        if args.action == "item-rotate":
            return _one(
                welfare.rotate_item(
                    store, actor, args.code, on=args.on, tank_code=args.tank
                )
            )
        if args.action == "item-status":
            return _one(
                welfare.set_item_status(
                    store, actor, args.code, status=args.status, reason=args.reason
                )
            )
        if args.action == "session":
            return _one(
                welfare.record_session(
                    store,
                    actor,
                    item_code=args.item,
                    engagement=args.engagement,
                    specimen_code=args.specimen,
                    tank_code=args.tank,
                    duration_minutes=args.duration_minutes,
                    outcome=args.outcome,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "sessions":
            return _rows(
                welfare.list_sessions(
                    store,
                    item_code=args.item,
                    specimen_code=args.specimen,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("item_code", "ITEM"),
                    ("specimen_code", "SPECIMEN"),
                    ("session_on", "ON"),
                    ("engagement", "ENGAGEMENT"),
                    ("outcome", "OUTCOME"),
                ],
            )
        if args.action == "assess":
            return _one(
                welfare.assess_welfare(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    nutrition=args.nutrition,
                    environment=args.environment,
                    health=args.health,
                    behavior=args.behavior,
                    mental_state=args.mental_state,
                    on=args.on,
                    notes=args.notes,
                    action_owner=args.owner,
                )
            )
        if args.action == "assessments":
            return _rows(
                welfare.list_assessments(
                    store,
                    specimen_code=args.specimen,
                    grade=args.grade,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("assessed_on", "ON"),
                    ("overall", "OVERALL"),
                    ("grade", "GRADE"),
                    ("next_due_on", "NEXT_DUE"),
                ],
            )
        if args.action == "overdue-assessments":
            return _rows(
                welfare.overdue_assessments(store, as_of=args.as_of),
                [
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("last_grade", "GRADE"),
                    ("next_due_on", "NEXT_DUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "action-add":
            return _one(
                welfare.add_action(
                    store,
                    actor,
                    specimen_code=args.specimen,
                    title=args.title,
                    due_on=args.due_on,
                    owner=args.owner,
                    notes=args.notes,
                )
            )
        if args.action == "actions":
            return _rows(
                welfare.list_actions(
                    store,
                    specimen_code=args.specimen,
                    status=args.status,
                    overdue_only=args.overdue_only,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("title", "TITLE"),
                    ("owner", "OWNER"),
                    ("due_on", "DUE"),
                    ("status", "STATUS"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action in ("action-done", "action-cancel"):
            return _one(
                welfare.set_action_status(
                    store,
                    actor,
                    args.action_id,
                    status="done" if args.action == "action-done" else "cancelled",
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "report":
            return _one(welfare.welfare_report(store, as_of=args.as_of, days=args.days))
    if command == "utility":
        if args.action == "meter-create":
            return _one(
                utilities.create_meter(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    unit=args.unit,
                    exhibit_code=args.exhibit,
                    tariff_cents_per_unit=args.tariff_cents,
                    emission_kg_per_unit=args.emission_kg,
                    dial_digits=args.dial_digits,
                    installed_on=args.installed_on,
                    initial_reading=args.initial_reading,
                    notes=args.notes,
                )
            )
        if args.action == "meters":
            return _rows(
                utilities.list_meters(
                    store,
                    kind=args.kind,
                    status=args.status,
                    exhibit_code=args.exhibit,
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("unit", "UNIT"),
                    ("exhibit_code", "EXHIBIT"),
                    ("status", "STATUS"),
                    ("last_reading_value", "LAST_VALUE"),
                    ("last_reading_on", "LAST_ON"),
                ],
            )
        if args.action == "meter":
            return _one(utilities.get_meter(store, args.code))
        if args.action == "meter-status":
            return _one(
                utilities.set_meter_status(
                    store, actor, args.code, status=args.status, reason=args.reason
                )
            )
        if args.action == "tariff":
            return _one(
                utilities.set_tariff(
                    store,
                    actor,
                    args.code,
                    tariff_cents_per_unit=args.tariff_cents,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "reading":
            return _one(
                utilities.record_reading(
                    store,
                    actor,
                    meter_code=args.meter,
                    value=args.value,
                    on=args.on,
                    estimated=args.estimated,
                    baseline=args.baseline,
                    notes=args.notes,
                )
            )
        if args.action == "readings":
            return _rows(
                utilities.list_readings(
                    store,
                    meter_code=args.meter,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("meter_code", "METER"),
                    ("read_on", "ON"),
                    ("value", "VALUE"),
                    ("consumption", "USED"),
                    ("cost_cents", "COST_CENTS"),
                    ("co2_kg", "CO2_KG"),
                ],
            )
        if args.action == "anomaly":
            return _one(utilities.anomaly_check(store, args.meter))
        if args.action == "budget-set":
            return _one(
                utilities.set_budget(
                    store,
                    actor,
                    kind=args.kind,
                    year_month=args.month,
                    budget_cents=args.budget,
                    budget_units=args.budget_units,
                    notes=args.notes,
                )
            )
        if args.action == "budget-status":
            return _one(utilities.budget_status(store, args.month))
        if args.action == "consumption":
            return _one(
                utilities.consumption_report(
                    store, date_from=args.date_from, date_to=args.date_to
                )
            )
        if args.action == "report":
            return _one(utilities.utilities_report(store, year_month=args.month))
    if command == "air":
        if args.action == "zone-create":
            return _one(
                air.create_zone(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    exhibit_code=args.exhibit,
                    volume_m3=args.volume_m3,
                    temp_min_c=args.temp_min_c,
                    temp_max_c=args.temp_max_c,
                    rh_min_pct=args.rh_min,
                    rh_max_pct=args.rh_max,
                    co2_max_ppm=args.co2_max,
                    ammonia_max_ppm=args.ammonia_max,
                    ach_target=args.ach_target,
                    notes=args.notes,
                )
            )
        if args.action == "zones":
            return _rows(
                air.list_zones(store, kind=args.kind, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("exhibit_code", "EXHIBIT"),
                    ("status", "STATUS"),
                    ("open_alerts", "OPEN_ALERTS"),
                ],
            )
        if args.action == "zone":
            return _one(air.get_zone(store, args.code))
        if args.action == "zone-status":
            return _one(
                air.set_zone_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "unit-create":
            return _one(
                air.create_unit(
                    store,
                    actor,
                    code=args.code,
                    zone_code=args.zone,
                    name=args.name,
                    kind=args.kind,
                    airflow_m3h=args.airflow_m3h,
                    capacity_kw=args.capacity_kw,
                    filter_grade=args.filter_grade,
                    filter_interval_days=args.filter_interval_days,
                    installed_on=args.installed_on,
                    notes=args.notes,
                )
            )
        if args.action == "units":
            return _rows(
                air.list_units(store, zone_code=args.zone, status=args.status),
                [
                    ("code", "CODE"),
                    ("zone_code", "ZONE"),
                    ("kind", "KIND"),
                    ("airflow_m3h", "AIRFLOW"),
                    ("status", "STATUS"),
                    ("filter_installed_on", "FILTER_ON"),
                ],
            )
        if args.action == "unit-status":
            return _one(
                air.set_unit_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "reading":
            return _one(
                air.record_reading(
                    store,
                    actor,
                    args.zone,
                    temperature_c=args.temperature,
                    rh_pct=args.rh,
                    co2_ppm=args.co2,
                    ammonia_ppm=args.ammonia,
                    read_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "readings":
            return _rows(
                air.list_readings(
                    store,
                    zone_code=args.zone,
                    date_from=args.date_from,
                    date_to=args.date_to,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("zone_code", "ZONE"),
                    ("read_on", "ON"),
                    ("temperature_c", "TEMP_C"),
                    ("rh_pct", "RH"),
                    ("co2_ppm", "CO2"),
                    ("dew_point_c", "DEW_C"),
                ],
            )
        if args.action == "alerts":
            return _rows(
                air.list_alerts(store, zone_code=args.zone, status=args.status),
                [
                    ("id", "ID"),
                    ("zone_code", "ZONE"),
                    ("parameter", "PARAM"),
                    ("value", "VALUE"),
                    ("limit_value", "LIMIT"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "alert-ack":
            return _one(air.acknowledge_alert(store, actor, args.alert_id))
        if args.action == "alert-resolve":
            return _one(
                air.resolve_alert(
                    store, actor, args.alert_id, resolution=args.resolution
                )
            )
        if args.action == "audit":
            return _one(air.zone_audit(store, args.zone, as_of=args.as_of))
        if args.action == "filters-due":
            return _rows(
                air.filters_due(store, as_of=args.as_of, within_days=args.within_days),
                [
                    ("code", "CODE"),
                    ("zone_code", "ZONE"),
                    ("kind", "KIND"),
                    ("filter_installed_on", "FILTER_ON"),
                    ("days_left", "DAYS_LEFT"),
                ],
            )
        if args.action == "filter-change":
            return _one(
                air.change_filter(
                    store,
                    actor,
                    args.code,
                    changed_on=args.on,
                    cost=args.cost,
                    notes=args.notes,
                )
            )
        if args.action == "report":
            return _one(air.air_report(store, as_of=args.as_of, days=args.days))
    if command == "effluent":
        if args.action == "point-create":
            return _one(
                effluent.create_point(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    permit_ref=args.permit_ref,
                    max_daily_litres=args.max_daily_litres,
                    ph_min=args.ph_min,
                    ph_max=args.ph_max,
                    bod_max_mg_l=args.bod_max,
                    tss_max_mg_l=args.tss_max,
                    ammonia_max_mg_l=args.ammonia_max,
                    chlorine_max_mg_l=args.chlorine_max,
                    temp_max_c=args.temp_max,
                    notes=args.notes,
                )
            )
        if args.action == "points":
            return _rows(
                effluent.list_points(store, kind=args.kind, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("max_daily_litres", "DAILY_CAP_L"),
                    ("open_exceedances", "OPEN_EXCEED"),
                ],
            )
        if args.action == "point":
            return _one(effluent.get_point(store, args.code))
        if args.action == "point-status":
            return _one(
                effluent.set_point_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "test":
            return _one(
                effluent.record_test(
                    store,
                    actor,
                    args.point,
                    ph=args.ph,
                    bod_mg_l=args.bod,
                    tss_mg_l=args.tss,
                    ammonia_mg_l=args.ammonia,
                    chlorine_mg_l=args.chlorine,
                    temperature_c=args.temperature,
                    tested_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "tests":
            return _rows(
                effluent.list_tests(store, point_code=args.point, limit=args.limit),
                [
                    ("id", "ID"),
                    ("point_code", "POINT"),
                    ("tested_on", "ON"),
                    ("ph", "PH"),
                    ("bod_mg_l", "BOD"),
                    ("passed", "PASSED"),
                ],
            )
        if args.action == "exceedances":
            return _rows(
                effluent.list_exceedances(
                    store, point_code=args.point, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("point_code", "POINT"),
                    ("parameter", "PARAM"),
                    ("value", "VALUE"),
                    ("limit_value", "LIMIT"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "exceedance-ack":
            return _one(
                effluent.acknowledge_exceedance(store, actor, args.exceedance_id)
            )
        if args.action == "exceedance-resolve":
            return _one(
                effluent.resolve_exceedance(
                    store, actor, args.exceedance_id, resolution=args.resolution
                )
            )
        if args.action == "discharge":
            return _one(
                effluent.record_discharge(
                    store,
                    actor,
                    args.point,
                    volume_litres=args.volume_litres,
                    kind=args.kind,
                    tank_code=args.tank,
                    discharged_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "compliance":
            return _one(
                effluent.compliance_check(
                    store, args.point, date_from=args.date_from, date_to=args.date_to
                )
            )
        if args.action == "batch-create":
            return _one(
                effluent.create_batch(
                    store,
                    actor,
                    code=args.code,
                    kind=args.kind,
                    weight_kg=args.weight_kg,
                    exhibit_code=args.exhibit,
                    generated_on=args.generated_on,
                    contractor=args.contractor,
                    manifest_ref=args.manifest_ref,
                    notes=args.notes,
                )
            )
        if args.action == "batches":
            return _rows(
                effluent.list_batches(store, kind=args.kind, status=args.status),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("weight_kg", "KG"),
                    ("status", "STATUS"),
                    ("generated_on", "GENERATED"),
                    ("contractor", "CONTRACTOR"),
                ],
            )
        if args.action == "batch-advance":
            return _one(
                effluent.advance_batch(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    contractor=args.contractor,
                    manifest_ref=args.manifest_ref,
                    cost=args.cost,
                )
            )
        if args.action == "stored-too-long":
            return _rows(
                effluent.stored_too_long(
                    store, as_of=args.as_of, max_days=args.max_days
                ),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("weight_kg", "KG"),
                    ("status", "STATUS"),
                    ("generated_on", "GENERATED"),
                    ("age_days", "AGE_DAYS"),
                ],
            )
        if args.action == "report":
            return _one(
                effluent.effluent_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "research":
        if args.action == "project-create":
            return _one(
                research.create_project(
                    store,
                    actor,
                    code=args.code,
                    title=args.title,
                    kind=args.kind,
                    lead=args.lead,
                    institution_code=args.institution,
                    involves_animals=not args.no_animals,
                    budget=args.budget,
                    starts_on=args.starts_on,
                    ends_on=args.ends_on,
                    notes=args.notes,
                )
            )
        if args.action == "projects":
            return _rows(
                research.list_projects(store, status=args.status, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("title", "TITLE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("budget_cents", "BUDGET_CENTS"),
                    ("spent_cents", "SPENT_CENTS"),
                    ("sample_count", "SAMPLES"),
                ],
            )
        if args.action == "project":
            return _one(research.get_project(store, args.code))
        if args.action == "project-status":
            return _one(
                research.set_project_status(
                    store, actor, args.code, args.status, reason=args.reason, on=args.on
                )
            )
        if args.action == "approval":
            return _one(
                research.record_approval(
                    store,
                    actor,
                    args.project,
                    body=args.body,
                    reference=args.reference,
                    scope=args.scope,
                    covers_threatened=args.covers_threatened,
                    approved_on=args.approved_on,
                    expires_on=args.expires_on,
                    notes=args.notes,
                )
            )
        if args.action == "approvals":
            return _rows(
                research.list_approvals(store, args.project),
                [
                    ("id", "ID"),
                    ("body", "BODY"),
                    ("reference", "REF"),
                    ("scope", "SCOPE"),
                    ("approved_on", "APPROVED"),
                    ("expires_on", "EXPIRES"),
                ],
            )
        if args.action == "expiring-approvals":
            return _rows(
                research.expiring_approvals(
                    store, as_of=args.as_of, within_days=args.within_days
                ),
                [
                    ("project_code", "PROJECT"),
                    ("reference", "REF"),
                    ("scope", "SCOPE"),
                    ("expires_on", "EXPIRES"),
                    ("days_left", "DAYS_LEFT"),
                ],
            )
        if args.action == "sample":
            return _one(
                research.record_sample(
                    store,
                    actor,
                    args.project,
                    kind=args.kind,
                    specimen_code=args.specimen,
                    quantity=args.quantity,
                    unit=args.unit,
                    supervisor=args.supervisor,
                    sampled_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "samples":
            return _rows(
                research.list_samples(
                    store, project_code=args.project, kind=args.kind, limit=args.limit
                ),
                [
                    ("id", "ID"),
                    ("project_code", "PROJECT"),
                    ("specimen_code", "SPECIMEN"),
                    ("kind", "KIND"),
                    ("sampled_on", "ON"),
                ],
            )
        if args.action == "milestone-add":
            return _one(
                research.add_milestone(
                    store,
                    actor,
                    args.project,
                    title=args.title,
                    due_on=args.due_on,
                    notes=args.notes,
                )
            )
        if args.action == "milestone-status":
            return _one(
                research.set_milestone_status(
                    store, actor, args.milestone_id, args.status, on=args.on
                )
            )
        if args.action == "milestones":
            return _rows(
                research.list_milestones(
                    store, project_code=args.project, overdue_as_of=args.overdue_as_of
                ),
                [
                    ("id", "ID"),
                    ("project_code", "PROJECT"),
                    ("title", "TITLE"),
                    ("due_on", "DUE"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "expense":
            return _one(
                research.record_expense(
                    store,
                    actor,
                    args.project,
                    amount=args.amount,
                    category=args.category,
                    spent_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "output":
            return _one(
                research.record_output(
                    store,
                    actor,
                    args.project,
                    kind=args.kind,
                    title=args.title,
                    reference=args.reference,
                    published_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "outputs":
            return _rows(
                research.list_outputs(store, project_code=args.project),
                [
                    ("id", "ID"),
                    ("project_code", "PROJECT"),
                    ("kind", "KIND"),
                    ("title", "TITLE"),
                    ("published_on", "ON"),
                ],
            )
        if args.action == "report":
            return _one(
                research.research_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "genetics":
        if args.action == "parents":
            return _one(
                genetics.set_parents(
                    store,
                    actor,
                    args.specimen,
                    sire_code=args.sire,
                    dam_code=args.dam,
                    certainty=args.certainty,
                    notes=args.notes,
                )
            )
        if args.action == "pedigree":
            return _one(genetics.get_pedigree(store, args.specimen))
        if args.action == "ancestors":
            return _one(
                genetics.ancestors(store, args.specimen, generations=args.generations)
            )
        if args.action == "descendants":
            return _rows(
                genetics.descendants(store, args.specimen),
                [
                    ("code", "CODE"),
                    ("sex", "SEX"),
                    ("life_stage", "STAGE"),
                    ("status", "STATUS"),
                    ("tank_code", "TANK"),
                ],
            )
        if args.action == "kinship":
            return _one(genetics.kinship(store, args.specimen_a, args.specimen_b))
        if args.action == "plan-set":
            return _one(
                genetics.set_population_plan(
                    store,
                    actor,
                    args.species,
                    target_males=args.target_males,
                    target_females=args.target_females,
                    max_inbreeding=args.max_inbreeding,
                    min_gene_diversity=args.min_gene_diversity,
                    notes=args.notes,
                )
            )
        if args.action == "plan":
            return _one(genetics.get_population_plan(store, args.species))
        if args.action == "assess":
            return _one(genetics.assess_pair(store, args.male, args.female))
        if args.action == "pairing-create":
            return _one(
                genetics.create_pairing(
                    store,
                    actor,
                    code=args.code,
                    male_code=args.male,
                    female_code=args.female,
                    override_reason=args.override_reason,
                    notes=args.notes,
                )
            )
        if args.action == "pairings":
            return _rows(
                genetics.list_pairings(
                    store, status=args.status, species_code=args.species
                ),
                [
                    ("code", "CODE"),
                    ("species_code", "SPECIES"),
                    ("male_code", "MALE"),
                    ("female_code", "FEMALE"),
                    ("status", "STATUS"),
                    ("expected_inbreeding", "EXPECTED_F"),
                ],
            )
        if args.action == "pairing-status":
            return _one(
                genetics.set_pairing_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "population":
            return _one(genetics.population_report(store, args.species))
        if args.action == "report":
            return _one(genetics.genetics_report(store))
    if command == "culture":
        if args.action == "vessel-create":
            return _one(
                cultures.create_vessel(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    volume_litres=args.volume_litres,
                    location=args.location,
                    notes=args.notes,
                )
            )
        if args.action == "vessels":
            return _rows(
                cultures.list_vessels(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("volume_litres", "LITRES"),
                    ("status", "STATUS"),
                    ("live_batch", "LIVE_BATCH"),
                ],
            )
        if args.action == "vessel-status":
            return _one(
                cultures.set_vessel_status(store, actor, args.code, args.status)
            )
        if args.action == "batch-start":
            return _one(
                cultures.start_batch(
                    store,
                    actor,
                    code=args.code,
                    vessel_code=args.vessel,
                    organism=args.organism,
                    strain=args.strain,
                    started_on=args.started_on,
                    inoculum_density=args.inoculum_density,
                    target_density=args.target_density,
                    volume_litres=args.volume_litres,
                    feed_code=args.feed,
                    notes=args.notes,
                )
            )
        if args.action == "batches":
            return _rows(
                cultures.list_batches(
                    store,
                    status=args.status,
                    organism=args.organism,
                    vessel_code=args.vessel,
                ),
                [
                    ("code", "CODE"),
                    ("vessel_code", "VESSEL"),
                    ("organism", "ORGANISM"),
                    ("status", "STATUS"),
                    ("latest_density", "DENSITY"),
                    ("target_density", "TARGET"),
                ],
            )
        if args.action == "batch":
            return _one(cultures.get_batch(store, args.code))
        if args.action == "batch-end":
            return _one(
                cultures.end_batch(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "count":
            return _one(
                cultures.record_count(
                    store,
                    actor,
                    args.batch,
                    density_per_ml=args.density,
                    counted_on=args.on,
                    method=args.method,
                    notes=args.notes,
                )
            )
        if args.action == "counts":
            return _rows(
                cultures.list_counts(store, args.batch),
                [
                    ("id", "ID"),
                    ("counted_on", "ON"),
                    ("density_per_ml", "DENSITY"),
                    ("method", "METHOD"),
                    ("counted_by", "BY"),
                ],
            )
        if args.action == "forecast":
            return _one(cultures.growth_stats(store, args.batch))
        if args.action == "input":
            return _one(
                cultures.record_input(
                    store,
                    actor,
                    args.batch,
                    kind=args.kind,
                    amount=args.amount,
                    unit=args.unit,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "inputs":
            return _rows(
                cultures.list_inputs(store, args.batch),
                [
                    ("id", "ID"),
                    ("recorded_on", "ON"),
                    ("kind", "KIND"),
                    ("amount", "AMOUNT"),
                    ("unit", "UNIT"),
                ],
            )
        if args.action == "harvest":
            return _one(
                cultures.record_harvest(
                    store,
                    actor,
                    args.batch,
                    volume_litres=args.volume_litres,
                    harvested_on=args.on,
                    tank_code=args.tank,
                    credit_grams=args.credit_grams,
                    reserve_fraction=args.reserve_fraction,
                    notes=args.notes,
                )
            )
        if args.action == "harvests":
            return _rows(
                cultures.list_harvests(store, batch_code=args.batch, limit=args.limit),
                [
                    ("id", "ID"),
                    ("batch_code", "BATCH"),
                    ("harvested_on", "ON"),
                    ("volume_litres", "LITRES"),
                    ("estimated_count", "EST_COUNT"),
                    ("tank_code", "TANK"),
                ],
            )
        if args.action == "demand":
            return _one(cultures.demand_report(store, as_of=args.as_of))
        if args.action == "report":
            return _one(cultures.culture_report(store, as_of=args.as_of))
    if command == "biosecurity":
        if args.action == "threat-create":
            return _one(
                biosecurity.create_threat(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    host_scope=args.host_scope,
                    severity=args.severity,
                    fallow_days=args.fallow_days,
                    treatment_notes=args.treatment_notes,
                    notes=args.notes,
                )
            )
        if args.action == "threats":
            return _rows(
                biosecurity.list_threats(store, kind=args.kind),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("host_scope", "HOSTS"),
                    ("severity", "SEVERITY"),
                    ("fallow_days", "FALLOW_DAYS"),
                    ("live_outbreaks", "LIVE"),
                ],
            )
        if args.action == "outbreak":
            return _one(
                biosecurity.report_outbreak(
                    store,
                    actor,
                    code=args.code,
                    threat_code=args.threat,
                    tank_code=args.tank,
                    detected_on=args.detected_on,
                    source=args.source,
                    severity=args.severity,
                    notes=args.notes,
                )
            )
        if args.action == "outbreaks":
            return _rows(
                biosecurity.list_outbreaks(
                    store,
                    status=args.status,
                    tank_code=args.tank,
                    threat_code=args.threat,
                ),
                [
                    ("code", "CODE"),
                    ("threat_code", "THREAT"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("severity", "SEVERITY"),
                    ("detected_on", "DETECTED"),
                    ("restricted", "RESTRICTED"),
                ],
            )
        if args.action == "outbreak-show":
            return _one(biosecurity.get_outbreak(store, args.code))
        if args.action == "outbreak-status":
            return _one(
                biosecurity.set_outbreak_status(
                    store,
                    actor,
                    args.code,
                    args.status,
                    on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "observe":
            return _one(
                biosecurity.record_observation(
                    store,
                    actor,
                    args.outbreak,
                    result=args.result,
                    observed_on=args.on,
                    affected_count=args.affected,
                    specimen_code=args.specimen,
                    notes=args.notes,
                )
            )
        if args.action == "observations":
            return _rows(
                biosecurity.list_observations(store, args.outbreak),
                [
                    ("id", "ID"),
                    ("observed_on", "ON"),
                    ("result", "RESULT"),
                    ("affected_count", "AFFECTED"),
                    ("specimen_code", "SPECIMEN"),
                ],
            )
        if args.action == "treat":
            return _one(
                biosecurity.record_treatment(
                    store,
                    actor,
                    args.outbreak,
                    kind=args.kind,
                    product=args.product,
                    dose=args.dose,
                    applied_on=args.on,
                    withdrawal_days=args.withdrawal_days,
                    notes=args.notes,
                )
            )
        if args.action == "treatments":
            return _rows(
                biosecurity.list_treatments(store, args.outbreak),
                [
                    ("id", "ID"),
                    ("applied_on", "ON"),
                    ("kind", "KIND"),
                    ("product", "PRODUCT"),
                    ("withdrawal_until", "WITHDRAWAL_UNTIL"),
                ],
            )
        if args.action == "check-tank":
            return _one(biosecurity.check_tank(store, args.tank))
        if args.action == "fallow-start":
            return _one(
                biosecurity.start_fallow(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    threat_code=args.threat,
                    started_on=args.started_on,
                    required_days=args.required_days,
                    notes=args.notes,
                )
            )
        if args.action == "fallows":
            return _rows(
                biosecurity.list_fallows(
                    store, status=args.status, tank_code=args.tank
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("threat_code", "THREAT"),
                    ("status", "STATUS"),
                    ("started_on", "STARTED"),
                    ("eligible_on", "ELIGIBLE"),
                    ("days_remaining", "DAYS_LEFT"),
                ],
            )
        if args.action == "fallow-complete":
            return _one(
                biosecurity.complete_fallow(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    abandon=args.abandon,
                    reason=args.reason,
                )
            )
        if args.action == "report":
            return _one(biosecurity.biosecurity_report(store, as_of=args.as_of))
    if command == "transport":
        if args.action == "container-create":
            return _one(
                transport.create_container(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    volume_litres=args.volume_litres,
                    max_animals=args.max_animals,
                    oxygen_system=args.oxygen_system,
                    insulated=args.insulated,
                    notes=args.notes,
                )
            )
        if args.action == "containers":
            return _rows(
                transport.list_containers(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("volume_litres", "LITRES"),
                    ("max_animals", "MAX"),
                    ("status", "STATUS"),
                    ("live_animals", "CARRYING"),
                ],
            )
        if args.action == "container-status":
            return _one(
                transport.set_container_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "plan":
            return _one(
                transport.plan_shipment(
                    store,
                    actor,
                    code=args.code,
                    direction=args.direction,
                    purpose=args.purpose,
                    institution_code=args.institution,
                    departs_on=args.departs_on,
                    expected_arrival_on=args.expected_arrival_on,
                    permit_code=args.permit,
                    deaccession_code=args.deaccession,
                    destination_tank_code=args.destination_tank,
                    carrier=args.carrier,
                    transport_cost=args.transport_cost,
                    notes=args.notes,
                )
            )
        if args.action == "shipments":
            return _rows(
                transport.list_shipments(
                    store,
                    status=args.status,
                    direction=args.direction,
                    institution_code=args.institution,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("direction", "DIRECTION"),
                    ("purpose", "PURPOSE"),
                    ("institution_code", "INSTITUTION"),
                    ("status", "STATUS"),
                    ("departs_on", "DEPARTS"),
                    ("expected_arrival_on", "EXPECTED"),
                    ("animal_count", "ANIMALS"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(transport.get_shipment(store, args.code, as_of=args.as_of))
        if args.action == "add":
            return _one(
                transport.add_animal(store, actor, args.shipment, args.specimen)
            )
        if args.action == "remove":
            return _one(
                transport.remove_animal(store, actor, args.shipment, args.specimen)
            )
        if args.action == "pack":
            return _one(
                transport.pack_animal(
                    store,
                    actor,
                    args.shipment,
                    args.specimen,
                    container_code=args.container,
                    temperature_c=args.temperature,
                    ph=args.ph,
                    salinity_ppt=args.salinity,
                    ammonia_mg_l=args.ammonia,
                    dissolved_oxygen_mg_l=args.oxygen,
                    packed_on=args.on,
                )
            )
        if args.action == "packed":
            return _one(transport.mark_packed(store, actor, args.shipment))
        if args.action == "depart":
            return _one(transport.depart(store, actor, args.shipment, on=args.on))
        if args.action == "checkpoint":
            return _one(
                transport.record_checkpoint(
                    store,
                    actor,
                    args.shipment,
                    location=args.location,
                    temperature_c=args.temperature,
                    oxygen_ok=not args.oxygen_failed,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "checkpoints":
            return _rows(
                transport.list_checkpoints(store, args.shipment),
                [
                    ("id", "ID"),
                    ("recorded_on", "ON"),
                    ("location", "LOCATION"),
                    ("temperature_c", "TEMP_C"),
                    ("excursion", "EXCURSION"),
                ],
            )
        if args.action == "arrive":
            return _one(transport.arrive(store, actor, args.shipment, on=args.on))
        if args.action == "condition":
            return _one(
                transport.record_arrival_condition(
                    store,
                    actor,
                    args.shipment,
                    args.specimen,
                    condition=args.condition,
                    notes=args.notes,
                )
            )
        if args.action == "acclimate":
            return _one(
                transport.record_acclimation(
                    store,
                    actor,
                    args.shipment,
                    args.specimen,
                    bag_temperature_c=args.bag_temperature,
                    tank_temperature_c=args.tank_temperature,
                    bag_salinity_ppt=args.bag_salinity,
                    tank_salinity_ppt=args.tank_salinity,
                    minutes=args.minutes,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "acclimation":
            return _rows(
                transport.list_acclimation(store, args.shipment),
                [
                    ("id", "ID"),
                    ("recorded_on", "ON"),
                    ("specimen_code", "SPECIMEN"),
                    ("bag_temperature_c", "BAG_C"),
                    ("tank_temperature_c", "TANK_C"),
                    ("within_tolerance", "WITHIN"),
                ],
            )
        if args.action == "complete":
            return _one(
                transport.complete(
                    store,
                    actor,
                    args.shipment,
                    on=args.on,
                    quarantine_days=args.quarantine_days,
                )
            )
        if args.action == "cancel":
            return _one(
                transport.cancel(
                    store, actor, args.shipment, reason=args.reason, on=args.on
                )
            )
        if args.action == "report":
            return _one(transport.transport_report(store, as_of=args.as_of))
    if command == "timed-entry":
        if args.action == "slot-create":
            return _one(
                timed_entry.create_slot(
                    store,
                    actor,
                    code=args.code,
                    slot_date=args.date,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    capacity=args.capacity,
                    exhibit_code=args.exhibit,
                    member_reserve_percent=args.member_reserve_percent,
                    notes=args.notes,
                )
            )
        if args.action == "slot-generate":
            return _rows(
                timed_entry.generate_slots(
                    store,
                    actor,
                    code_prefix=args.code_prefix,
                    slot_date=args.date,
                    first_start=args.first_start,
                    last_start=args.last_start,
                    interval_minutes=args.interval_minutes,
                    duration_minutes=args.duration_minutes,
                    capacity=args.capacity,
                    exhibit_code=args.exhibit,
                    member_reserve_percent=args.member_reserve_percent,
                ),
                [
                    ("code", "CODE"),
                    ("slot_date", "DATE"),
                    ("start_time", "START"),
                    ("end_time", "END"),
                    ("capacity", "CAPACITY"),
                    ("places_left", "LEFT"),
                ],
            )
        if args.action == "slots":
            return _rows(
                timed_entry.list_slots(
                    store,
                    slot_date=args.date,
                    exhibit_code=args.exhibit,
                    status=args.status,
                ),
                [
                    ("code", "CODE"),
                    ("slot_date", "DATE"),
                    ("start_time", "START"),
                    ("end_time", "END"),
                    ("exhibit_code", "EXHIBIT"),
                    ("capacity", "CAPACITY"),
                    ("reserved_party", "RESERVED"),
                    ("places_left", "LEFT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "slot-show":
            return _one(timed_entry.get_slot(store, args.code))
        if args.action == "slot-status":
            return _one(
                timed_entry.set_slot_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "reserve":
            return _one(
                timed_entry.reserve(
                    store,
                    actor,
                    code=args.code,
                    slot_code=args.slot,
                    kind=args.kind,
                    party_size=args.party_size,
                    sale_id=args.sale,
                    member_code=args.member,
                    group_code=args.group,
                    contact_name=args.contact_name,
                    reason=args.reason,
                    waitlist=args.waitlist,
                    reserved_on=args.reserved_on,
                    notes=args.notes,
                )
            )
        if args.action == "reservations":
            return _rows(
                timed_entry.list_reservations(
                    store,
                    slot_code=args.slot,
                    slot_date=args.date,
                    status=args.status,
                    kind=args.kind,
                ),
                [
                    ("code", "CODE"),
                    ("slot_code", "SLOT"),
                    ("slot_date", "DATE"),
                    ("slot_start_time", "START"),
                    ("kind", "KIND"),
                    ("party_size", "PARTY"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "reservation-show":
            return _one(timed_entry.get_reservation(store, args.code))
        if args.action == "cancel":
            return _one(
                timed_entry.cancel_reservation(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "check-in":
            return _one(
                timed_entry.check_in(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    at_time=args.at_time,
                    party_size=args.party_size,
                )
            )
        if args.action == "no-shows":
            return _one(
                timed_entry.mark_no_shows(
                    store, actor, as_of=args.as_of, at_time=args.at_time
                )
            )
        if args.action == "report":
            return _one(
                timed_entry.timed_entry_report(
                    store, from_date=args.from_date, to_date=args.to_date
                )
            )
    if command == "emergency":
        if args.action == "playbook-create":
            return _one(
                emergency.create_playbook(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    trigger_kind=args.trigger,
                    severity=args.severity,
                    response_target_minutes=args.response_target_minutes,
                    review_interval_days=args.review_interval_days,
                    tank_code=args.tank,
                    exhibit_code=args.exhibit,
                    last_reviewed_on=args.last_reviewed_on,
                    notes=args.notes,
                )
            )
        if args.action == "playbooks":
            return _rows(
                emergency.list_playbooks(
                    store,
                    trigger_kind=args.trigger,
                    status=args.status,
                    review_due=args.review_due,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("trigger_kind", "TRIGGER"),
                    ("severity", "SEVERITY"),
                    ("step_count", "STEPS"),
                    ("next_review_on", "REVIEW_BY"),
                    ("review_due", "DUE"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "playbook-show":
            return _one(emergency.get_playbook(store, args.code, as_of=args.as_of))
        if args.action == "step-add":
            return _one(
                emergency.add_step(
                    store,
                    actor,
                    args.playbook,
                    seq=args.seq,
                    title=args.title,
                    role=args.role,
                    due_minutes=args.due_minutes,
                    critical=args.critical,
                    notes=args.notes,
                )
            )
        if args.action == "playbook-review":
            return _one(
                emergency.review_playbook(
                    store, actor, args.code, on=args.on, notes=args.notes
                )
            )
        if args.action == "playbook-retire":
            return _one(
                emergency.retire_playbook(store, actor, args.code, reason=args.reason)
            )
        if args.action == "match":
            matched = emergency.matching_playbook(
                store, trigger_kind=args.trigger, tank_code=args.tank
            )
            if matched is None:
                raise NotFoundError(
                    f"no active playbook matches {args.trigger}",
                    code="playbook_not_found",
                )
            return _one(matched)
        if args.action == "declare":
            return _one(
                emergency.declare(
                    store,
                    actor,
                    code=args.code,
                    trigger_kind=args.trigger,
                    tank_code=args.tank,
                    equipment_code=args.equipment,
                    playbook_code=args.playbook,
                    incident_id=args.incident,
                    severity=args.severity,
                    declared_on=args.on,
                    declared_time=args.at_time,
                    summary=args.summary,
                    mark_equipment_down=not args.keep_equipment_running,
                )
            )
        if args.action == "events":
            return _rows(
                emergency.list_events(
                    store,
                    status=args.status,
                    tank_code=args.tank,
                    trigger_kind=args.trigger,
                ),
                [
                    ("code", "CODE"),
                    ("trigger_kind", "TRIGGER"),
                    ("tank_code", "TANK"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("escalation_level", "ESC"),
                    ("animals_at_risk", "AT_RISK"),
                    ("declared_on", "DECLARED"),
                ],
            )
        if args.action == "show":
            return _one(emergency.get_event(store, args.code))
        if args.action == "respond":
            return _one(emergency.respond(store, actor, args.code, notes=args.notes))
        if args.action == "escalate":
            return _one(emergency.escalate(store, actor, args.code, reason=args.reason))
        if args.action == "step-done":
            return _one(
                emergency.complete_step(
                    store,
                    actor,
                    args.event,
                    args.step_id,
                    skip=args.skip,
                    reason=args.reason,
                    on=args.on,
                    at_time=args.at_time,
                    notes=args.notes,
                )
            )
        if args.action == "steps":
            return _rows(
                emergency.list_step_completions(store, args.event),
                [
                    ("step_seq", "SEQ"),
                    ("step_title", "TITLE"),
                    ("outcome", "OUTCOME"),
                    ("completed_by", "BY"),
                    ("completed_on", "ON"),
                    ("completed_time", "AT"),
                ],
            )
        if args.action == "overdue-steps":
            return _rows(
                emergency.overdue_steps(store, as_of=args.as_of, at_time=args.at_time),
                [
                    ("event_code", "EVENT"),
                    ("seq", "SEQ"),
                    ("title", "TITLE"),
                    ("role", "ROLE"),
                    ("minutes_overdue", "OVERDUE_MIN"),
                    ("critical", "CRITICAL"),
                ],
            )
        if args.action == "stabilise":
            return _one(
                emergency.stabilise(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    at_time=args.at_time,
                    notes=args.notes,
                )
            )
        if args.action == "recover":
            return _one(
                emergency.recover(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    at_time=args.at_time,
                    restore_equipment=args.restore_equipment,
                    override_reason=args.override_reason,
                    notes=args.notes,
                )
            )
        if args.action == "impact":
            return _one(
                emergency.assess_impact(
                    store,
                    actor,
                    args.event,
                    args.specimen,
                    outcome=args.outcome,
                    destination_tank_code=args.destination_tank,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "impacts":
            return _rows(
                emergency.list_impacts(store, args.event),
                [
                    ("specimen_code", "SPECIMEN"),
                    ("outcome", "OUTCOME"),
                    ("destination_tank_code", "TO"),
                    ("assessed_by", "BY"),
                    ("assessed_on", "ON"),
                ],
            )
        if args.action == "action-add":
            return _one(
                emergency.add_review_action(
                    store,
                    actor,
                    args.event,
                    title=args.title,
                    due_on=args.due_on,
                    owner_keeper_code=args.owner_keeper,
                    owner_name=args.owner_name,
                    notes=args.notes,
                )
            )
        if args.action == "actions":
            return _rows(
                emergency.list_review_actions(
                    store,
                    event_code=args.event,
                    status=args.status,
                    overdue_as_of=args.overdue_as_of,
                ),
                [
                    ("id", "ID"),
                    ("event_code", "EVENT"),
                    ("title", "TITLE"),
                    ("owner_keeper_code", "KEEPER"),
                    ("owner_name", "OWNER"),
                    ("due_on", "DUE"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "action-status":
            return _one(
                emergency.set_review_action_status(
                    store,
                    actor,
                    args.action_id,
                    args.status,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "close":
            return _one(
                emergency.close(
                    store,
                    actor,
                    args.code,
                    review_summary=args.review_summary,
                    on=args.on,
                )
            )
        if args.action == "report":
            return _one(emergency.emergency_report(store, as_of=args.as_of))
    if command == "renovation":
        if args.action == "create":
            return _one(
                renovation.create_project(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    title=args.title,
                    kind=args.kind,
                    budget=args.budget,
                    planned_start_on=args.planned_start_on,
                    planned_end_on=args.planned_end_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                renovation.list_projects(
                    store,
                    status=args.status,
                    tank_code=args.tank,
                    live_only=args.live,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("planned_end_on", "ENDS"),
                    ("budget_cents", "BUDGET_C"),
                    ("spent_cents", "SPENT_C"),
                    ("decant_outstanding", "DECANTS_OUT"),
                    ("overdue_phase_count", "OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(renovation.get_project(store, args.code, as_of=args.as_of))
        if args.action == "phase-add":
            return _one(
                renovation.add_phase(
                    store,
                    actor,
                    args.project,
                    seq=args.seq,
                    title=args.title,
                    kind=args.kind,
                    depends_on_seq=args.depends_on_seq,
                    owner_keeper_code=args.owner_keeper,
                    budget=args.budget,
                    planned_start_on=args.planned_start_on,
                    planned_due_on=args.planned_due_on,
                    notes=args.notes,
                )
            )
        if args.action == "phases":
            return _rows(
                renovation.list_phases(store, args.project),
                [
                    ("id", "ID"),
                    ("seq", "SEQ"),
                    ("title", "TITLE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("planned_due_on", "DUE"),
                    ("budget_cents", "BUDGET_C"),
                    ("spent_cents", "SPENT_C"),
                ],
            )
        if args.action == "phase-start":
            return _one(renovation.start_phase(store, actor, args.phase_id, on=args.on))
        if args.action == "phase-done":
            return _one(
                renovation.complete_phase(
                    store, actor, args.phase_id, on=args.on, notes=args.notes
                )
            )
        if args.action == "phase-skip":
            return _one(
                renovation.skip_phase(
                    store, actor, args.phase_id, reason=args.reason, on=args.on
                )
            )
        if args.action == "overdue-phases":
            return _rows(
                renovation.overdue_phases(store, as_of=args.as_of),
                [
                    ("project_code", "PROJECT"),
                    ("tank_code", "TANK"),
                    ("seq", "SEQ"),
                    ("title", "TITLE"),
                    ("planned_due_on", "DUE"),
                    ("days_overdue", "DAYS_OVER"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "decant-plan":
            return _one(
                renovation.plan_decant(
                    store,
                    actor,
                    args.project,
                    args.specimen,
                    args.holding_tank,
                    planned_on=args.planned_on,
                    notes=args.notes,
                )
            )
        if args.action == "decants":
            return _rows(
                renovation.list_decant_moves(store, args.project, status=args.status),
                [
                    ("id", "ID"),
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("quantity", "QTY"),
                    ("holding_tank_code", "HOLDING"),
                    ("status", "STATUS"),
                    ("moved_on", "MOVED"),
                    ("returned_on", "RETURNED"),
                ],
            )
        if args.action == "decant-coverage":
            return _one(renovation.decant_coverage(store, args.project))
        if args.action == "decant-move":
            return _one(
                renovation.execute_decant(
                    store,
                    actor,
                    args.move_id,
                    on=args.on,
                    holding_tank_code=args.holding_tank,
                )
            )
        if args.action == "decant-return":
            return _one(
                renovation.return_decant(store, actor, args.move_id, on=args.on)
            )
        if args.action == "decant-waive":
            return _one(
                renovation.waive_decant(store, actor, args.move_id, reason=args.reason)
            )
        if args.action == "decant-cancel":
            return _one(
                renovation.cancel_decant_plan(
                    store, actor, args.move_id, reason=args.reason
                )
            )
        if args.action == "cost":
            return _one(
                renovation.record_cost(
                    store,
                    actor,
                    args.project,
                    entry_kind=args.kind,
                    description=args.description,
                    amount=args.amount,
                    category=args.category,
                    phase_id=args.phase,
                    commitment_id=args.commitment,
                    incurred_on=args.on,
                    supplier=args.supplier,
                    reference=args.reference,
                    override_reason=args.override_reason,
                    notes=args.notes,
                )
            )
        if args.action == "costs":
            return _rows(
                renovation.list_costs(store, args.project, entry_kind=args.kind),
                [
                    ("id", "ID"),
                    ("entry_kind", "KIND"),
                    ("category", "CATEGORY"),
                    ("description", "DESCRIPTION"),
                    ("amount_cents", "AMOUNT_C"),
                    ("incurred_on", "ON"),
                    ("supplier", "SUPPLIER"),
                ],
            )
        if args.action == "start-decanting":
            return _one(renovation.start_decanting(store, actor, args.code, on=args.on))
        if args.action == "start-works":
            return _one(renovation.start_works(store, actor, args.code, on=args.on))
        if args.action == "start-recommissioning":
            return _one(
                renovation.start_recommissioning(store, actor, args.code, on=args.on)
            )
        if args.action == "start-restocking":
            return _one(
                renovation.start_restocking(store, actor, args.code, on=args.on)
            )
        if args.action == "recommissioning-check":
            return _one(
                renovation.run_recommissioning_check(
                    store, actor, args.code, on=args.on, notes=args.notes
                )
            )
        if args.action == "checks":
            return _rows(
                renovation.list_checks(store, args.code),
                [
                    ("id", "ID"),
                    ("checked_on", "ON"),
                    ("checked_by", "BY"),
                    ("outcome", "OUTCOME"),
                    ("water_test_id", "TEST"),
                    ("failures", "FAILURES"),
                ],
            )
        if args.action == "complete":
            return _one(
                renovation.complete_project(
                    store,
                    actor,
                    args.code,
                    on=args.on,
                    waiver_reason=args.waiver_reason,
                )
            )
        if args.action == "cancel":
            return _one(
                renovation.cancel_project(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "report":
            return _one(renovation.renovation_report(store, as_of=args.as_of))
    if command == "volunteer":
        if args.action == "create":
            return _one(
                volunteers.create_volunteer(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    role=args.role,
                    email=args.email,
                    phone=args.phone,
                    joined_on=args.joined_on,
                    max_weekly_hours=args.max_weekly_hours,
                    emergency_contact=args.emergency_contact,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                volunteers.list_volunteers(
                    store,
                    status=args.status,
                    role=args.role,
                    eligible_only=args.eligible,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("role", "ROLE"),
                    ("status", "STATUS"),
                    ("total_hours", "HOURS"),
                    ("eligible", "ELIGIBLE"),
                    ("next_milestone_hours", "NEXT_MILESTONE"),
                ],
            )
        if args.action == "show":
            return _one(volunteers.get_volunteer(store, args.code, as_of=args.as_of))
        if args.action == "status":
            return _one(
                volunteers.set_volunteer_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "check-record":
            return _one(
                volunteers.record_check(
                    store,
                    actor,
                    args.volunteer,
                    kind=args.kind,
                    outcome=args.outcome,
                    completed_on=args.completed_on,
                    expires_on=args.expires_on,
                    reference=args.reference,
                    notes=args.notes,
                )
            )
        if args.action == "checks":
            return _rows(
                volunteers.list_checks(store, args.volunteer),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("outcome", "OUTCOME"),
                    ("completed_on", "COMPLETED"),
                    ("expires_on", "EXPIRES"),
                    ("reference", "REFERENCE"),
                ],
            )
        if args.action == "expiring-checks":
            return _rows(
                volunteers.expiring_checks(
                    store, within_days=args.within_days, as_of=args.as_of
                ),
                [
                    ("volunteer_code", "VOLUNTEER"),
                    ("kind", "KIND"),
                    ("expires_on", "EXPIRES"),
                    ("days_until_expiry", "DAYS_LEFT"),
                    ("required", "REQUIRED"),
                    ("volunteer_status", "STATUS"),
                ],
            )
        if args.action == "need-create":
            return _one(
                volunteers.create_need(
                    store,
                    actor,
                    code=args.code,
                    role=args.role,
                    supervisor_keeper_code=args.supervisor,
                    shift_date=args.date,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    exhibit_code=args.exhibit,
                    event_code=args.event,
                    slots=args.slots,
                    notes=args.notes,
                )
            )
        if args.action == "needs":
            return _rows(
                volunteers.list_needs(
                    store,
                    on=args.on,
                    status=args.status,
                    unfilled_only=args.unfilled,
                    from_date=args.from_date,
                ),
                [
                    ("code", "CODE"),
                    ("role", "ROLE"),
                    ("exhibit_code", "EXHIBIT"),
                    ("event_code", "EVENT"),
                    ("shift_date", "DATE"),
                    ("start_time", "START"),
                    ("end_time", "END"),
                    ("slots", "SLOTS"),
                    ("filled", "FILLED"),
                    ("unfilled", "UNFILLED"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "need-cancel":
            return _one(
                volunteers.cancel_need(store, actor, args.code, reason=args.reason)
            )
        if args.action == "roster":
            return _one(
                volunteers.roster_shift(
                    store,
                    actor,
                    args.volunteer,
                    supervisor_keeper_code=args.supervisor,
                    shift_date=args.date,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    role=args.role,
                    exhibit_code=args.exhibit,
                    event_code=args.event,
                    need_code=args.need,
                    notes=args.notes,
                )
            )
        if args.action == "shifts":
            return _rows(
                volunteers.list_shifts(
                    store,
                    volunteer_code=args.volunteer,
                    on=args.on,
                    status=args.status,
                    exhibit_code=args.exhibit,
                    event_code=args.event,
                ),
                [
                    ("id", "ID"),
                    ("volunteer_code", "VOLUNTEER"),
                    ("role", "ROLE"),
                    ("exhibit_code", "EXHIBIT"),
                    ("event_code", "EVENT"),
                    ("shift_date", "DATE"),
                    ("start_time", "START"),
                    ("end_time", "END"),
                    ("status", "STATUS"),
                    ("hours_logged", "HOURS"),
                ],
            )
        if args.action == "shift-complete":
            return _one(
                volunteers.complete_shift(
                    store,
                    actor,
                    args.shift_id,
                    hours=args.hours,
                    notes=args.notes,
                )
            )
        if args.action == "shift-cancel":
            return _one(
                volunteers.cancel_shift(store, actor, args.shift_id, reason=args.reason)
            )
        if args.action == "shift-no-show":
            return _one(
                volunteers.no_show_shift(
                    store, actor, args.shift_id, reason=args.reason
                )
            )
        if args.action == "award":
            return _one(
                volunteers.award_recognition(
                    store,
                    actor,
                    args.volunteer,
                    milestone_hours=args.milestone_hours,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "recognitions":
            return _rows(
                volunteers.list_recognitions(store, volunteer_code=args.volunteer),
                [
                    ("id", "ID"),
                    ("volunteer_code", "VOLUNTEER"),
                    ("milestone_hours", "MILESTONE"),
                    ("awarded_on", "AWARDED"),
                    ("awarded_by", "BY"),
                ],
            )
        if args.action == "report":
            return _one(
                volunteers.volunteer_report(
                    store, as_of=args.as_of, within_days=args.within_days
                )
            )
    if command == "seawater":
        if args.action == "source-create":
            return _one(
                seawater.create_source(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    salinity_ppt=args.salinity_ppt,
                    notes=args.notes,
                )
            )
        if args.action == "sources":
            return _rows(
                seawater.list_sources(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("kind", "KIND"),
                    ("salinity_ppt", "PPT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "source-status":
            return _one(
                seawater.set_source_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "storage-create":
            return _one(
                seawater.create_storage(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    capacity_litres=args.capacity_litres,
                    location=args.location,
                    notes=args.notes,
                )
            )
        if args.action == "storage":
            return _rows(
                seawater.list_storage(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("capacity_litres", "CAPACITY_L"),
                    ("occupied_litres", "HELD_L"),
                    ("location", "LOCATION"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "storage-status":
            return _one(
                seawater.set_storage_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "mix":
            return _one(
                seawater.mix_batch(
                    store,
                    actor,
                    code=args.code,
                    source_code=args.source,
                    storage_code=args.storage,
                    kind=args.kind,
                    volume_litres=args.volume_litres,
                    target_salinity_ppt=args.target_salinity_ppt,
                    mixed_on=args.mixed_on,
                    shelf_life_days=args.shelf_life_days,
                    use_salt_stock=not args.no_salt_stock,
                    notes=args.notes,
                )
            )
        if args.action == "batches":
            return _rows(
                seawater.list_batches(
                    store,
                    status=args.status,
                    kind=args.kind,
                    usable_only=args.usable,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("storage_code", "STORAGE"),
                    ("target_salinity_ppt", "TARGET_PPT"),
                    ("remaining_litres", "LEFT_L"),
                    ("expires_on", "EXPIRES"),
                    ("usable", "USABLE"),
                ],
            )
        if args.action == "show":
            return _one(seawater.get_batch(store, args.code, as_of=args.as_of))
        if args.action == "qc-record":
            return _one(
                seawater.record_qc(
                    store,
                    actor,
                    args.code,
                    tested_on=args.tested_on,
                    notes=args.notes,
                    salinity=args.salinity,
                    temperature=args.temperature,
                    ph=args.ph,
                    ammonia=args.ammonia,
                    nitrite=args.nitrite,
                    nitrate=args.nitrate,
                    alkalinity=args.alkalinity,
                    calcium=args.calcium,
                    dissolved_oxygen=args.dissolved_oxygen,
                )
            )
        if args.action == "qc":
            return _rows(
                seawater.list_qc(store, args.code),
                [
                    ("id", "ID"),
                    ("tested_on", "ON"),
                    ("tester", "BY"),
                    ("salinity_ppt", "PPT"),
                    ("ph", "PH"),
                    ("outcome", "OUTCOME"),
                    ("failures", "FAILURES"),
                ],
            )
        if args.action == "adjust":
            return _one(
                seawater.adjust_batch(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    amount=args.amount,
                    reason=args.reason,
                    on=args.on,
                    use_salt_stock=not args.no_salt_stock,
                )
            )
        if args.action == "release":
            return _one(seawater.release_batch(store, actor, args.code, on=args.on))
        if args.action == "quarantine":
            return _one(
                seawater.quarantine_batch(store, actor, args.code, reason=args.reason)
            )
        if args.action == "allocate":
            return _one(
                seawater.allocate(
                    store,
                    actor,
                    args.code,
                    args.tank,
                    volume_litres=args.volume_litres,
                    purpose=args.purpose,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "allocations":
            return _rows(
                seawater.list_allocations(
                    store,
                    batch_code=args.batch,
                    tank_code=args.tank,
                    recall_outstanding=args.recall_outstanding,
                ),
                [
                    ("id", "ID"),
                    ("batch_code", "BATCH"),
                    ("tank_code", "TANK"),
                    ("volume_litres", "LITRES"),
                    ("purpose", "PURPOSE"),
                    ("allocated_on", "ON"),
                    ("recall_flagged", "RECALLED"),
                    ("recall_acknowledged_on", "ACKED"),
                ],
            )
        if args.action == "recall":
            return _one(
                seawater.recall_batch(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "recall-ack":
            return _one(
                seawater.acknowledge_recall(
                    store,
                    actor,
                    args.allocation_id,
                    action=args.action,
                    on=args.on,
                )
            )
        if args.action == "discard":
            return _one(
                seawater.discard_batch(store, actor, args.code, reason=args.reason)
            )
        if args.action == "expire-sweep":
            return _one(seawater.sweep_expired(store, actor, as_of=args.as_of))
        if args.action == "report":
            return _one(
                seawater.seawater_report(
                    store, as_of=args.as_of, within_days=args.within_days
                )
            )
    if command == "training":
        if args.action == "behavior-create":
            return _one(
                training.create_behavior(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    category=args.category,
                    species_code=args.species,
                    cue=args.cue,
                    difficulty=args.difficulty,
                    notes=args.notes,
                )
            )
        if args.action == "behaviors":
            return _rows(
                training.list_behaviors(
                    store,
                    status=args.status,
                    category=args.category,
                    species_code=args.species,
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("category", "CATEGORY"),
                    ("species_code", "SPECIES"),
                    ("difficulty", "DIFFICULTY"),
                    ("status", "STATUS"),
                    ("live_plans", "LIVE_PLANS"),
                    ("mastered_plans", "MASTERED"),
                ],
            )
        if args.action == "behavior-retire":
            return _one(
                training.retire_behavior(store, actor, args.code, reason=args.reason)
            )
        if args.action == "plan-create":
            return _one(
                training.create_plan(
                    store,
                    actor,
                    code=args.code,
                    specimen_code=args.specimen,
                    behavior_code=args.behavior,
                    trainer_code=args.trainer,
                    steps=args.step or None,
                    criterion_percent=args.criterion_percent,
                    sessions_to_advance=args.sessions_to_advance,
                    session_interval_days=args.session_interval_days,
                    started_on=args.started_on,
                    notes=args.notes,
                )
            )
        if args.action == "plans":
            return _rows(
                training.list_plans(
                    store,
                    status=args.status,
                    specimen_code=args.specimen,
                    trainer_code=args.trainer,
                    needs_review=args.needs_review,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("behavior_code", "BEHAVIOR"),
                    ("trainer_code", "TRAINER"),
                    ("status", "STATUS"),
                    ("current_step", "STEP"),
                    ("total_steps", "OF"),
                    ("progress_percent", "PROGRESS_%"),
                    ("next_due_on", "NEXT_DUE"),
                    ("needs_review", "REVIEW"),
                ],
            )
        if args.action == "show":
            return _one(training.get_plan(store, args.code, as_of=args.as_of))
        if args.action == "session-record":
            return _one(
                training.record_session(
                    store,
                    actor,
                    args.code,
                    trainer_code=args.trainer,
                    session_on=args.on,
                    start_time=args.start_time,
                    duration_minutes=args.duration_minutes,
                    trials=args.trials,
                    successes=args.successes,
                    outcome=args.outcome,
                    reward_feed_code=args.reward_feed,
                    reward_grams=args.reward_grams,
                    notes=args.notes,
                )
            )
        if args.action == "sessions":
            return _rows(
                training.list_sessions(
                    store,
                    plan_code=args.plan,
                    specimen_code=args.specimen,
                    trainer_code=args.trainer,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("plan_code", "PLAN"),
                    ("specimen_code", "SPECIMEN"),
                    ("session_on", "ON"),
                    ("start_time", "AT"),
                    ("duration_minutes", "MINUTES"),
                    ("trials", "TRIALS"),
                    ("successes", "SUCCESSES"),
                    ("success_percent", "SUCCESS_%"),
                    ("outcome", "OUTCOME"),
                    ("trainer_code", "TRAINER"),
                ],
            )
        if args.action == "status":
            return _one(
                training.set_plan_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "assign-trainer":
            return _one(
                training.assign_trainer(
                    store, actor, args.code, args.trainer, reason=args.reason
                )
            )
        if args.action == "review":
            return _one(
                training.review_plan(
                    store,
                    actor,
                    args.code,
                    decision=args.decision,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                training.due_plans(
                    store, as_of=args.as_of, within_days=args.within_days
                ),
                [
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("behavior_code", "BEHAVIOR"),
                    ("trainer_code", "TRAINER"),
                    ("current_step_title", "STEP"),
                    ("next_due_on", "NEXT_DUE"),
                    ("overdue_days", "OVERDUE_DAYS"),
                ],
            )
        if args.action == "report":
            return _one(
                training.training_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "census":
        if args.action == "create":
            return _one(
                census.create_session(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    counter_code=args.counter,
                    kind=args.kind,
                    scheduled_on=args.scheduled_on,
                    tolerance_percent=args.tolerance_percent,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                census.list_sessions(
                    store,
                    status=args.status,
                    tank_code=args.tank,
                    counter_code=args.counter,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("counter_code", "COUNTER"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("scheduled_on", "SCHEDULED"),
                    ("expected_animals", "EXPECTED"),
                    ("counted_animals", "COUNTED"),
                    ("variance_lines", "VARIANCES"),
                    ("accuracy_percent", "ACCURACY_%"),
                ],
            )
        if args.action == "show":
            return _one(census.get_session(store, args.code))
        if args.action == "count":
            return _one(
                census.record_count(
                    store,
                    actor,
                    args.code,
                    specimen_code=args.specimen,
                    line_id=args.line_id,
                    counted_quantity=args.counted,
                    counted_by=args.counted_by,
                    method=args.method,
                    counted_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "found":
            return _one(
                census.record_found(
                    store,
                    actor,
                    args.code,
                    species_code=args.species,
                    counted_quantity=args.counted,
                    counted_by=args.counted_by,
                    method=args.method,
                    counted_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "submit":
            return _one(
                census.submit_session(store, actor, args.code, submitted_on=args.on)
            )
        if args.action == "reopen":
            return _one(
                census.reopen_session(store, actor, args.code, reason=args.reason)
            )
        if args.action == "resolve":
            return _one(
                census.resolve_line(
                    store,
                    actor,
                    args.code,
                    specimen_code=args.specimen,
                    line_id=args.line_id,
                    resolution=args.resolution,
                    resolved_by=args.resolved_by,
                    note=args.note,
                    resolved_on=args.on,
                    new_specimen_code=args.new_specimen,
                )
            )
        if args.action == "reconcile":
            return _one(
                census.reconcile_session(
                    store,
                    actor,
                    args.code,
                    verifier_code=args.verifier,
                    reconciled_on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                census.cancel_session(store, actor, args.code, reason=args.reason)
            )
        if args.action == "variances":
            return _rows(
                census.list_variances(
                    store, as_of=args.as_of, threatened_only=args.threatened_only
                ),
                [
                    ("session_code", "CENSUS"),
                    ("tank_code", "TANK"),
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("expected_quantity", "EXPECTED"),
                    ("counted_quantity", "COUNTED"),
                    ("variance", "VARIANCE"),
                    ("threatened", "THREATENED"),
                    ("age_days", "AGE_DAYS"),
                ],
            )
        if args.action == "due":
            return _rows(
                census.due_census(
                    store, as_of=args.as_of, interval_days=args.interval_days
                ),
                [
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("animals", "ANIMALS"),
                    ("threatened_animals", "THREATENED"),
                    ("last_reconciled_on", "LAST_RECONCILED"),
                    ("overdue_days", "OVERDUE_DAYS"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(census.census_report(store, as_of=args.as_of, days=args.days))
    if command == "coral":
        if args.action == "colony-create":
            return _one(
                propagation.create_colony(
                    store,
                    actor,
                    code=args.code,
                    specimen_code=args.specimen,
                    growth_form=args.growth_form,
                    max_frags_per_cutting=args.max_frags,
                    recovery_days=args.recovery_days,
                    health=args.health,
                    enrolled_on=args.enrolled_on,
                    notes=args.notes,
                )
            )
        if args.action == "colonies":
            return _rows(
                propagation.list_colonies(
                    store,
                    status=args.status,
                    species_code=args.species,
                    cuttable_only=args.cuttable_only,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("species_code", "SPECIES"),
                    ("growth_form", "FORM"),
                    ("health", "HEALTH"),
                    ("status", "STATUS"),
                    ("cuttable", "CUTTABLE"),
                    ("next_cut_on", "NEXT_CUT"),
                    ("frags_cut", "FRAGS"),
                    ("survival_percent", "SURVIVAL_%"),
                ],
            )
        if args.action == "colony-show":
            return _one(propagation.get_colony(store, args.code, as_of=args.as_of))
        if args.action == "colony-health":
            return _one(
                propagation.set_colony_health(
                    store,
                    actor,
                    args.code,
                    health=args.health,
                    assessed_by=args.assessed_by,
                    assessed_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "colony-retire":
            return _one(
                propagation.retire_colony(store, actor, args.code, reason=args.reason)
            )
        if args.action == "cut":
            return _one(
                propagation.cut_batch(
                    store,
                    actor,
                    code=args.code,
                    colony_code=args.colony,
                    keeper_code=args.keeper,
                    grow_out_tank_code=args.grow_out_tank,
                    frag_count=args.frags,
                    method=args.method,
                    plug_type=args.plug_type,
                    cut_on=args.on,
                    healing_days=args.healing_days,
                    ready_size_cm=args.ready_size_cm,
                    initial_size_cm=args.initial_size_cm,
                    notes=args.notes,
                )
            )
        if args.action == "batches":
            return _rows(
                propagation.list_batches(
                    store,
                    status=args.status,
                    colony_code=args.colony,
                    tank_code=args.tank,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("colony_code", "COLONY"),
                    ("species_code", "SPECIES"),
                    ("grow_out_tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("cut_on", "CUT"),
                    ("healed_on", "HEALED"),
                    ("frags", "FRAGS"),
                    ("ready", "READY"),
                    ("live", "LIVE"),
                    ("survival_percent", "SURVIVAL_%"),
                ],
            )
        if args.action == "batch-show":
            return _one(propagation.get_batch(store, args.code, as_of=args.as_of))
        if args.action == "frags":
            return _rows(
                propagation.list_frags(
                    store,
                    batch_code=args.batch,
                    status=args.status,
                    tank_code=args.tank,
                    species_code=args.species,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("batch_code", "BATCH"),
                    ("label", "LABEL"),
                    ("species_code", "SPECIES"),
                    ("status", "STATUS"),
                    ("current_size_cm", "SIZE_CM"),
                    ("last_health", "HEALTH"),
                    ("growth_mm_per_month", "GROWTH_MM_MO"),
                    ("ready_eligible", "ELIGIBLE"),
                ],
            )
        if args.action == "frag-show":
            return _one(propagation.get_frag(store, args.frag_id, as_of=args.as_of))
        if args.action == "observe":
            return _one(
                propagation.record_observation(
                    store,
                    actor,
                    args.frag_id,
                    keeper_code=args.keeper,
                    size_cm=args.size_cm,
                    polyp_extension=args.polyp_extension,
                    tissue_loss_percent=args.tissue_loss_percent,
                    algae_percent=args.algae_percent,
                    health=args.health,
                    observed_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "ready":
            return _one(
                propagation.mark_ready(
                    store,
                    actor,
                    batch_code=args.batch,
                    frag_id=args.frag_id,
                    as_of=args.as_of,
                )
            )
        if args.action == "dispose":
            return _one(
                propagation.dispose_frag(
                    store,
                    actor,
                    args.frag_id,
                    disposition=args.disposition,
                    keeper_code=args.keeper,
                    disposed_on=args.on,
                    price=args.price,
                    recipient=args.recipient,
                    reason=args.reason,
                )
            )
        if args.action == "due":
            return _rows(
                propagation.due_observations(
                    store, as_of=args.as_of, interval_days=args.interval_days
                ),
                [
                    ("id", "ID"),
                    ("batch_code", "BATCH"),
                    ("label", "LABEL"),
                    ("species_code", "SPECIES"),
                    ("status", "STATUS"),
                    ("last_observed_on", "LAST_OBSERVED"),
                    ("overdue_days", "OVERDUE_DAYS"),
                ],
            )
        if args.action == "report":
            return _one(
                propagation.propagation_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "coldchain":
        if args.action == "unit-create":
            return _one(
                coldchain.create_unit(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    temp_min_c=args.temp_min_c,
                    temp_max_c=args.temp_max_c,
                    location=args.location,
                    check_interval_days=args.check_interval_days,
                    calibration_interval_days=args.calibration_interval_days,
                    commissioned_on=args.commissioned_on,
                    notes=args.notes,
                )
            )
        if args.action == "units":
            return _rows(
                coldchain.list_units(
                    store, status=args.status, kind=args.kind, as_of=args.as_of
                ),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("temp_min_c", "MIN_C"),
                    ("temp_max_c", "MAX_C"),
                    ("last_temp_c", "LAST_C"),
                    ("last_reading_on", "LAST_CHECK"),
                    ("check_overdue", "CHECK_OVERDUE"),
                    ("stored_items", "STORED"),
                    ("quarantined_items", "QUARANTINED"),
                    ("open_excursions", "EXCURSIONS"),
                ],
            )
        if args.action == "unit-show":
            return _one(coldchain.get_unit(store, args.code, as_of=args.as_of))
        if args.action == "unit-status":
            return _one(
                coldchain.set_unit_status(
                    store, actor, args.code, args.new_status, reason=args.reason
                )
            )
        if args.action == "calibrate":
            return _one(
                coldchain.record_calibration(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    calibrated_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "store":
            return _one(
                coldchain.store_item(
                    store,
                    actor,
                    unit_code=args.unit,
                    item_kind=args.kind,
                    quantity=args.quantity,
                    unit_label=args.unit_label,
                    feed_code=args.feed,
                    medication_code=args.medication,
                    label=args.label,
                    stored_on=args.stored_on,
                    expires_on=args.expires_on,
                    notes=args.notes,
                )
            )
        if args.action == "items":
            return _rows(
                coldchain.list_items(
                    store,
                    unit_code=args.unit,
                    status=args.status,
                    item_kind=args.kind,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("unit_code", "UNIT"),
                    ("item_kind", "KIND"),
                    ("label", "LABEL"),
                    ("quantity", "QTY"),
                    ("unit_label", "UNIT_LABEL"),
                    ("status", "STATUS"),
                    ("expires_on", "EXPIRES"),
                    ("expired", "EXPIRED"),
                ],
            )
        if args.action == "remove":
            return _one(
                coldchain.remove_item(store, actor, args.item_id, reason=args.reason)
            )
        if args.action == "decide":
            return _one(
                coldchain.decide_quarantined_item(
                    store,
                    actor,
                    args.item_id,
                    decision=args.decision,
                    keeper_code=args.keeper,
                    reason=args.reason,
                    decided_on=args.on,
                )
            )
        if args.action == "reading":
            return _one(
                coldchain.record_reading(
                    store,
                    actor,
                    unit_code=args.unit,
                    keeper_code=args.keeper,
                    temp_c=args.temp_c,
                    read_on=args.on,
                    read_time=args.time,
                    source=args.source,
                    notes=args.notes,
                )
            )
        if args.action == "readings":
            return _rows(
                coldchain.list_readings(store, unit_code=args.unit, limit=args.limit),
                [
                    ("id", "ID"),
                    ("read_on", "ON"),
                    ("read_time", "AT"),
                    ("temp_c", "TEMP_C"),
                    ("in_range", "IN_RANGE"),
                    ("keeper_code", "KEEPER"),
                    ("source", "SOURCE"),
                ],
            )
        if args.action == "excursions":
            return _rows(
                coldchain.list_excursions(
                    store,
                    unit_code=args.unit,
                    status=args.status,
                    severity=args.severity,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("unit_code", "UNIT"),
                    ("status", "STATUS"),
                    ("severity", "SEVERITY"),
                    ("started_on", "STARTED"),
                    ("worst_deviation_c", "WORST_DEV_C"),
                    ("reading_count", "READINGS"),
                    ("quarantined_items", "QUARANTINED"),
                ],
            )
        if args.action == "acknowledge":
            return _one(
                coldchain.acknowledge_excursion(
                    store,
                    actor,
                    args.excursion_id,
                    keeper_code=args.keeper,
                    acknowledged_on=args.on,
                )
            )
        if args.action == "resolve":
            return _one(
                coldchain.resolve_excursion(
                    store,
                    actor,
                    args.excursion_id,
                    keeper_code=args.keeper,
                    corrective_action=args.corrective_action,
                    resolved_on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                coldchain.due_checks(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("last_reading_on", "LAST_CHECK"),
                    ("calibration_due_on", "CALIBRATION_DUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                coldchain.coldchain_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "acoustic":
        if args.action == "profile-set":
            return _one(
                acoustics.set_profile(
                    store,
                    actor,
                    species_code=args.species,
                    sensitivity=args.sensitivity,
                    max_rms_db=args.max_rms_db,
                    max_peak_db=args.max_peak_db,
                    notes=args.notes,
                )
            )
        if args.action == "profiles":
            return _rows(
                acoustics.list_profiles(store, sensitivity=args.sensitivity),
                [
                    ("species_code", "SPECIES"),
                    ("sensitivity", "SENSITIVITY"),
                    ("max_rms_db", "MAX_RMS_DB"),
                    ("max_peak_db", "MAX_PEAK_DB"),
                ],
            )
        if args.action == "profile-show":
            return _one(acoustics.get_profile(store, args.species))
        if args.action == "budget":
            return _one(acoustics.tank_budget(store, args.tank))
        if args.action == "sensor-create":
            return _one(
                acoustics.create_sensor(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    name=args.name,
                    kind=args.kind,
                    position=args.position,
                    check_interval_days=args.check_interval_days,
                    calibration_interval_days=args.calibration_interval_days,
                    installed_on=args.installed_on,
                    notes=args.notes,
                )
            )
        if args.action == "sensors":
            return _rows(
                acoustics.list_sensors(
                    store,
                    tank_code=args.tank,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("last_rms_db", "LAST_RMS_DB"),
                    ("last_reading_on", "LAST_CHECK"),
                    ("check_overdue", "CHECK_OVERDUE"),
                    ("calibration_overdue", "CAL_OVERDUE"),
                    ("open_exceedances", "EXCEEDANCES"),
                ],
            )
        if args.action == "sensor-show":
            return _one(acoustics.get_sensor(store, args.code, as_of=args.as_of))
        if args.action == "sensor-status":
            return _one(
                acoustics.set_sensor_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    reason=args.reason,
                )
            )
        if args.action == "calibrate":
            return _one(
                acoustics.record_calibration(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    calibrated_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "reading":
            return _one(
                acoustics.record_reading(
                    store,
                    actor,
                    sensor_code=args.sensor,
                    keeper_code=args.keeper,
                    rms_db=args.rms_db,
                    peak_db=args.peak_db,
                    read_on=args.on,
                    read_time=args.time,
                    dominant_source=args.source,
                    equipment_code=args.equipment,
                    notes=args.notes,
                )
            )
        if args.action == "readings":
            return _rows(
                acoustics.list_readings(
                    store,
                    sensor_code=args.sensor,
                    tank_code=args.tank,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("sensor_code", "SENSOR"),
                    ("tank_code", "TANK"),
                    ("read_on", "ON"),
                    ("read_time", "AT"),
                    ("rms_db", "RMS_DB"),
                    ("peak_db", "PEAK_DB"),
                    ("compliant", "COMPLIANT"),
                    ("dominant_source", "SOURCE"),
                ],
            )
        if args.action == "exceedances":
            return _rows(
                acoustics.list_exceedances(
                    store,
                    sensor_code=args.sensor,
                    tank_code=args.tank,
                    status=args.status,
                    severity=args.severity,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("sensor_code", "SENSOR"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("severity", "SEVERITY"),
                    ("opened_on", "OPENED"),
                    ("worst_rms_db", "WORST_RMS_DB"),
                    ("rms_over_db", "RMS_OVER_DB"),
                    ("reading_count", "READINGS"),
                    ("age_days", "AGE_DAYS"),
                ],
            )
        if args.action == "acknowledge":
            return _one(
                acoustics.acknowledge_exceedance(
                    store,
                    actor,
                    args.exceedance_id,
                    keeper_code=args.keeper,
                    acknowledged_on=args.on,
                )
            )
        if args.action == "mitigation-add":
            return _one(
                acoustics.add_mitigation(
                    store,
                    actor,
                    args.exceedance_id,
                    kind=args.kind,
                    description=args.description,
                    owner_code=args.owner,
                    due_on=args.due_on,
                    cost_cents=args.cost_cents,
                    notes=args.notes,
                )
            )
        if args.action == "mitigations":
            return _rows(
                acoustics.list_mitigations(
                    store,
                    exceedance_id=args.exceedance,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("exceedance_id", "EXCEEDANCE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("owner_code", "OWNER"),
                    ("due_on", "DUE"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "mitigation-complete":
            return _one(
                acoustics.complete_mitigation(
                    store,
                    actor,
                    args.mitigation_id,
                    keeper_code=args.keeper,
                    completed_on=args.on,
                    cost_cents=args.cost_cents,
                    notes=args.notes,
                )
            )
        if args.action == "mitigation-cancel":
            return _one(
                acoustics.cancel_mitigation(
                    store, actor, args.mitigation_id, reason=args.reason
                )
            )
        if args.action == "resolve":
            return _one(
                acoustics.resolve_exceedance(
                    store,
                    actor,
                    args.exceedance_id,
                    keeper_code=args.keeper,
                    mitigation=args.mitigation,
                    resolved_on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                acoustics.due_checks(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("kind", "KIND"),
                    ("last_reading_on", "LAST_CHECK"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                acoustics.acoustic_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "sign":
        if args.action == "create":
            return _one(
                signage.create_sign(
                    store,
                    actor,
                    code=args.code,
                    title=args.title,
                    kind=args.kind,
                    author_code=args.author,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    species_code=args.species,
                    material=args.material,
                    review_interval_days=args.review_interval_days,
                    claimed_conservation_status=(args.claimed_conservation_status),
                    claimed_diet=args.claimed_diet,
                    claimed_adult_size_cm=args.claimed_adult_size_cm,
                    qr_url=args.qr_url,
                    replacement_cost_cents=args.replacement_cost_cents,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                signage.list_signs(
                    store,
                    status=args.status,
                    kind=args.kind,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    species_code=args.species,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("exhibit_code", "EXHIBIT"),
                    ("tank_code", "TANK"),
                    ("species_code", "SPECIES"),
                    ("next_review_due_on", "REVIEW_DUE"),
                    ("review_overdue", "OVERDUE"),
                    ("open_issues", "ISSUES"),
                ],
            )
        if args.action == "show":
            return _one(signage.get_sign(store, args.code, as_of=args.as_of))
        if args.action == "claims":
            return _one(
                signage.update_claims(
                    store,
                    actor,
                    args.code,
                    claimed_conservation_status=(args.claimed_conservation_status),
                    claimed_diet=args.claimed_diet,
                    claimed_adult_size_cm=args.claimed_adult_size_cm,
                )
            )
        if args.action == "language-add":
            return _one(
                signage.add_language(
                    store,
                    actor,
                    args.code,
                    language=args.language,
                    translator=args.translator,
                    reviewed_on=args.reviewed_on,
                )
            )
        if args.action == "language-remove":
            return _one(
                signage.remove_language(store, actor, args.code, language=args.language)
            )
        if args.action == "status":
            return _one(
                signage.set_sign_status(
                    store,
                    actor,
                    args.code,
                    args.new_status,
                    keeper_code=args.keeper,
                    on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "review":
            return _one(
                signage.review_sign(
                    store,
                    actor,
                    args.code,
                    reviewer_code=args.reviewer,
                    outcome=args.outcome,
                    reviewed_on=args.on,
                    findings=args.findings,
                )
            )
        if args.action == "reviews":
            return _rows(
                signage.list_reviews(store, sign_code=args.sign, limit=args.limit),
                [
                    ("id", "ID"),
                    ("sign_code", "SIGN"),
                    ("reviewed_on", "ON"),
                    ("outcome", "OUTCOME"),
                    ("reviewer_code", "REVIEWER"),
                ],
            )
        if args.action == "issue":
            return _one(
                signage.report_issue(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    reporter_code=args.reporter,
                    reported_on=args.on,
                    severity=args.severity,
                    description=args.description,
                )
            )
        if args.action == "issues":
            return _rows(
                signage.list_issues(
                    store,
                    sign_code=args.sign,
                    status=args.status,
                    kind=args.kind,
                    severity=args.severity,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("sign_code", "SIGN"),
                    ("kind", "KIND"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("reported_on", "REPORTED"),
                    ("age_days", "AGE_DAYS"),
                ],
            )
        if args.action == "issue-start":
            return _one(signage.start_issue(store, actor, args.issue_id))
        if args.action == "issue-resolve":
            return _one(
                signage.resolve_issue(
                    store,
                    actor,
                    args.issue_id,
                    keeper_code=args.keeper,
                    resolution=args.resolution,
                    resolved_on=args.on,
                    cost_cents=args.cost_cents,
                )
            )
        if args.action == "qr-check":
            return _one(
                signage.check_qr(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    ok=args.result == "ok",
                    checked_on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                signage.due_signs(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("exhibit_code", "EXHIBIT"),
                    ("next_review_due_on", "REVIEW_DUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(signage.signage_report(store, as_of=args.as_of))
    if command == "chemical":
        if args.action == "create":
            return _one(
                chemicals.create_chemical(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    hazard_class=args.hazard_class,
                    unit=args.unit,
                    signal_word=args.signal_word,
                    ppe=args.ppe,
                    sds_reference=args.sds_reference,
                    sds_reviewed_on=args.sds_reviewed_on,
                    sds_review_interval_days=args.sds_review_interval_days,
                    max_storage_temp_c=args.max_storage_temp_c,
                    reorder_level=args.reorder_level,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                chemicals.list_chemicals(
                    store,
                    hazard_class=args.hazard_class,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("hazard_class", "HAZARD"),
                    ("unit", "UNIT"),
                    ("on_hand", "ON_HAND"),
                    ("containers_on_site", "CONTAINERS"),
                    ("below_reorder", "BELOW_REORDER"),
                    ("sds_overdue", "SDS_OVERDUE"),
                ],
            )
        if args.action == "show":
            return _one(chemicals.get_chemical(store, args.code, as_of=args.as_of))
        if args.action == "sds-review":
            return _one(
                chemicals.record_sds_review(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    reviewed_on=args.on,
                    sds_reference=args.sds_reference,
                )
            )
        if args.action == "retire":
            return _one(
                chemicals.retire_chemical(store, actor, args.code, reason=args.reason)
            )
        if args.action == "area-create":
            return _one(
                chemicals.create_area(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    location=args.location,
                    ventilated=args.ventilated,
                    bunded=args.bunded,
                    max_temp_c=args.max_temp_c,
                    notes=args.notes,
                )
            )
        if args.action == "areas":
            return _rows(
                chemicals.list_areas(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("status", "STATUS"),
                    ("ventilated", "VENTILATED"),
                    ("bunded", "BUNDED"),
                    ("containers", "CONTAINERS"),
                ],
            )
        if args.action == "area-close":
            return _one(
                chemicals.close_area(store, actor, args.code, reason=args.reason)
            )
        if args.action == "receive":
            return _one(
                chemicals.receive_container(
                    store,
                    actor,
                    chemical_code=args.chemical,
                    area_code=args.area,
                    quantity=args.quantity,
                    received_on=args.on,
                    expires_on=args.expires_on,
                    label=args.label,
                    supplier=args.supplier,
                    cost_cents=args.cost_cents,
                    notes=args.notes,
                )
            )
        if args.action == "containers":
            return _rows(
                chemicals.list_containers(
                    store,
                    chemical_code=args.chemical,
                    area_code=args.area,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("chemical_code", "CHEMICAL"),
                    ("area_code", "AREA"),
                    ("quantity", "QTY"),
                    ("unit", "UNIT"),
                    ("status", "STATUS"),
                    ("expires_on", "EXPIRES"),
                    ("expired", "EXPIRED"),
                ],
            )
        if args.action == "container-show":
            return _one(
                chemicals.get_container(store, args.container_id, as_of=args.as_of)
            )
        if args.action == "dispense":
            return _one(
                chemicals.dispense(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    quantity=args.quantity,
                    moved_on=args.on,
                    tank_code=args.tank,
                    equipment_code=args.equipment,
                    notes=args.notes,
                )
            )
        if args.action == "return":
            return _one(
                chemicals.return_to_container(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    quantity=args.quantity,
                    moved_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "transfer":
            return _one(
                chemicals.transfer_container(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    to_area_code=args.to_area,
                    moved_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "dispose":
            return _one(
                chemicals.dispose_container(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    method=args.method,
                    moved_on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "spill":
            return _one(
                chemicals.record_spill(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    quantity=args.quantity,
                    moved_on=args.on,
                    description=args.description,
                )
            )
        if args.action == "clear-quarantine":
            return _one(
                chemicals.clear_quarantine(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    reason=args.reason,
                )
            )
        if args.action == "count":
            return _one(
                chemicals.count_container(
                    store,
                    actor,
                    args.container_id,
                    keeper_code=args.keeper,
                    counted_quantity=args.counted,
                    moved_on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "movements":
            return _rows(
                chemicals.list_movements(
                    store,
                    container_id=args.container,
                    chemical_code=args.chemical,
                    kind=args.kind,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("container_id", "CONTAINER"),
                    ("chemical_code", "CHEMICAL"),
                    ("kind", "KIND"),
                    ("quantity", "QTY"),
                    ("keeper_code", "KEEPER"),
                    ("moved_on", "ON"),
                ],
            )
        if args.action == "due":
            return _rows(
                chemicals.due_chemicals(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("hazard_class", "HAZARD"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                chemicals.chemical_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "pest":
        if args.action == "profile-create":
            return _one(
                pests.create_profile(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    category=args.category,
                    risk=args.risk,
                    notes=args.notes,
                )
            )
        if args.action == "profiles":
            return _rows(
                pests.list_profiles(
                    store,
                    category=args.category,
                    risk=args.risk,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("category", "CATEGORY"),
                    ("risk", "RISK"),
                    ("status", "STATUS"),
                    ("open_sightings", "OPEN"),
                    ("total_catches", "CATCHES"),
                ],
            )
        if args.action == "profile-show":
            return _one(pests.get_profile(store, args.code, as_of=args.as_of))
        if args.action == "profile-retire":
            return _one(
                pests.retire_profile(store, actor, args.code, reason=args.reason)
            )
        if args.action == "zone-create":
            return _one(
                pests.create_zone(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    sensitivity=args.sensitivity,
                    exhibit_code=args.exhibit,
                    location=args.location,
                    notes=args.notes,
                )
            )
        if args.action == "zones":
            return _rows(
                pests.list_zones(
                    store,
                    sensitivity=args.sensitivity,
                    status=args.status,
                    exhibit_code=args.exhibit,
                ),
                [
                    ("code", "CODE"),
                    ("sensitivity", "SENSITIVITY"),
                    ("exhibit_code", "EXHIBIT"),
                    ("status", "STATUS"),
                    ("active_monitors", "MONITORS"),
                    ("open_sightings", "OPEN"),
                ],
            )
        if args.action == "zone-close":
            return _one(pests.close_zone(store, actor, args.code, reason=args.reason))
        if args.action == "monitor-create":
            return _one(
                pests.create_monitor(
                    store,
                    actor,
                    code=args.code,
                    zone_code=args.zone,
                    kind=args.kind,
                    installed_on=args.installed_on,
                    check_interval_days=args.check_interval_days,
                    notes=args.notes,
                )
            )
        if args.action == "monitors":
            return _rows(
                pests.list_monitors(
                    store,
                    zone_code=args.zone,
                    kind=args.kind,
                    status=args.status,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("zone_code", "ZONE"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("next_due_on", "NEXT_DUE"),
                    ("overdue", "OVERDUE"),
                    ("total_catches", "CATCHES"),
                ],
            )
        if args.action == "monitor-show":
            return _one(pests.get_monitor(store, args.code, as_of=args.as_of))
        if args.action == "monitor-remove":
            return _one(
                pests.remove_monitor(
                    store,
                    actor,
                    args.code,
                    reason=args.reason,
                    removed_on=args.on,
                )
            )
        if args.action == "inspect":
            return _one(
                pests.record_inspection(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    result=args.result,
                    inspected_on=args.on,
                    catch_count=args.catch_count,
                    pest_code=args.pest,
                    notes=args.notes,
                )
            )
        if args.action == "inspections":
            return _rows(
                pests.list_inspections(
                    store,
                    monitor_code=args.monitor,
                    zone_code=args.zone,
                    result=args.result,
                    pest_code=args.pest,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("monitor_code", "MONITOR"),
                    ("zone_code", "ZONE"),
                    ("result", "RESULT"),
                    ("catch_count", "CATCH"),
                    ("pest_code", "PEST"),
                    ("inspected_on", "ON"),
                ],
            )
        if args.action == "sighting-report":
            return _one(
                pests.report_sighting(
                    store,
                    actor,
                    zone_code=args.zone,
                    reported_by=args.keeper,
                    description=args.description,
                    severity=args.severity,
                    pest_code=args.pest,
                    reported_on=args.on,
                )
            )
        if args.action == "sightings":
            return _rows(
                pests.list_sightings(
                    store,
                    zone_code=args.zone,
                    status=args.status,
                    severity=args.severity,
                    pest_code=args.pest,
                    as_of=args.as_of,
                ),
                [
                    ("id", "ID"),
                    ("zone_code", "ZONE"),
                    ("pest_code", "PEST"),
                    ("severity", "SEVERITY"),
                    ("status", "STATUS"),
                    ("age_days", "AGE_DAYS"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "sighting-close":
            return _one(
                pests.close_sighting(
                    store,
                    actor,
                    args.sighting_id,
                    keeper_code=args.keeper,
                    resolution=args.resolution,
                    closed_on=args.on,
                )
            )
        if args.action == "treat":
            return _one(
                pests.record_treatment(
                    store,
                    actor,
                    zone_code=args.zone,
                    keeper_code=args.keeper,
                    method=args.method,
                    treated_on=args.on,
                    chemical_code=args.chemical,
                    sighting_id=args.sighting,
                    area_closed=args.area_closed,
                    notes=args.notes,
                )
            )
        if args.action == "treatments":
            return _rows(
                pests.list_treatments(
                    store,
                    zone_code=args.zone,
                    method=args.method,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("zone_code", "ZONE"),
                    ("method", "METHOD"),
                    ("chemical_code", "CHEMICAL"),
                    ("keeper_code", "KEEPER"),
                    ("treated_on", "ON"),
                ],
            )
        if args.action == "due":
            return _rows(
                pests.due_pests(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("zone_code", "ZONE"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(pests.pest_report(store, as_of=args.as_of, days=args.days))
    if command == "waste":
        if args.action == "stream-create":
            return _one(
                waste.create_stream(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    category=args.category,
                    contamination_limit_percent=(args.contamination_limit_percent),
                    notes=args.notes,
                )
            )
        if args.action == "streams":
            return _rows(
                waste.list_streams(store, category=args.category, status=args.status),
                [
                    ("code", "CODE"),
                    ("category", "CATEGORY"),
                    ("status", "STATUS"),
                    ("active_bins", "BINS"),
                    ("accepted_kg", "ACCEPTED_KG"),
                    ("diverted", "DIVERTED"),
                ],
            )
        if args.action == "stream-show":
            return _one(waste.get_stream(store, args.code))
        if args.action == "stream-retire":
            return _one(
                waste.retire_stream(store, actor, args.code, reason=args.reason)
            )
        if args.action == "contractor-create":
            return _one(
                waste.create_contractor(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    licence_ref=args.licence_ref,
                    licence_expires_on=args.licence_expires_on,
                    licensed_hazardous=args.licensed_hazardous,
                    notes=args.notes,
                )
            )
        if args.action == "contractors":
            return _rows(
                waste.list_contractors(store, status=args.status, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("status", "STATUS"),
                    ("licensed_hazardous", "HAZARDOUS"),
                    ("licence_expires_on", "LICENCE_EXPIRES"),
                    ("licence_expired", "EXPIRED"),
                ],
            )
        if args.action == "contractor-status":
            return _one(
                waste.set_contractor_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "bin-create":
            return _one(
                waste.create_bin(
                    store,
                    actor,
                    code=args.code,
                    stream_code=args.stream,
                    location=args.location,
                    capacity_kg=args.capacity_kg,
                    exhibit_code=args.exhibit,
                    installed_on=args.installed_on,
                    collection_interval_days=args.collection_interval_days,
                    notes=args.notes,
                )
            )
        if args.action == "bins":
            return _rows(
                waste.list_bins(
                    store,
                    stream_code=args.stream,
                    status=args.status,
                    exhibit_code=args.exhibit,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("stream_code", "STREAM"),
                    ("location", "LOCATION"),
                    ("status", "STATUS"),
                    ("next_due_on", "NEXT_DUE"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "bin-show":
            return _one(waste.get_bin(store, args.code, as_of=args.as_of))
        if args.action == "bin-remove":
            return _one(
                waste.remove_bin(
                    store,
                    actor,
                    args.code,
                    reason=args.reason,
                    removed_on=args.on,
                )
            )
        if args.action == "collect":
            return _one(
                waste.record_collection(
                    store,
                    actor,
                    args.code,
                    contractor_code=args.contractor,
                    keeper_code=args.keeper,
                    weight_kg=args.weight_kg,
                    collected_on=args.on,
                    contamination_percent=args.contamination_percent,
                    outcome=args.outcome,
                    rejection_reason=args.rejection_reason,
                    manifest_ref=args.manifest_ref,
                    cost_cents=args.cost_cents,
                    overfill_reason=args.overfill_reason,
                    notes=args.notes,
                )
            )
        if args.action == "collections":
            return _rows(
                waste.list_collections(
                    store,
                    bin_code=args.bin,
                    stream_code=args.stream,
                    contractor_code=args.contractor,
                    outcome=args.outcome,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("bin_code", "BIN"),
                    ("stream_code", "STREAM"),
                    ("weight_kg", "KG"),
                    ("contamination_percent", "CONTAMINATION"),
                    ("outcome", "OUTCOME"),
                    ("collected_on", "ON"),
                ],
            )
        if args.action == "goal-set":
            return _one(
                waste.set_goal(
                    store,
                    actor,
                    month=args.month,
                    diversion_target_percent=args.diversion_target_percent,
                    keeper_code=args.keeper,
                    notes=args.notes,
                )
            )
        if args.action == "goals":
            return _rows(
                waste.list_goals(store),
                [
                    ("month", "MONTH"),
                    ("diversion_target_percent", "TARGET_PERCENT"),
                    ("set_by", "SET_BY"),
                ],
            )
        if args.action == "due":
            return _rows(
                waste.due_waste(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("stream_code", "STREAM"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(waste.waste_report(store, as_of=args.as_of, days=args.days))
    if command == "lab":
        if args.action == "analyte-create":
            return _one(
                lab.create_analyte(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    unit=args.unit,
                    sample_kind=args.sample_kind,
                    method=args.method,
                    turnaround_days=args.turnaround_days,
                    notes=args.notes,
                )
            )
        if args.action == "analytes":
            return _rows(
                lab.list_analytes(
                    store, sample_kind=args.sample_kind, status=args.status
                ),
                [
                    ("code", "CODE"),
                    ("name", "NAME"),
                    ("unit", "UNIT"),
                    ("sample_kind", "SAMPLE"),
                    ("status", "STATUS"),
                    ("reference_ranges", "RANGES"),
                    ("open_samples", "OPEN"),
                ],
            )
        if args.action == "analyte-retire":
            return _one(lab.retire_analyte(store, actor, args.code, reason=args.reason))
        if args.action == "range-set":
            return _one(
                lab.set_reference_range(
                    store,
                    actor,
                    analyte_code=args.analyte,
                    species_code=args.species,
                    low=args.low,
                    high=args.high,
                    critical_low=args.critical_low,
                    critical_high=args.critical_high,
                    life_stage=args.life_stage,
                    notes=args.notes,
                )
            )
        if args.action == "ranges":
            return _rows(
                lab.list_reference_ranges(
                    store, analyte_code=args.analyte, species_code=args.species
                ),
                [
                    ("analyte_code", "ANALYTE"),
                    ("species_code", "SPECIES"),
                    ("life_stage", "STAGE"),
                    ("low_value", "LOW"),
                    ("high_value", "HIGH"),
                    ("critical_low", "CRIT_LOW"),
                    ("critical_high", "CRIT_HIGH"),
                ],
            )
        if args.action == "order-create":
            return _one(
                lab.create_order(
                    store,
                    actor,
                    code=args.code,
                    specimen_code=args.specimen,
                    requested_by=args.keeper,
                    reason=args.reason,
                    kind=args.kind,
                    priority=args.priority,
                    ordered_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "orders":
            return _rows(
                lab.list_orders(
                    store,
                    specimen_code=args.specimen,
                    status=args.status,
                    priority=args.priority,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("specimen_code", "SPECIMEN"),
                    ("kind", "KIND"),
                    ("priority", "PRIORITY"),
                    ("status", "STATUS"),
                    ("due_on", "DUE"),
                    ("pending", "PENDING"),
                    ("overdue", "OVERDUE"),
                ],
            )
        if args.action == "order-show":
            order = lab.get_order(store, args.code, as_of=args.as_of)
            return _one(order)
        if args.action == "order-cancel":
            order = lab.cancel_order(
                store, actor, args.code, reason=args.reason, cancelled_on=args.on
            )
            return _one(order)
        if args.action == "sample-add":
            sample = lab.add_sample(
                store,
                actor,
                args.order,
                code=args.code,
                analyte_code=args.analyte,
                collected_by=args.keeper,
                collected_on=args.on,
                volume_ml=args.volume_ml,
                location=args.location,
                notes=args.notes,
            )
            return _one(sample)
        if args.action == "samples":
            return _rows(
                lab.list_samples(
                    store,
                    order_code=args.order,
                    analyte_code=args.analyte,
                    status=args.status,
                    specimen_code=args.specimen,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("order_code", "ORDER"),
                    ("analyte_code", "ANALYTE"),
                    ("specimen_code", "SPECIMEN"),
                    ("status", "STATUS"),
                    ("collected_on", "COLLECTED"),
                    ("result_flag", "FLAG"),
                ],
            )
        if args.action == "sample-show":
            sample = lab.get_sample(store, args.code)
            return _one(sample)
        if args.action == "sample-receive":
            sample = lab.receive_sample(
                store,
                actor,
                args.code,
                keeper_code=args.keeper,
                on=args.on,
                location=args.location,
            )
            return _one(sample)
        if args.action == "sample-start":
            sample = lab.start_analysis(
                store,
                actor,
                args.code,
                keeper_code=args.keeper,
                on=args.on,
                location=args.location,
            )
            return _one(sample)
        if args.action == "sample-reject":
            sample = lab.reject_sample(
                store,
                actor,
                args.code,
                keeper_code=args.keeper,
                reason=args.reason,
                on=args.on,
            )
            return _one(sample)
        if args.action == "sample-recollect":
            sample = lab.recollect_sample(
                store,
                actor,
                args.code,
                new_code=args.new_code,
                collected_by=args.keeper,
                collected_on=args.on,
                volume_ml=args.volume_ml,
                location=args.location,
                notes=args.notes,
            )
            return _one(sample)
        if args.action == "result-report":
            return _one(
                lab.report_result(
                    store,
                    actor,
                    args.code,
                    value=args.value,
                    reported_by=args.keeper,
                    reported_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "results":
            return _rows(
                lab.list_results(
                    store,
                    specimen_code=args.specimen,
                    analyte_code=args.analyte,
                    flag=args.flag,
                    unacknowledged_critical=args.unacknowledged_critical,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("sample_code", "SAMPLE"),
                    ("analyte_code", "ANALYTE"),
                    ("specimen_code", "SPECIMEN"),
                    ("value", "VALUE"),
                    ("unit", "UNIT"),
                    ("flag", "FLAG"),
                    ("acknowledged", "ACK"),
                ],
            )
        if args.action == "result-ack":
            return _one(
                lab.acknowledge_result(
                    store,
                    actor,
                    args.result_id,
                    keeper_code=args.keeper,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "due":
            return _rows(
                lab.due_lab(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("specimen_code", "SPECIMEN"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            report = lab.lab_report(store, as_of=args.as_of, days=args.days)
            return _one(report)
    if command == "diveplan":
        if args.action == "plan-create":
            return _one(
                diveops.create_plan(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    purpose=args.purpose,
                    planned_on=args.on,
                    start_time=args.start_time,
                    planned_duration_minutes=args.duration_minutes,
                    max_depth_m=args.max_depth_m,
                    notes=args.notes,
                )
            )
        if args.action == "plans":
            return _rows(
                diveops.list_plans(
                    store,
                    tank_code=args.tank,
                    status=args.status,
                    planned_on=args.on,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("purpose", "PURPOSE"),
                    ("planned_on", "ON"),
                    ("start_time", "START"),
                    ("status", "STATUS"),
                    ("supervisor", "SUPERVISOR"),
                ],
            )
        if args.action == "plan-show":
            return _one(diveops.get_plan(store, args.code))
        if args.action == "team-add":
            return _one(
                diveops.add_team_member(
                    store, actor, args.code, keeper_code=args.keeper, role=args.role
                )
            )
        if args.action == "team-remove":
            return _one(
                diveops.remove_team_member(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    reason=args.reason,
                )
            )
        if args.action == "check":
            return _one(
                diveops.record_check(
                    store,
                    actor,
                    args.code,
                    item=args.item,
                    keeper_code=args.keeper,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "cylinder-create":
            return _one(
                diveops.create_cylinder(
                    store,
                    actor,
                    code=args.code,
                    size_litres=args.size_litres,
                    last_visual_on=args.last_visual_on,
                    last_hydro_on=args.last_hydro_on,
                    visual_interval_days=args.visual_interval_days,
                    hydro_interval_days=args.hydro_interval_days,
                    notes=args.notes,
                )
            )
        if args.action == "cylinders":
            return _rows(
                diveops.list_cylinders(store, status=args.status, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("size_litres", "LITRES"),
                    ("status", "STATUS"),
                    ("visual_due_on", "VISUAL_DUE"),
                    ("hydro_due_on", "HYDRO_DUE"),
                    ("inspection_overdue", "OVERDUE"),
                ],
            )
        if args.action == "cylinder-status":
            return _one(
                diveops.set_cylinder_status(
                    store, actor, args.code, args.status, reason=args.reason
                )
            )
        if args.action == "cylinder-inspection":
            return _one(
                diveops.record_inspection(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    on=args.on,
                    keeper_code=args.keeper,
                )
            )
        if args.action == "cylinder-assign":
            return _one(
                diveops.assign_cylinder(
                    store,
                    actor,
                    args.code,
                    cylinder_code=args.cylinder,
                    keeper_code=args.keeper,
                    start_bar=args.start_bar,
                )
            )
        if args.action == "cylinder-end":
            return _one(
                diveops.record_end_pressure(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    end_bar=args.end_bar,
                )
            )
        if args.action == "approve":
            return _one(
                diveops.approve_plan(
                    store, actor, args.code, approver_code=args.keeper, on=args.on
                )
            )
        if args.action == "enter":
            return _one(
                diveops.enter_water(
                    store, actor, args.code, on=args.on, start_time=args.start_time
                )
            )
        if args.action == "complete":
            return _one(
                diveops.complete_plan(
                    store,
                    actor,
                    args.code,
                    actual_duration_minutes=args.duration_minutes,
                    findings=args.findings,
                    visibility_m=args.visibility_m,
                    water_temp_c=args.water_temp_c,
                    incident_code=args.incident,
                )
            )
        if args.action == "abort":
            return _one(
                diveops.abort_plan(
                    store,
                    actor,
                    args.code,
                    reason=args.reason,
                    incident_code=args.incident,
                )
            )
        if args.action == "cancel":
            return _one(
                diveops.cancel_plan(store, actor, args.code, reason=args.reason)
            )
        if args.action == "due":
            return _rows(
                diveops.due_diveops(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(diveops.diveops_report(store, as_of=args.as_of, days=args.days))
    if command == "enrichment":
        if args.action == "approve":
            return _one(
                enrichment.approve_item(
                    store,
                    actor,
                    item_code=args.code,
                    species_code=args.species,
                    keeper_code=args.keeper,
                    on=args.on,
                    conditions=args.conditions,
                )
            )
        if args.action == "approvals":
            return _rows(
                enrichment.list_approvals(
                    store,
                    item_code=args.item,
                    species_code=args.species,
                    status=args.status,
                ),
                [
                    ("item_code", "ITEM"),
                    ("item_kind", "KIND"),
                    ("species_code", "SPECIES"),
                    ("status", "STATUS"),
                    ("approved_by", "APPROVED_BY"),
                ],
            )
        if args.action == "suspend":
            return _one(
                enrichment.suspend_approval(
                    store,
                    actor,
                    item_code=args.code,
                    species_code=args.species,
                    reason=args.reason,
                )
            )
        if args.action == "plan-create":
            return _one(
                enrichment.create_plan(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    name=args.name,
                    variety_window_days=args.variety_window_days,
                    min_kinds=args.min_kinds,
                    min_avg_engagement=args.min_avg_engagement,
                    starts_on=args.starts_on,
                    notes=args.notes,
                )
            )
        if args.action == "plans":
            return _rows(
                enrichment.list_plans(
                    store, tank_code=args.tank, status=args.status, as_of=args.as_of
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("window_kinds", "KINDS"),
                    ("min_kinds", "MIN_KINDS"),
                    ("window_avg_engagement", "ENGAGEMENT"),
                    ("next_slot_on", "NEXT_SLOT"),
                ],
            )
        if args.action == "plan-show":
            return _one(enrichment.get_plan(store, args.code, as_of=args.as_of))
        if args.action == "plan-status":
            return _one(
                enrichment.set_plan_status(
                    store,
                    actor,
                    args.code,
                    args.status,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "schedule":
            return _one(
                enrichment.schedule_slot(
                    store,
                    actor,
                    args.code,
                    item_code=args.item,
                    keeper_code=args.keeper,
                    scheduled_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "slots":
            return _rows(
                enrichment.list_slots(
                    store,
                    plan_code=args.plan,
                    item_code=args.item,
                    status=args.status,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("plan_code", "PLAN"),
                    ("item_code", "ITEM"),
                    ("item_kind", "KIND"),
                    ("scheduled_on", "ON"),
                    ("status", "STATUS"),
                    ("engagement", "ENGAGEMENT"),
                    ("response_score", "RESPONSE"),
                ],
            )
        if args.action == "complete":
            return _one(
                enrichment.complete_slot(
                    store,
                    actor,
                    args.slot_id,
                    keeper_code=args.keeper,
                    engagement=args.engagement,
                    outcome=args.outcome,
                    duration_minutes=args.duration_minutes,
                    specimen_code=args.specimen,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "skip":
            return _one(
                enrichment.skip_slot(
                    store, actor, args.slot_id, reason=args.reason, on=args.on
                )
            )
        if args.action == "care":
            return _one(
                enrichment.item_care(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    keeper_code=args.keeper,
                    on=args.on,
                    reason=args.reason,
                )
            )
        if args.action == "item-states":
            return _rows(
                enrichment.list_item_states(store, state=args.state, as_of=args.as_of),
                [
                    ("item_code", "ITEM"),
                    ("item_kind", "KIND"),
                    ("state", "STATE"),
                    ("since_on", "SINCE"),
                    ("days_in_state", "DAYS"),
                ],
            )
        if args.action == "item-state":
            return _one(enrichment.get_item_state(store, args.code, as_of=args.as_of))
        if args.action == "due":
            return _rows(
                enrichment.due_enrichment(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                enrichment.enrichment_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "habitat":
        if args.action == "create":
            return _one(
                habitat.create_feature(
                    store,
                    actor,
                    code=args.code,
                    tank_code=args.tank,
                    name=args.name,
                    kind=args.kind,
                    material=args.material,
                    footprint_m2=args.footprint_m2,
                    coverage_percent=args.coverage_percent,
                    inspection_interval_days=args.inspection_interval_days,
                    planned_on=args.planned_on,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                habitat.list_features(
                    store,
                    tank_code=args.tank,
                    kind=args.kind,
                    status=args.status,
                    flagged=args.flagged,
                    as_of=args.as_of,
                ),
                [
                    ("code", "CODE"),
                    ("tank_code", "TANK"),
                    ("kind", "KIND"),
                    ("status", "STATUS"),
                    ("coverage_percent", "COVERAGE"),
                    ("flagged", "FLAGGED"),
                    ("next_inspection_on", "NEXT_INSPECTION"),
                ],
            )
        if args.action == "show":
            return _one(habitat.get_feature(store, args.code, as_of=args.as_of))
        if args.action == "install":
            return _one(
                habitat.install_feature(
                    store, actor, args.code, keeper_code=args.keeper, on=args.on
                )
            )
        if args.action == "quarantine":
            return _one(
                habitat.set_feature_quarantine(
                    store,
                    actor,
                    args.code,
                    quarantined=True,
                    keeper_code=args.keeper,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "release":
            return _one(
                habitat.set_feature_quarantine(
                    store,
                    actor,
                    args.code,
                    quarantined=False,
                    keeper_code=args.keeper,
                    on=args.on,
                )
            )
        if args.action == "inspect":
            return _one(
                habitat.inspect_feature(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    cover_percent=args.cover_percent,
                    algae_percent=args.algae_percent,
                    stability_score=args.stability_score,
                    condition_score=args.condition_score,
                    action_required=args.action_required,
                    on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "inspections":
            return _rows(
                habitat.list_inspections(
                    store, feature_code=args.feature, limit=args.limit
                ),
                [
                    ("id", "ID"),
                    ("feature_code", "FEATURE"),
                    ("inspected_on", "ON"),
                    ("cover_percent", "COVER"),
                    ("algae_percent", "ALGAE"),
                    ("stability_score", "STABILITY"),
                    ("action_required", "ACTION"),
                ],
            )
        if args.action == "work-schedule":
            return _one(
                habitat.schedule_work(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    keeper_code=args.keeper,
                    scheduled_on=args.on,
                    notes=args.notes,
                )
            )
        if args.action == "work-list":
            return _rows(
                habitat.list_work(
                    store,
                    feature_code=args.feature,
                    status=args.status,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("feature_code", "FEATURE"),
                    ("kind", "KIND"),
                    ("scheduled_on", "ON"),
                    ("status", "STATUS"),
                    ("keeper_code", "KEEPER"),
                ],
            )
        if args.action == "work-complete":
            return _one(
                habitat.complete_work(
                    store,
                    actor,
                    args.work_id,
                    keeper_code=args.keeper,
                    on=args.on,
                    new_coverage_percent=args.new_coverage_percent,
                    notes=args.notes,
                )
            )
        if args.action == "work-cancel":
            return _one(
                habitat.cancel_work(
                    store, actor, args.work_id, reason=args.reason, on=args.on
                )
            )
        if args.action == "remove":
            return _one(
                habitat.remove_feature(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                habitat.due_habitat(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("tank_code", "TANK"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(habitat.habitat_report(store, as_of=args.as_of, days=args.days))
    if command == "education":
        if args.action == "programme-create":
            return _one(
                education.create_programme(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    audience=args.audience,
                    age_min=args.age_min,
                    age_max=args.age_max,
                    capacity=args.capacity,
                    duration_minutes=args.duration_minutes,
                    fee_cents=args.fee_cents,
                    max_children_per_adult=args.max_children_per_adult,
                    learning_outcomes=args.learning_outcomes,
                    notes=args.notes,
                )
            )
        if args.action == "programmes":
            return _rows(
                education.list_programmes(
                    store, audience=args.audience, status=args.status
                ),
                [
                    ("code", "CODE"),
                    ("audience", "AUDIENCE"),
                    ("age_min", "AGE_MIN"),
                    ("age_max", "AGE_MAX"),
                    ("capacity", "CAPACITY"),
                    ("fee_cents", "FEE_CENTS"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "programme-show":
            return _one(education.get_programme(store, args.code))
        if args.action == "programme-status":
            return _one(
                education.set_programme_status(
                    store,
                    actor,
                    args.code,
                    args.status,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "session-schedule":
            return _one(
                education.schedule_session(
                    store,
                    actor,
                    args.code,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    session_on=args.on,
                    start_time=args.start_time,
                    educator_code=args.educator,
                    safeguarding_lead_code=args.safeguarding_lead,
                    notes=args.notes,
                )
            )
        if args.action == "sessions":
            return _rows(
                education.list_sessions(
                    store,
                    programme_code=args.programme,
                    status=args.status,
                    educator_code=args.educator,
                    limit=args.limit,
                ),
                [
                    ("id", "ID"),
                    ("programme_code", "PROGRAMME"),
                    ("session_on", "ON"),
                    ("start_time", "START"),
                    ("status", "STATUS"),
                    ("booked_party", "BOOKED"),
                    ("capacity", "CAPACITY"),
                    ("educator_code", "EDUCATOR"),
                ],
            )
        if args.action == "session-show":
            return _one(education.get_session(store, args.session_id))
        if args.action == "session-assign":
            return _one(
                education.assign_session_staff(
                    store,
                    actor,
                    args.session_id,
                    educator_code=args.educator,
                    safeguarding_lead_code=args.safeguarding_lead,
                )
            )
        if args.action == "session-check-in":
            return _one(
                education.check_in_session(store, actor, args.session_id, on=args.on)
            )
        if args.action == "session-complete":
            return _one(
                education.complete_session(store, actor, args.session_id, on=args.on)
            )
        if args.action == "session-cancel":
            return _one(
                education.cancel_session(
                    store,
                    actor,
                    args.session_id,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "book":
            return _one(
                education.book_group(
                    store,
                    actor,
                    args.session_id,
                    group_name=args.group,
                    children=args.children,
                    adults=args.adults,
                    youngest_age=args.youngest_age,
                    oldest_age=args.oldest_age,
                    contact_email=args.contact_email,
                    booked_on=args.booked_on,
                    allow_waitlist=not args.no_waitlist,
                )
            )
        if args.action == "bookings":
            return _rows(
                education.list_bookings(
                    store, session_id=args.session, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("session_id", "SESSION"),
                    ("group_name", "GROUP"),
                    ("children", "CHILDREN"),
                    ("adults", "ADULTS"),
                    ("status", "STATUS"),
                    ("fee_cents", "FEE_CENTS"),
                ],
            )
        if args.action == "booking-cancel":
            return _one(
                education.cancel_booking(
                    store,
                    actor,
                    args.booking_id,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "booking-check-in":
            return _one(education.check_in_booking(store, actor, args.booking_id))
        if args.action == "booking-attend":
            return _one(
                education.record_attendance(
                    store,
                    actor,
                    args.booking_id,
                    attended_children=args.attended_children,
                    attended_adults=args.attended_adults,
                )
            )
        if args.action == "booking-no-show":
            return _one(education.mark_no_show(store, actor, args.booking_id))
        if args.action == "feedback":
            return _one(
                education.record_feedback(
                    store,
                    actor,
                    args.session_id,
                    score=args.score,
                    comment=args.comment,
                    on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                education.due_education(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("session_id", "SESSION"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                education.education_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "feedback":
        if args.action == "create":
            return _one(
                feedback.create_case(
                    store,
                    actor,
                    code=args.code,
                    channel=args.channel,
                    category=args.category,
                    rating=args.rating,
                    summary=args.summary,
                    visit_on=args.visit_on,
                    reported_on=args.reported_on,
                    exhibit_code=args.exhibit,
                    event_code=args.event,
                    contact_name=args.contact_name,
                    contact_email=args.contact_email,
                    notes=args.notes,
                )
            )
        if args.action == "list":
            return _rows(
                feedback.list_cases(
                    store,
                    status=args.status,
                    category=args.category,
                    priority=args.priority,
                    exhibit_code=args.exhibit,
                    assignee_code=args.assignee,
                    as_of=args.as_of,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("category", "CATEGORY"),
                    ("rating", "RATING"),
                    ("priority", "PRIORITY"),
                    ("status", "STATUS"),
                    ("assignee_code", "ASSIGNEE"),
                    ("sla_due_on", "SLA_DUE"),
                ],
            )
        if args.action == "show":
            return _one(feedback.get_case(store, args.code, as_of=args.as_of))
        if args.action == "assign":
            return _one(
                feedback.assign_case(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    on=args.on,
                )
            )
        if args.action in ("triage", "start", "close"):
            target = {
                "triage": "triaged",
                "start": "in-progress",
                "close": "closed",
            }[args.action]
            return _one(
                feedback.transition_case(
                    store,
                    actor,
                    args.code,
                    target,
                    keeper_code=args.keeper,
                    on=args.on,
                )
            )
        if args.action == "respond":
            return _one(
                feedback.respond_to_case(
                    store,
                    actor,
                    args.code,
                    keeper_code=args.keeper,
                    kind=args.kind,
                    body=args.body,
                    on=args.on,
                )
            )
        if args.action == "responses":
            return _rows(
                feedback.list_responses(store, args.code),
                [
                    ("id", "ID"),
                    ("keeper_code", "KEEPER"),
                    ("kind", "KIND"),
                    ("responded_on", "ON"),
                    ("body", "BODY"),
                ],
            )
        if args.action == "compensate":
            return _one(
                feedback.set_compensation(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    amount_cents=args.amount_cents,
                    approved_by=args.approved_by,
                    on=args.on,
                )
            )
        if args.action == "link-safety":
            return _one(
                feedback.link_safety(
                    store,
                    actor,
                    args.code,
                    incident_code=args.incident,
                    reference=args.reference,
                    on=args.on,
                )
            )
        if args.action == "resolve":
            return _one(
                feedback.transition_case(
                    store,
                    actor,
                    args.code,
                    "resolved",
                    keeper_code=args.keeper,
                    resolution_note=args.resolution_note,
                    on=args.on,
                )
            )
        if args.action == "reopen":
            return _one(
                feedback.transition_case(
                    store,
                    actor,
                    args.code,
                    "in-progress",
                    keeper_code=args.keeper,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "due":
            return _rows(
                feedback.due_feedback(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("category", "CATEGORY"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(
                feedback.feedback_report(store, as_of=args.as_of, days=args.days)
            )
    if command == "media":
        if args.action == "create":
            return _one(
                media.create_request(
                    store,
                    actor,
                    code=args.code,
                    outlet=args.outlet,
                    kind=args.kind,
                    purpose=args.purpose,
                    shoot_on=args.shoot_on,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    crew_size=args.crew_size,
                    contact_name=args.contact_name,
                    contact_email=args.contact_email,
                    exhibit_code=args.exhibit,
                    tank_code=args.tank,
                    flash=args.flash,
                    night_work=args.night_work,
                    animal_interaction=args.animal_interaction,
                    drone=args.drone,
                    insurance_reference=args.insurance_reference,
                    insurance_expiry_on=args.insurance_expiry_on,
                    notes=args.notes,
                    on=args.on,
                )
            )
        if args.action == "list":
            return _rows(
                media.list_requests(
                    store,
                    status=args.status,
                    kind=args.kind,
                    exhibit_code=args.exhibit,
                    as_of=args.as_of,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("outlet", "OUTLET"),
                    ("kind", "KIND"),
                    ("shoot_on", "SHOOT"),
                    ("crew_size", "CREW"),
                    ("status", "STATUS"),
                    ("fee_cents", "FEE_CENTS"),
                ],
            )
        if args.action == "show":
            return _one(media.get_request(store, args.code, as_of=args.as_of))
        if args.action == "review":
            return _one(
                media.start_review(
                    store, actor, args.code, reviewer_code=args.reviewer, on=args.on
                )
            )
        if args.action == "escort":
            return _one(
                media.assign_escort(
                    store, actor, args.code, keeper_code=args.keeper, on=args.on
                )
            )
        if args.action == "welfare":
            return _one(
                media.welfare_signoff(
                    store, actor, args.code, keeper_code=args.keeper, on=args.on
                )
            )
        if args.action == "waive-fee":
            return _one(
                media.waive_fee(
                    store,
                    actor,
                    args.code,
                    approved_by=args.approved_by,
                    reason=args.reason,
                    on=args.on,
                )
            )
        if args.action == "insurance":
            return _one(
                media.record_insurance(
                    store,
                    actor,
                    args.code,
                    reference=args.reference,
                    expiry_on=args.expiry_on,
                    on=args.on,
                )
            )
        if args.action == "pay":
            return _one(
                media.record_payment(
                    store, actor, args.code, amount_cents=args.amount_cents, on=args.on
                )
            )
        if args.action == "approve":
            return _one(
                media.approve_request(
                    store, actor, args.code, conditions=args.conditions, on=args.on
                )
            )
        if args.action == "decline":
            return _one(
                media.decline_request(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "schedule":
            return _one(media.schedule_request(store, actor, args.code, on=args.on))
        if args.action == "complete":
            return _one(media.complete_request(store, actor, args.code, on=args.on))
        if args.action == "cancel":
            return _one(
                media.cancel_request(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "footage":
            return _one(media.record_footage(store, actor, args.code, on=args.on))
        if args.action == "publish":
            return _one(
                media.record_publication(
                    store, actor, args.code, url=args.url, on=args.on
                )
            )
        if args.action == "due":
            return _rows(
                media.due_media(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("outlet", "OUTLET"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(media.media_report(store, as_of=args.as_of, days=args.days))
    if command == "hire":
        if args.action == "space-create":
            return _one(
                venue.create_space(
                    store,
                    actor,
                    code=args.code,
                    name=args.name,
                    kind=args.kind,
                    standing_capacity=args.standing_capacity,
                    seated_capacity=args.seated_capacity,
                    hourly_rate_cents=args.hourly_rate_cents,
                    exhibit_code=args.exhibit,
                    min_minutes=args.min_minutes,
                    setup_minutes=args.setup_minutes,
                    teardown_minutes=args.teardown_minutes,
                    after_hours_allowed=args.after_hours,
                    notes=args.notes,
                )
            )
        if args.action == "space-list":
            return _rows(
                venue.list_spaces(store, status=args.status),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("standing_capacity", "STANDING"),
                    ("seated_capacity", "SEATED"),
                    ("hourly_rate_cents", "RATE_CENTS"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "space-show":
            return _one(venue.get_space(store, args.code))
        if args.action == "space-retire":
            return _one(
                venue.retire_space(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "create":
            return _one(
                venue.create_booking(
                    store,
                    actor,
                    code=args.code,
                    space_code=args.space,
                    client_name=args.client,
                    client_kind=args.client_kind,
                    event_on=args.event_on,
                    start_time=args.start_time,
                    end_time=args.end_time,
                    guests=args.guests,
                    layout=args.layout,
                    charity_number=args.charity_number,
                    contact_email=args.contact_email,
                    notes=args.notes,
                    on=args.on,
                )
            )
        if args.action == "list":
            return _rows(
                venue.list_bookings(
                    store,
                    status=args.status,
                    space_code=args.space,
                    client_kind=args.client_kind,
                    as_of=args.as_of,
                    limit=args.limit,
                ),
                [
                    ("code", "CODE"),
                    ("space_code", "SPACE"),
                    ("client_name", "CLIENT"),
                    ("event_on", "EVENT"),
                    ("start_time", "START"),
                    ("guests", "GUESTS"),
                    ("status", "STATUS"),
                    ("total_cents", "TOTAL_CENTS"),
                ],
            )
        if args.action == "show":
            return _one(venue.get_booking(store, args.code, as_of=args.as_of))
        if args.action == "hold":
            return _one(
                venue.hold_booking(
                    store, actor, args.code, hold_days=args.hold_days, on=args.on
                )
            )
        if args.action == "addon":
            return _one(
                venue.add_addon(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    quantity=args.quantity,
                    unit_cents=args.unit_cents,
                    description=args.description,
                    keeper_code=args.keeper,
                    on=args.on,
                )
            )
        if args.action == "addons":
            return _rows(
                venue.list_addons(store, args.code),
                [
                    ("id", "ID"),
                    ("kind", "KIND"),
                    ("quantity", "QTY"),
                    ("unit_cents", "UNIT_CENTS"),
                    ("total_cents", "TOTAL_CENTS"),
                    ("keeper_code", "KEEPER"),
                ],
            )
        if args.action == "duty-manager":
            return _one(
                venue.set_duty_manager(
                    store, actor, args.code, keeper_code=args.keeper, on=args.on
                )
            )
        if args.action == "pay":
            return _one(
                venue.record_payment(
                    store,
                    actor,
                    args.code,
                    kind=args.kind,
                    amount_cents=args.amount_cents,
                    on=args.on,
                )
            )
        if args.action == "confirm":
            return _one(venue.confirm_booking(store, actor, args.code, on=args.on))
        if args.action == "complete":
            return _one(
                venue.complete_booking(
                    store,
                    actor,
                    args.code,
                    actual_guests=args.actual_guests,
                    on=args.on,
                )
            )
        if args.action == "cancel":
            return _one(
                venue.cancel_booking(
                    store, actor, args.code, reason=args.reason, on=args.on
                )
            )
        if args.action == "no-show":
            return _one(venue.mark_no_show(store, actor, args.code, on=args.on))
        if args.action == "expire-holds":
            return _rows(
                venue.expire_holds(store, actor, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("space_code", "SPACE"),
                    ("event_on", "EVENT"),
                    ("refund_cents", "REFUND_CENTS"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "due":
            return _rows(
                venue.due_hire(store, as_of=args.as_of),
                [
                    ("code", "CODE"),
                    ("kind", "KIND"),
                    ("space_code", "SPACE"),
                    ("overdue", "OVERDUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "report":
            return _one(venue.hire_report(store, as_of=args.as_of, days=args.days))
    raise ReeflyError(f"unknown command {command!r}", code="unknown_command")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        with Store(args.db) as store:
            payload, text = dispatch(store, args)
    except ReeflyError as exc:
        if args.json:
            print(to_json(exc.as_dict()), file=sys.stderr)
        else:
            print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return exc.exit_code
    print(to_json(payload) if args.json else text)
    return 0
