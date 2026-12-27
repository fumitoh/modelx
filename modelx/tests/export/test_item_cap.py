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
* ``del space[args]`` and ``_mx_clear_items()`` that, under a cap, act on
  the ItemSpaces of the calling thread. The objects are kept, and are
  reused before a new one is created.

Under a cap ``space[args]`` still returns the ItemSpace itself, and an
ItemSpace that was discarded or deleted can be asked for again.

The design is in ``devnotes/007-ItemSpaceCapDesign.md``.
"""
import ast
import collections
import importlib
import inspect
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


def free_of_thread(space):
    """The objects of the calling thread that hold no ItemSpace.

    The last one is the next to be reused.
    """
    return list(thread_record(space).free)


class Specification:
    """What a thread holds under a cap: the ``cap`` most recently created
    that were not deleted.

    ``ask`` says what the request has to return: the object that holds the
    key, the object that is reused for it, or :obj:`None` for a new
    object. The object that is reused is that of the oldest ItemSpace when
    the cap is reached, and else the last one that was freed.
    """

    def __init__(self, cap):
        self.cap = cap
        self.order = []         # the keys held, oldest created first
        self.objects = {}       # key -> the object that holds it
        self.free = []          # the objects that hold no ItemSpace

    def ask(self, key):
        if key in self.objects:
            return 'held', self.objects[key]
        if len(self.order) >= self.cap:
            oldest = self.order.pop(0)
            return 'reused', self.objects.pop(oldest)
        if self.free:
            return 'reused', self.free.pop()
        return 'new', None

    def record(self, key, obj):
        if key not in self.objects:
            self.order.append(key)
            self.objects[key] = obj

    def delete(self, key):
        """``del`` of a key that is held: its object is freed."""
        self.order.remove(key)
        self.free.append(self.objects.pop(key))

    def clear(self):
        """``_mx_clear_items()``: every object is freed, oldest first."""
        self.free.extend(self.objects[key] for key in self.order)
        del self.order[:]
        self.objects.clear()


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_capped_classes_have_the_cap_members(switched, request):
    """The fields in ``__init__`` and ``__slots__``, and the four methods."""
    variant = request.node.callspec.params['switched']
    locked = 'locked' in variant
    expected = CAPPED | (set() if locked else {'_c_L'})
    fields = ['_mx_gen', '_mx_cap', '_mx_tls']
    members = ['_mx_new_item', '_mx_item_cap', '_mx_set_item_cap',
               '_mx_clear_items']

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
    assert type(model.P)._mx_item_cap is not base._mx_item_cap
    assert type(model.P)._mx_clear_items is not base._mx_clear_items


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
    """Every value is right, with no more objects than the cap."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(cap)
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
    """2,000 requests for 12 keys, and for the pairs of a second Space."""
    model = switched.mx_model
    rng = random.Random(cap)
    for space, keys, value in (
            (model.P, list(range(12)), lambda item, key: 10 * key),
            (model.Q, [(a, b) for a in range(4) for b in range(3)],
             lambda item, key: key[0] * key[1])):
        space._mx_set_item_cap(cap)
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
def test_a_discarded_itemspace_can_be_asked_for_again(switched):
    """It is calculated again. Nothing refuses the request yet."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(2)
    assert [space[i].val() for i in (1, 2, 3)] == [10, 20, 30]
    del model.log[:]

    assert space[1].val() == 10             # 1 was discarded for 3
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
    for i in (4, 5, 6, 2):
        assert space[i].total() == expected(i)
        assert space[i].at(1) == 100 * i + 1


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
    # and the objects that hold no ItemSpace
    assert type(mine.free) is list and mine.free == []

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
def test_del_under_a_cap_discards_one_itemspace(switched):
    """The table of section 5.11 of the design note, with a cap of 3."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(3)
    one, two, three = space[1], space[2], space[3]
    assert [item.val() for item in (one, two, three)] == [10, 20, 30]
    assert two.at(4) == 6
    made = two[9]                           # an ItemSpace made from the object
    assert made.val() == 90
    del model.log[:]

    del space[2]
    assert held_by_thread(space) == [1, 3]
    assert free_of_thread(space) == [two]   # 3 objects, one of them free
    # its values went at once, and its generation is raised
    assert (two._has_val, two._v_val, two._v_at) == (False, None, {})
    assert two._mx_itemspaces == {}
    assert two._mx_gen == 1
    # 1 and 3 are untouched: the same objects, nothing calculated again
    assert space[1] is one and space[3] is three
    assert [one.val(), three.val()] == [10, 30]
    assert (one._mx_gen, three._mx_gen) == (0, 0)
    assert made.val() == 90                 # what the script kept answers
    assert model.log == []

    four = space[4]
    assert four is two                      # the object that was P[2]
    assert held_by_thread(space) == [1, 3, 4]
    assert free_of_thread(space) == []
    assert (four.i, four.val(), four.at(4)) == (4, 40, 8)
    assert model.log == [('val', 4), ('at', 4, 4)]

    assert space[5] is one                  # the oldest created, 1, went
    assert held_by_thread(space) == [3, 4, 5]
    assert space[6] is three
    assert held_by_thread(space) == [4, 5, 6]
    assert [space[i].val() for i in (4, 5, 6)] == [40, 50, 60]
    assert not space._mx_itemspaces         # nothing is in the dictionary


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_del_of_a_key_the_thread_does_not_hold(switched):
    """``KeyError``, as for a key that does not exist today."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(2)
    for i in (1, 2, 3):                     # 1 is discarded for 3
        space[i].val()
    assert held_by_thread(space) == [2, 3]

    for key in (9, 1):                      # never created, and discarded
        with pytest.raises(KeyError) as error:
            del space[key]
        assert error.value.args == (key,)
    del space[3]
    with pytest.raises(KeyError):           # deleted already
        del space[3]
    # a refused del changes nothing
    assert held_by_thread(space) == [2]
    assert len(free_of_thread(space)) == 1
    assert space[2].val() == 20

    # two parameters: the key is the one that del is given, as today
    pairs = model.Q
    pairs._mx_set_item_cap(2)
    item = pairs[1]                         # held as (1, 2), by the default
    assert held_by_thread(pairs) == [(1, 2)]
    with pytest.raises(KeyError):
        del pairs[1]
    del pairs[1, 2]
    assert held_by_thread(pairs) == []
    assert pairs[3, 4] is item and item.val() == 12


@pytest.mark.parametrize('cap', [1, 3, 1000])
@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_ask_use_del_runs_on_one_object(switched, cap):
    """What lifelib's run scripts do after each point, whatever the cap."""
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
            assert held_by_thread(space) == []
        return objects

    mine = run()
    assert len(mine) == 1
    # every point was calculated, in the one object
    assert model.log == [
        entry for key in range(40) for entry in (('val', key), ('at', key, 1))]

    with ThreadPoolExecutor(1) as pool:     # and in a thread of its own
        theirs = pool.submit(run).result(timeout=60)
    assert len(theirs) == 1 and theirs[0] is not mine[0]


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_a_deleted_itemspace_can_be_asked_for_again(switched):
    """It is calculated again. Nothing refuses the request yet."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(3)
    one, two = space[1], space[2]
    assert (one.val(), two.val()) == (10, 20)
    del space[1]
    del model.log[:]

    again = space[1]
    assert again is one                     # the object that was freed
    assert again._mx_gen == 2               # cleared by del, and for reuse
    assert again.val() == 10
    assert model.log == [('val', 1)]
    assert held_by_thread(space) == [2, 1]  # it is the newest created now


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_the_last_one_freed_is_the_first_reused(switched):
    """Before a new object is created, and before the cap is reached."""
    space = switched.mx_model.P
    space._mx_set_item_cap(5)
    one, two, three, four = (space[i] for i in (1, 2, 3, 4))
    del space[2]
    del space[3]
    assert free_of_thread(space) == [two, three]

    assert space[5] is three
    assert space[6] is two
    assert held_by_thread(space) == [1, 4, 5, 6]
    seven = space[7]                        # none is free: a fifth object
    assert all(seven is not obj for obj in (one, two, three, four))
    assert space[8] is one                  # the cap is reached
    assert held_by_thread(space) == [4, 5, 6, 7, 8]
    assert [space[i].val() for i in (4, 5, 6, 7, 8)] == [40, 50, 60, 70, 80]


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_the_cap_is_tested_before_the_free_list(switched):
    """A free object is not taken where the thread is at its cap.

    It shows only when the cap is lowered during a run, which it is not
    meant to be: with the free object taken first, the thread would hold
    one more than the cap.
    """
    space = switched.mx_model.P
    space._mx_set_item_cap(3)
    one, two, three = space[1], space[2], space[3]
    del space[2]
    space._mx_set_item_cap(2)

    four = space[4]
    assert four is one                      # the oldest goes
    assert held_by_thread(space) == [3, 4]
    assert free_of_thread(space) == [two]
    assert (four.val(), space[3].val()) == (40, 30)


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_clear_items_under_a_cap(switched):
    """Nothing is held after it, and the objects are kept and reused."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(3)
    assert space._mx_clear_items() is None  # when the thread holds none
    assert held_by_thread(space) == [] and free_of_thread(space) == []

    items = [space[i] for i in (1, 2, 3)]
    assert [item.val() for item in items] == [10, 20, 30]
    assert items[2].at(5) == 8
    made = items[2][6]                      # an ItemSpace made from the object
    assert made.val() == 60
    del model.log[:]

    assert space._mx_clear_items() is None
    assert held_by_thread(space) == []
    assert free_of_thread(space) == items   # kept, in the order of creation
    # the generation is raised at once, and the values go with the reuse
    assert [item._mx_gen for item in items] == [1, 1, 1]
    assert [item._has_val for item in items] == [True, True, True]
    assert model.log == []                  # the action calculates nothing
    for key in (1, 2, 3):
        with pytest.raises(KeyError):
            del space[key]

    # asked for again, an ItemSpace is calculated again, in a kept object
    again = space[3]
    assert again is items[2]                # the last one freed
    assert (again._mx_gen, again._has_val, again._v_at) == (2, False, {})
    assert again._mx_itemspaces == {}       # and what was made from it
    assert (again.val(), again.at(5)) == (30, 8)
    assert model.log == [('val', 3), ('at', 3, 5)]
    assert [space[i] for i in (7, 8)] == [items[1], items[0]]
    assert held_by_thread(space) == [3, 7, 8]
    assert [space[i].val() for i in (3, 7, 8)] == [30, 70, 80]
    assert space[9] is items[2]             # the cap is reached: no new object
    assert held_by_thread(space) == [7, 8, 9]

    # twice in a row
    space._mx_clear_items()
    space._mx_clear_items()
    assert held_by_thread(space) == []
    assert sorted(map(id, free_of_thread(space))) == sorted(map(id, items))
    assert not space._mx_itemspaces         # nothing is in the dictionary

    # a Space with two parameters
    pairs = model.Q
    pairs._mx_set_item_cap(2)
    kept = [pairs[1], pairs[3, 4]]
    pairs._mx_clear_items()
    assert held_by_thread(pairs) == []
    assert [pairs[5, 6], pairs[1]] == [kept[1], kept[0]]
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

    with pytest.raises(KeyError):           # the thread does not hold 2
        del space[2]
    space._mx_clear_items()
    assert held_by_thread(space) == []
    assert list(space._mx_itemspaces) == [1, 2]     # left alone

    # the objects are reused, the last one freed first
    assert [space[i] for i in (1, 5)] == held[::-1]
    held = [space[i] for i in (1, 5)]
    space._mx_set_item_cap(None)
    assert [space[i] for i in (1, 2)] == made       # found again
    space._mx_clear_items()
    assert space._mx_itemspaces == {}
    assert held_by_thread(space) == []
    assert len(free_of_thread(space)) == 2

    space._mx_set_item_cap(2)
    again = space[1]
    assert any(again is item for item in held)
    assert again.val() == 10


