"""A cap on the ItemSpaces of an exported model.

What every exported model has, whether or not it was exported with the code
of the cap. ``_mx_sys.py``, the module that is the same in every export,
defines the two errors of the cap, ``ItemDiscardedError`` and
``ItemInUseError``, and gives every Space five members:

* ``_mx_item_cap``, which reads :obj:`None`: the Space has no cap;
* ``_mx_set_item_cap(cap)``, which raises :obj:`RuntimeError`;
* ``_mx_item_order``, which reads :obj:`False`: the order in which the
  ItemSpaces are asked for is not checked;
* ``_mx_set_item_order(order)``, which raises :obj:`RuntimeError`;
* ``_mx_clear_items()``, which deletes every ItemSpace of the Space.

A script written for a model with a cap therefore runs on any export, up to
the point where it sets one. ``_mx_clear_items()`` is of use on its own: an
exported model had only ``del space[args]``, which deletes one ItemSpace.

The code of the cap itself is generated only when the ``Exporter`` is given
``use_item_cap=True``. The switch is internal for now: ``Model.export`` and
``export_model`` do not have it. A model whose parameterized Space has a
Space below it is refused with the switch on. So far the switch gives the
class of a parameterized Space:

* ``_mx_clear()``, which empties the values of the Cells of one object,
  and a generation that ``_mx_clear()`` raises;
* a cap that ``_mx_set_item_cap(cap)`` sets and ``_mx_item_cap`` reads.
  With a cap, the ItemSpaces belong to the thread that asks for them. A
  thread holds no more than the cap, and a key that it does not hold
  reuses the object of the oldest ItemSpace it created;
* a ``_mx_clear_items()`` that, under a cap, discards the ItemSpaces of
  the calling thread. The objects are dropped, not kept for reuse;
* a ``del space[args]`` that does nothing under a cap, for any key. The
  cap bounds the memory, so a script that deletes each ItemSpace after
  use runs unchanged, and the ItemSpace stays until the cap discards it;
* the ordering check, which ``_mx_set_item_order(order)`` sets and
  ``_mx_item_order`` reads, and which is on for every parameter unless it
  is set otherwise. A thread asks for the ItemSpaces of a Space with a cap
  in one direction, and a key that it does not hold has to lie beyond the
  key of the ItemSpace it created last. Otherwise the ItemSpace was
  discarded, or was skipped, and the request raises
  ``ItemDiscardedError`` where it would calculate the ItemSpace again.

Under a cap ``space[args]`` still returns the ItemSpace itself.

The design is in ``devnotes/007-ItemSpaceCapDesign.md``.
"""
import ast
import collections
import importlib
import inspect
import itertools
import pathlib
import pickle
import random
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import modelx as mx
from modelx.export.exporter import Exporter
from test_locked_spaces import import_export
from test_slots import generated_modules


LOCKED = ['P', 'Flat', 'Outer']

# How each package is exported: with and without ``__slots__``, and with
# the Spaces above locked, ``Q`` being the one that is not.
VARIANTS = {
    'slots': {},
    'noslots': {'use_slots': False},
    'locked': {'locked_spaces': LOCKED},
    'locked_noslots': {'use_slots': False, 'locked_spaces': LOCKED},
}

MEMBERS = ['_mx_item_cap', '_mx_set_item_cap', '_mx_item_order',
           '_mx_set_item_order', '_mx_clear_items']


@pytest.fixture(scope='module')
def cap_sample():
    """A model with a Space of each kind. Every formula records its run.

    ``log`` is a Reference of the model, so each exported package has one
    list, which all its Spaces share.
    """
    m = mx.new_model('ItemCap')
    m.log = []

    # one parameter
    p = m.new_space('P', formula='lambda i: None')
    p.new_cells('val', formula='lambda: log.append(("P.val", i)) or 10 * i')
    p.new_cells(
        'at', formula='lambda t: log.append(("P.at", i, t)) or i + t')

    # two parameters, one with a default: the keys are tuples
    q = m.new_space('Q', formula='lambda a, b=2: None')
    q.new_cells(
        'val', formula='lambda: log.append(("Q.val", a, b)) or a * b')

    # no parameters, and a Cells that reads ItemSpaces of another Space
    f = m.new_space('Flat')
    f.new_cells('total', formula=(
        'lambda: log.append(("Flat.total",)) or P[1].val() + P[2].val()'))
    f.P = p

    # a parameterized Space with a child Space and with a parameterized
    # Space nested in it
    o = m.new_space('Outer', formula='lambda k: None')
    o.new_cells(
        'val', formula='lambda: log.append(("Outer.val", k)) or 100 * k')
    c = o.new_space('Child')
    c.new_cells(
        'val', formula='lambda: log.append(("Child.val", k)) or k + 1')
    n = o.new_space('Inner', formula='lambda j: None')
    n.new_cells(
        'val', formula='lambda: log.append(("Inner.val", j)) or 1000 + j')

    yield m
    m.close()


@pytest.fixture
def exported(cap_sample, tmp_path, request):
    """A package of ``cap_sample`` that holds no ItemSpace and no value."""
    variant = request.param
    return import_export(
        cap_sample, tmp_path, 'ItemCap_' + variant, **VARIANTS[variant])


def every_kind_of_space(model):
    """A Space object of each kind, by a label for the failure message."""
    return {
        'a Space with one parameter': model.P,
        'its ItemSpace': model.P[1],
        'a Space with two parameters': model.Q,
        'its ItemSpace, by a tuple': model.Q[1, 2],
        'a Space without parameters': model.Flat,
        'a Space with a child and a nested Space': model.Outer,
        'the child Space': model.Outer.Child,
        'the nested Space': model.Outer.Inner,
        'an ItemSpace with a child and a nested Space': model.Outer[1],
        'the child Space in the ItemSpace': model.Outer[1].Child,
        'the nested Space in the ItemSpace': model.Outer[1].Inner,
        'an ItemSpace of the nested Space': model.Outer[1].Inner[2],
    }


# ---------------------------------------------------------------------------
# The five members

@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_every_space_has_the_members(exported):
    """Each kind of Space answers that it has no cap and no ordering check."""
    for label, space in every_kind_of_space(exported.mx_model).items():
        assert space._mx_item_cap is None, label
        assert space._mx_item_order is False, label

        with pytest.raises(RuntimeError) as cap_error:
            space._mx_set_item_cap(3)
        with pytest.raises(RuntimeError) as order_error:
            space._mx_set_item_order(True)

        # each message names the three reasons a Space can have
        assert 'no cap to set' in str(cap_error.value), label
        assert 'no ordering check to set' in str(order_error.value), label
        for error in (cap_error, order_error):
            for reason in ('it has no parameters', 'it is locked',
                           'exported without the cap code'):
                assert reason in str(error.value), label

        # nothing was set by the attempts
        assert space._mx_item_cap is None, label
        assert space._mx_item_order is False, label


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_members_are_those_of_the_base_class(exported):
    """The export generates none of the members: they are in ``_mx_sys``."""
    base = exported._mx_sys.BaseSpace
    for label, space in every_kind_of_space(exported.mx_model).items():
        for name in MEMBERS:
            assert getattr(type(space), name) is getattr(base, name), (
                label, name)

    for path in generated_modules(pathlib.Path(exported.__file__).parent):
        text = path.read_text(encoding='utf-8')
        for name in MEMBERS + ['ItemDiscardedError', 'ItemInUseError']:
            assert name not in text, (path.name, name)


@pytest.mark.parametrize('value', [None, 1, 3, 0, -1, True, 1.5, 'x'])
@pytest.mark.parametrize('exported', ['slots', 'locked'], indirect=True)
def test_setting_a_cap_raises_whatever_the_value(exported, value):
    """There is no cap to set, so the value is not looked at."""
    for space in (exported.mx_model.P, exported.mx_model.Flat):
        with pytest.raises(RuntimeError, match='no cap to set'):
            space._mx_set_item_cap(value)
        assert space._mx_item_cap is None


@pytest.mark.parametrize(
    'value', [True, False, None, ('i',), 'i', (), ('nope',)])
@pytest.mark.parametrize('exported', ['slots', 'locked'], indirect=True)
def test_setting_the_order_raises_whatever_the_value(exported, value):
    for space in (exported.mx_model.P, exported.mx_model.Flat):
        with pytest.raises(RuntimeError, match='no ordering check to set'):
            space._mx_set_item_order(value)
        assert space._mx_item_order is False


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_cap_and_order_cannot_be_assigned(exported):
    """They are for a script to read. With or without ``__slots__``."""
    for label, space in every_kind_of_space(exported.mx_model).items():
        with pytest.raises(AttributeError):
            space._mx_item_cap = 5
        with pytest.raises(AttributeError):
            space._mx_item_order = True
        assert space._mx_item_cap is None, label
        assert space._mx_item_order is False, label


# ---------------------------------------------------------------------------
# _mx_clear_items()

@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_clear_items_deletes_every_itemspace(exported):
    model = exported.mx_model
    log = model.log

    kept = [model.P[i] for i in (1, 2, 3)]
    assert [s.val() for s in kept] == [10, 20, 30]
    assert kept[0].at(5) == 6
    assert [model.P[i] for i in (1, 2, 3)] == kept      # the same objects
    runs = len(log)

    assert model.P._mx_clear_items() is None

    # none is left: del finds no key
    for i in (1, 2, 3):
        with pytest.raises(KeyError):
            del model.P[i]

    # asked for again, each is created and calculated again
    again = [model.P[i] for i in (1, 2, 3)]
    assert all(new is not old for new, old in zip(again, kept))
    assert [s.val() for s in again] == [10, 20, 30]
    assert log[runs:] == [('P.val', 1), ('P.val', 2), ('P.val', 3)]
    assert [model.P[i] for i in (1, 2, 3)] == again

    # an object that the script kept keeps its values, and still calculates
    runs = len(log)
    assert [s.val() for s in kept] == [10, 20, 30]
    assert kept[0].at(5) == 6
    assert len(log) == runs
    assert kept[0].at(7) == 8
    assert log[runs:] == [('P.at', 1, 7)]


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_clear_items_with_tuple_keys(exported):
    """A Space with two parameters, one of which has a default."""
    model = exported.mx_model

    kept = [model.Q[1], model.Q[1, 2], model.Q[3, 4]]
    assert kept[0] is kept[1]               # the default is applied
    assert [s.val() for s in kept] == [2, 2, 12]

    model.Q._mx_clear_items()

    for key in ((1, 2), (3, 4)):
        with pytest.raises(KeyError):
            del model.Q[key]
    again = [model.Q[1], model.Q[1, 2], model.Q[3, 4]]
    assert again[0] is again[1]
    assert all(new is not old for new, old in zip(again, kept))
    assert [s.val() for s in again] == [2, 2, 12]


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_clear_items_when_there_is_none(exported):
    """Before any ItemSpace exists, and twice in a row."""
    model = exported.mx_model
    assert model.P._mx_clear_items() is None
    assert model.P[1].val() == 10
    model.P._mx_clear_items()
    assert model.P._mx_clear_items() is None
    assert model.P[1].val() == 10
    assert model.log == [('P.val', 1), ('P.val', 1)]


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_clear_items_is_for_one_space(exported):
    """The ItemSpaces of the other Spaces stay, as the same objects."""
    model = exported.mx_model
    q, outer = model.Q[1], model.Outer[1]
    inner = outer.Inner[2]
    assert (q.val(), outer.val(), inner.val()) == (2, 100, 1002)
    model.P[1].val()
    runs = len(model.log)

    model.P._mx_clear_items()

    assert model.Q[1] is q
    assert model.Outer[1] is outer
    assert model.Outer[1].Inner[2] is inner
    assert (q.val(), outer.val(), inner.val()) == (2, 100, 1002)
    assert len(model.log) == runs


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_clear_items_on_a_space_without_parameters(exported):
    """Nothing happens. The values of its Cells are not cleared either."""
    model = exported.mx_model
    assert model.Flat.total() == 30
    child = model.Outer[1].Child
    assert child.val() == 2
    runs = len(model.log)

    assert model.Flat._mx_clear_items() is None
    assert child._mx_clear_items() is None
    assert model.Outer.Child._mx_clear_items() is None

    assert model.Flat.total() == 30
    assert child.val() == 2
    assert model.Outer[1].Child is child
    assert len(model.log) == runs


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_clear_items_keeps_what_was_calculated_from_them(exported):
    """A value that another Cells calculated from the ItemSpaces stays.

    An exported model does not track which value depends on which, so
    this is unlike ``clear_items()`` of modelx. ``del space[args]`` in an
    exported model has always been the same.
    """
    model = exported.mx_model
    assert model.Flat.total() == 30         # from P[1] and P[2]
    runs = len(model.log)

    model.P._mx_clear_items()

    assert model.Flat.total() == 30
    assert len(model.log) == runs


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_clear_items_of_nested_spaces(exported):
    """Each parameterized Space object has its own ItemSpaces."""
    model = exported.mx_model
    one, two = model.Outer[1], model.Outer[2]
    in_one, in_two = one.Inner[5], two.Inner[5]
    in_static = model.Outer.Inner[5]
    assert [s.val() for s in (in_one, in_two, in_static)] == [1005] * 3
    assert (one.Child.val(), two.Child.val()) == (2, 3)

    # the nested Space of one ItemSpace
    one.Inner._mx_clear_items()
    assert one.Inner[5] is not in_one
    assert two.Inner[5] is in_two
    assert model.Outer.Inner[5] is in_static
    assert model.Outer[1] is one and model.Outer[2] is two
    in_one = one.Inner[5]

    # the nested Space that is in no ItemSpace
    model.Outer.Inner._mx_clear_items()
    assert model.Outer.Inner[5] is not in_static
    assert one.Inner[5] is in_one and two.Inner[5] is in_two

    # the outer Space: its ItemSpaces go with all that is in them
    model.Outer._mx_clear_items()
    new_one = model.Outer[1]
    assert new_one is not one
    assert new_one.Child is not one.Child
    assert new_one.Inner[5] is not in_one
    assert (new_one.val(), new_one.Child.val(), new_one.Inner[5].val()) == (
        100, 2, 1005)
    # what the script kept is as it was
    assert one.Inner[5] is in_one
    assert (one.Child.val(), in_one.val(), in_two.val()) == (2, 1005, 1005)


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_clear_items_reaches_every_thread(exported):
    """The ItemSpaces of a Space without a cap are shared by the threads.

    One thread creates an ItemSpace and another deletes them all: it is
    gone for the first thread as well, which then gets a new one.
    """
    model = exported.mx_model
    made = []

    def ask():
        made.append(model.P[7])
        made[-1].val()

    for clear in (False, True, False):
        if clear:
            model.P._mx_clear_items()
        else:
            thread = threading.Thread(target=ask)
            thread.start()
            thread.join(timeout=60)
            assert not thread.is_alive()

    first, second = made
    assert second is not first
    assert model.P[7] is second
    assert (first.val(), second.val()) == (70, 70)
    assert model.log == [('P.val', 7), ('P.val', 7)]


