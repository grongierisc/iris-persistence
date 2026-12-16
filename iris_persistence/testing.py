import re
from contextlib import contextmanager
from typing import Any, Dict

from iris_persistence._runtime_backend import RuntimeStatusError
from iris_persistence.codecs import NULL_STRING
from iris_persistence.runtime import Runtime

_SELECT_PATTERN = re.compile(
    r"SELECT\s+(?:TOP\s+(?:\d+|ALL)\s+)?((?:[^()]|\(\*\))+?)\s+FROM\s+((?:\"[^\"]*\"|[\w%.]+)(?:\.\"[^\"]*\")?)"
)


def _strip_alias(column: str) -> str:
    return column.strip().split(" AS ")[0].strip().strip('"')


def _sql_value(value: Any) -> Any:
    """Project a stored object value the way IRIS SQL does ('' is NULL, $c(0) is '')."""
    if value == "":
        return None
    if value == NULL_STRING:
        return ""
    return value


class InMemoryRuntime(Runtime):
    """Simple CRUD-only test double.

    This adapter is intentionally narrow: it is useful for model/query tests but does
    not emulate IRIS schema compilation or %Dictionary metadata.
    """

    def __init__(self):
        self.db: Dict[str, Dict[str, Any]] = {}
        self._id_counter = 1
        self.last_sql: str | None = None
        self.last_params: tuple[Any, ...] | None = None

    def call_classmethod(self, class_name: str, method_name: str, *args: Any) -> Any:
        pass

    def new_object(self, class_name: str) -> Any:
        class _FakeObj:
            _classname = class_name

            def _Id(self):
                return getattr(self, "id_val", None)

            def __getattr__(self, name):
                if name == "_Id":
                    return self._Id
                raise AttributeError(name)

        obj = _FakeObj()
        setattr(obj, "_is_new", True)
        return obj

    def save_object(self, obj: Any) -> Any:
        class_name = getattr(obj, "_classname", "Demo.Unknown")
        if class_name not in self.db:
            self.db[class_name] = {}

        if not hasattr(obj, "id_val") or obj.id_val is None:
            obj.id_val = str(self._id_counter)
            self._id_counter += 1

        data = {}
        for k in dir(obj):
            if not k.startswith("_") and k != "id_val" and not callable(getattr(obj, k)):
                data[k] = getattr(obj, k)

        self.db[class_name][obj.id_val] = data
        return True  # OK status

    def get_object(self, class_name: str, obj_id: str) -> Any:
        if class_name not in self.db or obj_id not in self.db[class_name]:
            return None
        data = self.db[class_name][obj_id]

        class _FakeObj:
            _classname = class_name

            def __init__(self, obj_id):
                self.id_val = obj_id

            def _Id(self):
                return self.id_val

            def __getattr__(self, name: str) -> Any:
                # Return None for any unset property, matching IRIS proxy behavior.
                if name.startswith("_"):
                    raise AttributeError(name)
                return None

        obj = _FakeObj(obj_id)
        for k, v in data.items():
            setattr(obj, k, v)
        return obj

    def delete_object(self, class_name: str, obj_id: str) -> bool:
        if class_name in self.db and obj_id in self.db[class_name]:
            del self.db[class_name][obj_id]
            return True
        return False

    def begin_transaction(self) -> None:
        pass

    def commit_transaction(self) -> None:
        pass

    def rollback_transaction(self) -> None:
        pass

    def set_property(self, obj: Any, prop_name: str, value: Any) -> None:
        setattr(obj, prop_name, value)

    def get_property(self, obj: Any, prop_name: str) -> Any:
        return getattr(obj, prop_name, None)

    def invoke_method(self, obj: Any, method_name: str, *args: Any) -> Any:
        pass

    def get_object_id(self, obj: Any) -> str | None:
        return getattr(obj, "id_val", None)

    def is_ok(self, status: Any) -> bool:
        return status is True

    def format_status(self, status: Any) -> str:
        return str(status)

    def extract_python_value(self, val: Any) -> Any:
        return val

    def extract_typed_python_value(self, val: Any, collection_kind: str | None) -> Any:
        return val

    def clear_reference(self, obj: Any, field_name: str, *, serial: bool = False) -> None:
        setattr(obj, field_name, "")

    def decode_percent_list(self, value: Any) -> list[Any]:
        if value is None:
            return []
        if isinstance(value, list):
            return value
        return [value]

    def inject_iris_value(
        self,
        obj: Any,
        field_name: str,
        val: Any,
        field_meta: Any | None = None,
    ) -> None:
        setattr(obj, field_name, val)

    def get_dbapi_connection(self) -> Any:
        class _Cursor:
            def __init__(self, db, db_adapter):
                self._data = db
                self._adapter = db_adapter
                self._rows = []

            def execute(self, sql, params=()):
                # Projection only: WHERE, ORDER BY and pagination are not evaluated.
                self._adapter.last_sql = sql
                self._adapter.last_params = tuple(params)
                selects = _SELECT_PATTERN.findall(sql)
                if not selects:
                    self._rows = []
                    return
                column_list, table_ref = selects[-1]
                table_name = table_ref.replace('"', "").replace("_", ".")
                stored = self._data.get(table_name, {})
                columns = [_strip_alias(column) for column in column_list.split(",")]
                if columns == ["COUNT(*)"]:
                    self._rows = [(len(stored),)]
                    return
                self._rows = [
                    tuple(
                        _sql_value(row_id if column == "%ID" else data.get(column))
                        for column in columns
                    )
                    for row_id, data in stored.items()
                ]

            def fetchall(self):
                return self._rows

            def __iter__(self):
                return iter(self._rows)

            def close(self):
                pass

        class _Connection:
            def __init__(self, db, db_adapter):
                self._data = db
                self._adapter = db_adapter

            def cursor(self):
                return _Cursor(self._data, self._adapter)

            def close(self):
                pass

        return _Connection(self.db, self)

    @contextmanager
    def connection(self):
        connection = self.get_dbapi_connection()
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self):
        yield

    def check_status(self, status: Any, operation: str) -> None:
        if not self.is_ok(status):
            raise RuntimeStatusError(operation, self.format_status(status), backend="memory")

    def compile_class(self, class_name: str, flags: str = "fc /display=none") -> None:
        return None


InMemoryAdapter = InMemoryRuntime