@pytest.mark.parametrize('cap', [1, 2, 3, 5, 8, 40])
@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_random_requests_and_deletions_follow_the_specification(switched, cap):
    """3,000 steps of asking, ``del`` and ``_mx_clear_items()``."""
    model = switched.mx_model
    rng = random.Random(1000 + cap)
    for space, keys, value in (
            (model.P, list(range(max(12, 2 * cap))), lambda key: 10 * key),
            (model.Q, [(a, b) for a in range(6) for b in range(3)],
             lambda key: key[0] * key[1])):
        space._mx_set_item_cap(cap)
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
                if key in spec.objects:
                    spec.delete(key)
                    del space[key]
                    steps['deleted'] += 1
                else:
                    with pytest.raises(KeyError):
                        del space[key]
                    steps['not held'] += 1
            else:
                spec.clear()
                space._mx_clear_items()
                steps['cleared'] += 1
            assert held_by_thread(space) == spec.order
            assert free_of_thread(space) == spec.free
            assert len(objects) <= cap
        # every kind of step was taken
        assert all(steps[kind] > 20 for kind in (
            'held', 'reused', 'deleted', 'not held', 'cleared')), steps
        assert 1 <= len(objects) <= min(cap, len(keys))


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
def test_each_thread_frees_its_own_itemspaces(switched, release, n_threads):
    """``del`` after each point, or ``_mx_clear_items()`` after each chunk.

    A thread frees what it holds and nothing else, so no thread has more
    objects than it needs and the total is the same.
    """
    space = switched.mx_model.P
    space._mx_set_item_cap(3)               # before the threads start
    seen = {}

    def chunk(k):
        total = 0.0
        used = seen.setdefault(threading.get_ident(), [])
        for i in range(k * CHUNK, (k + 1) * CHUNK):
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
    for used in seen.values():
        # one object does for "ask, use, del", and a chunk fills the cap
        assert len(used) == (1 if release == 'del' else 3)
    assert not space._mx_itemspaces


