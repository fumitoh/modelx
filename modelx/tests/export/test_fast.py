"""Run the same formulas from a package and an in-memory execution view."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import gc
import inspect
import sys
from threading import Barrier, Event
import weakref

import pandas as pd
import pytest

import modelx as mx
from export_helpers import import_export
from test_cache_value_name import CASES as val_cases, val_names
from test_instance_name import CASES as self_cases, self_names
from test_locked_spaces import lock_sample
from test_slots import kitchen_sink, sample_dir


@pytest.mark.parametrize("name, read", [
    ("EmptyModel", lambda m: m._name),
    ("FixedMortgage", lambda m: m.Summary.Payments()),
    ("Options", lambda m: m.Summary.result()),
    ("ConstExample", lambda m: m.Foo.foo("TERM")),
    ("NestedSpace", lambda m: m.Pibling.sibling.Child.GrandChild.foo()),
    ("NestedParams", lambda m: m.Parent[2].Child[3].foo()),
    ("Params", lambda m: m.MultParamWithDefault[3].baz()),
    ("RelativeRefs", lambda m: m.Parent[2].Child2.foo()),
    ("RelativeRefs2", lambda m: m.Parent[1].Child[2].foo_ref()),
    ("SampleSubscript", lambda m: m.Space1.foo(1, 2, 3)),
])
def test_fast_matches_export(name, read, tmp_path):
    with closing(mx.read_model(sample_dir / name)) as source:
        exported = import_export(source, tmp_path, "fast_" + name).mx_model
        with source.execution("fast") as m:
            assert read(m) == read(exported)


def test_path_and_io(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with closing(mx.read_model(sample_dir / "ModelPath")) as source:
        with source.execution("fast") as m:
            assert m.Space1.foo() == m.path == source.path
    with closing(mx.read_model(sample_dir / "PandasData")) as source:
        with source.execution("fast") as m:
            pd.testing.assert_frame_equal(m.Foo.df, source.Foo.df)
            assert m.Foo.df is not source.Foo.df
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("use_slots", [True, False])
def test_nested_items_and_macros(kitchen_sink, use_slots):
    with kitchen_sink.execution("fast", use_slots=use_slots) as m:
        parent = m.Parent[3]
        child = parent.Child[4, 5]
        assert hasattr(child, "__dict__") is not use_slots
        assert child.up is parent and child.sibling is m.Other
        assert child.GrandChild.deepest() == 60
        assert child._cells["scaled"].__self__ is child
        assert child._cells["scaled"].__name__ == "scaled"
        assert child.scaled(n=2) == 5
        assert m.sample_macro(1) == 8
        assert child.pickled is m.Parent.Child.pickled
        child.pickled.append(4)
        assert kitchen_sink.Parent.Child.pickled == [1, 2, 3]
        del m.Parent[3]
        assert parent is not m.Parent[3]
        assert child.child_sum() == 12
        assert not kitchen_sink.Parent.itemspaces


@pytest.mark.parametrize("use_slots", [True, False])
def test_parameter_names(self_names, val_names, use_slots):
    for source, cases in ((self_names, self_cases), (val_names, val_cases)):
        with source.execution("fast", use_slots=use_slots) as m:
            for description, ask, expected in cases:
                assert ask(m) == expected, description
            if source is self_names:
                assert m.S.me() is m.S._space is m.S


def test_shared_static_cells_and_retry(lock_sample):
    with lock_sample.execution("fast") as m:
        with ThreadPoolExecutor(4) as pool:
            rows = list(pool.map(m.Data.via_helper, range(8)))
        assert rows == [i * 3 for i in range(8)]
        for _ in range(2):
            with pytest.raises(ValueError, match="not yet"):
                m.Data.flaky()
        assert m.Data.flaky() == 42
        assert lock_sample.Data.fail_count == [2]


def test_fresh_context_for_edits_and_repeated_calls():
    with closing(mx.new_model()) as model:
        s = model.new_space("Rates")
        s.scale = 3
        s.new_cells("rate", "lambda t: scale * t")
        s.new_cells("report", "lambda: rate(2)")
        with model.execution("fast") as view:
            assert view.Rates.report() == 6
            assert not len(s.report)
        s.scale = 4
        with model.execution("fast") as view:
            assert view.Rates.report() == 8
        s.rate.formula = "lambda t: scale + t"
        with model.execution("fast") as view:
            assert view.Rates.report() == 6
        with pytest.raises(ValueError):
            with model.execution("unknown"):
                pass


@pytest.mark.parametrize("use_slots", [True, False])
def test_fast_translates_only_the_subscription(tmp_path, use_slots):
    with closing(mx.new_model()) as model:
        s = model.new_space("P", formula="lambda idx: None")
        s.new_cells("amount", "lambda t, u=1: [idx + t + u]")
        s.new_cells("indexed", "lambda t: amount[t, 2]")
        s.new_cells("via", "lambda t: indexed(t)")
        s.alias = s.indexed
        exported = import_export(model, tmp_path, "subscriptions", use_slots=use_slots).mx_model
        with model.execution("fast", use_slots=use_slots) as m:
            assert type(m.P)._mx_plan.translated == {"indexed": "Cells subscription"}
            item = m.P[1]
            assert item.via(2) == exported.P[1].via(2) == [5]
            assert item.via(2) is item.amount(u=2, t=2.0) is item.alias(2)
            assert item.alias.__self__ is item


@pytest.mark.parametrize("use_slots", [True, False])
def test_builtin_collisions_match_export_after_unrelated_edit(tmp_path, use_slots):
    with closing(mx.new_model()) as model:
        p = model.new_space("P", formula="lambda sum: None")
        p.new_space("len")
        p.new_cells("read", "lambda: (sum((1, 2)), len([1, 2]), _self.sum)")
        p.abs = round
        p.new_cells("ref_builtin", "lambda: abs(1.6)")
        p.new_cells("max", "lambda seq: min(seq)")
        p.new_cells("cell_builtin", "lambda: max((1, 2))")
        for edited in (False, True):
            if edited:
                p.new_cells("indexed", "lambda: max[[1, 2]]")
            package = import_export(model, tmp_path, "builtins_" + str(edited), use_slots=use_slots)
            with model.execution("fast", use_slots=use_slots) as view:
                expected, actual = package.mx_model.P[max], view.P[max]
                assert actual.read() == expected.read() == (3, 2, max)
                assert actual.ref_builtin() == expected.ref_builtin() == 2
                assert actual.cell_builtin() == expected.cell_builtin() == 1
                assert type(view.P)._mx_plan.translated == (
                    {"indexed": "Cells subscription"} if edited else {})


def test_late_lookup_and_annotations_match_export(tmp_path):
    with closing(mx.new_model()) as model:
        space = model.new_space("S")
        space.new_cells("literal", "def literal(name: str = 'a') -> str:\n    return name")
        space.new_cells("uncached", "def uncached(n: int) -> int:\n    return n", is_cached=False)
        space.new_cells("missing", "lambda: late + 1", is_cached=False)
        exported = import_export(model, tmp_path, "annotated", use_slots=False).mx_model
        with model.execution("fast", use_slots=False) as view:
            assert set(type(view.S)._mx_plan.specs) == set(space.cells)
            for item in (exported.S, view.S):
                assert inspect.signature(item.literal) == inspect.signature(exported.S.literal)
                assert inspect.signature(item.uncached) == inspect.signature(exported.S.uncached)
                assert item.literal() == "a"
                with pytest.raises(AttributeError, match="late"):
                    item.missing()
                item.late = 4
                assert item.missing() == 5


def test_shared_multiargument_hit_does_not_take_model_lock():
    with closing(mx.new_model()) as model:
        space = model.new_space("Shared")
        space.new_cells("amount", "lambda x, y: [x + y]")
        with model.execution("fast") as view, ThreadPoolExecutor(1) as pool:
            space = view.Shared
            expected = space.amount(2, 3)
            started = Event()

            def read():
                started.set()
                return space.amount(y=3, x=2.0)

            with space._mx_lock:
                task = pool.submit(read)
                assert started.wait(timeout=5)
                assert task.result(timeout=5) is expected


def test_fast_falls_back_when_formula_rebinds_self():
    with closing(mx.new_model()) as model:
        s = model.new_space("S")
        s.scale = 2
        s.new_space("Child").scale = 3
        s.new_cells("read", "def read():\n    _self = _space.Child\n    return scale")
        with model.execution("fast") as m:
            assert type(m.S)._mx_plan.translated == {"read": "local binding of _self"}
            assert m.S.read() == 3


def test_fast_binds_formula_with_local_shadow_of_cells():
    with closing(mx.new_model()) as model:
        space = model.new_space("S")
        space.new_cells("rates", "lambda: 7")
        space.new_cells("local_value", """\
