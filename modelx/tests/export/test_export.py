import sys
import os
import pathlib
from contextlib import closing
from inspect import getsource
from textwrap import dedent

import pandas as pd
import modelx as mx
import pytest


sample_dir = pathlib.Path(__file__).parent / 'samples'


def test_check_contents(tmp_path):
    nomx_path = tmp_path / 'model'
    m = mx.read_model(sample_dir / 'Options')
    mx.export_model(m, nomx_path / 'Options')
    assert set(os.listdir(nomx_path / 'Options')) == {
        '__init__.py', '_mx_sys.py', '_mx_classes.py', '_mx_model.py'}
    m.close()


@pytest.fixture(scope='module')
def empty_model():
    m = mx.read_model(sample_dir / 'EmptyModel')
    yield m
    m.close()


@pytest.mark.parametrize("api", ['function', 'method'])
def test_api(empty_model, tmp_path, api):
    nomx_path = tmp_path / 'model'

    try:
        sys.path.insert(0, str(nomx_path))

        if api == 'function':
            mx.export_model(empty_model , nomx_path / 'nomx_model')
        elif api == 'method':
            empty_model.export(nomx_path / 'nomx_model')
        else:
            raise RuntimeError

        from nomx_model import mx_model
        from nomx_model import EmptyModel
        assert mx_model is EmptyModel
    finally:
        sys.path.pop(0)


def test_nested_space_ref(tmp_path, open_runtime):
    with closing(mx.read_model(sample_dir / 'NestedSpace')) as m:
        with open_runtime(m, tmp_path, 'NestedSpace') as target:
            assert target.Pibling.sibling.Child.GrandChild.foo() == 'Hello!'
            assert target.Parent.Child.GrandChild.grandpibling.bar() == 'Hello! World.'


def test_pandasio(tmp_path, open_runtime):
    with closing(mx.read_model(sample_dir / 'PandasData')) as m:
        with open_runtime(m, tmp_path, 'PandasData') as target:
            pd.testing.assert_frame_equal(target.Foo.df, m.Foo.df)


def test_pickle(tmp_path, open_runtime):
    with closing(mx.new_model('PickleSample')) as m:
        s = m.new_space('Space1')
        s.df = pd.DataFrame({
            'Name': ['John', 'Anna', 'Peter', 'Linda'],
            'Age': [28, 22, 35, 58],
            'City': ['New York', 'Oslo', 'Berlin', 'London']
        })
        with open_runtime(m, tmp_path, 'PickleSample') as target:
            pd.testing.assert_frame_equal(target.Space1.df, s.df)


def test_subscript(tmp_path, open_runtime):
    with closing(mx.read_model(sample_dir / 'SampleSubscript')) as m:
        with open_runtime(m, tmp_path, 'SampleSubscript') as target:
            assert target.Space1.foo(1, 2, 3) == 10


@pytest.fixture(scope="module")
def mortgage_model(tmp_path_factory, open_runtime):
    with closing(mx.read_model(sample_dir / 'FixedMortgage')) as model:
        with open_runtime(model, tmp_path_factory.mktemp('model'), 'FixedMortgage') as target:
            yield model, target
        model._impl._check_sanity()


def test_literal_ref(mortgage_model):
    source, target = mortgage_model
    assert source.Fixed.Principal == target.Fixed.Principal == 100_000
    assert source.Fixed.Term == target.Fixed.Term == 30
    assert source.Fixed.Rate == target.Fixed.Rate == 0.03
    assert source.Fixed.SampleString == target.Fixed.SampleString


def test_module_ref(mortgage_model):
    source, target = mortgage_model
    assert source.Summary.itertools is target.Summary.itertools is sys.modules['itertools']


def test_itemspace(mortgage_model):
    source, target = mortgage_model
    assert source.Summary.Payments() == target.Summary.Payments()


@pytest.fixture(scope="session")
def sample_params(tmp_path_factory, open_runtime):
    with closing(mx.read_model(sample_dir / 'Params')) as model:
        with open_runtime(model, tmp_path_factory.mktemp('model'), 'Params_nomx') as target:
            yield model, target


def test_itemspace_params(sample_params):
    _, nomx = sample_params
    assert nomx.SingleParam(1).foo() == 1
    assert nomx.SingleParam[2].foo() == 2
    assert nomx.MultipleParams(3, 4).bar() == 7
    assert nomx.MultipleParams[5, 6].bar() == 11
    assert nomx.MultParamWithDefault(2).baz() == 4
    assert nomx.MultParamWithDefault[2].baz() == 4
    assert nomx.MultParamWithDefault(3, 4).baz() == 7
    assert nomx.MultParamWithDefault[3, 4].baz() == 7


