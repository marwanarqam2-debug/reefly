"""Operations: backup, restore, export/import and the audit trail.

Split by concern (the package replaced a single 2,800-line module):

* ``reefly.ops.tables`` -- table metadata and export constants;
* ``reefly.ops.backup`` -- online-backup copies, manifest, restore;
* ``reefly.ops.transfer`` -- deterministic JSON export and the
  validating import (values, foreign keys, domain invariants);
* ``reefly.ops.invariants`` plus ``checks_*`` -- the cross-entity
  invariant SQL, grouped by area, run by import and ``validate``;
* ``reefly.ops.audit`` -- audit-trail queries.

The public names are re-exported here so ``from reefly import ops``
callers keep working unchanged.
"""

from reefly.ops.audit import audit_summary, get_audit, list_audit
from reefly.ops.backup import create_backup, restore_backup, verify_backup
from reefly.ops.invariants import domain_violations
from reefly.ops.tables import (
    EMAIL_RE,
    EXPORT_FORMAT,
    EXPORT_FORMAT_VERSION,
    NON_EXPORTABLE_TABLES,
    domain_tables,
)
from reefly.ops.transfer import export_data, import_data, import_file, write_export

__all__ = [
    "EMAIL_RE",
    "EXPORT_FORMAT",
    "EXPORT_FORMAT_VERSION",
    "NON_EXPORTABLE_TABLES",
    "audit_summary",
    "create_backup",
    "domain_tables",
    "domain_violations",
    "export_data",
    "get_audit",
    "import_data",
    "import_file",
    "list_audit",
    "restore_backup",
    "verify_backup",
    "write_export",
]