def local_value():
    rates = [2, 3]
    return sum(rates)
""")
        space.new_cells("local_index", """\
def local_index():
    rates = [2, 3]
    return rates[1]
""")
        with model.execution("fast") as m:
            assert set(type(m.S)._mx_plan.specs) == set(space.cells)
            assert (m.S.local_value(), m.S.local_index(), m.S.rates()) == (5, 3, 7)


def test_fast_binds_global_cells_used_as_values():
    with closing(mx.new_model()) as model:
        space = model.new_space("S")
        space.new_cells("rate", "lambda t=3: [t * 2]")
        space.new_cells("read", "lambda: (rate, rate, _self)")
        space.new_cells("lookup", "lambda: rate(t=3.0)")
        with model.execution("fast") as m:
            assert set(type(m.S)._mx_plan.specs) == set(space.cells)
            first, second, owner = m.S.read()
            assert first == second == m.S.rate and first is not second
            assert first.__self__ is owner is m.S
            assert str(inspect.signature(first)) == "(t=3)"
            assert first() is second(t=3.0) is m.S.lookup() is m.S.rate(3)


def test_direct_reference_deletion_keeps_existing_cache_entries():
    with closing(mx.new_model()) as model:
        p = model.new_space("P", formula="lambda i: None")
        p.rate = 2
        p.new_cells("read", """\
