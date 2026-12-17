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
``export_model`` do not have it. So far it gives the class of a
parameterized Space ``_mx_clear()``, which empties the values of the Cells
of one object, and a generation that ``_mx_clear()`` raises. A model whose
parameterized Space has a Space below it is refused with the switch on.

The design is in ``devnotes/ItemSpaceCapDesign.md``.
"""
import ast
import importlib
import inspect
import pathlib
import pickle
import re
import threading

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
