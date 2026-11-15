# Changelog

All notable changes to Reefly are documented here. Versions follow
semantic versioning; each release is tagged `vX.Y.Z`.

## 1.6.2 (2024-11-30)
- Quality fixes from the second quality review round. The
  life-support equipment status machine copy-pasted across
  alkalinity, ozone, power, rodi, skimmer and uv is consolidated
  into `values.equipment_manual_moves` and
  `values.guard_manual_move`, with modules declaring only their
  fault statuses and recovery hints and a regression guard
  against redefinition. Structured operational logging arrives:
  stdlib logging with a JSON-lines formatter, silent unless
  `REEFLY_LOG` is set, emitting committed mutations and refused
  commands to stderr so stdout answers stay clean. The release
  workflow gains a PyPI trusted-publishing job behind the
  verified build, and CI type-checks the shared test helpers
  alongside `src`.

## 1.6.1 (2024-11-20)
- Quality fixes from the quality review round. The
  near-identical `_money` helpers in collection and transport
  are consolidated into `values.optional_money_cents` with a
  regression guard against per-module redefinition, matching
  the earlier date-helper and keeper-helper cleanups. A release
  workflow now builds the sdist and wheel on version tags,
  verifies the wheel installs and runs, checks the tag matches
  the package version and uploads the distributions as
  artifacts. A `docker-compose.yml` runs the image against a
  named volume, and the README gains upgrading and
  troubleshooting sections.

## 1.6.0 (2024-11-10)
- Grounds (schema migration 97): `grounds tree-create` registers
  trees by species, location and visitor target, with inspection
  intervals that follow risk -- a poor tree over a queue is
  inspected every 180 days, a sound tree in a quiet corner every
  three years. Inspections grade condition and raise work
  (deadwood, crown work, felling) with severity deadlines.
  Completing work in nesting season requires a clear nesting
  check within 14 days, and protected trees need a consent
  reference for anything beyond deadwood removal; storm damage
  raises emergency work and resets the inspection clock.
  Planting beds carry weekly water budgets by kind -- drought-
  tolerant planting is budgeted far below ornamental -- and
  watering is logged by source against the budget. Seasonal
  tasks (gritting, leaf clearance, repairs) close with
  completion evidence. `grounds due` surfaces inspections, open
  work, over-budget beds and tasks; the report covers tree
  condition, work cost, watering by source and mains share.
  Import/validate gained deadline, consent, nesting-check and
  felling invariants.

## 1.5.0 (2024-10-31)
- Housekeeping (schema migration 96): `housekeeping zone-create`
  registers cleaning zones (gallery zones belong to an exhibit)
  with routine intervals in hours, deep-clean and inspection
  intervals in days and a pass score. Cleans name their cleaner
  -- an active keeper, or a contractor -- with duration and
  consumables cost; routine and deep cleans reset their clocks
  while spill and biohazard cleans do not, and a gallery deep
  clean is refused around visitors. Scored inspections below the
  pass mark open a corrective reclean action with a next-day
  deadline, closing only on a routine or deep clean recorded
  after the failure. Spill, biohazard and broken-glass reports
  carry response targets by kind and resolve through the clean
  that dealt with them, freezing response time and target
  verdict. `housekeeping due` surfaces overdue routine and deep
  cleans, inspections, actions and open reports; the report
  covers cleaning hours, consumables cost per square metre,
  inspection pass rate and spill response performance.
  Import/validate gained inspection-verdict, action-evidence,
  spill-response and deadline invariants.

## 1.4.0 (2024-10-22)
- Solar generation (schema migration 95): `solar array-create`
  registers an array by panel count and watt-peak (hence kWp),
  inverter size (an undersized inverter is refused), tilt,
  azimuth, installed cost and an optional link to the electricity
  meter whose tariff and emission factor price its output.
  Expected yield comes from a documented specific-yield table by
  month, adjusted for orientation and yearly degradation, summed
  day by day. Cumulative generation and export dials are read
  like utility meters; each period freezes generation, expected
  kWh, performance ratio, capacity factor, savings (self-consumed
  at the meter tariff, exported at the export tariff) and carbon
  avoided, with verdicts for underperforming, fault-suspect and
  overperforming periods. Faults (inverter trips, string
  outages, damage) drive array status until resolved with cost;
  panel cleaning is logged against a 180-day clock. `solar due`
  surfaces overdue readings, weak arrays, stale faults and
  cleaning; the report covers generation, self-consumption,
  savings, carbon and payback against installed plus maintenance
  cost. Import/validate gained dial, verdict, savings and
  status/fault invariants.

## 1.3.0 (2024-10-12)
- Gift cards (schema migration 94): stored value with a signed
  ledger -- issue, reload, redeem, return-credit, refund,
  transfer, expiry and reactivation each append a transaction
  carrying the balance after it, and the card balance is always
  the sum of its ledger. Rules follow the money: gift cards
  issue $5-$500, reload to a $1,000 cap and last years, and an
  untouched card refunds to its purchaser while a partly spent
  one cannot; promotional cards cap at $100, expire within a
  year, and never reload or refund to cash; compensation cards
  must name the case they settle. Expiry is a sweep recognising
  unspent balance as breakage, with a 90-day grace reactivation
  restoring balance through the ledger. Lost cards freeze
  (unfreezing takes a second person) and replace by transferring
  the balance to a new code. Redemption can settle a sleepover
  booking balance directly, capped at what the booking owes.
  `gift-card due` surfaces cards expiring soon, unswept expiries
  and stale freezes; the report covers liability by kind,
  redemption rate, breakage and time to first spend.
  Import/validate gained ledger, kind-rule, return-credit and
  replacement/cancellation invariants.

## 1.2.0 (2024-10-02)
- Sleepovers (schema migration 93): `sleepover night-create`
  schedules an overnight night in an open exhibit with a sleeping
  capacity bounded by the exhibit's visitor capacity, a minimum
  guest count for viability, a per-guest price, a deposit
  percentage, a balance due day and a go/no-go decision deadline;
  one live night per exhibit per date. Group bookings enforce a
  minimum child age and chaperone ratios (one adult per eight
  children, one per five when the youngest is under eight), freeze
  total and deposit, and wait whole when the floor is full,
  promoting in order as cancellations free space. Guest
  cancellation refunds follow notice -- full at thirty days,
  deposit forfeited from fourteen, half inside a fortnight,
  nothing inside a week; waitlisted groups always refund in full,
  and cancelling the night refunds everyone. Staffing is a
  safeguarding rule: the lead is a keeper, the first-aider's
  certificate must cover the night, volunteers staff only while
  induction, safeguarding and background checks are live on the
  night date, nobody staffs two nights on one date, and one staff
  member per twenty guests (never fewer than two) is required
  before a night confirms. Check-in needs payment in full on the
  night itself; completion marks absences as no-shows and refunds
  the waitlist. `sleepover due` surfaces overdue decisions,
  deposits, balances and understaffed nights; the report covers
  occupancy, no-shows and net revenue. Import/validate gained
  capacity, money, chaperone, staffing, safeguarding and
  status-consistency invariants.

## 1.1.0 (2024-09-22)
- Uniforms and PPE (schema migration 92): `uniform type-create`
  registers garment types by category (uniform, PPE, footwear)
  with a replacement charge, a wash-life limit, a laundry cycle
  and a minimum stock per size; individual garments are tracked
  by size and wash count and retire at their wash limit. Issue is
  bounded -- in-stock garments only, active keepers only, and a
  per-category hold limit per keeper. Returns are judged: good
  goes to laundry, damaged is charged pro-rata to the wash life
  remaining, lost in full, and a charge can be waived only by
  someone other than the issuer. `uniform due` surfaces overdue
  issues, laundry past its cycle, garments near their wash limit
  and sizes below minimum; the report values outstanding charges.
  Import/validate gained wash-life, issue/status, hold-limit and
  charge/waiver invariants.

## 1.0.0 (2024-09-13)
- Loading dock (schema migration 91): `dock door-create`
  registers dock doors with a vehicle length limit and a
  cold-chain flag. Delivery bookings check the vehicle fits the
  door, frozen/chilled cargo gets a cold-chain door, live-animals
  and chemicals travel sealed, no two bookings overlap on a door,
  and chemicals never share the yard with frozen, chilled or
  live-animals deliveries in the same window. Arrival verifies
  the seal; goods-in inspection judges a measured temperature
  against the cargo band (frozen, chilled, live-animals) and
  splits received quantities into accepted/rejected/damaged -- a
  failed temperature cannot be accepted whole. Frozen, chilled
  and live-animals deliveries cannot complete uninspected;
  departure freezes dwell overstay, late arrivals and no-shows
  surface in `dock due`, and the report ranks suppliers by
  temperature failures and rejections. Import/validate gained
  door-fit, overlap/segregation, verdict/quantity and completion
  invariants.

## 0.99.0 (2024-09-03)
- Touch pools (schema migration 90): `touchpool pool-create`
  registers a supervised handling pool in an exhibit with a
  capacity, a maximum session length and a rest buffer between
  sessions. Only handleable species can be stocked -- aggressive
  or territorial temperaments are refused -- and each stocked
  species carries a daily handling cap in minutes plus whole rest
  days per week. Scheduling checks capacity, the 1:15 staff ratio,
  session length, overlap including the rest buffer, and every
  stocked species' handling cap and rest days. Opening a session
  needs a named hand-washing attestation and a fresh same-day
  water check inside every stocked species' temperature band.
  Incidents (bite, scratch, slip, allergic) log first aid against
  the session; serious incidents always need follow-up resolved by
  someone other than the first-aider, and open follow-ups age into
  `touchpool due`. Import/validate gained capacity/staffing,
  overlap, handleable-species, opening-evidence and follow-up
  invariants.

## 0.98.0 (2024-08-24)
- Lockers and cloakroom (schema migration 89): `lockers
  bank-create` registers locker banks with a deposit and overdue
  tariff; lockers have sizes and an accessible flag. Rentals take
  the deposit in cents and run an included eight-hour period, then
  an overdue fee per started hour capped at the deposit; return
  settles fee against deposit and refunds the rest, and a lost key
  forfeits the lock-replacement charge and takes the locker out of
  service. Forced opening requires two distinct staff actors and a
  reason (the same actor twice is refused), inventories the
  contents, holds the deposit against them and keeps the locker
  out of service until they are claimed (description match,
  deposit balance refunded) or disposed of after retention (thirty
  days, ninety for valuables). Cloakroom coats, buggies and bags
  check in against numbered tickets; collection needs the ticket,
  a lost ticket needs a description match and a second staff
  member, and uncollected items age into the same retention rules.
  `lockers due`/`report` surface overdue rentals, held contents
  and cloakroom retention. Import/validate gained settlement
  arithmetic, two-staff, held-contents, retention-span and
  lost-ticket invariants.

## 0.97.0 (2024-08-15)
- Parking and visitor arrival (schema migration 88): `parking
  zone-create` registers car-park zones with a maximum stay,
  overstay tariff and EV price; bays are standard, accessible, EV
  (with charger rating), coach or staff. Parking sessions enforce
  bay rules -- accessible bays need a blue badge, coach bays a
  coach, staff bays a staff permit valid that day -- and one
  vehicle/one bay occupancy. Allowed stay follows the zone clock,
  with badge and permit extensions; departure freezes overstay
  minutes and the per-started-hour charge in cents, and sessions
  still overstaying surface in `parking due`. EV charging starts
  only on an EV bay with a parked vehicle, cannot outlive the
  session, and meters kWh priced at the zone tariff (energy beyond
  what the charger could deliver is refused). Coach bookings
  reserve against daily coach-bay capacity with arrival/no-show
  states; staff/annual permits expire, cannot overlap per vehicle,
  and surface before lapsing. Accessible/EV/staff-bay misuse is
  recorded as incidents with repeat counts. Import/validate gained
  bay-rule, overstay-arithmetic, EV-cost, coach-capacity and
  permit-overlap invariants.

## 0.96.0 (2024-08-05)
- Catering and food safety (schema migration 87): `catering
  unit-create` registers cafe fridges, freezers, hot-hold, cold
  display and dry stores, each judged against its holding band
  (fridge 0-5 C, freezer at most -18 C, hot-hold at least 63 C).
  An out-of-band temperature log opens a corrective action that
  closes only on a later in-band reading, and batches stored in a
  unit with an open excursion cannot be served. Menu items carry
  the fourteen-allergen matrix: ingredients whose allergens are
  undeclared, or contradict a free-from claim, are refused, so the
  published matrix cannot disagree with the recipe. Food batches
  carry use-by dates and portion counts; expired batches are never
  served, waste is recorded with reason and value, and remaining
  portions always follow from serve/waste events. Cleaning
  schedules recur per area/task with sign-off (a verifier must not
  be the cleaner). `catering due`/`report` surface overdue checks,
  expired batches and cleaning with compliance percentages.
  Import/validate gained verdict-arithmetic, excursion-evidence,
  allergen-matrix, portion-arithmetic and sign-off-clock
  invariants (in the new `ops/checks_visitor.py`).

## 0.95.0 (2024-07-26)
- Building water hygiene (schema migration 86): `hygiene
  outlet-create` registers taps, showers, hose bibs, drinking
  fountains and eyewash stations by supply (hot/cold/mixed),
  sentinel flag and flush interval. Flushing runs on a clock and
  out-of-use outlets stagnating past thirty days surface instead of
  being forgotten. Temperature checks are judged against bands
  (hot 50 C within a minute, cold at most 20 C within two, mixed
  38-43 C anti-scald) and a failure opens a remedial action.
  Legionella samples carry action levels: 100-999 CFU/L opens a
  resample and investigation, 1000+ opens disinfection, 10000+
  takes the outlet out of use until a passing resample, and a
  disinfection closes only on a later sample under 100 CFU/L.
  Risk assessments expire by rating (high six months, medium a
  year, low two) and supersede per area. `hygiene due`/`report`
  surface flush, temperature, sample and review overdues with
  compliance percentages. Import/validate gained verdict-arithmetic,
  clearance-evidence and review-span invariants.

## 0.94.0 (2024-07-16)
- Lost property (schema migration 85): `lost-property found` logs a
  found item with a public description and a withheld
  distinguishing detail; retention runs by category (perishables a
  day, medication a week, clothing/keys/documents a month, cash
  and electronics ninety days, jewellery six months) and valuables
  must be stored in the safe. Lost reports are matched by a scored
  suggestion (category, shared description words, exhibit, date
  proximity) and linking refuses cross-category or found-before-lost
  matches. Release needs proof -- the withheld detail, the exact
  cash amount, or ID for documents -- refused claims are recorded
  and three refusals lock the item behind senior approval.
  Disposition waits out retention and follows the category:
  documents/cards return to issuer or are destroyed, medication is
  destroyed, cash is donated with a witness. `due`/`report` surface
  expired retention, locked items, stale reports and the reunited
  rate. Import/validate gained claim-pairing, match, disposition
  and safe-storage invariants.

## 0.93.0 (2024-07-07)
- Keys and access control (schema migration 84): `keys zone-create`
  rates access zones public/staff/restricted/critical; locks sit in
  zones and key copies are change, sub-master, master or
  grand-master. `keys issue` refuses a keeper whose role does not
  clear the zone or the key level, caps issue spans by level
  (grand-masters go out for a day) and keys per keeper, and overdue
  issues surface by name. Reporting a key lost opens rekey jobs for
  every lock it opened and marks them rekey-required -- no key for
  such a lock may be issued or cut, a lost-key rekey cannot be
  cancelled, and completing one destroys the old cabinet copies.
  Cabinet audits name missing and unexpected keys; `keys due`/
  `report` surface overdue issues, open rekeys, locks past their
  rekey interval and restricted zones overdue an audit.
  Import/validate gained issue-pairing, span, rekey-pairing and
  audit-verdict invariants.