def read(t):
    try:
        return t * rate
    except AttributeError:
        return None
""")
        with model.execution("fast") as view:
            item = view.P[1]
            held = item.read
            assert held(2) == 4
            del item.rate
            assert held(2.0) == 4
            assert held(3) is None
            item.rate = 4
            assert held(3) is None
            assert held(4) == 16


@pytest.mark.parametrize("use_slots", [True, False])
def test_direct_multi_argument_keys_and_recursive_failure(use_slots, bounded_python_recursion):
    with closing(mx.new_model()) as model:
        p = model.new_space("P", formula="lambda i: None")
        p.ready = False
        p.new_cells("value", "lambda x, y=2: [i, x, y]")
        p.new_cells("zero", "lambda: None if ready else zero()")
        p.alias = p.value

        with model.execution("fast", use_slots=use_slots) as view:
            item = view.P[3]
            assert str(inspect.signature(item.alias)) == "(x, y=2)"
            value = item.value(1)
            assert value is item.value(1.0, 2) is item.alias(y=2, x=1)
            assert item.alias.__self__ is item
            assert value is not view.P[4].value(1)
            with pytest.raises(TypeError):
                item.value(1, 2, x=3)
            with pytest.raises(RecursionError):
                item.zero()
            item.ready = True
            assert item.zero() is None
            item.ready = False
            assert item.zero() is None


@pytest.mark.parametrize("use_slots", [True, False])
def test_fast_rebinds_original_code_and_collects_detached_items(monkeypatch, use_slots):
    from modelx.export import fast

    def unexpected_translation(*args):
        pytest.fail("direct Space went through formula translation")

    monkeypatch.setattr(fast, "_adapted_formulas", unexpected_translation)
    with closing(mx.new_model()) as model:
        p = model.new_space("P", formula="lambda i: None")
        p.scale = 2
        amount = p.new_cells("amount", "lambda x=1: [i, scale, type(x)]")
        p.new_cells("pair", "lambda: amount(1) is amount(x=1.0)")
        p.new_cells("value", "lambda x: [type(x)]")
        p.new_cells("positional", "lambda: value(1)")
        p.new_cells("total", "lambda n: total(n-1) + n if n else 0")
        p.new_cells("empty", "lambda: None")
        p.new_cells("uncached", "lambda: []", is_cached=False)
        p.new_cells("read_value", "lambda x: value(x)", is_cached=False)
        p.alias = amount

        with model.execution("fast", use_slots=use_slots) as view:
            item = view.P[3]
            alias = item.alias
            assert not item._mx_methods
            item.uncached()
            assert list(item._mx_methods) == ["uncached"]
            uncached = item._mx_methods["uncached"]
            assert uncached.__code__ is p.uncached.formula.func.__code__
            assert uncached.__globals__ is item._mx_namespace
            assert type(uncached.__globals__) is dict
            assert alias.__self__ is item and alias == item._cells["amount"]
            assert str(inspect.signature(alias)) == "(x=1)"
            assert item.pair() and alias() is alias(1.0)
            assert alias() == [3, 2, int]
            float_first = item.value(x=1.0)
            assert float_first == [float] and item.positional() is float_first
            assert item.total(20) == 210
            empty = item.empty
            assert item.uncached() is not item.uncached()
            with pytest.raises(TypeError):
                item.amount(x=1, extra=3)
            with pytest.raises(TypeError):
                item.amount([])
            with pytest.raises(AttributeError, match="'i'"):
                view.P.amount()
            item.scale = 4
            assert item.amount(2) == [3, 4, int]
            if not use_slots:
                original = item.value
                item.value = lambda x: "override"
                assert item.read_value(2) == "override"
                assert original(1) is float_first
                del item.value
                assert item.value(1) is float_first
                del original
            check = weakref.ref(uncached)
            del view.P[3]
            fresh = view.P[3]
            assert fresh is view.P(i=3) and fresh is not item
            assert fresh.amount() is not alias()

        assert alias() == [3, 2, int]
        assert empty() is empty() is None
        del item, alias, empty, uncached
        gc.collect()
        assert check() is None
        assert not p.itemspaces and not len(amount)


def test_referenced_parameterized_space_is_shared():
    with closing(mx.new_model()) as model:
        helper = model.new_space("Scenario", formula="lambda j: None")
        helper.new_cells("rate", "lambda t: j + t")
        p = model.new_space("Projection", formula="lambda i: None")
        p.new_space("Child").lookup = helper
        with model.execution("fast") as m:
            assert not hasattr(m.Projection, "_mx_lock")
            assert m.Scenario[1]._mx_lock is m._mx_lock
            assert m.Projection[2].Child.lookup[1].rate(3) == 4


def test_object_columns_and_references_share_a_detached_copy():
    with closing(mx.new_model()) as model:
        space = model.new_space("Data")
        row = ["original"]
        space.df = pd.DataFrame({"x": [row]})
        space.row_object = row
        with model.execution("fast") as m:
            assert m.Data.df.at[0, "x"] is m.Data.row_object
            m.Data.row_object.append("edit")
            assert space.row_object == ["original"]


def _check_table_workers(read):
    """Keep all objects alive, including those from the previous pool."""
    rows = []
    for _ in range(2):
        gate = Barrier(2)

        def worker():
            gate.wait(timeout=10)
            return read()

        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(worker) for _ in range(2)]
            rows.extend(f.result() for f in futures)
    rows.append(read())
    expected = 1 if getattr(sys, "_is_gil_enabled", lambda: True)() else len(rows)
    for column in zip(*rows):
        assert len({id(obj) for obj in column}) == expected
    for frame, *_ in rows:
        assert frame.loc[("F", 40), "qx"] == 0.03


@pytest.mark.parametrize("use_slots", [True, False])
def test_shared_pandas_cells(use_slots):
    with closing(mx.new_model()) as model:
        data = model.new_space("Data")
        data.pd = pd
        data.loads = []
        projection = model.new_space("Projection", formula="lambda i: None")
        projection.data = data

        @mx.defcells(space=data)
        def rates():
            loads.append(1)
            idx = pd.MultiIndex.from_product([["F", "M"], [40]])
            return pd.DataFrame({"qx": [0.03, 0.04]}, index=idx)

        @mx.defcells(space=data)
        def column(name="qx"):
            return rates()[name]

        @mx.defcells(space=data)
        def labels():
            return rates().index

        projection.read_rates = data.rates
        with model.execution("fast", use_slots=use_slots) as m:
            held = m.Projection[1]
            bound = held.read_rates

            def read():
                assert bound.__self__ is held.data is m.Data
                frame = bound()
                assert frame is m.Data.rates() is m.Data._cells["rates"]()
                series = held.data.column()
                assert series is m.Data.column("qx") is m.Data.column(name="qx")
                return (frame, frame.index, frame.columns, series,
                        series.index, m.Data.labels())

            _check_table_workers(read)
            assert m.Data.loads == [1]
            assert m.Projection[1] is held


@pytest.mark.parametrize("use_slots", [True, False])
def test_shared_pandas_reference(use_slots):
    with closing(mx.new_model()) as model:
        data = model.new_space("Data")
        idx = pd.MultiIndex.from_product([["F", "M"], [40]])
        original = pd.DataFrame({"qx": [0.03, 0.04]}, index=idx)
        data.rates = original
        data.new_cells("read_rates", "lambda: rates", is_cached=False)
        projection = model.new_space("Projection", formula="lambda i: None")
        projection.ref = original
        projection.new_cells("read_ref", "lambda: ref", is_cached=False)
        with model.execution("fast", use_slots=use_slots) as m:
            held = m.Projection[1]

            def read():
                frame = m.Data.rates
                assert frame is m.Data.rates is held.ref is held.read_ref() is m.Data.read_rates()
                assert frame is not original
                return frame, frame.index, frame.columns

            _check_table_workers(read)
            del held.ref
            with pytest.raises(AttributeError, match="ref"):
                held.read_ref()
            held.ref = m.Data.rates
            assert held.read_ref() is m.Data.rates
            with pytest.raises(AttributeError):
                del held.missing


@pytest.mark.parametrize("use_slots", [True, False])
def test_deleted_builtin_reference_in_active_and_suspended_formula(use_slots):
    with closing(mx.new_model()) as model:
        space = model.new_space("Input")
        space.sum = max
        space.new_cells("read", """\
