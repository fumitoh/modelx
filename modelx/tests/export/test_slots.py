"""Tests for exporting Space classes that declare ``__slots__``.

The exporter emits one ``__slots__`` entry per attribute the generated code
assigns on a Space instance. A name left out of ``__slots__`` is not a
compile-time error but an ``AttributeError`` the first time the exported model
runs, so the tests below check the two in both directions:

* every attribute a ``use_slots=False`` export assigns at run time is declared
  by the matching ``use_slots=True`` class, and
* the ``use_slots=False`` output is exactly the ``use_slots=True`` output with
  the ``__slots__`` declarations taken out.
"""
import ast
import math
import pathlib
import re
import types
from contextlib import closing
from inspect import signature

import pandas as pd
import pytest

import modelx as mx
from modelx.export.exporter import Exporter
from export_helpers import import_export, macro_namespace


sample_dir = pathlib.Path(__file__).parent / 'samples'

# A whole ``__slots__`` declaration together with the blank line the
# class_template reserves for it. Anchored on the class statement so that a
# Cells docstring holding a line that looks like one cannot match.
SLOTS_BLOCK = re.compile(
    r"(?m)^(class _c_\w+\(_mx_sys\.BaseSpace\):\n)\n"
    r"    __slots__ = \(\n(?:[^\n]*\n)*?    \)\n")

ARGVALS = (1, 2)


# ---------------------------------------------------------------------------
# Helpers

def export_both(model, tmp_path, name='Sample'):
    """Export ``model`` with and without ``__slots__``.

    Returns ``(no_slots_package, slots_package)``, both imported.
    """
    return (import_export(model, tmp_path, name + '_noslots', use_slots=False),
            import_export(model, tmp_path, name + '_slots'))


def walk_spaces(parent):
    """Yield every Space below ``parent``, ItemSpaces included."""
    for space in parent._mx_walk(skip_self=True):
        yield space
        for item in list(getattr(space, '_mx_itemspaces', {}).values()):
            yield from walk_spaces(item)
            yield item


def space_paths(model):
    """Map each Space class to its path in the named Space tree."""
    paths = {}
    for space in model._mx_walk(skip_self=True):
        names = []
        parent = space
        while parent is not model:
            names.append(parent._name)
            parent = parent._parent
        paths[type(space)] = '.'.join(reversed(names))
    return paths


def declared_slots(cls):
    """Names of the slots cls and its bases use.

    CPython mangles private slot names. Fast can also put a descriptor
    for a thread-local table over an existing slot.
    """
    names = set()
    for klass in cls.__mro__:
        attrs = vars(klass)
        names.update(name for name, value in attrs.items()
                     if isinstance(value, types.MemberDescriptorType))
        names.update(name for name in attrs.get('__slots__', ())
                     if isinstance(attrs.get(name), property))
    return names


def exercise(space, depth=0, max_depth=3):
    """Call every Cells and create ItemSpaces, recursively.

    Cells that need arguments the caller cannot guess simply raise; the point
    is to assign as many attributes as possible, not to get right answers.
    """
    for sp in space._mx_walk():
        for cells in getattr(sp, '_cells', {}).values():
            for args in ((), (ARGVALS[0],), ARGVALS):
                try:
                    cells(*args)
                except Exception:
                    continue
                break
        if callable(sp) and depth < max_depth:
            params = signature(sp).parameters
            if not params:
                continue
            for val in ARGVALS:
                try:
                    item = sp(*([val] * len(params)))
                except Exception:
                    continue
                exercise(item, depth + 1, max_depth)


def generated_modules(root):
    return sorted(root.rglob('_mx_classes.py')) + [root / '_mx_model.py']


# ---------------------------------------------------------------------------
# The model under test

