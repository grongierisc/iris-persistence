from __future__ import annotations

import re
import subprocess
import sys

import pytest

import iris_persistence
from iris_persistence import migrations, scaffold

SECONDARY_ROOT_EXPORTS = {
    "ApplyResult": migrations.ApplyResult,
    "BackupRestoreError": migrations.BackupRestoreError,
    "MigrationOperation": migrations.MigrationOperation,
    "MigrationPlan": migrations.MigrationPlan,
    "RollbackResult": migrations.RollbackResult,
    "VerifyResult": migrations.VerifyResult,
    "apply_plan": migrations.apply_plan,
    "check_drift": migrations.check_drift,
    "create_plan": migrations.create_plan,
    "rollback_backup": migrations.rollback_backup,
    "verify_plan": migrations.verify_plan,
    "ScaffoldResult": scaffold.ScaffoldResult,
    "ScaffoldWarning": scaffold.ScaffoldWarning,
    "scaffold_from_iris": scaffold.scaffold_from_iris,
}


def test_root_configure_is_removed():
    assert not hasattr(iris_persistence, "configure")


def test_root_all_contains_only_core_product_surface():
    assert set(iris_persistence.__all__) == {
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
    }
    assert set(SECONDARY_ROOT_EXPORTS).isdisjoint(iris_persistence.__all__)
    assert "materialize" not in iris_persistence.__all__
    assert "from_iris" not in iris_persistence.__all__


@pytest.mark.parametrize(("name", "canonical"), SECONDARY_ROOT_EXPORTS.items())
def test_removed_secondary_root_exports_point_to_their_module(name, canonical):
    module = canonical.__module__.split(".")[1]
    with pytest.raises(AttributeError, match=f"import {name} from iris_persistence.{module}"):
        getattr(iris_persistence, name)
    assert not hasattr(iris_persistence, name)
    assert getattr(getattr(iris_persistence, module), name) is canonical


def test_importing_root_does_not_import_secondary_modules():
    code = (
        "import sys; import iris_persistence; "
        "assert 'iris_persistence.migrations' not in sys.modules; "
        "assert 'iris_persistence.scaffold' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_version_comes_from_distribution_metadata():
    from importlib.metadata import version

    assert iris_persistence.__version__ == version("iris-persistence")


@pytest.mark.parametrize(
    ("name", "replacement"),
    [("materialize", "Model.to_iris()"), ("from_iris", "Model.from_iris()")],
)
def test_removed_root_conversion_wrappers_name_the_model_method(name, replacement):
    with pytest.raises(AttributeError, match=re.escape(replacement)):
        getattr(iris_persistence, name)


def test_unknown_root_attribute_raises_plain_attribute_error():
    with pytest.raises(AttributeError, match="has no attribute 'nope'"):
        iris_persistence.nope  # noqa: B018
