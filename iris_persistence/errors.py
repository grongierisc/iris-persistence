"""Public exceptions raised by iris_persistence runtime operations.

This module imports nothing from the package, so every layer can import it without
creating cycles. The classes are also re-exported from :mod:`iris_persistence.runtime`.
"""

from __future__ import annotations


class RuntimeConfigurationError(RuntimeError):
    """The IRIS wrapper cannot provide a usable runtime."""


class RuntimeOperationError(RuntimeError):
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


__all__ = [
    "RuntimeClassNotFoundError",
    "RuntimeConfigurationError",
    "RuntimeOperationError",
    "RuntimeStatusError",
    "UnsupportedRuntimeOperation",
]
