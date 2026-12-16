"""Every library exception shares one base and keeps its standard-library base."""

from __future__ import annotations

import pytest

import iris_persistence
import iris_persistence.errors as errors
from iris_persistence.migrations import BackupRestoreError, MigrationError, StaleMigrationPlanError
from iris_persistence.testing import UnsupportedSQL

HIERARCHY = [
    (errors.RuntimeConfigurationError, RuntimeError),
    (errors.RuntimeOperationError, RuntimeError),
    (errors.RuntimeStatusError, RuntimeError),
    (errors.RuntimeClassNotFoundError, RuntimeError),
    (errors.UnsupportedRuntimeOperation, RuntimeError),
    (errors.StaleObjectError, LookupError),
    (errors.StorageMigrationRequired, RuntimeError),
    (MigrationError, RuntimeError),
    (StaleMigrationPlanError, RuntimeError),
    (BackupRestoreError, RuntimeError),
    (UnsupportedSQL, NotImplementedError),
]


@pytest.mark.parametrize(("error_type", "builtin_base"), HIERARCHY)
def test_library_exceptions_share_base_and_keep_builtin_base(error_type, builtin_base):
    assert issubclass(error_type, iris_persistence.IRISPersistenceError)
    assert issubclass(error_type, builtin_base)


def test_every_exception_in_the_package_derives_from_the_base():
    def subclasses(cls):
        for subclass in cls.__subclasses__():
            yield subclass
            yield from subclasses(subclass)

    library_exceptions = {
        cls for cls in subclasses(Exception) if cls.__module__.startswith("iris_persistence")
    }
    assert library_exceptions
    assert all(issubclass(cls, errors.IRISPersistenceError) for cls in library_exceptions)


def test_core_exceptions_keep_their_previous_import_paths():
    import iris_persistence.query as query
    import iris_persistence.runtime as runtime
    import iris_persistence.schema as schema

    assert query.StaleObjectError is iris_persistence.StaleObjectError is errors.StaleObjectError
    assert schema.StorageMigrationRequired is iris_persistence.StorageMigrationRequired
    assert runtime.RuntimeStatusError is errors.RuntimeStatusError
    assert errors.RuntimeStatusError.__module__ == "iris_persistence.errors"
