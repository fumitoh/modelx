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

The code of the cap itself is generated only with ``use_item_cap=True``,
an option of ``Model.export`` and ``export_model`` that they pass on to the
``Exporter``. Most tests here give it to the ``Exporter`` themselves. A
model in which a parameterized Space has another parameterized Space below
it is refused with the option on. The option gives the class of a
parameterized Space:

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
  ``ItemDiscardedError`` where it would calculate the ItemSpace again;
* a class for its handles, generated beside it. Under a cap
  ``space[args]`` returns a handle, not the ItemSpace itself, whose object
  the next key may be given. The handle raises ``ItemDiscardedError``
  once its ItemSpace is discarded, where the object would answer for
  another key. A Cells that is called through it marks the object as in
  use until it returns, and a request that would discard an object in use
  raises ``ItemInUseError``.

The child Spaces of an ItemSpace are part of it, at any depth. The class
of each Space below a parameterized Space gets a ``_mx_clear()`` as well,
and the reuse of an ItemSpace clears every Space of its tree and gives
each the new arguments. Each such class has a class of handles beside it
as well: what a handle gives for a child Space is a handle, which raises
once the ItemSpace is discarded, and a Cells that is called through it
marks the ItemSpace as in use. A Reference that refers to a Space or to a
Cells of the same ItemSpace is read from a handle as a handle too, or as
the method of one.