# ---------------------------------------------------------------------------
# The two errors

@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_errors_are_in_mx_sys(exported):
    """A script gets them from the ``_mx_sys`` module of the package."""
    mx_sys = importlib.import_module(exported.__name__ + '._mx_sys')
    assert exported._mx_sys is mx_sys       # loaded with the package

    discarded, in_use = mx_sys.ItemDiscardedError, mx_sys.ItemInUseError
    assert discarded.__bases__ == (LookupError,)
    assert in_use.__bases__ == (RuntimeError,)
    assert discarded.__module__ == in_use.__module__ == mx_sys.__name__

    # not in the namespace of the package, whose names the modeler chooses
    assert not hasattr(exported, 'ItemDiscardedError')
    assert not hasattr(exported, 'ItemInUseError')

    # caught by the base class, with no import, and with the message as it is
    with pytest.raises(LookupError, match=r'^P\[3\] is discarded$'):
        raise discarded('P[3] is discarded')
    with pytest.raises(RuntimeError, match=r'^P\[3\] is in use$'):
        raise in_use('P[3] is in use')


def test_discarded_error_is_a_plain_lookup_error(cap_sample, tmp_path):
    """Not an ``IndexError``, a ``KeyError`` or an ``AttributeError``.

    As an ``IndexError`` it would end ``list(space)`` at the refused key
    with no error, as an ``AttributeError`` it would make ``hasattr``
    answer :obj:`False`, and a ``KeyError`` shows its message in quotes.
    """
    package = import_export(cap_sample, tmp_path, 'ItemCap_bases')
    discarded = package._mx_sys.ItemDiscardedError
    assert not issubclass(discarded, (IndexError, KeyError, AttributeError))
    assert str(discarded('P[3] is discarded')) == 'P[3] is discarded'
    assert not issubclass(package._mx_sys.ItemInUseError, LookupError)


@pytest.mark.parametrize('protocol', range(pickle.HIGHEST_PROTOCOL + 1))
def test_errors_survive_pickling(cap_sample, tmp_path, protocol):
    """As a worker process needs, to hand one to its parent."""
    package = import_export(cap_sample, tmp_path, 'ItemCap_pickle')
    for cls in (package._mx_sys.ItemDiscardedError,
                package._mx_sys.ItemInUseError):
        error = cls('P[3]', 3)
        copy = pickle.loads(pickle.dumps(error, protocol))
        assert type(copy) is cls
        assert copy.args == error.args
        assert str(copy) == str(error)


def test_each_package_has_its_own_errors(cap_sample, tmp_path):
    """So a script that runs several packages catches by the base class."""
    one = import_export(cap_sample, tmp_path, 'ItemCap_one')
    two = import_export(cap_sample, tmp_path, 'ItemCap_two')
    for name, base in (('ItemDiscardedError', LookupError),
                       ('ItemInUseError', RuntimeError)):
        first = getattr(one._mx_sys, name)
        second = getattr(two._mx_sys, name)
        assert first is not second
        assert not issubclass(first, second)
        assert issubclass(first, base) and issubclass(second, base)


# ---------------------------------------------------------------------------
# The switch, and clearing

# With the switch on, with and without ``__slots__``, and with ``L`` locked.
SWITCHED = {
    'on': {'use_item_cap': True},
    'on_noslots': {'use_item_cap': True, 'use_slots': False},
    'on_locked': {'use_item_cap': True, 'locked_spaces': ['L']},
    'on_locked_noslots': {'use_item_cap': True, 'use_slots': False,
                          'locked_spaces': ['L']},
}

# The Space classes of ``switch_sample`` that get the cap code, and those
# that do not. ``L`` gets it unless it is locked.
CAPPED = {'_c_P', '_c_Q', '_c_Empty', '_c_Item'}
NOT_CAPPED = {'_c_Flat', '_c_Box'}


@pytest.fixture(scope='module')
def switch_sample():
    """A model in which no Space is below a parameterized Space.

    It can be exported with the switch on. Every formula of ``P`` records
    its run in ``log``, a Reference of the model.
    """
    m = mx.new_model('ItemCapOn')
    m.log = []

    p = m.new_space('P', formula='lambda i: None')
    p.rate = 0.5
    # a Cells without parameters, two with parameters and one without a cache
    p.new_cells('val', formula='lambda: log.append(("val", i)) or 10 * i')
    p.new_cells('at', formula='lambda t: log.append(("at", i, t)) or i + t')
    p.new_cells('both', formula=(
        'lambda t, u=1: log.append(("both", i, t, u)) or rate * i * t * u'))
    p.new_cells('raw', formula='lambda t: log.append(("raw", i, t)) or i * t')
    p.raw.is_cached = False

    q = m.new_space('Q', formula='lambda a, b=2: None')
    q.new_cells('val', formula='lambda: a * b')

    m.new_space('Empty', formula='lambda n: None')      # it has no Cells

    f = m.new_space('Flat')                             # no parameters
    f.new_cells('one', formula='lambda: 1')

    box = m.new_space('Box')            # no parameters, and a parameterized
    item = box.new_space('Item', formula='lambda n: None')  # Space in it
    item.new_cells('val', formula='lambda: n + 1')

    lk = m.new_space('L', formula='lambda x: None')
    lk.new_cells('val', formula='lambda: 2 * x')

    yield m
    m.close()


@pytest.fixture
def switched(switch_sample, tmp_path, request):
    """A package of ``switch_sample`` exported with the switch on."""
    variant = request.param
    return import_export(
        switch_sample, tmp_path, 'ItemCapOn_' + variant, **SWITCHED[variant])


def space_classes(package):
    """The classes of the generated modules of ``package``, by name."""
    classes = {}
    for path in generated_modules(pathlib.Path(package.__file__).parent):
        for node in ast.parse(path.read_text(encoding='utf-8')).body:
            if isinstance(node, ast.ClassDef):
                classes[node.name] = node
    return classes


def method(class_node, name):
    """The method ``name`` of a class, or :obj:`None`."""
    for node in class_node.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def slots(class_node):
    """The names in ``__slots__`` of a class, or :obj:`None` without it."""
    for node in class_node.body:
        if (isinstance(node, ast.Assign)
                and node.targets[0].id == '__slots__'):
            return list(ast.literal_eval(node.value))
    return None


def test_switch_is_internal():
    """Off by default, and not in ``Model.export`` or ``export_model`` yet.

    The cap is not complete, so only the ``Exporter`` takes the switch. The
    pull request that makes the option public removes the second half.
    """
    param = inspect.signature(Exporter.__init__).parameters['use_item_cap']
    assert param.default is False

    for api in (mx.export_model, mx.core.model.Model.export):
        assert 'use_item_cap' not in inspect.signature(api).parameters


