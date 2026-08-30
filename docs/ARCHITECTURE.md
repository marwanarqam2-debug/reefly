# Reefly architecture

Reefly is a single-process, stdlib-only Python CLI. One SQLite file is
the whole state; there is no server and no network surface.

## Layers

- `reefly.errors` -- typed errors with stable codes and the exit-code
  contract (0 answered / 1 negative answer / 2 unusable input).
- `reefly.values` -- shared validation: codes, choices, ranges, dates,
  money (integer USD cents), actor requirement. The date helpers
  (`date_or_today`, `add_days`, `days_between`, `require_not_before`)
  live here once; domain modules import them, never redefine them
  (a test enforces this).
- `reefly.schema` -- append-only migrations. Never edit a released
  migration; add the next one. New tables are foreign-key safe.
- `reefly.store` -- connection handling, migration runner, `mutate()`
  transaction context (`BEGIN IMMEDIATE`), audit writer. The database
  file is created `0600`.
- Domain modules (`exhibits`, `tanks`, `species`, `visitors`, ...) -- each owns its
  tables, validation, state machines and cross-entity rules. They take
  a `Store` plus an actor and return plain dicts.
- `reefly.render` -- aligned tables, key/value blocks, JSON.
- `reefly.cli` -- argparse wiring only; no domain rules live here.
  The package is split by command area (`cli/animals.py`,
  `cli/visitors.py`, ...): each area module registers its own
  subcommands and handles them, `cli/__init__.py` only assembles
  the parser and routes dispatch, and `cli/_common.py` holds the
  shared rendering helpers. A test keeps every area module under
  1,000 lines so the CLI cannot regrow into a single god file.

## Rules every domain module follows

1. Validate through `reefly.values`; raise typed errors with codes.
2. Mutate only inside `store.mutate(actor)` and write an audit row in
   the same transaction.
3. State machines are explicit transition maps; illegal moves raise
   `invalid_transition`, never silently coerce.
4. Cross-entity rules (tank fit, bioload capacity, quarantine release)
   are checked inside the transaction that would violate them.
5. Money is integer cents; dates are ISO; timestamps are UTC `Z`.

## Testing

Tests use in-memory stores seeded through `tests/helpers.py`, plus CLI
end-to-end tests for exit codes and JSON. Coverage gate: 90%.

## Visitor money

Sales freeze unit price and discount at purchase time; refunds follow
a published percentage policy by distance from the validity window.
Every money movement lands in the `payments` ledger (signed cents),
so revenue is one grouped sum and refunds are negative rows, never
edits to the original sale beyond its status.

## Keeper operations

Keepers carry role and dive/first-aid certification expiries. The
certification check is date-based (live on the task's due date or the
dive date), shifts enforce overlap, minimum rest and the weekly-hours
cap inside the scheduling transaction, and recurring tasks spawn their
next occurrence atomically on completion.

Keeper PINs make identity verifiable where a facility opts in.
`require_active_keeper` -- the single helper every domain module
calls before giving a keeper work -- additionally verifies
`store.keeper_pin` (set by the CLI from `REEFLY_PIN`) when the keeper
has a `keeper_credentials` row; keepers without one are unchanged, so
no call site changed. Hashes are salted PBKDF2-HMAC-SHA256 with a
per-row iteration count. Failed attempts must persist even though
the refusal rolls the caller's mutation back, and a second connection
cannot write while `BEGIN IMMEDIATE` holds the lock, so attempt
counting is deferred (`Store.defer_after_transaction`) to just after
commit/rollback and written on its own connection for a file
database, with an in-process overlay making a lockout bind
immediately. Five failures lock for 15 minutes; success clears the
counter; changes need the current PIN and manager resets/clears need
a manager (PIN-verified if the manager has enrolled). Export excludes
the credential table and import refuses it
(`ops.NON_EXPORTABLE_TABLES`); whole-file backups include it.

## Nitrogen-cycle establishment

`cycling.py` tracks fishless establishment of new/renovated tanks.
The phase machine (setup -> dosing -> nitrite-spike ->
nitrate-present -> cycled, plus failed/abandoned) is driven only
by the tank's recorded water tests: `evaluate` recomputes the phase
from ammonia/nitrite/nitrate history (spike seen, nitrate present,
two consecutive clean full-panel days after a dose, method minimum
duration) and persists advances and regressions alike, so a cycled
tank that goes dirty re-closes its own gate. The stocking gate
lives in `specimens.check_placement`, so intake, transfer,
quarantine release, breeding graduation and every other placement
path share it; tanks with no cycle case are grandfathered, and the
sole bypass is a senior-keeper/manager override with a reason,
recorded as a cycle event in the stocking transaction. While a
cycle is open, `water` suppresses the generic ammonia/nitrite
alert bands for that tank -- expected readings, not emergencies --
while nitrate and species-range alerts still fire.

## Exposure tracing

`exposure.py` reconstructs per-specimen residency intervals from
acquisition dates and the transfer log, then traces an outbreak
backwards over a look-back window (default the threat's fallow
period): direct residents of the sick tank, animals that left it
during the window, and second-order contacts that shared a
destination tank with an exposed animal afterwards. Contacts carry
risk, a recommendation and a watch-until date; their state machine
refuses clearing inside the watch window, and confirming a contact
in another tank opens (or links) a suspected outbreak there, so a
trace ends in biosecurity action rather than a report. A trace
closes itself when its last open contact resolves.

## Stocking simulation

`stocking.py` projects add/remove species-group changes onto a
tank's live residents and evaluates the whole projected community --
bioload, tank fit, the intersected temperature/pH/salinity window,
incompatibilities, minimum group sizes and temperament friction --
storing findings with the evaluation snapshot. Scenarios are
draft/evaluated/approved/rejected/archived; editing an evaluated
scenario invalidates its snapshot back to draft, a blocked verdict
cannot be approved, and a caution approval needs a reason.
`simulate` is the same projection with nothing saved, so curators
can ask before they propose.

## Preventive health

`preventive.py` turns recurring care into species protocols
(interval, grace, initial offset from acquisition, priority,
vet-required) and generated per-specimen tasks. Generation is
idempotent with one open task per protocol/specimen; due lists
escalate past grace; vet completions write the linked health check
in the same transaction; deferral is capped in count and length and
skipping keeps the cycle anchored to the skipped due date, so
neither quietly abandons an animal's schedule. Pausing hides tasks
and stops generation; retiring cancels open tasks.

