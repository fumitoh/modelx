"""UserSpace.set_ref validates refmode, and ReferenceProxy._refmodes.

devnotes/ToolAPIDesign.md, section 3.3, F2, with T5's ``_refmodes``
(section 6, PR 3).

* ``_refmodes`` is the tuple of modes, a class attribute of both proxy
  classes, and ``refmode`` is one of them or None, as documented, apart
  from the known limitations it lists, which no test pins.
* ``UserSpace.set_ref`` raises ValueError for any other mode, before it
  looks at the name, and changes nothing then.  Before 0.34 it stored the
  mode, and a Reference to a Cells or a Space with such a mode made the
  creation of a sub Space fail later with "ValueError: must not happen".
  Models whose files hold another mode still read:
  modelx/tests/serialize/refmode/test_refmode.py.

The system bindings ``_self``, ``_space`` and ``_model`` are in no
``refs`` view, so their proxies are taken as the ``obj`` of the
ReferenceNodes among a Cells' precedents.  The tests read the tool API and
the public API, and compare the ``_impl`` of two proxies to tell that a
Reference is still the one it was: binding it again, even to the same
value, makes a new Reference.  Each model is torn down by
``_impl._check_sanity()`` and then ``close()``.
"""

import pytest

import modelx as mx

MODES = ("auto", "absolute", "relative")
INVALID_MODES = ["sideways", None, 42, "AUTO", "", ("auto",)]
SYSTEM = ("_self", "_space", "_model")
SYS_FORMULA = "lambda: (_self, _space, _model)"


def build():
    """
        SetRefMode--B----k=2, ka=3 (absolute), kr=4 (relative),
          |  g=1    |    readk(), sys()
          |         Sub(B)
          |         NS---nr=5 (new_space(refs=))
          |         P(i)----k=3, sys(), Child----sys()
          |                 Space formula returns ref fr
    """
    m = mx.new_model("SetRefMode")
    m.g = 1
    b = m.new_space("B")
    b.k = 2
    b.absref(ka=3)
    b.relref(kr=4)
    b.new_cells("readk", formula="lambda: k")
    b.new_cells("sys", formula=SYS_FORMULA)
    m.new_space("Sub", bases=b)
    m.new_space("NS", refs={"nr": 5})
    p = m.new_space("P", formula="lambda i: {'refs': {'fr': i}}")
    p.k = 3
    p.new_cells("sys", formula=SYS_FORMULA)
    p.new_space("Child").new_cells("sys", formula=SYS_FORMULA)
    return m


@pytest.fixture
def refmodel():
    m = build()
    yield m
    m._impl._check_sanity()
    m.close()


def system(cells):
    """{name: proxy} of the system bindings that ``cells`` reads."""
    cells()
    return {n.obj.name: n.obj for n in cells.precedents()
            if n.obj.name in SYSTEM}


def bindings(m):
    """{label: proxy}, a proxy to one binding of each kind that has no
    mode, or that has one without having been given it."""
    item = m.P[1]
    got = {
        "global": m._get_object("g", as_proxy=True),
        "global through a Space": m.B._get_object("g", as_proxy=True),
        "global through an ItemSpace": item._get_object("g", as_proxy=True),
        "shared through an ItemSpace": item._get_object("k", as_proxy=True),
        "argument": item._get_object("i", as_proxy=True),
        "formula ref": item._get_object("fr", as_proxy=True),
    }
    for where, cells in (("B", m.B.sys), ("item", item.sys),
                         ("item.Child", item.Child.sys)):
        for name, proxy in system(cells).items():
            got["system %s.%s" % (where, name)] = proxy
    return got


# --------------------------------------------------------------------------
# _refmodes and refmode

def test_refmodes(refmodel):
    """A class attribute of both proxy classes, found on the class as
    toolapi.rst tells tools to look a member up."""
    m = refmodel
    proxies = [m.B._get_object("k", as_proxy=True),
               m.P[1]._get_object("i", as_proxy=True)]
    assert [type(p).__name__ for p in proxies] == [
        "ReferenceProxy", "DynamicReferenceProxy"]
    for proxy in proxies:
        assert getattr(type(proxy), "_refmodes", None) == MODES
        assert proxy._refmodes is type(proxy)._refmodes