@pytest.mark.parametrize('switched', ['on', 'on_noslots'], indirect=True)
def test_del_and_clear_items_are_for_the_calling_thread(switched):
    """Another thread's ItemSpaces are not touched, and not found."""
    model = switched.mx_model
    space = model.P
    space._mx_set_item_cap(4)
    mine = [space[i] for i in (1, 2, 3)]
    assert [item.val() for item in mine] == [10, 20, 30]

    def delete(key):
        try:
            del space[key]
        except KeyError as error:
            return error.args
        return 'deleted'

    with ThreadPoolExecutor(1) as pool:     # one other thread, kept alive
        def other(function, *args):
            return pool.submit(function, *args).result(timeout=60)

        # the other thread does not hold what this one holds
        assert other(delete, 1) == (1,)
        assert held_by_thread(space) == [1, 2, 3]

        # it creates and deletes its own
        theirs = other(lambda: [space[i] for i in (1, 2, 3)])
        assert all(a is not b for a in theirs for b in mine)
        assert other(lambda: [item.val() for item in theirs]) == [10, 20, 30]
        assert other(delete, 1) == 'deleted'
        assert other(held_by_thread, space) == [2, 3]
        assert held_by_thread(space) == [1, 2, 3]
        assert [space[i] for i in (1, 2, 3)] == mine
        del model.log[:]
        assert [item.val() for item in mine] == [10, 20, 30]

        # this thread deletes one of its own and then discards all
        del space[2]
        assert other(held_by_thread, space) == [2, 3]
        space._mx_clear_items()
        assert held_by_thread(space) == []
        assert other(held_by_thread, space) == [2, 3]
        assert other(lambda: [space[i] for i in (2, 3)]) == theirs[1:]
        assert other(lambda: [item.val() for item in theirs[1:]]) == [20, 30]
        assert model.log == []              # nothing was calculated again

        # the other thread discards all of its own
        again = [space[i] for i in (5, 6)]
        assert other(space._mx_clear_items) is None
        assert other(held_by_thread, space) == []
        assert held_by_thread(space) == [5, 6]
        assert [space[i] for i in (5, 6)] == again