## Acclimation

`acclimation.py` makes the water transition into a tank a computed,
witnessed session instead of a keeper's memory of a drip line. The
plan derives duration from salinity/temperature/pH rate limits per
sensitivity class and the drip rate from container volume and
exchange multiple; targets come from the destination's latest
complete water test unless given explicitly. Readings are judged
against the planned linear path and flagged when ahead of pace or
overshooting; completion requires the full planned duration and a
final reading within tolerance on every parameter. A large salinity
gap refuses the standard protocol, so the slow path is chosen by
rule rather than by optimism.

## Growth

`growth.py` holds the expectation a weight or length is judged
against: a species von Bertalanffy profile plus length-weight
relationship (one active per species, replacement retires the old)
and a per-specimen age basis. Measurements are raw facts, recorded
directly or synced idempotently from health checks; assessment is
computed on read, so correcting the profile re-judges the history.
Flags name stunting, slow growth against the curve's expected
increment, over/under-condition, and shrinkage as a measurement
error. The due list follows life-stage intervals.

## Identification

`identification.py` ties the code a keeper can read off an animal
to the specimen record: live mark codes are unique collection-wide,
individual kinds require a quantity-one record, and verification
runs on a per-kind interval with mismatches held open until a clean
read or a replacement. Replacement links successor to predecessor,
and a freed code may return to the same animal but never move to a
different one, so identity chains cannot cross.

## Anesthesia

`anesthesia.py` runs sedation as a gated state machine rather than
a health-check note: the dose is computed from the agent's route
(bath concentration or mg/kg) and refused outside the agent's band,
approval is a vet-role keeper other than the planner, induction
enforces the fast, and vitals are a forward-only timeline whose
baseline-relative heart-rate fall opens an adverse event that blocks
completion until reviewed. Recovery is scored, and a cooldown
separates sedations of one animal.

## Algae

`algae.py` treats a bloom as a sequenced response, not housekeeping:
severity is computed from coverage and the nuisance kind's risk
weight, one outbreak stays open per tank and kind until resolved,
and treatment steps carry livestock-safety gates (chemical steps
need a named chemical, senior approval and no quarantine residents;
long blackouts need approval). Coverage reassessments drive the
open -> treating -> monitoring -> resolved walk, growth under
treatment escalates, and a repeat inside sixty days links to the
resolved outbreak as a recurrence.

## Circulation

`circulation.py` audits whether water actually moves where animals
live, beyond a pump merely running: one active turnover target per
tank, surveys that compute turnover from measured flows and judge
zone velocities for dead and blast zones, and corrective actions
that a failing survey opens and only a passing re-survey closes.
Uniformity is reported as the coefficient of variation across
zones, and occupied tanks fall due for a survey every ninety days.

## Thermal stress

`thermal.py` accumulates heat instead of spot-reading it: one
active bleaching threshold per tank (derived from the most
heat-sensitive resident when not explicit), daily maxima whose
hotspot over the threshold sums into degree-heating-weeks across
the trailing eighty-four days, and an event that escalates
watch -> warning -> alert -> severe on sensitivity-scaled bands.
Recovery is earned with seven hotspot-free days and lost again to
a relapse; closure additionally needs a post-peak bleaching survey
and no planned response actions. Relocation actions must prove
the destination tank is cooler than the source threshold.

## Structural panels

`structure.py` treats each viewing panel as a pressure vessel:
registration computes hydrostatic foot pressure and resultant
force from the tank's salinity class and a required-thickness
screening heuristic, refusing panels under eighty percent of
required thickness. Inspections compute a condition score from
crazing, scratching, seam grade, deflection against a span limit
and leak signs; repair or urgent grades open one corrective
action per panel that closes only on a sound/watch
re-inspection -- or, for replacement, on registering the
successor panel at the same position. Intervals follow material
and halve once a panel passes fifteen years.

## Ozone and ORP

`ozone.py` runs ozone as a safety-instrumented system: a banded
ORP target per tank, carbon polishing required where animals
live, and readings that judge dose and residual together.
Residual over the trip limit or ORP far over the band trips the
system and opens an incident in the same transaction; monthly
interlock tests (flow switch, residual sensor, carbon bed,
vent-gas destruct) trip a running system on failure. Restart is
gated on a recorded cause, a passed interlock test and a safe
zero-dose residual reading since the trip, and senior approval
from someone other than whoever recorded the tripping reading.
Dose plans scale with the ORP deficit to mid-band under capacity
and tank-volume caps.

## UV sterilization

`uv.py` manages delivered UV dose rather than the nameplate flow:
each unit is sized against a dose class (clarifying 30,
disinfection 60, protozoa 120 mJ/cm2), refusing units that cannot
reach their class even at minimum flow, protozoa units without
pre-filtration, and manufacturer rated flows the physics cannot
support at end of lamp life. Readings compute dose from lamp
watts, lamp-output ageing (100% new to 70% at rated life), sleeve
fouling since the last cleaning (fastest in marine water, twice
as fast without a quartz sleeve), water UV transmittance and
flow, and freeze the factors, dose and verdict on the row. An
under-dosed reading on an occupied tank degrades the unit and
opens an incident; recovery needs a meets-target reading after a
corrective action (cleaning, lamp replacement or a flow cut).
Lamps lit under minimum flow trip the unit, and restart needs a
cause, a safe lamps-off flow reading and senior approval from
someone other than whoever recorded the trip. Lamp hours are a
monotonic counter, lamp replacement requires the mercury lamps'
hazardous-waste disposal reference, and the dose plan gives the
maximum compliant flow today plus the projected date drift breaks
target.

## RO/DI water production

