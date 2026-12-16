from __future__ import annotations

import datetime
import decimal
import warnings
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    Generic,
    Iterable,
    Iterator,
    List,
    Optional,
    Type,
    TypeVar,
    overload,
)

from iris_persistence.catalog import dbapi_cursor
from iris_persistence.codecs import (
    NULL_STRING,
    coerce_value_for_load,
    decimal_to_iris,
    load_scalar_bool,
    load_scalar_number,
    load_scalar_str,
)
from iris_persistence.field_utils import PYTHON_TO_IRIS_TYPE, is_model_type
from iris_persistence.runtime import get_runtime

if TYPE_CHECKING:
    from iris_persistence.models import Model
    from iris_persistence.types import ModelField

TModel = TypeVar("TModel", bound="Model")

ROW_ID = "%ID"
PK_FIELD = "pk"
LOOKUPS = frozenset(
    {
        "exact",
        "ne",
        "gt",
        "gte",
        "lt",
        "lte",
        "in",
        "isnull",
        "contains",
        "startswith",
        "endswith",
    }
)
_COMPARISONS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
_TEMPORAL_CASTS: dict[Any, str] = {
    datetime.datetime: "TIMESTAMP",
    datetime.date: "DATE",
    datetime.time: "TIME",
}
_LIKE_ESCAPE = "\\"


def quote_identifier(name: str) -> str:
    """Return an IRIS SQL delimited identifier."""
    return '"' + str(name).replace('"', '""') + '"'


def _quote_table_name(table_name: str) -> str:
    schema, dot, table = table_name.partition(".")
    if not dot:
        return quote_identifier(schema)
    return f"{quote_identifier(schema)}.{quote_identifier(table)}"


def _resolve_sql_field_name(model_cls: Type[TModel], field_name: str) -> str:
    field_meta = model_cls._fields.get(field_name)
    if field_meta is None:
        valid_fields = ", ".join(sorted([*model_cls._fields, PK_FIELD]))
        raise ValueError(
            f"Unknown field {field_name!r} for {model_cls.__name__}. "
            f"Expected one of: {valid_fields}"
        )
    return str(getattr(field_meta, "sql_field_name", None) or field_name)


def _compiled_table_name(model_cls: Type[TModel]) -> str | None:
    runtime = get_runtime()
    try:
        with dbapi_cursor(runtime) as cursor:
            cursor.execute(
                "SELECT SqlTableName, SqlSchemaName FROM %Dictionary.CompiledClass WHERE Name = ?",
                (model_cls._classname,),
            )
            fetched = cursor.fetchone() if hasattr(cursor, "fetchone") else None
            row = tuple(fetched) if fetched is not None else None
            if row is None and not hasattr(cursor, "fetchone") and hasattr(cursor, "fetchall"):
                rows = cursor.fetchall()
                row = tuple(rows[0]) if rows else None
    except Exception as exc:
        warnings.warn(
            f"Could not resolve SQL table name for {model_cls._classname!r} "
            f"from IRIS metadata: {exc}. Falling back to model metadata.",
            RuntimeWarning,
            stacklevel=3,
        )
        return None
    if not row or not row[0]:
        return None
    return f"{row[1]}.{row[0]}" if row[1] else str(row[0])


def _default_sql_table_name(classname: str, sql_table_name: str | None) -> str:
    """Mirror the IRIS default projection: package dots become schema underscores."""
    package, _dot, short_name = classname.rpartition(".")
    table = sql_table_name or short_name
    return f"{package.replace('.', '_')}.{table}" if package else table


def _resolve_sql_table_name(model_cls: Type[TModel]) -> str:
    # Read the class's own __dict__ so a subclass never reuses its parent's table.
    cached = model_cls.__dict__.get("_sql_table_name")
    if cached:
        return cached
    resolved = _compiled_table_name(model_cls)
    if resolved is None:
        metadata = getattr(model_cls, "_class_metadata", None)
        resolved = _default_sql_table_name(
            model_cls._classname, getattr(metadata, "sql_table_name", None)
        )
    setattr(model_cls, "_sql_table_name", resolved)
    return resolved


