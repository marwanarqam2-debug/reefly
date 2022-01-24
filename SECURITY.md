# Security policy

Reefly is a local CLI: no network listener, no credentials, no runtime
dependencies beyond the Python standard library.

- The database file is created with `0600` permissions; exports and
  backups follow the same rule. Keep it that way when copying files.
- All SQL is parameterised. Report anything that looks like injection,
  path traversal in export/backup, or audit-trail bypass.
- Dependency audit (`pip-audit --strict`) runs in CI for the pinned
  dev toolchain.

Report vulnerabilities privately to the maintainer
(marwanarqam2@gmail.com) rather than opening a public issue.