`rodi.py` runs the purified-water plant by its physics: a unit is
sized by membrane class (tap-water, brackish, seawater), each
with a sane rated-recovery band, a rejection floor and a
plausible feed-TDS range, and a rated flow the membrane count
and size cannot support is refused at registration. Readings
freeze salt rejection, temperature-normalized product flow
(corrected to 25 C at ~3%/C, so warm feed cannot flatter a
fouled membrane), recovery, the DI resin equivalents the ionic
load consumed and the carbon chlorine load. Quality gates
degrade the unit and open an incident in the same transaction:
post-DI TDS over the breakthrough gate (resin exhausted, product
unfit, draws refused), rejection under the class floor,
prefilter pressure drop past the clog limit, and production
through exhausted carbon with chlorine in the feed, which
destroys polyamide membranes. Recovery needs the matching
corrective event plus a fit reading. Consumables are lifecycles,
not dates: resin exhaustion is projected from the recent burn
rate, carbon from throughput x chlorine, membrane cleaning
records normalized-flow recovery, and membrane replacement
resets the rejection baseline. Production credits the
purified-water store with overflow refused; draws debit it. The
plan gives resin days left, membrane health (the worse of
rejection against baseline and normalized flow against rated)
and the next consumable due.

## Giving

Donations, pledge instalments and sponsorship payments all write a
`donations` row with a sequential receipt and a matching `payments`
ledger row in the same transaction; refunds add a negative ledger row.
Campaign windows and sponsorship exclusivity are checked inside that
transaction, and anonymous donors are masked at render/report time.

## Compliance

Permits, inspections and findings form one chain: an inspection may be
scheduled against the permit it audits, findings carry severity-based
correction deadlines, and the compliance status is a pure roll-up over
permits, findings and open critical water alerts -- no cached state to
drift.

## Retail and cafe

Products carry price, unit cost, stock, a reorder level and an optional
expiry; perishable lines cannot be sold after expiry and are never
restocked from a refund. Sales snapshot unit price/cost per line,
decrement stock and write a `retail` payments-ledger row under a
sequential receipt; refunds are negative ledger rows against the same
receipt and restock only non-perishable, unexpired lines. A live
member's plan discount applies automatically (capped at 50%); manual
discounts above 20% need a reason. Stock otherwise moves only through
reasoned restock/shrinkage/waste/correction adjustments.

## Backup, export/import and audit

These live in the `reefly.ops` package, split by concern:
`ops.tables` (table metadata, export constants), `ops.backup`,
`ops.transfer` (export/import), `ops.invariants` with the invariant
SQL grouped in `ops.checks_core`/`checks_facility`/`checks_venue`/
`checks_care`, and `ops.audit`. Public names are re-exported from
`reefly.ops`; a test keeps every submodule under 1,000 lines.

Backups use the SQLite online backup API into a `0600` file with a JSON
manifest sidecar (schema version, table counts, size, sha256); verify
opens read-only and checks integrity, schema version, foreign keys and
the manifest hash, and restore verifies before writing into a new/empty
target. Export is deterministic JSON with format/schema versions and
tables in foreign-key-safe order; import validates format, schema,
tables, columns and counts, re-runs the value validators on every
cell (declared column types, codes, dates, times, emails -- SQLite
affinity coercion is refused), refuses a non-empty database unless
forced (wipe-and-replace in one transaction, after taking a verified
pre-import backup beside the live database so the wipe is never the
only copy of what was there), and verifies counts,
foreign keys and the cross-entity domain invariants
(`ops.domain_violations`: tank fit/bioload, capacities, money
arithmetic, volume accounting, shift and training caps, exclusivity,
quarantine timing) inside the transaction before committing.
`import --dry-run` validates against a scratch database;
`reefly validate` runs the invariant checks on a live database and
reports every violation exhaustively, never a capped sample.
Placement-time-only rules are not re-checked, so real databases
always round-trip. The audit trail is queryable by actor, action,
entity, code and time window, with per-actor/action/entity summaries.

## Operations digest

`digest today` (or `digest --date`) is a read-only roll-up that reuses
each domain's due/open queries -- water, feeding, health, quarantine,
equipment, keepers, events, visitors, retail, compliance and breeding
-- into counted sections with top items and one status line: `critical`
for open critical water alerts, critical equipment down, open critical
findings or non-live permits; `attention` for anything else due or
overdue; otherwise `ok`. `digest week --days N` rolls revenue by kind
from the payments ledger plus alerts, tasks, visitors, specimens,
quarantine movement and findings over the window.

## Collection management

`collection.py` owns animals crossing the boundary: institutions,
acquisitions and deaccessions, each a state machine with an event log
and audit rows. Approval is four-eyes when a threatened species or at
least $1,000 is involved. Destination capacity uses projected bioload
(residents plus committed acquisitions), receiving an acquisition
creates the specimen and its quarantine case in one transaction, and
departing a deaccession splits group specimens while protecting the
minimum group size of whoever stays. Loans in both directions carry
return dates and feed the overdue-loans report.

## Safety

`safety.py` tracks incidents through containment, investigation,
resolution and closure, deriving regulatory reportability from kind
and severity and refusing closure with open corrective actions or a
missing regulatory report. Severity sets containment/resolution
targets that feed the overdue report. Drills run on per-kind cadences
with shortened retries after a fail, and hazards carry 5x5 risk scores
whose band drives control and review requirements.

## Water care

`watercare.py` holds the life-support arithmetic: dilution prediction
for water changes, salt kilograms from litres and salinity, and dose
amounts from product potency per 100 litres, split over days at safe
daily-rise caps. Schedules and dosing plans advance only when work is
recorded against them; salt and product stock cannot be overdrawn,
and routine changes are capped by percent and salinity/temperature
swing.

## Genetics and studbook

Pedigree links only cover individually managed (quantity one)
animals; founders are assumed unrelated. Kinship is the recursive
coancestry definition memoised over one pedigree snapshot, so
inbreeding, pair assessment, mean kinship and gene diversity all
read from the same arithmetic. Pairings snapshot the expected
offspring inbreeding at creation; exceeding the population plan
ceiling requires an override reason in the audit log.

## Live-food cultures

A batch's status is derived from its density counts, not set by
hand: target density means ready, a 60% collapse means crashed.
Harvests respect a reserve fraction of vessel volume and may credit
grams to a linked live feed item, so culture output and feeding
demand meet in one demand report.

## Biosecurity

Outbreak status is earned, not declared: confirmation needs a
positive observation, containment a treatment, eradication a
negative streak covering the threat's fallow period. Confirmed and
contained outbreaks restrict their tank, and the specimens module
refuses transfers across a restriction in either direction.

## Animal transport