def test_itemspace_delitem(sample_params):

    _, nomx = sample_params
    assert nomx.SingleParam(1).foo() == 1
    assert nomx.SingleParam[2].foo() == 2
    assert nomx.MultipleParams(3, 4).bar() == 7
    assert nomx.MultipleParams[5, 6].bar() == 11
    assert nomx.MultParamWithDefault(2).baz() == 4
    assert nomx.MultParamWithDefault[2].baz() == 4
    assert nomx.MultParamWithDefault(3, 4).baz() == 7
    assert nomx.MultParamWithDefault[3, 4].baz() == 7

    assert len(nomx.SingleParam._mx_itemspaces) == 2
    assert len(nomx.MultipleParams._mx_itemspaces) == 2
    assert len(nomx.MultParamWithDefault._mx_itemspaces) == 2

    del nomx.SingleParam[2]
    del nomx.MultipleParams[5, 6]
    del nomx.MultParamWithDefault[3, 4]

    assert len(nomx.SingleParam._mx_itemspaces) == 1
    assert len(nomx.MultipleParams._mx_itemspaces) == 1
    assert len(nomx.MultParamWithDefault._mx_itemspaces) == 1


@pytest.mark.parametrize("use_slots", [True, False])
def test_itemspace_nested_params(tmp_path, open_runtime, use_slots):
    with closing(mx.read_model(sample_dir / 'NestedParams')) as m:
        with open_runtime(m, tmp_path, 'NestedParams_nomx', use_slots=use_slots) as target:
            assert target.Parent[1].x == 1
            assert target.Parent[1].Child.x == 1
            assert target.Parent[1].Child[2].x == 1
            assert target.Parent[1].Child[2].y == 2
            assert target.Parent[2].Child[3].x == 2
            assert target.Parent[2].Child[3].y == 3
            assert target.Parent[2].Child[3].SubChild.baz == 1


def test_relative_refs(tmp_path, open_runtime):
    with closing(mx.read_model(sample_dir / 'RelativeRefs')) as m:
        with open_runtime(m, tmp_path, 'RelativeRefs_nomx') as target:
            assert target.Parent[1].Child2.c1 is target.Parent[1].Child1
            assert target.Parent[2].Child2.foo() == 2
            assert target.Parent[3].Child2.c1abs is target.Parent.Child1


def test_relative_refs2(tmp_path, open_runtime):
    with closing(mx.read_model(sample_dir / 'RelativeRefs2')) as m:
        with open_runtime(m, tmp_path, 'RelativeRefs2_nomx') as target:
            assert target.Parent.Child.foo_ref() == 0
            assert target.Parent[1].Child.foo_ref() == 1
            assert target.Parent.Child[2].foo_ref() == 0
            for x in (1, 2):
                item = target.Parent[x]
                assert item.Child[2].foo_ref() == x
                assert item.Child[2].foo_ref.__self__ is item.foo.__self__


def test_model_path(tmp_path, open_runtime, runtime_backend):
    with closing(mx.read_model(sample_dir / 'ModelPath')) as m:
        with open_runtime(m, tmp_path, 'ModelPath_nomx') as target:
            path = m.path if runtime_backend == 'fast' else tmp_path / 'ModelPath_nomx'
            assert target.Space1.foo() == target.path == path


def test_parent(tmp_path, open_runtime):
    """Test if _parent is available both in the mx and nomx model

    Code modified from: https://github.com/fumitoh/modelx/discussions/129
    """

    m = mx.new_model()
    RA = m.new_space("RA")

    # Parameterize Space RA with `calc_loop`.
    # This means RA creates exact copies of itself parameterized by calc_loop on the fly,
    # such as RA[0], RA[1], RA[2], etc.
    # They are dynamic child spaces of RA.
    RA.parameters = ("calc_loop",)
    RA.calc_loop = 0    # In RA

    # Define BEL_LAPSE in RA. In the formula, calc_loop is the value given to the parameter of RA[calc_loop].
    # For example, calc_loop == 0 in RA[0].BEL_LAPSE(), calc_loop == 1 in RA[1].BEL_LAPSE(), and so on.
    # In the formula, `_space` is a special name that represents the parent space of the Cells.
    # For example, _space is RA[2] in RA[2].BEL_LAPSE(). _space.parent represents the parent space of RA[2], which is RA.
    # So, _space.parent[1].BEL_LAPSE() means RA[1].BEL_LAPSE()

    @mx.defcells(space=RA)
    def BEL_LAPSE():
        if calc_loop == 0:
            return 0
        elif calc_loop == 1:
            return 120
        else:
            return _space._parent[1].BEL_LAPSE()

    with closing(m):
        assert RA.BEL_LAPSE() == 0
        assert RA[0].BEL_LAPSE() == 0
        for i in range(1, 5):
            assert RA[i].BEL_LAPSE() == 120

        with open_runtime(m, tmp_path, 'Parent_nomx') as nomx:
            assert nomx.RA.BEL_LAPSE() == 0
            assert nomx.RA[0].BEL_LAPSE() == 0
            for i in range(1, 5):
                assert nomx.RA[i].BEL_LAPSE() == 120