def test_switch_off_generates_nothing(switch_sample, tmp_path):
    """Without the switch the export is what it was, and has no cap code."""
    Exporter(switch_sample, tmp_path / 'default').export()
    Exporter(switch_sample, tmp_path / 'off', use_item_cap=False).export()
    Exporter(switch_sample, tmp_path / 'on', use_item_cap=True).export()

    default = generated_modules(tmp_path / 'default')
    off = generated_modules(tmp_path / 'off')
    on = generated_modules(tmp_path / 'on')
    assert [p.relative_to(tmp_path / 'default') for p in default] == [
        p.relative_to(tmp_path / 'off') for p in off]

    name = re.compile(r'\b(_mx_gen|_mx_clear)\b')
    for one, other in zip(default, off):
        assert one.read_bytes() == other.read_bytes()
        assert not name.search(one.read_text(encoding='utf-8'))
    assert any(name.search(p.read_text(encoding='utf-8')) for p in on)

    # _mx_sys.py is the same whatever the switch
    assert (tmp_path / 'on' / '_mx_sys.py').read_bytes() == (
        tmp_path / 'default' / '_mx_sys.py').read_bytes()


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_which_classes_get_the_cap_code(switched, request):
    """Each parameterized Space class that is not locked, and no other."""
    variant = request.node.callspec.params['switched']
    locked = 'locked' in variant
    expected = CAPPED | (set() if locked else {'_c_L'})
    classes = space_classes(switched)
    assert expected | NOT_CAPPED | {'_c_L'} <= set(classes)

    for name, node in classes.items():
        capped = name in expected
        assert (method(node, '_mx_clear') is not None) is capped, name
        init = ast.unparse(method(node, '__init__'))
        assert ('_self._mx_gen = 0' in init) is capped, name
        if 'noslots' in variant:
            assert slots(node) is None, name
        elif name.startswith('_c_') and name != '_c_ItemCapOn':
            assert ('_mx_gen' in slots(node)) is capped, name

    # the objects agree with the source
    model = switched.mx_model
    for space, capped in ((model.P, True), (model.P[1], True),
                          (model.Q[1], True), (model.Empty[1], True),
                          (model.Box.Item[1], True), (model.L[1], not locked),
                          (model.Flat, False), (model.Box, False)):
        assert hasattr(space, '_mx_clear') is capped
        assert hasattr(space, '_mx_gen') is capped


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_clear_is_made_from_the_cache_variables(switched):
    """It assigns what ``__init__`` assigns to the caches, and nothing else.

    The two are written from one list of statements, so a cache variable
    that a later change adds is cleared as well.
    """
    checked = 0
    for name, node in space_classes(switched).items():
        clear = method(node, '_mx_clear')
        if clear is None:
            continue
        assert [arg.arg for arg in clear.args.args] == ['_self']
        body = [ast.unparse(stmt) for stmt in clear.body]
        assert body[0] == '_self._mx_gen += 1', name

        caches = [
            ast.unparse(stmt) for stmt in method(node, '__init__').body
            if isinstance(stmt, ast.Assign)
            and stmt.targets[0].attr.startswith(('_v_', '_has_'))]
        assert body[1:] == caches, name
        checked += 1

    assert checked >= len(CAPPED)
    # P has a Cells of each kind: no cache variable for the one without a
    # cache, a flag for the one without parameters
    p = [ast.unparse(s) for s in method(
        space_classes(switched)['_c_P'], '_mx_clear').body]
    assert p == ['_self._mx_gen += 1', '_self._v_val = None',
                 '_self._has_val = False', '_self._v_at = {}',
                 '_self._v_both = {}']
    # a class without Cells has only the generation to raise
    empty = method(space_classes(switched)['_c_Empty'], '_mx_clear')
    assert [ast.unparse(s) for s in empty.body] == ['_self._mx_gen += 1']


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_clear_makes_every_cells_calculate_again(switched):
    """A Cells without parameters, with parameters, and without a cache."""
    model = switched.mx_model
    log = model.log
    item = model.P[3]

    def ask():
        return [item.val(), item.at(1), item.at(2), item.both(2),
                item.both(2, 5), item.raw(4)]

    values = ask()
    assert values == [30, 4, 5, 3.0, 15.0, 12]
    runs = list(log)
    assert runs == [('val', 3), ('at', 3, 1), ('at', 3, 2),
                    ('both', 3, 2, 1), ('both', 3, 2, 5), ('raw', 3, 4)]

    # asked again, only the Cells without a cache runs
    assert ask() == values
    assert log[len(runs):] == [('raw', 3, 4)]

    generation = item._mx_gen
    del log[:]
    assert item._mx_clear() is None

    assert item._mx_gen == generation + 1
    assert log == []                        # clearing calculates nothing
    assert ask() == values                  # the same values
    assert log == runs                      # from every formula, run again
    assert ask() == values
    assert log == runs + [('raw', 3, 4)]


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_clear_keeps_the_object_as_it_is(switched):
    """Its argument, its References and its place in its Space stay."""
    model = switched.mx_model
    item = model.P[3]
    item.val()

    item._mx_clear()

    assert item.i == 3
    assert item.rate == 0.5
    assert item.log is model.log
    assert model.P[3] is item
    assert item._space is item and item._parent is model.P
    assert item.val() == 30


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_clear_is_for_one_object(switched):
    """The other ItemSpaces keep their values and their generation."""
    model = switched.mx_model
    one, two = model.P[1], model.P[2]
    assert (one.val(), two.val(), two.at(5)) == (10, 20, 7)
    assert (model.P._mx_gen, one._mx_gen, two._mx_gen) == (0, 0, 0)
    del model.log[:]

    one._mx_clear()
    one._mx_clear()

    assert (model.P._mx_gen, one._mx_gen, two._mx_gen) == (0, 2, 0)
    assert (two.val(), two.at(5)) == (20, 7)
    assert model.log == []
    assert one.val() == 10
    assert model.log == [('val', 1)]


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_clear_of_other_capped_classes(switched):
    """Two parameters, no Cells, and a Space in a Space without parameters."""
    model = switched.mx_model

    q = model.Q[3, 4]
    assert q.val() == 12
    q._mx_clear()
    assert (q._mx_gen, q.a, q.b, q.val()) == (1, 3, 4, 12)

    empty = model.Empty[1]
    empty._mx_clear()
    assert (empty._mx_gen, empty.n) == (1, 1)

    item = model.Box.Item[6]
    assert item.val() == 7
    item._mx_clear()
    assert (item._mx_gen, item.val()) == (1, 7)


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_spaces_without_the_cap_code_are_as_before(switched, request):
    """A Space without parameters and a locked Space have none of it."""
    locked = 'locked' in request.node.callspec.params['switched']
    model = switched.mx_model
    plain = [model.Flat, model.Box] + ([model.L, model.L[4]] if locked else [])
    for space in plain:
        for name in ('_mx_clear', '_mx_gen'):
            with pytest.raises(AttributeError):
                getattr(space, name)
        # and every Space still answers as one without a cap
        assert space._mx_item_cap is None
        with pytest.raises(RuntimeError, match='no cap to set'):
            space._mx_set_item_cap(3)
    assert model.Flat.one() == 1
    assert model.L[4].val() == 8


def test_values_are_the_same_with_the_switch(switch_sample, tmp_path):
    """The switch changes no value, and no object that is returned twice."""
    off = import_export(switch_sample, tmp_path, 'ItemCapOn_values_off')
    on = import_export(switch_sample, tmp_path, 'ItemCapOn_values_on',
                       use_item_cap=True)

    def ask(model):
        p = model.P[2]
        return [p.val(), p.at(3), p.both(4), p.both(4, 2), p.raw(5),
                model.P[2] is p, model.Q[1].val(), model.Q[3, 4].val(),
                model.Flat.one(), model.Box.Item[9].val(), model.L[5].val(),
                list(model.log)]

    assert ask(on.mx_model) == ask(off.mx_model)


# ---------------------------------------------------------------------------
# The Spaces that the cap code does not support yet

def tree_model(name, nested=False, deep=False, plain=False):
    """A model whose parameterized Space ``P`` has a Space below it.

    ``plain`` gives it a child Space without parameters, ``nested`` a
    parameterized child Space, and ``deep`` a parameterized Space below a
    child Space without parameters.
    """
    m = mx.new_model(name)
    p = m.new_space('P', formula='lambda i: None')
    p.new_cells('val', formula='lambda: i')
    if plain or deep:
        child = p.new_space('Child')
        child.new_cells('val', formula='lambda: i + 1')
        if deep:
            child.new_space('Deep', formula='lambda k: None')
    if nested:
        p.new_space('Inner', formula='lambda j: None')
    return m


@pytest.mark.parametrize('kwargs, message', [
    ({'plain': True},
     r"the parameterized Space 'Tree\.P' has the child Space 'Tree\.P\.Child'"
     r".* child Spaces yet"),
    ({'nested': True},
     r"'Tree\.P\.Inner' is a parameterized Space below the parameterized "
     r"Space 'Tree\.P'.* nested ItemSpaces yet"),
    ({'deep': True},
     r"'Tree\.P\.Child\.Deep' is a parameterized Space below the "
     r"parameterized Space 'Tree\.P'.* nested ItemSpaces yet"),
    ({'plain': True, 'nested': True},
     r"'Tree\.P\.Inner' is a parameterized Space below.* nested ItemSpaces"),
], ids=['a child Space', 'a nested Space', 'a nested Space further down',
        'both'])
@pytest.mark.parametrize('use_slots', [True, False])
def test_a_space_below_a_parameterized_space_is_refused(
        tmp_path, kwargs, message, use_slots):
    """With the switch on, and before anything is written."""
    m = tree_model('Tree', **kwargs)
    try:
        with pytest.raises(NotImplementedError, match=message) as error:
            Exporter(m, tmp_path / 'refused', use_slots=use_slots,
                     use_item_cap=True)
        assert str(error.value).startswith('use_item_cap: ')
        assert not (tmp_path / 'refused').exists()

        # without the switch the model is exported as before
        package = import_export(m, tmp_path, 'Tree_off', use_slots=use_slots)
        assert package.mx_model.P[4].val() == 4
    finally:
        m.close()


def test_a_locked_space_is_not_refused(tmp_path):
    """A locked Space has no cap code, so its tree is exported as before."""
    m = tree_model('Tree', plain=True, nested=True)
    q = m.new_space('Q', formula='lambda a: None')      # not locked
    q.new_cells('val', formula='lambda: 3 * a')
    try:
        package = import_export(m, tmp_path, 'Tree_locked',
                                locked_spaces=['P'], use_item_cap=True)
    finally:
        m.close()

    model = package.mx_model
    assert (model.P[4].val(), model.P[4].Child.val()) == (4, 5)
    assert model.P[4].Inner[2] is model.P[4].Inner[2]
    for space in (model.P, model.P[4], model.P[4].Child, model.P[4].Inner):
        assert not hasattr(space, '_mx_clear')
        assert not hasattr(space, '_mx_gen')
    # the Space that is not locked has the cap code
    assert model.Q[2].val() == 6
    model.Q[2]._mx_clear()
    assert model.Q[2]._mx_gen == 1


def test_spaces_below_a_space_without_parameters_are_not_refused(tmp_path):
    """Only a Space below a parameterized Space is in an ItemSpace."""
    m = mx.new_model('Tree')
    top = m.new_space('Top')
    mid = top.new_space('Mid')
    leaf = mid.new_space('Leaf', formula='lambda n: None')
    leaf.new_cells('val', formula='lambda: 2 * n')
    try:
        package = import_export(m, tmp_path, 'Tree_plain', use_item_cap=True)
    finally:
        m.close()

    leaf = package.mx_model.Top.Mid.Leaf
    assert leaf[3].val() == 6
    leaf[3]._mx_clear()
    assert (leaf[3]._mx_gen, leaf[3].val()) == (1, 6)
    assert not hasattr(package.mx_model.Top, '_mx_clear')
    assert not hasattr(package.mx_model.Top.Mid, '_mx_clear')


@pytest.mark.parametrize('locked', [None, LOCKED])
def test_the_sample_of_the_base_members(cap_sample, tmp_path, locked):
    """``cap_sample`` has a nested Space: refused, unless it is locked."""
    if locked is None:
        with pytest.raises(NotImplementedError, match='nested ItemSpaces'):
            Exporter(cap_sample, tmp_path / 'refused', use_item_cap=True)
        assert not (tmp_path / 'refused').exists()
    else:
        package = import_export(cap_sample, tmp_path, 'ItemCap_on_locked',
                                locked_spaces=locked, use_item_cap=True)
        model = package.mx_model
        assert model.Outer[1].Inner[5].val() == 1005
        assert hasattr(model.Q[1], '_mx_clear')         # Q is not locked
        assert not hasattr(model.P[1], '_mx_clear')
        assert not hasattr(model.Outer[1], '_mx_clear')


# ---------------------------------------------------------------------------
# The cap: ItemSpaces that are reused, for each thread

CAPS = [1, 3, 50]       # 50 is more than the number of keys asked for


def thread_record(space):
    """What the calling thread has for ``space``: its ``ThreadItems``."""
    mx_sys = importlib.import_module(type(space).__module__.rsplit(
        '.', 1)[0].split('._m_')[0] + '._mx_sys')
    return mx_sys.thread_items(space._mx_tls)


def held_by_thread(space):
    """The keys the calling thread holds for ``space``, oldest created first.

    The dict of the thread has them in the order they were put in, which
    is the order of creation.
    """
    return list(thread_record(space).held)