The design is in ``devnotes/007-ItemSpaceCapDesign.md``.
"""
import ast
import collections
import copy
import importlib
import inspect
import itertools
import json
import pathlib
import pickle
import random
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import modelx as mx
from modelx.export.exporter import Exporter
from test_locked_spaces import (
    import_export, normalise, GOLDEN_FILE as DEFAULT_GOLDEN_FILE)
from test_slots import generated_modules, BYTE_IDENTICAL_MODELS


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
                           'exported without use_item_cap=True'):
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


def generated_classes(package, prefix):
    """The classes of the generated modules of ``package``, by name.

    Those whose names start with ``prefix``: ``_c_`` for the classes of the
    model and of its Spaces, ``_h_`` for those of the handles.
    """
    classes = {}
    for path in generated_modules(pathlib.Path(package.__file__).parent):
        for node in ast.parse(path.read_text(encoding='utf-8')).body:
            if isinstance(node, ast.ClassDef):
                assert node.name[:3] in ('_c_', '_h_'), node.name
                if node.name.startswith(prefix):
                    classes[node.name] = node
    return classes


def space_classes(package):
    """The classes of the model and of its Spaces in ``package``, by name."""
    return generated_classes(package, '_c_')


def handle_classes(package):
    """The classes of the handles in ``package``, by name."""
    return generated_classes(package, '_h_')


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


# The two public functions that take the option, as calls of one form.
PUBLIC = {
    'Model.export': lambda model, path, **kwargs: model.export(path, **kwargs),
    'export_model': mx.export_model,
}


def test_the_option_is_public_and_off_by_default():
    """``Model.export`` and ``export_model`` have it, after their others."""
    for api in (Exporter.__init__, mx.export_model,
                mx.core.model.Model.export):
        param = inspect.signature(api).parameters['use_item_cap']
        assert param.default is False
        assert param.kind is param.POSITIONAL_OR_KEYWORD

    for api in (mx.export_model, mx.core.model.Model.export):
        names = list(inspect.signature(api).parameters)
        assert names[-3:] == ['use_slots', 'locked_spaces', 'use_item_cap']
        # documented among the arguments, and as added in this version
        doc = inspect.getdoc(api)
        args = doc[doc.index('Args:'):]
        assert re.search(r'^ +use_item_cap\(:obj:`bool`, optional\): ',
                         args, re.M)
        assert re.search(
            r'versionchanged:: 0\.34\.0\n(.*\n)*?.*``use_item_cap``', args)

    # and export_model has the section that says what the option gives
    assert '**A cap on ItemSpaces**' in inspect.getdoc(mx.export_model)


def package_files(root):
    """The generated modules of a package and its ``_mx_sys.py``, by path."""
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in generated_modules(root) + [root / '_mx_sys.py']}


@pytest.mark.parametrize('variant', list(SWITCHED))
@pytest.mark.parametrize('api', list(PUBLIC))
def test_the_public_option_is_that_of_the_exporter(
        switch_sample, tmp_path, api, variant):
    """Both functions pass the option on, beside their other options."""
    on = SWITCHED[variant]
    off = {key: value for key, value in on.items() if key != 'use_item_cap'}

    Exporter(switch_sample, tmp_path / 'exporter_on', **on).export()
    Exporter(switch_sample, tmp_path / 'exporter_off', **off).export()
    PUBLIC[api](switch_sample, tmp_path / 'on', **on)
    PUBLIC[api](switch_sample, tmp_path / 'off', use_item_cap=False, **off)
    PUBLIC[api](switch_sample, tmp_path / 'absent', **off)

    with_option = package_files(tmp_path / 'exporter_on')
    without = package_files(tmp_path / 'exporter_off')
    assert with_option != without
    assert package_files(tmp_path / 'on') == with_option
    assert package_files(tmp_path / 'off') == without
    assert package_files(tmp_path / 'absent') == without


def import_module_from(root, name):
    """Import the package ``name`` that is in ``root``, afresh."""
    sys.path.insert(0, str(root))
    try:
        for mod in list(sys.modules):
            if mod == name or mod.startswith(name + '.'):
                del sys.modules[mod]
        return importlib.import_module(name)
    finally:
        sys.path.pop(0)


@pytest.mark.parametrize('api', list(PUBLIC))
def test_the_public_option_in_a_run(switch_sample, tmp_path, api):
    """A model exported by a public function takes a cap, and bounds a run."""
    PUBLIC[api](switch_sample, tmp_path / 'ItemCapPublic', use_item_cap=True)
    PUBLIC[api](switch_sample, tmp_path / 'ItemCapPlain')
    package, plain = [
        import_module_from(tmp_path, name)
        for name in ('ItemCapPublic', 'ItemCapPlain')]

    space = package.mx_model.P
    space._mx_set_item_cap(1)
    assert space._mx_item_cap == 1

    total, kept = 0, []
    for i in range(50):
        handle = space[i]
        total += handle.val() + handle.at(2)
        kept.append(handle)
    assert total == sum(
        plain.mx_model.P[i].val() + plain.mx_model.P[i].at(2)
        for i in range(50))

    # one object served the fifty keys, and only the last handle answers
    assert len({id(handle._mx_root) for handle in kept}) == 1
    assert type(kept[0]).__name__ == '_h_P'
    assert kept[-1].val() == 490
    with pytest.raises(package._mx_sys.ItemDiscardedError):
        kept[0].val()
    with pytest.raises(package._mx_sys.ItemDiscardedError):
        space[10]

    # the model exported without the option has no cap to set
    with pytest.raises(RuntimeError, match='without use_item_cap=True'):
        plain.mx_model.P._mx_set_item_cap(1)
    assert type(plain.mx_model.P[0]).__name__ == '_c_P'


@pytest.mark.parametrize('api', list(PUBLIC))
def test_the_public_option_refuses_a_tree(tmp_path, api):
    """As the ``Exporter`` does, before anything is written."""
    m = tree_model('Tree', nested=True)
    try:
        with pytest.raises(
                NotImplementedError, match='nested ItemSpaces yet'):
            PUBLIC[api](m, tmp_path / 'refused', use_item_cap=True)
        assert not (tmp_path / 'refused').exists()

        PUBLIC[api](m, tmp_path / 'Tree_public_off')
        assert (tmp_path / 'Tree_public_off' / '_mx_sys.py').exists()
    finally:
        m.close()


# ---------------------------------------------------------------------------
# The output with the option on, held by a golden file of its own

sample_dir = pathlib.Path(__file__).parent / 'samples'
GOLDEN_FILE = sample_dir / 'golden_exports_item_cap.json'


def option_outputs(name, root):
    """What the sample model ``name`` gives with the option on.

    A dict like that of the golden files: the text of each generated
    module by ``<model>/<slots or noslots>/<path>``, or the message of the
    refusal by ``<model>/refused`` where the model cannot be exported with
    the option.
    """
    outputs = {}
    m = mx.read_model(sample_dir / name)
    try:
        for use_slots in (True, False):
            tag = 'slots' if use_slots else 'noslots'
            out = root / name / tag
            try:
                m.export(out, use_slots=use_slots, use_item_cap=True)
            except NotImplementedError as error:
                assert not out.exists()
                outputs[name + '/refused'] = str(error)
                continue
            for path in generated_modules(out):
                key = '/'.join([name, tag, path.relative_to(out).as_posix()])
                outputs[key] = normalise(path.read_text(encoding='utf-8'))
    finally:
        m.close()
    return outputs


def regenerate_golden():
    """Rewrite the golden file of the option from the current exporter.

    Only meant to be run with an exporter whose output with the option is
    known to be right; the test below then holds every later change to
    it. The file has the modules that the option changes, and the message
    for each sample model that it refuses. A module that it leaves as it
    is stays in the golden file of the default output.
    """
    default = json.loads(DEFAULT_GOLDEN_FILE.read_text(encoding='utf-8'))
    golden = {}
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for name in BYTE_IDENTICAL_MODELS:
            for key, text in option_outputs(name, pathlib.Path(tmp)).items():
                if default.get(key) != text:
                    golden[key] = text
    GOLDEN_FILE.write_text(json.dumps(golden, indent=1, sort_keys=True) + '\n',
                           encoding='utf-8', newline='\n')


@pytest.mark.parametrize('name', BYTE_IDENTICAL_MODELS)
def test_option_output_matches_golden(name, tmp_path):
    """With the option on, each sample model gives the recorded output."""
    default = json.loads(DEFAULT_GOLDEN_FILE.read_text(encoding='utf-8'))
    golden = json.loads(GOLDEN_FILE.read_text(encoding='utf-8'))
    recorded = {key for key in golden if key.startswith(name + '/')}

    outputs = option_outputs(name, tmp_path)
    assert outputs
    for key, text in outputs.items():
        if key in golden:
            assert text == golden[key], key
        else:
            # the option leaves this module as the default output has it
            assert text == default[key], key
            assert '_mx_cap' not in text and '_mx_clear' not in text
    # nothing is recorded that the model no longer gives
    assert recorded <= set(outputs)

    # the file has only what the option changes: the module of a capped
    # Space, and those of the Spaces below one, which get _mx_clear()
    for key in recorded:
        assert golden[key] != default.get(key), key
        if not key.endswith('/refused'):
            assert '_mx_cap' in golden[key] or '_mx_clear' in golden[key], key


def test_golden_of_the_option_covers_each_kind_of_sample():
    """Models that the option changes, leaves alone and refuses."""
    golden = json.loads(GOLDEN_FILE.read_text(encoding='utf-8'))
    changed = {key.split('/')[0] for key in golden
               if not key.endswith('/refused')}
    refused = {key.split('/')[0] for key in golden
               if key.endswith('/refused')}
    assert changed == {'FixedMortgage', 'Options', 'Params', 'RelativeRefs'}
    assert refused == {'NestedParams', 'RelativeRefs2'}
    assert not changed & refused
    assert set(BYTE_IDENTICAL_MODELS) - changed - refused
    for name in changed:
        for tag in ('slots', 'noslots'):
            assert '%s/%s/_mx_classes.py' % (name, tag) in golden
    # the one whose capped Space has child Spaces: their module is in it
    for tag in ('slots', 'noslots'):
        assert 'RelativeRefs/%s/_m_Parent/_mx_classes.py' % tag in golden
    for name in refused:
        assert golden[name + '/refused'].startswith('use_item_cap: ')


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

    name = re.compile(r'\b(_mx_gen|_mx_clear|_mx_in_use|_h_\w+)\b')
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
    ({'nested': True},
     r"'Tree\.P\.Inner' is a parameterized Space below the parameterized "
     r"Space 'Tree\.P'.* nested ItemSpaces yet"),
    ({'deep': True},
     r"'Tree\.P\.Child\.Deep' is a parameterized Space below the "
     r"parameterized Space 'Tree\.P'.* nested ItemSpaces yet"),
    ({'plain': True, 'nested': True},
     r"'Tree\.P\.Inner' is a parameterized Space below.* nested ItemSpaces"),
], ids=['a nested Space', 'a nested Space further down',
        'a nested Space beside a child Space'])
@pytest.mark.parametrize('use_slots', [True, False])
def test_a_parameterized_space_below_another_is_refused(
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


@pytest.mark.parametrize('use_slots', [True, False])
def test_a_child_space_is_not_refused(tmp_path, use_slots):
    """A child Space without parameters is part of its ItemSpace."""
    m = tree_model('Tree', plain=True)
    try:
        package = import_export(m, tmp_path, 'Tree_child',
                                use_slots=use_slots, use_item_cap=True)
    finally:
        m.close()

    space = package.mx_model.P
    space._mx_set_item_cap(1)
    for i in range(1, 6):
        assert (space[i].val(), space[i].Child.val()) == (i, i + 1)
    assert held_by_thread(space) == [5]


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


def object_of(item):
    """The object of an ItemSpace that a Space returned.

    Under a cap the Space returns a handle, which has the object. Without
    a cap it returns the object itself.
    """
    return getattr(item, '_mx_root', item)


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

    ``ask`` says which object the request has to return the handle of: the
    object that holds the key, the object that is reused for it, or
    :obj:`None` for a new object. The object that is reused is that of the
    oldest ItemSpace, when the cap is reached.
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
    fields = ['_mx_gen', '_mx_in_use', '_mx_cap', '_mx_tls', '_mx_order']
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
    objects = []                # every object the Space made

    for key in list(range(8)) + [7, 6] + list(range(8, 12)):
        kind, expected = spec.ask(key)
        del model.log[:]
        item = space[key]
        obj = object_of(item)
        assert obj is not item              # what is returned is a handle

        if kind == 'new':
            assert all(obj is not other for other in objects), key
            objects.append(obj)
        else:
            assert obj is expected, (key, kind)
        spec.record(key, obj)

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
    one, two, three = (object_of(space[i]) for i in (1, 2, 3))

    assert object_of(space[1]) is one       # the oldest is used again
    assert held_by_thread(space) == [1, 2, 3]

    assert object_of(space[4]) is one       # and it is still the one that goes
    assert held_by_thread(space) == [2, 3, 4]
    assert object_of(space[5]) is two
    assert object_of(space[6]) is three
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
            objects.append(object_of(item))
        else:
            # the object of the key that is cap places back, round and round
            assert object_of(item) is objects[key % cap], key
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
            obj = object_of(item)
            if kind == 'new':
                assert all(obj is not other for other in objects)
                objects.append(obj)
            else:
                assert obj is expected
            spec.record(key, obj)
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
    assert object_of(second) is object_of(first)
    assert (second.i, object_of(second)._mx_gen) == (2, 1)
    assert model.log == []                  # reuse calculates nothing
    # no value of the first key is left
    assert [second.val(), second.at(3), second.both(2), second.raw(4)] == [
        20, 5, 2.0, 8]
    assert model.log == [('val', 2), ('at', 2, 3), ('both', 2, 2, 1),
                         ('raw', 2, 4)]
    # the References are those it was created with
    assert second.rate == 0.5 and second.log is model.log
    obj = object_of(second)
    assert obj._space is obj and obj._parent is space

    # every parameter is assigned, with the default where none is given
    pairs = model.Q
    pairs._mx_set_item_cap(1)
    item = pairs[3, 4]
    assert (item.a, item.b, item.val()) == (3, 4, 12)
    again = pairs[5]
    assert object_of(again) is object_of(item)
    assert (again.a, again.b, again.val()) == (5, 2, 10)
    assert held_by_thread(pairs) == [(5, 2)]

    # a Space in a Space without parameters
    inner = model.Box.Item
    inner._mx_set_item_cap(1)
    item = inner[6]
    assert item.val() == 7
    again = inner[8]
    assert object_of(again) is object_of(item) and again.val() == 9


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

    # A formula reaches them through the object. The handle that a script
    # gets cannot be asked for an ItemSpace
    first = object_of(space[1])
    assert first._mx_item_cap is None       # it has no cap of its own
    made = first[5]                         # as in modelx, the values of P[5]
    assert (made.i, made.val()) == (5, 50)
    assert first[5] is made

    second = object_of(space[2])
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
        if all(object_of(item) is not obj for obj in used):
            used.append(object_of(item))
        assert item.i == i
        total += item.val() * 0.1 + item.both(3) + item.at(2)
        assert space[i] is item             # held: the same handle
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
        theirs.append((object_of(item), item.val(), held_by_thread(space)))

    threads = [threading.Thread(target=ask) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
        assert not thread.is_alive()

    assert len(theirs) == 2
    objects = [object_of(mine)] + [obj for obj, _, _ in theirs]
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
    assert object_of(model.P[1]) is object_of(model.P[2])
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
    # and, beside it, the direction of the thread for the ordering check.
    # Nothing else: the objects that are discarded are not kept
    assert mx_sys.ThreadItems.__slots__ == (
        'held', 'way')
    assert mine.way == 0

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
    objects = [object_of(item) for item in (one, two, three)]
    assert [item.val() for item in (one, two, three)] == [10, 20, 30]
    assert two.at(4) == 6
    made = objects[1][9]                    # an ItemSpace made from the object
    assert made.val() == 90
    del model.log[:]

    assert space.__delitem__(2) is None
    del space[2]                            # and as the statement, again
    assert held_by_thread(space) == [1, 2, 3]
    # the ItemSpace is as it was: the handle, the object, its values, what
    # was made from it, and its generation
    assert space[2] is two and object_of(two) is objects[1]
    assert (two._has_val, two._v_val, two._v_at) == (True, 20, {4: 6})
    assert objects[1][9] is made
    assert [obj._mx_gen for obj in objects] == [0, 0, 0]
    assert [two.val(), two.at(4), made.val()] == [20, 6, 90]
    assert model.log == []                  # nothing is calculated again

    # the cap discards in the order of creation, as without the del
    assert object_of(space[4]) is objects[0]
    assert held_by_thread(space) == [2, 3, 4]
    assert space[2] is two                  # 2 goes in its turn, not before
    assert object_of(space[5]) is objects[1]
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
            if all(object_of(item) is not obj for obj in objects):
                objects.append(object_of(item))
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

    handles = [space[i] for i in (1, 2, 3)]
    items = [object_of(handle) for handle in handles]
    assert [handle.val() for handle in handles] == [10, 20, 30]
    assert handles[2].at(5) == 8
    made = items[2][6]                      # an ItemSpace made from the object
    assert made.val() == 60
    del model.log[:]

    assert space._mx_clear_items() is None
    assert held_by_thread(space) == []
    # the generation is raised, and the objects have their values
    assert [item._mx_gen for item in items] == [1, 1, 1]
    assert [item._has_val for item in items] == [True, True, True]
    assert model.log == []                  # the action calculates nothing
    for key in (1, 2, 3):
        del space[key]                      # nothing to do, and no error

    # asked for again, an ItemSpace is calculated again, in a new object
    again = space[3]
    assert again is not handles[2]
    assert all(object_of(again) is not item for item in items)
    assert (object_of(again)._mx_gen, again._has_val, again._v_at) == (
        0, False, {})
    assert again._mx_itemspaces == {}
    assert (again.val(), again.at(5)) == (30, 8)
    assert model.log == [('val', 3), ('at', 3, 5)]
    more = [space[i] for i in (7, 8)]
    assert len(set(map(id, items + [
        object_of(handle) for handle in [again] + more]))) == 6
    assert [item._mx_gen for item in items] == [1, 1, 1]    # left alone
    assert held_by_thread(space) == [3, 7, 8]
    assert [space[i].val() for i in (3, 7, 8)] == [30, 70, 80]
    # the cap is reached: no new object
    assert object_of(space[9]) is object_of(again)
    assert held_by_thread(space) == [7, 8, 9]

    # twice in a row
    space._mx_clear_items()
    space._mx_clear_items()
    assert held_by_thread(space) == []
    assert not space._mx_itemspaces         # nothing is in the dictionary

    # a Space with two parameters
    pairs = model.Q
    pairs._mx_set_item_cap(2)
    kept = [object_of(pairs[1]), object_of(pairs[3, 4])]
    pairs._mx_clear_items()
    assert held_by_thread(pairs) == []
    assert len(set(map(id, kept + [
        object_of(pairs[5, 6]), object_of(pairs[1])]))) == 4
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
    made = [space[i] for i in (1, 2)]       # without a cap: the objects
    space._mx_set_item_cap(2)
    held = [object_of(space[i]) for i in (1, 5)]
    assert all(a is not b for a in held for b in made)

    del space[2]                            # nothing, under a cap
    del space[1]
    assert held_by_thread(space) == [1, 5]
    space._mx_clear_items()
    assert held_by_thread(space) == []
    assert list(space._mx_itemspaces) == [1, 2]     # left alone

    # the objects are not reused
    dropped, held = held, [object_of(space[i]) for i in (1, 5)]
    assert all(a is not b for a in held for b in dropped)
    space._mx_set_item_cap(None)
    assert [space[i] for i in (1, 2)] == made       # found again
    space._mx_clear_items()
    assert space._mx_itemspaces == {}
    assert held_by_thread(space) == []

    space._mx_set_item_cap(2)
    again = space[1]
    assert all(
        object_of(again) is not item for item in made + dropped + held)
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
                obj = object_of(item)
                if kind == 'new':
                    assert all(obj is not other for other in objects)
                    objects.append(obj)
                else:
                    assert obj is expected
                spec.record(key, obj)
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
            if all(object_of(item) is not obj for obj in used):
                used.append(object_of(item))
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
        assert all(object_of(a) is not object_of(b)
                   for a in theirs for b in mine)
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
    assert record.way == 0

    pairs = model.Two
    pairs._mx_set_item_cap(1)
    pairs._mx_set_item_order(False)
    keys = [(1, 1), (0, 0), (1, 1), ('x', 0), (0, 0)]
    assert [pairs[key].val() for key in keys] == keys
    record = thread_record(pairs)
    assert record.way == 0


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
    assert (list(record.held), record.way) == ([2, 3], 1)
    space._mx_clear_items()
    assert (record.held, record.way) == ({}, 0)

    # a Space with several parameters, where some are not ordered
    three = model.Three
    three._mx_set_item_cap(1)
    three._mx_set_item_order(('b',))
    for key in ((0, 1, 0), (5, 1, 5), (0, 2, 0)):
        three[key].val()
    with pytest.raises(discarded):
        three[0, 1, 0]
    record = thread_record(three)
    assert (list(record.held), record.way) == ([(0, 2, 0)], [1])
    three._mx_clear_items()
    assert (record.held, record.way) == ({}, 0)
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


# ---------------------------------------------------------------------------
# The handle, and the ItemSpace in use

@pytest.fixture(scope='module')
def handle_sample():
    """``P[i]`` and ``Q[a, b]``, with formulas that ask for other ItemSpaces.

    ``val`` and ``at`` record their runs in ``log``, a Reference of the
    model. A formula reaches the Space of its ItemSpace as
    ``_space._parent``.
    """
    m = mx.new_model('ItemHandle')
    m.log = []

    p = m.new_space('P', formula='lambda i: None')
    p.rate = 0.5
    p.new_cells('val', formula='lambda: log.append(("val", i)) or 10 * i')
    p.new_cells('at', formula='lambda t: log.append(("at", i, t)) or i + t')
    p.new_cells('both', formula='lambda t, u=1: rate * i * t * u')
    p.new_cells('raw', formula='lambda t: i * t')
    p.raw.is_cached = False
    # the value of the next key, of the ``n`` keys that follow in rising
    # order, and of the key of the ItemSpace itself
    p.new_cells('next_val', formula='lambda: _space._parent[i + 1].val()')
    p.new_cells('chain', formula=(
        'lambda n: 0 if n == 0 else '
        'chain(n - 1) + _space._parent[i + n].val()'))
    p.new_cells('own', formula='lambda: _space._parent[i].val() + 1')
    p.new_cells('fails', formula='lambda: 1 // (i - i)')
    p.new_cells('clears', formula='lambda: _space._parent._mx_clear_items()')
    # whether the object is marked as in use, read while it is calculated,
    # and the same after a call that came through the handle meanwhile
    p.new_cells('marked', formula='lambda: _space._mx_in_use')
    p.marked.is_cached = False
    p.new_cells('still', formula=(
        'lambda: (_space._parent[i].marked(), _space._mx_in_use)'))
    p.still.is_cached = False

    q = m.new_space('Q', formula='lambda a, b=2: None')
    q.new_cells('val', formula='lambda: a * b')
    q.new_cells('far', formula='lambda: _space._parent[a + 1, b].val()')

    yield m
    m.close()


@pytest.fixture
def handled(handle_sample, tmp_path, request):
    """A package of ``handle_sample``, exported with the switch on."""
    variant = getattr(request, 'param', 'on')
    return import_export(
        handle_sample, tmp_path, 'ItemHandle_' + variant, **SWITCHED[variant])


BOTH = ['on', 'on_noslots']

STALE = ('%s is discarded: it was obtained before the cap or '
         '_mx_clear_items() discarded it, and can no longer be used')


@pytest.mark.parametrize('switched', list(SWITCHED), indirect=True)
def test_capped_classes_have_a_handle_class(switched, switch_sample, request):
    """One beside each class that has the cap code, and no other.

    It has a method for each Cells of the Space, with the parameters of
    the Cells, and its slots whether or not the Space classes have theirs.
    """
    variant = request.node.callspec.params['switched']
    locked = 'locked' in variant
    spaces = {'P': switch_sample.P, 'Q': switch_sample.Q,
              'Empty': switch_sample.Empty, 'Item': switch_sample.Box.Item}
    if not locked:
        spaces['L'] = switch_sample.L
    classes = space_classes(switched)
    handles = handle_classes(switched)
    assert set(handles) == {'_h_' + name for name in spaces}

    fixed = ['__init__', '_mx_stale', '__getattr__', '_space', '_cells']
    for name, space in spaces.items():
        node = handles['_h_' + name]
        assert not node.bases
        assert slots(node) == ['_mx_root', '_mx_gen', '_mx_key']
        defined = [n.name for n in node.body if isinstance(n, ast.FunctionDef)]
        assert defined == fixed + list(space.cells), name
        for cells in space.cells:
            forward = method(node, cells)
            # the parameters of the Cells, with their defaults
            assert ast.unparse(forward.args) == ast.unparse(
                method(classes['_c_' + name], cells).args), (name, cells)
            # it calls that Cells of the object, and nothing else of it
            called = [n.func.attr for n in ast.walk(forward)
                      if isinstance(n, ast.Call)
                      and isinstance(n.func, ast.Attribute)
                      and isinstance(n.func.value, ast.Name)
                      and n.func.value.id == '_mx_root']
            assert called == [cells], (name, cells)
        # the class of the Space returns it, and only from __call__
        users = [n.name for n in classes['_c_' + name].body
                 if isinstance(n, ast.FunctionDef)
                 and ('_h_' + name) in ast.unparse(n)]
        assert users == ['__call__'], name

    # the objects agree with the source
    model = switched.mx_model
    for space in (model.P, model.Q, model.Empty, model.Box.Item, model.L):
        assert type(space[1]) is type(space)            # without a cap
    for space in (model.P, model.Q, model.Empty, model.Box.Item):
        space._mx_set_item_cap(1)
        item = space[1]
        assert type(item).__name__ == '_h_' + space._name
        assert type(item).__module__ == type(space).__module__
        assert not hasattr(item, '__dict__')
        assert hasattr(object_of(item), '__dict__') is ('noslots' in variant)
    assert model.Empty[1].n == 1 and model.Empty[1]._cells == {}


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_what_a_space_returns_with_and_without_a_cap(handled):
    """The ItemSpace itself without a cap, and its handle with one."""
    model = handled.mx_model
    space, pairs = model.P, model.Q
    base = handled._mx_sys.BaseSpace

    plain = space[1]
    assert type(plain) is type(space) and isinstance(plain, base)
    assert object_of(plain) is plain

    space._mx_set_item_cap(2)
    item = space[1]
    assert type(item).__name__ == '_h_P' and not isinstance(item, base)
    assert type(object_of(item)) is type(space)
    assert object_of(item) is not plain     # made without a cap: left alone
    # one handle for an ItemSpace, as long as it is held
    assert space[1] is item and space(1) is item and space(i=1) is item
    assert space[2] is not item
    assert space[1] is item

    pairs._mx_set_item_cap(2)
    pair = pairs[3]
    assert type(pair).__name__ == '_h_Q'
    assert pairs[3, 2] is pair and pairs(3) is pair and pairs(3, b=2) is pair
    assert pairs[3, 4] is not pair

    # and the ItemSpace itself again, once the cap is taken off
    space._mx_set_item_cap(None)
    assert space[1] is plain


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_a_handle_gives_what_its_itemspace_has(handled):
    """The Cells, the parameters, the References and modelx's own names."""
    model = handled.mx_model
    space = model.P
    plain = space[3]                        # without a cap, to compare with
    expected = [plain.val(), plain.at(2), plain.both(2), plain.both(2, 3),
                plain.raw(4)]
    assert expected == [30, 5, 3.0, 9.0, 12]
    del model.log[:]

    space._mx_set_item_cap(2)
    item = space[3]
    obj = object_of(item)
    assert [item.val(), item.at(2), item.both(2), item.both(2, 3),
            item.raw(4)] == expected
    assert [item.at(t=2), item.both(t=2), item.both(2, u=3),
            item.both(u=3, t=2), item.raw(t=4)] == [5, 3.0, 9.0, 9.0, 12]
    assert model.log == [('val', 3), ('at', 3, 2)]      # calculated once
    with pytest.raises(TypeError):
        item.val(1)
    with pytest.raises(TypeError):
        item.at()

    # a parameter, the References, and the names that modelx gives a Space
    assert (item.i, item.rate) == (3, 0.5) and item.log is model.log
    assert (item._name, item._parent, item._model) == ('P', space, model)
    # the two that would give the object away are the handle's own
    assert obj._space is obj and item._space is item
    assert list(item._cells) == list(obj._cells) == [
        'val', 'at', 'both', 'raw', 'next_val', 'chain', 'own', 'fails',
        'clears', 'marked', 'still']
    for name, bound in item._cells.items():
        assert bound.__self__ is item and bound.__name__ == name
        assert obj._cells[name].__self__ is obj
    assert item._cells['at'](2) == 5 and item._space.val() == 30

    # anything else is read from the object
    assert item._mx_itemspaces is obj._mx_itemspaces
    assert item._f_val.__self__ is obj
    with pytest.raises(AttributeError, match="no attribute 'nosuch'"):
        item.nosuch
    assert not hasattr(item, 'nosuch') and getattr(item, 'nosuch', 5) == 5

    # two parameters, one by its default
    pairs = model.Q
    pairs._mx_set_item_cap(1)
    pair = pairs[3]
    assert (pair.a, pair.b, pair.val(), pair._name) == (3, 2, 6, 'Q')
    assert list(pair._cells) == ['val', 'far']


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_a_handle_is_not_the_itemspace(handled):
    """It cannot be asked for an ItemSpace, and takes no assignment.

    An ItemSpace can be made from an ItemSpace, as ``P[1][5]``, which has
    the values of ``P[5]``. A script asks for ``P[5]``. An assignment
    would stay on the handle, or on an object that the next key is given.
    """
    space = handled.mx_model.P
    space._mx_set_item_cap(1)
    item = space[1]
    obj = object_of(item)

    assert not callable(item)
    with pytest.raises(TypeError):
        item[5]
    with pytest.raises(TypeError):
        item(5)
    with pytest.raises(TypeError):
        del item[5]
    assert obj[5].val() == 50               # the object can, for a formula
    # nor by the methods behind those: none of Python's own names is read
    # from the object
    for name in ('__getitem__', '__call__', '__delitem__', '__dict__',
                 '__wrapped__', '__len__'):
        with pytest.raises(AttributeError):
            getattr(item, name)
        assert not hasattr(item, name)
    assert hasattr(obj, '__getitem__') and hasattr(obj, '__call__')

    for name in ('rate', 'i', 'another', 'val', '_space', '_cells', '_name'):
        with pytest.raises(AttributeError):
            setattr(item, name, 1)
    for name in ('rate', 'i', 'val', '_space', '_name'):
        with pytest.raises(AttributeError):
            delattr(item, name)
    assert (item.rate, item.i, item.val(), item._name) == (0.5, 1, 10, 'P')
    assert (obj.rate, obj.i) == (0.5, 1)


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_the_four_misuses_raise(handled):
    """Section 5.4 of the note: each returned a wrong value with no error."""
    model = handled.mx_model
    discarded = handled._mx_sys.ItemDiscardedError
    space = model.P
    space._mx_set_item_cap(1)

    # an ItemSpace kept from before the next one was asked for
    kept = space[1]
    assert kept.val() == 10
    assert space[2].val() == 20
    with pytest.raises(discarded) as error:
        kept.val()
    assert str(error.value) == STALE % 'P[1]'
    assert object_of(kept).val() == 20      # what it would have returned

    # a list of ItemSpaces, used afterwards
    items = [space[i] for i in range(3, 8)]
    with pytest.raises(discarded) as error:
        sum(item.val() for item in items)
    assert str(error.value) == STALE % 'P[3]'
    assert [object_of(item).i for item in items] == [7] * 5
    assert items[-1].val() == 70            # the last one is held

    # a method kept from one point, called after the next
    method_of_8 = space[8].val
    assert method_of_8() == 80
    space[9]
    with pytest.raises(discarded) as error:
        method_of_8()
    assert str(error.value) == STALE % 'P[8]'

    # a formula that asks for another point
    with pytest.raises(handled._mx_sys.ItemInUseError) as error:
        space[9].next_val()
    assert str(error.value) == (
        'P[9] would be discarded to make room for P[10] while it is being '
        'calculated: the cap is 1')
    assert held_by_thread(space) == [9]
    assert space[9].val() == 90


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_a_stale_handle_raises_whatever_it_is_asked(handled):
    """For a Cells, a parameter, a Reference, and with a default given."""
    model = handled.mx_model
    discarded = handled._mx_sys.ItemDiscardedError
    space = model.P
    space._mx_set_item_cap(1)
    old = space[1]
    assert old.val() == 10
    current = space[2]
    del model.log[:]

    calls = [lambda: old.val(), lambda: old.at(1), lambda: old.both(1),
             lambda: old.both(1, u=2), lambda: old.raw(1),
             lambda: old.next_val(), lambda: old.marked(),
             lambda: old._cells, lambda: old._space]
    names = ['i', 'rate', 'log', '_name', '_parent', '_model', '_mx_cap',
             '_mx_itemspaces', '_f_val', 'nosuch']
    for call in calls + [lambda name=name: getattr(old, name)
                         for name in names]:
        with pytest.raises(discarded) as error:
            call()
        assert str(error.value) == STALE % 'P[1]'
        assert type(error.value) is discarded
    assert model.log == []                  # nothing was calculated

    # hasattr and a default do not hide it: it is no AttributeError
    assert issubclass(discarded, LookupError)
    assert not issubclass(discarded, (AttributeError, KeyError, IndexError))
    for name in names:
        with pytest.raises(discarded):
            hasattr(old, name)
        with pytest.raises(discarded):
            getattr(old, name, 0)
    # a Cells is a method of the handle, so the error comes when it is called
    assert hasattr(old, 'val')
    with pytest.raises(discarded):
        getattr(old, 'val', None)()

    # the object is that of the other key now, whose handle works
    assert object_of(old) is object_of(current)
    assert (old._mx_key, current._mx_key) == (1, 2)
    assert (current.i, current.val()) == (2, 20)

    # asked for again, the ItemSpace has a new handle. The old one stays
    # as it is, although the object may be the same
    space._mx_set_item_order(False)         # the key goes back
    again = space[1]
    assert again is not old and object_of(again) is object_of(old)
    assert again.val() == 10
    with pytest.raises(discarded):
        old.val()
    with pytest.raises(discarded):
        current.val()

    # two parameters, one by its default
    pairs = model.Q
    pairs._mx_set_item_cap(1)
    pair = pairs[3]
    assert pair.val() == 6
    pairs[4, 5]
    for call in (pair.val, lambda: pair.a, lambda: pair._space):
        with pytest.raises(discarded) as error:
            call()
        assert str(error.value) == STALE % 'Q[3, 2]'