`transport.py` owns the physical journey that `collection.py`
authorises. Shipments move whole specimen records outbound or bring
transferred-out animals back; a linked deaccession advances in the
same transaction as departure and return. Packing checks container
head-count and size-scaled water volume plus the species' water
bands, travel fitness (quarantine, latest health condition, active
treatment, biosecurity restriction) is checked at manifest and again
at departure, checkpoints flag temperature excursions, and returning
animals must acclimate to within tolerance before they enter
quarantine.

## Timed entry

`timed_entry.py` spreads the daily capacity that `visitors.py`
enforces across dated entry slots. Overlapping slots for one space
share that space's capacity between them, a member-reserve share is
fenced off from general reservations, and every reservation is bound
to a ticket sale, a live member, a confirmed group, a reasoned comp
or a walk-up party whose places cannot be promised twice. Waitlists
promote on cancellation; check-in is the admission itself, redeeming
tickets, burning guest passes and checking groups in under the daily
capacity rule.

## Life-support emergencies

`emergency.py` is the first hour that `safety.py` later documents.
Playbooks scope a rehearsed, ordered step list to a trigger and a
tank, exhibit or the whole site; declaring snapshots animals at risk
and marks failed equipment down atomically. Critical steps gate
stabilisation and cannot be skipped or reordered, recovery is
blocked by open critical water alerts without a named override, and
closure requires an impact assessment for every resident plus a
review summary, with owned review actions tracked to completion.

## Habitat renovation

`renovation.py` runs a tank refurbishment as a gated project:
planned, decanting, works, recommissioning, restocking, complete.
The decant plan must cover every resident before decanting starts,
planning and moving reuse the placement and biosecurity rules (with
cumulative accounting for animals already promised to a holding
tank), and works cannot start until the tank is empty. Phases are
ordered, may depend on earlier phases, and belong to a project
stage. Commitments cannot exceed the budget and over-budget spending
needs a named override. Restocking is earned from water chemistry:
the latest test since recommissioning began must be fresh, inside
generic husbandry bands and inside every returning species' ranges,
with no critical alert open. Completion refuses open phases and
unreturned animals without a recorded waiver.

## Volunteers

`volunteers.py` treats rostering as a safeguarding decision.
Activation requires the core checks (induction, safeguarding,
background check) plus whatever the role adds (dive cert and first
aid for divers, animal-handling for animal-care, food hygiene for
retail, manual handling for gardeners), all passed and unexpired;
a failed safeguarding or background check suspends an active
volunteer at once. Rostering re-checks eligibility on the shift
date and refuses clashes, weeks over the volunteer's hour cap,
cancelled or wrong-day events, inactive supervisors, and more
volunteers per supervisor than one keeper can watch. Shift needs
state demand per role and day so unfilled slots surface in the
report; hours logged by completing shifts accumulate towards
recognition milestones that must be earned before award.

## Seawater batches

`seawater.py` is the water itself, where `watercare.py` is the
arithmetic. Sources are registered by origin with native salinity
(implausible readings are refused), batches mix in a named storage
vessel -- one live batch per vessel, so batches stay traceable --
and artificial or brackish mixes draw their salt deficit from the
shared salt stock. Release is earned: QC judges salinity against
target, pH against the kind's band and nitrogen/oxygen against
husbandry bands, adjustments start a new QC epoch so an old pass
cannot release changed water, and the releasing pass must be fresh.
Allocation accounts volume on both sides, matches batch kind to
tank salinity class, and refuses predicted salinity swings over
the water-change rail. Expired batches are swept; recalling a
batch flags every tank that received it until each flag is
acknowledged with the action taken.

## Animal training

`training.py` teaches catalogue behaviours to individual specimens
through ordered plan steps. Species scope, specimen residency,
trainer role and one-live-plan-per-behaviour are checked at plan
creation and again where they can change (sessions re-check
residency and trainer eligibility). Sessions are welfare-capped per
specimen per day, clash-checked for trainer and specimen, and food
rewards decrement feed stock inside the session transaction.
Advancement requires the plan criterion over consecutive completed
sessions on the current step; a run of poor sessions flags the plan
for a named review (continue, regress, pause) instead of silently
stalling.

## Animal census

`census.py` proves the specimen register against the animals
actually in the water. A session snapshots expected quantities per
specimen record; count attempts are attributed and kept, with the
latest deciding each line, and unrecorded animals enter as
expected-zero lines that can be registered on resolution through
the normal placement checks. Variance resolution enforces
separation of duties (resolver and verifier are never the counter),
applies mortality/escape/theft/birth adjustments to the specimen
record atomically, refuses stale lines whose record moved after
the snapshot, and never accepts a threatened species' variance
inside tolerance. Due-census reporting keeps tanks from going
uncounted indefinitely, quarantine tanks on a shorter interval.

## Coral propagation

`propagation.py` farms corals without eating the broodstock: mother
colonies carry a frag cap and recovery period that cutting enforces,
grow-out tanks must fit the species and hold rack space by volume,
and frags are labelled individuals whose healing, observations and
derived growth rate decide readiness against explicit criteria.
Only ready frags leave alive, sales are integer cents with a named
buyer, and batch closure, survival and revenue are derived from
frag dispositions rather than declared.

## Cold chain

`coldchain.py` watches the freezers and fridges that feed and
medication depend on. Units carry a temperature band (railed by
kind), check interval and calibration due date; readings are
chronological and attributed, and an out-of-band reading opens or
extends an excursion whose worst deviation decides severity.
Critical excursions quarantine the unit's stored stock, and the
quarantine is enforced at the point of use -- `feeding.py` and
`health.py` consult it before drawing from a stock pool. Release
and discard are per-item keeper decisions, discard writing the
quantity off the pool; excursion resolution needs a corrective
action and a recovery reading, and never releases stock itself.

## Pest management

`pests.py` runs integrated pest management around live animals.
Profiles name the pest and its risk; zones declare sensitivity
(animal area, food area, public, back of house, plant room) and may
belong to an exhibit. Monitors -- snap traps, bait stations,
pheromone and light traps, glue boards, live traps -- are inspected
on an interval by an active keeper, chronologically, and the result
must agree with the count: a catch names the pest, a clear board
caught nothing, and a damaged or missing monitor stays on the due
list until seen whole or removed. Sightings carry a severity with a
response window, and closing a high or critical one needs a second
keeper. Treatments respect the animals: spraying or fumigating an
animal or food area needs the area closed and its exhibit not open,
must name an active toxic/environmental/general chemical from the
hazmat register, baiting needs a bait station deployed in the zone,
and proofing/sanitation/trapping may not claim a chemical. A
treatment linked to a sighting marks it actioned; the due list and
report roll up overdue checks, open sightings, unmonitored zones,
catches and catch rate.

