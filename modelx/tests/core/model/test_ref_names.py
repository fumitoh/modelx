"""No Reference of the model may start with an underscore.

modelx refuses such a name with :obj:`ValueError` in ``ModelImpl.set_attr``,
the one place where a Reference of the model is made or rebound
(fumitoh/modelx#303). It is reached from:

* ``Model.__setattr__``, for ``model.name = value``, and
* ``new_pandas``, ``new_module`` and ``new_excel_range`` of the model, which
  raise :obj:`KeyError` from that error, as they do on a Space.

No writer saves a Reference of the model with such a name, and the exporter
leaves it out, so a formula that read one failed in the model read back and
in the exported model. A Space has always refused such a name, by attribute
assignment and by ``set_ref``.
"""
import builtins

import pytest

import modelx as mx
from modelx.tests.testdata import XL_TESTDATA
from modelx.tests.testdata.testpkg import testmod


UNDERSCORE_NAMES = [
    "_", "_x", "__x", "_x_", "_rate",
    "_self", "_space", "_model",    # modelx's own names in a formula
    "_mx_cells",                    # an attribute of an exported Space
    "__len__",                      # a special name
    "__builtins__",                 # modelx keeps it among the References
]


@pytest.fixture
def model():
    m = mx.new_model("RefNames")
    yield m
    m._impl._check_sanity()
    m.close()


# ---------------------------------------------------------------------------
# Attribute assignment: Model.__setattr__


@pytest.mark.parametrize("name", UNDERSCORE_NAMES)
def test_assignment(model, name):
    with pytest.raises(ValueError, match="^Invalid name '%s'$" % name):
        setattr(model, name, 1)
    assert list(model.refs) == ["__builtins__"]


@pytest.mark.parametrize("name", UNDERSCORE_NAMES)
def test_as_a_space_does(model, name):
    """The model raises the error that a Space raises for the name."""
    space = model.new_space("S")
    with pytest.raises(ValueError) as on_space:
        setattr(space, name, 1)
    with pytest.raises(ValueError) as on_model:
        setattr(model, name, 1)
    assert str(on_model.value) == str(on_space.value)


def test_builtins_stays_in_place(model):
    """``__builtins__`` is put among the References by modelx itself, and an
    assignment used to rebind it."""
    space = model.new_space("S")
    space.new_cells("f", formula="lambda x: len(str(x))")
    assert space.f(123) == 3

    with pytest.raises(ValueError, match="Invalid name '__builtins__'"):
        model.__builtins__ = {}

    assert model.refs["__builtins__"] is builtins
    assert space.f(1234) == 4


# ---------------------------------------------------------------------------
# new_pandas, new_module and new_excel_range


def new_pandas(parent, name):
    pd = pytest.importorskip("pandas")
    return parent.new_pandas(name, "files/%s.csv" % name,
                             pd.DataFrame({"a": [1]}), file_type="csv")


def new_module(parent, name):
    return parent.new_module(name, "files/%s.py" % name, testmod)


def new_excel_range(parent, name):
    pytest.importorskip("openpyxl")
    return parent.new_excel_range(name, "files/%s.xlsx" % name, "C9:E25",
                                  "TestTables", ["r0", "c0"], XL_TESTDATA)


IO_ROUTES = [new_pandas, new_module, new_excel_range]


@pytest.mark.parametrize("route", IO_ROUTES)
def test_io_reference(model, route):
    """Each raises KeyError from the ValueError, as on a Space, and leaves
    neither a Reference nor an IOSpec. The same name without the underscore
    is accepted."""
    space = model.new_space("S")
    for parent in (model, space):
        with pytest.raises(KeyError, match="cannot assign '_io'") as info:
            route(parent, "_io")
        cause = info.value.__context__
        assert isinstance(cause, ValueError)
        assert str(cause) == "Invalid name '_io'"

    assert list(model.refs) == ["__builtins__"]
    assert "_io" not in space.refs
    assert not model.iospecs

    route(model, "io")
    assert list(model.refs) == ["__builtins__", "io"]
    assert len(model.iospecs) == 1


# ---------------------------------------------------------------------------
# read_model sets the References of the model by attribute assignment


def test_written_model_reads_back(model, tmp_path):
    """No writer saves ``__builtins__``, the one such name among the
    References of the model, so the rule stops no saved model from being
    read."""
    model.rate = 0.05
    space = model.new_space("S")
    space.new_cells("f", formula="lambda x: len(str(x)) * rate")
    mx.write_model(model, tmp_path / "model")

    text = (tmp_path / "model" / "__init__.py").read_text()
    assert "rate = 0.05" in text
    assert "__builtins__" not in text

    m = mx.read_model(tmp_path / "model", name="RefNamesRead")
    try:
        assert list(m.refs) == ["__builtins__", "rate"]
        assert m.refs["__builtins__"] is builtins
        assert m.S.f(10) == 0.1
    finally:
        m.close()


def test_read_model_refuses_name_written_by_hand(model, tmp_path):
    """A file of the model edited to hold such a Reference is refused, as it
    is when the Reference is one of a Space, and no model is left behind."""
    model.rate = 0.05
    model.new_space("S")
    mx.write_model(model, tmp_path / "model")

    path = tmp_path / "model" / "__init__.py"
    text = path.read_text()
    assert "\nrate = 0.05" in text
    path.write_text(text.replace("\nrate = 0.05", "\n_rate = 0.05"))

    models = dict(mx.get_models())
    current = mx.cur_model()
    with pytest.raises(ValueError, match="Invalid name '_rate'"):
        mx.read_model(tmp_path / "model", name="RefNamesRead")

    assert mx.get_models() == models
    assert mx.cur_model() is current


# ---------------------------------------------------------------------------
# What the rule does not cover


def test_names_with_inner_underscores(model):
    space = model.new_space("S")
    model.a_b = 2
    model.c_ = 3
    space.new_cells("f", formula="lambda: a_b * c_")
    assert space.f() == 6

    model.a_b = 5           # rebinding goes through the same check
    assert space.f() == 15
    del model.c_
    assert list(model.refs) == ["__builtins__", "a_b"]


def test_keyword_is_not_covered(model, tmp_path):
    """The rule tests the leading underscore only. A keyword, which a Space
    refuses as well, is still accepted for a Reference of the model. A saved
    model can hold one, so refusing it here would stop that model from being
    read."""
    setattr(model, "class", 7)
    mx.write_model(model, tmp_path / "model")

    m = mx.read_model(tmp_path / "model", name="RefNamesRead")
    try:
        assert getattr(m, "class") == 7
    finally:
        m.close()