## 0.92.0 (2024-06-27)
- Fleet (schema migration 83): `fleet vehicle-create` registers
  vans, trucks, boats, forklifts, trailers and ATVs with capacity,
  seats, meter (km or engine hours), expected consumption and
  insurance/inspection expiries; drivers carry licence categories
  and expiry. `fleet trip-start` refuses an unlicensed or expired
  driver, expired vehicle documents, overloads and double-booking
  of vehicle or driver; `trip-return` freezes distance and fuel
  consumption per 100 units and flags consumption far above the
  expected rate. Pre-use checks open defects per failed item and
  ground the vehicle on safety items until rectified. Service,
  repair, inspection and insurance events carry cost in cents and
  reset service/document clocks; `fleet due`/`report` surface
  services due, expiring documents and licences, trips still out
  and cost per distance unit. Import/validate gained meter
  arithmetic, grounding-pairing and capacity invariants.

## 0.91.0 (2024-06-17)
- Fire and life safety (schema migration 82): `fire asset-create`
  registers extinguishers, detectors, alarm panels, sprinkler
  zones, emergency lights, fire doors, hose reels, hydrants,
  smoke vents and AEDs with per-kind inspection intervals.
  Inspections judge readings against bands (extinguisher gauge,
  emergency-light battery minutes, AED charge, hydrant/sprinkler
  pressure) as well as the inspector's result; a fail impairs the
  asset and opens a severity-rated defect, a critical defect
  takes it out of service until rectification plus a passing
  re-inspection. Impairing a panel, sprinkler zone or detector
  needs a named fire watch and escalates when left open.
  `fire coverage` names exhibits missing in-service extinguisher,
  detector or emergency light; `due`/`report` surface overdue
  inspections, expiring consumables and pass rates.
  Import/validate gained verdict-arithmetic, status-pairing and
  fire-watch invariants.

## 0.90.0 (2024-06-08)
- Permit to work (schema migration 81): `work-permit create` opens
  a hot-work, confined-space, working-at-height, electrical,
  chemical-handling or excavation permit against an exhibit/tank,
  each kind with its own validity-span ceiling and controls --
  rescue plans and two-person crews for confined entry, a
  thirty-minute fire watch for hot work. Approval must come from
  someone other than the requester. Activation checks the window,
  recorded lock isolations for electrical work, a same-day passing
  gas test (oxygen/LEL/H2S/CO bands) for confined entry, and
  conflicts with incompatible active permits in the same place; a
  failing gas test suspends a live permit. Extensions cannot pass
  the span ceiling; close-out requires the area restored, every
  lock removed and the fire watch actually stood. `due`/`report`
  surface overdue close-outs, expiring permits and drafts awaiting
  approval. Import/validate gained span, gas-verdict, activation
  and close-out invariants.

## 0.89.0 (2024-05-29)
- Backup power (schema migration 80): `power generator-create`
  registers a diesel, natural-gas or propane generator with
  derating, fuel tank and UPS; `power load-add` classifies loads
  critical, essential or deferrable (optionally per tank, UPS
  flagged) and refuses committed load beyond derated capacity.
  Exercise tests freeze load percent and judge start time, voltage,
  frequency, coolant and oil pressure; failures degrade the machine
  and open an incident, underloaded diesel tests are marginal (wet
  stacking), and recovery needs service plus a passing test. Fuel
  burn decrements the tank; outages record start success and load
  served with outcome computed against critical load (a failed
  start degrades the generator). `power plan` gives headroom, fuel
  autonomy hours, UPS bridge minutes and next dues; `due`/`report`
  surface overdue exercises, low fuel and outage history.
  Import/validate gained pairing, capacity, verdict-arithmetic and
  closure-evidence invariants.

## 0.88.0 (2024-05-19)
- Alkalinity and calcium dosing (schema migration 79): `alkalinity
  system-create` registers a calcium reactor, kalkwasser or
  two-part system against measured demand in dKH/day, refusing
  freshwater tanks, incomplete reactor specs, and kalkwasser whose
  evaporation ceiling cannot meet demand. Readings compute delivery
  from method physics (effluent flow x alkalinity lift, saturated
  limewater strength, solution concentration), freeze the balance
  and seven-day projection, and deplete consumables by
  stoichiometry (media 50 mg/meq, CO2 22 mg/meq). Under- and
  over-delivery, consumable exhaustion and pH risk (tank ceiling,
  chamber floor, kalk dose beyond evaporation) degrade the system;
  recovery needs the matching corrective event plus a fit reading.
  `alkalinity plan` solves for the effluent flow or dose that meets
  demand, consumable/CO2 days left and two-part salt creep;
  `due`/`report` surface low consumables and overdue calibrations.
  Import/validate gained pairing, arithmetic and closure-evidence
  invariants.

## 0.87.0 (2024-05-09)
- Protein skimming / foam fractionation (schema migration 78):
  `skimmer unit-create` sizes a unit against the tank it serves,
  refusing freshwater tanks, rated volumes outside a sane ratio of
  the tank, implausible air-per-neck-area and pump turnover.
  Readings freeze air:water ratio, turnover, skimmate rate, neck
  loading, air health and salt mass exported. Air-draw collapse,
  cup overflow (excess measured), wet skimming that would drag
  salinity down, and a dry neck with healthy air degrade the unit
  and open an incident; recovery needs the matching corrective
  event (airline clean, pump service, cup empty, foam adjustment,
  neck clean) plus a fit reading. `skimmer plan` projects cup fill,
  weekly salt loss and salinity drift; `due`/`report` surface full
  cups, overdue service, weak air and stale readings.
  Import/validate gained incident pairing, reading arithmetic and
  closure-evidence invariants.

## 0.86.0 (2024-04-30)
- RO/DI water production plant (schema migration 77): `rodi
  unit-create` registers a purified-water unit by membrane class
  (tap-water, brackish, seawater), refusing rated recoveries
  outside the class band, rated flows the membrane count and size
  cannot support, coarse sediment stages and baselines already
  under the class rejection floor. Readings freeze salt rejection
  (1 - product/feed), temperature-normalized product flow
  (corrected to 25 C at ~3%/C), recovery, DI resin equivalents
  consumed by the ionic load (post-membrane TDS x volume), carbon
  chlorine load (feed throughput x feed chlorine) and a verdict.
  Post-DI TDS over the breakthrough gate, rejection under the
  class floor, a clogged-prefilter pressure drop, or production
  through exhausted carbon with chlorine in the feed degrades the
  unit and opens an incident in the same transaction; stored
  product water is flagged unfit and draws are refused.
  Recovery requires the matching corrective event (resin change,
  membrane cleaning/replacement, prefilter change, carbon
  change) followed by a fit reading. Membrane cleaning records
  before/after normalized flow and its recovery; membrane
  replacement resets the rejection baseline the next fit reading
  re-establishes. Production credits the purified-water store
  (overflow refused); draws for salt mixing and top-off debit it
  and are refused beyond the level. `rodi plan` gives resin days
  left and projected exhaustion, membrane health against baseline
  and rated flow, carbon remaining, storage cover and the next
  consumable due; `rodi due`/`report` surface resin and carbon
  near exhaustion, overdue prefilters and sanitizations,
  rejection trending down from baseline, degraded units, stale
  readings and low storage. Import/validate gained incident
  pairing, reading arithmetic/verdict and incident-closure
  evidence invariants.

## 0.85.0 (2024-04-20)
- UV sterilization dose control (schema migration 76): `uv
  unit-create` registers a unit against a tank with a target dose
  class (clarifying 30, disinfection 60, protozoa 120 mJ/cm2),
  refusing units whose best possible dose at minimum flow cannot
  reach their class, protozoa-class units without pre-filtration,
  and rated flows unsupported at end of lamp life. Readings
  compute delivered dose from lamp watts, lamp-output ageing
  (100% new decaying to 70% at rated life), quartz-sleeve fouling
  since the last cleaning (salinity-dependent, doubled without a
  sleeve), water UV transmittance and flow, freezing factors,
  dose and verdict (meets/marginal/under-dosed) on the row. An
  under-dosed reading on an occupied tank degrades the unit and
  opens an incident in the same transaction; recovery requires a
  meets-target reading after a corrective action (sleeve
  cleaning, lamp replacement or a flow reduction). Lamps lit
  under minimum flow trip the unit; restart requires a recorded
  cause, a safe lamps-off reading at or over minimum flow since
  the trip, and approval by an active senior-keeper, manager or
  vet-tech other than whoever recorded the tripping reading. The
  lamp-hours counter is monotonic and calendar-checked; lamp
  replacement resets it and requires the mercury lamps'
  hazardous-waste disposal reference, and is refused on running
  or tripped units. `uv dose-plan`/`flow-plan` give the maximum
  flow still meeting target at current ageing/fouling/UVT and the
  projected date dose falls under target at the current flow.
  `uv due`/`report` surface lamps near or past rated life,
  overdue sleeve cleanings, degraded/tripped units, stale
  readings, occupied tanks with no UV cover and units projected
  to have drifted under target since their last reading.
  Import/validate gained incident pairing, reading dose
  arithmetic and incident-closure evidence invariants.

## 0.84.0 (2024-04-10)
- Ozone and ORP control (schema migration 75): `ozone
  system-create` registers a generator against a tank with an ORP
  band inside the plausible aquarium range, refusing systems
  without carbon polishing on occupied tanks and generators
  oversized for the tank volume. Readings judge ORP, residual
  ozone and dose together; residual over the trip limit or ORP far
  over the band trips the system in the same transaction and
  opens an incident, and dosing readings are refused while tripped
  (zero-dose residual checks are how you prove the water clear).
  Monthly interlock tests (flow switch, residual sensor, carbon
  bed, vent-gas destruct) trip a running system on any failure.
  Restart requires a recorded root cause, a passed interlock test
  and a safe residual reading since the trip, and approval by an
  active senior-keeper, manager or vet-tech other than whoever
  recorded the tripping reading. `ozone dose-plan` suggests a
  dose from the ORP deficit to mid-band, capped by generator
  capacity and the tank-volume ceiling. `ozone due`/`report`
  surface tripped systems, overdue interlock tests and stale
  readings. Import/validate gained trip/incident pairing, reading
  verdict arithmetic and restart-evidence invariants.

## 0.83.0 (2024-03-31)
- Structural panel integrity (schema migration 74): `structure
  panel-create` registers a viewing panel (material, position,
  dimensions, thickness, water depth) and computes area, foot
  pressure and resultant force from the tank's salinity class,
  plus a required-thickness screening heuristic and safety factor;
  panels under eighty percent of required thickness are refused.
  Registering a successor at the same tank and position retires
  the old panel. Inspections grade crazing, scratching and seam
  condition, measure deflection against a span limit, and compute
  a condition score and grade -- leak signs or a failing seam are
  urgent regardless of arithmetic. Repair/urgent inspections open
  one corrective action per panel (polish, reseam,
  structural-engineer, drain-down, replace-panel) that closes only
  on a later sound/watch re-inspection, except replacement, which
  closes when the successor panel is registered. Inspection
  intervals follow material and halve after fifteen years;
  `structure due`/`report` surface overdue inspections and
  actions, urgent panels and occupied tanks with no panel.
  Import/validate gained open-action, inspection-score and
  closure-evidence invariants.

## 0.82.0 (2024-03-22)
- Thermal stress and bleaching response (schema migration 73):
  `thermal profile-set` records one active bleaching threshold per
  tank, derived from the most heat-sensitive resident species when
  not given explicitly, with a sensitivity class that scales the
  stress bands. Daily maximum observations accumulate
  degree-heating-weeks over the trailing eighty-four days; hotspot
  opens a watch event and accumulated DHW escalates it through
  warning and alert to severe. An event earns recovering only after
  seven hotspot-free days, relapses if heat returns, and closes
  only with a post-peak bleaching survey (colonies paled/bleached,
  computed percentages and severity grade) and no planned response
  actions outstanding. Response actions carry kind deadlines;
  relocating sensitive animals needs a destination tank proven
  cooler than the source threshold, and critical actions cannot be
  skipped during an alert or severe event. `thermal due`/`report`
  surface unprofiled occupied tanks, stale observations and
  weighted bleached share. Import/validate gained active-profile,
  hotspot-arithmetic, closure-evidence and survey-arithmetic
  invariants.

## 0.81.0 (2024-03-12)
- Circulation and flow audits (schema migration 72):
  `circulation target-set` records one active turnover target per
  tank (volumes per hour, inside the plausible band for its
  salinity class) plus a dead-zone allowance; replacement retires
  the old target. `circulation survey` measures return and in-tank
  flow and zone velocities (at least four zones) and computes the
  verdict: turnover within twenty percent of target, dead zones
  (under 2 cm/s) within allowance, no blast zones (over 60 cm/s),
  with mean velocity and uniformity (coefficient of variation)
  reported. A failing survey opens a corrective action due in
  fourteen days; a second failure extends it rather than stacking
  a duplicate, work notes record what changed, and only a later
  passing survey closes it -- the re-survey is the evidence.
  `circulation due` names occupied tanks overdue a survey (ninety
  days), overdue actions and failing tanks; `circulation report`
  rolls up pass rates. Import/validate gained active-target,
  turnover-arithmetic and action-closure-evidence invariants.

## 0.80.0 (2024-03-02)
- Algal bloom and nuisance-organism response (schema migration
  71): `algae detect` opens an outbreak on a tank with severity
  computed from coverage times the nuisance kind's risk weight
  (dinoflagellates and cyanobacteria weigh heaviest, diatoms
  lightest); one open outbreak per tank and kind, so a second
  report is a reassessment, not a new incident. Treatment steps
  (`algae action-plan`) carry livestock-safety gates: chemical
  treatment must name the chemical, needs a senior-keeper, manager
  or vet-tech approver, and is refused while quarantine animals are
  resident; blackouts over three days need the same approval.
  Reassessments track coverage, flag growth under treatment as
  escalated, and move the outbreak to monitoring at ten percent
  coverage or less (a relapse returns it to treating); resolution
  needs a week of monitoring, final coverage at five percent or
  less, and at least one completed step. A repeat inside sixty
  days links as a recurrence. `algae due`/`algae report` surface
  untreated severe outbreaks, stale assessments and recurrence
  rates. Import/validate gained open-outbreak, recurrence-chain
  and chemical-approval invariants.

## 0.79.0 (2024-02-22)
- Anesthesia and sedation events (schema migration 70):
  `health-check anesthesia-plan` computes the dose from the agent's
  route -- immersion concentration (mg/L) times bath volume, or
  injection rate (mg/kg) times a fresh body weight -- and refuses a
  rate outside the agent's band. The event walks planned ->
  approved -> in-progress -> recovering -> completed: approval
  needs an active vet-tech/manager who is not the planner,
  induction enforces the required fast (emergencies need a written
  reason), vitals form a forward-only timeline where a heart rate
  fallen over 40% from baseline opens an adverse event that a vet
  must review before completion, and completion needs a responsive
  final reflex score plus a recovery score (a poor score needs an
  extended-observation note). A seven-day cooldown separates
  sedations of one animal. `anesthesia-due`/`anesthesia-report`
  surface stale plans, animals under anesthesia and adverse rates.
  Import/validate gained open-event, dose-arithmetic and
  vitals-timeline invariants.

