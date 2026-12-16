# Changelog

All notable changes to this project are documented here. The project follows
[Semantic Versioning](https://semver.org/); while it is below 1.0, minor releases may contain
breaking changes, which are always listed first.

## [0.4.0] - 2026-12-16

Upgrading from 0.3? Read [Upgrading to 0.4](docs/upgrading_to_0_4.md) first.

### Breaking changes

- **Removed the root aliases deprecated in 0.3.0.** Migration names (`create_plan`, `apply_plan`,
  `MigrationPlan`, `BackupRestoreError`, ...) must be imported from `iris_persistence.migrations`,
  scaffold names (`scaffold_from_iris`, `ScaffoldResult`, `ScaffoldWarning`) from
  `iris_persistence.scaffold`. The root `materialize()` and `from_iris()` wrappers are gone; use
  `Model.to_iris()` and `Model.from_iris()`. Each removed name raises an `AttributeError` that
  names its replacement.
- **Model fields are now typed in more cases, which can change managed schema.** One unresolvable
  annotation, or a field whose name shadows a type (`bytes: bytes | None = None`), used to make
  *every* field of the model `Any`. Each field is now resolved on its own, so such models get their
  real property types on the next `sync_schema()`. An annotation that still cannot be resolved
  degrades only that field and emits a `RuntimeWarning`.
- **`None` and `""` filters on `str` fields are corrected.** `where(Name=None)` used to match
  nothing and `where(Name="")` matched rows saved with `None`. They now match the values saved by
  `Model.save()`.
- **`delete()` resets the instance.** `pk` becomes `None`; calling `save()` afterwards inserts a new
  row instead of crashing.
- **Saving an instance whose row was deleted elsewhere raises `StaleObjectError`** (a
  `LookupError`) instead of an `AttributeError`.
- **Generated SQL uses delimited identifiers** (`"Name" = ?`) and `%ID` for the row ID. Tests that
  assert on exact SQL text need updating.
- **`where()` and `order_by()` validate field names when called,** not when the query runs. The
  `QuerySet.filter_kwargs` attribute was removed.
- **`InMemoryRuntime` evaluates queries.** Filters, ordering and pagination now apply, so tests that
  relied on `where()` returning every row will see only matching rows. SQL the test runtime does not
  understand raises `UnsupportedSQL` instead of returning every row.
- **Exception classes moved to `iris_persistence.errors`.** All old import paths still work, but
  `__module__` and tracebacks now show `iris_persistence.errors.RuntimeStatusError` and so on.
- **The private `iris_persistence._runtime_backend` module moved** to
  `iris_persistence.runtime._backend`. Public imports from `iris_persistence.runtime` are unchanged.

### Added

- `QuerySet` lookups: `field__ne`, `__gt`, `__gte`, `__lt`, `__lte`, `__in`, `__isnull`,
  `__contains`, `__startswith` and `__endswith`, plus `pk` and `pk__in` for the row ID.
- `QuerySet.exclude()` (rows whose column is missing are kept, as in Python) and a `filter()` alias
  for `where()`.
- Descending order with `order_by("-Field")`.
- Pagination with slicing (`qs[20:40]`, `qs[0]`), `limit()` and `offset()`.
- `first()`, `count()` and `exists()`, each a single query.
- Lazy evaluation: query sets run when iterated and stream rows.
- Models whose fields are all plain scalars are built straight from query rows instead of being
  opened one by one (about 1.7x faster for 1,000 rows on a local instance).
- Saving a model that references other models saves the whole graph in one transaction. On
  failure every row is rolled back and instances keep their previous `pk`. An object referenced
  twice is saved once.
- `decimal.Decimal` fields: saved, loaded, filtered and built from query rows in canonical IRIS form.
- Self-referencing models (`Next: Node | None`). Reference cycles save each object once, reload as
  the same instance, and are handled by `to_iris()` and `repr()`. `to_dict()` raises a clear
  `ValueError` for cycles.
- `IRISPersistenceError`, the base class of every library exception. Each exception keeps its
  standard-library base, so existing `except RuntimeError` clauses still match.
- `IRISPersistenceError` and `StaleObjectError` are exported from the package root.
- `iris_persistence.testing.UnsupportedSQL`.
- AI agent skills for models, scaffolding and migrations (`npx skills add grongierisc/iris-persistence`).
- A benchmark gate for the generated model execution path (`benchmarks/codegen_gate.py`).

### Fixed

- Filtering on `date`, `time` and `datetime` fields matched nothing.
- Saving a `Decimal` field failed with `ERROR #7207` (value sent as a Python object), and saving
  `None` into it failed the same way.
- Columns named after SQL reserved words (for example `Order`) broke queries.
- A model subclass could reuse its parent's cached SQL table name.
- When IRIS metadata was unavailable, the fallback table name for classes in nested packages
  (`App.Sub.Person`) was wrong; it now follows the IRIS default projection (`App_Sub.Person`).
- `InMemoryRuntime` stored `date`, `time` and `datetime` values as `None`.

## [0.3.0] - 2026-07-15

- Package root reduced to models, CRUD/query, runtime configuration and managed schema. Migrations,
  scaffolding and expert storage moved to explicit modules, with deprecated root aliases. See the
  [product-surface migration](docs/product_surface_migration.md).
- Runtime boundary rework. See the [runtime boundary migration](docs/runtime_boundary_migration.md).
