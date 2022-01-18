"""Typed errors with stable codes.

Exit-code contract used across the CLI:

* ``0`` -- the command answered (including a healthy check).
* ``1`` -- a negative answer: the thing asked about does not exist, or a
  check ran and failed.
* ``2`` -- unusable input: validation failed, a rule forbids the change,
  or the database/file could not be used.
"""

from __future__ import annotations


class ReeflyError(Exception):
    """Base error carrying a stable machine-readable code."""

    code = "reefly_error"
    exit_code = 2

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code

    def as_dict(self) -> dict[str, str]:
        return {"error": self.code, "message": self.message}


class ValidationError(ReeflyError):
    """Input that cannot be accepted as given."""

    code = "validation_error"


class NotFoundError(ReeflyError):
    """The referenced record does not exist (a negative answer)."""

    code = "not_found"
    exit_code = 1


class ConflictError(ReeflyError):
    """The change conflicts with current state or a domain rule."""

    code = "conflict"


class CheckFailedError(ReeflyError):
    """A check ran correctly and its answer is negative."""

    code = "check_failed"
    exit_code = 1


class StoreError(ReeflyError):
    """The database file is unusable, corrupt, or from the future."""

    code = "store_error"
