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

The design is in ``devnotes/ItemSpaceCapDesign.md``.
"""
import importlib
import pathlib
import pickle
import threading

import pytest

import modelx as mx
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
