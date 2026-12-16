"""Unit tests for QuerySet SQL compilation, row hydration, and save/delete state."""

from __future__ import annotations

import datetime
from contextlib import contextmanager

import pytest

import iris_persistence.runtime as runtime_module
from iris_persistence import Field, install_runtime
from iris_persistence.codecs import NULL_STRING, coerce_value_for_load
from iris_persistence.models import Model
from iris_persistence.persistence.queryset import QuerySet, quote_identifier
from iris_persistence.query import StaleObjectError
from iris_persistence.testing import InMemoryRuntime


class QsPerson(Model):
    Name: str | None = None
    Age: int | None = None
    Active: bool | None = None
    Born: datetime.date | None = None
    Seen: datetime.datetime | None = None
    Alias: str | None = Field(default=None, sql_field_name="alias_col")

    class Meta:
        classname = "Qs.Person"


class QsTagged(Model):
    Name: str | None = None
    Tags: list[str] = Field(default_factory=list)

    class Meta:
        classname = "Qs.Tagged"


class QsChild(Model):
    Name: str | None = None

    class Meta:
        classname = "Qs.Child"


class QsParent(Model):
    Name: str | None = None
    Child: QsChild | None = None

    class Meta:
        classname = "Qs.Parent"


class _RecordingRuntime(InMemoryRuntime):
    def __init__(self, fail_class: str | None = None):
        super().__init__()
        self.fail_class = fail_class
        self.transactions: list[str] = []
        self.save_calls: list[str] = []

    def save_object(self, obj):
        class_name = getattr(obj, "_classname", "")
        self.save_calls.append(class_name)
        if class_name == self.fail_class:
            return "ERROR #5808: Key not unique"
        return super().save_object(obj)

    @contextmanager
    def transaction(self):
        self.transactions.append("begin")
        try:
            yield
        except BaseException:
            self.transactions.append("rollback")
            raise
        self.transactions.append("commit")


@pytest.fixture
def runtime():
    previous = runtime_module._active_runtime
    adapter = _RecordingRuntime()
    install_runtime(adapter)
    try:
        yield adapter
    finally:
        runtime_module._active_runtime = previous


def _sql(queryset: QuerySet) -> tuple[str, list]:
    return queryset._select_ids()


# -- filter compilation ------------------------------------------------------


def test_equality_and_lookups_quote_identifiers(runtime):
    sql, params = _sql(
        QsPerson.where(Name="Ada", Age__gte=30, Age__lt=40, Alias__ne="x").order_by("-Age", "Name")
    )
    assert sql == (
        'SELECT %ID FROM "Qs"."Person" WHERE "Name" = ? AND "Age" >= ? AND "Age" < ? '
        'AND NOT ("alias_col" = ? AND "alias_col" IS NOT NULL) ORDER BY "Age" DESC, "Name"'
    )
    assert params == ["Ada", 30, 40, "x"]


def test_none_and_empty_string_follow_storage_convention(runtime):
    # Python None in a str field is stored as $c(0) (SQL ''); '' is SQL NULL.
    assert _sql(QsPerson.where(Name=None))[0].endswith("""WHERE "Name" = ''""")
    assert _sql(QsPerson.where(Name=""))[0].endswith('WHERE "Name" IS NULL')
    assert _sql(QsPerson.where(Age=None))[0].endswith('WHERE "Age" IS NULL')
    assert _sql(QsPerson.where(Name__isnull=True))[0].endswith("""WHERE "Name" = ''""")
    assert _sql(QsPerson.where(Age__isnull=False))[0].endswith('WHERE NOT "Age" IS NULL')
    assert _sql(QsPerson.where(Name__isnull=False))[0].endswith(
        """WHERE NOT ("Name" = '' AND "Name" IS NOT NULL)"""
    )


def test_exclude_keeps_null_rows(runtime):
    sql, params = _sql(QsPerson.where().exclude(Age=1, Name="a"))
    assert sql.endswith(
        'WHERE NOT (("Age" = ? AND "Age" IS NOT NULL) AND ("Name" = ? AND "Name" IS NOT NULL))'
    )
    assert params == [1, "a"]


def test_in_lookup_handles_none_and_empty(runtime):
    sql, params = _sql(QsPerson.where(Age__in=[1, None, 2]))
    assert sql.endswith('WHERE ("Age" IN (?, ?) OR "Age" IS NULL)')
    assert params == [1, 2]
    assert _sql(QsPerson.where(Age__in=[]))[0].endswith("WHERE 1 = 0")
    with pytest.raises(TypeError, match="iterable"):
        QsPerson.where(Name__in="abc")