@pytest.mark.parametrize('cap', [1, 3, 8])
@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_the_handle_of_an_itemspace_that_is_held_keeps_working(handled, cap):
    """Of the handles of a run, those of the last ``cap`` keys work."""
    model = handled.mx_model
    discarded = handled._mx_sys.ItemDiscardedError
    space = model.P
    space._mx_set_item_cap(cap)
    handles = []
    for key in range(20):
        item = space[key]
        assert item.val() == 10 * key
        handles.append(item)
        del model.log[:]
        for old_key, old in enumerate(handles):
            if old_key > key - cap:         # held
                assert space[old_key] is old
                assert (old.i, old.val(), old._space) == (
                    old_key, 10 * old_key, old)
            else:
                with pytest.raises(discarded):
                    old.val()
                with pytest.raises(discarded):
                    old.i
        assert model.log == []              # held: nothing is calculated
    assert len({id(object_of(item)) for item in handles}) == min(cap, 20)
    assert len(set(map(id, handles))) == 20


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_handles_after_del_and_after_clear_items(handled):
    """``del`` leaves them as they are. The action makes them stale at once."""
    model = handled.mx_model
    discarded = handled._mx_sys.ItemDiscardedError
    space = model.P
    space._mx_set_item_cap(3)
    handles = [space[i] for i in (1, 2, 3)]
    objects = [object_of(item) for item in handles]
    assert [item.val() for item in handles] == [10, 20, 30]
    del model.log[:]

    for key in (2, 1, 3, 2, 9):
        del space[key]
    assert [space[i] for i in (1, 2, 3)] == handles
    assert [item.val() for item in handles] == [10, 20, 30]
    assert model.log == []

    space._mx_clear_items()
    for key, item in zip((1, 2, 3), handles):
        with pytest.raises(discarded) as error:
            item.val()
        assert str(error.value) == STALE % ('P[%d]' % key)
        with pytest.raises(discarded):
            item.rate
    # although the objects have their values, and are no other key's
    assert [(obj.i, obj._has_val, obj._v_val) for obj in objects] == [
        (1, True, 10), (2, True, 20), (3, True, 30)]

    # asked for again, each has a new handle and a new object, and what
    # was kept from before stays stale
    again = [space[i] for i in (1, 2, 3)]
    assert all(new is not old for new in again for old in handles)
    assert all(object_of(new) is not obj for new in again for obj in objects)
    assert [item.val() for item in again] == [10, 20, 30]
    assert model.log == [('val', 1), ('val', 2), ('val', 3)]
    for item in handles:
        with pytest.raises(discarded):
            item.val()

    # without a cap there is no handle, and an object that the script kept
    # answers after the action, as today
    space._mx_clear_items()
    space._mx_set_item_cap(None)
    plain = space[5]
    assert plain.val() == 50
    space._mx_clear_items()
    assert plain.val() == 50 and space[5] is not plain