## 0.78.1 (2024-02-12)
- Split the health-check CLI surface out of `cli/care.py` into
  `cli/health.py` after it crossed the 1,000-line CLI area guard;
  command names and behaviour are unchanged.

## 0.78.0 (2024-02-02)
- Animal identification marks (schema migration 69): `health-check
  mark-apply` registers PIT tags, external tags, bands, fin clips,
  photo-ID, tattoos and elastomer marks with codes unique among
  live marks collection-wide; individual kinds require a
  quantity-one specimen record. `mark-lookup` resolves a scanned
  code to its animal. Verification runs on a per-kind interval; a
  read that does not match the expected code opens a mismatch that
  stays open until a clean verification or replacement.
  `mark-lost`/`mark-remove` close a mark with a reason, and
  `mark-replace` links successor to predecessor so the identity
  chain is unbroken; a freed code may be reissued to the same
  animal but never to a different one. `mark-due` lists overdue
  verifications, open mismatches and unmarked individuals;
  `mark-report` measures marking coverage. Import/validate gained
  live-code, replacement-chain and individual-mark invariants.

## 0.77.0 (2024-01-23)
- Growth curves and condition assessment (schema migration 68):
  `health-check growth-profile-create` records a species' von
  Bertalanffy parameters (L-inf, K, t0) and length-weight
  relationship, one active profile per species with explicit
  replacement retiring the old; an L-inf far under the species'
  adult size is refused. `growth-age-basis` records a known or
  estimated hatch/birth date per specimen, correctable only with a
  reason. Measurements (`growth-measure`, or `growth-sync`
  materialising them idempotently from health checks that captured
  length/weight) are raw facts assessed on read against the active
  profile: predicted length at age, length ratio, expected weight
  at length and condition ratio, with stunted, slow-growth,
  over/under-condition and shrinkage flags. `growth-show`,
  `growth-due` (life-stage measurement intervals, juveniles
  monthly) and `growth-report` round it out. Import/validate
  gained growth profile-uniqueness, health-check-link and
  age-basis-order invariants.

## 0.76.0 (2024-01-14)
- Drip acclimation sessions (schema migration 67): `health-check
  acclimation-plan` derives the session from measured source water
  and the destination tank's latest complete water test (or explicit
  targets) -- required duration is the slowest of salinity,
  temperature and pH rate limits for the sensitivity class
  (standard/sensitive/fragile), and the drip rate follows from
  container volume and exchange multiple. A salinity gap over 8 ppt
  refuses the standard protocol, the destination must be a live
  tank whose salinity class suits the species, and one open session
  per specimen is enforced. Readings during a running session are
  judged against the planned linear path and flagged when ahead of
  pace or overshooting the destination. Completion is gated on the
  full planned duration elapsing and a final reading within
  tolerance on every parameter; sessions extend with a reason or
  abort with one. `acclimation-list/show/readings/report` (abort
  rate, planned versus actual minutes, flagged readings) round it
  out. Import/validate gained acclimation open-session,
  salinity-class and completed-duration invariants.

## 0.75.0 (2024-01-04)
- Preventive-health calendar (schema migration 66): species
  protocols (`health-check protocol-create/protocols/
  protocol-status`) define recurring vaccination, deworming,
  screening, bloodwork, dental, eye and weight-review work with an
  interval, grace period, initial offset from acquisition, priority
  and a vet-required flag; a protocol may target one species or
  every species. `preventive-generate` materialises tasks for live
  specimens whose next due date (last completion plus interval, or
  acquisition plus the initial offset) falls inside the horizon and
  is idempotent -- one open task per protocol and specimen.
  `preventive-due` escalates by grace (due, overdue, and escalated
  for critical protocols past grace or anything a full interval
  late). Completing a vet protocol requires a recorded condition
  and writes the linked health check in the same transaction;
  deferral needs a reason and is capped at three defers and ninety
  days past due, and skipping needs a reason with the next cycle
  running from the skipped due date so it buys no extra interval.
  Pausing stops generation and hides tasks from due lists; retiring
  cancels open tasks and is final. `preventive-schedule`,
  `preventive-calendar` and `preventive-report` (on-time versus late
  compliance per protocol) round it out. Import/validate gained
  preventive species-match, health-check-link and open-task
  uniqueness invariants.

## 0.74.0 (2023-12-25)
- What-if stocking simulator (schema migration 65): `stocking
  simulate/create/change/drop-change/evaluate/show/list/decide/
  archive/compare/report` project adding and removing whole species
  groups against a tank without touching a specimen row. Evaluation
  checks the whole projected community at once -- bioload against
  capacity (over blocks, over 85% warns), tank salinity/temperature
  fit, the shared temperature/pH/salinity window left by intersecting
  every projected species' ranges (empty blocks, narrow warns),
  recorded incompatibilities, minimum group sizes, temperament
  friction (aggressive with peaceful, territorial crowding,
  aggressive conspecifics), removals beyond what the tank holds,
  maintenance/decommissioned tanks, and threatened-species permit
  warnings -- and stores the findings with the snapshot. Scenarios
  move draft -> evaluated -> approved/rejected/archived; editing an
  evaluated scenario drops it back to draft with the snapshot
  cleared, approving a blocked verdict is refused, and approving a
  caution (or rejecting) needs a reason. `simulate` runs the same
  projection ephemerally; `compare` diffs two evaluated scenarios
  for one tank. Import/validate gained stocking verdict-consistency
  and decision-state invariants.

## 0.73.0 (2023-12-16)
- Outbreak exposure tracing (schema migration 64): `biosecurity
  trace/traces/trace-show/contacts/contact-status/trace-due/
  trace-report` answer who shared water with a sick tank before the
  threat was confirmed. Residency intervals are reconstructed per
  specimen from acquisition dates and transfer history; a trace
  looks back a window from detection (default the threat's fallow
  period) and records direct residents, animals that transferred
  out of the outbreak tank during the window, and second-order
  contacts that shared a destination tank with an exposed animal
  after it arrived. Each contact is risk-rated with a
  recommendation (quarantine/test/watch/no-action) and a
  watch-until date one fallow period past its last exposure.
  Contacts move watching -> quarantined -> cleared/confirmed (or
  dismissed with a reason); clearing before the watch period ends
  is refused, confirming a contact now living in another tank
  opens a linked suspected outbreak there (or links the live one
  already open for that threat), and a trace closes itself when
  its last open contact resolves. `trace-due` lists high-risk
  contacts still merely watching and watches that have elapsed.
  Import/validate gained exposure watch-window and trace-closure
  invariants.

## 0.72.0 (2023-12-06)
- Nitrogen-cycle establishment (schema migration 63): new or
  renovated tanks get a tracked fishless cycle case (`tank cycle
  start/dose/evaluate/show/list/fail/abandon/due/dose-calc`) instead
  of keeper folklore. Methods: fishless ammonia, fish-food,
  seeded-media (source tank must be mature -- holding animals or
  itself cycled) and bottled bacteria; a cycle refuses a tank with
  live residents and a second open case per tank. Doses record the
  ammonia source with a calculator (target mg/L and solution
  strength against tank volume give millilitres). `evaluate` walks
  setup -> dosing -> nitrite-spike -> nitrate-present -> cycled
  purely from the tank's recorded water tests: nitrite must have
  spiked and fallen, nitrate must be present, ammonia and nitrite
  must read clean on two consecutive full-panel test days after a
  dose, past a method minimum (7 days, 5 bottled, 3 seeded);
  dirty readings after cycling regress the phase and re-close the
  gate, and a 21-day no-nitrite stall is flagged with a next
  action. Stocking is gated in `check_placement` -- a tank whose
  latest cycle is not cycled refuses animals on every placement
  path (`tank_not_cycled`); tanks with no cycle case are
  grandfathered. The only way through is `--cycle-override-by` an
  active senior-keeper/manager (PIN-verified where enrolled) with
  `--cycle-override-reason` on specimen create/transfer, recorded
  as a cycle event and in the audit trail. While a cycle is open
  the generic ammonia/nitrite water alerts are suppressed for that
  tank (the process working, not an emergency); nitrate and
  species-range alerts still fire. Import/validate gained cycle
  state, dose-timing and uncycled-stocking invariants.

## 0.71.0 (2023-11-26)
- Quality round addressing the quality review round findings, no
  behaviour change and no schema migration. The 2,847-line `ops.py`
  grab-bag (backup, export/import, ~130 invariant SQL checks, audit)
  is split into the `reefly.ops` package -- `tables`, `backup`,
  `transfer`, `invariants` with the check SQL grouped thematically
  in `checks_core`/`checks_facility`/`checks_venue`/`checks_care`,
  and `audit` -- with the public names re-exported from
  `reefly.ops` so callers are unchanged; a regression guard keeps
  every submodule under 1,000 lines. List enrichment N+1s the grader
  flagged are batched into single aggregate queries:
  `collection.list_institutions` (open acquisition/deaccession
  counts), `biosecurity.list_threats` (live/total outbreak counts)
  and `biosecurity.list_outbreaks` (observation/treatment aggregates
  and fallow days; the five-query per-row path remains only for a
  single outbreak). `tests/test_cli_ops.py` now asserts on parsed
  JSON payloads (feed stock after restock, plan ration, medication
  stock, health-check condition/weight, course diagnosis, equipment
  cost/readings) instead of only exit code 0.

## 0.70.0 (2023-11-16)
- Keeper PIN authentication (schema migration 62): keeper identity
  was self-asserted -- typing another keeper's code passed every
  role gate. A keeper may now enrol a PIN (`keeper set-pin`, read
  from `REEFLY_NEW_PIN`, never an argument); from then on every
  action gated on that keeper through `require_active_keeper`
  requires the PIN presented via `REEFLY_PIN` (`pin_required` /
  `pin_invalid` / `pin_locked`), while keepers without a PIN are
  unaffected, so enrolment can roll out one keeper at a time. PINs
  are stored only as salted PBKDF2-HMAC-SHA256 hashes (200,000
  iterations, per-row count, 16-byte random salt); five consecutive
  failures lock the credential for 15 minutes, the count persists
  even when the refused mutation rolls back, and a success clears
  it. Changing a PIN needs the current one; a manager may reset or
  clear (`keeper clear-pin --manager`) and must present their own
  PIN if they have enrolled one; `keeper pin-status` reports state
  without hash material. Credential hashes are excluded from export
  and refused on import (keepers re-enrol after an import);
  whole-file backups contain them like everything else.
  Import/validate gained a keeper credential-state invariant.

## 0.69.0 (2023-11-07)
- Feed lot traceability and recall (schema migration 61): stock is
  held in lots -- creation and restock each open a lot (existing
  stock backfilled as `LEGACY`), culture harvest credits arrive as
  their own lot, and a feed's stock is always the sum of its lots'
  remaining grams with its expiry the earliest active lot expiry.
  Feeding (and training rewards) consume active unexpired lots
  first-expiry-first-out and record the per-lot allocation on the
  event; quarantined, recalled and expired lots are never fed, and
  an insufficient-stock refusal says how much is held each way. A
  suspect lot can be quarantined and released (not once expired);
  recall needs a senior-keeper, manager or vet-tech, stamps the lot,
  reports exposure per tank -- grams, feedings, first/last fed and
  current residents -- and raises one urgent keeper task per exposed
  tank. New `feeding lots`, `quarantine-lot`, `release-lot`,
  `recall` and `exposure` commands, `--lot`/`--received-on` on feed
  create/restock, and lot breakdowns in the stock report.
  Import/validate gained a feed-lot stock invariant (stock equals
  lot remaining, allocation sums, no feeding after recall).

## 0.68.0 (2023-10-28)
- Life-support outages and redundancy (schema migration 60): going
  `down` opens an outage record (existing down units backfilled);
  returning to service directly or via maintenance closes it, so
  downtime and repeat failures are measured. A critical unit down
  on an occupied tank raises an urgent maintenance task in the same
  transaction. Animal placement -- intake, transfer and quarantine
  release -- refuses a tank that has lost every supporting unit of
  a critical kind. New `equipment redundancy` (per-tank required-kind
  coverage: pump/filter always, backup-power on large tanks, skimmer
  on marine systems; missing/down/single-point/redundant) and
  `equipment outages` (open outages by days down, median restore
  time, downtime by kind, repeat-failure units) commands; equipment
  summaries carry failure count and any open outage. Import/validate
  gained an equipment outage-state invariant.

## 0.67.0 (2023-10-18)
- Feeding safety (schema migration 59): daily plans may declare
  fasting weekdays (`--fasting-days mon,thu`); the schedule skips
  them and feeding on a fasting day is refused. A live critical
  ammonia or nitrite alert blocks feeding that tank unless a
  senior-keeper, manager or vet-tech records an override reason,
  stored on the feeding event and audited. `feeding
  escalate-overdue` raises one urgent keeper task per missed stretch
  once a plan is 3+ days overdue. `feeding compliance` reports
  scheduled vs recorded feedings, adherence, mean ration deviation
  and overdue plans over a trailing window. The ration suggestion
  is temperature-adjusted from the tank's latest water test (clamped
  Q10 scaling around the tank range midpoint). Import/validate
  gained a feeding override/fasting invariant.

## 0.66.0 (2023-10-08)
- Quarantine screening panel (schema migration 58): clearance now
  requires a complete negative screening panel -- visual exam, fecal
  exam and skin scrape as the base, plus bacterial culture and viral
  PCR for threatened species, plus a gill biopsy once any positive
  result is on record -- with the latest result per kind negative on
  or before the clearance date, on top of the observation period,
  resolved symptoms, no active treatment course and no running
  medication withdrawal. A positive screening extends observation by
  14 days immediately and widens the panel; a senior-keeper, manager
  or vet-tech may extend observation manually with a reason.
  Release re-checks treatment/withdrawal. New `quarantine screen`,
  `screenings`, `extend`, `due` (cases at/past earliest clearance
  with their blockers) and `report` (ready/blocked by reason,
  extensions, median days to clear, positive rates by kind)
  commands; case listings carry panel progress and readiness.
  Import/validate gained a quarantine screening-state invariant.
  The median helper moved to `values.py` and is shared with water.

## 0.65.0 (2023-09-29)
- Water alert response (schema migration 57): alerts gain an
  assigned keeper and an escalation level (0-3). Response deadlines
  run from the alert date by severity -- critical: acknowledge the
  same day, resolve within 2 days; warning: 2 and 7 days -- and are
  computed from severity rather than stored. Only the assigned
  keeper may acknowledge an assigned alert. Escalation rises one
  level per day at most, manually with a reason, via the
  `water escalate-overdue` sweep over breached deadlines, or
  automatically when a retest still finds the parameter out of range
  past its deadline (the retest result now reports
  `alerts_escalated`). A critical alert escalated to level 2+ needs
  a senior-keeper, manager or vet-tech owner and must be resolved
  four-eyes by someone other than its acknowledger. Alert listings
  carry ack/resolve due dates, breach kind and days overdue;
  `water alert-due` lists live alerts at/past deadline and
  `water alert-report` rolls up live alerts by parameter and tank,
  escalated/unassigned/breached counts, acknowledgement and
  resolution deadline compliance, and median response times.
  Import/validate gained a water-alert escalation-state invariant.
  No new top-level command (98).