def test_space_properties(tmp_path, open_runtime, runtime_backend):
    """ Test _space._parent, _space._name, _cells

        m----Space1[i, j]------Space2
               +--get_parent    +--get_parent
               +--get_name
    """

    m = mx.new_model()
    s1 = m.new_space("Space1")
    s2 = s1.new_space("Space2")
    s1.parameters = ('i', 'j')

    @mx.defcells(space=s1)
    def get_parent():
        return _space._parent

    @mx.defcells(space=s2)
    def get_parent():
        return _space._parent

    @mx.defcells(space=s1)
    def get_name():
        return _space._name

    with closing(m), open_runtime(m, tmp_path, 'TestSpaceProperties_nomx') as nomx:
        assert nomx.Space1.get_parent() is nomx
        assert nomx.Space1.Space2.get_parent() is nomx.Space1
        assert nomx.Space1.get_name() == "Space1"
        if runtime_backend == 'export':
            from TestSpaceProperties_nomx._mx_classes import _v_space_params_Space1
            assert _v_space_params_Space1 == ['i', 'j']

        for name in ['get_parent', 'get_name']:
            assert name == nomx.Space1._cells[name].__name__


def test_model_level_ref(tmp_path, open_runtime):
    """Global References retain their values and alias identity in Spaces."""
    with closing(mx.read_model(sample_dir / 'ConstExample')) as m:
        with open_runtime(m, tmp_path, 'ConstExample_nomx') as nomx:
            assert nomx.Foo.foo('TERM') == 1
            assert nomx.Foo.foo('WL') == 2
            assert nomx.Foo.foo('ENDW') == 3
            assert nomx.ProductID is nomx.Consts.ProductID
            assert nomx.Foo.ProductID is nomx.Consts.ProductID


@pytest.fixture(scope="module")
def comprehension_scopes(tmp_path_factory, open_runtime):
    """A Space whose formulas mix comprehensions with the scopes around them.

    Since PEP 709 (Python 3.12), list, dict and set comprehensions are inlined into
    the enclosing scope and no longer produce a symtable of their own, so the
    exporter has to find the enclosing scope of such a comprehension lexically.
    A generator expression, a lambda and a nested def each still own a symtable,
    and a comprehension that follows one of them used to be resolved against that
    scope's symtable instead of the formula's.

    That symtable cannot answer whether a name is the comprehension's own target
    either, because PEP 709 isolates the target and leaves it indistinguishable
    from a global of the same name.

    ``a``, ``b``, ``c`` and ``d`` are Cells, so every reference to them must be
    exported as ``_self.a``, ``_self.b``, ``_self.c`` and ``_self.d``, except where the
    name is bound by the comprehension itself.
    """
    m = mx.new_model()
    s = m.new_space("Space1")

    @mx.defcells(space=s)
    def a(x):
        return x

    @mx.defcells(space=s)
    def b(x):
        return x

    @mx.defcells(space=s)
    def c(x):
        return 10 * x

    @mx.defcells(space=s)
    def d(x):
        return 100 * x

    @mx.defcells(space=s)
    def after_genexp():
        ys = [1, 2]
        return [sum(b(t) for t in range(y)) for y in ys], [c(y) for y in ys]

    @mx.defcells(space=s)
    def after_lambda():
        ys = [1, 2]
        f = lambda t: b(t)
        return f(1), [c(y) for y in ys]

    @mx.defcells(space=s)
    def after_nested_def():
        ys = [1, 2]
        def g(t):
            return b(t)
        return g(1), [c(y) for y in ys]

    @mx.defcells(space=s)
    def before_genexp():
        ys = [1, 2]
        return [c(y) for y in ys], [sum(b(t) for t in range(y)) for y in ys]

    @mx.defcells(space=s)
    def bare_after_genexp():
        ys = [1, 2]
        return [sum(b(t) for t in range(y)) for y in ys], c(1)

    @mx.defcells(space=s)
    def shadowing_loop_var():
        ys = [1, 2]
        f = lambda t: a(t)
        return f(1), [a for a in ys]

    @mx.defcells(space=s)
    def nested_comp_after_genexp():
        ys = [1, 2]
        return [sum(b(t) for t in range(y)) for y in ys], [[c(v) for v in [y]] for y in ys]

    @mx.defcells(space=s)
    def outer_binds_inner_reads():
        ys = [1, 2]
        return c(1), [[c for v in [0]] for c in ys]

    @mx.defcells(space=s)
    def loop_var_also_read():
        ys = [1, 2]
        return d(1), [d for d in ys]

    @mx.defcells(space=s)
    def loop_var_also_read_after_lambda():
        ys = [1, 2]
        h = lambda t: b(t)
        return d(1), h(1), [d for d in ys]

    with closing(m), open_runtime(m, tmp_path_factory.mktemp('model'), 'CompScope_nomx') as nomx:
        yield m, nomx