@pytest.mark.parametrize('cap', [1, 2, 3, 7])
@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_a_formula_that_asks_for_more_than_the_cap_holds(handled, cap):
    """It raises, and the request that it could not make changes nothing.

    ``chain(n)`` of one key asks for the ``n`` keys after it. The cap has
    to hold them and the ItemSpace that is being calculated.
    """
    model = handled.mx_model
    in_use = handled._mx_sys.ItemInUseError
    space = model.P
    space._mx_set_item_cap(cap)
    item = space[1]

    # as many as the cap holds beside it
    assert item.chain(cap - 1) == sum(10 * (1 + k) for k in range(1, cap))
    assert held_by_thread(space) == list(range(1, cap + 1))
    handles = [space[key] for key in range(1, cap + 1)]
    way = thread_record(space).way
    del model.log[:]

    # one more
    with pytest.raises(in_use) as error:
        item.chain(cap)
    assert str(error.value) == (
        'P[1] would be discarded to make room for P[%d] while it is being '
        'calculated: the cap is %d' % (cap + 1, cap))
    assert type(error.value) is in_use
    assert isinstance(error.value, RuntimeError)
    # nothing has changed: what is held, in which order and by which
    # handles, the direction of the thread, and no value was calculated
    assert held_by_thread(space) == list(range(1, cap + 1))
    assert [space[key] for key in range(1, cap + 1)] == handles
    assert thread_record(space).way == way
    assert model.log == []
    assert [handle.val() for handle in handles] == [
        10 * key for key in range(1, cap + 1)]
    # the ItemSpace is no longer in use, and gives way to the next key
    assert not object_of(item)._mx_in_use
    assert space[cap + 1].val() == 10 * (cap + 1)
    assert held_by_thread(space) == list(range(2, cap + 2))
    with pytest.raises(handled._mx_sys.ItemDiscardedError):
        item.val()


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_every_point_that_needs_more_than_the_cap_raises(handled):
    """30 points that each ask for 9 others: under a cap of 7, and of 10."""
    space = handled.mx_model.P
    space._mx_set_item_cap(7)
    for key in range(30):
        with pytest.raises(handled._mx_sys.ItemInUseError):
            space[key].chain(9)
        assert len(held_by_thread(space)) <= 7

    space._mx_clear_items()
    space._mx_set_item_cap(10)
    for key in range(30):
        assert space[key].chain(9) == sum(10 * (key + k) for k in range(1, 10))
    assert held_by_thread(space) == list(range(29, 39))


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_the_mark_of_an_itemspace_in_use(handled):
    """Set while a Cells is called through the handle, and only then."""
    model = handled.mx_model
    space = model.P
    plain = space[1]
    assert plain._mx_in_use is False and plain.marked() is False

    space._mx_set_item_cap(2)
    item = space[1]
    obj = object_of(item)
    assert obj._mx_in_use is False
    assert item.marked() is True            # read while it is calculated
    assert obj._mx_in_use is False          # and taken off afterwards
    # a Cells of the object calls another on the object itself
    assert obj.marked() is False
    assert obj._mx_in_use is False

    # a call that comes through the handle while the object is in use
    # leaves the mark as it is
    assert item.still() == (True, True)
    assert obj._mx_in_use is False
    assert item.own() == 11                 # its own key, asked of the Space
    assert obj._mx_in_use is False

    # an error takes the mark off as well
    with pytest.raises(ZeroDivisionError):
        item.fails()
    assert obj._mx_in_use is False
    with pytest.raises(TypeError):
        item.at()                           # refused before it is marked
    assert obj._mx_in_use is False
    assert (item.val(), item.at(1), item.raw(2)) == (10, 2, 2)
    assert obj._mx_in_use is False

    # each object has its own
    assert item.next_val() == 20
    other = object_of(space[2])
    assert (obj._mx_in_use, other._mx_in_use) == (False, False)


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_an_itemspace_in_use_is_not_discarded(handled):
    """Not by the cap, and not by ``_mx_clear_items()``: nothing changes."""
    model = handled.mx_model
    in_use = handled._mx_sys.ItemInUseError
    space = model.P
    space._mx_set_item_cap(3)
    handles = {key: space[key] for key in (1, 2, 3)}
    assert [handles[key].val() for key in (1, 2, 3)] == [10, 20, 30]

    # one that is in use and is not the oldest does not stop the cap
    assert handles[3].next_val() == 40      # 1 goes for 4
    assert held_by_thread(space) == [2, 3, 4]
    assert handles[2].chain(2) == 70        # 3 and 4 are held
    # the oldest, in use
    with pytest.raises(in_use) as error:
        handles[2].chain(3)
    assert str(error.value) == (
        'P[2] would be discarded to make room for P[5] while it is being '
        'calculated: the cap is 3')
    assert held_by_thread(space) == [2, 3, 4]

    # _mx_clear_items() from within a calculation, whichever one is in
    # use: the newest here
    handles[4] = space[4]
    del model.log[:]
    for key in (4, 2, 3):
        with pytest.raises(in_use) as error:
            handles[key].clears()
        assert str(error.value) == (
            'P[%d] would be discarded by _mx_clear_items() while it is '
            'being calculated' % key)
        assert held_by_thread(space) == [2, 3, 4]
        assert [space[k] for k in (2, 3, 4)] == [handles[k] for k in (2, 3, 4)]
        assert [object_of(handles[k])._mx_gen for k in (2, 3, 4)] == [0, 0, 1]
        assert [handles[k].val() for k in (2, 3, 4)] == [20, 30, 40]
        assert not any(object_of(handles[k])._mx_in_use for k in (2, 3, 4))
    assert model.log == []
    # called by the script, it discards them
    space._mx_clear_items()
    assert held_by_thread(space) == []

    # a failed request leaves the direction of the thread as it was: the
    # second key of a thread may lie either way from the first
    space._mx_set_item_cap(1)
    with pytest.raises(in_use):
        space[5].next_val()                 # 6 would have been the second
    assert held_by_thread(space) == [5] and thread_record(space).way == 0
    assert space[4].val() == 40             # downwards
    assert thread_record(space).way == -1

    # two parameters
    pairs = model.Q
    pairs._mx_set_item_cap(1)
    with pytest.raises(in_use) as error:
        pairs[1, 5].far()
    assert str(error.value) == (
        'Q[1, 5] would be discarded to make room for Q[2, 5] while it is '
        'being calculated: the cap is 1')
    assert held_by_thread(pairs) == [(1, 5)] and pairs[1, 5].val() == 5
    pairs._mx_set_item_cap(2)
    assert pairs[1, 5].far() == 10


@pytest.mark.parametrize('cap', [1, 2, 3, 5, 8])
@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_random_steps_with_every_handle_kept(handled, cap):
    """3,000 steps: a handle answers for its own key, or raises.

    Every handle that the Space returns is kept. A step asks for a key,
    deletes one, calls ``_mx_clear_items()`` or uses one of the handles.
    A handle works if it is the one that its key has now, and raises
    ``ItemDiscardedError`` otherwise: it never gives the value of the key
    that has its object.
    """
    model = handled.mx_model
    discarded = handled._mx_sys.ItemDiscardedError
    rng = random.Random(2000 + cap)
    for space, keys, key_of, value in (
            (model.P, list(range(12)), lambda item: item.i,
             lambda key: 10 * key),
            (model.Q, [(a, b) for a in range(4) for b in range(3)],
             lambda item: (item.a, item.b), lambda key: key[0] * key[1])):
        space._mx_set_item_cap(cap)
        space._mx_set_item_order(False)     # the keys come in no order
        spec = Specification(cap)
        current = {}            # key -> the handle of the key that is held
        handles = []            # every handle, with its key
        steps = collections.Counter()

        def check(key, old):
            if current.get(key) is old:
                assert (key_of(old), old.val()) == (key, value(key))
                assert old._space is old
                return 'works'
            for call in (old.val, lambda: key_of(old), lambda: old._space):
                with pytest.raises(discarded):
                    call()
            return 'stale'

        for step in range(3000):
            kind = rng.random()
            if kind < 0.55:
                key = rng.choice(keys)
                kind, expected = spec.ask(key)
                item = space[key]
                if kind == 'held':
                    assert item is current[key]
                else:
                    assert all(item is not old for _, old in handles)
                    handles.append((key, item))
                assert object_of(item) is expected or kind == 'new'
                spec.record(key, object_of(item))
                current = {k: h for k, h in current.items()
                           if k in spec.objects}
                current[key] = item
                assert check(key, item) == 'works'
                steps[kind] += 1
            elif kind < 0.70:
                del space[rng.choice(keys)]
                steps['del'] += 1
            elif kind < 0.73:
                spec.clear()
                current.clear()
                space._mx_clear_items()
                steps['cleared'] += 1
            elif current and rng.random() < 0.5:
                key = rng.choice(list(current))     # one that is held
                steps[check(key, current[key])] += 1
            elif handles:
                steps[check(*rng.choice(handles))] += 1
            if step % 250 == 0:
                working = [old for key, old in handles
                           if check(key, old) == 'works']
                assert working == [current[key] for key in spec.order]
            assert held_by_thread(space) == spec.order
        kinds = ['held', 'new', 'del', 'cleared', 'works', 'stale']
        if len(keys) > cap:
            kinds.append('reused')
        assert all(steps[kind] > 20 for kind in kinds), steps


@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_a_copy_of_a_handle(handled):
    """It is a handle of the same ItemSpace, and goes stale with it."""
    space = handled.mx_model.P
    space._mx_set_item_cap(1)
    item = space[1]
    twin = copy.copy(item)
    assert twin is not item and type(twin) is type(item)
    assert object_of(twin) is object_of(item)
    assert (twin.val(), twin.i, twin.marked()) == (10, 1, True)
    assert not object_of(item)._mx_in_use

    space[2]
    for old in (item, twin):
        with pytest.raises(handled._mx_sys.ItemDiscardedError):
            old.val()
    # and so is a copy of a stale one
    with pytest.raises(handled._mx_sys.ItemDiscardedError):
        copy.copy(item).i