## 0.64.0 (2023-09-19)
- Mortality review (schema migration 56): a review case over each
  mortality record, walking open -> triaged -> investigating ->
  concluded with an escalated detour that pulls the deadline in.
  Classification (expected/unexpected/suspicious/
  infectious-suspected) carries a floor set by the opening facts --
  threatened species, a same-species cluster of 3+ deaths inside 14
  days, or a death with neither cause nor necropsy -- and triage may
  raise it but never lower it; deadlines run 30/14/7/3 days by
  classification. Opening snapshots species, conservation status,
  tank, last health condition, active treatments, open water alerts
  and cluster size. Suspicious/infectious cases, threatened species
  and cluster deaths cannot conclude without necropsy findings by a
  vet-tech, senior keeper or manager (synced back to the mortality
  record) and must be concluded four-eyes by someone other than the
  reviewer; a suspicious case closed as cause-unknown needs a
  preventive action, which can spawn a keeper task for an owner with
  a due date in the same transaction. `mortality unreviewed` lists
  deaths with no case yet and their classification floor,
  `mortality clusters` finds species losing 3+ animals in a window,
  `mortality due` lists live cases at/past deadline, and
  `mortality report` rolls up status, classification, cause,
  necropsy rate, time to conclude and the unreviewed backlog.
  Import/validate gained mortality-review invariants (snapshot
  agreement, necropsy/four-eyes/preventive-action conclusion rules).
  New `mortality` command (98 top-level).

## 0.63.0 (2023-09-09)
- Animal welfare indicator programme (schema migration 55),
  deepening the existing five-domain welfare module: indicator
  profiles cover one species or a named species group (one active
  profile per species/group) and fix weights for body condition,
  behaviour, appetite, social interaction and environment use
  plus a re-assessment interval (default 30 days). Assessments
  score a specimen or a species cohort in one tank 1-5 per
  indicator by an active keeper; the weighted score bands
  good/watch/concern/critical, with any indicator at 1 capping
  the band at concern so a collapsed indicator cannot average
  away. Assessments are immutable -- corrections supersede the
  original, which stays on record. A concern/critical band
  automatically opens the subject's action plan (owner keeper,
  due in 14 days for concern, 7 for critical, required actions
  derived from the low indicators); there is only ever one live
  plan per subject, so a further poor assessment extends its
  required actions and a critical one escalates it and pulls the
  due date in. Plans walk open -> in-progress -> resolved
  (outcome required) with an escalated exit that returns to
  in-progress, and can be reassigned to another active keeper.
  `welfare due` surfaces overdue plans, specimens past their
  profile interval and never-assessed specimens; `welfare
  report` gains an indicator section rolling bands up by tank
  and exhibit with overdue plans and assessment coverage.
  Import/validate gained welfare invariants (profile indicators
  and scope, assessment band/subject/supersede chain, plan
  singularity and outcome). No new top-level command (97).

## 0.62.0 (2023-08-31)
- Operations health (no schema migration): new `doctor` command
  (97 top-level) runs a read-only examination -- SQLite
  integrity and foreign-key checks, schema version against the
  latest migration, database file permissions (0600, with WAL
  sidecars warned on), audit-trail presence and growth, the
  cross-entity domain invariants, and cheap overdue counts for
  access-equipment loans, assistance requests, keeper tasks,
  quarantine observations past their window and open welfare
  actions. Each check reports pass/warn/fail with a detail line;
  overdue work and an empty audit trail warn, while a failed
  integrity, foreign-key, schema, permission or invariant check
  fails the examination and exits 1 with the full report still
  printed (`--json` supported, `--as-of` for the overdue counts).
- Verified defect fix: creating a database used to swallow
  `OSError` from the `chmod 0600`, silently leaving the file
  world-readable. The store now refuses a fresh database whose
  permissions cannot be restricted -- or do not verify as 0600
  afterwards -- with a typed `db_permissions` error (POSIX-mode
  verification skipped on Windows), covered by regression tests
  that monkeypatch `os.chmod` to fail and to no-op.

## 0.61.0 (2023-08-21)
- Guest accessibility (schema migration 54): loanable equipment
  (wheelchairs, strollers, sensory kits, hearing loops, mobility
  scooters) is tracked unit by unit with a refundable deposit, a
  home exhibit and a maintenance interval; only an available,
  maintenance-current unit can be lent. Loans are same-day --
  late return accrues a daily charge, damage adds an assessed
  charge, loss charges the full deposit, and total charges are
  capped at the deposit with the balance refunded; a senior may
  waive the deposit up front while charges stay recorded.
  Damaged returns go to maintenance, lost units leave service.
  Quiet sessions (sensory-friendly hours), per exhibit or
  venue-wide, must not clash with a public event, a
  guest-experience session or another quiet session in the same
  place. Assistance requests (mobility, visual, hearing,
  cognitive) walk open -> assigned -> in-progress -> completed,
  go only to active keepers, and complete only with a recorded
  outcome. `access due` surfaces overdue loans,
  maintenance-overdue units, pending assistance and upcoming
  quiet sessions; `access report` rolls up utilisation, charges
  and request outcomes. Import/validate gained accessibility
  invariants (loan/equipment state, quiet-session clashes,
  assistance assignment state). New `access` command (96
  top-level).

## 0.60.0 (2023-08-11)
- Guest experiences (schema migration 53): paid encounters --
  shark dives, snorkels, animal encounters, behind-the-scenes
  tours, keeper-for-a-day, feeding experiences -- are catalogued
  with per-session capacity, minimum age, swim/diving-cert
  requirement, keeper supervision ratio, price and duration; a
  shark dive must demand a diving certification. Sessions sit in
  an exhibit (in-water kinds in a tank) and may not overlap
  another session or a public event in the same place. Bookings
  check party eligibility, hold seats as reserved or join a FIFO
  waitlist, and confirm only with a signed waiver, payment in
  full and enough assigned keepers for the supervision ratio;
  supervising a diving-cert experience needs a keeper whose own
  dive certification is live on the day. Guest cancellation
  refunds by tier (100% at 7+ days, 50% at 3-6, 25% at 1-2, none
  on the day) and promotes the waitlist into freed seats;
  cancelling a session for animal welfare or weather refunds
  every live booking in full. Completion marks attended/no-show
  and releases never-confirmed reservations. `experience due`
  surfaces understaffed sessions and reservations awaiting waiver
  or payment; `experience report` rolls up revenue, refunds and
  no-show rate by kind. Import/validate gained experience
  invariants (capacity and supervision, eligibility and waiver,
  cancelled-session refunds, session overlap). New `experience`
  command (95 top-level).

## 0.59.0 (2023-08-01)
- Partnerships (schema migration 52): agreements with universities,
  conservation NGOs, school networks, sister aquariums, companies,
  government and community partners walk draft -> active ->
  expired, with suspended and terminated exits. Activation needs a
  senior signatory and a named contact on each side; an exclusive
  agreement blocks another active exclusive agreement of the same
  kind overlapping it. Obligations name an owner (us/them/joint)
  and a due date inside the term, complete with evidence or are
  senior-waived, and overdue obligations block renewal.
  Contributions record cash or in-kind pledges against receipts,
  which may not overrun the pledge. Reviews fall due annually on
  a derived schedule, score 1-5 in order, and a score below 3
  without an action plan blocks renewal. Renewal creates the
  successor starting the day after the current term ends;
  termination respects the agreement's notice period unless a
  senior waives it; suspension blocks new obligations and
  receipts. `partner due` surfaces overdue obligations,
  contributions and reviews plus expiring agreements; `partner
  report` rolls up pledges, receipts and review scores by
  agreement kind. Import/validate gained partnership invariants
  (exclusivity, obligations/contributions inside the term, renewal
  chain). New `partner` command (94 top-level).

## 0.58.0 (2023-07-23)
- Rescue and rehabilitation (schema migration 51): stranded
  sea turtles, seals, dolphins, whales, seabirds, sharks and rays
  walk reported -> admitted -> in-rehab -> release-ready ->
  released, with transferred, non-releasable, died and euthanised
  as the other endings. Admission needs an active marine/brackish
  holding tank (one live case per tank -- rehab animals are
  isolated) and a lead keeper. Assessments score body condition,
  mobility, feeding and behaviour 0-5 on a condition-driven
  cadence (critical 3 days, poor weekly, otherwise fortnightly)
  and drive the case condition; a poor assessment revokes
  release-readiness. Release-ready is earned: latest assessment
  at least 16/20 with no category below 3 and no older than 14
  days, minimum rehab time by kind (30 days for turtles down to
  7 for sharks/rays), and sign-off by a senior keeper or manager
  other than the lead. Protected kinds need a permit reference to
  release; tag and satellite-tag references are recorded and
  post-release sightings tracked. Non-releasable is a senior
  decision, euthanasia needs vet-tech/senior approval, death
  records necropsy. `rescue due` surfaces awaiting admission,
  overdue assessments, long stays and release-ready animals
  waiting; `rescue report` rolls up outcomes, release rate and
  median days in care by kind. Import/validate gained rescue
  invariants (tank isolation, release readiness, sightings after
  release). New `rescue` command (93 top-level).

## 0.57.0 (2023-07-13)
- Grants (schema migration 50): research, conservation, education,
  capital and operations grants walk applied -> awarded -> active ->
  closed, with declined/withdrawn exits before award. The award may
  not exceed the request and is drawn in derived tranches (even
  split, last absorbs rounding) that can be gated on milestones;
  an overdue milestone blocks further receipts, and tranches draw
  in order. Milestones complete with evidence or are waived by a
  senior keeper or manager. Expenses are purpose-eligible only,
  inside the award period, and may not exceed money actually
  received plus match contributed -- unreceived tranches cannot be
  spent. Match funding is a percentage of the award tracked per
  expense; funder reports fall due on a derived schedule and submit
  in order. Closing requires milestones settled, reports submitted,
  match met, and unspent received money returned or senior-waived.
  `grant due` surfaces stale applications, unreceived tranches,
  overdue milestones/reports, ending grants with unspent award and
  match shortfalls; `grant report` rolls up by purpose with the
  funding success rate. Import/validate gained grant invariants
  (tranche schedule, expense period/eligibility, spending within
  receipts plus match, closed-grant obligations). New `grant`
  command (92 top-level).

## 0.56.0 (2023-07-03)
- Insurance (schema migration 49): policies for public/employer
  liability, property, livestock, equipment, business interruption
  and cyber carry a coverage limit, per-claim deductible and a
  premium split into derived installments (1/2/4/12, last absorbs
  rounding). One active policy per kind at a time -- overlaps are
  refused, a renewal starts the day after its predecessor ends and
  names it -- and required kinds (public liability, employer
  liability, property) surface as coverage gaps in `policy due`
  alongside expiring policies, overdue premiums (with insurer-lapse
  risk past 60 days) and stale claims.
- Claims walk reported -> under-review -> approved/denied ->
  settled, with withdrawal before approval. A claim must occur
  inside its policy period, be reported within 90 days (late
  reports need a reason approved by a senior keeper or manager),
  fit the policy kind's covered loss kinds, and match a linked
  safety incident's date and kind; one incident grounds one live
  claim. Approval is arithmetic -- claimed capped by the unused
  limit minus the deductible -- by a senior keeper or manager
  other than the handler, and a claim the arithmetic zeroes must
  be denied instead. Settlement payments accumulate to the
  approved amount. `policy report` rolls up cover, premium,
  claims and loss ratio by kind. Import/validate gained insurance
  invariants (overlap, premium schedule, claim period/coverage,
  approval arithmetic, incident link). New `policy` and `claim`
  commands (91 top-level).

## 0.55.0 (2023-06-24)
- CLI package split: the single 13,405-line `cli.py` (with a
  ~9,000-line dispatch if-chain, the top finding of the
  quality review API grade) is now the `reefly.cli` package --
  26 area modules (`cli/animals.py`, `cli/visitors.py`, ...) that
  each register and handle their own commands, a thin
  `cli/__init__.py` that assembles the parser and routes dispatch,
  and `cli/_common.py` for the shared rendering helpers. The
  largest area module is under 1,000 lines. Command surface,
  --help order, exit codes and JSON output are unchanged; a
  regression guard in `tests/test_core.py` fails if an area module
  regrows past 1,000 lines or the 89-command surface changes.

## 0.54.0 (2023-06-14)
- Shared active-keeper check: the `_require_active_keeper` helper
  that 16 domain modules each carried verbatim now lives once as
  `keepers.require_active_keeper`, with all 76 call sites updated
  and the error code and message unchanged. A regression guard in
  `tests/test_core.py` (mirroring the 0.34.0 date-helper guard)
  fails if a module redefines it locally. This answers a verified
  finding from the quality review round; the same report's
  claim that build caches are committed was checked and is wrong
  (no cache files are tracked; `.gitignore` covers them).

## 0.53.0 (2023-06-04)
- Media and filming permits (schema migration 48): requests record
  outlet, kind (news, documentary, commercial, social, educational,
  photography), purpose, shoot date/time, crew size, optional
  exhibit/tank link and flash/night-work/animal-interaction/drone
  flags, and walk requested -> under-review -> approved/declined ->
  scheduled -> completed with cancellation. The location fee is
  derived from a rate card (base by kind, 2000 cents per crew over
  five, 10000 drone surcharge, half as much again after hours);
  news, educational and documentary fees may be waived by a manager
  with a reason, commercial fees may not.
- Approval needs an active keeper escort; welfare sign-off from a
  vet-tech, senior keeper or manager independent of escort and
  reviewer when flash, night work, animal interaction or a drone
  is involved; public-liability insurance covering the shoot date
  for commercial, documentary, social and photography crews; an
  open linked exhibit and active linked tank; and no overlapping
  approved crew in the same gallery. Fees settle before scheduling,
  decline refunds in full, and cancellation refunds step down
  inside 14 and 7 days. Documentary, commercial and social crews
  owe footage within 30 days of the shoot and publication is
  recorded on the permit. `media due` lists overdue reviews,
  shoots approaching unapproved, missing welfare sign-off,
  lapsing insurance, outstanding fees, overdue footage and stale
  publication; the report rolls up approval rate, charged/waived/
  paid/refunded fees, crew size and footage compliance by kind and
  status. Import/validate gained media invariants (fee derivation,
  approval gates, shoot overlap, fee settlement, footage duty,
  tank/exhibit match).

## 0.52.0 (2023-05-25)
- Venue hire (schema migration 47): spaces (gallery, theatre,
  classroom, terrace, atrium, whole-aquarium) carry standing/seated
  capacities, an hourly rate, a minimum hire length and
  setup/teardown buffers, and may link to an exhibit. Bookings walk
  enquiry -> provisional hold (14 days) -> confirmed -> completed,
  with cancellation and no-show exits; blocking bookings cannot
  overlap in a space once buffers count, and expired holds free the
  space and refund anything paid.
- Fees bill the longer of the booked span and the space minimum,
  rounded up to the half hour; charity clients (charity number
  required) get 25% off the hire fee and members 10%, add-ons are
  never discounted, and the deposit is a quarter of the total.
  Add-ons (catering, animal encounter, tour, AV, cleaning,
  security) are per-head or flat, encounters cap at 20 guests, and
  encounter/tour add-ons need an active keeper escort who is not
  the duty manager. Confirmation needs the deposit paid, the
  linked exhibit open and, for after-hours events in spaces that
  allow them, a senior-keeper/manager duty manager. Completion
  needs the balance settled and actual guests within capacity.
  Cancellation charges step up inside 60/30/14 days (nothing, half
  the deposit, the deposit, deposit plus half the balance); a
  no-show is charged the full total. `hire due` lists expiring and
  expired holds, soon-unconfirmed events, overdue balances, missing
  duty managers and passed-open events; the report rolls up booked
  and collected money, refunds, charges, discounts and add-ons by
  status, client kind and space. Import/validate gained hire
  invariants (arithmetic, capacity, overlap, confirmed deposit,
  after-hours manager, add-on guests/escort, refund within paid).