# ---------------------------------------------------------------------------
# Filter compilation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Condition:
    """One SQL predicate.

    ``null_safe`` marks predicates that never evaluate to SQL UNKNOWN, so they can be
    negated directly. Other predicates are guarded with ``IS NOT NULL`` before negation
    so that ``exclude()`` and ``__ne`` keep rows whose column is NULL, as Python would.
    """

    sql: str
    params: tuple[Any, ...]
    column: str
    null_safe: bool = False

    def two_valued(self) -> str:
        if self.null_safe:
            return self.sql
        return f"({self.sql} AND {self.column} IS NOT NULL)"

    def negated(self) -> _Condition:
        return _Condition(f"NOT {self.two_valued()}", self.params, self.column, True)


def _is_str_field(model_field: ModelField | None) -> bool:
    return model_field is not None and model_field.declared_type is str


def _null_match(column: str, model_field: ModelField | None, value: Any) -> _Condition | None:
    """Match Python None (or '' for str fields) using the library's storage convention.

    Python ``None`` in a ``str`` field is stored as ``$c(0)``, which SQL sees as ``''``;
    Python ``''`` is stored as the IRIS empty value, which SQL sees as ``NULL``.
    """
    if _is_str_field(model_field):
        if value is None:
            return _Condition(f"{column} = ''", (), column)
        if value == "":
            return _Condition(f"{column} IS NULL", (), column, null_safe=True)
        return None
    if value is None:
        return _Condition(f"{column} IS NULL", (), column, null_safe=True)
    return None


def _sql_param(model_field: ModelField | None, value: Any) -> tuple[str, Any]:
    """Return the placeholder and parameter value for one comparison operand."""
    from iris_persistence.models import Model

    if isinstance(value, Model):
        if value.pk is None:
            raise ValueError(
                f"Cannot filter by unsaved {type(value).__name__} instance; save it first"
            )
        return ("?", value.pk)
    declared_type = model_field.declared_type if model_field is not None else None
    cast = _TEMPORAL_CASTS.get(declared_type)
    if cast is not None:
        if isinstance(value, datetime.datetime):
            text = value.isoformat(sep=" ")
        elif isinstance(value, (datetime.date, datetime.time)):
            text = value.isoformat()
        else:
            text = str(value)
        return (f"CAST(? AS {cast})", text)
    if isinstance(value, bool):
        return ("?", int(value))
    if isinstance(value, decimal.Decimal):
        return ("?", decimal_to_iris(value))
    return ("?", value)


def _like_pattern(value: Any, lookup: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"__{lookup} expects a str value, got {type(value).__name__}")
    escaped = (
        value.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", _LIKE_ESCAPE + "%")
        .replace("_", _LIKE_ESCAPE + "_")
    )
    if lookup == "contains":
        return f"%{escaped}%"
    if lookup == "startswith":
        return f"{escaped}%"
    return f"%{escaped}"


def _exact(column: str, model_field: ModelField | None, value: Any) -> _Condition:
    null_condition = _null_match(column, model_field, value)
    if null_condition is not None:
        return null_condition
    placeholder, param = _sql_param(model_field, value)
    return _Condition(f"{column} = {placeholder}", (param,), column)


def _in(column: str, model_field: ModelField | None, values: Any) -> _Condition:
    if isinstance(values, (str, bytes)) or not isinstance(values, Iterable):
        raise TypeError("__in expects an iterable of values")
    parts: list[str] = []
    placeholders: list[str] = []
    params: list[Any] = []
    for value in values:
        null_condition = _null_match(column, model_field, value)
        if null_condition is not None:
            if null_condition.sql not in parts:
                parts.append(null_condition.sql)
            continue
        placeholder, param = _sql_param(model_field, value)
        placeholders.append(placeholder)
        params.append(param)
    if placeholders:
        parts.insert(0, f"{column} IN ({', '.join(placeholders)})")
    if not parts:
        return _Condition("1 = 0", (), column, null_safe=True)
    sql = parts[0] if len(parts) == 1 else "(" + " OR ".join(parts) + ")"
    return _Condition(sql, tuple(params), column)


def _compile_lookup(
    column: str,
    model_field: ModelField | None,
    lookup: str,
    value: Any,
) -> _Condition:
    if lookup == "exact":
        return _exact(column, model_field, value)
    if lookup == "ne":
        return _exact(column, model_field, value).negated()
    if lookup == "isnull":
        if not isinstance(value, bool):
            raise TypeError("__isnull expects True or False")
        condition = _exact(column, model_field, None)
        return condition if value else condition.negated()
    if lookup == "in":
        return _in(column, model_field, value)
    if value is None:
        raise ValueError(f"__{lookup} does not accept None; use __isnull instead")
    if lookup in _COMPARISONS:
        placeholder, param = _sql_param(model_field, value)
        return _Condition(f"{column} {_COMPARISONS[lookup]} {placeholder}", (param,), column)
    pattern = _like_pattern(value, lookup)
    return _Condition(f"{column} LIKE ? ESCAPE '{_LIKE_ESCAPE}'", (pattern,), column)