## Waste and recycling

`waste.py` separates the streams an aquarium actually produces.
Each stream declares a category and a contamination limit;
recycling, compost, food, e-waste and scrap metal count as diverted
from landfill, general/hazardous/clinical do not, and a stream
cannot retire while its bins are deployed. Contractors carry a
licence reference, expiry and a hazardous flag, and a suspended
contractor collects nothing. Collections are chronological per bin,
weighed and inspected: contamination over the stream limit cannot
be accepted (the load is rejected with a reason), weight over bin
capacity needs an overfill reason, and hazardous/clinical loads need
a manifest reference plus a hazardous-licensed contractor whose
licence is in date that day. Monthly diversion goals compare
against diversion derived from accepted weights only, so rejected
loads never flatter the number; the due list surfaces overdue bins,
streams with no bin, and licences expired or expiring.

## Veterinary laboratory

`lab.py` is the laboratory behind the health records. Analytes
declare the sample kind they accept and a turnaround target;
reference ranges are published per analyte and species, optionally
narrowed to a life stage, with critical limits outside the normal
band. An order names a specimen, a requesting keeper, a kind and a
priority that sets its due date; necropsy work is the only work a
deceased specimen may be ordered for. Samples move collected ->
received -> in analysis -> reported/rejected with a custody event
at each hand-off, results flag against the species range (the
life-stage range wins, a missing range flags `no-range`), and a
critical result stays on the due list until a keeper other than
the reporter acknowledges it. Rejection needs a reason and earns
exactly one linked recollection; an order completes itself when
all samples are terminal and at least one was reported, and
cancellation is refused once analysis has started.

## Dive operations

`diveops.py` is the safety case around a working dive, where
`keepers.py` records the individual session. A plan carries a
team -- diver and buddy in the water, exactly one surface
supervisor who does not dive, optional standby -- and approval
gates on certification (the supervisor rescue-or-better with
first aid in date; depth and bottom time capped by the weakest
in-water certificate), the full pre-dive checklist signed by team
members, an in-date cylinder at 180 bar or better per in-water
diver, and an approver who is not the supervisor. Quarantine
tanks, unresolved outbreaks and active chemical treatment refuse
diving at planning, approval and entry; entry is only on the
planned date, completion needs end pressures (below the 50 bar
reserve needs a linked incident), and aborts carry a reason.

## Enrichment programme

`enrichment.py` runs the welfare module's items as a programme.
Approval is per item and species, suspendable with a reason, and
scheduling requires approval for a species resident in the plan's
tank. A rotation plan enforces variety by calendar -- no item
repeats inside its window -- and carries distinct-kinds and
mean-engagement targets measured over the trailing window.
Completing a slot writes the scored session and sends the item
to needs-cleaning; repair and quarantine return through cleaning,
never straight back into a tank, with every transition in a care
history.

## Habitat and aquascape

`habitat.py` owns the physical aquascape inside each tank. A feature
kind must fit the tank's salinity class and installed coverage may
not exceed the footprint; installation refuses non-active tanks and
exhibits that are not open. Inspections score cover, algae, stability
and condition -- failing scores flag the feature, derive the required
action and shorten the re-inspection interval, and release from
quarantine needs a fresh inspection. Disturbance work is gated at
scheduling and completion on quarantined residents, active
breeding/spawning and active chemical treatment, and removal waits
for open work to finish or be cancelled.

## Education programmes

`education.py` runs the learning offer. A programme fixes audience,
age range, capacity, duration, fee and the adult:child supervision
ratio; a session places it in an open exhibit (tank-side only beside
an active, outbreak-free tank) with an educator who cannot overlap
sessions and an independent safeguarding lead. Bookings enforce age
fit and ratio, fill to capacity and waitlist with promotion; fees
freeze at booking. Check-in re-checks venue, educator, safeguarding
and ratio, completion requires per-booking attendance and turns
unchecked groups into no-shows, and feedback scores land only on
completed sessions.

## Visitor feedback and service recovery

`feedback.py` owns visitor cases from report to closure. Priority is
derived from category and rating -- safety and accessibility are
urgent -- and sets the SLA clock; repeat exhibit/category reports
inside 30 days escalate the new case. Triage needs an assignee,
resolution needs a response and a note, safety cases need a linked
incident or reference before closure, and compensation above the
threshold needs an independent senior approver. Reopening inside 30
days resets the SLA and feeds the reopen rate.

## Venue hire

`venue.py` hires galleries and rooms for private events. A space
fixes standing/seated capacities, an hourly rate, a minimum hire
and setup/teardown buffers; blocking bookings may not overlap once
buffers count. Fees bill the longer of span and minimum, rounded
up to the half hour, with charity/member discounts on the fee only
and a quarter-total deposit. Confirmation needs the deposit, an
open linked exhibit and, after hours, a senior duty manager;
encounter/tour add-ons need an independent keeper escort.
Completion needs the balance settled and actual guests within
capacity; cancellation charges step up inside 60/30/14 days and a
no-show is charged in full.

## Media and filming permits

`media.py` permits crews to film in the galleries. The location fee
is derived from a rate card -- base by kind, crew over five, drone
surcharge, half as much again after hours -- and only news,
educational and documentary fees may be waived, by a manager with a
reason. Approval needs an active keeper escort, welfare sign-off
(vet-tech/senior/manager, independent of escort and reviewer) for
flash, night work, animal interaction or drones, insurance covering
the shoot for commercial-grade kinds, an open exhibit and active
tank, and no overlapping approved crew in the same gallery. Fees
settle before scheduling; cancellation refunds step down inside
14/7 days. Documentary, commercial and social crews owe footage
within 30 days, and publication is recorded on the permit.

## Insurance