## 0.51.0 (2023-05-16)
- Visitor feedback and service recovery (schema migration 46): cases
  record channel, category, optional exhibit/event link, visit date,
  rating and contact, and walk new -> triaged -> in-progress ->
  resolved -> closed with a full event history. Priority is derived
  from category and rating (safety/accessibility urgent, ratings 1-2
  high, 3 normal, 4-5 low) and sets the SLA due date (1/3/7/14 days);
  the same exhibit and category reported twice or more in 30 days
  escalates the new case a level.
- Assignment and responses need active keepers; resolution needs a
  response and a resolution note, and a safety case cannot close
  without a linked safety incident or a recorded reference.
  Compensation (refund/voucher) is capped at 20000 cents, and above
  5000 cents needs a senior approver who is not the assignee.
  Resolved/closed cases reopen within 30 days, resetting the SLA.
  `feedback due` lists SLA breaches, unassigned urgent cases, stale
  in-progress work, unlinked safety cases and resolved-but-unclosed
  cases; the report rolls up mean rating by category, exhibit and
  channel, SLA compliance, resolution time, reopen rate and
  compensation. Import/validate gained feedback invariants (priority
  floor, SLA date, resolution response, compensation approval,
  safety closure link, response window, event/exhibit match).

## 0.50.0 (2023-05-06)
- Education programmes (schema migration 45): programmes for school,
  family, adult and accessibility-group audiences carry an age range,
  capacity, duration, per-participant fee, supervision ratio and
  learning outcomes. Sessions run in an open exhibit, optionally
  tank-side (quarantine/maintenance tanks and unresolved outbreaks
  refuse, at scheduling and check-in), led by an active educator-role
  keeper who cannot overlap sessions, with a safeguarding lead who is
  a different person.
- Group bookings fit the age range, keep the adult:child ratio
  (never children without an adult), fill to capacity then waitlist
  with in-order promotion, and freeze their fee (waitlisted groups
  owe nothing until promoted). Check-in needs an educator, a
  safeguarding lead when minors are booked, and the ratio met;
  completion needs attendance per checked-in booking (never over
  booked), turns unchecked groups into no-shows, and only then takes
  feedback scores. Retiring a programme cancels its future sessions
  and bookings. `education due` lists unfilled, unstaffed and
  waitlisted upcoming sessions and overdue open sessions; the report
  rolls up attendance, fill, fees, no-shows and mean feedback by
  programme and audience. Import/validate gained education invariants
  (capacity, fee arithmetic, educator overlap, venue, booking fit,
  feedback state, attendance totals).

## 0.49.0 (2023-04-26)
- Habitat/aquascape management (schema migration 44): features
  (rockwork, substrate bed, planting, macroalgae bed, hide/refuge,
  branching and coral structure) are planned per tank with material,
  footprint, coverage and an inspection interval, then installed,
  quarantined and removed. A kind must fit the tank's salinity class
  (planting fresh/brackish, macroalgae brackish/marine, coral marine
  only), installed coverage may not exceed the tank footprint, and
  installation refuses quarantine/maintenance tanks and exhibits that
  are not open.
- Inspections score cover, algae, stability and condition; failing
  scores flag the feature, derive a required action and pull the next
  inspection to within a week, while a clean inspection clears the
  flag and reschedules by interval. Disturbance work (prune,
  gravel-vacuum, rescape, repair, remove -- prune and vacuum only for
  the kinds they fit) needs an active keeper and is blocked at
  scheduling and completion by quarantined residents, active
  breeding/spawning or active chemical treatment; removal waits for
  open work. `habitat due` lists overdue inspections, flagged and
  algae-heavy features, stale plans and overdue work; the report rolls
  up coverage by tank and kind, inspection compliance and mean scores.
  Import/validate gained habitat invariants (salinity fit, coverage
  cap, inspection and work windows).

## 0.48.0 (2023-04-16)
- Enrichment programme (schema migration 43): the rotation layer
  over the welfare module's items and sessions. Items are approved
  per species by an active keeper, with conditions, and approval
  can be suspended with a reason; a slot may only be scheduled
  when the item is approved for a species actually resident in the
  plan's tank. A rotation plan per tank declares a variety window
  (the same item may not repeat inside it), a minimum distinct
  kinds target and a minimum mean engagement, both measured over
  the trailing window once the plan is a window old.
- Completing a slot writes the scored welfare session (engagement
  and outcome must agree; aggression cannot score above 2), links
  it, and sends the item to needs-cleaning -- unschedulable until
  cleaned. Damage flags in-repair with a reason, a completed
  repair returns to needs-cleaning rather than straight into a
  tank, and quarantine/release pass through cleaning too, every
  transition in a care history. Pausing or retiring a plan cancels
  its future slots. `enrichment due` lists overdue slots,
  unscheduled plans, variety/engagement below target and stale
  cleaning/repair; the report rolls up completion, engagement by
  kind and items awaiting care. Import/validate gained enrichment
  invariants (slot/session link, variety window, resident-species
  approval, plan window).

## 0.47.0 (2023-04-07)
- Dive operations (schema migration 42): team dive plans deepen the
  single-diver sessions in `keepers.py` into a safety case. A plan
  names a tank, purpose, date, start, planned bottom time and max
  depth; the team needs at least a diver and a buddy in the water,
  exactly one surface supervisor who does not dive (one person, one
  role), and optional standby. In-water roles need a dive
  certificate live on the planned date, the supervisor rescue level
  or better with first aid in date, and depth/bottom time may not
  exceed the weakest in-water certificate (open-water 18 m/45 min,
  advanced and rescue 30 m/60 min, divemaster 40 m/90 min). A keeper
  cannot be on two overlapping plans the same day.
- No diving in a quarantine tank, a tank with an unresolved
  biosecurity outbreak, or a tank under active chemical treatment;
  maintenance tanks accept only repair and inspection dives. The
  gates re-run at approval and entry. Approval also needs the full
  eight-item pre-dive checklist signed by team members, a cylinder
  (visual/hydro inspections in date, at least 180 bar) for every
  in-water diver, and an approver who is not the supervisor. Entry
  is only on the planned date; completion needs end pressures, a
  finish below the 50 bar reserve needs a linked safety incident,
  and aborting needs a reason. `diveplan due` lists unapproved,
  missed and still-in-water plans and cylinder inspections; the
  report rolls up completion, dive minutes and gas use.
  Import/validate gained dive invariants (team shape,
  certification, checklist, cylinder pressure, approver).

## 0.46.0 (2023-03-28)
- Veterinary laboratory diagnostics (schema migration 41): analytes
  declare their sample kind and turnaround target, reference ranges
  are per analyte and species (optionally per life stage) with
  critical limits outside the normal band, and orders against a
  specimen carry a kind (diagnostic/screening/necropsy -- necropsy
  only for deceased specimens, deceased only for necropsy) and a
  priority that sets the due date (stat same day, urgent two days,
  routine a week).
- Samples walk a chain of custody -- collected, received, in
  analysis, reported or rejected -- with a custody event naming the
  keeper at each hand-off. Results flag low/normal/high/critical
  against the species range (life-stage range wins; no published
  range flags `no-range`), a critical result must be acknowledged
  by a keeper other than its reporter, and a rejected sample needs
  a reason and can be recollected exactly once, linked to the
  original. Orders complete themselves when every sample is
  terminal and at least one reported; cancelling refuses once a
  sample is in analysis or reported. `lab due` lists unacknowledged
  criticals, overdue and sample-less orders, stale custody, overdue
  analysis, recollections owed and missing reference ranges; the
  report rolls up turnaround, rejection and acknowledgement rates.
  Import/validate gained lab invariants (custody order, result
  state, critical acknowledgement, recollection links, order
  completion).

## 0.45.0 (2023-03-18)
- Verified quality fixes from the last API grade report. A forced
  import that wipes a non-empty file database now takes a verified
  pre-import backup (with manifest sidecar) beside the live database
  before the wipe transaction and reports its path as
  `pre_import_backup`; in-memory and empty targets report `None`,
  and dry runs still touch nothing. `validate` and import invariant
  checks are exhaustive -- the per-check twenty-row cap that made a
  badly broken database under-report is gone.
- The dev toolchain has one source of truth again: the duplicated
  `requirements-dev.txt` is replaced by `requirements-dev.lock`,
  generated by pip-compile from the `dev` extra in `pyproject.toml`
  so transitive dependencies are pinned too, and CI installs the
  lockfile before installing the package with `--no-deps`.

## 0.44.0 (2023-03-09)
- Waste and recycling (schema migration 40): streams with categories
  and contamination limits (recycling/compost/food/e-waste/scrap
  metal diverted from landfill; general/hazardous/clinical not),
  contractors with licence references, expiry dates and a hazardous
  flag, and bins with capacity and collection intervals. A stream
  cannot retire with bins deployed; a suspended contractor collects
  nothing; collections are chronological per bin.
- A collection is weighed and inspected: contamination over the
  stream limit cannot be accepted -- the load is rejected with a
  reason -- weight over bin capacity needs an overfill reason, and
  hazardous/clinical loads need a manifest reference and a
  hazardous-licensed contractor whose licence is in date on the day.
  Monthly diversion goals are compared with diversion derived from
  accepted weights only. `waste due` lists overdue bins, streams
  with no bin and licences expired or expiring; the report rolls up
  accepted/diverted/landfill weights, rejected loads, weighted
  contamination, cost per tonne and the current month against its
  goal. Import/validate gained waste invariants (contamination
  outcome, manifest and licence, overfill reason, bin windows).

## 0.43.0 (2023-02-27)
- Pest management (schema migration 39): integrated pest management
  as profiles, sensitivity-zoned areas, deployed monitors, sightings
  and treatments. Monitors (snap/live traps, glue boards, bait
  stations, pheromone/light traps) are inspected chronologically by
  active keepers and the result must agree with the catch count -- a
  catch names the pest, clear/activity/damaged/missing caught
  nothing, and a damaged or missing monitor stays due until seen
  whole or removed. Zones cannot close with monitors deployed or
  sightings open; profiles cannot retire with open sightings.
- Sightings carry severity response windows (critical same-day,
  high two days, medium a week, low a fortnight) and closing a high
  or critical sighting needs a keeper other than the reporter.
  Treatments respect the animals: spraying/fumigating an animal or
  food area needs the area closed and its exhibit not open, must
  name an active toxic/environmental/general chemical from the
  hazmat register, baiting needs a bait station in the zone, and
  proofing/sanitation/trapping may not claim a chemical. A treatment
  linked to a sighting marks it actioned. `pest due` lists overdue
  checks, damaged monitors, ageing sightings and unmonitored zones;
  the report rolls up catches, catch rate and treatments.
  Import/validate gained pest invariants (catch arithmetic, sighting
  closure, treatment chemicals, monitor inspection windows).

## 0.42.0 (2023-02-17)
- Chemicals (schema migration 38): hazardous inventory as containers
  in storage areas. Chemicals carry hazard class, signal word (a
  corrosive/toxic may not claim 'none'), PPE, SDS reference with a
  review interval, maximum storage temperature and reorder level;
  areas declare ventilation, bunding and maximum temperature.
  Receiving or transferring a container checks segregation against
  what already lives in the area (acids away from alkalis, oxidisers
  and flammables; oxidisers away from flammables), facility rules
  (flammables/toxics ventilated, corrosives/toxics/oxidisers bunded)
  and temperature limits, re-checked inside the write transaction.
- Dispensing is attributed and may name the tank or equipment;
  expired or quarantined stock refuses, returns cannot exceed the
  received quantity, and disposal needs a method with drain disposal
  restricted to general-class chemicals. A spill decrements the
  container, quarantines the remainder until a keeper clears it, and
  raises a linked chemical-spill safety incident with severity from
  hazard class and quantity. Physical counts reconcile with a
  variance reason required over ten percent. `chemical due` lists
  overdue SDS reviews, below-reorder chemicals, expiring/expired and
  quarantined containers; the report rolls up on-hand by hazard
  class and movements by kind. Import/validate gained chemical
  invariants (segregation, expired dispensing, container quantities,
  drain disposal).

## 0.41.0 (2023-02-07)
- Signage (schema migration 37): interpretive panels move draft ->
  in-review -> approved -> installed. Approval needs a language
  edition, an approver who is not the author, and printed claims
  (conservation status, diet, adult size within 20%) that agree with
  the linked species profile -- the accuracy check is mechanical, and
  claims are editable only before printing. Wayfinding/safety signs
  need a placement; a tank placement derives its exhibit and a
  mismatched exhibit is refused.
- Installed signs review on an interval; an inaccurate review opens
  a high-severity wrong-info issue and pulls the next review in to
  thirty days (needs-update caps at ninety), and a review cannot
  call a sign accurate while its claims disagree with the profile.
  Condition issues (damaged, missing, faded, QR-broken, wrong-info,
  obstructed) move damaged/missing signs to that state until the
  issue resolves; QR checks open one deduplicated issue and mark
  the sign broken until fixed. `sign due` lists overdue reviews,
  stale/broken QR codes and claim drift; the report derives species
  and tank panel coverage from the resident collection, language
  editions, open issues and replacement-cost exposure.
  Import/validate gained signage invariants (language editions on
  approved signs, condition state backed by an open issue, one open
  QR issue per sign, sign/tank exhibit agreement).

## 0.40.0 (2023-01-29)
- Acoustics (schema migration 36): species carry noise profiles
  (sensitivity class with RMS/peak caps per class, dB re 1 uPa), and
  a tank's noise budget is derived as the minimum across its
  resident species, naming the limiting species and any unprofiled
  residents; tanks with no profiled residents use a documented
  default budget. Hydrophone/accelerometer/air-microphone sensors
  sit in tanks on check and calibration intervals; readings are
  attributed, chronological per sensor, snapshot the budget they
  were judged against, and may name the life-support equipment
  responsible (which must actually serve that tank).
- A non-compliant reading opens or extends one exceedance per
  sensor, tracking worst levels; 10 dB over the RMS budget or 15 dB
  over peak is critical. Mitigation actions are owned, dated and
  costed; a critical exceedance needs a completed mitigation, and
  every exceedance needs a later compliant reading proving the tank
  got quieter before it can resolve. Decommissioning a sensor with
  an unresolved exceedance is refused. `acoustic due` lists overdue
  checks/calibrations and occupied tanks with no active sensor; the
  report rolls up compliant percent, exceedance sources and
  mitigation cost per tank. Import/validate gained acoustic
  invariants (compliance flags, one open exceedance per sensor,
  sensitivity caps, exceedance/sensor tank agreement).

## 0.39.0 (2023-01-19)
- Cold chain monitoring (schema migration 35): storage units
  (freezer, fridge, cold room, ultra-low) with plausible-band rails
  per kind, a check interval and a calibration due date; stored
  items link feed and medication stock (or labelled other stock)
  into a unit, inheriting expiry from the stock record and refusing
  quantities the pool does not hold.