def test_like_lookups_escape_wildcards(runtime):
    sql, params = _sql(QsPerson.where(Name__contains="50%_off\\"))
    assert sql.endswith("""WHERE "Name" LIKE ? ESCAPE '\\'""")
    assert params == ["%50\\%\\_off\\\\%"]
    assert _sql(QsPerson.where(Name__startswith="Ad"))[1] == ["Ad%"]
    assert _sql(QsPerson.where(Name__endswith="da"))[1] == ["%da"]
    with pytest.raises(TypeError, match="expects a str"):
        QsPerson.where(Name__contains=1)


def test_temporal_bool_model_and_pk_parameters(runtime):
    child = QsChild(Name="c")
    child.save()
    sql, params = _sql(
        QsPerson.where(
            Born=datetime.date(2024, 1, 2),
            Seen__gt=datetime.datetime(2024, 1, 2, 3, 4, 5, 6),
            Active=True,
            pk__in=["1", "2"],
        )
    )
    assert sql.endswith(
        'WHERE "Born" = CAST(? AS DATE) AND "Seen" > CAST(? AS TIMESTAMP) '
        'AND "Active" = ? AND %ID IN (?, ?)'
    )
    assert params == ["2024-01-02", "2024-01-02 03:04:05.000006", 1, "1", "2"]
    assert _sql(QsParent.where(Child=child))[1] == [child.pk]
    with pytest.raises(ValueError, match="unsaved"):
        QsParent.where(Child=QsChild(Name="new"))


def test_invalid_filters_and_ordering_are_rejected(runtime):
    with pytest.raises(ValueError, match="Unknown lookup 'regex'"):
        QsPerson.where(Name__regex="x")
    with pytest.raises(ValueError, match="Unknown field"):
        QsPerson.where(Missing=1)
    with pytest.raises(ValueError, match="Unknown field"):
        QsPerson.where().order_by("-Missing")
    with pytest.raises(ValueError, match="__isnull"):
        QsPerson.where(Age__gt=None)
    with pytest.raises(TypeError, match="True or False"):
        QsPerson.where(Age__isnull="yes")


def test_quote_identifier_escapes_quotes():
    assert quote_identifier('we"ird') == '"we""ird"'


# -- pagination --------------------------------------------------------------


def test_limit_uses_top_and_default_order(runtime):
    assert _sql(QsPerson.where()[:5])[0] == 'SELECT TOP 5 %ID FROM "Qs"."Person" ORDER BY %ID'
    assert _sql(QsPerson.where().order_by("Name").limit(2))[0].endswith('ORDER BY "Name"')


def test_offset_uses_vid_window(runtime):
    sql, _params = _sql(QsPerson.where(Age=1).order_by("-Age")[10:15])
    assert sql == (
        "SELECT ipc0 FROM (SELECT TOP ALL %ID AS ipc0 FROM \"Qs\".\"Person\" "
        'WHERE "Age" = ? ORDER BY "Age" DESC) WHERE %VID > 10 AND %VID <= 15'
    )
    assert _sql(QsPerson.where().offset(3))[0].endswith("WHERE %VID > 3")


def test_nested_slices_compose(runtime):
    queryset = QsPerson.where()[10:20][2:5]
    assert (queryset._offset, queryset._limit) == (12, 3)
    queryset = QsPerson.where()[10:12][5:]
    assert (queryset._offset, queryset._limit) == (15, 0)
    assert queryset.all() == []
    assert queryset.count() == 0


def test_sliced_queryset_cannot_be_refiltered(runtime):
    with pytest.raises(TypeError, match="after slicing"):
        QsPerson.where()[:2].where(Name="a")
    with pytest.raises(TypeError, match="after slicing"):
        QsPerson.where()[:2].order_by("Name")
    with pytest.raises(ValueError, match="step"):
        QsPerson.where()[::2]
    with pytest.raises(ValueError, match="negative"):
        QsPerson.where()[-1]


def test_count_exists_first_and_index(runtime):
    for name in ("a", "b", "c"):
        QsPerson(Name=name).save()
    queryset = QsPerson.where()
    assert queryset.count() == 3
    assert runtime.last_sql == 'SELECT COUNT(*) FROM "Qs"."Person"'
    assert queryset[1:].count() == 2
    assert queryset[:2].count() == 2
    assert queryset.exists() is True
    assert runtime.last_sql == 'SELECT TOP 1 %ID FROM "Qs"."Person"'
    first = queryset.first()
    assert first is not None and first.Name == "a"
    assert runtime.last_sql.startswith("SELECT TOP 1 %ID,")
    assert queryset[0].Name == "a"
    assert QsTagged.where().first() is None
    with pytest.raises(IndexError):
        QsTagged.where()[0]