Policies (public/employer liability, property, livestock, equipment,
business interruption, cyber) carry a limit, a per-claim deductible
and a premium split into derived installments. One active policy per
kind at a time -- overlaps are refused and a renewal starts the day
after its predecessor ends -- and the required kinds surface in
`policy due` whenever cover lapses. Claims must occur inside the
policy period, be reported within 90 days (late reports need a
senior-approved reason), fit the policy's covered loss kinds, and
match any linked safety incident's date and kind. Approval is
arithmetic: claimed capped by the unused limit minus the
deductible, by a senior keeper or manager other than the handler;
settlement payments accumulate to the approved amount.

## Grants

`grants.py` governs funder money for research, conservation,
education, capital and operations work. Awards may not exceed the
request and draw in derived tranches, optionally gated on
milestones; overdue milestones block further receipts. Expenses
must be purpose-eligible, inside the award period, and within
money received plus match contributed. Funder reports follow a
derived schedule; closing requires settled milestones, submitted
reports, met match, and unspent money returned or senior-waived.

## Rescue and rehabilitation

`rescue.py` runs the marine-animal rescue programme: strandings
are admitted to an isolated marine/brackish holding tank under a
lead keeper, assessed on a condition-driven cadence across body
condition, mobility, feeding and behaviour, and declared
release-ready only with a qualifying recent assessment, the
kind's minimum rehab time, and a second senior's sign-off.
Protected kinds need a permit to release; sightings after release
track survival. Transfers, non-releasable decisions, deaths and
euthanasia are recorded with their approvals and reasons.

## Partnerships

`partnerships.py` governs institutional agreements: activation
needs a senior signatory and contacts on both sides, exclusivity
is never promised twice for the same agreement kind, obligations
and contributions live inside the term, and annual reviews score
the relationship. Renewal is a successor agreement starting the
day after the old term ends, blocked by overdue obligations or a
poor review without an action plan; termination respects the
notice period unless a senior waives it.

## Guest experiences

`experiences.py` governs paid encounters: the catalogue fixes
capacity, minimum age, swim/diving-cert requirement and the keeper
supervision ratio; sessions in an exhibit or tank may not overlap
each other or public events. Bookings hold seats or waitlist,
confirm only with a waiver, full payment and ratio-satisfying
keeper cover (dive-certified for diving experiences), refund by
cancellation tier with waitlist promotion, and refund in full when
the session itself is cancelled for welfare or weather.

## Guest accessibility

`accessibility.py` keeps the accessibility promise operational:
loanable units carry a deposit and a maintenance interval and can
only be lent while available and serviced; same-day loans charge
for lateness, damage or loss up to the deposit cap. Quiet
sessions refuse to overlap events, experience sessions or each
other in the same place, and assistance requests move through an
assigned-keeper state machine to a recorded outcome.

## Operations health

`doctor.py` is the read-only examination behind `reefly doctor`:
integrity, foreign keys, schema currency, 0600 file permissions,
audit-trail growth, domain invariants and overdue operational
counts, each pass/warn/fail, exiting 1 when any check fails. The
store refuses a freshly created database whose 0600 chmod fails
or does not verify, instead of silently leaving it world-readable.

## Welfare indicator programme

Migration 55 deepens `welfare.py` with scheduled indicator
profiles per species or species group: weighted body-condition,
behaviour, appetite, social-interaction and environment-use
scores for a specimen or a species cohort in a tank, banded
good/watch/concern/critical (any indicator at 1 caps at
concern). Assessments are immutable and corrected by
superseding; a concern/critical band opens the subject's single
live action plan, which later poor assessments extend or
escalate instead of duplicating, and which resolves only from
in-progress with a recorded outcome.

## Mortality review

`mortality.py` puts a case over each `mortality_records` row: one
review per death, walking open -> triaged -> investigating ->
concluded with an escalated detour. Classification
(expected/unexpected/suspicious/infectious-suspected) has a floor set
by the opening facts -- threatened species, a same-species cluster of
three or more deaths inside fourteen days, or a death with neither
cause nor necropsy -- and triage may raise it (pulling the deadline
in) but never lower it. The case snapshots species, conservation
status, tank, last health condition, active treatments, open water
alerts and cluster size at opening. Suspicious/infectious cases,
threatened species and cluster deaths cannot conclude without
necropsy findings from a vet-tech, senior keeper or manager (which
also fill the legacy necropsy field) and must be concluded by someone
other than the reviewer; a suspicious case closed as cause-unknown
needs a preventive action, which can spawn a keeper task in the same
transaction. `mortality unreviewed` surfaces deaths with no case yet,
with their classification floor, so the backlog cannot hide.

## Water alert response

Migration 57 gives `water_alerts` an assignee and an escalation
level (0-3). Response deadlines run from the alert date by severity
(critical: acknowledge same day, resolve in two days; warning: two
and seven days) and are computed, never stored, so they cannot drift
from the severity. Only the assigned keeper may acknowledge an
assigned alert. Escalation is one level per day at most and happens
three ways: manually with a reason, through the `escalate-overdue`
sweep over breached deadlines, or automatically when a retest still
finds the parameter out of range past its deadline. A critical alert
at level 2+ needs a senior-keeper/manager/vet-tech owner and a
resolver other than its acknowledger. `water alert-due` lists live
alerts at/past deadline and `water alert-report` measures deadline
compliance and median acknowledgement/resolution times.

## Quarantine screening panel

Migration 58 adds `quarantine_screenings` and extension columns on
`quarantine_cases`. Clearance is a multi-lock gate evaluated inside
the clearing transaction: observation period (including extensions)
elapsed, no unresolved symptoms, the required screening panel
complete with a negative latest result per kind on or before the
clearance date, no active treatment course and no running
medication withdrawal. The base panel is visual exam, fecal exam and
skin scrape; threatened species add bacterial culture and viral
PCR, and any positive result ever recorded widens the panel further
with a gill biopsy, so a failure cannot be cleared by re-running
only the test that failed. A positive screening extends observation
by 14 days immediately; senior-keeper/manager/vet-tech may extend
manually with a reason. Release re-checks treatment and withdrawal
on top of placement rules. `quarantine due` lists cases at/past
earliest clearance with their blockers; `quarantine report` rolls up
ready/blocked counts by reason, extensions, median days to clear and
positive rates by test kind. Import/validate gained a quarantine
screening-state invariant.

## Feeding safety

