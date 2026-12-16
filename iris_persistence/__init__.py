"""Python models, persistence, runtime configuration, and managed IRIS schema."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from typing import Any

try:
    __version__ = version("iris-persistence")
except PackageNotFoundError:  # pragma: no cover - source tree without installed metadata
    __version__ = "0+unknown"

from iris_persistence.errors import (
    IRISPersistenceError,
    StaleObjectError,
    StorageMigrationRequired,
)
from iris_persistence.models import Model
from iris_persistence.runtime import (
    Runtime,
    RuntimeConfig,
    configure_runtime,
    get_runtime,
    install_runtime,
)
from iris_persistence.schema import SchemaDiff, diff_schema
from iris_persistence.types import (
    UNSET,
    ClassMetadata,
    Field,
    Index,
    StorageTuning,
)

# Removed root names mapped to their replacement, so upgrades fail with a useful message.
_REMOVED_ROOT_EXPORTS = {
    **{
        name: f"import {name} from iris_persistence.migrations"
        for name in (
            "ApplyResult",
            "BackupRestoreError",
            "MigrationOperation",
            "MigrationPlan",
            "RollbackResult",
            "VerifyResult",
            "apply_plan",
            "check_drift",
            "create_plan",
            "rollback_backup",
            "verify_plan",
        )
    },
    **{
        name: f"import {name} from iris_persistence.scaffold"
        for name in ("ScaffoldResult", "ScaffoldWarning", "scaffold_from_iris")
    },
    "materialize": "use Model.to_iris() instead",
    "from_iris": "use Model.from_iris() instead",
    "configure": "use configure_runtime(RuntimeConfig(...)) instead",
}


def __getattr__(name: str) -> Any:
    replacement = _REMOVED_ROOT_EXPORTS.get(name)
    if replacement is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    raise AttributeError(f"iris_persistence.{name} has been removed; {replacement}")


__all__ = [
    "ClassMetadata",
    "Field",
    "IRISPersistenceError",
    "Index",
    "Model",
    "Runtime",
    "RuntimeConfig",
    "SchemaDiff",
    "StaleObjectError",
    "StorageMigrationRequired",
    "StorageTuning",
    "UNSET",
    "configure_runtime",
    "diff_schema",
    "get_runtime",
    "install_runtime",
]