@pytest.fixture(scope='module')
def kitchen_sink(tmp_path_factory):
    """A model exercising every category of exported Space attribute.

    ``Parent`` is parameterized, so its parameter is assigned on ``Child`` and
    ``GrandChild`` too, and ``Child``'s parameters are assigned on
    ``GrandChild``. That propagation is what makes ``__slots__`` easy to get
    wrong, and no on-disk sample covers it together with the other kinds.
    """
    m = mx.new_model('SlotsSample')

    # Model-level (global) Reference
    m.GlobalConst = 7

    other = m.new_space('Other')
    other.tag = 'other'

    parent = m.new_space('Parent')
    child = parent.new_space('Child')
    grandchild = child.new_space('GrandChild')

    parent.parameters = ('x',)
    child.parameters = ('y', 'z')

    @mx.defcells(space=parent)
    def parent_total():
        return x + GlobalConst

    @mx.defcells(space=child)
    def child_sum():
        return x + y + z

    @mx.defcells(space=child)
    def scaled(n):
        return n * ratio

    @mx.defcells(space=child)
    def uncached(n):
        return n + x

    child.uncached.is_cached = False

    @mx.defcells(space=grandchild)
    def deepest():
        return x * y * z

    # References of every kind ref_value() handles
    child.ratio = 2.5                       # literal float
    child.label = 'child'                   # literal str
    child.flag = True                       # literal bool
    child.nothing = None                    # literal None
    child.math = math                       # module
    child.pickled = [1, 2, 3]               # pickled
    child.set_ref('sibling', other, refmode='absolute')      # Interface
    child.set_ref('up', parent, refmode='auto')              # Interface

    grandchild.new_pandas(
        'table', 'table.csv',
        pd.DataFrame({'a': [1, 2, 3], 'b': [4.0, 5.0, 6.0]}),
        file_type='csv')

    @mx.defmacro
    def sample_macro(a):
        return a + mx_model.GlobalConst

    yield m
    m.close()


@pytest.fixture(scope='module')
def kitchen_sink_exports(kitchen_sink, tmp_path_factory):
    path = tmp_path_factory.mktemp('slots')
    no_slots, slots = export_both(kitchen_sink, path, 'SlotsSample')
    exercise(no_slots.mx_model)
    exercise(slots.mx_model)
    return no_slots, slots


@pytest.fixture(scope='module')
def kitchen_sink_runtime(kitchen_sink, tmp_path_factory, open_runtime):
    path = tmp_path_factory.mktemp('runtime_slots')
    with open_runtime(kitchen_sink, path, 'RuntimeDict', use_slots=False) as no_slots:
        with open_runtime(kitchen_sink, path, 'RuntimeSlots') as slots:
            exercise(no_slots)
            exercise(slots)
            yield no_slots, slots


# ---------------------------------------------------------------------------
# The equivalence test: __slots__ must cover everything actually assigned

SAMPLE_MODELS = [
    'ConstExample', 'FixedMortgage', 'ModelPath', 'NestedParams',
    'NestedSpace', 'Options', 'PandasData', 'Params', 'RelativeRefs',
    'RelativeRefs2', 'SampleSubscript',
]

# EmptyModel has no Space at all, so it has nothing to declare slots for.
BYTE_IDENTICAL_MODELS = SAMPLE_MODELS + ['EmptyModel']


def assert_slots_cover_dicts(no_slots, slots):
    """Every attribute the unslotted runtime assigns must have a slot."""
    dict_paths = space_paths(no_slots)
    used = {}
    for space in walk_spaces(no_slots):
        key = dict_paths[type(space)]
        used.setdefault(key, set()).update(vars(space))

    slot_paths = space_paths(slots)
    available = {}
    for space in walk_spaces(slots):
        available[slot_paths[type(space)]] = declared_slots(type(space))

    assert used, 'the model under test has no Spaces'
    for key, names in sorted(used.items()):
        assert key in available
        assert not (names - available[key]), (
            '%s assigns %s but does not declare it in __slots__'
            % (key, sorted(names - available[key])))


@pytest.mark.parametrize('name', SAMPLE_MODELS)
def test_slots_cover_assigned_attributes(name, tmp_path, open_runtime):
    with closing(mx.read_model(sample_dir / name)) as m:
        with open_runtime(m, tmp_path, name + '_dict', use_slots=False) as no_slots:
            with open_runtime(m, tmp_path, name + '_slots') as slots:
                exercise(no_slots)
                exercise(slots)
                assert_slots_cover_dicts(no_slots, slots)