class Specification:
    """What a thread holds under a cap: the ``cap`` most recently created
    since ``_mx_clear_items()`` was last called.

    ``ask`` says what the request has to return: the object that holds the
    key, the object that is reused for it, or :obj:`None` for a new
    object. The object that is reused is that of the oldest ItemSpace, when
    the cap is reached.
    """

    def __init__(self, cap):
        self.cap = cap
        self.order = []         # the keys held, oldest created first
        self.objects = {}       # key -> the object that holds it

    def ask(self, key):
        if key in self.objects:
            return 'held', self.objects[key]
        if len(self.order) >= self.cap:
            oldest = self.order.pop(0)
            return 'reused', self.objects.pop(oldest)
        return 'new', None

    def record(self, key, obj):
        if key not in self.objects:
            self.order.append(key)
            self.objects[key] = obj

    def clear(self):
        """``_mx_clear_items()``: every object is dropped."""
        del self.order[:]
        self.objects.clear()


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_capped_classes_have_the_cap_members(switched, request):
    """The fields in ``__init__`` and ``__slots__``, and the six methods."""
    variant = request.node.callspec.params['switched']
    locked = 'locked' in variant
    expected = CAPPED | (set() if locked else {'_c_L'})
    fields = ['_mx_gen', '_mx_cap', '_mx_tls', '_mx_order']
    members = ['_mx_new_item', '_mx_item_cap', '_mx_set_item_cap',
               '_mx_clear_items', '_mx_item_order', '_mx_set_item_order']

    for name, node in space_classes(switched).items():
        capped = name in expected
        defined = [n.name for n in node.body if isinstance(n, ast.FunctionDef)]
        for member in members:
            assert (member in defined) is capped, (name, member)
        # del reads the cap, where the class has the cap code
        delitem = method(node, '__delitem__')
        if delitem is not None:
            assert ('_mx_cap' in ast.unparse(delitem)) is capped, name
        else:
            assert not capped, name
        init = ast.unparse(method(node, '__init__'))
        for field in fields:
            assert (('_self.%s = ' % field) in init) is capped, (name, field)
            if slots(node) is not None:
                assert (field in slots(node)) is capped, (name, field)
        # no field keeps the order of creation: the dict of the thread does
        attributes = {n.attr for n in ast.walk(node)
                      if isinstance(n, ast.Attribute)}
        assert not attributes & {'_mx_key', '_mx_older', '_mx_newer'}, name

    # a class without the cap code answers by the base class
    base = switched._mx_sys.BaseSpace
    model = switched.mx_model
    assert type(model.Flat)._mx_item_cap is base._mx_item_cap
    assert type(model.Flat)._mx_set_item_cap is base._mx_set_item_cap
    assert type(model.Flat)._mx_clear_items is base._mx_clear_items
    assert type(model.Flat)._mx_item_order is base._mx_item_order
    assert type(model.Flat)._mx_set_item_order is base._mx_set_item_order
    assert type(model.P)._mx_item_cap is not base._mx_item_cap
    assert type(model.P)._mx_clear_items is not base._mx_clear_items
    assert type(model.P)._mx_item_order is not base._mx_item_order
    assert type(model.P)._mx_set_item_order is not base._mx_set_item_order

    # every parameter is ordered when an object is made, and the class of
    # a Space with one parameter has the check in its __call__
    assert (model.P._mx_order, model.Q._mx_order) == ((0,), (0, 1))
    classes = space_classes(switched)
    for name, shared in (('_c_P', False), ('_c_Q', True)):
        code = ast.unparse(method(classes[name], '__call__'))
        assert ('_mx_sys.check_item_order' in code) is shared, name
        assert ('_mx_sys.keep_item_order' in code) is shared, name
        assert '_mx_sys.item_discarded' in code or shared, name


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_without_a_cap_the_space_is_as_today(switched):
    """The same objects, kept in the dictionary of the Space, for good."""
    model = switched.mx_model
    space = model.P
    assert space._mx_item_cap is None
    assert space._mx_tls is None                # no per-thread store

    items = [space[i] for i in range(20)]
    assert len(set(map(id, items))) == 20
    assert [space[i] for i in range(20)] == items
    assert [item.val() for item in items] == [10 * i for i in range(20)]
    assert list(space._mx_itemspaces) == list(range(20))

    # del is today's, and a deleted ItemSpace is created again
    del space[3]
    with pytest.raises(KeyError):
        del space[3]
    assert space[3] is not items[3]
    assert space[3].val() == 30

    # two parameters, one with a default
    assert model.Q[1] is model.Q[1, 2]
    assert list(model.Q._mx_itemspaces) == [(1, 2)]


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_without_a_cap_the_dictionary_is_read_once(switched, request):
    """A test of the key followed by a read could fail between the two.

    Another thread can empty the dictionary with ``_mx_clear_items()``, or
    delete the key, between a test for the key and the read of it, which
    then raises ``KeyError``. The path without a cap asks once, with
    ``get``, as the ``__call__`` of a locked Space does.
    """
    locked = 'locked' in request.node.callspec.params['switched']
    expected = CAPPED | (set() if locked else {'_c_L'})
    for name, node in space_classes(switched).items():
        if name not in expected:
            continue
        call = method(node, '__call__')
        reads = [n for n in ast.walk(call)
                 if isinstance(n, ast.Attribute) and n.attr == '_mx_itemspaces'
                 and ast.unparse(n.value) == '_self']
        assert len(reads) == 2, name            # one get and one store
        code = ast.unparse(call)
        assert code.count('_self._mx_itemspaces.get(_mx_key)') == 1, name
        assert code.count('_self._mx_itemspaces[_mx_key] = _mx_root') == 1
        assert ' in _self._mx_itemspaces' not in code, name


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_clear_items_while_other_threads_ask(switched):
    """Without a cap: no error and no wrong value, on any build of Python.

    On a free-threaded build this is where a test of the key followed by a
    read raises ``KeyError``.
    """
    space = switched.mx_model.P
    stop = threading.Event()
    errors = []

    def ask(offset):
        try:
            while not stop.is_set():
                for key in range(offset, offset + 6):
                    assert space[key].val() == 10 * key
        except BaseException as error:      # reported by the main thread
            errors.append(repr(error))
            stop.set()

    threads = [threading.Thread(target=ask, args=(k,)) for k in range(4)]
    for thread in threads:
        thread.start()
    try:
        cleared = 0
        while cleared < 3000 and not stop.is_set():
            space._mx_clear_items()
            cleared += 1
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=60)
    assert errors == []
    assert not any(thread.is_alive() for thread in threads)


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
@pytest.mark.parametrize('value', [0, -1, True, False, 1.5, 2.0, '1', [1]])
def test_set_item_cap_refuses_any_other_value(switched, value):
    """None or a positive integer. A refused value changes nothing."""
    space = switched.mx_model.P
    for cap in (None, 4):
        space._mx_set_item_cap(cap)
        with pytest.raises(ValueError) as error:
            space._mx_set_item_cap(value)
        assert str(error.value) == (
            'the cap must be None or a positive integer, not %r' % (value,))
        assert space._mx_item_cap == cap


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_set_item_cap_stores_the_cap(switched):
    """It is read back, and the per-thread store is made with the first cap."""
    space = switched.mx_model.P
    assert space._mx_set_item_cap(None) is None
    assert (space._mx_item_cap, space._mx_tls) == (None, None)

    assert space._mx_set_item_cap(3) is None
    assert space._mx_item_cap == 3
    store = space._mx_tls
    assert isinstance(store, threading.local)

    for cap in (1, 10 ** 6, None, 2):
        space._mx_set_item_cap(cap=cap)
        assert space._mx_item_cap == cap
        assert space._mx_tls is store           # made once

    # the cap is read and not assigned
    with pytest.raises(AttributeError):
        space._mx_item_cap = 5
    assert space._mx_item_cap == 2

    # each Space has its own
    assert switched.mx_model.Q._mx_item_cap is None
    assert switched.mx_model.Q._mx_tls is None


@pytest.mark.parametrize('cap', CAPS)
@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_cap_holds_the_most_recently_created(switched, cap):
    """Every value is right, with no more objects than the cap.

    The keys go back to one that was discarded, which the ordering check
    refuses. It is off here: the test is of what is held.
    """
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(cap)
    space._mx_set_item_order(False)
    spec = Specification(cap)
    objects = []                # every object the Space returned

    for key in list(range(8)) + [7, 6] + list(range(8, 12)):
        kind, expected = spec.ask(key)
        del model.log[:]
        item = space[key]

        if kind == 'new':
            assert all(item is not obj for obj in objects), key
            objects.append(item)
        else:
            assert item is expected, (key, kind)
        spec.record(key, item)

        # the value is that of the key, and a new or reused ItemSpace
        # calculates it, where one that is held has it
        assert item.i == key
        assert [item.val(), item.at(2)] == [10 * key, key + 2]
        calculated = [] if kind == 'held' else [('val', key), ('at', key, 2)]
        assert model.log == calculated, (key, kind)

        assert held_by_thread(space) == spec.order
        assert len(objects) <= cap

    assert len(objects) == min(cap, 12)
    assert not space._mx_itemspaces         # nothing is in the dictionary


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_the_oldest_created_goes_not_the_least_used(switched):
    """Asking for an ItemSpace that is held does not move it in the order."""
    space = switched.mx_model.P
    space._mx_set_item_cap(3)
    one, two, three = space[1], space[2], space[3]

    assert space[1] is one                  # the oldest is used again
    assert held_by_thread(space) == [1, 2, 3]

    assert space[4] is one                  # and it is still the one that goes
    assert held_by_thread(space) == [2, 3, 4]
    assert space[5] is two
    assert space[6] is three
    assert held_by_thread(space) == [4, 5, 6]


@pytest.mark.parametrize('cap', [1, 7, 64])
@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_a_long_run_discards_in_the_order_of_creation(switched, cap):
    """4,000 new keys, each of which discards the oldest once the cap is met.

    The order is that of the dict of the thread, which rebuilds its table
    many times in such a run. A key that is held is asked for again now
    and then, which must not move it.
    """
    space = switched.mx_model.P
    space._mx_set_item_cap(cap)
    objects = []
    for key in range(4000):
        item = space[key]
        if key < cap:
            objects.append(item)
        else:
            # the object of the key that is cap places back, round and round
            assert item is objects[key % cap], key
        assert item.i == key
        if key % 7 == 0:
            oldest = max(key - cap + 1, 0)
            assert space[oldest].i == oldest            # held: not moved
        if key % 97 == 0 or key >= 3990:
            assert held_by_thread(space) == list(
                range(max(key - cap + 1, 0), key + 1))
            assert item.val() == 10 * key
    assert len(set(map(id, objects))) == cap


@pytest.mark.parametrize('cap', [1, 2, 3, 5, 8])
@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_random_requests_follow_the_specification(switched, cap):
    """2,000 requests for 12 keys, and for the pairs of a second Space.

    The keys come in no order, so the ordering check is off.
    """
    model = switched.mx_model
    rng = random.Random(cap)
    for space, keys, value in (
            (model.P, list(range(12)), lambda item, key: 10 * key),
            (model.Q, [(a, b) for a in range(4) for b in range(3)],
             lambda item, key: key[0] * key[1])):
        space._mx_set_item_cap(cap)
        space._mx_set_item_order(False)
        spec = Specification(cap)
        objects = []
        for _ in range(2000):
            key = rng.choice(keys)
            kind, expected = spec.ask(key)
            item = space[key]
            if kind == 'new':
                assert all(item is not obj for obj in objects)
                objects.append(item)
            else:
                assert item is expected
            spec.record(key, item)
            assert item.val() == value(item, key)
        assert held_by_thread(space) == spec.order
        assert len(objects) == min(cap, len(keys))


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_reuse_clears_rebinds_and_keeps_the_references(switched):
    """The same object, as good as a new one for the new arguments."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(1)

    first = space[1]
    assert [first.val(), first.at(3), first.both(2), first.raw(4)] == [
        10, 4, 1.0, 4]
    del model.log[:]

    second = space[2]
    assert second is first
    assert (second.i, second._mx_gen) == (2, 1)
    assert model.log == []                  # reuse calculates nothing
    # no value of the first key is left
    assert [second.val(), second.at(3), second.both(2), second.raw(4)] == [
        20, 5, 2.0, 8]
    assert model.log == [('val', 2), ('at', 2, 3), ('both', 2, 2, 1),
                         ('raw', 2, 4)]
    # the References are those it was created with
    assert second.rate == 0.5 and second.log is model.log
    assert second._space is second and second._parent is space

    # every parameter is assigned, with the default where none is given
    pairs = model.Q
    pairs._mx_set_item_cap(1)
    item = pairs[3, 4]
    assert (item.a, item.b, item.val()) == (3, 4, 12)
    assert pairs[5] is item
    assert (item.a, item.b, item.val()) == (5, 2, 10)
    assert held_by_thread(pairs) == [(5, 2)]

    # a Space in a Space without parameters
    inner = model.Box.Item
    inner._mx_set_item_cap(1)
    item = inner[6]
    assert item.val() == 7
    assert inner[8] is item and item.val() == 9


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_a_discarded_itemspace_asked_for_again(switched):
    """The ordering check refuses it. Without the check it is calculated."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(2)
    assert [space[i].val() for i in (1, 2, 3)] == [10, 20, 30]
    del model.log[:]

    with pytest.raises(switched._mx_sys.ItemDiscardedError):
        space[1]                            # 1 was discarded for 3
    assert held_by_thread(space) == [2, 3]
    assert model.log == []

    space._mx_set_item_order(False)
    assert space[1].val() == 10
    assert model.log == [('val', 1)]
    assert held_by_thread(space) == [3, 1]


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_reuse_drops_the_itemspaces_made_from_the_object(switched):
    """``P[1][5]`` is kept by the object of ``P[1]``, and goes with it."""
    space = switched.mx_model.P
    space._mx_set_item_cap(1)

    first = space[1]
    assert first._mx_item_cap is None       # it has no cap of its own
    made = first[5]                         # as in modelx, the values of P[5]
    assert (made.i, made.val()) == (5, 50)
    assert first[5] is made

    second = space[2]
    assert second is first
    assert second._mx_itemspaces == {}
    assert second[5] is not made
    assert second[5].val() == 50
    assert made.val() == 50                 # what the script kept answers


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_a_cap_set_later_gives_no_wrong_value(switched):
    """The cap is meant to be set before any ItemSpace exists.

    Nothing refuses a later change. It discards nothing: the ItemSpaces
    made without a cap stay in the dictionary of the Space while a cap is
    set, and are found again when it is removed.
    """
    space = switched.mx_model.P
    kept = [space[i] for i in (1, 2, 3)]
    assert [item.val() for item in kept] == [10, 20, 30]

    space._mx_set_item_cap(2)
    space._mx_set_item_order(False)         # the keys go back below
    assert list(space._mx_itemspaces) == [1, 2, 3]
    capped = [space[i] for i in (1, 2, 3, 4)]
    assert all(item not in kept for item in capped)
    assert [space[i].val() for i in (1, 2, 3, 4, 2)] == [10, 20, 30, 40, 20]
    assert len(held_by_thread(space)) == 2

    space._mx_set_item_cap(None)
    assert [space[i] for i in (1, 2, 3)] == kept
    assert [space[i].val() for i in (1, 2, 3, 4)] == [10, 20, 30, 40]


