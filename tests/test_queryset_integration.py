"""Live IRIS checks for QuerySet semantics, row hydration, and transactional saves."""

from __future__ import annotations

import datetime
import decimal
import importlib.util

import pytest

from iris_persistence import Field, Model
from iris_persistence.query import StaleObjectError


def _has_iris_runtime() -> bool:
    return importlib.util.find_spec("iris") is not None


pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("configured_iris_runtime"),
    pytest.mark.skipif(not _has_iris_runtime(), reason="requires IRIS runtime"),
]


class IqPerson(Model):
    Name: str | None = None
    Age: int | None = None
    Score: float | None = None
    Active: bool | None = None
    Born: datetime.date | None = None
    At: datetime.time | None = None
    Seen: datetime.datetime | None = None
    # SQL reserved word: only works when identifiers are delimited.
    Order: int | None = None

    class Meta:
        classname = "Iq.Person"


class IqChild(Model):
    Name: str | None = None

    class Meta:
        classname = "Iq.Child"


class IqParent(Model):
    Code: str = Field(required=True, unique=True)
    Child: IqChild | None = None

    class Meta:
        classname = "Iq.Parent"


class IqPrice(Model):
    Amount: decimal.Decimal | None = None

    class Meta:
        classname = "Iq.Price"


class IqNode(Model):
    Name: str | None = None
    Next: IqNode | None = None

    class Meta:
        classname = "Iq.Node"


def _clear(*models: type[Model]) -> None:
    for model in models:
        model.sync_schema()
        for row in model.where().all():
            row.delete()


@pytest.fixture
def people():
    _clear(IqPerson)
    rows = [
        IqPerson(
            Name="Ada",
            Age=36,
            Score=1.5,
            Active=True,
            Born=datetime.date(1815, 12, 10),
            At=datetime.time(3, 4, 5, 654321),
            Seen=datetime.datetime(2024, 1, 2, 3, 4, 5, 123456),
            Order=1,
        ),
        IqPerson(Name="Bob", Age=20, Active=False, Order=2),
        IqPerson(Name=None, Age=None, Order=3),
        IqPerson(Name="", Age=50, Order=4),
        IqPerson(Name="50%_off", Age=20, Order=5),
    ]
    for row in rows:
        row.save()
    return rows


def _names(queryset) -> list:
    return [row.Name for row in queryset]


def test_row_hydration_matches_object_load(people):
    by_sql = {row.pk: row.to_dict() for row in IqPerson.where().all()}
    by_object = {row.pk: IqPerson.get(row.pk).to_dict() for row in people}
    assert by_sql == by_object
    assert by_sql[people[0].pk]["Born"] == datetime.date(1815, 12, 10)
    assert by_sql[people[2].pk]["Name"] is None
    assert by_sql[people[3].pk]["Name"] == ""


def test_equality_and_null_semantics(people):
    assert _names(IqPerson.where(Name=None)) == [None]
    assert _names(IqPerson.where(Name="")) == [""]
    assert _names(IqPerson.where(Age=None)) == [None]
    assert _names(IqPerson.where(Name="ada")) == ["Ada"]  # default %String collation
    assert sorted(_names(IqPerson.where(Name__isnull=False)), key=str) == [
        "",
        "50%_off",
        "Ada",
        "Bob",
    ]


def test_comparison_in_and_exclude(people):
    assert _names(IqPerson.where(Age__gte=36).order_by("Age")) == ["Ada", ""]
    assert _names(IqPerson.where(Age__in=[20, None]).order_by("Order")) == [
        "Bob",
        None,
        "50%_off",
    ]
    # NULL ages stay in the result, as in Python.
    assert _names(IqPerson.where().exclude(Age=20).order_by("Order")) == ["Ada", None, ""]
    assert _names(IqPerson.where(Age__ne=20).order_by("Order")) == ["Ada", None, ""]


def test_like_lookups_escape_wildcards(people):
    assert _names(IqPerson.where(Name__contains="%_")) == ["50%_off"]
    assert _names(IqPerson.where(Name__startswith="A")) == ["Ada"]
    assert _names(IqPerson.where(Name__endswith="OB")) == ["Bob"]


