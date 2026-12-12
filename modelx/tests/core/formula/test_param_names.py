"""No parameter of a Space or of a Cells may start with an underscore.

modelx refuses such a parameter with :obj:`ValueError` where the formula of a
Space or of a Cells is made (fumitoh/modelx#302):

* ``ItemSpaceParent.set_formula``, for every Space formula,
* ``CellsImpl.__init__``, for a new Cells,
* ``UserCellsImpl.on_set_property``, for a new formula of a Cells, and
* ``UserCellsImpl.reload``, for a Cells reloaded from its module.

The exporter generates names that start with an underscore beside the
parameters, and relies on the rule instead of checking them itself.
"""
import importlib
import sys
import textwrap
import uuid
import warnings

import pytest

import modelx as mx


MESSAGE = "must not start with an underscore"

# One parameter of each kind starts with an underscore.
SPACE_FORMULAS = [
    "lambda _a: None",                  # positional
    "lambda a, _b=1: None",             # positional with a default
    "lambda _p, /: None",               # positional-only
    "lambda a, *, _k: None",            # keyword-only
    "lambda *_args: None",              # *args
    "lambda a, **_kwargs: None",        # **kwargs
    "def f(a, _b): return None",        # a definition
]

CELLS_FORMULAS = [
    "lambda _a: _a",
    "lambda a, _b=1: a",
    "lambda _p, /: _p",
    "lambda a, *, _k: a",
    "lambda *_args: 1",
    "lambda a, **_kwargs: a",
    "def f(a, _b): return a",
]

# Names that met names the exporter generates before the rule.
UNDERSCORE_NAMES = ["_", "_x", "__x", "_self", "_space", "_mx_lock", "_cells"]


@pytest.fixture
def model():
    m = mx.new_model("ParamNames")
    yield m
    m._impl._check_sanity()
    m.close()


@pytest.fixture
def module_file(tmp_path):
    """Write a module, import it, and remove it from sys.modules after."""
    name = "pn_" + uuid.uuid4().hex
    path = tmp_path / (name + ".py")
    sys.path.insert(0, str(tmp_path))

    def write(source):
        path.write_text(textwrap.dedent(source))
        importlib.invalidate_caches()
        if name in sys.modules:
            return sys.modules[name]
        return importlib.import_module(name)

    yield write

    sys.modules.pop(name, None)
    sys.path.remove(str(tmp_path))


# ---------------------------------------------------------------------------
# Space formulas: ItemSpaceParent.set_formula


@pytest.mark.parametrize("formula", SPACE_FORMULAS)
def test_new_space_on_model(model, formula):
    with pytest.raises(ValueError, match=MESSAGE):
        model.new_space("S", formula=formula)
    assert "S" not in model.spaces


@pytest.mark.parametrize("formula", SPACE_FORMULAS)
def test_new_space_on_space(model, formula):
    parent = model.new_space("Parent")
    with pytest.raises(ValueError, match=MESSAGE):
        parent.new_space("S", formula=formula)
    assert "S" not in parent.spaces


@pytest.mark.parametrize("formula", SPACE_FORMULAS)
@pytest.mark.parametrize("route", ["formula", "set_formula"])
def test_space_formula(model, formula, route):
    space = model.new_space("S")
    with pytest.raises(ValueError, match=MESSAGE):
        if route == "formula":
            space.formula = formula
        else:
            space.set_formula(formula)
    assert space.formula is None


@pytest.mark.parametrize("name", UNDERSCORE_NAMES)
def test_space_parameters(model, name):
    space = model.new_space("S")
    with pytest.raises(ValueError, match=MESSAGE):
        space.parameters = ("a", name)
    assert space.parameters is None


@pytest.mark.parametrize("bad", ["lambda _i: None", "lambda i: (("])
def test_space_keeps_its_formula(model, bad):
    """A formula that is refused, or fails to parse, changes nothing.

    The new formula is made before the old one is deleted, so the Space keeps
    its formula, and the ItemSpaces made from it.
    """
    space = model.new_space("S", formula="lambda i: None")
    space.new_cells("f", formula="lambda: 10 * i")
    formula = space.formula
    item = space[3]
    assert item.f() == 30

    with pytest.raises((ValueError, SyntaxError)):
        space.formula = bad

    assert space.formula is formula
    assert space.parameters == ("i",)
    assert space[3] is item
    assert item.f() == 30
    assert space[4].f() == 40


# ---------------------------------------------------------------------------
# New Cells: CellsImpl.__init__


@pytest.mark.parametrize("formula", CELLS_FORMULAS)
def test_new_cells(model, formula):
    space = model.new_space("S")
    with pytest.raises(ValueError, match=MESSAGE):
        space.new_cells("c", formula=formula)
    assert not space.cells


def test_new_cells_named_after_formula(model):
    space = model.new_space("S")
    with pytest.raises(ValueError, match=MESSAGE):
        space.new_cells(formula="def g(_x): return _x")
    assert not space.cells


def test_defcells(model):
    space = model.new_space("S")

    with pytest.raises(ValueError, match=MESSAGE):
        @mx.defcells(space=space)
        def g(x, _y=1):
            return x

    assert not space.cells