@pytest.fixture(scope="module")
def comprehension_in_default(tmp_path_factory, open_runtime):
    """A Space with a comprehension in the default value of a formula parameter

    Kept out of ``comprehension_scopes`` because such a formula cannot be exported
    at all on Python 3.11 and earlier, for a reason that has nothing to do with
    what the tests below check: there a comprehension still owns a symtable, and
    the default value is evaluated in the scope enclosing the def, so symtable
    makes that table a child of the module while libCST orders the matching
    ComprehensionScope after the FunctionScope. ``adjust_scope_table_mapping``
    pairs the two lists by position and its ``assert s.name == t.get_name()``
    fails. Generator expressions and lambdas in the same position fail the same
    way on every version.
    """
    m = mx.new_model()
    s = m.new_space("Space1")

    @mx.defcells(space=s)
    def comp_in_default(t, u=sum([i for i in range(3)])):
        return t + u

    with closing(m), open_runtime(m, tmp_path_factory.mktemp('model'), 'CompDefault_nomx') as nomx:
        yield m, nomx


def _formula_source(nomx, name):
    """The source of the method generated for the Cells named ``name``"""
    return dedent(getsource(getattr(nomx.Space1, '_f_' + name)))


def test_comprehension_after_genexp(comprehension_scopes, runtime_backend):
    """A generator expression owns a symtable; the comprehension after it does not"""
    m, nomx = comprehension_scopes

    if runtime_backend == "export":
        assert _formula_source(nomx, 'after_genexp') == dedent("""\
        def _f_after_genexp(_self):
            ys = [1, 2]
            return [sum(_self.b(t) for t in range(y)) for y in ys], [_self.c(y) for y in ys]
        """)
    assert nomx.Space1.after_genexp() == m.Space1.after_genexp()

def test_comprehension_after_lambda(comprehension_scopes, runtime_backend):
    """A lambda owns a symtable; the comprehension after it does not"""
    m, nomx = comprehension_scopes

    if runtime_backend == "export":
        assert _formula_source(nomx, 'after_lambda') == dedent("""\
        def _f_after_lambda(_self):
            ys = [1, 2]
            f = lambda t: _self.b(t)
            return f(1), [_self.c(y) for y in ys]
        """)
    assert nomx.Space1.after_lambda() == m.Space1.after_lambda()

def test_comprehension_after_nested_def(comprehension_scopes, runtime_backend):
    """A nested def owns a symtable; the comprehension after it does not"""
    m, nomx = comprehension_scopes

    if runtime_backend == "export":
        assert _formula_source(nomx, 'after_nested_def') == dedent("""\
        def _f_after_nested_def(_self):
            ys = [1, 2]
            def g(t):
                return _self.b(t)
            return g(1), [_self.c(y) for y in ys]
        """)
    assert nomx.Space1.after_nested_def() == m.Space1.after_nested_def()

def test_comprehension_loop_var_not_qualified(comprehension_scopes, runtime_backend):
    """A loop variable shadowing a Cells name must not be prefixed with ``_self.``

    ``for _self.a in ys`` is valid Python, so this mode of the defect produces code
    that imports and runs, silently rebinding the ``a`` Cells on the Space instance.
    """
    m, nomx = comprehension_scopes

    if runtime_backend == "export":
        source = _formula_source(nomx, 'shadowing_loop_var')
        assert 'for _self.' not in source
        assert source == dedent("""\
        def _f_shadowing_loop_var(_self):
            ys = [1, 2]
            f = lambda t: _self.a(t)
            return f(1), [a for a in ys]
        """)

    assert nomx.Space1.a(3) == 3
    assert nomx.Space1.shadowing_loop_var() == m.Space1.shadowing_loop_var()
    assert nomx.Space1.a(3) == 3    # 'a' would be an int here if it had been rebound

