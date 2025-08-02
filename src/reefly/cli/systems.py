"""Utility, air-handling, effluent and circulation commands."""

from __future__ import annotations

import argparse

from reefly import (
    air,
    circulation,
    effluent,
    utilities,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.errors import ValidationError
from reefly.store import Store


def register(sub: SubParsers) -> None:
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

    circ = sub.add_parser("circulation", help="flow and turnover audits")
    circ_sub = circ.add_subparsers(dest="action", required=True)
    target = circ_sub.add_parser("target-set")
    target.add_argument("--tank", required=True)
    target.add_argument("--turnover-per-hour", type=float, required=True)
    target.add_argument("--max-dead-zone-percent", type=float, default=20.0)
    target.add_argument("--replace", action="store_true")
    target.add_argument("--notes", default="")
    targets = circ_sub.add_parser("targets")
    targets.add_argument("--tank")
    targets.add_argument("--status")
    survey = circ_sub.add_parser("survey")
    survey.add_argument("--tank", required=True)
    survey.add_argument("--return-flow-lph", type=float, required=True)
    survey.add_argument("--intank-flow-lph", type=float, default=0.0)
    survey.add_argument("--surveyed-on")
    survey.add_argument(
        "--point",
        action="append",
        default=[],
        help="zone:velocity_cm_s, repeatable",
    )
    survey.add_argument("--notes", default="")
    surveys = circ_sub.add_parser("surveys")
    surveys.add_argument("--tank")
    surveys.add_argument("--verdict")
    show = circ_sub.add_parser("survey-show")
    show.add_argument("survey_id", type=int)
    actions = circ_sub.add_parser("actions")
    actions.add_argument("--tank")
    actions.add_argument("--status")
    note = circ_sub.add_parser("action-note")
    note.add_argument("action_id", type=int)
    note.add_argument("--note", required=True)
    due = circ_sub.add_parser("due")
    due.add_argument("--as-of")
    report = circ_sub.add_parser("report")
    report.add_argument("--as-of")


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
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

    if command == "circulation":
        if args.action == "target-set":
            return _one(
                circulation.set_target(
                    store,
                    actor,
                    tank_code=args.tank,
                    turnover_per_hour=args.turnover_per_hour,
                    max_dead_zone_percent=args.max_dead_zone_percent,
                    replace=args.replace,
                    notes=args.notes,
                )
            )
        if args.action == "targets":
            return _rows(
                circulation.list_targets(
                    store, tank_code=args.tank, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("turnover_per_hour", "TURNOVER_X"),
                    ("max_dead_zone_percent", "MAX_DEAD_PCT"),
                    ("status", "STATUS"),
                ],
            )
        if args.action == "survey":
            points = []
            for raw in args.point:
                zone, sep, velocity = raw.partition(":")
                if not sep:
                    raise ValidationError(
                        f"--point must be zone:velocity_cm_s; got {raw!r}",
                        code="invalid_point",
                    )
                try:
                    points.append((zone, float(velocity)))
                except ValueError:
                    raise ValidationError(
                        f"--point velocity must be a number; got {raw!r}",
                        code="invalid_point",
                    ) from None
            return _one(
                circulation.record_survey(
                    store,
                    actor,
                    tank_code=args.tank,
                    return_flow_lph=args.return_flow_lph,
                    intank_flow_lph=args.intank_flow_lph,
                    surveyed_on=args.surveyed_on,
                    points=points,
                    notes=args.notes,
                )
            )
        if args.action == "surveys":
            return _rows(
                circulation.list_surveys(
                    store, tank_code=args.tank, verdict=args.verdict
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("surveyed_on", "SURVEYED"),
                    ("turnover_per_hour", "TURNOVER_X"),
                    ("dead_zone_percent", "DEAD_PCT"),
                    ("verdict", "VERDICT"),
                ],
            )
        if args.action == "survey-show":
            return _one(circulation.get_survey(store, args.survey_id))
        if args.action == "actions":
            return _rows(
                circulation.list_actions(
                    store, tank_code=args.tank, status=args.status
                ),
                [
                    ("id", "ID"),
                    ("tank_code", "TANK"),
                    ("status", "STATUS"),
                    ("opened_on", "OPENED"),
                    ("due_on", "DUE"),
                    ("reason", "REASON"),
                ],
            )
        if args.action == "action-note":
            return _one(
                circulation.note_action(store, actor, args.action_id, note=args.note)
            )
        if args.action == "due":
            return _one(circulation.circulation_due(store, as_of=args.as_of))
        if args.action == "report":
            return _one(circulation.circulation_report(store, as_of=args.as_of))
    return None