# -- threads

@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_each_thread_has_its_own_handles(handled):
    """What one thread discards leaves the handles of another as they are."""
    discarded = handled._mx_sys.ItemDiscardedError
    space = handled.mx_model.P
    space._mx_set_item_cap(2)               # before the threads start
    mine = space[7]
    assert mine.val() == 70

    def raises(call):
        try:
            call()
        except discarded as error:
            return str(error)
        return None

    with ThreadPoolExecutor(1) as pool:     # one other thread, kept alive
        def other(function, *args):
            return pool.submit(function, *args).result(timeout=60)

        theirs = other(lambda: space[7])
        assert theirs is not mine and object_of(theirs) is not object_of(mine)
        assert other(theirs.val) == 70

        # the other thread moves on: its handle goes stale, and mine does not
        assert other(lambda: [space[8].val(), space[9].val()]) == [80, 90]
        assert other(raises, theirs.val) == STALE % 'P[7]'
        assert mine.val() == 70 and space[7] is mine

        # the other thread discards everything it holds
        kept = other(lambda: space[9])
        assert other(space._mx_clear_items) is None
        assert other(raises, kept.val) == STALE % 'P[9]'
        assert mine.val() == 70 and space[7] is mine

        # and this thread what it holds
        kept = other(lambda: space[10])
        assert other(kept.val) == 100
        space._mx_clear_items()
        assert raises(mine.val) == STALE % 'P[7]'
        assert other(kept.val) == 100 and other(lambda: space[10]) is kept


@pytest.mark.parametrize('n_threads', [1, 4, 8])
@pytest.mark.parametrize('handled', BOTH, indirect=True)
def test_threads_that_keep_their_handles(handled, n_threads):
    """Each thread keeps the handles of a chunk: the last three work.

    The chunks are added in their order, so the total does not depend on
    which thread calculated which chunk.
    """
    discarded = handled._mx_sys.ItemDiscardedError
    space = handled.mx_model.P
    space._mx_set_item_cap(3)               # before the threads start

    def chunk(k):
        total = 0.0
        kept = []
        for i in range(k * CHUNK, (k + 1) * CHUNK):
            item = space[i]
            kept.append((i, item))
            total += item.val() * 0.1 + item.both(3) + item.at(2)
            assert item.next_val() == 10 * (i + 1)      # asks for the next key
        for i, item in kept[:-2]:           # the next key of the last is held
            with pytest.raises(discarded):
                item.val()
        for i, item in kept[-2:]:
            assert (item.i, item.val()) == (i, 10 * i)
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
    assert not space._mx_itemspaces


# -- the two errors, as _mx_sys.py makes them

def test_the_messages_of_a_handle(cap_sample, tmp_path):
    """In every export, whether or not it has the cap code."""
    mx_sys = import_export(cap_sample, tmp_path, 'ItemCap_messages')._mx_sys

    error = mx_sys.item_stale('P', (1,))
    assert type(error) is mx_sys.ItemDiscardedError
    assert str(error) == STALE % 'P[1]'
    assert str(mx_sys.item_stale('Q', (1, 'x', 2.5))) == (
        STALE % "Q[1, 'x', 2.5]")

    error = mx_sys.item_in_use('P', (1,), (2,), 3)
    assert type(error) is mx_sys.ItemInUseError
    assert str(error) == (
        'P[1] would be discarded to make room for P[2] while it is being '
        'calculated: the cap is 3')
    error = mx_sys.item_in_use('Q', (1, 'x'))
    assert type(error) is mx_sys.ItemInUseError
    assert str(error) == (
        "Q[1, 'x'] would be discarded by _mx_clear_items() while it is "
        'being calculated')


# ---------------------------------------------------------------------------
# An ItemSpace with child Spaces: the reuse of a tree

TREE_VARIANTS = {
    'on': {'use_item_cap': True},
    'on_noslots': {'use_item_cap': True, 'use_slots': False},
    'on_locked_child': {'use_item_cap': True, 'locked_spaces': ['P.C']},
}

# The Spaces below ``P`` of ``tree_sample`` by the path that leads to each
# from an ItemSpace of ``P``, a parent before its children.
TREE_PATHS = ['A', 'C', 'E', 'A.B']

# The classes of the Spaces below a capped Space, and those of the Spaces
# that are in no ItemSpace.
BELOW_CAPPED = {'_c_A', '_c_B', '_c_C', '_c_E', '_c_K'}
IN_NO_ITEMSPACE = {'_c_Flat', '_c_Under'}


@pytest.fixture(scope='module')
def tree_sample():
    """A model whose parameterized Spaces have child Spaces.

    ``P[i]`` has the child Spaces ``A``, ``C`` and ``E``, and ``A`` has
    ``B``. None of them is parameterized. Every Cells below ``P`` reads
    ``i``, of which each Space of the tree has its own copy, and three of
    the cached ones record their runs in ``log``. ``C`` reaches ``A``
    through a Reference, ``E`` has no Cells, and ``A.boom`` raises for an
    ``i`` of 3. ``A.marked`` reads the mark of its ItemSpace, and
    ``A.next_val`` asks ``P`` for the next ``i``: neither has a cache.
    Six References refer into the ItemSpace: ``P.short`` and ``C.a`` to
    ``A``, ``C.v`` and ``B.up2`` to ``A.val``, ``P.own`` to ``P.val``, and
    ``A.top`` to ``P``. ``C.fixed`` refers to ``A`` as an absolute
    Reference, and ``C.out`` to ``Flat``, so neither does.
    ``Q[a, b]`` has two parameters and the child Space ``K``,
    ``R[n]`` has no child Space, and ``Flat.Under`` is below a Space
    without parameters.
    """
    m = mx.new_model('ItemCapTree')
    m.log = []

    p = m.new_space('P', formula='lambda i: None')
    p.new_cells('val', formula='lambda: 10 * i')
    p.new_cells('at', formula='lambda t: i + t')
    p.new_cells('total', formula=(
        'lambda: val() + A.val() + A.at(2) + A.B.val() + C.at(3)'))
    p.new_cells('risky', formula='lambda: A.boom() + 1')

    a = p.new_space('A')
    a.new_cells('val', formula='lambda: log.append(("A.val", i)) or i + 1')
    a.new_cells('at', formula=(
        'lambda t: log.append(("A.at", i, t)) or 100 * i + t'))
    a.new_cells('raw', formula='lambda t: i * t')
    a.raw.is_cached = False
    a.new_cells('up', formula='lambda: _space._parent.val() + 1')
    a.new_cells('boom', formula='lambda: 6 / (i - 3)')
    # the ItemSpace is above ``A``, and ``P`` above the ItemSpace
    a.new_cells('marked', formula='lambda: _space._parent._mx_in_use')
    a.new_cells('next_val', formula=(
        'lambda: _space._parent._parent[i + 1].val()'))
    a.marked.is_cached = a.next_val.is_cached = False
    a.top = p                           # a Reference to the Space above
    p.short = a                         # a short name for a child Space
    p.own = p.val                       # and one for a Cells of its own

    b = a.new_space('B')
    b.new_cells('val', formula='lambda: log.append(("B.val", i)) or 1000 * i')
    b.new_cells('up', formula='lambda t: _space._parent.at(t) + 0.5')
    b.up2 = a.val                       # a Cells of the Space above

    c = p.new_space('C')
    c.a = a                             # a Reference to the Space beside it
    c.v = a.val                         # and one to a Cells of that Space
    c.new_cells('at', formula='lambda t: a.val() * t')

    p.new_space('E')                    # it has no Cells

    q = m.new_space('Q', formula='lambda a, b=2: None')
    q.new_cells('val', formula='lambda: a * b')
    k = q.new_space('K')
    k.new_cells('val', formula='lambda: a * b + 1')
    k.new_cells('at', formula='lambda t: a + b + t')

    r = m.new_space('R', formula='lambda n: None')
    r.new_cells('val', formula='lambda: 2 * n')

    f = m.new_space('Flat')             # in no ItemSpace, like the one below
    f.new_cells('one', formula='lambda: 1')
    f.new_space('Under').new_cells('two', formula='lambda: 2')

    # two References of a Space of the tree that do not refer into the
    # ItemSpace: an absolute one, and one to a Space outside
    c.set_ref('fixed', a, refmode='absolute')
    c.out = f

    yield m
    m.close()


def export_tree(tree_sample, root, name, variant):
    """Export ``tree_sample`` as the package ``name`` and import it."""
    kwargs = TREE_VARIANTS[variant]
    if 'locked_spaces' in kwargs:
        # a locked Space below a Space that is not locked is warned about
        with pytest.warns(UserWarning, match='below the parameterized'):
            return import_export(tree_sample, root, name, **kwargs)
    return import_export(tree_sample, root, name, **kwargs)


@pytest.fixture
def tree(tree_sample, tmp_path, request):
    """A package of ``tree_sample`` exported with the switch on."""
    variant = request.param
    return export_tree(
        tree_sample, tmp_path, 'ItemCapTree_' + variant, variant)


def tree_values(model, i):
    """What the tree of ``P[i]`` gives, each of its Spaces asked in turn."""
    p = model.P[i]
    return (
        p.val(), p.at(2), p.total(),
        p.A.val(), p.A.at(1), p.A.at(2), p.A.raw(3), p.A.up(),
        p.A.B.val(), p.A.B.up(4),
        p.C.at(3), p.C.a.val(),
        p.i, p.A.i, p.A.B.i, p.C.i, p.E.i)


def expected_tree_values(i):
    return (
        10 * i, i + 2,
        10 * i + (i + 1) + (100 * i + 2) + 1000 * i + 3 * (i + 1),
        i + 1, 100 * i + 1, 100 * i + 2, 3 * i, 10 * i + 1,
        1000 * i, 100 * i + 4 + 0.5,
        3 * (i + 1), i + 1,
        i, i, i, i, i)


def tree_objects(root):
    """The object of each Space of the tree of an ItemSpace of ``P``."""
    return [root] + [
        _mx_get(root, path) for path in TREE_PATHS]


def _mx_get(root, path):
    obj = root
    for name in path.split('.'):
        obj = getattr(obj, name)
    return obj


def cache_assigns(class_node):
    """The statements of ``__init__`` that assign the caches of a class."""
    return [
        ast.unparse(node) for node in method(class_node, '__init__').body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Attribute)
        and node.targets[0].attr.startswith(('_v_', '_has_'))]


