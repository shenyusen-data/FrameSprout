"""Small table comparisons with independent oracles for ambiguous matches."""

import itertools
import json
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from framesprout.values import cell, compare_tables, freeze, validate


def test_nullable_boolean_and_null_do_not_become_numbers_or_text():
    frame = pd.DataFrame({"flag": pd.array([True, False, None], dtype="boolean")})
    assert cell(np.bool_(True)) is True
    snapshot = freeze(frame)
    assert json.dumps(snapshot["rows"]) == "[[true], [false], [null]]"
    assert (
        compare_tables(snapshot, freeze(pd.DataFrame({"flag": [1, 0, None]})))["status"] == "different"
    )


@pytest.mark.parametrize("value", [np.inf, -np.inf, "x" * 513, {"nested": 1}, [1]])
def test_unsupported_cells_are_rejected(value):
    with pytest.raises(ValueError):
        cell(value)


def test_missing_values_and_time_zone_are_preserved():
    assert cell(np.nan) is None
    assert cell(pd.NA) is None
    assert cell(pd.NaT) is None
    assert cell(datetime(2024, 1, 1, tzinfo=UTC)) == "2024-01-01T00:00:00+00:00"
    assert freeze(pd.DataFrame({"v": [None, None]}))["rows"] == [[None], [None]]


@pytest.mark.parametrize("start,step", [(1, 1), (0, 2), (2, -1), (0, -1)])
def test_only_plain_positional_range_is_implicit(start, step):
    base = pd.DataFrame({"v": [10, 20]})
    indexed = base.copy()
    indexed.index = pd.RangeIndex(start, start + 2 * step, step)
    assert freeze(base)["keys"] == []
    assert freeze(indexed) == {
        "columns": ["index", "v"],
        "keys": ["index"],
        "ordered": False,
        "rows": [[start, 10], [start + step, 20]],
    }
    assert compare_tables(freeze(indexed), freeze(base))["status"] == "different"


def test_slicing_preserves_range_labels_even_with_a_name_collision():
    frame = pd.DataFrame({"index": [3, 4, 5]})
    for part in (frame.iloc[1:], frame.tail(2)):
        assert freeze(part)["keys"] == ["index_index"]
        assert freeze(part)["rows"] == [[1, 4], [2, 5]]


def test_grouping_by_a_column_does_not_erase_shifted_range_labels():
    base = pd.DataFrame({"k": ["a", "b"], "v": [10, 20]})
    moved = base.copy()
    moved.index = pd.RangeIndex(10, 14, 2)
    a, b = freeze(base, ["k"]), freeze(moved, ["k"])
    assert b["keys"] == ["k"]
    assert b["columns"] == ["index", "k", "v"]
    assert compare_tables(a, b)["status"] == "different"
    moved.index = pd.RangeIndex(20, 24, 2)
    assert compare_tables(b, freeze(moved, ["k"]))["status"] == "different"


def bucket(rows, *, ordered=False, keyed=True):
    table = pd.DataFrame(rows, columns=["x", "y"])
    table["city"] = "A"
    table["region"] = None
    return freeze(table, keys=["region", "city"] if keyed else [], ordered=ordered)


@pytest.mark.parametrize("keyed", [False, True])
def test_tolerance_is_not_a_sort_order(keyed):
    a = [(1.000, 10.0), (1.002, 20.0)]
    b = [(1.001, 10.0), (0.999, 20.0)]
    left, right = bucket(a, keyed=keyed), bucket(b, keyed=keyed)
    assert compare_tables(left, right, 0.005)["status"] == "same"
    assert compare_tables(left, right, 0)["status"] == "different"
    assert (
        compare_tables(bucket(a, ordered=True), bucket(b[::-1], ordered=True), 0.005)["status"]
        == "different"
    )


def test_tolerance_needs_one_to_one_matching_even_when_an_exact_row_exists():
    # Matching the exact (1, 1) rows first strands (0, 2) against (2, 0).
    left = bucket([(1, 1), (0, 2)])
    right = bucket([(1, 1), (2, 0)])
    assert compare_tables(left, right, 1)["status"] == "same"
    assert compare_tables(bucket([(0, 0)] * 2), bucket([(0, 0), (3, 3)]), 1)["status"] == "different"


def test_tolerance_agrees_with_exhaustive_pairings():
    samples = list(itertools.combinations_with_replacement([(0, 0), (0, 2), (1, 1), (2, 0), (2, 2)], 3))
    tables = {a: bucket(a) for a in samples}
    for a, b in itertools.product(samples, repeat=2):
        possible = any(
            all(abs(x - u) <= 1 and abs(y - v) <= 1 for (x, y), (u, v) in zip(a, p, strict=True))
            for p in itertools.permutations(b)
        )
        status = compare_tables(tables[a], tables[b], 1)["status"]
        assert status == ("same" if possible else "different"), (a, b)


def test_keys_stay_exact_and_are_not_merged_by_numeric_tolerance():
    before = freeze(pd.DataFrame({"key": [1], "qty": [5]}), ["key"])
    after = freeze(pd.DataFrame({"key": [2], "qty": [5]}), ["key"])
    assert compare_tables(before, after, 5)["status"] == "different"
    assert (
        compare_tables({**before, "ordered": True}, {**after, "ordered": True}, 5)["status"]
        == "different"
    )


def test_large_ambiguous_batch_is_not_called_a_failure_without_matching():
    x = bucket([(1, 10), (1.002, 20)] * 150)
    y = bucket([(1.001, 10), (0.999, 20)] * 150)
    result = compare_tables(x, y, 0.005)
    assert result["status"] == "unverified" and "128" in result["reason"]
    assert compare_tables(x, x, 0.005)["status"] == "same"


def test_large_integers_do_not_round_to_the_nearest_float():
    left = freeze(pd.DataFrame({"code": [2**53 + 1]}))
    right = freeze(pd.DataFrame({"code": [float(2**53)]}))
    assert compare_tables(left, right)["status"] == "different"
    assert compare_tables(left, right, 1)["status"] == "same"


def test_known_schema_change_vs_incompatible_or_invalid_settings():
    base = freeze(pd.DataFrame({"a": [1], "b": [2]}))
    for other in ({"a": [1]}, {"a": [1], "c": [2]}, {"a": [1], "b": [2], "c": [3]}):
        diff = compare_tables(base, freeze(pd.DataFrame(other)))
        assert diff["status"] == "different"
        assert diff["count"] > 0
        assert "b" in diff["reason"] or "c" in diff["reason"]
    assert compare_tables(base, {**base, "ordered": True})["status"] == "unverified"
    assert compare_tables(base, {**base, "keys": ["a"]})["status"] == "unverified"
    with pytest.raises(ValueError):
        validate({**base, "columns": ["a", "a"]})


def test_saved_values_obey_the_same_byte_limit_as_captured_values():
    with pytest.raises(ValueError, match="limit"):
        validate({"columns": ["v"], "keys": [], "ordered": False, "rows": [["a" * 512]] * 800})