def _split_lookup(model_cls: Type[TModel], key: str) -> tuple[str, str]:
    if key == PK_FIELD or key in model_cls._fields:
        return (key, "exact")
    field_name, separator, lookup = key.rpartition("__")
    if separator and lookup in LOOKUPS:
        return (field_name, lookup)
    if separator and (field_name == PK_FIELD or field_name in model_cls._fields):
        raise ValueError(
            f"Unknown lookup {lookup!r} in {key!r}. Expected one of: {', '.join(sorted(LOOKUPS))}"
        )
    return (key, "exact")


def _resolve_column(model_cls: Type[TModel], field_name: str) -> tuple[str, ModelField | None]:
    if field_name == PK_FIELD:
        return (ROW_ID, None)
    column = quote_identifier(_resolve_sql_field_name(model_cls, field_name))
    return (column, model_cls.__model_fields__.get(field_name))


def _compile_filters(model_cls: Type[TModel], kwargs: Dict[str, Any]) -> list[_Condition]:
    conditions = []
    for key, value in kwargs.items():
        field_name, lookup = _split_lookup(model_cls, key)
        column, model_field = _resolve_column(model_cls, field_name)
        conditions.append(_compile_lookup(column, model_field, lookup, value))
    return conditions


def _compile_order(model_cls: Type[TModel], key: str) -> str:
    if not isinstance(key, str) or not key:
        raise ValueError(f"Invalid order_by key {key!r}")
    descending = key.startswith("-")
    column, _model_field = _resolve_column(model_cls, key[1:] if descending else key)
    return f"{column} DESC" if descending else column


# ---------------------------------------------------------------------------
# Row hydration
# ---------------------------------------------------------------------------

RowLoader = Callable[[Any], Any]


def _object_form(value: Any, *, is_str: bool) -> Any:
    """Convert a logical-mode SQL value back to what the object property returns."""
    if value is None:
        return ""
    if is_str and value == "":
        return NULL_STRING
    return value


def _normalized_iris_type(iris_type: str) -> str:
    if iris_type.startswith("%") and "." not in iris_type:
        return "%Library." + iris_type[1:]
    return iris_type


def _row_loader(model_field: ModelField) -> RowLoader | None:
    """Return a loader equivalent to the object read path, or None if SQL can't match it."""
    field_info = model_field.field_info
    if (
        field_info.transient
        or field_info.multi_dimensional
        or not field_info.storable
        or model_field._is_percent_list
        or model_field._collection_kind is not None
        or model_field._is_model_field
        or is_model_type(model_field.declared_type)
    ):
        return None
    declared_type = model_field.declared_type
    expected_iris_type = PYTHON_TO_IRIS_TYPE.get(declared_type)
    if expected_iris_type is None or declared_type in (bytes, bytearray, dict, list):
        return None
    if field_info.iris_type and _normalized_iris_type(field_info.iris_type) != expected_iris_type:
        return None

    nullable = model_field.nullable
    if declared_type is str:
        return lambda value: load_scalar_str(_object_form(value, is_str=True))
    if declared_type is bool:
        return lambda value: load_scalar_bool(_object_form(value, is_str=False), nullable)
    if declared_type in (int, float):
        return lambda value: load_scalar_number(_object_form(value, is_str=False), nullable)
    if declared_type in _TEMPORAL_CASTS or declared_type is decimal.Decimal:
        return lambda value: coerce_value_for_load(
            declared_type, _object_form(value, is_str=False)
        )
    return None


@dataclass(frozen=True)
class _RowPlan:
    columns: tuple[str, ...]
    loaders: tuple[tuple[str, RowLoader], ...]


def _row_plan(model_cls: Type[TModel]) -> _RowPlan | None:
    """Plan that hydrates every declared field from one SQL row, if all are plain scalars."""
    if "_sql_row_plan" in model_cls.__dict__:
        return model_cls.__dict__["_sql_row_plan"]
    plan: _RowPlan | None = None
    if not getattr(model_cls, "_is_serial_class", False):
        loaders: list[tuple[str, RowLoader]] = []
        columns = [ROW_ID]
        for name, model_field in model_cls.__model_fields__.items():
            loader = _row_loader(model_field)
            if loader is None:
                break
            loaders.append((name, loader))
            columns.append(quote_identifier(_resolve_sql_field_name(model_cls, name)))
        else:
            plan = _RowPlan(tuple(columns), tuple(loaders))
    setattr(model_cls, "_sql_row_plan", plan)
    return plan