- Temperature readings are attributed and chronological. An
  out-of-band reading opens an excursion or extends the open one,
  tracking worst deviation; over two degrees out of band is
  critical and quarantines every stored item in the unit.
  Quarantine bites where stock is used: while any stored quantity
  of a feed or medication sits quarantined, feeding plans and
  treatment doses refuse that pool. A quarantined item is released
  or discarded by a named keeper with a reason; discarding deducts
  the quantity from the stock pool atomically.
- Excursions acknowledge separately from resolving, and resolve
  only with a corrective action plus an in-range reading proving
  recovery; resolving never releases quarantined stock by itself.
  Decommissioning refuses a unit holding stock or an unresolved
  excursion. `coldchain due` lists overdue checks and
  calibrations; the report rolls up in-range percent, excursions,
  quarantined and expired stock per unit. Import/validate gained
  cold-chain invariants (reading range flags, quarantine severity,
  one open excursion per unit, decommissioned units empty).

## 0.38.0 (2023-01-09)
- Coral propagation (schema migration 34): resident specimens enrol
  as mother colonies with a growth form, a per-cutting frag cap and
  a recovery period. Cutting is refused for a retired, non-resident,
  stressed or diseased colony, before its recovery date, over the
  frag cap, into a grow-out tank the species cannot live in, or
  beyond the tank's rack capacity (one live frag per 50 litres).
- Each cutting creates a batch of individually labelled frags with
  a healing period; health observations record size, polyp
  extension, tissue loss and algae cover chronologically, heavy
  tissue loss marks a frag diseased whatever was claimed, and
  growth rate in mm/month is derived from the observation history.
- Readiness is earned (healed, at ready size, latest health
  thriving/stable, tissue loss under 10%, polyp extension at least
  3) and a diseased ready frag drops back to growing. Only ready
  frags are sold (integer-cent price, named buyer) or transferred;
  deaths and discards need a reason, and a batch closes itself when
  its last frag is dispositioned. Reports roll up survival, yield
  and revenue per colony and species, colonies cuttable/recovering,
  mean growth and observations due. Import/validate gained frag
  invariants (readiness timing, batch closure, cutting cap,
  observation order).

## 0.37.0 (2022-12-31)
- Animal census and reconciliation (schema migration 33). A census
  session snapshots a tank's live specimen records with expected
  quantities frozen; keepers record attributed count attempts
  (visual, photo, video, net, dive -- recounts kept, latest decides)
  and animals found that the register does not know become
  expected-zero lines. One live session per tank; decommissioned
  tanks and inactive counters are refused.
- Variances are investigated after submission, never edited away:
  the resolver may not be the counter, mortality / escape / theft /
  unrecorded-birth resolutions adjust the specimen record in the
  same transaction (including mortality records and registering
  found animals through the usual placement checks), and an
  accepted variance is only allowed inside the session tolerance
  and never for a threatened species. A line whose record moved
  after the snapshot is stale and refuses adjustment. Sign-off
  needs a verifier who is not the counter and every line matched
  or resolved; a session with applied adjustments cannot be
  cancelled or reopened.
- `census due` lists tanks whose last reconciled census is older
  than the interval (30 days for quarantine tanks) or that were
  never counted, with threatened-animal counts; `census report`
  rolls up accuracy, resolutions, adjustments and per-counter
  accuracy. Import/validate gained census invariants (sign-off
  completeness, separation of duties, count-attempt consistency,
  one live session per tank).

## 0.36.0 (2022-12-21)
- Import now re-runs the domain validators instead of inserting
  rows raw (a verified finding from the last API grade report).
  Every imported cell is checked against its column's declared
  type -- SQLite affinity no longer silently coerces `"5"` into an
  integer column or `12.5` into a cents column -- and codes,
  dates, timestamps, times and emails get the same validation
  their create paths apply.
- After inserting, still inside the import transaction, the
  cross-entity invariants the domain modules maintain are
  re-checked: specimen tank fit and tank bioload capacity, event
  and entry-slot capacity, event/ticket/retail/group money
  arithmetic, seawater allocated-plus-remaining volume, volunteer
  hours and keeper/volunteer shift overlaps, sponsorship
  exclusivity, quarantine observation timing, member guest-pass
  allowance, cohort counts, and training reward/daily-cap/plan-step
  consistency. A crafted export landing a state the domain rules
  would have refused rolls back whole with
  `import_domain_invalid` and the violations listed. Rules that
  are only true at placement time (incompatibilities discovered
  after co-residence, group size after a death, a tank in
  maintenance with residents) are deliberately not re-checked, so
  a real database always round-trips.
- `reefly import --dry-run` validates a file (values, foreign
  keys, domain invariants) against a scratch database without
  touching the real one and without needing an actor, and
  `reefly validate` runs the same invariant checks read-only on a
  live database.
- No schema change; schema stays at migration 32.

## 0.35.0 (2022-12-11)
- Animal training program: a behaviour catalogue (husbandry,
  medical, enrichment, show, safety, research; optionally
  species-specific, with cue and difficulty) and per-specimen
  training plans made of ordered steps. A plan is refused for a
  retired behaviour, the wrong species, a non-resident specimen, a
  trainer who is not an active keeper in a training role, or when
  the specimen already has a live plan for that behaviour.
- Sessions record trials, successes, outcome (completed, aborted,
  refused), trainer and timing, under welfare rails: at most three
  sessions and ninety minutes per specimen per day across all its
  plans, and neither trainer nor specimen can be double-booked.
  Food rewards draw down the shared feed stock, may not be expired
  on the session date, and are only given for completed sessions.
- Progression is earned: the last N completed sessions on the
  current step must all meet the plan criterion (default 80% over
  three sessions) before the step passes, and passing the final
  step masters the plan. Three consecutive completed sessions
  under 50% flag the plan for review; a named review continues,
  regresses one step, or pauses it, with a reason. Plans pause,
  resume, end with a reason, and change trainer; due lists and a
  report roll up success rate, reward grams by feed, trainer
  consistency, overdue and review-flagged plans.
- Schema migration 32 (training_behaviors, training_plans,
  training_steps, training_sessions).

## 0.34.0 (2022-12-01)
- Verified quality fixes from the last API grade report, behaviour
  unchanged: the date helpers that were copy-pasted into 17 domain
  modules (`_date_or_today`, plus `_add_days`, `_days_between` and
  `_require_not_before` where present) now live once in
  `reefly.values` as `date_or_today`, `add_days`, `days_between`
  and `require_not_before`, and every module imports them. A
  regression test fails if any module redefines them locally, and
  another pins the earlier removal of `assert ... is not None`
  control flow (replaced by `store.require_row`, so nothing
  depends on asserts surviving `python -O`).
- `.github/dependabot.yml` now watches both the pip ecosystem
  (the exact-pinned dev toolchain; Reefly has no runtime
  dependencies) and GitHub Actions, weekly and grouped, so the
  pinned tools cannot silently age. `.env.example` already
  documents `REEFLY_DB` / `REEFLY_ACTOR` and is now covered by a
  test so it cannot disappear unnoticed.
- No schema change; schema stays at migration 31.

## 0.33.0 (2022-11-22)
- Artificial seawater and source-water batches: sources are
  registered by origin (municipal, RO/DI, well, sea intake,
  rainwater, delivered) with native salinity, implausible readings
  refused, and batches (artificial seawater, natural seawater,
  brackish, RO water, freshwater) mix in a named storage vessel --
  one live batch per vessel, volume capped by the vessel, target
  salinity inside the kind's plausible band, shelf life by kind.
  Artificial and brackish mixes draw their salt deficit from the
  shared salt stock and refuse when it cannot cover them.
- Release is earned from QC: salinity within 0.5 ppt of target, pH
  in the kind's band, ammonia/nitrite/nitrate/dissolved oxygen in
  husbandry bands, alkalinity and calcium in reef bands for marine
  batches, missing measurements failing. Adjusting a batch with
  salt or water starts a new QC epoch so an earlier pass cannot
  release changed water, and the releasing pass must be within two
  days. Quarantined batches can be re-proven and released.
- Allocation delivers released, unexpired batches with volume
  accounting on both sides, batch kind matched to the tank's
  salinity class (RO water top-off excepted), and the predicted
  salinity from the tank's latest test may not swing more than
  2 ppt. Batches expire and are swept with write-offs; recalling a
  batch flags every allocation until each tank's flag is
  acknowledged with the action taken. The seawater report rolls up
  available litres by kind, expiring and unswept batches, QC pass
  rate, salt used and stock, allocations by tank and outstanding
  recall flags.
- Schema migration 31 (water_sources, seawater_storage,
  seawater_batches, batch_qc_tests, batch_adjustments,
  batch_allocations).

## 0.32.0 (2022-11-12)
- Volunteer program: volunteers start as applicants and become
  active only when the core checks (induction, safeguarding,
  background check) and every check their role requires are passed
  and unexpired -- divers need a dive certificate and first aid,
  animal-care volunteers animal-handling training, retail
  volunteers food hygiene, gardeners manual handling. Checks are
  dated records with expiry (induction never expires); the latest
  passed record governs, and a failed safeguarding or background
  check suspends an active volunteer immediately. Inactive and
  suspended volunteers cannot be rostered, and reinstatement needs
  a reason.
- Shifts are rostered to an exhibit and/or an event under a named
  active keeper. Rostering re-checks eligibility on the shift date
  (a check expiring before the shift blocks it), and refuses
  clashes, weeks over the volunteer's hour cap, cancelled or
  wrong-day events, shifts that do not overlap their event, and
  supervisors already watching eight volunteers at once.
- Shift needs state how many volunteers of a role a day wants;
  rostering against a need must match it and cannot overfill it,
  cancelling a need releases its rostered shifts, and unfilled
  needs surface in the report. Hours are logged by completing a
  shift (never more than its length) and accumulate towards
  recognition milestones (50/100/250/500/1000/2000 hours) that must
  be earned before they can be awarded. The volunteer report rolls
  up active and eligible volunteers, hours by role and exhibit,
  no-show rate, expiring checks, unfilled slots and pending
  recognitions.
- Schema migration 30 (volunteers, volunteer_checks,
  volunteer_shift_needs, volunteer_shifts,
  volunteer_recognitions).

## 0.31.0 (2022-11-02)
- Habitat renovation and decant projects: a tank refurbishment runs
  planned -> decanting -> works -> recommissioning -> restocking ->
  complete (or cancelled), one live project per tank, with the tank
  itself held in maintenance during the works. Work phases are
  ordered, may depend on an earlier phase, carry an owner and a
  budget slice, belong to a project stage, and surface overdue.
- The decant plan must cover every resident specimen or group before
  decanting starts. Planning and moving reuse the placement rules
  (species/tank fit, incompatibility, bioload, minimum group size)
  and biosecurity transfer restrictions, and planning accounts
  cumulatively for animals already promised to the same holding tank
  so two plans cannot jointly overfill it. Works cannot start while
  any animal remains in the tank.
- Money is integer cents: commitments may not exceed the budget,
  spending against a commitment may not exceed it, and spending past
  the whole budget needs a named override reason.
- Recommissioning is earned from water chemistry: the latest test
  since recommissioning began must be fresh, inside generic
  husbandry bands (ammonia, nitrite, nitrate, dissolved oxygen) and
  inside the temperature/pH/salinity ranges of every species waiting
  to return, with no critical alert open. Restocking requires a
  passing check no more than a week old. Completion refuses open
  phases and unreturned animals unless a waiver reason is recorded.
  The renovation report rolls up live projects, budget against
  committed and spent, animals in holding and overdue phases.
- Replaced 26 `assert row is not None` control-flow checks with a
  typed `require_row` helper in `store.py`, so a missing
  just-written row raises a `StoreError` instead of vanishing under
  `python -O`.
- Schema migration 29 (renovation_projects, renovation_phases,
  decant_moves, renovation_costs, recommissioning_checks).

## 0.30.0 (2022-10-23)
- Life-support emergencies: playbooks are the rehearsed response to
  one trigger (power loss, pump/filter/chiller/heater failure, leak,
  oxygen drop, temperature excursion, chemical spill), scoped
  site-wide, to an exhibit or to a tank, with a severity, a response
  target in minutes and a review cadence that flags overdue reviews.
  Matching picks the most specific active playbook for a trigger and
  tank. Steps are ordered, owned by a role (keeper, life-support,
  vet, duty-manager, electrician, plumber, security), due a number
  of minutes after declaration, and marked critical when skipping
  them endangers animals.
- Declaring an emergency snapshots the animals at risk in the tank,
  marks the failed equipment down in the same transaction, and can
  link the safety incident carrying the paperwork. One live
  emergency per tank and trigger -- a second declaration is the same
  emergency, escalate it instead (escalation raises level and
  severity, with a reason, to level 3).
- Response is earned: critical steps complete in order and cannot be
  skipped, non-critical skips need a reason, overdue open steps
  surface with minutes late, and stabilising requires every
  critical step done and is timed against the playbook target.
  Recovery is refused while critical water alerts are open on the
  tank unless a named override says why, and can restore the failed
  equipment to running.
- Closure needs a specimen-by-specimen impact assessment for the
  tank's residents -- unaffected, stressed, injured, moved (a real
  transfer with placement checks) or deceased (a mortality record)
  -- plus a post-incident review summary. Review actions carry a
  keeper or named owner and a due date and surface overdue until
  done. The emergency report rolls up live and escalated events,
  animals at risk, overdue steps and actions, playbooks due for
  review, impact outcomes, mean stabilise time and within-target
  percentage.
- Added `.env.example` documenting `REEFLY_DB` and `REEFLY_ACTOR`.
- Schema migration 28 (emergency_playbooks, playbook_steps,
  emergency_events, emergency_step_completions, emergency_impacts,
  emergency_review_actions).

## 0.29.0 (2022-10-14)
- Timed-entry admissions: entry slots are dated windows (optionally
  for one exhibit) with their own capacity, generated singly or as a
  whole day's run in one transaction. Overlapping slots for the same
  space may not promise more places together than the space holds,
  so parallel timetables cannot double-sell the same floor. A share
  of each slot can be reserved for members; general reservations
  cannot eat into it, members may use the whole slot.
- A reservation binds a party to a slot through something real: a
  ticket sale valid on the slot date with admissions to spare, a live
  member whose household plus guest passes cover the party, a
  confirmed group booking visiting that day, a complimentary entry
  with a reason, or a walk-up party. The same ticket admissions,
  guest passes or group places cannot be promised to two slots at
  once.
- A full slot waitlists when asked instead of refusing; cancelling a
  reservation promotes the earliest waitlisted parties that fit,
  honouring the member reserve. A slot with live reservations cannot
  be cancelled.
- Check-in happens on the slot date inside an early/late window and
  is the admission: it writes the admissions row under the daily
  capacity rule, redeems ticket quantity, burns guest passes and
  checks the group booking in with its actual party size. Reserved
  parties that never arrive sweep to no-show after their slot (or
  after the late window on the day). The timed-entry report rolls
  up capacity, reserved/checked-in/no-show/waitlisted parties,
  utilisation, no-show rate, member share, per-kind breakdown, peak
  slot and full slots over a date range.
- Schema migration 27 (entry_slots, slot_reservations).

## 0.28.0 (2022-10-04)
- Animal transport: shipments move whole specimen records outbound to
  another institution (loan, transfer, exchange, research, rescue) or
  bring transferred-out animals back into a quarantine tank. A
  shipment may link to the approved deaccession that authorised the
  move; departing and returning then advance that deaccession in the
  same transaction, so paperwork and animals never disagree. The
  institution must be active and an optional transport or
  animal-collection permit must cover the journey dates.
