# Contributing to Reefly

- Python 3.10+, standard library only at runtime. Dev tools are pinned
  in `pyproject.toml` (`pip install ".[dev]"`).
- Before submitting: `ruff check src tests`, `ruff format src tests`,
  `mypy src` (strict), and
  `python -m pytest -q --cov=src/reefly --cov-fail-under=90`.
- Schema changes are append-only migrations in `src/reefly/schema.py`;
  never edit a released migration.
- Every mutation needs an actor and an audit row; domain rules belong
  in domain modules, not the CLI.
- Add tests for new rules, especially refusal paths (the checks that
  protect animals are the product).
- Update `CHANGELOG.md` and bump the version in `pyproject.toml` and
  `src/reefly/__init__.py` together.