def reuse_branch(class_node):
    """The statements of ``__call__`` that reuse the object of an ItemSpace.

    Those of the branch that is taken when the thread holds as many
    ItemSpaces as the cap, from the clearing of the object on.
    """
    for node in ast.walk(method(class_node, '__call__')):
        if (isinstance(node, ast.If) and ast.unparse(node.test)
                == 'len(_mx_items.held) >= _mx_cap'):
            stmts = [ast.unparse(stmt) for stmt in node.body]
            return stmts[stmts.index('_mx_root._mx_clear()'):]
    raise AssertionError('no reuse in __call__ of %s' % class_node.name)


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_every_space_below_a_capped_space_gets_clear(tree, request):
    """``_mx_clear()`` from the caches of the class, and nothing else."""
    classes = space_classes(tree)
    assert BELOW_CAPPED | IN_NO_ITEMSPACE < set(classes)

    for name in sorted(BELOW_CAPPED):
        clear = method(classes[name], '_mx_clear')
        assert clear is not None, name
        assert [arg.arg for arg in clear.args.args] == ['_self']
        # the statements that __init__ assigns the caches with, in its
        # order, so that the two cannot drift apart. No generation: the
        # object is reused with its ItemSpace
        assert [ast.unparse(node) for node in clear.body] == (
            cache_assigns(classes[name]) or ['pass']), name
        # none of the rest of the cap code, and none of its attributes
        for member in MEMBERS + ['__call__', '__delitem__', '_mx_new_item']:
            assert method(classes[name], member) is None, (name, member)
        assigned = {
            node.targets[0].attr
            for node in method(classes[name], '__init__').body
            if isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Attribute)}
        for attr in ('_mx_gen', '_mx_cap', '_mx_in_use', '_mx_tls',
                     '_mx_order'):
            assert attr not in assigned, (name, attr)
            assert attr not in (slots(classes[name]) or ()), (name, attr)

    assert ast.unparse(method(classes['_c_E'], '_mx_clear').body) == 'pass'
    assert cache_assigns(classes['_c_A']) == [
        '_self._v_val = None', '_self._has_val = False',
        '_self._v_at = {}',                 # ``raw`` has no cache
        '_self._v_up = None', '_self._has_up = False',
        '_self._v_boom = None', '_self._has_boom = False']

    # a Space that is in no ItemSpace is generated as without the switch
    for name in sorted(IN_NO_ITEMSPACE) + ['_c_ItemCapTree']:
        assert method(classes[name], '_mx_clear') is None, name

    # the class of a capped Space has the one that raises the generation
    for name in ('_c_P', '_c_Q', '_c_R'):
        body = [ast.unparse(node)
                for node in method(classes[name], '_mx_clear').body]
        assert body == ['_self._mx_gen += 1'] + cache_assigns(classes[name])

    locked = request.node.callspec.params['tree'] == 'on_locked_child'
    source = ast.unparse(classes['_c_C'])
    assert ('_mx_lock' in source) == locked


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_the_reuse_has_both_steps_for_each_space_of_the_tree(tree):
    """Direct calls, written from the static tree of the Space."""
    classes = space_classes(tree)

    expected = ['_mx_root._mx_clear()', '_mx_root._mx_itemspaces.clear()',
                '_self._mx_assign_params(_mx_root, i)']
    for path in TREE_PATHS:
        expected += ['_mx_root.%s._mx_clear()' % path,
                     '_self._mx_assign_params(_mx_root.%s, i)' % path]
    assert reuse_branch(classes['_c_P']) == expected

    # every argument of a Space with several parameters
    assert reuse_branch(classes['_c_Q']) == [
        '_mx_root._mx_clear()', '_mx_root._mx_itemspaces.clear()',
        '_self._mx_assign_params(_mx_root, a, b)',
        '_mx_root.K._mx_clear()',
        '_self._mx_assign_params(_mx_root.K, a, b)']

    # a Space without a child Space is reused as before
    assert reuse_branch(classes['_c_R']) == [
        '_mx_root._mx_clear()', '_mx_root._mx_itemspaces.clear()',
        '_self._mx_assign_params(_mx_root, n)']


@pytest.mark.parametrize('cap', [None] + CAPS)
@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_a_tree_gives_its_values_under_any_cap(tree, cap):
    """Every Cells of every Space of the tree, for each set of arguments."""
    model = tree.mx_model
    model.P._mx_set_item_cap(cap)
    model.Q._mx_set_item_cap(cap)

    keys = [i for i in range(1, 15) if i != 3]      # ``A.boom`` raises for 3
    for i in keys:
        assert tree_values(model, i) == expected_tree_values(i)
        assert model.P[i].A.boom() == 6 / (i - 3)
    for a in range(1, 5):
        for b in range(2, 5):
            item = model.Q[a, b]
            assert (item.val(), item.K.val(), item.K.at(7)) == (
                a * b, a * b + 1, a + b + 7)
            assert (item.K.a, item.K.b) == (a, b)

    # the trees that are left: as many as the cap, or all of them
    held = len(keys) if cap is None else min(cap, len(keys))
    roots = {id(object_of(model.P[i])) for i in keys[-held:]}
    assert len(roots) == held
    if cap is not None:
        assert held_by_thread(model.P) == keys[-held:]
        assert not model.P._mx_itemspaces


def test_a_tree_gives_the_values_of_a_model_without_the_switch(
        tree_sample, tmp_path):
    """Under a cap of 1, against the export that has no cap code."""
    plain = import_export(tree_sample, tmp_path, 'ItemCapTree_plain')
    capped = export_tree(tree_sample, tmp_path, 'ItemCapTree_capped', 'on')
    capped.mx_model.P._mx_set_item_cap(1)

    for i in [1, 2, 4, 5, 6, 7]:
        assert tree_values(capped.mx_model, i) == tree_values(
            plain.mx_model, i)
    assert len(plain.mx_model.P._mx_itemspaces) == 6
    assert held_by_thread(capped.mx_model.P) == [7]
    # the model without the switch has no way to clear a Space
    for space in walk_tree(plain.mx_model):
        assert not hasattr(space, '_mx_clear')


def walk_tree(model):
    """The Spaces of ``model`` and those of one ItemSpace of ``P``."""
    yield from model._mx_walk(skip_self=True)
    yield from model.P[1]._mx_walk()


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_reuse_keeps_the_objects_of_the_tree_and_clears_them(tree):
    """The same objects for the next arguments, emptied and rebound."""
    model = tree.mx_model
    model.P._mx_set_item_cap(1)

    first = model.P[1]
    objects = tree_objects(first._mx_root)
    assert [type(obj).__name__ for obj in objects] == [
        '_c_P', '_c_A', '_c_C', '_c_E', '_c_B']
    assert tree_values(model, 1) == expected_tree_values(1)
    assert model.log == [('A.val', 1), ('A.at', 1, 2), ('B.val', 1),
                         ('A.at', 1, 1), ('A.at', 1, 4)]
    reference = objects[2].a

    del model.log[:]
    second = model.P[2]
    assert second is not first
    root, a, c, e, b = tree_objects(second._mx_root)
    # the objects of the first, each with the new argument
    assert all(new is old for new, old in zip([root, a, c, e, b], objects))
    assert (root.i, a.i, c.i, e.i, b.i) == (2, 2, 2, 2, 2)
    # emptied before anything is asked of them
    assert (a._has_val, a._v_val, a._v_at) == (False, None, {})
    assert (a._has_up, a._has_boom, b._has_val) == (False, False, False)
    assert b._v_up == {} and c._v_at == {}
    assert not model.log
    # the Reference is the one it had, to the Space beside it
    assert c.a is reference is a

    assert tree_values(model, 2) == expected_tree_values(2)
    # each was calculated again, for the new argument
    assert model.log == [('A.val', 2), ('A.at', 2, 2), ('B.val', 2),
                         ('A.at', 2, 1), ('A.at', 2, 4)]


def without_step(package, root, step):
    """A copy of ``package`` whose reuse leaves out one step for the tree.

    ``step`` is ``'clear'`` or ``'assign'``: the calls of that step for
    the Spaces below an ItemSpace are taken out of ``__call__``. The
    object of the ItemSpace itself keeps both.
    """
    import shutil
    source = pathlib.Path(package.__file__).parent
    name = source.name + '_without_' + step
    shutil.copytree(source, root / name)
    path = root / name / '_mx_classes.py'
    pattern = {
        'clear': r'^ +_mx_root\.[\w.]+\._mx_clear\(\)\n',
        'assign': r'^ +_self\._mx_assign_params\(_mx_root\.[\w.]+, .*\)\n',
    }[step]
    text, count = re.subn(
        pattern, '', path.read_text(encoding='utf-8'), flags=re.M)
    assert count == len(TREE_PATHS) + 1         # those of ``P`` and ``Q``
    path.write_text(text, encoding='utf-8')
    return import_module_from(root, name)


@pytest.mark.parametrize('step, wrong', [
    # the values of the ItemSpace that had the object before are still there
    ('clear', {'A.val': 2, 'A.at': 101, 'B.val': 1000, 'C.at': 6,
               'total': 1130}),
    # the Spaces below still have the argument of that ItemSpace
    ('assign', {'A.val': 2, 'A.at': 101, 'B.val': 1000, 'C.at': 6,
                'total': 1130, 'A.raw': 3, 'A.i': 1, 'B.i': 1}),
])
def test_each_step_of_the_reuse_is_needed(tree_sample, tmp_path, step, wrong):
    """Without either one a tree gives wrong values, and no error.

    So the tests above would not pass if the generated reuse lost a step:
    here the step is taken out of the generated text by hand.
    """
    package = export_tree(tree_sample, tmp_path, 'ItemCapTree_steps', 'on')
    broken = without_step(package, tmp_path, step)

    def values(model, i):
        p = model.P[i]
        return {'P.val': p.val(), 'A.val': p.A.val(), 'A.at': p.A.at(1),
                'A.raw': p.A.raw(3), 'B.val': p.A.B.val(),
                'C.at': p.C.at(3), 'total': p.total(),
                'A.i': p.A.i, 'B.i': p.A.B.i}

    for model in (package.mx_model, broken.mx_model):
        model.P._mx_set_item_cap(1)
    assert values(broken.mx_model, 1) == values(package.mx_model, 1)
    right = values(package.mx_model, 2)
    got = values(broken.mx_model, 2)                # no error
    assert right == {'P.val': 20, 'A.val': 3, 'A.at': 201, 'A.raw': 6,
                     'B.val': 2000, 'C.at': 9, 'total': 2234,
                     'A.i': 2, 'B.i': 2}
    assert {name: got[name] for name in got if got[name] != right[name]} == (
        wrong)


@pytest.mark.parametrize('cap', [1, 3])
@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_a_formula_of_a_child_space_that_raises(tree, cap):
    """The error leaves the tree as it was, and the next one right."""
    model = tree.mx_model
    model.P._mx_set_item_cap(cap)

    assert model.P[2].A.boom() == -6.0
    for _ in range(2):                      # it is not kept, and raises again
        with pytest.raises(ZeroDivisionError):
            model.P[3].A.boom()
        root = object_of(model.P[3])
        assert (root.A._has_boom, root.A._v_boom) == (False, None)
    # through a Cells of the ItemSpace, which the handle marks as in use
    # while it runs: the mark is taken off
    with pytest.raises(ZeroDivisionError):
        model.P[3].risky()
    assert not root._mx_in_use and not root._has_risky

    # the rest of the tree gives its values, and so does the next one
    assert tree_values(model, 3) == expected_tree_values(3)
    assert model.P[4].A.boom() == 6.0
    assert model.P[4].risky() == 7.0
    assert tree_values(model, 4) == expected_tree_values(4)
    assert held_by_thread(model.P) == [2, 3, 4][-cap:]


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_clear_items_drops_the_trees(tree):
    """The objects are dropped with their child Spaces, not reused."""
    discarded = tree._mx_sys.ItemDiscardedError
    model = tree.mx_model
    model.P._mx_set_item_cap(2)

    handles = [model.P[1], model.P[2]]
    assert [tree_values(model, i) for i in (1, 2)] == [
        expected_tree_values(i) for i in (1, 2)]
    old = [obj for handle in handles
           for obj in tree_objects(handle._mx_root)]
    kept = handles[0]._mx_root.A            # a child Space that a script kept

    model.P._mx_clear_items()
    assert held_by_thread(model.P) == []
    for handle in handles:
        with pytest.raises(discarded):
            handle.val()
    # what the script kept is of a dropped object, and has its values
    assert (kept.i, kept._v_val) == (1, 2)

    # the order starts afresh, and the next trees are new objects
    assert tree_values(model, 1) == expected_tree_values(1)
    assert tree_values(model, 2) == expected_tree_values(2)
    new = [obj for i in (1, 2)
           for obj in tree_objects(model.P[i]._mx_root)]
    assert not {id(obj) for obj in new} & {id(obj) for obj in old}


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_without_a_cap_a_tree_is_as_today(tree):
    """Each ItemSpace has its own tree, and ``del`` drops it."""
    model = tree.mx_model
    assert model.P._mx_item_cap is None

    items = {i: model.P[i] for i in (1, 2, 4)}
    assert all(type(item).__name__ == '_c_P' for item in items.values())
    assert type(items[1].A).__name__ == '_c_A'      # and no handle below
    for i in items:
        assert tree_values(model, i) == expected_tree_values(i)
    objects = [obj for item in items.values() for obj in tree_objects(item)]
    assert len({id(obj) for obj in objects}) == 3 * (1 + len(TREE_PATHS))
    assert sorted(model.P._mx_itemspaces) == [1, 2, 4]

    # ``del`` and a new request: a new tree, which is calculated again
    del model.log[:]
    del model.P[2]
    assert model.P[2] is not items[2]
    assert model.P[2].A is not items[2].A
    assert tree_values(model, 2) == expected_tree_values(2)
    assert ('A.val', 2) in model.log
    # nothing has cleared the tree that the script kept
    assert (items[2].A._has_val, items[2].A._v_val) == (True, 3)

    model.P._mx_clear_items()
    assert not model.P._mx_itemspaces