def raising_model(name):
    """``P[i].total()`` calculates ``at(1)`` and then raises for ``i == 3``."""
    m = mx.new_model(name)
    p = m.new_space('P', formula='lambda i: None')
    p.new_cells('at', formula='lambda t: 100 * i + t')
    p.new_cells('risky', formula='lambda t: 12 // (i - 3) + t')
    p.new_cells('total', formula='lambda: at(1) + risky(2)')
    return m


@pytest.mark.parametrize('cap', [None, 1, 2])
def test_a_formula_that_raises_leaves_the_next_point_right(tmp_path, cap):
    """The values calculated before the error do not reach another key."""
    m = raising_model('Raising')
    try:
        package = import_export(m, tmp_path, 'Raising_on', use_item_cap=True)
    finally:
        m.close()
    space = package.mx_model.P
    space._mx_set_item_cap(cap)

    def expected(i):
        return 100 * i + 1 + 12 // (i - 3) + 2

    assert space[2].total() == expected(2)
    with pytest.raises(ZeroDivisionError):
        space[3].total()
    # the point that raised keeps what it had calculated, and raises again
    assert space[3].at(1) == 301
    with pytest.raises(ZeroDivisionError):
        space[3].total()
    # the next points are right, in the object that raised when cap is 1
    for i in (4, 5, 6):
        assert space[i].total() == expected(i)
        assert space[i].at(1) == 100 * i + 1
    # and the ordering check is where the requests have left it: the point
    # that raised was held, so the check has passed it
    if cap is None:
        assert space[2].total() == expected(2)
    else:
        with pytest.raises(package._mx_sys.ItemDiscardedError):
            space[2]
        space._mx_set_item_order(False)
        assert space[2].total() == expected(2)


# -- threads

N_POINTS, CHUNK = 96, 8


def chunk_total(space, k, seen):
    """The total of one chunk of keys, as the thread that runs it sees it."""
    total = 0.0
    used = seen.setdefault(threading.get_ident(), [])
    for i in range(k * CHUNK, (k + 1) * CHUNK):
        item = space[i]
        if all(item is not obj for obj in used):
            used.append(item)
        assert item.i == i
        total += item.val() * 0.1 + item.both(3) + item.at(2)
        assert space[i] is item             # held: the same object
    return total