def read():
    del _self.sum
    try:
        return sum((2, 3))
    except AttributeError:
        return -1
""")
        space.new_cells("deferred", "def deferred():\n    yield sum((2, 3))")
        with model.execution("fast", use_slots=use_slots) as view:
            iterator = view.Input.deferred()
            assert view.Input.read() == -1
            with pytest.raises(AttributeError, match="sum"):
                next(iterator)


def test_unslotted_dictionary_updates_resolve_on_space():
    with closing(mx.new_model()) as model:
        space = model.new_space("S")
        space.factor = 3
        space.new_cells("read", "lambda n: factor * n")
        with model.execution("fast", use_slots=False) as view:
            assert view.S.read(2) == 6
            vars(view.S)["factor"] = 7
            assert view.S.read(3) == 21
            assert view.S.read(2) == 6


def test_direct_start_can_skip_exporter_and_native_imports():
    import subprocess

    subprocess.run([sys.executable, "-c", """\
import sys

class Block:
    def find_spec(self, fullname, path=None, target=None):
        if fullname in {'modelx.export.exporter', 'modelx.export._fastcache', 'libcst'}:
            raise AssertionError(fullname)

sys.meta_path.insert(0, Block())
import modelx as mx
from contextlib import closing
with closing(mx.new_model()) as model:
    p = model.new_space('Projection', formula='lambda i=2: None')
    p.new_cells('value', 'lambda: i + 1')
    with model.execution('fast') as view:
        assert view.Projection().value() == 3
        assert view.Projection[5].value() == 6
