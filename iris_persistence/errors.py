"""Public exceptions for the iris_persistence core (runtime, CRUD, managed schema).

Every library exception derives from :class:`IRISPersistenceError`, so
``except IRISPersistenceError`` catches any of them. Each also keeps its standard-library
base (``RuntimeError``, ``LookupError``, ...), so existing ``except`` clauses still match.

This module imports nothing from the package, so every layer can import it without
creating cycles. Secondary layers define their own exceptions on top of the base class:
``iris_persistence.migrations`` (``MigrationError`` and subclasses) and
``iris_persistence.testing`` (``UnsupportedSQL``).
"""

from __future__ import annotations


class IRISPersistenceError(Exception):
    """Base class of every exception raised by iris_persistence."""


class RuntimeConfigurationError(IRISPersistenceError, RuntimeError):
    """The IRIS wrapper cannot provide a usable runtime."""


class RuntimeOperationError(IRISPersistenceError, RuntimeError):
    """A normalized runtime operation failed."""

    def __init__(self, operation: str, message: str, *, backend: str = "wrapper"):
        self.operation = operation
        self.backend = backend
        super().__init__(f"{operation} failed ({backend}): {message}")


class RuntimeStatusError(RuntimeOperationError):
    """IRIS returned a failing status value."""


class RuntimeClassNotFoundError(RuntimeOperationError):
    """An IRIS class is unavailable in the active namespace."""


class UnsupportedRuntimeOperation(RuntimeOperationError):
    """The configured runtime cannot perform an operation."""


class StaleObjectError(IRISPersistenceError, LookupError):
    """Raised when saving an instance whose IRIS object no longer exists."""


class StorageMigrationRequired(IRISPersistenceError, RuntimeError):
    """Raised when a compiled class would require physical storage migration."""


__all__ = [
    "IRISPersistenceError",
    "RuntimeClassNotFoundError",
    "RuntimeConfigurationError",
    "RuntimeOperationError",
    "RuntimeStatusError",
    "StaleObjectError",
    "StorageMigrationRequired",
    "UnsupportedRuntimeOperation",
]