def test_a_locked_child_space_is_cleared_with_its_itemspace(
        tree_sample, tmp_path):
    """It is generated as a locked Space is, with ``_mx_clear()`` added."""
    package = export_tree(
        tree_sample, tmp_path, 'ItemCapTree_lockedC', 'on_locked_child')
    plain = import_export(
        tree_sample, tmp_path, 'ItemCapTree_lockedC_off',
        locked_spaces=['P.C'])

    def text(pkg):
        path = pathlib.Path(pkg.__file__).parent / '_m_P' / '_mx_classes.py'
        return path.read_text(encoding='utf-8')

    # the module of the child Spaces is that of the export without the
    # switch, with the method added to each class and a class of handles
    # after each, and nothing else
    module = ast.parse(text(package))
    added = []
    for node in list(module.body):
        if isinstance(node, ast.ClassDef) and node.name.startswith('_h_'):
            added.append(node.name)
            module.body.remove(node)
        elif isinstance(node, ast.ClassDef):
            clear = method(node, '_mx_clear')
            added.append((node.name, ast.unparse(clear.body)))
            node.body.remove(clear)
    assert added == [
        ('_c_A', '\n'.join(cache_assigns(space_classes(package)['_c_A']))),
        '_h_A', ('_c_C', '_self._v_at = {}'), '_h_C',
        ('_c_E', 'pass'), '_h_E']
    assert ast.unparse(module) == ast.unparse(ast.parse(text(plain)))
    lock = '_self._mx_lock = _self._model._mx_lock'
    assert text(plain).count(lock) == 1

    model = package.mx_model
    model.P._mx_set_item_cap(1)
    locked = model.P[1]._mx_root.C
    assert locked._mx_lock is model._mx_lock
    for i in (1, 2, 4, 5):
        assert model.P[i]._mx_root.C is locked
        assert (locked.i, model.P[i].C.at(3)) == (i, 3 * (i + 1))
        assert locked._v_at == {3: 3 * (i + 1)}


N_TREE_POINTS = 48


@pytest.mark.parametrize('n_threads', [1, 4])
@pytest.mark.parametrize('cap', [1, 2])
@pytest.mark.parametrize('tree', ['on', 'on_noslots'], indirect=True)
def test_each_thread_has_its_own_trees(tree, cap, n_threads):
    """No thread reaches a Space of another thread's ItemSpaces."""
    model = tree.mx_model
    model.P._mx_set_item_cap(cap)           # before the threads start
    start = threading.Barrier(n_threads)
    keys = [i for i in range(4, 4 + N_TREE_POINTS)]

    def chunk(k):
        start.wait(timeout=60)
        seen = set()
        for i in keys[k::n_threads]:
            assert tree_values(model, i) == expected_tree_values(i)
            seen.update(id(obj) for obj in tree_objects(model.P[i]._mx_root))
        assert len(held_by_thread(model.P)) == cap
        return seen

    with ThreadPoolExecutor(n_threads) as pool:
        futures = [pool.submit(chunk, k) for k in range(n_threads)]
        seen = [future.result(timeout=120) for future in futures]

    # as many trees as the cap for each thread, and none in common
    for objects in seen:
        assert len(objects) == cap * (1 + len(TREE_PATHS))
    assert len(set().union(*seen)) == sum(len(objects) for objects in seen)
    assert not model.P._mx_itemspaces


# -- the handle over child Spaces

def handle_at(handle, path):
    """The handle that ``handle`` gives for the Space at ``path`` below it."""
    for name in path.split('.'):
        handle = getattr(handle, name)
    return handle


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_every_space_below_a_capped_space_gets_a_class_of_handles(
        tree, tree_sample):
    """One beside its class, as a capped Space has one, and no other.

    It has a method for each Cells of the Space, cached or not, and a
    property for each child Space. The handle of an ItemSpace has the
    properties for its own child Spaces.
    """
    classes = space_classes(tree)
    handles = handle_classes(tree)
    assert set(handles) == {'_h_P', '_h_Q', '_h_R'} | {
        '_h_' + name[len('_c_'):] for name in BELOW_CAPPED}

    spaces = {'A': tree_sample.P.A, 'B': tree_sample.P.A.B,
              'C': tree_sample.P.C, 'E': tree_sample.P.E,
              'K': tree_sample.Q.K}
    fixed = ['__init__', '_mx_stale', '__getattr__',
             '_space', '_parent', '_cells']
    # the References that refer into the ItemSpace: a property for each
    refs = {'A': ['top'], 'B': ['up2'], 'C': ['a', 'v'], 'E': [], 'K': []}
    for name, space in spaces.items():
        node = handles['_h_' + name]
        assert not node.bases
        # its slots whether or not the Space classes have theirs
        assert slots(node) == ['_mx_up', '_mx_space', '_mx_root', '_mx_gen']
        defined = [n.name for n in node.body if isinstance(n, ast.FunctionDef)]
        assert defined == (fixed + list(space.cells) + list(space.spaces)
                           + refs[name]), name
        for cells in space.cells:
            forward = method(node, cells)
            # the parameters of the Cells, with their defaults
            assert ast.unparse(forward.args) == ast.unparse(
                method(classes['_c_' + name], cells).args), (name, cells)
            # it calls that Cells of the object of its own Space, and the
            # mark it sets is that of the ItemSpace
            called = [ast.unparse(n.func) for n in ast.walk(forward)
                      if isinstance(n, ast.Call)
                      and ast.unparse(n.func).startswith('_self._mx_space.')]
            assert called == ['_self._mx_space.' + cells], (name, cells)
            assert '_mx_root._mx_in_use = True' in ast.unparse(forward)
        for child in space.spaces:
            made = method(node, child)
            assert [ast.unparse(d) for d in made.decorator_list] == [
                'property']
            assert ast.unparse(made.body[-1]) == (
                'return _m_%s._mx_classes._h_%s(_self, _self._mx_space.%s)'
                % (name, child, child))

    # the handle of an ItemSpace: a property for each of its child Spaces,
    # and the rest as before
    for name, children in (('P', ['A', 'C', 'E']), ('Q', ['K']), ('R', [])):
        node = handles['_h_' + name]
        assert slots(node) == ['_mx_root', '_mx_gen', '_mx_key']
        made = [n.name for n in node.body
                if isinstance(n, ast.FunctionDef) and n.decorator_list
                and n.name not in ('_space', '_cells')]
        assert made == children + (['short', 'own'] if name == 'P' else [])
        for child in children:
            assert ast.unparse(method(node, child).body[-1]) == (
                'return _m_%s._mx_classes._h_%s(_self, _self._mx_root.%s)'
                % (name, child, child))

    # the class of a Space names no class of handles: its Cells call each
    # other on the objects
    for name in sorted(BELOW_CAPPED):
        assert '_h_' not in ast.unparse(classes[name]), name


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_a_handle_gives_a_handle_for_a_child_space(tree):
    """At any depth, each made from the handle above it."""
    model = tree.mx_model
    model.P._mx_set_item_cap(2)
    item = model.P[1]
    root = item._mx_root

    for path, obj in zip(TREE_PATHS, tree_objects(root)[1:]):
        handle = handle_at(item, path)
        assert type(handle).__name__ == '_h_' + path.split('.')[-1]
        assert type(handle).__module__ == type(obj).__module__
        assert not hasattr(handle, '__dict__')
        # the object of its own Space, and the ItemSpace it is a part of
        assert handle._mx_space is obj
        assert handle._mx_root is root and handle._mx_gen == item._mx_gen
        # what it reads from the object of its Space
        assert (handle.i, handle._name, handle._model) == (
            1, obj._name, model)
        # the names of its own
        assert handle._space is handle
        assert sorted(handle._cells) == sorted(obj._cells)

    a, b = item.A, item.A.B
    assert a._parent is item and a._mx_up is item
    assert b._parent._mx_space is root.A and b._parent._parent is item
    # each read is another handle, of the same Space
    assert item.A is not a and item.A._mx_space is a._mx_space

    assert (a.val(), a.at(1), a.raw(3), a.up(), b.val(), b.up(4)) == (
        2, 101, 3, 11, 1000, 104.5)
    assert (a._cells['val'](), b._cells['up'](4)) == (2, 104.5)
    assert item.C.at(3) == 6 and item.E._cells == {}
    # a Reference to a Space outside the ItemSpace is read as it is
    assert item.C.out is model.Flat

    # a Space with several parameters
    model.Q._mx_set_item_cap(1)
    k = model.Q[3, 4].K
    assert type(k).__name__ == '_h_K'
    assert (k.a, k.b, k.val(), k.at(1)) == (3, 4, 13, 8)


@pytest.mark.parametrize('how', ['the cap', '_mx_clear_items()'])
@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_a_kept_child_handle_raises_once_its_itemspace_is_discarded(
        tree, how):
    """Where the object of the child Space answers for other arguments.

    The kept reference of section 5.9 of the design: whatever it is asked,
    a Cells, a parameter, a Reference or a Space below it.
    """
    discarded = tree._mx_sys.ItemDiscardedError
    model = tree.mx_model
    model.P._mx_set_item_cap(1)

    item = model.P[1]
    a, b, c, e = item.A, item.A.B, item.C, item.E
    bound, cells = a.val, a._cells
    assert (a.val(), b.val(), c.at(3)) == (2, 1000, 6)
    child = a._mx_space

    if how == 'the cap':
        assert model.P[2].A.val() == 3
        # the object has the values of the arguments that followed
        assert (child.i, child.val(), child.B.val()) == (2, 3, 2000)
    else:
        model.P._mx_clear_items()
    del model.log[:]

    calls = [lambda: a.val(), lambda: a.at(1), lambda: a.raw(3),
             lambda: a.up(), lambda: a.boom(), lambda: a.marked(),
             lambda: a.next_val(), lambda: b.val(), lambda: b.up(4),
             lambda: c.at(3), bound, cells['val'], lambda: cells['at'](1),
             lambda: a.B, lambda: a._space, lambda: a._cells,
             lambda: a._parent, lambda: b._parent, lambda: c.a,
             lambda: e.i, lambda: hasattr(a, 'i'),
             lambda: getattr(b, 'i', None),
             lambda: item.A, lambda: item.C, lambda: item.E]
    names = ['i', '_name', '_model', '_mx_clear', '_f_val', '_v_val',
             'nosuch']
    for call in calls + [lambda name=name: getattr(a, name)
                         for name in names]:
        with pytest.raises(discarded) as error:
            call()
        # the message of the ItemSpace, which is what was discarded
        assert str(error.value) == STALE % 'P[1]'
        assert type(error.value) is discarded
    assert model.log == []                  # nothing was calculated


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_a_call_through_a_child_handle_marks_the_itemspace_in_use(tree):
    """While the Cells runs, and only then."""
    model = tree.mx_model
    model.P._mx_set_item_cap(2)
    item = model.P[1]
    root = item._mx_root

    assert root._mx_in_use is False
    assert item.A.marked() is True          # read while it is calculated
    assert root._mx_in_use is False         # and taken off afterwards
    # on the object of the child Space itself nothing is marked
    assert root.A.marked() is False
    assert root._mx_in_use is False

    # an error takes the mark off as well
    other = model.P[3]
    with pytest.raises(ZeroDivisionError):
        other.A.boom()
    assert other._mx_root._mx_in_use is False
    with pytest.raises(TypeError):
        item.A.at()                         # refused before it is marked
    assert root._mx_in_use is False
    # each ItemSpace has its own mark
    assert (item.A.marked(), other.A.marked()) == (True, True)
    assert (root._mx_in_use, other._mx_root._mx_in_use) == (False, False)


@pytest.mark.parametrize('cap', [1, 2])
@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_a_cells_of_a_child_space_that_asks_for_the_next_key(tree, cap):
    """Under a cap of 1 the request would take the object of its own
    ItemSpace, which is in use: it raises, and nothing has changed."""
    in_use = tree._mx_sys.ItemInUseError
    model = tree.mx_model
    model.P._mx_set_item_cap(cap)
    item = model.P[1]

    if cap == 1:
        with pytest.raises(in_use) as error:
            item.A.next_val()
        assert str(error.value) == (
            'P[1] would be discarded to make room for P[2] while it is '
            'being calculated: the cap is 1')
        assert held_by_thread(model.P) == [1]
    else:
        assert item.A.next_val() == 20      # a cap that holds both
        assert held_by_thread(model.P) == [1, 2]
    assert item._mx_root._mx_in_use is False
    assert (item.A.i, item.A.val(), item.val()) == (1, 2, 10)


