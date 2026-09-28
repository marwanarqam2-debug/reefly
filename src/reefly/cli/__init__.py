"""Command-line interface.

Global options (``--db``, ``--actor``, ``--json``) come before the
subcommand. Exit codes: 0 answered, 1 negative answer, 2 unusable
input. Mutating commands require an actor (``--actor`` or the
``REEFLY_ACTOR`` environment variable) so the audit log always names
who made a change. A keeper PIN, where the keeper has enrolled one,
is presented through the ``REEFLY_PIN`` environment variable --
never as an argument, which would show in process lists.

The command surface is split by area into the modules of this
package; each registers its own subcommands and handles them, and
this module only assembles the parser and routes dispatch.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

from reefly import __version__
from reefly.cli import (
    accessibility,
    alkalinity,
    animals,
    biosecurity_transport,
    breeding_people,
    care,
    catering,
    census_coral,
    coldchain_acoustics,
    collection,
    compliance,
    core,
    diveplan_enrichment,
    dock,
    entry_emergency,
    experiences,
    feedback_media_hire,
    firesafety,
    fleet,
    giftcards,
    giving,
    grants,
    grounds,
    habitat_education,
    health,
    housekeeping,
    insurance,
    keys,
    lighting_welfare,
    lockers,
    lostfound,
    mortality,
    ops,
    ozone,
    parking,
    partnerships,
    permits,
    pests_waste_lab,
    power,
    renovation_volunteers,
    rescue,
    research,
    retail,
    rodi,
    safety,
    seawater_training,
    signage_chemicals,
    skimmer,
    sleepovers,
    solar,
    stocking,
    structure,
    systems,
    thermal,
    touchpools,
    uniforms,
    uv,
    visitors,
    watercare,
    waterhygiene,
)
from reefly.cli._common import Result
from reefly.errors import ReeflyError
from reefly.observability import log_event
from reefly.render import to_json
from reefly.store import Store

_AREAS = (
    core,
    animals,
    care,
    health,
    mortality,
    ozone,
    uv,
    rodi,
    skimmer,
    alkalinity,
    power,
    permits,
    firesafety,
    fleet,
    keys,
    lostfound,
    waterhygiene,
    visitors,
    breeding_people,
    giving,
    compliance,
    retail,
    collection,
    safety,
    watercare,
    lighting_welfare,
    systems,
    thermal,
    research,
    biosecurity_transport,
    entry_emergency,
    renovation_volunteers,
    seawater_training,
    census_coral,
    coldchain_acoustics,
    signage_chemicals,
    pests_waste_lab,
    diveplan_enrichment,
    habitat_education,
    feedback_media_hire,
    insurance,
    grants,
    rescue,
    partnerships,
    experiences,
    accessibility,
    stocking,
    structure,
    catering,
    parking,
    lockers,
    touchpools,
    dock,
    uniforms,
    sleepovers,
    giftcards,
    solar,
    housekeeping,
    grounds,
    ops,
)

__all__ = ["build_parser", "dispatch", "main"]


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
    for area in _AREAS:
        area.register(sub)
    return parser


def dispatch(store: Store, args: argparse.Namespace) -> tuple[object, str]:
    for area in _AREAS:
        result: Result | None = area.handle(store, args)
        if result is not None:
            return result
    raise ReeflyError(f"unknown command {args.command!r}", code="unknown_command")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        with Store(args.db) as store:
            store.keeper_pin = os.environ.get("REEFLY_PIN") or None
            payload, text = dispatch(store, args)
    except ReeflyError as exc:
        log_event(
            logging.WARNING,
            "command refused",
            command=args.command,
            error_code=exc.code,
            exit_code=exc.exit_code,
        )
        if args.json:
            print(to_json(exc.as_dict()), file=sys.stderr)
        else:
            print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return exc.exit_code
    print(to_json(payload) if args.json else text)
    # `doctor` prints its full report either way; a failed check is
    # a negative answer (exit 1), not unusable input.
    if args.command == "doctor" and isinstance(payload, dict):
        if payload.get("healthy") is False:
            return 1
    return 0
