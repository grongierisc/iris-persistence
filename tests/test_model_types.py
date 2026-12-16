"""Decimal fields, forward-reference resolution, and reference cycles."""

from __future__ import annotations

import decimal
import warnings
from typing import Any

import pytest

import iris_persistence.runtime as runtime_module
from iris_persistence import install_runtime
from iris_persistence.codecs import coerce_value_for_load, coerce_value_for_save
from iris_persistence.models import Model
from iris_persistence.testing import InMemoryRuntime

D = decimal.Decimal


class TypedNode(Model):
    Name: str | None = None
    Next: TypedNode | None = None

    class Meta:
        classname = "Typed.Node"


class TypedPrice(Model):
    Amount: D | None = None

    class Meta:
        classname = "Typed.Price"


class ShadowedBuiltin(Model):
    bytes: bytes | None = None
    Count: int | None = None

    class Meta:
        classname = "Typed.Shadowed"


@pytest.fixture
def runtime():
    previous = runtime_module._active_runtime
    adapter = InMemoryRuntime()
    install_runtime(adapter)
    try:
        yield adapter
    finally:
        runtime_module._active_runtime = previous


# -- Decimal -----------------------------------------------------------------


def test_decimal_save_uses_plain_numeric_literal():
    assert coerce_value_for_save(D, D("1E+3")) == "1000"
    assert coerce_value_for_save(D, D("-0.50")) == "-0.5"
    with pytest.raises(ValueError, match="cannot store"):
        coerce_value_for_save(D, D("NaN"))


def test_decimal_load_is_canonical():
    assert str(coerce_value_for_load(D, "1.250")) == "1.25"
    assert str(coerce_value_for_load(D, D("1000.000000"))) == "1000"
    assert str(coerce_value_for_load(D, 2)) == "2"
    assert coerce_value_for_load(D, "") is None


def test_decimal_round_trip_and_filter(runtime):
    price = TypedPrice(Amount=D("12.50"))
    price.save()
    empty = TypedPrice(Amount=None)
    empty.save()
    assert runtime.db["Typed.Price"][price.pk]["Amount"] == "12.5"
    assert runtime.db["Typed.Price"][empty.pk]["Amount"] == ""
    assert TypedPrice.get(price.pk).Amount == D("12.5")
    assert TypedPrice.get(empty.pk).Amount is None
    assert [row.pk for row in TypedPrice.where(Amount=D("12.5"))] == [price.pk]
    assert runtime.last_params == ("12.5",)


# -- annotation resolution ---------------------------------------------------


def test_self_reference_resolves_to_model_type():
    model_field = TypedNode.__model_fields__["Next"]
    assert model_field.declared_type is TypedNode
    assert model_field._is_model_field is True


def test_field_named_after_builtin_keeps_every_type():
    fields = ShadowedBuiltin.__model_fields__
    assert fields["bytes"].declared_type is bytes
    assert fields["Count"].declared_type is int


def test_unresolvable_annotation_only_degrades_that_field():
    with pytest.warns(RuntimeWarning, match="Broken.Later"):

        class Broken(Model):
            Later: DefinedNowhere | None = None  # noqa: F821
            Count: int | None = None

            class Meta:
                classname = "Typed.Broken"

    assert Broken.__model_fields__["Later"].declared_type is Any
    assert Broken.__model_fields__["Count"].declared_type is int


def test_resolvable_models_do_not_warn():
    with warnings.catch_warnings():
        warnings.simplefilter("error")

        class Fine(Model):
            Next: TypedNode | None = None

            class Meta:
                classname = "Typed.Fine"

    assert Fine.__model_fields__["Next"].declared_type is TypedNode


# -- reference cycles --------------------------------------------------------


def _cycle() -> tuple[TypedNode, TypedNode]:
    first = TypedNode(Name="a")
    second = TypedNode(Name="b", Next=first)
    first.Next = second
    return first, second


def test_cycle_is_saved_once_per_object_and_reloads_as_same_instance(runtime):
    first, second = _cycle()
    first.save()
    assert first.pk is not None and second.pk is not None
    assert len(runtime.db["Typed.Node"]) == 2

    loaded = TypedNode.get(first.pk)
    assert loaded.Next.Name == "b"
    assert loaded.Next.Next is loaded


def test_cycle_materializes_without_recursion(runtime):
    first, second = _cycle()
    handle = first.to_iris()
    assert handle.Next is second._iris_obj
    assert second._iris_obj.Next is handle


def test_cycle_repr_and_to_dict(runtime):
    first, _second = _cycle()
    assert repr(first) == (
        "<TypedNode pk=None, Name='a', Next=<TypedNode pk=None, Name='b', Next=...>>"
    )
    with pytest.raises(ValueError, match="reference cycle"):
        first.to_dict()
    assert TypedNode(Name="solo").to_dict() == {"Name": "solo", "Next": None}