@pytest.mark.parametrize('tree', ['on', 'on_noslots'], indirect=True)
def test_what_a_child_handle_does_not_take(tree):
    """No ItemSpace, no assignment, and none of Python's own names."""
    discarded = tree._mx_sys.ItemDiscardedError
    model = tree.mx_model
    model.P._mx_set_item_cap(1)
    a = model.P[1].A

    with pytest.raises(TypeError):
        a[1]
    with pytest.raises(TypeError):
        a(1)
    for name in ('x', 'i', 'val', 'B', '_parent'):
        with pytest.raises(AttributeError):
            setattr(a, name, 0)
    assert (a.i, a.val()) == (1, 2)
    with pytest.raises(AttributeError):
        a.__getitem__
    assert not hasattr(a, '__len__')

    # a copy is a second handle of the same child Space
    twin = copy.copy(a)
    assert twin is not a and type(twin) is type(a)
    assert twin._mx_space is a._mx_space and twin._mx_up is a._mx_up
    assert (twin._mx_root, twin._mx_gen) == (a._mx_root, a._mx_gen)
    assert twin.val() == 2
    model.P[2]
    with pytest.raises(discarded):
        twin.val()


@pytest.mark.parametrize('cap', [1, 2, 3, 5])
@pytest.mark.parametrize('tree', ['on', 'on_noslots'], indirect=True)
def test_random_steps_with_every_child_handle_kept(tree, cap):
    """A child handle answers for its own arguments, or it raises."""
    discarded = tree._mx_sys.ItemDiscardedError
    model = tree.mx_model
    model.P._mx_set_item_cap(cap)
    model.P._mx_set_item_order(False)       # the keys come in any order
    rng = random.Random(100 + cap)

    kept = []                               # i, and the handles of A and B
    answered = raised = 0
    for _ in range(600):
        if rng.random() < 0.04:
            model.P._mx_clear_items()
        i = rng.choice([1, 2, 4, 5, 6, 7, 8, 9])
        item = model.P[i]
        kept.append((i, item.A, item.A.B))
        # those just made, and some that were kept from earlier steps
        for j, a, b in kept[-1:] + rng.sample(kept, min(len(kept), 8)):
            stale = a._mx_root._mx_gen != a._mx_gen
            try:
                values = (a.val(), a.i, b.val(), b.up(1))
            except discarded:
                assert stale
                raised += 1
                continue
            assert not stale
            assert values == (j + 1, j, 1000 * j, 100 * j + 1.5)
            answered += 1
    assert answered >= 600 and raised > 100


@pytest.mark.parametrize('n_threads', [1, 4])
@pytest.mark.parametrize('tree', ['on', 'on_noslots'], indirect=True)
def test_threads_that_keep_their_child_handles(tree, n_threads):
    """Each thread keeps those of its keys: the last two work."""
    discarded = tree._mx_sys.ItemDiscardedError
    model = tree.mx_model
    model.P._mx_set_item_cap(2)             # before the threads start
    start = threading.Barrier(n_threads)
    keys = list(range(4, 4 + N_TREE_POINTS))

    def chunk(k):
        start.wait(timeout=60)
        kept = []
        for i in keys[k::n_threads]:
            a = model.P[i].A
            kept.append((i, a))
            assert (a.val(), a.B.val()) == (i + 1, 1000 * i)
        for i, a in kept[:-2]:
            with pytest.raises(discarded):
                a.val()
        for i, a in kept[-2:]:
            assert (a.i, a.val(), a.B.up(1)) == (i, i + 1, 100 * i + 1.5)
        return len(kept)

    with ThreadPoolExecutor(n_threads) as pool:
        futures = [pool.submit(chunk, k) for k in range(n_threads)]
        assert sum(future.result(timeout=120)
                   for future in futures) == N_TREE_POINTS


# -- References that refer into the same ItemSpace

def handle_ref(class_node, name):
    """The last three statements of the property for a Reference."""
    return [ast.unparse(node) for node in method(class_node, name).body[1:]]


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_the_handles_have_a_property_for_a_reference_into_the_itemspace(
        tree):
    """The path of the Reference, from the object and from the handle."""
    handles = handle_classes(tree)

    # to a Space: the handle of that Space, if the object has that Space
    assert handle_ref(handles['_h_P'], 'short') == [
        '_mx_ref = _self._mx_root.short',
        'if _mx_ref is _self._mx_root.A:\n    return _self.A',
        'return _mx_ref']
    assert handle_ref(handles['_h_C'], 'a') == [
        '_mx_ref = _self._mx_space.a',
        'if _mx_ref is _self._mx_space._parent.A:\n'
        '    return _self._parent.A',
        'return _mx_ref']
    assert handle_ref(handles['_h_A'], 'top') == [
        '_mx_ref = _self._mx_space.top',
        'if _mx_ref is _self._mx_space._parent:\n    return _self._parent',
        'return _mx_ref']
    # to a Cells: the method of the handle, compared by what it is bound to
    assert handle_ref(handles['_h_P'], 'own') == [
        '_mx_ref = _self._mx_root.own',
        'if _mx_ref == _self._mx_root.val:\n    return _self.val',
        'return _mx_ref']
    assert handle_ref(handles['_h_C'], 'v') == [
        '_mx_ref = _self._mx_space.v',
        'if _mx_ref == _self._mx_space._parent.A.val:\n'
        '    return _self._parent.A.val',
        'return _mx_ref']
    assert handle_ref(handles['_h_B'], 'up2') == [
        '_mx_ref = _self._mx_space.up2',
        'if _mx_ref == _self._mx_space._parent.val:\n'
        '    return _self._parent.val',
        'return _mx_ref']
    # each checks the handle first, as every other member does
    for name, ref in (('P', 'short'), ('P', 'own'), ('A', 'top'),
                      ('B', 'up2'), ('C', 'a'), ('C', 'v')):
        made = method(handles['_h_' + name], ref)
        assert [ast.unparse(d) for d in made.decorator_list] == ['property']
        assert ast.unparse(made.body[0]) == (
            'if _self._mx_root._mx_gen != _self._mx_gen:\n'
            '    raise _self._mx_stale()')

    # none for a Reference that does not refer into the ItemSpace, nor
    # for the References of the model
    for name in ('_h_C', '_h_P', '_h_A'):
        for ref in ('fixed', 'out', 'log'):
            assert method(handles[name], ref) is None, (name, ref)


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_a_reference_into_the_itemspace_is_read_as_a_handle(tree):
    """A Space as its handle, and a Cells as the method of a handle."""
    model = tree.mx_model
    model.P._mx_set_item_cap(2)
    item = model.P[1]
    root = item._mx_root

    # the short name of a child Space, as lifelib's simplelife has ``pol``
    short = item.short
    assert type(short).__name__ == '_h_A'
    assert short._mx_space is root.A and short._mx_up is item
    assert (short.val(), short.B.val()) == (2, 1000)
    # from a child Space to the one beside it: up to the handle of the
    # ItemSpace, and down
    beside = item.C.a
    assert type(beside).__name__ == '_h_A'
    assert beside._mx_space is root.A and beside._mx_up is item
    # to the Space above, which is the ItemSpace: its handle
    assert item.A.top is item
    assert item.A.B._parent.top is item

    # a Cells: the method of the handle of its Space
    for cells, space, name, value in (
            (item.C.v, root.A, 'val', 2), (item.A.B.up2, root.A, 'val', 2),
            (item.own, root, 'val', 10)):
        handle = cells.__self__
        assert cells.__name__ == name
        assert type(handle).__name__ == '_h_' + space._name
        # the object of the Space that the handle is for
        assert getattr(handle, '_mx_space', handle._mx_root) is space
        assert cells() == value
    assert item.own.__self__ is item
    assert item.C.v.__self__._mx_space is root.A

    # what does not refer into the ItemSpace is read as it is: the
    # absolute Reference is to the child Space of ``P`` itself
    assert item.C.fixed is model.P.A and item.C.fixed is not root.A
    assert item.C.out is model.Flat
    assert item.log is model.log and item.A.log is model.log

    # in the objects the References are as they were: a formula reads
    # the object, not a handle
    assert root.short is root.A and root.C.a is root.A
    assert root.A.top is root and root.C.v.__self__ is root.A
    assert tree_values(model, 1) == expected_tree_values(1)


@pytest.mark.parametrize('how', ['the cap', '_mx_clear_items()'])
@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_what_was_read_through_a_reference_raises_once_discarded(tree, how):
    """Where the object answered for other arguments, with no error."""
    discarded = tree._mx_sys.ItemDiscardedError
    model = tree.mx_model
    model.P._mx_set_item_cap(1)

    item = model.P[1]
    short, beside, top = item.short, item.C.a, item.A.top
    cells, own, up2 = item.C.v, item.own, item.A.B.up2
    assert (short.val(), beside.at(1), top.val()) == (2, 101, 10)
    assert (cells(), own(), up2()) == (2, 10, 2)
    child = short._mx_space

    if how == 'the cap':
        assert model.P[2].short.val() == 3
        assert child.val() == 3             # what the object answers now
    else:
        model.P._mx_clear_items()
    del model.log[:]

    calls = [lambda: short.val(), lambda: beside.at(1), lambda: top.val(),
             cells, own, up2, lambda: short.i, lambda: beside.B,
             lambda: item.short, lambda: item.own, lambda: item.C]
    for call in calls:
        with pytest.raises(discarded) as error:
            call()
        assert str(error.value) == STALE % 'P[1]'
    assert model.log == []


@pytest.mark.parametrize('tree', list(TREE_VARIANTS), indirect=True)
def test_a_cells_called_through_a_reference_marks_the_itemspace(tree):
    """A request that would take its object raises, as through the name."""
    in_use = tree._mx_sys.ItemInUseError
    model = tree.mx_model
    model.P._mx_set_item_cap(1)
    item = model.P[1]

    assert item.short.marked() is True and item.C.a.marked() is True
    assert item._mx_root._mx_in_use is False
    for space in (item.short, item.C.a):
        with pytest.raises(in_use) as error:
            space.next_val()
        assert str(error.value) == (
            'P[1] would be discarded to make room for P[2] while it is '
            'being calculated: the cap is 1')
    assert held_by_thread(model.P) == [1]
    assert (item.short.i, item.short.val()) == (1, 2)


@pytest.mark.parametrize('tree', ['on', 'on_noslots'], indirect=True)
def test_a_reference_that_was_assigned_before_the_run(tree):
    """The handle gives what the object has, as it is."""
    model = tree.mx_model
    model.P.C.a = model.Flat                # no longer into the ItemSpace
    model.P._mx_set_item_cap(1)

    for i in (1, 2):
        item = model.P[i]
        assert item.C.a is model.Flat and item._mx_root.C.a is model.Flat
        # the others are as exported
        assert type(item.short).__name__ == '_h_A'
        assert item.C.v.__self__._mx_space is item._mx_root.A


@pytest.mark.parametrize('tree', ['on', 'on_noslots'], indirect=True)
def test_without_a_cap_a_reference_is_read_from_the_object(tree):
    """No handle is involved, as for everything else without a cap."""
    model = tree.mx_model
    item = model.P[1]
    assert type(item).__name__ == '_c_P'
    assert item.short is item.A and item.C.a is item.A
    assert item.A.top is item and item.C.v.__self__ is item.A
    assert item.own() == 10 and item.own.__self__ is item


def test_a_reference_to_what_was_deleted_gets_no_property(tmp_path):
    """The export writes :obj:`None` for such a Reference, as before."""
    m = mx.new_model('Gone')
    p = m.new_space('P', formula='lambda i: None')
    p.new_cells('val', formula='lambda: 10 * i')
    p.new_cells('tmp', formula='lambda: 1')
    child = p.new_space('A')
    p.gone = p.tmp                      # to a Cells, and to a child Space,
    p.lost = child                      # both of which are deleted
    del p.tmp
    del p.A
    try:
        Exporter(m, tmp_path / 'Gone_nomx', use_item_cap=True).export()
    finally:
        m.close()

    source = (tmp_path / 'Gone_nomx' / '_mx_classes.py').read_text(
        encoding='utf-8')
    assert '_self.gone = None' in source and '_self.lost = None' in source
    handle = {node.name: node for node in ast.parse(source).body
              if isinstance(node, ast.ClassDef)}['_h_P']
    assert method(handle, 'gone') is None and method(handle, 'lost') is None