def test_temporal_and_bool_filters(people):
    assert _names(IqPerson.where(Born=datetime.date(1815, 12, 10))) == ["Ada"]
    assert _names(IqPerson.where(Born__lt=datetime.date(1900, 1, 1))) == ["Ada"]
    assert _names(IqPerson.where(At=datetime.time(3, 4, 5, 654321))) == ["Ada"]
    assert _names(IqPerson.where(Seen__gt=datetime.datetime(2024, 1, 1))) == ["Ada"]
    assert _names(IqPerson.where(Active=False)) == ["Bob"]


def test_ordering_pagination_and_aggregates(people):
    ordered = IqPerson.where().order_by("-Order")
    assert [row.Order for row in ordered] == [5, 4, 3, 2, 1]
    assert [row.Order for row in ordered[:2]] == [5, 4]
    assert [row.Order for row in ordered[1:3]] == [4, 3]
    assert [row.Order for row in ordered[3:]] == [2, 1]
    assert ordered[4].Order == 1
    with pytest.raises(IndexError):
        ordered[5]
    assert IqPerson.where().first().pk == people[0].pk
    assert IqPerson.where(Age=20).count() == 2
    assert ordered[1:].count() == 4
    assert IqPerson.where(Age=20).exists() is True
    assert IqPerson.where(Age=99).exists() is False
    assert IqPerson.where(pk=people[1].pk).first().Name == "Bob"
    assert IqPerson.where(pk__in=[people[0].pk, people[1].pk]).count() == 2


def test_hydrated_instance_updates_and_deletes(people):
    loaded = IqPerson.where(Name="Bob").first()
    loaded.Age = 21
    loaded.save()
    assert IqPerson.get(loaded.pk).Age == 21
    assert loaded.delete() is True
    assert loaded.pk is None
    loaded.save()
    assert loaded.pk is not None and loaded.pk != people[1].pk


def test_save_after_external_delete_raises(people):
    stale = IqPerson.get(people[1].pk)
    IqPerson.get(people[1].pk).delete()
    stale._iris_obj = None
    with pytest.raises(StaleObjectError):
        stale.save()


def test_failed_related_save_rolls_back_children():
    _clear(IqChild, IqParent)
    IqParent(Code="dup").save()

    child = IqChild(Name="orphan?")
    duplicate = IqParent(Code="dup", Child=child)
    with pytest.raises(Exception):
        duplicate.save()

    assert child.pk is None
    assert IqChild.where().count() == 0
    assert IqParent.where().count() == 1

    duplicate.Code = "unique"
    duplicate.save()
    assert child.pk is not None
    assert IqChild.where().count() == 1
    assert IqParent.get(duplicate.pk).Child.Name == "orphan?"


def test_decimal_fields_round_trip_filter_and_hydrate():
    _clear(IqPrice)
    D = decimal.Decimal
    big, negative, empty = IqPrice(Amount=D("1E+3")), IqPrice(Amount=D("-0.50")), IqPrice()
    for row in (big, negative, empty):
        row.save()

    assert [IqPrice.get(row.pk).Amount for row in (big, negative, empty)] == [
        D("1000"),
        D("-0.5"),
        None,
    ]
    by_sql = {row.pk: str(row.Amount) for row in IqPrice.where()}
    assert by_sql == {big.pk: "1000", negative.pk: "-0.5", empty.pk: "None"}
    assert [row.pk for row in IqPrice.where(Amount__lt=D("0"))] == [negative.pk]
    assert [row.pk for row in IqPrice.where(Amount=D("1000.00"))] == [big.pk]
    assert [row.pk for row in IqPrice.where(Amount=None)] == [empty.pk]


def test_self_referencing_cycle_saves_and_loads():
    _clear(IqNode)
    first = IqNode(Name="a")
    second = IqNode(Name="b", Next=first)
    first.Next = second
    first.save()
    assert first.pk and second.pk and first.pk != second.pk

    loaded = IqNode.get(first.pk)
    assert loaded.Next.Name == "b"
    assert loaded.Next.Next is loaded
    assert "Next=..." in repr(loaded)

    loaded.Next.Name = "b2"
    loaded.save()
    assert IqNode.get(second.pk).Name == "b2"
