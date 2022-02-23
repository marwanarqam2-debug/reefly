# Changelog

All notable changes to Reefly are documented here. Versions follow
semantic versioning; each release is tagged `vX.Y.Z`.

## 0.3.0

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

## 0.2.0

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

## 0.1.0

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