def _hydrate_row(model_cls: Type[TModel], plan: _RowPlan, row: Any) -> TModel:
    values = tuple(row)
    instance = model_cls.__new__(model_cls)
    state = instance.__dict__
    for (name, loader), raw_value in zip(plan.loaders, values[1:]):
        state[name] = loader(raw_value)
    state["_iris_obj"] = None
    state["_pk"] = str(values[0]) if values[0] not in (None, "") else None
    return instance


# ---------------------------------------------------------------------------
# QuerySet
# ---------------------------------------------------------------------------


class QuerySet(Generic[TModel]):
    """Immutable, lazily evaluated query over a persistent model's SQL projection.

    Filters accept ``field=value`` for equality and ``field__<lookup>=value`` for
    ``ne``, ``gt``, ``gte``, ``lt``, ``lte``, ``in``, ``isnull``, ``contains``,
    ``startswith`` and ``endswith``. ``pk`` addresses the row ID. String comparisons
    follow the column collation (case-insensitive for the default ``%String``).
    """

    def __init__(
        self,
        model_cls: Type[TModel],
        filter_kwargs: Optional[Dict[str, Any]] = None,
        order_by_keys: Optional[List[str]] = None,
    ):
        self.model_cls = model_cls
        self._conditions: tuple[_Condition, ...] = tuple(
            _compile_filters(model_cls, filter_kwargs or {})
        )
        self.order_by_keys: list[str] = []
        self._order_sql: tuple[str, ...] = ()
        self._offset = 0
        self._limit: int | None = None
        if order_by_keys:
            self._order_sql = tuple(_compile_order(model_cls, key) for key in order_by_keys)
            self.order_by_keys = list(order_by_keys)

    def _clone(self, **changes: Any) -> QuerySet[TModel]:
        clone: QuerySet[TModel] = QuerySet.__new__(QuerySet)
        clone.__dict__.update(self.__dict__)
        clone.order_by_keys = list(self.order_by_keys)
        clone.__dict__.update(changes)
        return clone

    @property
    def _is_sliced(self) -> bool:
        return self._offset > 0 or self._limit is not None

    def _require_unsliced(self, operation: str) -> None:
        if self._is_sliced:
            raise TypeError(f"Cannot {operation} a QuerySet after slicing it")

    # -- building ----------------------------------------------------------

    def where(self, **kwargs: Any) -> QuerySet[TModel]:
        """Return rows matching every keyword filter."""
        self._require_unsliced("filter")
        added = _compile_filters(self.model_cls, kwargs)
        return self._clone(_conditions=(*self._conditions, *added))

    filter = where

    def exclude(self, **kwargs: Any) -> QuerySet[TModel]:
        """Return rows that do not match all of the keyword filters together."""
        self._require_unsliced("filter")
        added = _compile_filters(self.model_cls, kwargs)
        if not added:
            return self._clone()
        if len(added) == 1:
            negated = added[0].negated()
        else:
            sql = "NOT (" + " AND ".join(condition.two_valued() for condition in added) + ")"
            params = tuple(param for condition in added for param in condition.params)
            negated = _Condition(sql, params, added[0].column, True)
        return self._clone(_conditions=(*self._conditions, negated))

    def order_by(self, *keys: str) -> QuerySet[TModel]:
        """Append ordering keys; prefix a key with ``-`` for descending order."""
        self._require_unsliced("reorder")
        compiled = tuple(_compile_order(self.model_cls, key) for key in keys)
        return self._clone(
            _order_sql=(*self._order_sql, *compiled),
            order_by_keys=[*self.order_by_keys, *keys],
        )

    def limit(self, count: int) -> QuerySet[TModel]:
        return self[: self._validated_bound(count, "limit")]

    def offset(self, count: int) -> QuerySet[TModel]:
        return self[self._validated_bound(count, "offset") :]

    @staticmethod
    def _validated_bound(value: Any, name: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"QuerySet {name} must be an int")
        if value < 0:
            raise ValueError(f"QuerySet {name} cannot be negative")
        return value

    def _sliced(self, start: int, stop: int | None) -> QuerySet[TModel]:
        offset = self._offset + start
        limit = None if stop is None else max(stop - start, 0)
        if self._limit is not None:
            remaining = max(self._limit - start, 0)
            limit = remaining if limit is None else min(limit, remaining)
        return self._clone(_offset=offset, _limit=limit)

    @overload
    def __getitem__(self, key: int) -> TModel: ...

    @overload
    def __getitem__(self, key: slice) -> QuerySet[TModel]: ...

    def __getitem__(self, key: int | slice) -> TModel | QuerySet[TModel]:
        if isinstance(key, slice):
            if key.step not in (None, 1):
                raise ValueError("QuerySet slicing does not support a step")
            start = 0 if key.start is None else self._validated_bound(key.start, "slice start")
            stop = None if key.stop is None else self._validated_bound(key.stop, "slice stop")
            return self._sliced(start, stop)
        index = self._validated_bound(key, "index")
        results = list(self._sliced(index, index + 1))
        if not results:
            raise IndexError("QuerySet index out of range")
        return results[0]

    # -- SQL ---------------------------------------------------------------

    def _from_where(self) -> tuple[str, list[Any]]:
        sql = f" FROM {_quote_table_name(_resolve_sql_table_name(self.model_cls))}"
        params: list[Any] = []
        if self._conditions:
            sql += " WHERE " + " AND ".join(condition.sql for condition in self._conditions)
            for condition in self._conditions:
                params.extend(condition.params)
        return sql, params

    def _order_clause(self) -> str:
        order = self._order_sql or ((ROW_ID,) if self._is_sliced else ())
        return " ORDER BY " + ", ".join(order) if order else ""

    def _select(self, columns: tuple[str, ...]) -> tuple[str, list[Any]]:
        from_where, params = self._from_where()
        order = self._order_clause()
        if not self._offset:
            top = f"TOP {self._limit} " if self._limit is not None else ""
            return f"SELECT {top}{', '.join(columns)}{from_where}{order}", params
        aliases = [f"ipc{position}" for position in range(len(columns))]
        inner_columns = ", ".join(
            f"{column} AS {alias}" for column, alias in zip(columns, aliases)
        )
        window = f"%VID > {self._offset}"
        if self._limit is not None:
            window += f" AND %VID <= {self._offset + self._limit}"
        sql = (
            f"SELECT {', '.join(aliases)} FROM "
            f"(SELECT TOP ALL {inner_columns}{from_where}{order}) WHERE {window}"
        )
        return sql, params

    def _select_ids(self) -> tuple[str, list[Any]]:
        return self._select((ROW_ID,))

    def _scalar(self, sql: str, params: list[Any]) -> Any:
        with dbapi_cursor(get_runtime()) as cursor:
            cursor.execute(sql, params)
            rows = list(cursor)
        return tuple(rows[0])[0] if rows else None

    # -- evaluation --------------------------------------------------------

    def __iter__(self) -> Iterator[TModel]:
        if self._limit == 0:
            return
        plan = _row_plan(self.model_cls)
        sql, params = self._select(plan.columns if plan is not None else (ROW_ID,))
        with dbapi_cursor(get_runtime()) as cursor:
            cursor.execute(sql, params)
            for row in cursor:
                if plan is not None:
                    yield _hydrate_row(self.model_cls, plan, row)
                    continue
                instance = self.model_cls.get(str(tuple(row)[0]))
                if instance is not None:
                    yield instance

    def all(self) -> List[TModel]:
        """Evaluate the query and return every matching model."""
        return list(self)

    def first(self) -> TModel | None:
        """Return the first match (by ``order_by`` or row ID), or None."""
        results = list(self._sliced(0, 1))
        return results[0] if results else None

    def count(self) -> int:
        """Return the number of matching rows with a single ``COUNT(*)`` query."""
        if self._limit == 0:
            return 0
        from_where, params = self._from_where()
        total = int(self._scalar(f"SELECT COUNT(*){from_where}", params) or 0)
        remaining = max(total - self._offset, 0)
        return remaining if self._limit is None else min(remaining, self._limit)

    def exists(self) -> bool:
        """Return whether at least one row matches."""
        if self._is_sliced:
            return self.count() > 0
        from_where, params = self._from_where()
        return self._scalar(f"SELECT TOP 1 {ROW_ID}{from_where}", params) is not None

    def __repr__(self) -> str:
        # Never touch IRIS from repr(); show the compiled predicate only.
        where = " AND ".join(condition.sql for condition in self._conditions) or "all rows"
        return f"<QuerySet {self.model_cls.__name__}: {where}>"