Migration 59 adds fasting weekdays and escalation tracking to
`feeding_plans` and override fields to `feeding_events`. Daily plans
may fast on named weekdays: the schedule skips them and feeding on
one is refused. A live critical ammonia or nitrite alert blocks
feeding that tank (food worsens a nitrogen spike) unless a
senior-keeper, manager or vet-tech records an override reason, which
is stored on the event and audited. `feeding escalate-overdue`
raises one urgent keeper task per missed stretch once a plan is
three or more days overdue. `feeding compliance` compares scheduled
against recorded feedings over a trailing window (fasting days
excluded from the schedule), and the ration suggestion is
temperature-adjusted from the tank's latest water test with clamped
Q10 metabolic scaling around the tank range midpoint.
Import/validate gained a feeding override/fasting invariant.

## Life-support outages and redundancy

Migration 60 adds `equipment_outages` (backfilling an open outage
for any unit already down). Going `down` opens an outage; returning
to running/degraded -- directly or through a maintenance record --
closes it, and decommissioning closes it too, so downtime and
repeat failures are measured. A critical unit down on an occupied
tank raises an urgent maintenance task in the same transaction,
linked from the outage. Placement (intake, transfer, quarantine
release) refuses a tank that has lost every supporting unit of a
critical kind it depends on. `equipment redundancy` reports
per-tank coverage of required kinds (pump and filter always,
backup-power on large tanks, skimmer on marine systems) as
missing/down/single-point/redundant; `equipment outages` reports
open outages by days down, median days to restore, downtime by kind
and repeat-failure units. Import/validate gained an equipment
outage-state invariant.

## Feed lot traceability and recall

Migration 61 adds `feed_lots` and `feeding_event_lots`, backfilling
each feed's existing stock as one `LEGACY` lot. A feed's
`stock_grams` is always the sum of its lots' remaining grams and its
`expires_on` the earliest expiry among active lots holding stock, so
existing displays keep their meaning; every stock writer goes through
the lot helpers in `feeding.py` (creation/restock and culture-harvest
credits insert lots, feeding and training rewards consume them,
cold-chain write-offs draw across lots). Consumption is
first-expiry-first-out over active unexpired lots (no-expiry last)
and records the allocation per event; quarantined, recalled and
expired lots are never fed, and refusals state the held grams each
way. Quarantine holds a lot out of feeding until released (an
expired lot cannot be released); recall requires a senior-keeper,
manager or vet-tech, stamps the lot, derives exposure from the
allocations (per tank: grams, feedings, first/last fed, current
residents) and raises one urgent keeper task per exposed tank in the
same transaction. Import/validate gained a feed-lot stock invariant:
stock equals lot remaining, depleted/active remaining rules,
allocation sums match event grams, and no lot was fed after its
recall date.

## Protein skimming

`skimmer.py` manages foam fractionation by its physics. Sizing is
checked against the tank served: freshwater tanks are refused (no
stable foam head), the rated tank volume must sit within a sane
ratio of the actual tank, and rated air per neck cross-section and
pump turnover are held to plausible bands. Readings freeze the
air:water ratio, turnover, skimmate rate, neck loading, air health
against the rating and the salt mass exported in the skimmate.
Air-draw collapse, cup overflow (measured, not spilled silently),
wet skimming fast enough to drag salinity down under purified
top-off, and a dry neck producing almost nothing despite healthy
air each degrade the unit and open an incident in the same
transaction; recovery needs the matching corrective event (airline
cleaning or pump service, cup emptying, foam adjustment, neck
cleaning) plus a fit reading. The plan projects cup fill at the
recent skimmate rate, salt loss and salinity drift per week, and
the next service due.

## Alkalinity and calcium dosing

`alkalinity.py` feeds reef calcification by milliequivalent arithmetic
across the three standard methods. Each system carries measured
demand in dKH/day; a reading computes delivery in the same units
from the method's physics -- reactor effluent flow x (effluent -
tank alkalinity), saturated kalkwasser strength, or two-part
solution concentration -- and freezes the balance and seven-day
alkalinity projection. Method limits are enforced: kalkwasser
whose evaporation ceiling cannot meet demand is refused at
registration and a dose beyond evaporation is a pH/dilution
incident; a reactor chamber run too acidic (media to mush) and
tank pH over the ceiling are pH-risk incidents. Consumables
deplete by stoichiometry (media 50 mg/meq, CO2 22 mg/meq, kalk at
saturation, solution by volume), exhaustion degrades the system,
and recovery needs the matching corrective event plus a fit
reading. The plan solves for the effluent flow or daily dose that
exactly meets demand and, for two-part, the sodium-chloride creep.

## Backup power

`power.py` manages generators as a capacity-and-fuel problem.
Loads are classified critical, essential or deferrable before the
outage, optionally tied to the tank they keep alive and flagged
for UPS bridging; registering critical or essential load beyond
derated capacity is refused. Exercise tests freeze load percent
against derated capacity and judge start time, voltage, frequency,
coolant and oil pressure -- failures degrade the generator and
open an incident, a chronically underloaded diesel is marginal
(wet stacking), and recovery needs service plus a passing test.
Fuel burn from tests and outages decrements the tank, and the
plan converts what remains into autonomy hours at committed load,
UPS bridge minutes, headroom and the next exercise, service,
fuel-polish or battery due. Outages record whether the machine
started and load actually served, with the outcome computed
against critical load, so reliability is measured from evidence.

## Permit to work

`permits.py` runs dangerous jobs under written permits. Each kind
(hot work, confined space, height, electrical, chemical handling,
excavation) carries a validity-span ceiling and its own controls:
rescue plans, a fire watch, lock isolations, same-day gas tests
with frozen verdicts. Approval is separated from requesting,
activation checks controls and conflicts with incompatible live
permits in the same place, a failing gas test suspends entry, and
close-out is evidence -- area restored, locks off, fire watch
stood -- rather than a status flip.

## Fire and life safety

`firesafety.py` treats extinguishers, detectors, panels,
sprinklers, emergency lights, fire doors and AEDs as inspected
assets, not wall furniture. Intervals are per kind; inspection
verdicts combine the inspector's result with reading bands and
defects found; failures open severity-rated defects (critical
means out of service until a verified re-inspection); impairments
of detection or suppression need a named fire watch; and coverage
reporting names exhibits missing basic in-service protection.

## Fleet

