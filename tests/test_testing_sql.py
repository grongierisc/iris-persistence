"""InMemoryRuntime evaluates QuerySet SQL with IRIS semantics."""

from __future__ import annotations

import datetime
import decimal

import pytest

import iris_persistence.runtime as runtime_module
from iris_persistence import Field, install_runtime
from iris_persistence.models import Model
from iris_persistence.testing import InMemoryRuntime, UnsupportedSQL
from iris_persistence.testing._sql import execute


class MemPerson(Model):
    Name: str | None = None
    Age: int | None = None
    Active: bool | None = None
    Born: datetime.date | None = None
    At: datetime.time | None = None
    Seen: datetime.datetime | None = None
    Amount: decimal.Decimal | None = None
    Nick: str | None = Field(default=None, sql_field_name="nick_col")

    class Meta:
        classname = "Mem.Person"


@pytest.fixture
def people():
    previous = runtime_module._active_runtime
    install_runtime(InMemoryRuntime())
    rows = [
        MemPerson(
            Name="Ada",
            Age=36,
            Active=True,
            Born=datetime.date(1815, 12, 10),
            At=datetime.time(3, 4, 5, 654321),
            Seen=datetime.datetime(2024, 1, 2, 3, 4, 5, 123456),
            Amount=decimal.Decimal("1.25"),
            Nick="countess",
        ),
        MemPerson(Name="Bob", Age=20, Active=False, Amount=decimal.Decimal("-3")),
        MemPerson(Name=None, Age=None),
        MemPerson(Name="", Age=50),
        MemPerson(Name="50%_off", Age=20),
    ]
    for row in rows:
        row.save()
    try:
        yield rows
    finally:
        runtime_module._active_runtime = previous


def _names(queryset) -> list:
    return [row.Name for row in queryset]


def test_dates_round_trip_in_memory(people):
    loaded = MemPerson.get(people[0].pk)
    assert loaded.Born == datetime.date(1815, 12, 10)
    assert loaded.At == datetime.time(3, 4, 5, 654321)
    assert loaded.Seen == datetime.datetime(2024, 1, 2, 3, 4, 5, 123456)
    assert loaded.Amount == decimal.Decimal("1.25")


def test_row_hydration_matches_get(people):
    by_sql = {row.pk: row.to_dict() for row in MemPerson.where()}
    by_get = {row.pk: MemPerson.get(row.pk).to_dict() for row in people}
    assert by_sql == by_get


def test_filters_follow_iris_semantics(people):
    assert _names(MemPerson.where(Name=None)) == [None]
    assert _names(MemPerson.where(Name="")) == [""]
    assert _names(MemPerson.where(Name="ADA")) == ["Ada"]
    assert _names(MemPerson.where(Age__gte=36).order_by("Age")) == ["Ada", ""]
    assert _names(MemPerson.where(Age__in=[20, None]).order_by("pk")) == ["Bob", None, "50%_off"]
    assert _names(MemPerson.where().exclude(Age=20).order_by("pk")) == ["Ada", None, ""]
    assert _names(MemPerson.where(Name__contains="%_")) == ["50%_off"]
    assert _names(MemPerson.where(Name__startswith="b")) == ["Bob"]
    assert _names(MemPerson.where(Nick="Countess")) == ["Ada"]
    assert _names(MemPerson.where(Active=False)) == ["Bob"]
    assert _names(MemPerson.where(Born__lt=datetime.date(1900, 1, 1))) == ["Ada"]
    assert _names(MemPerson.where(At=datetime.time(3, 4, 5, 654321))) == ["Ada"]
    assert _names(MemPerson.where(Seen__gt=datetime.datetime(2024, 1, 1))) == ["Ada"]
    assert _names(MemPerson.where(Amount__lt=decimal.Decimal("0"))) == ["Bob"]
    assert _names(MemPerson.where(pk=people[1].pk)) == ["Bob"]


def test_ordering_pagination_and_aggregates(people):
    ordered = MemPerson.where().order_by("-Age", "Name")
    # NULL sorts first ascending, so last when descending.
    assert [row.Age for row in ordered] == [50, 36, 20, 20, None]
    assert _names(ordered.where()) == ["", "Ada", "50%_off", "Bob", None]
    assert [row.Age for row in ordered[1:3]] == [36, 20]
    assert ordered[4].Age is None
    assert MemPerson.where(Age=20).count() == 2
    assert ordered[3:].count() == 2
    assert MemPerson.where(Age=99).exists() is False
    assert MemPerson.where(Age=20).first().Name == "Bob"


def test_unsupported_sql_is_reported():
    with pytest.raises(UnsupportedSQL):
        execute("UPDATE Mem.Person SET Age = 1", (), lambda table: [])
