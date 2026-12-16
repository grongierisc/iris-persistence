# Upgrading to 0.4

Most applications need only the first step. Work through the rest if the description matches your
code. The full list of changes is in the [changelog](https://github.com/grongierisc/iris-persistence/blob/master/CHANGELOG.md).

## 1. Replace removed root imports

The root aliases deprecated in 0.3.0 are gone. To find every use before upgrading, run your tests on
0.3.x with deprecation warnings as errors:

```bash
python -W error::DeprecationWarning -m pytest
```

Then change the imports:

```python
# 0.3 (deprecated) / 0.4 (AttributeError)
from iris_persistence import create_plan, apply_plan, scaffold_from_iris
handle = iris_persistence.materialize(person)
person = iris_persistence.from_iris(Person, handle)

# 0.4
from iris_persistence.migrations import apply_plan, create_plan
from iris_persistence.scaffold import scaffold_from_iris
handle = person.to_iris()
person = Person.from_iris(handle)
```

The complete mapping is in the [product-surface migration](product_surface_migration.md).

## 2. Preview schema changes before syncing managed models

In 0.3, a single unresolvable annotation, or a field whose name shadows a type, silently typed every
field of the model as `Any`. 0.4 resolves each field on its own, so those models now declare their
real IRIS property types, and `sync_schema()` will change them.

Before the first sync on 0.4, preview each managed model:

```python
for operation in Person.diff_schema().operations:
    print(operation.safety, operation.op_type, operation.path)
```

If you use reviewed migrations, `create_plan()` shows the same changes. Watch for `RuntimeWarning:
Could not resolve the annotation of ...` at import time; those fields are still `Any`. Define the
referenced class first or import it at module level.

## 3. Check code that filters on `None` or `""`

For `str` fields, 0.3 got these two filters backwards:

| Filter | 0.3 matched | 0.4 matches |
| --- | --- | --- |
| `where(Name=None)` | nothing | rows saved with `Name=None` |
| `where(Name="")` | rows saved with `Name=None` | rows saved with `Name=""` and unset legacy values |

If you worked around the old behaviour, remove the workaround.

## 4. Check code that reuses an instance after `delete()`

`delete()` now sets `pk` to `None`, so a later `save()` inserts a new row. Code that read
`instance.pk` after deleting should capture it first.

## 5. Handle `StaleObjectError`

Saving an instance whose row was deleted by someone else now raises
`iris_persistence.StaleObjectError`, a `LookupError`. Catch it where concurrent deletes are
expected. To catch any library error, use `iris_persistence.IRISPersistenceError`.

## 6. Update tests

- **Exact SQL assertions:** generated SQL now quotes identifiers and uses `%ID`, for example
  `SELECT %ID FROM "App"."Person" WHERE "Name" = ?`.
- **`InMemoryRuntime`:** it now applies filters, ordering and pagination. Tests that expected
  `where()` to return every row must expect the matching rows instead. Tests that send SQL other
  than what `QuerySet` produces get `UnsupportedSQL`.
- **Field-name typos:** `where()` and `order_by()` raise `ValueError` as soon as they are called,
  not when the query runs.
- **Private imports:** anything importing `iris_persistence._runtime_backend` must use
  `iris_persistence.runtime._backend`, or better, the public `iris_persistence.runtime` and
  `iris_persistence.errors`.