def test_slots_cover_assigned_attributes_kitchen_sink(kitchen_sink_runtime):
    assert_slots_cover_dicts(*kitchen_sink_runtime)


def test_slots_cover_class_body_assignments(kitchen_sink_exports):
    """Static counterpart of the run-time check above.

    Reads the generated source instead of running it, so a Space whose Cells
    the run-time check could not call is still covered.
    """
    _, slots = kitchen_sink_exports
    root = pathlib.Path(slots.__file__).parent
    checked = 0
    for path in root.rglob('_mx_classes.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            declared = set()
            assigned = set()
            for sub in ast.walk(node):
                if not isinstance(sub, (ast.Assign, ast.AugAssign)):
                    continue
                targets = (sub.targets if isinstance(sub, ast.Assign)
                           else [sub.target])
                for target in targets:
                    if (isinstance(target, ast.Name)
                            and target.id == '__slots__'):
                        declared = {elt.value for elt in sub.value.elts}
                    elif (isinstance(target, ast.Attribute)
                          and isinstance(target.value, ast.Name)
                          and target.value.id in
                          ('_self', '_mx_space', 'other')):
                        assigned.add(target.attr)
            assert declared, '%s declares no __slots__' % node.name
            assert not (assigned - declared), (
                '%s assigns %s but does not declare it in __slots__'
                % (node.name, sorted(assigned - declared)))
            checked += 1

    assert checked == 4    # Other, Parent, Child, GrandChild


def test_inherited_parameters_are_declared(kitchen_sink_runtime):
    """The parameters of every parameterized ancestor need a slot.

    ``__call__`` assigns them through ``_mx_assign_params`` and
    ``_mx_copy_params`` on every Space in the subtree, not just on the Space
    that owns the formula.
    """
    _, slots = kitchen_sink_runtime
    child = type(slots.Parent.Child)
    grandchild = type(slots.Parent.Child.GrandChild)

    assert 'x' in child.__slots__
    assert set(('x', 'y', 'z')) <= set(grandchild.__slots__)


# ---------------------------------------------------------------------------
# use_slots=False must reproduce the previous output exactly

def strip_slots(code):
    return SLOTS_BLOCK.sub(r'\1', code)


@pytest.mark.parametrize('name', BYTE_IDENTICAL_MODELS)
def test_use_slots_false_output_unchanged(name, tmp_path):
    """``use_slots=False`` output is the slots output minus the declarations.

    The declarations are the only difference the flag is allowed to make, so
    the two exports must match once they are removed.
    """
    m = mx.read_model(sample_dir / name)
    try:
        no_slots_dir = tmp_path / 'noslots'
        slots_dir = tmp_path / 'slots'
        Exporter(m, no_slots_dir, use_slots=False).export()
        Exporter(m, slots_dir, use_slots=True).export()

        checked = 0
        for plain in generated_modules(no_slots_dir):
            slotted = slots_dir / plain.relative_to(no_slots_dir)
            assert slotted.exists()
            plain_code = plain.read_text(encoding='utf-8')
            slotted_code = slotted.read_text(encoding='utf-8')
            if '(_mx_sys.BaseSpace):' in slotted_code:
                assert '__slots__' in slotted_code
            assert strip_slots(slotted_code) == plain_code
            checked += 1

        assert checked
    finally:
        m.close()


def test_mx_sys_is_copied_verbatim(tmp_path):
    """_mx_sys.py is a static template and does not depend on the flag."""
    from modelx.export import exporter

    m = mx.read_model(sample_dir / 'Options')
    try:
        source = (pathlib.Path(exporter.__file__).parent
                  / '_mx_sys.py').read_bytes()
        for use_slots in (False, True):
            out = tmp_path / str(use_slots)
            Exporter(m, out, use_slots=use_slots).export()
            assert (out / '_mx_sys.py').read_bytes() == source
    finally:
        m.close()


# ---------------------------------------------------------------------------
# Instance layout

def test_spaces_have_no_dict_under_slots(kitchen_sink_runtime):
    no_slots, slots = kitchen_sink_runtime

    for space in walk_spaces(slots):
        assert not hasattr(space, '__dict__'), type(space).__name__

    # The Model class is deliberately left alone.
    assert hasattr(slots, '__dict__')

    # Adding __slots__ to the _mx_sys base classes does not take the __dict__
    # away from classes that declare none of their own.
    for space in walk_spaces(no_slots):
        assert hasattr(space, '__dict__'), type(space).__name__


def test_weakref_unsupported_under_slots(kitchen_sink_runtime):
    """Documented consequence: no __weakref__ slot is declared."""
    import weakref

    no_slots, slots = kitchen_sink_runtime
    weakref.ref(no_slots.Parent)
    with pytest.raises(TypeError):
        weakref.ref(slots.Parent)


# ---------------------------------------------------------------------------
# Results are the same either way

def test_values_identical(kitchen_sink_runtime, kitchen_sink, runtime_backend):
    m = kitchen_sink

    for package, nomx in zip(('RuntimeDict', 'RuntimeSlots'), kitchen_sink_runtime):
        assert nomx.Parent[3].parent_total() == m.Parent[3].parent_total()
        assert (nomx.Parent[3].Child[4, 5].child_sum()
                == m.Parent[3].Child[4, 5].child_sum())
        assert (nomx.Parent[3].Child[4, 5].scaled(2)
                == m.Parent[3].Child[4, 5].scaled(2))
        assert (nomx.Parent[3].Child[4, 5].uncached(2)
                == m.Parent[3].Child[4, 5].uncached(2))
        assert (nomx.Parent[3].Child[4, 5].GrandChild.deepest()
                == m.Parent[3].Child[4, 5].GrandChild.deepest())
        assert nomx.Parent.Child.sibling is nomx.Other
        assert nomx.Parent.Child.up is nomx.Parent
        assert nomx.Parent.Child.math is math
        assert nomx.Parent.Child.pickled == [1, 2, 3]
        assert macro_namespace(runtime_backend, nomx, package).sample_macro(1) == m.sample_macro(1)
        pd.testing.assert_frame_equal(
            nomx.Parent.Child.GrandChild.table,
            m.Parent.Child.GrandChild.table)


# ---------------------------------------------------------------------------
# The API

@pytest.mark.parametrize('api', ['function', 'method', 'exporter'])
def test_use_slots_keyword(api, tmp_path):
    m = mx.read_model(sample_dir / 'Options')
    try:
        for use_slots in (False, True):
            out = tmp_path / (api + str(use_slots))
            if api == 'function':
                mx.export_model(m, out, use_slots=use_slots)
            elif api == 'method':
                m.export(out, use_slots=use_slots)
            else:
                Exporter(m, out, use_slots=use_slots).export()

            code = (out / '_mx_classes.py').read_text(encoding='utf-8')
            assert ('__slots__' in code) is use_slots
    finally:
        m.close()


def test_slots_default_is_on(tmp_path):
    m = mx.read_model(sample_dir / 'Options')
    try:
        mx.export_model(m, tmp_path / 'default')
        code = (tmp_path / 'default' / '_mx_classes.py').read_text(
            encoding='utf-8')
        assert '__slots__' in code
    finally:
        m.close()


# ---------------------------------------------------------------------------
# Name clashes

def test_parameter_clashing_with_cells_is_rejected(tmp_path, open_runtime):
    """A slot may not repeat a name bound in the class body.

    A Cells named after a parameter of an enclosing Space is already broken in
    the exported model - the parameter assignment shadows the method - but
    under use_slots=True it would fail at class creation with a message
    pointing at the generated file, so the exporter rejects it up front.
    """
    m = mx.new_model('SlotsClash')
    try:
        parent = m.new_space('Parent')
        child = parent.new_space('Child')
        parent.parameters = ('t',)

        @mx.defcells(space=child)
        def t():
            return 99

        with pytest.raises(ValueError) as excinfo:
            with open_runtime(m, tmp_path, 'clash'):
                pass

        message = str(excinfo.value)
        assert 'SlotsClash.Parent.Child' in message
        assert "'t'" in message
        assert 'use_slots=False' in message

        # The previous behaviour stays available.
        with open_runtime(m, tmp_path, 'noclash', use_slots=False) as target:
            assert target.Parent[3].Child.t == 3
    finally:
        m.close()


def test_macro_cannot_create_a_reference_under_slots(tmp_path, open_runtime, runtime_backend):
    """The attributes of a Space class are fixed when the model is exported.

    A macro that assigns a Reference the model does not already have works on
    the live model and in a use_slots=False export. It cannot work under
    __slots__, because the name is unknown when the class is generated. The
    failure is loud and names the attribute, which is why it is documented
    rather than guarded against.
    """
    m = mx.new_model('SlotsMacro')
    try:
        m.new_space('Space1')

        @mx.defmacro
        def add_ref():
            mx_model.Space1.added = 123
            return mx_model.Space1.added

        with open_runtime(m, tmp_path, 'SlotsMacroDict', use_slots=False) as no_slots:
            assert macro_namespace(runtime_backend, no_slots, 'SlotsMacroDict').add_ref() == 123
        with open_runtime(m, tmp_path, 'SlotsMacroSlots') as slots:
            with pytest.raises(AttributeError) as excinfo:
                macro_namespace(runtime_backend, slots, 'SlotsMacroSlots').add_ref()
            assert 'added' in str(excinfo.value)
    finally:
        m.close()


def test_non_normalised_names_are_declared_as_stored(tmp_path, open_runtime):
    """Python normalises identifiers to NFKC; a ``__slots__`` string is not.

    A fullwidth letter is what a name pasted out of a spreadsheet carries, and
    :meth:`str.isidentifier` accepts it, so modelx keeps it verbatim. The
    generated ``_self.<name> = ...`` compiles to the normalised name, so the
    slot has to carry the normalised name too or the exported package does not
    even import.
    """
    ref_name = chr(0xFF32) + 'ate'      # FULLWIDTH LATIN CAPITAL LETTER R
    param_name = chr(0xFF54)            # FULLWIDTH LATIN SMALL LETTER T

    m = mx.new_model('SlotsUnicode')
    try:
        parent = m.new_space('Parent')
        child = parent.new_space('Child')
        setattr(child, ref_name, 0.03)
        parent.parameters = (param_name,)

        with open_runtime(m, tmp_path, 'SlotsUnicodeDict', use_slots=False) as no_slots:
            with open_runtime(m, tmp_path, 'SlotsUnicodeSlots') as slots:
                declared = declared_slots(type(slots.Parent.Child))
                assert 'Rate' in declared
                assert 't' in declared

                for nomx in (no_slots, slots):
                    assert nomx.Parent.Child.Rate == 0.03
                    assert nomx.Parent[9].Child.t == 9
                assert_slots_cover_dicts(no_slots, slots)
    finally:
        m.close()


def test_reference_named_after_a_cells_is_rejected(tmp_path, open_runtime):
    """The guard covers References, not only parameters.

    ``space.refs`` includes the model-level globals, so a global sharing its
    name with a Cells of the Space is assigned over the Cells method. modelx
    v0.32.0 exports the alias case below correctly, because ``self.rate =
    self.rate`` resolves to the same bound method, but ``__slots__`` cannot
    declare the name at all while the class body defines the method.
    """
    m = mx.new_model('SlotsGlobalRef')
    try:
        space = m.new_space('Space1')

        @mx.defcells(space=space)
        def rate(x):
            return 2 * x

        m.rate = space.rate     # a model-level alias for the Cells

        with pytest.raises(ValueError) as excinfo:
            with open_runtime(m, tmp_path, 'clash'):
                pass
        assert "'rate'" in str(excinfo.value)
        assert 'SlotsGlobalRef.Space1' in str(excinfo.value)

        with open_runtime(m, tmp_path, 'noclash', use_slots=False) as target:
            assert target.Space1.rate(3) == target.rate(3) == 6
    finally:
        m.close()