@pytest.mark.parametrize('n_threads', [1, 4, 8])
@pytest.mark.parametrize('cap', [1, 3])
@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_each_thread_has_its_own_itemspaces(switched, cap, n_threads):
    """No thread has more than the cap, and the total is the same.

    The chunks are added in their order, so the total does not depend on
    which thread calculated which chunk.
    """
    space = switched.mx_model.P
    space._mx_set_item_cap(cap)             # before the threads start
    seen = {}

    with ThreadPoolExecutor(n_threads) as pool:
        futures = [pool.submit(chunk_total, space, k, seen)
                   for k in range(N_POINTS // CHUNK)]
        total = 0.0
        for future in futures:
            total += future.result(timeout=120)

    expected = 0.0
    for k in range(N_POINTS // CHUNK):
        part = 0.0
        for i in range(k * CHUNK, (k + 1) * CHUNK):
            part += 10 * i * 0.1 + 0.5 * i * 3 * 1 + (i + 2)
        expected += part
    assert total == expected

    assert 1 <= len(seen) <= n_threads
    objects = [obj for used in seen.values() for obj in used]
    assert len(set(map(id, objects))) == len(objects)   # none is shared
    for used in seen.values():
        assert len(used) <= cap
    assert not space._mx_itemspaces


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_two_threads_asking_for_one_key_get_two_objects(switched):
    """With a cap, an ItemSpace belongs to the thread that asks for it."""
    space = switched.mx_model.P
    space._mx_set_item_cap(2)
    mine = space[7]
    theirs = []
    barrier = threading.Barrier(2)

    def ask():
        barrier.wait(timeout=60)
        item = space[7]
        theirs.append((item, item.val(), held_by_thread(space)))

    threads = [threading.Thread(target=ask) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive()

    assert len(theirs) == 2
    objects = [mine] + [item for item, _, _ in theirs]
    assert len(set(map(id, objects))) == 3
    assert [value for _, value, _ in theirs] == [70, 70]
    assert [held for _, _, held in theirs] == [[7], [7]]
    assert held_by_thread(space) == [7]
    assert space[7] is mine and mine.val() == 70


@pytest.mark.parametrize(
    'switched', ['on_locked', 'on_locked_noslots'], indirect=True)
def test_a_locked_space_takes_no_cap(switched):
    """Its ItemSpaces are in its dictionary, for every thread, as today."""
    model = switched.mx_model
    locked = model.L
    assert locked._mx_item_cap is None
    with pytest.raises(RuntimeError, match='no cap to set'):
        locked._mx_set_item_cap(1)
    assert locked._mx_item_cap is None
    assert locked._mx_item_order is False
    with pytest.raises(RuntimeError, match='no ordering check to set'):
        locked._mx_set_item_order(True)
    assert locked._mx_item_order is False

    items = [locked[x] for x in range(6)]
    assert [item.val() for item in items] == [2 * x for x in range(6)]
    assert [locked[x] for x in range(6)] == items
    assert list(locked._mx_itemspaces) == list(range(6))

    theirs = []
    thread = threading.Thread(target=lambda: theirs.append(locked[3]))
    thread.start()
    thread.join(timeout=60)
    assert theirs == [items[3]]             # shared, not one for each thread

    # del and _mx_clear_items() are today's
    del locked[3]
    with pytest.raises(KeyError):
        del locked[3]
    assert locked[3] is not items[3] and locked[3].val() == 6
    assert (type(locked)._mx_clear_items
            is switched._mx_sys.BaseSpace._mx_clear_items)
    assert locked._mx_clear_items() is None
    assert locked._mx_itemspaces == {}
    assert locked[4] is not items[4] and locked[4].val() == 8

    # a Space of the same model that is not locked takes a cap
    model.P._mx_set_item_cap(1)
    assert model.P[1] is model.P[2]
    assert model.P[2].val() == 20


# -- the record of a thread, on its own

def test_thread_items_are_one_for_each_thread(cap_sample, tmp_path):
    mx_sys = import_export(cap_sample, tmp_path, 'ItemCap_store')._mx_sys
    store = threading.local()
    mine = mx_sys.thread_items(store)
    assert isinstance(mine, mx_sys.ThreadItems)
    assert mx_sys.thread_items(store) is mine
    # a plain dict, whose order is the order of creation: no links
    assert type(mine.held) is dict and mine.held == {}
    assert not hasattr(mine, 'first') and not hasattr(mine, 'last')
    # and, beside it, where the thread has got to for the ordering check.
    # Nothing else: the objects that are discarded are not kept
    assert mx_sys.ThreadItems.__slots__ == (
        'held', 'seen', 'high', 'way')
    assert (mine.seen, mine.high, mine.way) == (False, None, 0)

    theirs = []
    thread = threading.Thread(
        target=lambda: theirs.append(mx_sys.thread_items(store)))
    thread.start()
    thread.join(timeout=60)
    assert len(theirs) == 1 and theirs[0] is not mine
    assert mx_sys.thread_items(threading.local()) is not mine


# ---------------------------------------------------------------------------
# del and _mx_clear_items() under a cap

@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_del_under_a_cap_does_nothing(switched):
    """The ItemSpace stays held until the cap discards it in its turn."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(3)
    one, two, three = space[1], space[2], space[3]
    assert [item.val() for item in (one, two, three)] == [10, 20, 30]
    assert two.at(4) == 6
    made = two[9]                           # an ItemSpace made from the object
    assert made.val() == 90
    del model.log[:]

    assert space.__delitem__(2) is None
    del space[2]                            # and as the statement, again
    assert held_by_thread(space) == [1, 2, 3]
    # the ItemSpace is as it was: the object, its values, what was made
    # from it, and its generation
    assert space[2] is two
    assert (two._has_val, two._v_val, two._v_at) == (True, 20, {4: 6})
    assert two[9] is made
    assert [item._mx_gen for item in (one, two, three)] == [0, 0, 0]
    assert [two.val(), two.at(4), made.val()] == [20, 6, 90]
    assert model.log == []                  # nothing is calculated again

    # the cap discards in the order of creation, as without the del
    assert space[4] is one
    assert held_by_thread(space) == [2, 3, 4]
    assert space[5] is two                  # 2 goes in its turn, not before
    assert held_by_thread(space) == [3, 4, 5]
    assert [space[i].val() for i in (3, 4, 5)] == [30, 40, 50]
    assert not space._mx_itemspaces         # nothing is in the dictionary


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_del_under_a_cap_takes_any_key(switched):
    """Held or not, and no error: not even for a key that cannot be one."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(2)
    for i in (1, 2, 3):                     # 1 is discarded for 3
        space[i].val()
    kept = [space[2], space[3]]

    # held, discarded, never created, and no key of this Space at all
    for key in (3, 1, 9, (1, 2), 'x', None, [1]):
        del space[key]
        assert held_by_thread(space) == [2, 3]
    assert [space[2], space[3]] == kept
    assert not space._mx_itemspaces

    # two parameters, with and without the default
    pairs = model.Q
    pairs._mx_set_item_cap(2)
    item = pairs[1]                         # held as (1, 2), by the default
    del pairs[1]
    del pairs[1, 2]
    del pairs[7, 8]
    assert held_by_thread(pairs) == [(1, 2)]
    assert pairs[1, 2] is item and item.val() == 2

    # without a cap it is today's: the key has to exist
    other = model.Box.Item
    assert other[5].val() == 6
    with pytest.raises(KeyError):
        del other[9]
    with pytest.raises(TypeError):
        del other[[1]]
    del other[5]
    assert other._mx_itemspaces == {}


@pytest.mark.parametrize('cap', [1, 3, 1000])
@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_ask_use_del_runs_unchanged_under_a_cap(switched, cap):
    """What lifelib's run scripts do after each point.

    The script needs no change for a cap. Its ``del`` frees nothing there:
    the thread keeps up to the cap of ItemSpaces, where it kept one.
    """
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(cap)

    def run():
        objects = []
        for key in range(40):
            item = space[key]
            if all(item is not obj for obj in objects):
                objects.append(item)
            assert (item.i, item.val(), item.at(1)) == (key, 10 * key, key + 1)
            del space[key]
            assert held_by_thread(space) == list(
                range(max(key - cap + 1, 0), key + 1))
        return objects

    mine = run()
    assert len(mine) == min(cap, 40)
    # every point was calculated once
    assert model.log == [
        entry for key in range(40) for entry in (('val', key), ('at', key, 1))]

    with ThreadPoolExecutor(1) as pool:     # and in a thread of its own
        theirs = pool.submit(run).result(timeout=60)
    assert len(theirs) == min(cap, 40)
    assert all(a is not b for a in theirs for b in mine)


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_clear_items_under_a_cap(switched):
    """Nothing is held after it, and the objects are dropped, not reused."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(3)
    assert space._mx_clear_items() is None  # when the thread holds none
    assert held_by_thread(space) == []

    items = [space[i] for i in (1, 2, 3)]
    assert [item.val() for item in items] == [10, 20, 30]
    assert items[2].at(5) == 8
    made = items[2][6]                      # an ItemSpace made from the object
    assert made.val() == 60
    del model.log[:]

    assert space._mx_clear_items() is None
    assert held_by_thread(space) == []
    # the generation is raised, and an object that the script kept has its
    # values
    assert [item._mx_gen for item in items] == [1, 1, 1]
    assert [item._has_val for item in items] == [True, True, True]
    assert model.log == []                  # the action calculates nothing
    for key in (1, 2, 3):
        del space[key]                      # nothing to do, and no error

    # asked for again, an ItemSpace is calculated again, in a new object
    again = space[3]
    assert all(again is not item for item in items)
    assert (again._mx_gen, again._has_val, again._v_at) == (0, False, {})
    assert again._mx_itemspaces == {}
    assert (again.val(), again.at(5)) == (30, 8)
    assert model.log == [('val', 3), ('at', 3, 5)]
    more = [space[i] for i in (7, 8)]
    assert len(set(map(id, items + [again] + more))) == 6
    assert [item._mx_gen for item in items] == [1, 1, 1]    # left alone
    assert held_by_thread(space) == [3, 7, 8]
    assert [space[i].val() for i in (3, 7, 8)] == [30, 70, 80]
    assert space[9] is again                # the cap is reached: no new object
    assert held_by_thread(space) == [7, 8, 9]

    # twice in a row
    space._mx_clear_items()
    space._mx_clear_items()
    assert held_by_thread(space) == []
    assert not space._mx_itemspaces         # nothing is in the dictionary

    # a Space with two parameters
    pairs = model.Q
    pairs._mx_set_item_cap(2)
    kept = [pairs[1], pairs[3, 4]]
    pairs._mx_clear_items()
    assert held_by_thread(pairs) == []
    assert len(set(map(id, kept + [pairs[5, 6], pairs[1]]))) == 4
    assert [pairs[5, 6].val(), pairs[1].val()] == [30, 2]


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_clear_items_without_a_cap_empties_the_dictionary(switched):
    """As the one of the base class does, for every thread."""
    model = switched.mx_model
    space, pairs = model.P, model.Q
    assert space._mx_clear_items() is None  # when there is none

    kept = [space[i] for i in (1, 2, 3)]
    assert [item.val() for item in kept] == [10, 20, 30]
    kept_pairs = [pairs[1], pairs[3, 4]]
    theirs = []
    thread = threading.Thread(target=lambda: theirs.append(space[7]))
    thread.start()
    thread.join(timeout=60)
    assert list(space._mx_itemspaces) == [1, 2, 3, 7]
    del model.log[:]

    assert space._mx_clear_items() is None
    assert space._mx_itemspaces == {}
    assert space._mx_tls is None            # no per-thread store is made
    for key in (1, 2, 3, 7):
        with pytest.raises(KeyError):
            del space[key]
    # an object that the script kept is as it was
    assert [item._mx_gen for item in kept] == [0, 0, 0]
    assert [item.val() for item in kept] == [10, 20, 30]
    assert model.log == []
    # it is for one Space
    assert [pairs[1], pairs[3, 4]] == kept_pairs

    # asked for again, each is a new object, for the other thread as well
    again = [space[i] for i in (1, 2, 3)]
    assert all(new is not old for new, old in zip(again, kept))
    assert space[7] is not theirs[0]
    assert [item.val() for item in again] == [10, 20, 30]
    assert model.log == [('val', 1), ('val', 2), ('val', 3)]

    pairs._mx_clear_items()
    assert pairs._mx_itemspaces == {}
    assert pairs[1] is not kept_pairs[0] and pairs[1].val() == 2


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_clear_items_when_the_cap_was_changed_later(switched):
    """The cap is meant to be set before any ItemSpace exists.

    Where it was not: under a cap, ``del`` and ``_mx_clear_items()`` leave
    the ItemSpaces that were made without one, and without a cap
    ``_mx_clear_items()`` also discards what the thread holds from a cap.
    """
    space = switched.mx_model.P
    made = [space[i] for i in (1, 2)]       # without a cap
    space._mx_set_item_cap(2)
    held = [space[i] for i in (1, 5)]
    assert all(a is not b for a in held for b in made)

    del space[2]                            # nothing, under a cap
    del space[1]
    assert held_by_thread(space) == [1, 5]
    space._mx_clear_items()
    assert held_by_thread(space) == []
    assert list(space._mx_itemspaces) == [1, 2]     # left alone

    # the objects are not reused
    dropped, held = held, [space[i] for i in (1, 5)]
    assert all(a is not b for a in held for b in dropped)
    space._mx_set_item_cap(None)
    assert [space[i] for i in (1, 2)] == made       # found again
    space._mx_clear_items()
    assert space._mx_itemspaces == {}
    assert held_by_thread(space) == []

    space._mx_set_item_cap(2)
    again = space[1]
    assert all(again is not item for item in made + dropped + held)
    assert again.val() == 10


@pytest.mark.parametrize('cap', [1, 2, 3, 5, 8, 40])
@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_random_requests_and_deletions_follow_the_specification(switched, cap):
    """3,000 steps of asking, ``del`` and ``_mx_clear_items()``.

    ``del`` is among the steps to show that it changes nothing.
    """
    model = switched.mx_model
    rng = random.Random(1000 + cap)
    for space, keys, value in (
            (model.P, list(range(max(12, 2 * cap))), lambda key: 10 * key),
            (model.Q, [(a, b) for a in range(6) for b in range(3)],
             lambda key: key[0] * key[1])):
        space._mx_set_item_cap(cap)
        space._mx_set_item_order(False)     # the keys come in no order
        spec = Specification(cap)
        objects = []
        steps = collections.Counter()
        for _ in range(3000):
            step = rng.random()
            if step < 0.70:
                key = rng.choice(keys)
                kind, expected = spec.ask(key)
                item = space[key]
                if kind == 'new':
                    assert all(item is not obj for obj in objects)
                    objects.append(item)
                else:
                    assert item is expected
                spec.record(key, item)
                assert item.val() == value(key)
                steps[kind] += 1
            elif step < 0.97:
                if spec.order and rng.random() < 0.8:
                    key = rng.choice(spec.order)
                else:
                    key = rng.choice(keys)
                steps['del, held' if key in spec.objects
                      else 'del, not held'] += 1
                del space[key]
            else:
                spec.clear()
                space._mx_clear_items()
                steps['cleared'] += 1
            assert held_by_thread(space) == spec.order
            assert len(objects) <= cap * (steps['cleared'] + 1)
        # every kind of step was taken. An object is reused only where there
        # are more keys than the cap
        kinds = ['held', 'new', 'del, held', 'del, not held', 'cleared']
        if len(keys) > cap:
            kinds.append('reused')
        assert all(steps[kind] > 20 for kind in kinds), steps


# -- threads

def expected_chunk_total(k):
    """What ``chunk_total`` gives for chunk ``k``."""
    part = 0.0
    for i in range(k * CHUNK, (k + 1) * CHUNK):
        part += 10 * i * 0.1 + 0.5 * i * 3 * 1 + (i + 2)
    return part


@pytest.mark.parametrize('n_threads', [1, 4, 8])
@pytest.mark.parametrize('release', ['del', 'clear'])
@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_threads_that_delete_or_clear(switched, release, n_threads):
    """``del`` after each point, or ``_mx_clear_items()`` after each chunk.

    Neither reaches another thread, and the total is the same. ``del``
    leaves the thread what the cap holds, in as many objects.
    ``_mx_clear_items()`` leaves it nothing, so each chunk has its own.
    """
    space = switched.mx_model.P
    space._mx_set_item_cap(3)               # before the threads start
    seen = {}
    chunks = collections.Counter()

    def chunk(k):
        total = 0.0
        used = seen.setdefault(threading.get_ident(), [])
        chunks[threading.get_ident()] += 1
        keys = range(k * CHUNK, (k + 1) * CHUNK)
        for i in keys:
            item = space[i]
            if all(item is not obj for obj in used):
                used.append(item)
            assert item.i == i
            total += item.val() * 0.1 + item.both(3) + item.at(2)
            if release == 'del':
                del space[i]
        if release == 'clear':
            space._mx_clear_items()
            assert held_by_thread(space) == []
        else:
            assert held_by_thread(space) == list(keys)[-3:]
        return total

    with ThreadPoolExecutor(n_threads) as pool:
        futures = [pool.submit(chunk, k) for k in range(N_POINTS // CHUNK)]
        total = 0.0
        for future in futures:
            total += future.result(timeout=120)

    expected = 0.0
    for k in range(N_POINTS // CHUNK):
        expected += expected_chunk_total(k)
    assert total == expected

    assert 1 <= len(seen) <= n_threads
    objects = [obj for used in seen.values() for obj in used]
    assert len(set(map(id, objects))) == len(objects)   # none is shared
    for ident, used in seen.items():        # a chunk fills the cap
        assert len(used) == 3 * (chunks[ident] if release == 'clear' else 1)
    assert not space._mx_itemspaces


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_clear_items_is_for_the_calling_thread(switched):
    """Another thread's ItemSpaces are not touched, by it or by ``del``."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(4)
    mine = [space[i] for i in (1, 2, 3)]
    assert [item.val() for item in mine] == [10, 20, 30]

    def delete(key):
        del space[key]
        return held_by_thread(space)

    with ThreadPoolExecutor(1) as pool:     # one other thread, kept alive
        def other(function, *args):
            return pool.submit(function, *args).result(timeout=60)

        # del in a thread that holds nothing: nothing, and no error
        assert other(delete, 1) == []
        assert held_by_thread(space) == [1, 2, 3]

        # the other thread has its own, which its del leaves as well
        theirs = other(lambda: [space[i] for i in (1, 2, 3)])
        assert all(a is not b for a in theirs for b in mine)
        assert other(lambda: [item.val() for item in theirs]) == [10, 20, 30]
        assert other(delete, 1) == [1, 2, 3]
        assert [space[i] for i in (1, 2, 3)] == mine
        del model.log[:]

        # this thread discards all of its own
        space._mx_clear_items()
        assert held_by_thread(space) == []
        assert other(held_by_thread, space) == [1, 2, 3]
        assert other(lambda: [space[i] for i in (1, 2, 3)]) == theirs
        assert other(lambda: [item.val() for item in theirs]) == [10, 20, 30]
        assert model.log == []              # nothing was calculated again

        # the other thread discards all of its own
        again = [space[i] for i in (5, 6)]
        assert other(space._mx_clear_items) is None
        assert other(held_by_thread, space) == []
        assert held_by_thread(space) == [5, 6]
        assert [space[i] for i in (5, 6)] == again


# ---------------------------------------------------------------------------
# The ordering check, and its setting

@pytest.fixture(scope='module')
def order_sample():
    """Spaces with one, two and three parameters. ``val()`` gives the key."""
    m = mx.new_model('ItemOrder')
    m.log = []

    one = m.new_space('One', formula='lambda i: None')
    one.new_cells('val', formula='lambda: log.append((i,)) or (i,)')
    two = m.new_space('Two', formula='lambda a, b: None')
    two.new_cells('val', formula='lambda: log.append((a, b)) or (a, b)')
    three = m.new_space('Three', formula='lambda a, b, c: None')
    three.new_cells(
        'val', formula='lambda: log.append((a, b, c)) or (a, b, c)')
    # the Space of the design note, with a default for its second parameter
    inner = m.new_space('Inner', formula='lambda t0, shock=0: None')
    inner.new_cells('val', formula=(
        'lambda: log.append((t0, shock)) or (t0, shock)'))

    yield m
    m.close()


ORDERED = {
    'on': {'use_item_cap': True},
    'on_noslots': {'use_item_cap': True, 'use_slots': False},
}

PARAMETERS = {'One': ('i',), 'Two': ('a', 'b'), 'Three': ('a', 'b', 'c'),
              'Inner': ('t0', 'shock')}


@pytest.fixture
def ordered(order_sample, tmp_path, request):
    """A package of ``order_sample``, exported with the switch on."""
    variant = getattr(request, 'param', 'on')
    return import_export(
        order_sample, tmp_path, 'ItemOrder_' + variant, **ORDERED[variant])


def ask(space, key):
    """The ItemSpace of ``key``, a tuple of all the arguments."""
    return space[key[0]] if len(key) == 1 else space[key]


def runs_like_nested_loops(parts):
    """Whether tuples come as nested loops would give them.

    The first position is the outermost loop. A loop runs one way, which
    its first step sets, and starts again, to run either way, when a loop
    outside it moves. A loop may stand still.
    """
    if not parts or not parts[0]:
        return True
    firsts = [part[0] for part in parts]
    steps = {a < b for a, b in zip(firsts, firsts[1:]) if a != b}
    if len(steps) > 1:
        return False                    # it turned round
    start = 0
    for end in range(1, len(parts) + 1):
        if end == len(parts) or parts[end][0] != parts[start][0]:
            if not runs_like_nested_loops(
                    [part[1:] for part in parts[start:end]]):
                return False
            start = end
    return True


class OrderSpecification:
    """What the ordering check has to say, judged from the whole sequence.

    It remembers every key that was created since ``_mx_clear_items()``,
    which is what the check is there to avoid. A key that is not held is
    accepted if the ordered arguments of all the keys, in the order they
    were created, run like nested loops. Where every parameter is ordered,
    it must not have been created before either. Where some parameter is
    not, it may have been, and is then calculated again.
    """

    def __init__(self, cap, positions):
        self.cap = cap
        self.positions = positions      # of the ordered parameters
        self.created = []               # every key, a tuple of arguments
        self.held = []                  # those of them that are held

    def accepts(self, key):
        if key in self.held or not self.positions:
            return True
        if len(self.positions) == len(key) and key in self.created:
            return False
        return runs_like_nested_loops([
            tuple(k[p] for p in self.positions)
            for k in self.created + [key]])

    def record(self, key):
        if key not in self.held:
            self.created.append(key)
            self.held.append(key)
            del self.held[:-self.cap]


def test_the_specification_of_nested_loops():
    """The helper that the tests below judge by."""
    def runs(*parts):
        return runs_like_nested_loops([
            part if isinstance(part, tuple) else (part,) for part in parts])

    assert runs() and runs(1) and runs(1, 1, 1)
    assert runs(1, 2, 5) and runs(5, 2, 1) and runs(1, 1, 2, 2)
    assert not runs(1, 2, 1) and not runs(5, 3, 4) and not runs(1, 2, 2, 1)
    # an inner loop starts again, either way, when the outer one moves
    assert runs((0, 0), (0, 1), (1, 5), (1, 3), (2, 9))
    assert not runs((0, 0), (0, 1), (0, 0))
    assert not runs((0, 0), (1, 0), (0, 1))
    assert runs((0, 1, 1), (0, 1, 0), (0, 2, 5), (0, 2, 7), (1, 0, 3))
    assert not runs((0, 1, 1), (0, 2, 5), (0, 1, 2))


# What the sequences below are run on: the Space, the cap, and the length
# of the sequences. Every order of the parameters is set in turn, and with
# two values for each parameter the sequences have every key there is.
SEQUENCES = [('One', 1, 7), ('One', 2, 7), ('One', 3, 7),
             ('Two', 1, 7), ('Two', 2, 7), ('Three', 1, 4), ('Three', 2, 4)]


def orders_of(names):
    """Every order that can be set: every arrangement of some parameters."""
    return [order for n in range(1, len(names) + 1)
            for order in itertools.permutations(names, n)]


@pytest.mark.parametrize('name, cap, length', SEQUENCES)
def test_every_short_sequence_follows_the_specification(
        ordered, name, cap, length):
    """Every sequence of requests, for every order of the parameters.

    Each request is accepted or refused as the specification says, which
    judges it from all the keys before it. A refused request changes
    nothing: the requests after it are judged as if it had not been made.
    """
    space = getattr(ordered.mx_model, name)
    discarded = ordered._mx_sys.ItemDiscardedError
    names = PARAMETERS[name]
    values = range(4) if len(names) == 1 else range(2)
    keys = list(itertools.product(values, repeat=len(names)))
    space._mx_set_item_cap(cap)

    outcomes = collections.Counter()
    for order in orders_of(names):
        space._mx_set_item_order(order)
        assert space._mx_item_order == order
        positions = tuple(names.index(n) for n in order)
        for sequence in itertools.product(keys, repeat=length):
            space._mx_clear_items()
            spec = OrderSpecification(cap, positions)
            for step, key in enumerate(sequence):
                expected = spec.accepts(key)
                try:
                    item = ask(space, key)
                except discarded:
                    assert not expected, (order, sequence, step)
                    outcomes['refused'] += 1
                else:
                    assert expected, (order, sequence, step)
                    outcomes['held' if key in spec.held else 'new'] += 1
                    spec.record(key)
                    assert tuple(
                        getattr(item, n) for n in names) == key
            assert held_by_thread(space) == [
                key[0] if len(names) == 1 else key for key in spec.held]
    # every outcome came, many times
    assert min(outcomes[k] for k in ('refused', 'held', 'new')) > 1000


@pytest.mark.parametrize('ordered', list(ORDERED), indirect=True)
def test_random_requests_follow_the_order_specification(ordered):
    """Longer runs with more keys, caps from 1 to 5, and every setting.

    Most requests go on as nested loops would, and the others ask for any
    key. No ItemSpace is calculated twice between two calls of
    ``_mx_clear_items()`` while every parameter is ordered, and none is
    calculated that is held.
    """
    model = ordered.mx_model
    discarded = ordered._mx_sys.ItemDiscardedError
    rng = random.Random(46)
    outcomes = collections.Counter()

    for name in ('One', 'Two', 'Three'):
        space = getattr(model, name)
        names = PARAMETERS[name]
        keys = list(itertools.product(range(5 - len(names)),
                                      repeat=len(names)))
        for _ in range(60):
            cap = rng.choice([1, 2, 3, 5])
            order = rng.choice([True, False] + orders_of(names))
            space._mx_set_item_cap(cap)
            space._mx_set_item_order(order)
            space._mx_clear_items()
            shown = space._mx_item_order
            assert shown == (names if order is True else order)
            positions = tuple(names.index(n) for n in shown or ())
            spec = OrderSpecification(cap, positions)

            for _ in range(60):
                accepted = [key for key in keys
                            if spec.accepts(key) and key not in spec.held]
                if accepted and rng.random() < 0.75:
                    key = rng.choice(accepted)
                else:
                    key = rng.choice(keys)
                expected, held = spec.accepts(key), key in spec.held
                del model.log[:]
                try:
                    item = ask(space, key)
                except discarded:
                    assert not expected, (name, order, spec.created, key)
                    outcomes['refused'] += 1
                    continue
                assert expected, (name, order, spec.created, key)
                assert item.val() == key
                # calculated now, unless it is held and has its value
                assert model.log == ([] if held else [key])
                if not held and key in spec.created:
                    assert len(positions) < len(names)
                    outcomes['again'] += 1
                spec.record(key)
                outcomes['held' if held else 'new'] += 1
            assert len(held_by_thread(space)) == len(spec.held)
    assert min(outcomes[k] for k in ('refused', 'held', 'new')) > 500
    assert outcomes['again'] > 100


# The runs of ``Inner[t0, shock]`` under a cap of 2, after section 10.14 of
# the design note: the order that is set, the keys in the order they are
# asked for, and the request that is refused, if one is.
INNER_RUNS = {
    't0 outer, both upwards': (
        True, [(0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (2, 0)], None),
    't0 outer and downwards': (
        True, [(3, 0), (3, 1), (2, 0), (2, 1), (1, 0)], None),
    't0 upwards, shock downwards': (
        True, [(0, 2), (0, 1), (0, 0), (1, 2), (1, 1), (2, 2)], None),
    'shock changes its way each time t0 moves': (
        True, [(0, 0), (0, 1), (0, 2), (1, 2), (1, 1), (1, 0), (2, 0),
               (2, 1)], None),
    'shock outer, as declared': (
        True, [(0, 0), (1, 0), (2, 0), (3, 0), (0, 1)], 4),
    'shock outer, and named so': (
        ('shock', 't0'), [(0, 0), (1, 0), (2, 0), (3, 0), (0, 1), (1, 1),
                          (0, 2)], None),
    'shock outer and t0 downwards': (
        ('shock', 't0'), [(3, 0), (2, 0), (1, 0), (3, 1), (2, 1)], None),
    'shock alone is ordered': (
        ('shock',), [(0, 0), (3, 0), (1, 0), (2, 0), (9, 1), (0, 1)], None),
    'back to a t0 that was left': (
        True, [(0, 0), (1, 0), (2, 0), (1, 1)], 3),
    'back to a shock that was left': (
        True, [(0, 0), (0, 1), (0, 2), (0, 3), (0, 1)], 4),
    'the other way after two steps': (
        True, [(5, 0), (3, 0), (4, 0)], 2),
    'a key again, among those that agree on the order': (
        ('shock',), [(0, 0), (3, 0), (1, 0), (0, 0), (3, 0)], None),
    'back to a shock that was left, with t0 not ordered': (
        ('shock',), [(0, 0), (3, 0), (0, 1), (5, 0)], 3),
    'no check': (
        False, [(2, 2), (0, 0), (2, 2), (1, 5), (0, 0)], None),
}


@pytest.mark.parametrize('run', list(INNER_RUNS))
@pytest.mark.parametrize('ordered', list(ORDERED), indirect=True)
def test_several_parameters_run_like_nested_loops(ordered, run):
    order, keys, refused = INNER_RUNS[run]
    model = ordered.mx_model
    space = model.Inner
    space._mx_set_item_cap(2)
    space._mx_set_item_order(order)

    for step, key in enumerate(keys):
        if step == refused:
            with pytest.raises(ordered._mx_sys.ItemDiscardedError) as error:
                space[key]
            last = keys[step - 1]
            assert str(error.value) == (
                'Inner[%d, %d] is discarded or was skipped: this thread '
                'has moved on to [%d, %d]' % (key + last))
            assert held_by_thread(space) == keys[step - 2:step]
        else:
            assert space[key].val() == key
    assert refused is None or refused == len(keys) - 1
    # each ItemSpace was calculated once, where every parameter is ordered
    if order is True or len(order or ()) == 2:
        assert len(set(model.log)) == len(model.log)


@pytest.mark.parametrize('ordered', list(ORDERED), indirect=True)
def test_one_parameter_runs_one_way(ordered):
    """The second key sets the direction, until everything is discarded."""
    model = ordered.mx_model
    space = model.One
    discarded = ordered._mx_sys.ItemDiscardedError
    space._mx_set_item_cap(1)

    assert [space[i].val() for i in (1, 2, 3)] == [(1,), (2,), (3,)]
    with pytest.raises(discarded) as error:
        space[2]
    assert str(error.value) == (
        'One[2] is discarded or was skipped: this thread has moved on '
        'to [3]')
    # the refusal has changed nothing: 3 is held, and the thread goes on
    assert held_by_thread(space) == [3]
    assert space[3].val() == (3,)
    assert space[5].val() == (5,)
    with pytest.raises(discarded):          # skipped, not discarded
        space[4]
    assert model.log == [(1,), (2,), (3,), (5,)]

    # downwards, when the second key lies below the first
    space._mx_clear_items()
    assert [space[i].val() for i in (5, 3)] == [(5,), (3,)]
    with pytest.raises(discarded):
        space[4]
    assert space[2].val() == (2,)
    with pytest.raises(discarded):
        space[9]

    # with a larger cap, what is held is found whichever way it lies
    space._mx_clear_items()
    space._mx_set_item_cap(3)
    for i in (1, 2, 3, 4):
        space[i].val()
    assert held_by_thread(space) == [2, 3, 4]
    assert [space[i].val() for i in (3, 2, 4, 2)] == [(3,), (2,), (4,), (2,)]
    with pytest.raises(discarded):
        space[1]
    assert space[5].val() == (5,)


@pytest.mark.parametrize('ordered', list(ORDERED), indirect=True)
def test_the_order_setting(ordered):
    """True, False or a tuple of names. It is read back as names."""
    model = ordered.mx_model
    one, two, three = model.One, model.Two, model.Three

    # every parameter, in the declared order, before anything is set
    assert one._mx_item_order == ('i',)
    assert two._mx_item_order == ('a', 'b')
    assert three._mx_item_order == ('a', 'b', 'c')

    for order, shown in ((False, False), (True, ('a', 'b')),
                         (('b',), ('b',)), (['b', 'a'], ('b', 'a')),
                         (('a', 'b'), ('a', 'b')), (iter(['a']), ('a',))):
        assert two._mx_set_item_order(order) is None
        assert two._mx_item_order == shown
        assert type(shown) is bool or type(two._mx_item_order) is tuple
    assert one._mx_set_item_order(('i',)) is None
    assert one._mx_item_order == ('i',)
    three._mx_set_item_order(order=('c', 'a'))
    assert three._mx_item_order == ('c', 'a')
    assert three._mx_order == (2, 0)        # kept as positions

    # the setting is read and not assigned
    with pytest.raises(AttributeError):
        two._mx_item_order = False
    assert two._mx_item_order == ('a',)

    # each Space has its own, and no per-thread store is made for it
    assert one._mx_item_order == ('i',)
    assert (one._mx_tls, two._mx_tls, three._mx_tls) == (None, None, None)
    assert (two._mx_item_cap, three._mx_item_cap) == (None, None)


@pytest.mark.parametrize('value', [
    'a', 'ab', (), [], ('a', 'a'), ('x',), ('a', 'x'), ('a', 1), 1, 0, None,
    2.5, ('a', 'b', 'a'), (('a', 'b'),), ([],)])
def test_set_item_order_refuses_any_other_value(ordered, value):
    """A bare string too, although it holds the name. Nothing changes."""
    space = ordered.mx_model.Two
    for order, shown in ((True, ('a', 'b')), (('b',), ('b',)),
                         (False, False)):
        space._mx_set_item_order(order)
        with pytest.raises(ValueError) as error:
            space._mx_set_item_order(value)
        assert str(error.value) == (
            "the order must be True, False or a tuple of parameters out of "
            "('a', 'b'), not %r" % (value,))
        assert space._mx_item_order == shown
    # a Space with one parameter refuses its name alone as well
    with pytest.raises(ValueError):
        ordered.mx_model.One._mx_set_item_order('i')


@pytest.mark.parametrize('ordered', list(ORDERED), indirect=True)
def test_without_the_check_an_itemspace_is_calculated_again(ordered):
    """Any key is accepted, and nothing is kept for the check."""
    model = ordered.mx_model
    space = model.One
    space._mx_set_item_cap(1)
    space._mx_set_item_order(False)

    keys = [3, 1, 2, 1, 'a', 3, None, 3]
    assert [space[key].val() for key in keys] == [(key,) for key in keys]
    assert model.log == [(key,) for key in keys]
    record = thread_record(space)
    assert (record.seen, record.high, record.way) == (False, None, 0)

    pairs = model.Two
    pairs._mx_set_item_cap(1)
    pairs._mx_set_item_order(False)
    keys = [(1, 1), (0, 0), (1, 1), ('x', 0), (0, 0)]
    assert [pairs[key].val() for key in keys] == keys
    record = thread_record(pairs)
    assert (record.seen, record.high, record.way) == (False, None, 0)


@pytest.mark.parametrize('ordered', list(ORDERED), indirect=True)
def test_without_a_cap_the_check_does_nothing(ordered):
    """The setting can be made beforehand, and is there when a cap is set."""
    model = ordered.mx_model
    space = model.One
    assert space._mx_item_order == ('i',)
    items = [space[i] for i in (3, 1, 2, 1, 3)]
    assert items[1] is items[3] and items[0] is items[4]
    assert list(space._mx_itemspaces) == [3, 1, 2]
    assert space._mx_tls is None

    pairs = model.Two
    pairs._mx_set_item_order(('b',))
    assert [pairs[key].val() for key in ((0, 1), (0, 0), (0, 1))] == [
        (0, 1), (0, 0), (0, 1)]
    pairs._mx_set_item_cap(1)
    assert pairs._mx_item_order == ('b',)
    assert pairs[5, 1].val() == (5, 1)
    assert pairs[3, 1].val() == (3, 1)      # a is not ordered
    assert pairs[0, 2].val() == (0, 2)
    with pytest.raises(ordered._mx_sys.ItemDiscardedError):
        pairs[9, 1]


@pytest.mark.parametrize('ordered', list(ORDERED), indirect=True)
def test_clear_items_starts_the_check_afresh(ordered):
    """And ``del`` changes nothing for the check."""
    model = ordered.mx_model
    space = model.One
    discarded = ordered._mx_sys.ItemDiscardedError
    space._mx_set_item_cap(2)

    for i in (1, 2, 3):
        space[i].val()
    del space[3]                            # held, as before
    del space[1]                            # discarded, as before
    assert space[3].val() == (3,)
    with pytest.raises(discarded):
        space[1]
    with pytest.raises(discarded):
        space[2.5]

    space._mx_clear_items()
    # any key, and either way from it
    assert [space[i].val() for i in (2, 1, 0)] == [(2,), (1,), (0,)]
    with pytest.raises(discarded):
        space[2]
    space._mx_clear_items()
    assert [space[i].val() for i in (2, 3)] == [(2,), (3,)]
    record = thread_record(space)
    assert (record.seen, record.high, record.way) == (True, 3, 1)
    space._mx_clear_items()
    assert (record.seen, record.way) == (False, 0)

    # a Space with several parameters, where some are not ordered
    three = model.Three
    three._mx_set_item_cap(1)
    three._mx_set_item_order(('b',))
    for key in ((0, 1, 0), (5, 1, 5), (0, 2, 0)):
        three[key].val()
    with pytest.raises(discarded):
        three[0, 1, 0]
    record = thread_record(three)
    assert (record.seen, record.high) == (True, (0, 2, 0))
    three._mx_clear_items()
    assert (record.seen, record.way) == (False, 0)
    assert three[0, 1, 0].val() == (0, 1, 0)
    assert three[0, 0, 0].val() == (0, 0, 0)    # downwards now


@pytest.mark.parametrize('ordered', list(ORDERED), indirect=True)
def test_arguments_that_cannot_be_compared(ordered):
    """``TypeError`` that names the Space and the arguments."""
    model = ordered.mx_model
    space = model.One
    space._mx_set_item_cap(1)

    assert space[1].val() == (1,)
    with pytest.raises(TypeError) as error:
        space['a']
    message = str(error.value)
    assert message.startswith(
        "One['a'] cannot be compared with [1], which this thread has moved "
        "on to: ")
    assert "not supported between instances of 'str' and 'int'" in message
    assert message.endswith(
        "has to be left out of the order, with _mx_set_item_order()")
    assert not isinstance(error.value, LookupError)
    # nothing has changed, and the thread goes on
    assert held_by_thread(space) == [1]
    assert space[2].val() == (2,)

    pairs = model.Two
    pairs._mx_set_item_cap(1)
    assert pairs[0, 1].val() == (0, 1)
    with pytest.raises(TypeError) as error:
        pairs[0, 'x']
    assert str(error.value).startswith(
        "Two[0, 'x'] cannot be compared with [0, 1], which this thread has "
        "moved on to: ")
    assert held_by_thread(pairs) == [(0, 1)]
    # with that parameter left out of the order, its arguments are free
    pairs._mx_clear_items()
    pairs._mx_set_item_order(('a',))
    assert [pairs[key].val() for key in ((0, 1), (0, 'x'), (1, None))] == [
        (0, 1), (0, 'x'), (1, None)]

    # strings and tuples have an order of their own
    space._mx_clear_items()
    assert [space[key].val() for key in ('a', 'b')] == [('a',), ('b',)]
    with pytest.raises(ordered._mx_sys.ItemDiscardedError):
        space['aa']
    space._mx_clear_items()
    assert space[(1, 2)].val() == ((1, 2),)
    assert space[(1, 1)].val() == ((1, 1),)
    with pytest.raises(ordered._mx_sys.ItemDiscardedError) as error:
        space[(1, 3)]
    assert str(error.value) == (
        'One[(1, 3)] is discarded or was skipped: this thread has moved '
        'on to [(1, 1)]')


def test_a_key_that_is_neither_above_nor_below(ordered):
    """It does not lie beyond the last key, so it is refused.

    With ``del`` doing nothing under a cap, the last key is always held,
    and a key that is not held never equals it. What is left of the case
    is a key that is neither greater nor smaller, such as a NaN.
    """
    model = ordered.mx_model
    space = model.One
    discarded = ordered._mx_sys.ItemDiscardedError
    space._mx_set_item_cap(1)
    nan = float('nan')

    assert space[1].val() == (1,)
    with pytest.raises(discarded):
        space[nan]
    assert held_by_thread(space) == [1]
    assert space[2].val() == (2,)

    # as the first key it is accepted, and then nothing lies beyond it
    space._mx_clear_items()
    first = space[nan]
    assert space[nan] is first              # held: the same object as key
    with pytest.raises(discarded):
        space[float('nan')]
    with pytest.raises(discarded):
        space[3]

    pairs = model.Two
    pairs._mx_set_item_cap(1)
    assert pairs[0, 1].val() == (0, 1)
    with pytest.raises(discarded):
        pairs[0, nan]
    assert pairs[1, nan].val()[0] == 1      # the outer loop has moved

    # and a key that equals the last one and is still not found. No
    # ordinary key does that: these are equal to anything, each with a
    # hash of its own
    class Same:
        __hash__ = object.__hash__

        def __eq__(self, other):
            return True

        def __lt__(self, other):
            return False

        __gt__ = __lt__

    for space, keys in ((model.One, (Same(), Same())),
                        (pairs, ((Same(), Same()), (Same(), Same())))):
        space._mx_clear_items()
        first = space[keys[0]]
        assert space[keys[0]] is first
        with pytest.raises(discarded):
            space[keys[1]]
        assert len(held_by_thread(space)) == 1


def test_keys_of_numpy_integers(ordered):
    """Arguments that are compared with a NumPy result, not a bool."""
    np = pytest.importorskip('numpy')
    model = ordered.mx_model
    space = model.One
    discarded = ordered._mx_sys.ItemDiscardedError
    space._mx_set_item_cap(1)

    ids = np.array([3, 5, 9], dtype=np.int64)
    assert [space[i].val() for i in ids] == [(3,), (5,), (9,)]
    with pytest.raises(discarded):
        space[ids[1]]
    assert space[9] is space[ids[2]]        # held, by an equal key

    pairs = model.Two
    pairs._mx_set_item_cap(1)
    grid = np.array([[0, 2], [0, 1], [1, 7]])
    assert [pairs[a, b].val() for a, b in grid] == [(0, 2), (0, 1), (1, 7)]
    with pytest.raises(discarded):
        pairs[grid[0][0], grid[0][1]]


@pytest.mark.parametrize('ordered', list(ORDERED), indirect=True)
def test_each_thread_has_its_own_order(ordered):
    """Two threads in opposite directions, under one setting."""
    model = ordered.mx_model
    space = model.One
    discarded = ordered._mx_sys.ItemDiscardedError
    space._mx_set_item_cap(2)

    def refused(key):
        try:
            space[key]
        except discarded as error:
            return str(error)
        return None

    with ThreadPoolExecutor(1) as pool:     # one other thread, kept alive
        def other(function, *args):
            return pool.submit(function, *args).result(timeout=60)

        # this thread goes upwards and the other downwards, turn by turn
        for mine, theirs in zip((1, 2, 3, 4), (9, 8, 7, 6)):
            assert space[mine].val() == (mine,)
            assert other(lambda key=theirs: space[key].val()) == (theirs,)
        assert held_by_thread(space) == [3, 4]
        assert other(held_by_thread, space) == [7, 6]

        # a thread finds only the ItemSpaces that it holds itself: it makes
        # its own for a key beyond its last one, and is refused otherwise
        assert space[7].val() == (7,)
        assert other(lambda: space[7]) is not space[7]
        assert refused(6) == (
            'One[6] is discarded or was skipped: this thread has moved on '
            'to [7]')
        assert other(refused, 8) == (
            'One[8] is discarded or was skipped: this thread has moved on '
            'to [6]')
        assert other(lambda: space[4].val()) == (4,)

        # _mx_clear_items() starts the check afresh for its own thread
        space._mx_clear_items()
        assert space[2].val() == (2,)
        assert other(refused, 5) is not None
        assert other(lambda: space[1].val()) == (1,)


@pytest.mark.parametrize('n_threads', [1, 4, 8])
def test_threads_each_in_its_own_order(ordered, n_threads):
    """A pool whose threads take their chunks as they come.

    Each thread takes its chunks in rising order, so the check passes,
    and the total is the same to the last bit.
    """
    space = ordered.mx_model.Two
    space._mx_set_item_cap(2)
    n_chunks, size = 24, 6

    def chunk(k):
        total = 0
        for b in range(size):
            a, b_ = space[k, b].val()
            total += 1000 * a + b_
        return total

    with ThreadPoolExecutor(n_threads) as pool:
        futures = [pool.submit(chunk, k) for k in range(n_chunks)]
        total = sum(future.result(timeout=120) for future in futures)
    assert total == sum(
        1000 * k + b for k in range(n_chunks) for b in range(size))
    assert len(ordered.mx_model.log) == n_chunks * size