- Packing is a checked act: animals go into reusable containers
  (bags, boxes, tanks, crates) bounded by head count and by the
  transport-water volume their adult size demands, and the packing
  water must sit inside the species' temperature, pH and salinity
  bands with ammonia at most 0.5 mg/L and dissolved oxygen at least
  5 mg/L. Containers are in-use while carrying and free themselves
  when the shipment completes or is cancelled.
- Sick animals do not travel: quarantined specimens, animals whose
  latest health check is poor or critical, animals under active
  treatment and animals in a biosecurity-restricted tank are refused
  at manifest time and re-checked at departure. One animal rides one
  live shipment at a time.
- In-transit checkpoints log location and temperature; a reading
  outside any passenger's band (or an oxygen failure) is flagged as
  an excursion, and shipments still travelling past their expected
  arrival report as overdue with days late. Arrival conditions are
  recorded per animal; a death in transit writes a mortality record.
- Returning animals acclimate before release: bag-versus-tank
  temperature and salinity readings must converge to within 0.5C and
  1.0ppt before completion places them in quarantine with an
  observation case, like any other arrival. The transport report
  rolls up live and overdue shipments, animals in transit, container
  availability, excursions, arrival conditions and transport cost.
- Schema migration 26 (transport_containers, transport_shipments,
  shipment_animals, transport_checkpoints, acclimation_steps).

## 0.27.0 (2022-09-24)
- Biosecurity: a threat register (parasites, bacteria, viruses,
  fungi, pest invertebrates, nuisance algae) with host scope,
  severity and the fishless fallow period that starves each organism
  out. An outbreak is one threat in one tank moving suspected ->
  confirmed -> contained -> eradicated, or dismissed with a reason;
  a tank cannot hold two live outbreaks of the same threat.
- Confirmation requires a positive observation, containment a
  recorded treatment, and eradication a negative-observation streak
  at least as long as the threat's fallow period since the last
  positive sighting. A fresh positive observation breaks containment
  back to confirmed and restarts the eradication clock. Treatments
  (dips, medication, UV, manual removal, water changes, fallow)
  carry withdrawal periods.
- A tank with a confirmed or contained outbreak is restricted:
  specimen transfers into or out of it are refused until eradication,
  so an outbreak stays in one tank instead of touring the building.
  Suspected outbreaks warn through check-tank without restricting.
- Fallow periods formalise the fishless cure: a tank enters fallow
  only empty of live animals, one active fallow per tank, and
  completes only once the required days have elapsed (abandoning
  needs a reason). The biosecurity report rolls up live outbreaks,
  restricted tanks, eradication candidates, active fallows, repeat
  tanks and active treatment withdrawals.
- Schema migration 25 (biosecurity_threats, outbreaks,
  outbreak_observations, outbreak_treatments, fallow_periods).

## 0.26.0 (2022-09-15)
- Live-food cultures: vessels (carboys, cones, tanks, bags, raceways)
  hold one live batch at a time and cannot leave service while
  occupied. Batches of phytoplankton, rotifers, artemia, copepods,
  infusoria or macroalgae start from an inoculum density with a
  harvest target, optionally linked to a live feed item.
- Density counts drive the batch state: reaching target marks it
  ready, dipping below returns it to growing, and a collapse of 60%
  or more from the previous count marks it crashed on the spot --
  crashed batches refuse harvests, counts and inputs until ended
  with a reason. Growth statistics derive the specific growth rate,
  doubling time and a forecast ready date from the count series.
- Harvests estimate organism yield from volume and latest density,
  never draw the batch below a reserve fraction of the vessel, may
  target a tank and may credit grams to the linked live feed item,
  closing the loop with feeding plans. Inputs (fertiliser, feed,
  water changes, top-ups) are logged per batch; litre top-ups
  restore volume up to vessel capacity.
- The demand report compares live-feed consumption of active feeding
  plans (grams per day and per week) against the last week of
  harvests and credited grams, with a coverage percentage; the
  culture report rolls up vessel occupancy, batch statuses, ready
  and crashed batches and per-batch forecasts.
- Schema migration 24 (culture_vessels, culture_batches,
  culture_counts, culture_inputs, culture_harvests).

## 0.25.0 (2022-09-05)
- Genetics and studbook: pedigree links for individually managed
  animals record sire and dam with a certainty level. Guards refuse
  group specimens, cross-species or wrong-sex parents, self-parenting
  and pedigree cycles; a confirmed parent acquired after its
  offspring is refused (historical estimates record as probable).
  Corrections naming one parent keep the other on file.
- Kinship (coancestry) is computed by the standard recursive
  definition over the recorded pedigree -- founders unrelated,
  inbreeding is the kinship of the parents, self-kinship is
  (1 + F) / 2 -- so parent-offspring and full siblings score 0.25,
  half siblings 0.125 and first cousins 0.0625, with shared
  ancestors named. Ancestor trees and descendant lists come from the
  same links.
- Population plans per species set sex targets, an offspring
  inbreeding ceiling and a minimum gene diversity. Pair assessment
  reports expected offspring inbreeding, shared ancestors and a
  verdict (recommended / caution / not-recommended / not-possible);
  recorded pairings move proposed -> approved -> active -> ended or
  rejected, an animal holds one live pairing at a time, activation
  re-checks both animals, and a pairing over the ceiling needs an
  override reason that lands in the audit log.
- The population report rolls up living individuals by sex and life
  stage, founders, pedigree completeness, mean and maximum
  inbreeding, mean kinship, gene diversity (1 - mean kinship),
  sex-ratio effective population size, lowest-mean-kinship animals
  and progress against the plan; the genetics report aggregates
  every managed species.
- Schema migration 23 (pedigree_links, population_plans,
  breeding_pairings).

## 0.24.0 (2022-08-26)
- Research and conservation: projects (conservation, husbandry,
  veterinary, ecology, education) move proposed -> ethics-review ->
  approved -> active -> suspended/completed/cancelled through an
  enforced state machine. A project involving animals cannot be
  approved or activated without a current ethics approval, and an
  approval expiring mid-project blocks further sampling until
  renewed; expiring approvals on live projects are listable.
- Ethics approvals carry reviewing body, reference, scope
  (observation / non-invasive / invasive) and expiry. Sampling
  checks the project is active, the specimen is alive and on site,
  the sample kind fits the approval scope, invasive samples name a
  supervisor, and invasive work on threatened species needs an
  approval that explicitly covers them.
- Milestones with due dates block project completion while pending
  and list when overdue; expenses draw against the project budget
  in integer cents and cannot overdraw it; outputs (publications,
  reports, datasets, presentations, theses) close the loop. The
  research report aggregates statuses, samples and outputs by kind,
  overdue milestones, expiring approvals and budget burn.
- Schema migration 22 (research_projects, research_approvals,
  research_samples, research_milestones, research_expenses,
  research_outputs).

## 0.23.0 (2022-08-16)
- Effluent and waste: discharge points (sewer, storm, sea, reuse)
  carry permit limits -- maximum daily volume plus pH, BOD, suspended
  solids, ammonia, chlorine and temperature bands. Effluent tests
  are scored against the permit and every breach becomes a tracked
  exceedance (critical at twice the limit) that must be acknowledged
  and resolved with a corrective action; a point with open
  exceedances cannot be closed, and a suspended point refuses
  discharge while monitoring tests continue.
- Discharge events record volumes by source (water change, backwash,
  cleaning, storm overflow), optionally tied to a tank and never
  larger than that tank. The compliance check totals each day
  against the daily cap -- one over-cap day is a breach even when
  the average looks fine -- and reports test pass rate.
- Solid waste batches (general, recycling, organic, hazardous,
  medical, electronic) move stored -> awaiting-collection ->
  collected -> disposed; hazardous and medical batches cannot be
  collected without a manifest reference, collection needs a named
  contractor and records cost in integer cents. The effluent report
  aggregates discharge, non-compliant points, waste by kind,
  diversion rate (recycling + organic share), waste spend and
  batches stored past the site limit.
- Schema migration 21 (discharge_points, effluent_tests,
  effluent_exceedances, discharge_events, waste_batches).

## 0.22.0 (2022-08-07)
- Air and ventilation: air zones (gallery, quarantine, life-support,
  office, retail) carry temperature, humidity, CO2 and ammonia bands
  plus an air-changes-per-hour target for the zone volume. Readings
  freeze computed dew point (Magnus) and absolute humidity onto the
  row and raise severity-scored alerts for out-of-band values.
- Condensation guard: each reading's dew point is compared with the
  coldest active tank water in the zone's exhibit -- within 2C warns,
  at or above it is critical, because that is when chilled viewing
  panels fog and steelwork corrodes.
- Air-handling units (AHU, dehumidifier, heater, chiller, fan,
  exhaust) carry rated airflow and filter intervals; filter changes
  record cost in integer cents and reset the clock. The zone audit
  compares delivered airflow of running units with the ACH target,
  lists failed units, overdue filters, stale readings and open
  alerts, and gives an ok / attention / critical verdict. The air
  report aggregates verdicts, alerts, stale and under-ventilated
  zones, condensation watch and filter spend.
- Schema migration 20 (air_zones, air_units, air_readings,
  air_alerts, air_filter_changes).

## 0.21.0 (2022-07-28)
- Utilities: electricity/water/gas meters (optionally per exhibit)
  with tariff in cents per unit, emission factor and dial digit
  count. Cumulative readings compute consumption, cost in integer
  cents and CO2e against the previous reading and freeze them onto
  the row, so tariff changes (recorded with old/new values) never
  rewrite history. Dial rollover is handled from the digit count; a
  falling dial that rollover cannot explain is rejected unless
  marked a fresh baseline after meter replacement.
- Monthly budgets per utility kind compare actual cost and units
  against budget with over-budget flags. The anomaly check compares
  the latest period's daily rate with the median of earlier periods
  (flag at 1.5x either way) -- how a slow leak or stuck heater shows
  up before the bill. Consumption reports break down by kind and
  exhibit; the monthly utilities report adds anomalies and meters
  missing a reading this month.
- Schema migration 19 (utility_meters, utility_readings,
  utility_budgets, utility_tariff_changes).

## 0.20.0 (2022-07-18)
- Animal welfare: behaviour observations on a fixed ten-behaviour
  ethogram with duration and intensity; per-specimen summaries flag
  stereotypy share at 20%+, repeated aggression, narrow behaviour
  repertoire (Shannon diversity below 1.0) and missing observations.
- Enrichment items (food puzzle, structure, toy, scent, sound,
  visual, social, habitat change) rotate on a per-item schedule with
  due listing; sessions score engagement 0-5 with outcomes, refuse
  zero-engagement "engaged" records and cross-tank specimen
  mismatches, and items with repeated low engagement surface in the
  report for retirement.
- Five-domain welfare assessments (nutrition, environment, health,
  behaviour, mental state) combine with published weights into an
  A-E grade -- any domain at 1 caps the grade at D -- and set the
  next assessment date from the grade (90 days at A down to 7 at E).
  Domains scoring 2 or below spawn tracked actions with owner and
  due date; overdue assessments (including never-assessed live
  specimens) and overdue actions are listable, and the welfare
  report aggregates grades, domain averages and stereotypy.
- Schema migration 18 (behavior_observations, enrichment_items,
  enrichment_sessions, welfare_assessments, welfare_actions).

## 0.19.0 (2022-07-09)
- Lighting: fixtures per tank (LED, metal halide, T5, fluorescent,
  plasma, natural) with wattage, PAR at surface, colour temperature
  and rated lamp life by kind. Lamp output depreciates linearly to
  70% at rated life; logged run-hours drive ok / due-soon / overdue
  lamp states, and replacement resets the clock while keeping cost
  history. Fixture status is a state machine (active / failed /
  maintenance / retired, retirement needs a reason).
- Photoperiod schedules are trapezoids (ramp, peak, moonlight) with
  one active schedule per tank, sane-band validation (1-20h
  photoperiod, ramp at most half the photoperiod, moonlight below
  peak) and optional seasonal swing around the base photoperiod.
- PAR readings per tank/fixture with depth, back-estimated to surface
  PAR by Beer-Lambert attenuation per salinity class. Species light
  needs (PAR and photoperiod bands) are checked in the tank light
  audit against depreciation-adjusted delivered PAR at depth, the
  daily light integral, and every resident species; the lighting
  report totals wattage, estimated daily energy, lamps due and tanks
  missing fixtures or schedules.
- Schema migration 17 (light_fixtures, light_schedules,
  light_readings, species_light_needs, lamp_replacements).

## 0.18.0 (2022-06-29)
- Water care: water-change schedules per tank (percent, interval,
  source salinity/temperature) with due/overdue listing; recording a
  change against a schedule advances its next due date. Change
  previews compute volume, salt kilograms and predicted nitrate/
  salinity/temperature by dilution arithmetic before any water moves.
- Recorded changes guard the animals: routine changes cap at 50%,
  salinity/temperature swings cap at 2 ppt / 2 C, emergency and
  chemistry changes need a reason, and salt is drawn from a tracked
  stock that cannot be overdrawn.
- Chemical dosing: products carry a potency (parameter rise per unit
  per 100 L), stock, reorder level and expiry. Dose calculation
  splits corrections over days at safe daily-rise caps per parameter
  (alkalinity 1 dKH, calcium 20 mg/L, magnesium 50 mg/L, pH 0.2,
  salinity 1 ppt, ...); dosing plans are rejected when their averaged
  rise exceeds the cap, reef chemistry cannot be planned on
  freshwater tanks, and expired/inactive/understocked products cannot
  be dosed. Doses record expected rise, predicted value and measured
  value so prediction error is visible.
- Watercare report: changes and litres in a window by kind and per
  tank (turnover percent), salt used and stock level, dosing totals
  by product, mean prediction error, overdue schedules/plans and
  low-stock products.
- Schema migration 16 (water_change_schedules, water_changes,
  dosing_products, dosing_plans, dosing_events, salt_stock).

## 0.17.0 (2022-06-19)
- Safety incidents: twelve kinds (animal escape/injury, staff/visitor
  injury, water leak, equipment failure, power outage, chemical
  spill, security, weather, near-miss, other) across four severities,
  moving reported -> contained -> investigating -> resolved -> closed
  with an event log. Containment and resolution require written
  records; high/critical incidents must be contained before resolving;
  closing requires a root cause, no open corrective actions and, for
  reportable incidents, a recorded regulatory report. Reportability is
  derived: escapes, chemical spills and high/critical people injuries
  always need the regulator told.
- Containment/resolution targets per severity (critical same-day/7d,
  high 1d/14d, medium 3d/30d, low 7d/60d) with an overdue report
  covering containment, resolution, corrective actions, follow-ups and
  outstanding regulatory reports. Corrective actions have a named or
  keeper owner, due date and completion note.
- Safety drills on per-kind cadences (animal-escape/power-loss 90d,
  fire/evacuation/chemical-spill 180d, first-aid/flood 365d); failed
  drills retry in 30 days, conditional in 60, both requiring findings;
  compliance report flags kinds never run or past due.
- Hazard register with 5x5 likelihood/severity scoring and risk bands;
  extreme hazards need documented controls and a review within 30
  days, reviews record residual risk, and an extreme residual risk
  cannot be closed.
- Safety report: incidents by kind/severity in a window, near-miss
  share, mean days to contain/resolve, estimated cost, animals/people
  affected, overdue counts, drill compliance and hazard bands.
- Schema migration 15 (incidents, incident_events, incident_actions,
  safety_drills, hazards).