`fleet.py` manages vehicles and boats as roadworthiness plus
authorisation. Trips require in-date insurance/inspection, a
driver licensed for the vehicle kind, load within capacity and
no double-booking; returns freeze distance and consumption and
flag abnormal fuel use. Pre-use checks ground vehicles on safety
items until rectified, and service/document events carry costs so
cost per distance unit is computed, not guessed.

## Keys and access control

`keys.py` treats a key as a controlled instrument. Locks sit in
sensitivity-rated zones; issuing checks the keeper's role against
both the zone and the key level, caps the issue span by level
(grand-masters for a day) and the keys one keeper may hold. A lost
key opens rekey jobs for every lock it opened in the same
transaction and freezes those locks until the rekey completes and
destroys the old copies. Cabinet audits compare the physical count
with the register and name missing and unexpected keys.

## Lost property

`lostfound.py` is custody plus fraud control. Found items carry a
withheld distinguishing detail and a category retention clock;
valuables live in the safe. Lost reports get scored match
suggestions and link only to same-category items found after the
loss. Release requires proof (the detail, the exact cash amount,
or ID), refusals are recorded, and repeated refusals lock the
item behind senior approval. Disposition after retention follows
the category, with a witness for anything valuable.

## Building water hygiene

`waterhygiene.py` covers the water in the building's pipes, not the
tanks: outlets flushed on a clock, temperature checks judged
against hot/cold/mixed bands, and Legionella samples with monitor,
fail and shutdown action levels. Failures open remedial actions in
the same transaction, a shutdown outlet returns only on a passing
resample, and disinfection closes on clearance-sample evidence.
Risk assessments expire by rating and supersede per area.

## Catering and food safety

`catering.py` is HACCP for the cafe: holding units judged against
temperature bands, excursions that open corrective actions closing
only on later in-band evidence, and batches that cannot be served
from an excursion unit or past use-by. The allergen matrix is
derived from ingredients -- undeclared or free-from-contradicting
ingredients are refused -- and cleaning schedules sign off with an
independent verifier. Its invariants live in
`ops/checks_visitor.py`, keeping each checks module under the
1,000-line guard.

## Parking and visitor arrival

`parking.py` treats arrival as rules, not spaces: zones carry the
stay clock and tariffs, bays carry kinds that sessions must satisfy
(badge, coach, staff permit), and overstay is frozen arithmetic at
departure. EV charging is bound to the bay and the parking session
and metered in kWh; coach bookings reserve against daily coach-bay
capacity; permits expire and cannot overlap per vehicle. Misuse is
an incident with a repeat count, not a shrug.

## Lockers and cloakroom

`lockers.py` is custody with a deposit clock: rentals settle
overdue fees against the deposit (never beyond it), lost keys
forfeit the lock charge, and forced opening is a two-person
protocol with inventoried contents, a held deposit and retention
before disposal. The cloakroom mirrors it with numbered tickets
and a two-staff lost-ticket release. A locker holding inventoried
contents cannot return to service.

## Touch pools

`touchpools.py` governs the one place visitors put their hands in
the water, from both sides: stocked species must be handleable
(aggressive and territorial temperaments are refused) and carry a
daily handling cap plus weekly rest days that scheduling enforces
alongside capacity, the staff ratio and overlap-with-rest-buffer;
opening needs hand-washing attestation and a fresh water check
inside every resident's temperature band; incidents carry first
aid and, when serious, follow-up by a second person.

## Loading dock

`dock.py` treats deliveries as governed arrivals: doors fit
vehicles and cargo (cold-chain doors for frozen/chilled), seals
are required and verified for live-animals and chemicals, and
chemicals are segregated from food and animal deliveries across
the whole yard, not per door. Goods-in inspection judges measured
temperatures against cargo bands and forces a rejection on a
failed reading; completion without inspection is refused for
temperature-judged cargo, and overstay is frozen at departure.

## Uniforms and PPE

`uniforms.py` tracks kit as individual garments with a wash life:
types fix category, replacement charge, max washes and laundry
cycle; issue is bounded by stock, keeper status and per-category
hold limits; returns split into laundry (wash count up, retire at
the limit), damaged (pro-rata charge) and lost (full charge),
with waivers reserved to a second person.

## Sleepovers

`sleepovers.py` governs overnight nights in the galleries: a
night fixes capacity (bounded by the host exhibit), a viability
minimum, price, deposit and a decision deadline, and confirms
only when the minimum is booked and staffing is safe -- a keeper
lead, a first-aider certified for the date, volunteers whose
safeguarding and background checks are live on the night, and
one staff member per twenty guests. Bookings carry chaperone
ratios and a minimum child age, wait whole, and refund by notice
given; cancelling the night refunds everyone in full.

## Gift cards

`giftcards.py` treats stored value as a liability with a signed
ledger: every movement appends a transaction carrying the
balance after it. Kind rules follow the money -- bought gift
cards reload and refund only while untouched, promotional cards
never reload or refund to cash, compensation cards name their
case. Expiry sweeps recognise breakage with a grace
reactivation, lost cards freeze and replace by transfer, and
redemption can settle a sleepover booking balance directly.

## Solar generation

`solar.py` holds the roof to account: arrays register kWp,
inverter, tilt and azimuth; expectation comes from a monthly
specific-yield table adjusted for orientation and degradation;
cumulative dial readings freeze generation, performance ratio,
savings at the linked meter's tariff and carbon avoided, with
verdict bands for weak and implausibly strong periods. Faults
drive array status, cleaning runs on its own clock, and the
report tracks payback against installed and maintenance cost.

## Housekeeping

`housekeeping.py` schedules, inspects and evidences cleaning:
zones carry routine (hours), deep-clean and inspection clocks;
cleans name an active keeper or a contractor and only routine
or deep cleans reset the clocks; gallery deep cleans are
refused around visitors. Failed inspections open reclean
actions that close only on later cleaning evidence, and spill
reports resolve against response targets through the clean
that dealt with them.

## Grounds

`grounds.py` manages trees, planting and seasonal care: tree
inspection intervals follow visitor target and condition,
inspections raise severity-deadlined work, nesting-season work
needs a clear nesting check and protected trees need consent.
Beds carry weekly water budgets by planting kind with watering
logged by source, and seasonal tasks close with evidence.