def test_refmode_by_kind(refmodel):
    """refmode is one of _refmodes for a Reference of a Space, its copies,
    the same Reference seen through an ItemSpace, and a formula ref; None
    for a global, an argument and a system binding."""
    m = refmodel
    modes = {
        "B.k": "auto", "B.ka": "absolute", "B.kr": "relative",
        "Sub.k": "auto", "Sub.ka": "absolute", "Sub.kr": "relative",
        "NS.nr": "auto",
    }
    for name, mode in modes.items():
        space, _, ref = name.partition(".")
        assert m._get_object(space)._get_object(
            ref, as_proxy=True).refmode == mode, name
    proxies = bindings(m)
    assert len(proxies) == 6 + 3 * len(SYSTEM)
    assert proxies["shared through an ItemSpace"].refmode == "auto"
    assert proxies["formula ref"].refmode == "auto"
    for label in ("global", "global through a Space",
                  "global through an ItemSpace", "argument") + tuple(
            label for label in proxies if label.startswith("system ")):
        assert proxies[label].refmode is None, label
    for label, proxy in proxies.items():
        assert proxy.refmode in proxy._refmodes + (None,), label


# --------------------------------------------------------------------------
# F2: set_ref validates refmode

@pytest.mark.parametrize("mode", INVALID_MODES)
def test_set_ref_refuses_a_new_reference(refmodel, mode):
    m = refmodel
    with pytest.raises(ValueError, match="refmode must be one of"):
        m.B.set_ref("new", 1, mode)
    assert "new" not in m.B.refs
    assert "new" not in m.Sub.refs


@pytest.mark.parametrize("mode", INVALID_MODES)
def test_set_ref_refuses_and_changes_nothing(refmodel, mode):
    """A refused set_ref on an existing Reference leaves its value, its
    mode, its binding and the computed values as they were."""
    m = refmodel
    k = m.B._get_object("k", as_proxy=True)
    sub_k = m.Sub._get_object("k", as_proxy=True)
    assert m.B.readk() == 2
    nodes = len(m.tracegraph)
    with pytest.raises(ValueError, match="refmode must be one of"):
        m.B.set_ref("k", 99, mode)
    assert m.B._get_object("k", as_proxy=True)._impl is k._impl
    assert m.Sub._get_object("k", as_proxy=True)._impl is sub_k._impl
    assert (k.value, k.refmode) == (2, "auto")
    assert len(m.tracegraph) == nodes
    assert m.B.readk.node().has_value()


@pytest.mark.parametrize("mode", MODES)
def test_set_ref_binds_again_with_a_valid_mode(refmodel, mode):
    """What the test above tells apart: a valid mode binds the Reference
    again, in the Space and in its sub Space, and clears what read it."""
    m = refmodel
    k = m.B._get_object("k", as_proxy=True)
    sub_k = m.Sub._get_object("k", as_proxy=True)
    assert m.B.readk() == 2
    m.B.set_ref("k", 99, mode)
    new = m.B._get_object("k", as_proxy=True)
    assert new._impl is not k._impl
    assert m.Sub._get_object("k", as_proxy=True)._impl is not sub_k._impl
    assert (new.value, new.refmode) == (99, mode)
    assert not m.B.readk.node().has_value()
    assert m.B.readk() == 99


def test_set_ref_checks_the_mode_first(refmodel):
    """The mode is checked before the name: with an invalid mode, a name
    that set_ref refuses, here a member of the class, raises the
    ValueError."""
    m = refmodel
    with pytest.raises(AttributeError, match="'cells' is already defined"):
        m.B.set_ref("cells", 1, "auto")
    with pytest.raises(ValueError, match="refmode must be one of"):
        m.B.set_ref("cells", 1, "sideways")


@pytest.mark.parametrize("mode", MODES)
def test_set_ref_takes_each_mode(refmodel, mode):
    m = refmodel
    m.B.set_ref("new", m.B.readk, mode)
    proxy = m.B._get_object("new", as_proxy=True)
    assert proxy.refmode == mode
    assert m.Sub._get_object("new", as_proxy=True).refmode == mode
    assert proxy.value is m.B.readk


def test_absref_relref(refmodel):
    m = refmodel
    m.B.absref(a1=m.B.readk)
    m.B.relref(r1=m.B.readk)
    assert m.B._get_object("a1", as_proxy=True).refmode == "absolute"
    assert m.B._get_object("r1", as_proxy=True).refmode == "relative"
    assert m.Sub.a1 is m.B.readk
    assert m.Sub.r1 is m.Sub.readk
