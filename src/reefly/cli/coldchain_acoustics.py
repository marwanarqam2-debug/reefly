"""Cold-chain and acoustics commands."""

from __future__ import annotations

import argparse

from reefly import (
    acoustics,
    coldchain,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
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


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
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
    return None