"""], check=True)


def test_forwarding_shared_tables_preserves_identity_in_each_worker():
    with closing(mx.new_model()) as model:
        space = model.new_space("S")
        space.table = pd.DataFrame({"x": [1, 2]})
        space.new_cells("first", "lambda: table")
        space.new_cells("second", "lambda: first()")
        with model.execution("fast") as view:
            def get():
                frame = view.S.second()
                assert frame is view.S.first() is view.S.table
                return frame

            with ThreadPoolExecutor(1) as pool:
                worker = pool.submit(get).result()

            main = get()
            pd.testing.assert_frame_equal(worker, main)
            if hasattr(sys, "_is_gil_enabled") and not sys._is_gil_enabled():
                assert worker is not main


def test_reentry_updates_bindings_independently_of_cached_analysis():
    with closing(mx.new_model()) as model:
        space = model.new_space("S")
        space.new_cells("read", "lambda: sum((2, 3))", is_cached=False)
        with model.execution("fast") as before:
            assert before.S.read() == 5
        space.sum = max
        with model.execution("fast") as after:
            assert after.S.read() == 3
        space.read.formula = "lambda: sum((7, 8))"
        with model.execution("fast") as edited:
            assert edited.S.read() == 8
        assert before.S.read() == 5 and after.S.read() == 3


@pytest.mark.parametrize("target", ["cell", "space"])
@pytest.mark.parametrize("params", ["x, *, extra=2", "x, *extra", "x, **extra", "x, /, y=1"])
def test_no_argument_disappears_from_cache_key(open_runtime, tmp_path, target, params):
    with closing(mx.new_model()) as model:
        if target == "space":
            model.new_space("S", formula=f"lambda {params}: None")
        else:
            model.new_space("S").new_cells("value", f"lambda {params}: x")
        with pytest.raises(ValueError, match="positional-or-keyword"):
            with open_runtime(model, tmp_path, "unsupported"):
                pass


def test_cacheless_keyword_and_positional_cache_keys(open_runtime, tmp_path):
    with closing(mx.new_model()) as model:
        space = model.new_space("S", formula="lambda i, j=2: None")
        space.new_cells("cached", "lambda x, extra=2: [i, j, x + extra]")
        space.new_cells("uncached", "lambda x, *, extra=2: x + extra", is_cached=False)
        with open_runtime(model, tmp_path, "keys_and_defaults") as view:
            item = view.S(3)
            assert item is view.S(j=2, i=3) and item is not view.S(3, 4)
            assert item.cached(3) is item.cached(extra=2, x=3)
            assert item.cached(3, extra=8) == [3, 2, 11]
            assert item.cached(3, extra=12) == [3, 2, 15]
            assert item.uncached(3, extra=8) == 11
            assert item.uncached(3, extra=12) == 15


@pytest.mark.parametrize("slots", [True, False])
def test_direct_cell_calls_adapted_cell_with_builtin_name(slots):
    with closing(mx.new_model()) as model:
        space = model.new_space("S")
        space.new_cells("first", "lambda x: [x[0]]")
        space.new_cells("max", "lambda x: first[x]")
        space.new_cells("read", "lambda: max((1, 9))")
        with model.execution("fast", use_slots=slots) as view:
            assert view.S.read() is view.S.max((1, 9))
            assert view.S.read() == [1]


def test_fast_space_signature():
    formula, signature = "def item(i: int = 5):\n    pass", "(i: int = 5)"
    with closing(mx.new_model()) as model:
        space = model.new_space("S", formula=formula)
        space.new_cells("read", "lambda: i")
        with model.execution("fast") as view:
            assert str(inspect.signature(view.S.__call__)) == signature
            assert view.S(3).read() == 3


@pytest.mark.parametrize("slots", [True, False])
def test_space_defaults_are_created_per_snapshot(slots):
    with closing(mx.new_model()) as model:
        space = model.new_space("S", formula="lambda i=iter((3, 7)): None")
        space.new_cells("read", "lambda: next(i)", is_cached=False)
        with model.execution("fast", use_slots=slots) as first:
            with model.execution("fast", use_slots=slots) as second:
                assert first.S().read() == second.S().read() == 3
                assert first.S().read() == second.S().read() == 7
                assert next(space.formula.func.__defaults__[0]) == 3


def test_slot_overrides_and_bare_references_use_the_same_value():
    with closing(mx.new_model()) as model:
        space = model.new_space("S")
        space.factor = 3
        space.new_cells("read", "lambda: factor", is_cached=False)
        with model.execution("fast") as view:
            assert view.S.read() == 3
            object.__setattr__(view.S, "factor", 7)
            assert view.S.read() == view.S.factor == 7
            object.__delattr__(view.S, "factor")
            with pytest.raises(AttributeError, match="factor"):
                view.S.read()


@pytest.mark.parametrize("delete", [False, True])
@pytest.mark.parametrize("item", [False, True])
def test_replaced_reference_is_released(delete, item):
    class Payload:
        pass

    with closing(mx.new_model()) as model:
        space = model.new_space("S", formula="lambda i: None" if item else None)
        space.factor = 0
        space.new_cells("read", "lambda: factor is None", is_cached=False)
        with model.execution("fast") as view:
            obj = view.S[0] if item else view.S
            obj.factor = Payload()
            old = weakref.ref(obj.factor)
            assert not obj.read()
            if delete:
                del obj.factor
                with pytest.raises(AttributeError):
                    obj.read()
            else:
                obj.factor = None
                assert obj.read()
            gc.collect()
            assert old() is None


def test_keyword_binding_is_local_to_the_caller():
    with closing(mx.new_model()) as model:
        space = model.new_space("S")
        space.new_cells("f", "lambda x: [x]")
        space.new_cells("work", "lambda: f(1)")
        space.new_cells("local", "def local():\n    def f(x): return x\n    return f(x=2)")
        space.new_cells("both", "def both():\n    def inner(f): return f(x=2)\n    return f(1), inner(f)")
        space.new_cells("keyword", "lambda: f(x=1)")
        with model.execution("fast") as view:
            s = view.S
            assert s.local() == 2
            assert s.work() is s.keyword() is s.f(1)
            assert s.both() == ([1], [2])
            assert s._mx_namespace["f"] is s._mx_methods["f"]


def test_table_snapshot_only_loads_on_a_new_thread(monkeypatch):
    from modelx.export import fast

    original = fast.pickle.loads
    calls = []

    def load(payload):
        calls.append(1)
        return original(payload)

    monkeypatch.setattr(fast.pickle, "loads", load)
    frame = pd.DataFrame({"v": [1, 2]})
    table = fast._thread_table(frame)
    assert table.value is frame and not calls
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(lambda: table.value).result()
        second = pool.submit(lambda: table.value).result()
    assert first is second and first is not frame
    assert len(calls) == 1
    pd.testing.assert_frame_equal(first, frame)
