# Changelog

All notable changes to Reefly are documented here. Versions follow
semantic versioning; each release is tagged `vX.Y.Z`.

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