def test_new_cells_from_module(model, module_file):
    module = module_file("""\
        def foo(n):
            return n

        def bar(n, *_rest):
            return n
        """)
    space = model.new_space("S")
    with pytest.raises(ValueError, match=MESSAGE):
        space.new_cells_from_module(module)
    assert "bar" not in space.cells


# ---------------------------------------------------------------------------
# New formulas of Cells: UserCellsImpl.on_set_property


@pytest.mark.parametrize("formula", CELLS_FORMULAS)
@pytest.mark.parametrize("route", ["formula", "set_formula"])
def test_cells_formula(model, formula, route):
    space = model.new_space("S")
    cells = space.new_cells("c", formula="lambda x: 2 * x")
    source = cells.formula.source
    assert cells(3) == 6

    with pytest.raises(ValueError, match=MESSAGE):
        if route == "formula":
            cells.formula = formula
        else:
            cells.set_formula(formula)

    assert cells.formula.source == source
    assert cells.parameters == ("x",)
    assert cells(4) == 8


def test_derived_cells_stay_derived(model):
    """Defining a formula in a sub Space is undone when it is refused."""
    base = model.new_space("Base")
    base.new_cells("c", formula="lambda x: 2 * x")
    sub = model.new_space("Sub", bases=base)
    assert sub.c._is_derived()

    with pytest.raises(ValueError, match=MESSAGE):
        sub.c.formula = "lambda _x: 3 * _x"

    assert sub.c._is_derived()
    assert sub.c.formula is base.c.formula
    assert sub.c(5) == 10


# ---------------------------------------------------------------------------
# Reloaded Cells: UserCellsImpl.reload


def test_reload(model, module_file):
    module = module_file("""\
        def foo(n):
            return n
        """)
    space = model.import_module(module=module)
    formula = space.foo.formula
    source = formula.source
    assert space.foo(3) == 3

    module_file("""\
        def foo(_n):
            return _n + 1
        """)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", "'reload' is deprecated")
        with pytest.raises(ValueError, match=MESSAGE):
            space.reload()

    assert space.foo.formula is formula
    assert formula.source == source
    assert space.foo(4) == 4


# ---------------------------------------------------------------------------
# read_model makes formulas through the places above


@pytest.mark.parametrize("old, new", [
    ("lambda i: None", "lambda _i: None"),          # Space formula
    ("lambda x: 2 * x", "lambda x, *_y: 2 * x"),    # Cells formula
])
def test_read_model(tmp_path, old, new):
    m = mx.new_model("ReadParamNames")
    space = m.new_space("S", formula="lambda i: None")
    space.new_cells("f", formula="lambda x: 2 * x")
    mx.write_model(m, tmp_path / "model")
    m.close()

    path = tmp_path / "model" / "S" / "__init__.py"
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))

    models = dict(mx.get_models())
    current = mx.cur_model()
    with pytest.raises(ValueError, match=MESSAGE):
        mx.read_model(tmp_path / "model")

    assert mx.get_models() == models
    assert mx.cur_model() is current


# ---------------------------------------------------------------------------
# What the rule does not cover


def test_message_names_parameter_and_owner(model):
    space = model.new_space("S")
    with pytest.raises(ValueError, match=r"'_y' of ParamNames\.S:"):
        space.parameters = ("x", "_y")
    with pytest.raises(ValueError, match=r"'_z' of ParamNames\.S\.c:"):
        space.new_cells("c", formula="lambda _z: _z")


def test_names_with_inner_underscores(model):
    space = model.new_space("S", formula="lambda a_b, c_: None")
    cells = space.new_cells("f", formula="lambda x_1, y_: x_1 + y_")
    assert space.parameters == ("a_b", "c_")
    assert cells(1, 2) == 3


def test_names_inside_formulas(model):
    """A nested lambda's parameter and a loop variable are not parameters."""
    space = model.new_space("S")

    @mx.defcells(space=space)
    def f(n):
        g = lambda _y: 2 * _y
        return sum(g(_i) for _i in range(n))

    assert f(4) == 12


def test_macro(model):
    """Macros are not covered by the rule."""

    @mx.defmacro
    def mac(_x, *_args, **_kwargs):
        return _x

    assert mac(3) == 3


def test_itemspaces_and_derived_members_are_not_checked(model, monkeypatch):
    """They reuse the formula objects of their source."""
    base = model.new_space("Base", formula="lambda i: None")
    base.new_cells("f", formula="lambda x: i * x")
    child = base.new_space("Child", formula="lambda j: None")
    child.new_cells("g", formula="lambda: i * j")

    def fail(params, owner):
        raise AssertionError("checked %r" % (owner,))

    monkeypatch.setattr("modelx.core.space.check_param_names", fail)
    monkeypatch.setattr("modelx.core.cells.check_param_names", fail)

    assert base[2].f(3) == 6
    assert base[2].Child[5].g() == 10
    sub = model.new_space("Sub", bases=base)
    assert sub.f.formula is base.f.formula