## 0.16.0 (2022-06-09)
- Collection management: partner institutions (aquarium/zoo/research/
  breeder/rescue/supplier) with accreditation expiry and
  active/suspended/blocked status; blocked or suspended institutions
  can neither send nor receive animals, and an expired accreditation
  cannot send threatened species.
- Acquisitions as a reviewed workflow: propose -> approve/reject ->
  order -> ship -> receive -> complete, with an event log. Four-eyes
  approval (someone other than the proposer) for threatened species
  or totals of $1,000+. Destination capacity is checked against
  projected bioload -- residents plus approved/ordered/in-transit
  acquisitions -- so headroom cannot be promised twice. Receiving
  creates the specimen and opens its quarantine case atomically;
  completion waits until quarantine releases it. Loan-ins carry a
  return date; overdue expected arrivals are listable.
- Deaccessions (loan-out/transfer-out/release/return): propose ->
  approve -> schedule -> depart, four-eyes for threatened species,
  open claims cannot exceed the group, departing splits a group and
  refuses to strand the remainder below the species minimum group
  size, and animals in quarantine or under active treatment cannot
  leave. Loan returns re-enter through quarantine, splitting the
  record when only part of the group was away.
- Reports: overdue loans in both directions with days overdue, and a
  collection report (pipeline by status, committed spend, arrivals/
  departures and spend in a window, residents, species held,
  threatened share, late arrivals).
- Schema migration 14 (institutions, acquisitions, acquisition_events,
  deaccessions, deaccession_events).

## 0.15.0 (2022-05-31)
- Operations digest: `digest today` / `digest --date` is one
  cross-domain snapshot for a date, built from each domain's own
  due/open queries: open water alerts by severity and water tests due,
  feeding due/overdue, health checks and treatment doses due,
  quarantine releases due, equipment maintenance due and equipment
  down (critical flagged), keeper tasks overdue and due today, dives
  planned, events today, admissions/tickets/memberships and revenue
  for the day, retail sales with low-stock and expiring counts,
  compliance (permits expiring or not live, overdue and open critical
  findings), and breeding (overdue hatches, low-survival cohorts).
  Each section carries a count and top items (`--top`).
- Overall status with documented rules: `critical` for an open
  critical water alert, critical equipment down, an open critical
  finding or a non-live permit; `attention` for anything else due or
  overdue; otherwise `ok`, with the reasons listed.
- `digest week --days N` rolls up the window: revenue by kind
  (tickets, memberships, events, retail, donations, deposits,
  refunds) and net from the payments ledger, water alerts
  opened/resolved and tests taken, tasks completed and overdue at the
  end, visitors admitted, tickets/memberships sold, events held,
  retail units and margin, donations, new specimens and deaths,
  quarantine intakes/releases, and findings opened/corrected.
- Text and `--json` rendering. No schema change.

## 0.14.0 (2022-05-21)
- Backup: consistent SQLite backup via the online backup API to a
  `0600` file (overwrite refused without `--force`), with a JSON
  manifest sidecar recording schema version, per-table row counts,
  size, sha256, actor and creation time, plus an audit row in the
  source database.
- `backup verify` opens read-only and checks integrity, schema version
  (newer-than-supported is a stable `schema_too_new` failure), foreign
  keys and the manifest hash; failures exit 1. `backup restore`
  verifies first and only writes into a new/empty target unless
  `--force`, restoring with `0600` permissions.
- Export: deterministic JSON (format version, schema version,
  exported-at, per-table counts, rows in key order, tables in
  foreign-key-safe order) for all tables or one `--table`, to a `0600`
  file or stdout. Import validates format/schema version, table and
  column names, scalar values and declared counts; it refuses a
  non-empty database unless `--force` wipes and replaces in one
  transaction, inserts in foreign-key order, verifies counts and
  foreign keys, and writes an audit row. Round-trip tested.
- Audit trail: `audit list` filters by actor, action, entity, code and
  since/until window (newest first), `audit show` fetches one entry,
  and `audit summary` counts entries by actor, action and entity. The
  legacy flat `audit --entity/--code` form still works.
- No schema change.

## 0.13.0 (2022-05-11)
- Retail and cafe: products (SKU, retail/cafe category, price and unit
  cost in cents, stock, reorder level, optional expiry/perishable flag,
  active flag) with price updates, reasoned restocks (optionally setting
  a new expiry), shrinkage/waste/correction adjustments that cannot take
  stock negative, and deactivation that blocks selling.
- Multi-line sales snapshot unit price/cost per line, refuse inactive,
  expired or out-of-stock lines, merge repeated SKUs, apply a live
  member's plan discount automatically (capped at 50%; manual discounts
  above 20% need a reason), and write a `retail` row to the shared
  payments ledger under a sequential `RET-` receipt.
- Full and per-line partial refunds with a reason: amounts are
  proportional to the discounted total so a full refund returns it
  exactly, non-perishable unexpired lines restock while perishable or
  expired lines do not, and the ledger gets a negative row. Sale status
  moves completed -> partially-refunded -> refunded.
- Reports: low stock, expiring/expired stock with value at cost, net
  sales by day/category/product with revenue, COGS, margin percent and
  best sellers, and a shrinkage/waste report valued at unit cost.
- Schema migration 13 (products, stock_adjustments, retail_sales,
  retail_sale_lines, retail_refunds).

## 0.12.0 (2022-05-01)
- Compliance: permits (animal-collection, water-discharge, food-service,
  fire-safety, building, transport) with issuing authority, unique
  reference per authority, expiry and per-permit renewal lead time.
  Renewal extends and reactivates; suspended/revoked need reasons;
  lapsed permits sweep to expired; expiring report flags days left.
- Inspections (internal/external/regulatory/accreditation) scheduled
  against an exhibit or permit, started, completed with result and
  score (score required for non-internal, summary required for a fail),
  or cancelled. A pass is refused while a critical finding is open,
  and a critical finding raised after a pass downgrades it to
  conditional.
- Findings graded minor/major/critical with default correction
  deadlines (90/30/7 days), tank targeting, correction with evidence,
  extensions capped by severity, risk acceptance for minor/major only,
  a full per-finding event log, overdue listing and repeat-finding
  detection by area/tank across inspections.
- Compliance status roll-up (bad permits, open critical findings,
  overdue findings, open critical water alerts, inspections due within
  30 days) and a compliance report with correction rate and average
  correction time.
- Schema migration 12 (permits, inspections, inspection_findings,
  finding_events).

## 0.11.0 (2022-04-22)
- Giving: donors (individual/household/business/foundation, anonymous
  flag honoured in every recognition report), fundraising campaigns
  with goal and window (draft -> active -> closed; donations only to an
  active campaign inside its window), and donations with sequential
  receipt numbers landing in the shared payments ledger. Refunds are
  negative ledger rows with a reason, never edits.
- Pledges paid in monthly/quarterly/annual instalments: the schedule is
  derived from start date and frequency (final instalment shrinks),
  payments cannot overrun the pledged total, completion is automatic,
  and overdue pledges report expected-vs-received shortfall.
- Sponsorships of one specimen, tank or exhibit for a monthly amount
  over a fixed term: exclusive sponsorships block any other active
  sponsorship of the target, payments advance the next due date and
  complete the term, unpaid sponsorships lapse after a 30-day grace
  period, and renewal extends lapsed/completed/active sponsorships.
- Giving report by kind and campaign with top donors (anonymous donors
  masked) and active pledge/sponsorship commitments.
- Schema migration 11 (donors, campaigns, pledges, sponsorships,
  donations).

## 0.10.0 (2022-04-12)
- Keeper operations: staff records with role (senior-keeper, keeper,
  diver, educator, technician, vet-tech, manager), dive certification
  level and expiry, first-aid expiry and a contracted weekly-hours cap.
  Certification renewal and an expiring-certifications report; a keeper
  with open tasks cannot go on leave or inactive.
- Shifts checked for same-day overlap, a minimum 8-hour rest either
  side of midnight, the weekly-hours cap and the hire date; roster and
  weekly-hours/utilisation reports.
- Keeper tasks (feeding, water-test, cleaning, dive, maintenance,
  health-check, education, general) with priority, tank/exhibit target
  and due time. Dive tasks need a certification live on the due date;
  completion by a non-assignee needs a senior role; blocked/cancelled
  need reasons; completing a recurring task spawns its next occurrence
  (counted from completion when late). Overdue and workload reports.
- Dive/cleaning sessions: certified diver, certified buddy required in
  tanks of 50,000 litres or more, no keeper in two tanks at once,
  completion records visibility, water temperature and findings, abort
  needs a reason, and a per-tank dive-effort report.
- Schema migration 10 (keepers, keeper_shifts, keeper_tasks,
  dive_sessions).

## 0.9.0 (2022-04-02)
- Breeding groups: a sexed pair or a mixed group of resident
  broodstock of one species in one tank, validated for species, tank,
  sex role and maturity, with broodstock belonging to at most one
  active group. Conditioning -> paired -> resting, with a rest period
  after each spawn that the next spawning must respect.
- Spawning events with method, egg count, fertilisation percent and
  incubation days; overdue hatches surface, failure/discard needs a
  reason, and hatching cannot exceed the egg count or land in a
  wrong-salinity larval tank.
- Larval cohorts counted through larva -> fry -> juvenile in order,
  with mortality/cull/transfer-out/recount events carrying reasons,
  survival always current over initial, and empty cohorts closing
  as lost.
- Graduation moves juveniles into a named specimen group through the
  full placement rules (tank fit, incompatibility, bioload, minimum
  group size) inside one transaction.
- Breeding report by species and cohort stage with hatch success and
  juvenile survival.
- Schema migration 9 (breeding_groups, spawning_events, cohorts,
  cohort_events).

## 0.8.0 (2022-03-24)
- Events and shows (talks, feeding shows, tours, workshops,
  encounters, late openings, sleepovers) in an exhibit or at a tank,
  with presenter, start time and duration. Overlapping events in one
  exhibit and double-booked presenters are refused; capacity cannot
  exceed the exhibit's visitor capacity.
- Bookings freeze unit price (member price for live members), fill to
  capacity and overflow to a waitlist promoted in order -- skipping
  parties that do not fit -- whenever seats free up, charging on
  promotion. Booking refunds are 100% at two days' notice, 50% at
  one, none on the day; cancelling an event refunds everyone fully.
- Rescheduling re-checks clashes and carries bookings over;
  completion turns unclaimed bookings into no-shows. Weekly series
  create occurrences individually, skipping and reporting clashes.
- Events report by kind with occupancy and revenue; event money flows
  through the shared payments ledger.
- Refactor: group bookings split from `visitors` into `groups`.
- Schema migration 8 (events, event_bookings).

## 0.7.0 (2022-03-14)
- Visitor operations: ticket types by category with validity windows
  and shelf-price changes that never rewrite frozen sale prices;
  membership plans (duration, household limit, guest passes, ticket
  discount) and members with join/renew/lapse/suspend/cancel, early
  renewal keeping paid days and guest passes topping up.
- Ticket sales with member discounts, member-guest tickets requiring
  a live member, and a refund policy (100% a week out, 80% before
  validity, 50% during, none after; partly redeemed never refunds).
- Admissions for tickets, member parties (guests beyond the household
  consume passes), groups and complimentary entry, all checked
  against the summed capacity of open exhibits, with a daily summary
  of admissions, expected groups and unredeemed valid tickets.
- Group bookings enquiry -> confirmed (20% deposit required, capacity
  guarded) -> checked-in on the visit day -> completed, plus no-show
  and deposit refunds that shrink as the visit approaches.
- One payments ledger for ticket, membership, group-deposit and
  refund money, with a revenue report by kind and method.
- Schema migration 7 (ticket_types, membership_plans, members,
  ticket_sales, group_bookings, admissions, payments).

## 0.6.0 (2022-03-04)
- Life-support equipment (pumps, filters, chillers, heaters, UV,
  skimmers, lights, sensors, ozone, backup power) owned by a tank or
  an exhibit, with kind-default maintenance intervals and criticality.
- Readings against expected bands: an out-of-band reading degrades a
  running unit automatically. Failure states require a reason and
  repair goes through maintenance, which reschedules from completion,
  tracks cost/downtime and returns the unit to service.
- Maintenance due list (critical first) and a tank risk report ranking
  occupied tanks with critical life support down, degraded or overdue.
- Schema migration 6 (equipment, equipment_readings,
  maintenance_records).

## 0.5.0 (2022-02-22)
- Animal health: condition checks (routine/vet/intake/follow-up) with
  weight/length, condition-driven next-check scheduling, weight-change
  tracking, and a due list that surfaces never-checked animals first.
- Medications with stock, expiry and withdrawal periods; treatment
  courses dosed per litre of tank water, per kilogram (weighed mass
  preferred over species bioload) or flat, with the dose frozen at
  prescription time.
- Dose administration consumes stock, refuses expired medication,
  completes the course after the final dose with a withdrawal-until
  date, and supports early stop with a mandatory reason. Overdue
  doses and a per-specimen health summary are reported.
- Schema migration 5 (health_checks, medications, treatment_courses,
  treatment_doses).

## 0.4.0 (2022-02-13)
- Feeding: feed items with stock, reorder level and expiry; feeding
  plans per tank or specimen group on a repeating schedule with
  pause/resume/end; recording a feeding consumes stock and refuses
  expired or insufficient stock, flagging ration deviations of 50%+.
- Diet-weighted suggested ration from resident bioload, due/overdue
  plan list, feeding history, and a stock report with days of cover,
  low-stock and expiring-soon flags.
- Schema migration 4 (feed_items, feeding_plans, feeding_events).

## 0.3.0 (2022-02-03)
- Water chemistry tests (temperature, pH, ammonia, nitrite, nitrate,
  salinity, alkalinity, calcium, dissolved oxygen) with two layers of
  alerting: generic husbandry thresholds (marine reef bands for
  alkalinity/calcium) and per-resident-species range checks.
- Alerts deduplicate while open, can be acknowledged, require a note
  for manual resolution, and auto-resolve when a later test shows the
  parameter back in range.
- Parameter trends and an overdue-testing list (quarantine daily,
  active weekly, maintenance monthly).
- Schema migration 3 (water_tests, water_alerts).

## 0.2.0 (2022-01-24)
- Specimens (individuals and groups) with placement rules: tank fit,
  resident incompatibility, bioload capacity and minimum group size are
  all enforced inside the placement transaction.
- Quarantine intake with observation periods (longer by default for
  threatened species), symptom records blocking clearance, clearance
  only after the full period, and release that re-runs placement rules
  against the destination tank. Rejected intakes leave the collection.
- Transfers between tanks with a permanent transfer log; mortality
  records with partial-group deaths and necropsy notes.
- Schema migration 2 (specimens, quarantine_cases, transfers,
  mortality_records); occupied tanks now refuse maintenance.

## 0.1.0 (2022-01-15)
- Initial scaffold: stdlib-only Python package, SQLite store with
  append-only migrations, `BEGIN IMMEDIATE` mutations with audit rows,
  typed errors with stable codes, `--json` output, exit-code contract.
- Exhibits (galleries) with status machine; an exhibit with active
  tanks cannot close.
- Tanks with volume, salinity class, temperature band and bioload
  capacity; decommissioned is final; occupied tanks cannot enter
  maintenance.
- Species profiles with water-parameter ranges validated against their
  salinity class, diet, temperament, conservation status, minimum
  group size, and pairwise incompatibilities.
- CI (tests/coverage, ruff, mypy strict, pip-audit, Docker smoke test).
