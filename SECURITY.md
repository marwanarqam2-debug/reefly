# Security policy

Reefly is a local CLI: no network listener, no runtime dependencies
beyond the Python standard library.

## Identity and keeper PINs

The `--actor` string is attribution, not authentication: it names who
a change is recorded under in the audit log, and anyone with shell
access can type any actor. Keeper identity is stronger where a
facility opts in. A keeper who enrols a PIN (`keeper set-pin`) must
present it (`REEFLY_PIN`) for every action gated on that keeper --
the role checks built on `require_active_keeper` -- so naming an
enrolled keeper's code is no longer enough to act as them. Keepers
without a PIN remain self-asserted, as before; enrol managers first,
because a manager reset/clear is only PIN-verified if the manager
has enrolled their own PIN. First enrolment needs no current PIN
(there is nothing to verify against) and is audited under the actor
who ran it, so enrol promptly and watch the audit log.

- PINs are never arguments (process lists are world-readable):
  `REEFLY_PIN` presents a PIN, `REEFLY_NEW_PIN` sets one. Treat the
  environment of a shell that holds them as sensitive.
- Only salted PBKDF2-HMAC-SHA256 hashes are stored (200,000
  iterations, per-row count, 16-byte random salt, constant-time
  comparison). The PIN itself is never stored, audited or exported.
- Five consecutive failures lock a credential for 15 minutes; the
  failure count persists even when the refused change rolls back,
  and lockouts are audited.
- Export excludes credential hashes and import refuses them;
  keepers re-enrol after an import. Whole-file backups do contain
  the hashes, like everything else in the database.

## Files and data

- The database file is created with `0600` permissions; exports and
  backups follow the same rule. Keep it that way when copying files.
- All SQL is parameterised. Report anything that looks like injection,
  path traversal in export/backup, or audit-trail bypass.
- Dependency audit (`pip-audit --strict`) runs in CI for the pinned
  dev toolchain.

Report vulnerabilities privately to the maintainer
(marwanarqam2@gmail.com) rather than opening a public issue.