def test_queryset_is_lazy_and_iterable(runtime):
    QsPerson(Name="a").save()
    queryset = QsPerson.where(Name="a")
    runtime.last_sql = None
    assert runtime.last_sql is None
    assert [person.Name for person in queryset] == ["a"]
    assert runtime.last_sql is not None
    assert "QsPerson" in repr(queryset)


# -- hydration ---------------------------------------------------------------


def test_scalar_models_hydrate_from_one_sql_row(runtime, monkeypatch):
    QsPerson(Name=None, Age=3, Active=False, Alias="").save()

    def _fail_get(cls, pk):
        raise AssertionError("row hydration should not reopen objects")

    monkeypatch.setattr(QsPerson, "get", classmethod(_fail_get))
    [loaded] = QsPerson.where().all()
    assert runtime.last_sql.startswith(
        'SELECT %ID, "Name", "Age", "Active", "Born", "Seen", "alias_col" FROM'
    )
    assert loaded.pk == "1"
    assert loaded._iris_obj is None
    assert (loaded.Name, loaded.Age, loaded.Active, loaded.Alias) == (None, 3, False, "")


def test_models_with_complex_fields_fall_back_to_get(runtime):
    QsTagged(Name="t", Tags=["x"]).save()
    [loaded] = QsTagged.where().all()
    assert runtime.last_sql == 'SELECT %ID FROM "Qs"."Tagged"'
    assert loaded.Tags == ["x"]
    assert loaded._iris_obj is not None


def test_hydrated_instance_can_be_updated(runtime):
    person = QsPerson(Name="a", Age=1)
    person.save()
    [loaded] = QsPerson.where().all()
    loaded.Age = 2
    loaded.save()
    assert loaded.pk == person.pk
    assert runtime.db["Qs.Person"][person.pk]["Age"] == 2


def test_load_date_converts_horolog_locally():
    assert coerce_value_for_load(datetime.date, 66841) == datetime.date(2024, 1, 2)
    assert coerce_value_for_load(datetime.date, "66841") == datetime.date(2024, 1, 2)
    assert coerce_value_for_load(datetime.date, 0) == datetime.date(1840, 12, 31)
    assert coerce_value_for_load(datetime.date, "2024-01-02") == datetime.date(2024, 1, 2)


# -- save / delete state -----------------------------------------------------


def test_delete_resets_instance_so_save_inserts_again(runtime):
    person = QsPerson(Name="a")
    person.save()
    first_pk = person.pk
    assert person.delete() is True
    assert person.pk is None and person._iris_obj is None
    assert person.delete() is False
    person.save()
    assert person.pk is not None and person.pk != first_pk


def test_save_of_externally_deleted_row_raises_stale_error(runtime):
    person = QsPerson(Name="a")
    person.save()
    del runtime.db["Qs.Person"][person.pk]
    person._iris_obj = None
    with pytest.raises(StaleObjectError, match="no longer exists"):
        person.save()


def test_scalar_save_does_not_open_a_transaction(runtime):
    QsPerson(Name="a").save()
    assert runtime.transactions == []


def test_related_save_runs_in_one_transaction(runtime):
    parent = QsParent(Name="p", Child=QsChild(Name="c"))
    parent.save()
    assert runtime.transactions == ["begin", "commit"]
    assert runtime.save_calls == ["Qs.Child", "Qs.Parent"]


def test_failed_related_save_rolls_back_and_restores_state(runtime):
    runtime.fail_class = "Qs.Parent"
    child = QsChild(Name="c")
    parent = QsParent(Name="p", Child=child)
    with pytest.raises(Exception, match="Key not unique"):
        parent.save()
    assert runtime.transactions == ["begin", "rollback"]
    # The child row was saved inside the rolled-back transaction: forget its ID.
    assert child.pk is None and child._iris_obj is None
    assert parent.pk is None and parent._iris_obj is None


def test_shared_reference_is_saved_once(runtime):
    class QsPair(Model):
        Left: QsChild | None = None
        Right: QsChild | None = None

        class Meta:
            classname = "Qs.Pair"

    shared = QsChild(Name="shared")
    QsPair(Left=shared, Right=shared).save()
    assert runtime.save_calls == ["Qs.Child", "Qs.Pair"]


def test_in_memory_cursor_projects_sql_null_convention(runtime):
    QsPerson(Name=None, Alias="").save()
    stored = runtime.db["Qs.Person"]["1"]
    assert stored["Name"] == NULL_STRING
    [loaded] = QsPerson.where().all()
    assert (loaded.Name, loaded.Alias) == (None, "")