def test_nested_comprehension_after_genexp(comprehension_scopes, runtime_backend):
    """The lexical walk crosses more than one comprehension without a symtable"""
    m, nomx = comprehension_scopes

    if runtime_backend == "export":
        assert _formula_source(nomx, 'nested_comp_after_genexp') == dedent("""\
        def _f_nested_comp_after_genexp(_self):
            ys = [1, 2]
            return [sum(_self.b(t) for t in range(y)) for y in ys], [[_self.c(v) for v in [y]] for y in ys]
        """)
    assert (nomx.Space1.nested_comp_after_genexp()
            == m.Space1.nested_comp_after_genexp())

def test_loop_var_read_in_nested_comprehension(comprehension_scopes, runtime_backend):
    """A name bound by an outer comprehension stays bare where an inner one reads it"""
    m, nomx = comprehension_scopes

    if runtime_backend == "export":
        source = _formula_source(nomx, 'outer_binds_inner_reads')
        assert 'for _self.' not in source
        assert source == dedent("""\
        def _f_outer_binds_inner_reads(_self):
            ys = [1, 2]
            return _self.c(1), [[c for v in [0]] for c in ys]
        """)

    assert nomx.Space1.c(3) == 30
    assert (nomx.Space1.outer_binds_inner_reads()
            == m.Space1.outer_binds_inner_reads())
    assert nomx.Space1.c(3) == 30


@pytest.mark.parametrize("name", ['loop_var_also_read',
                                  'loop_var_also_read_after_lambda'])

def test_comprehension_loop_var_also_read(comprehension_scopes, name, runtime_backend):
    """A loop variable is not qualified even where the Cells is also read by name

    PEP 709 isolates the target of an inlined comprehension, so where the same name
    is also read as a global in the formula, the symtable of the enclosing scope
    reports the name as a global and cannot tell the two apart. libCST records the
    binding in the comprehension's own scope, which can.
    """
    m, nomx = comprehension_scopes

    if runtime_backend == "export":
        source = _formula_source(nomx, name)
        assert 'for _self.' not in source
        assert '_self.d(1)' in source

    assert nomx.Space1.d(3) == 300
    assert getattr(nomx.Space1, name)() == getattr(m.Space1, name)()
    assert nomx.Space1.d(3) == 300


@pytest.mark.skipif(sys.version_info < (3, 12),
                    reason="a comprehension in a default value cannot be exported "
                           "before 3.12; see the comprehension_in_default fixture")

def test_comprehension_in_default_value(comprehension_in_default, runtime_backend):
    """A comprehension in a default value is evaluated where ``_self`` does not exist

    The default values of the generated method are evaluated while the body of the
    generated class is executed, so a ``_self.`` there raises ``NameError`` on import
    of the exported package. A default value cannot refer to a Space member anyway.
    """
    m, nomx = comprehension_in_default

    if runtime_backend == "export":
        assert _formula_source(nomx, 'comp_in_default') == dedent("""\
        def _f_comp_in_default(_self, t, u=sum([i for i in range(3)])):
            return t + u
        """)
    assert nomx.Space1.comp_in_default(1) == m.Space1.comp_in_default(1) == 4

def test_comprehension_before_genexp(comprehension_scopes, runtime_backend):
    """A comprehension preceding any generator expression stays correct"""
    m, nomx = comprehension_scopes

    if runtime_backend == "export":
        assert _formula_source(nomx, 'before_genexp') == dedent("""\
        def _f_before_genexp(_self):
            ys = [1, 2]
            return [_self.c(y) for y in ys], [sum(_self.b(t) for t in range(y)) for y in ys]
        """)
    assert nomx.Space1.before_genexp() == m.Space1.before_genexp()

def test_plain_name_after_genexp(comprehension_scopes, runtime_backend):
    """A reference outside any comprehension stays correct after a generator expression"""
    m, nomx = comprehension_scopes

    if runtime_backend == "export":
        assert _formula_source(nomx, 'bare_after_genexp') == dedent("""\
        def _f_bare_after_genexp(_self):
            ys = [1, 2]
            return [sum(_self.b(t) for t in range(y)) for y in ys], _self.c(1)
        """)
    assert nomx.Space1.bare_after_genexp() == m.Space1.bare_after_genexp()
