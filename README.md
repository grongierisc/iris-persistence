# iris_persistence

Python models, object persistence, queries, and managed schema for InterSystems IRIS.
Python owns declared class members; the IRIS compiler owns generated storage and runtime methods.

## Install the AI agent skills

Use the portable skills installer to discover and install the model, scaffold, and migration
skills for Codex, Claude Code, Cursor, or another supported agent—no repository clone required:

```bash
npx skills add grongierisc/iris-persistence
```

Install every skill globally for Codex without prompts:

```bash
npx skills add grongierisc/iris-persistence --skill '*' --agent codex --global --yes
```

See the [AI agent skills guide](docs/agent_skills.md) for individual skills, Claude Code,
project-scoped installation, updates, removal, and the native Codex installer.

## 1. Define a model and configure the runtime

```python
from iris_persistence import Field, Index, Model


class Person(Model, persistent=True):
    Name: str = Field(required=True, max_length=120)
    Age: int | None = None

    class Meta:
        classname = "App.Person"
        mode = "managed"
        indexes = [Index("NameIdx", properties="Name")]
```

Embedded Python discovers IRIS automatically. Native Python supplies its connection through the
same normalized runtime boundary:

```python
from iris_persistence import RuntimeConfig, configure_runtime

configure_runtime(RuntimeConfig(native_connection=connection))
```

Application and domain code uses the same model API in both environments. It does not inspect the
selected backend or wrapper state.

## 2. Manage schema

Preview and apply the Python-owned schema through the model:

```python
diff = Person.diff_schema()
Person.sync_schema()

# Equivalent preview form
assert Person.sync_schema(dry_run=True) == Person.diff_schema()
```

`managed` adds, updates, and removes Python-owned properties, indexes, and parameters without
deleting the class. IRIS generates and evolves `Storage Default` when compiling the class.
`observe` never changes IRIS and is intended for existing or scaffolded classes.

For creation-time physical locations, managed models can declare `StorageTuning`:

```python
from iris_persistence import StorageTuning


class Meta:
    mode = "managed"
    storage_tuning = StorageTuning(
        data_location="^App.PersonD",
        id_location="^App.PersonD",
        index_location="^App.PersonI",
    )
```

Existing populated storage is never relocated by ordinary schema synchronization. A conflicting
location raises `StorageMigrationRequired` before mutation.

## 3. Persist and query objects

```python
person = Person(Name="Ada", Age=36)
person.save()

loaded = Person.get(person.pk)
loaded.Name = "Ada Lovelace"
loaded.save()

matches = Person.where(Name="Ada Lovelace").order_by("Name").all()
deleted = loaded.delete()
```

`save()` calls IRIS `%Save()`, `get()` opens by ID, query methods use the compiled SQL projection,
and `delete()` removes the persistent object and leaves the instance unsaved (`pk is None`). CRUD
does not rewrite schema unless `Meta.auto_sync=True` was explicitly selected.

Saving a model that references other models saves the whole graph in one transaction: if any
`%Save()` fails, every row from that call is rolled back and the instances keep their previous
`pk`. Saving an instance whose row was deleted elsewhere raises `StaleObjectError`. Every library exception derives from `IRISPersistenceError`, so `except IRISPersistenceError` catches them all.

Query sets are immutable and lazy; nothing runs until you iterate, slice, or aggregate:

```python
adults = Person.where(Age__gte=18).exclude(Name__startswith="Test").order_by("-Age", "Name")

for person in adults:          # streams rows
    ...
page = adults[20:40].all()     # pagination
oldest = adults.first()        # None when empty
total = adults.count()         # SELECT COUNT(*)
found = Person.where(pk__in=["1", "2"]).exists()
```

Lookups are `exact` (the default), `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `isnull`, `contains`,
`startswith`, and `endswith`; `pk` addresses the row ID. `None` matches missing values, and
`exclude()`/`__ne` keep rows whose column is missing. String comparisons follow the column
collation, which is case-insensitive for the default `%String`. Models whose fields are all plain
scalars (`str`, `int`, `float`, `bool`, `Decimal`, `date`, `time`, `datetime`) are built straight
from the query rows; other models are opened by ID.

IRIS handles can be converted explicitly with `Model.to_iris()` and `Model.from_iris()`.

## 4. Optional operational tooling

The package includes operational capabilities, but they are intentionally imported from explicit
secondary namespaces rather than the core package root.

### Reviewed migrations

```python
from iris_persistence.migrations import apply_plan, create_plan, verify_plan

plan = create_plan([Person], target_revision="001-person")
for operation in plan.operations:
    print(operation.safety, operation.op_type, operation.path)

result = apply_plan(plan)
assert verify_plan(plan).converged
```

`apply_plan()` is explicit authorization to apply a reviewed plan and writes a backup before
mutation. Blocked physical-storage changes remain rejected. The `iris-persistence` migration CLI
continues to expose the same commands.

### Reverse scaffolding

```python
from iris_persistence.scaffold import scaffold_from_iris

scaffold_from_iris("App.*", "./generated")
```

Generated models observe IRIS by default. Storage extraction is an expert option and emits
explicit imports from `iris_persistence.advanced_storage`.

### Expert storage operations

Complete custom storage definitions, optimizer statistics, inspection, and relocation helpers are
expert APIs:

```python
from iris_persistence.advanced_storage import (
    StorageProperty,
    inspect_existing_storage,
    tune_existing_storage_statistics,
)
```

These APIs operate on writable dictionary definitions and enforce storage safety rules. Physical
relocation requires a maintenance/copy/validation/cutover workflow; it is not an in-place tuning
operation. See [advanced schema mapping](docs/advanced_schema_mapping.md) and the runnable
[storage statistics](examples/advanced_existing_statistics.py) and
[relocation](examples/advanced_storage_relocation.py) examples.

## Compatibility and architecture

- [Upgrading to 0.4](docs/upgrading_to_0_4.md) and the [changelog](CHANGELOG.md)
- [Product-surface migration for 0.3 and 0.4](docs/product_surface_migration.md)
- [Runtime boundary migration and breaking changes](docs/runtime_boundary_migration.md)
- [Runtime compatibility matrix](docs/runtime_compatibility.md)
- [Architecture](docs/architecture.md)

Migrations and scaffolding are imported from `iris_persistence.migrations` and
`iris_persistence.scaffold`. The root aliases deprecated in `0.3.0` were removed in `0.4.0`;
using one raises an `AttributeError` that names its replacement.

## Development

```bash
.venv/bin/ruff check .
.venv/bin/mypy iris_persistence
.venv/bin/pytest -m "not integration"
.venv/bin/pytest -m integration
```

Generated model execution is a private optimization guarded by a reproducible Embedded and Native
benchmark. See [the benchmark gate](benchmarks/README.md).
