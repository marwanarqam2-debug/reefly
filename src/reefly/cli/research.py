"""Research, genetics and live-culture commands."""

from __future__ import annotations

import argparse

from reefly import (
    cultures,
    genetics,
    research,
)
from reefly.cli._common import Result, SubParsers, _one, _rows
from reefly.store import Store


def register(sub: SubParsers) -> None:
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


def handle(store: Store, args: argparse.Namespace) -> Result | None:
    actor = args.actor or ""
    command = args.command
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
    return None
