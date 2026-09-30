"""Structured logging: silent by default, JSON lines when enabled."""

from __future__ import annotations

import io
import json
import logging

import pytest
from helpers import ACTOR, make_store, seed_exhibit

from reefly import observability


@pytest.fixture(autouse=True)
def reset_logger() -> object:
    logger = logging.getLogger(observability.LOGGER_NAME)
    yield
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
    observability._configured = False


def test_logging_silent_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REEFLY_LOG", raising=False)
    logger = observability.configure_logging()
    assert not logger.isEnabledFor(logging.INFO)


def test_json_lines_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REEFLY_LOG", "info")
    stream = io.StringIO()
    logger = observability.configure_logging()
    for handler in logger.handlers:
        if isinstance(handler, logging.StreamHandler):
            handler.setStream(stream)
    store = make_store()
    seed_exhibit(store)
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    mutations = [entry for entry in lines if entry["message"] == "mutation"]
    assert mutations
    assert mutations[0]["actor"] == ACTOR
    assert mutations[0]["entity"] == "exhibit"
    assert mutations[0]["level"] == "info"
