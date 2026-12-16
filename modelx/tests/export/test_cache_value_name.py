"""The generated cache methods keep the value in ``_mx_val``.

The method that the exporter generates for a cached Cells calls the formula
on a miss, and holds the result in a local variable before it stores it
under the arguments. That variable was named ``val``. With a parameter
named ``val`` the result replaced the argument, and was stored under itself
(fumitoh/modelx#298): a later call whose argument equalled an earlier result
returned that result, with no error, and nothing was cached under the
argument.

No parameter can be named ``_mx_val``, because modelx refuses a parameter
that starts with an underscore (fumitoh/modelx#302).
"""
import ast
import pathlib
from inspect import getsource
from textwrap import dedent

import pytest

import modelx as mx
from test_locked_spaces import import_export
from test_slots import generated_modules


LOCKED = ['S', 'P']

# How each package is exported: the plain and the locked templates of the
# cache methods, each with and without ``__slots__``.
VARIANTS = {
    'slots': {},
    'noslots': {'use_slots': False},
    'locked': {'locked_spaces': LOCKED},
    'locked_noslots': {'use_slots': False, 'locked_spaces': LOCKED},
}


@pytest.fixture(scope='module')
def val_names():
    """A model whose Cells and Space have a parameter named ``val``."""
    m = mx.new_model('ValNames')

    s = m.new_space('S')
    s.new_cells('twice', formula='lambda val: 2 * val')
    s.new_cells('prod', formula='lambda t, val: t * val')
    s.new_cells('fib', formula=(
        'lambda val: val if val < 2 else fib(val - 1) + fib(val - 2)'))
    s.new_cells('no_param', formula='lambda: twice(3)')

    # A parameter of a Space is read as an attribute of the instance, so it
    # never met the variable. It is here to keep it so.
    p = m.new_space('P', formula='lambda val: None')
    p.new_cells('twice', formula='lambda: 2 * val')
    p.new_cells('plus', formula='lambda t: val + t')

    yield m
    m.close()


@pytest.fixture
def exported(val_names, tmp_path, request):
    """A package of ``val_names`` whose caches are empty, for one variant."""
    variant = request.param
    return import_export(
        val_names, tmp_path, 'ValNames_' + variant, **VARIANTS[variant])


# (what is asked, how to ask for it, the values)
CASES = [
    ('an argument that equals an earlier result',
     lambda r: [r.S.twice(1), r.S.twice(2), r.S.twice(4)], [2, 4, 8]),
    ('the same with two parameters',
     lambda r: [r.S.prod(3, 3), r.S.prod(3, 9)], [9, 27]),
    ('a Cells that calls itself',
     lambda r: [r.S.fib(i) for i in range(8)], [0, 1, 1, 2, 3, 5, 8, 13]),
    ('a Cells without parameters',
     lambda r: [r.S.no_param(), r.S.no_param()], [6, 6]),
    ('a parameter of a Space',
     lambda r: [r.P[2].twice(), r.P[4].twice(), r.P[2].plus(2),
                r.P[2].plus(4)], [4, 8, 4, 6]),
]


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
@pytest.mark.parametrize('ask, expected', [c[1:] for c in CASES],
                         ids=[c[0] for c in CASES])
def test_values(val_names, exported, ask, expected):
    """The exported model returns what modelx returns."""
    assert ask(val_names) == expected
    assert ask(exported.mx_model) == expected


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_values_are_cached_under_the_arguments(exported):
    """Each value is stored under its arguments, and the formula runs once."""
    space = exported.mx_model.S
    runs = []
    formula = type(space)._f_twice

    def counted(_self, val):
        runs.append(val)
        return formula(_self, val)

    type(space)._f_twice = counted
    try:
        assert [space.twice(5), space.twice(5), space.twice(5)] == [10] * 3
        assert [space.twice(10), space.twice(10)] == [20] * 2
    finally:
        type(space)._f_twice = formula

    assert runs == [5, 10]
    assert space._v_twice == {5: 10, 10: 20}

    assert [space.prod(3, 3), space.prod(3, 9)] == [9, 27]
    assert space._v_prod == {(3, 3): 9, (3, 9): 27}


@pytest.mark.parametrize('exported', list(VARIANTS), indirect=True)
def test_generated_methods_bind_only_prefixed_names(exported):
    """No generated method binds a local name that a parameter could have.

    The methods made from formulas are left out: what they bind is the
    model's own. Every other method of a generated class takes the
    parameters of a Cells or of a Space, or none, and the names it binds
    itself all start with ``_mx_``.
    """
    root = pathlib.Path(exported.__file__).parent
    checked = set()
    for path in generated_modules(root):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for func in cls.body:
                if (not isinstance(func, ast.FunctionDef)
                        or func.name.startswith('_f_')):
                    continue
                params = {a.arg for a in func.args.args}
                bound = {
                    node.id for node in ast.walk(func)
                    if isinstance(node, ast.Name)
                    and isinstance(node.ctx, ast.Store)}
                where = (path.name, cls.name, func.name)
                assert not {n for n in bound - params
                            if not n.startswith('_mx_')}, where
                if '_mx_val' in bound:
                    checked.add((cls.name, func.name))

    assert checked == {
        ('_c_S', 'twice'), ('_c_S', 'prod'), ('_c_S', 'fib'),
        ('_c_S', 'no_param'), ('_c_P', 'twice'), ('_c_P', 'plus')}


def test_generated_text(val_names, tmp_path):
    """The four templates of the cache methods."""
    plain = import_export(val_names, tmp_path, 'ValNames_text').mx_model.S
    locked = import_export(val_names, tmp_path, 'ValNames_text_locked',
                           locked_spaces=LOCKED).mx_model.S

    assert dedent(getsource(plain.twice)) == dedent("""\
    def twice(_self, val):
        if val in _self._v_twice:
            return _self._v_twice[val]
        else:
            _mx_val = _self._f_twice(val)
            _self._v_twice[val] = _mx_val
            return _mx_val
    """)
    assert dedent(getsource(plain.no_param)) == dedent("""\
    def no_param(_self):
        if _self._has_no_param:
            return _self._v_no_param
        else:
            _mx_val = _self._v_no_param = _self._f_no_param()
            _self._has_no_param = True
            return _mx_val
    """)
    assert dedent(getsource(locked.twice)) == dedent("""\
    def twice(_self, val):
        if val in _self._v_twice:
            return _self._v_twice[val]
        with _self._mx_lock:
            if val in _self._v_twice:
                return _self._v_twice[val]
            _mx_val = _self._f_twice(val)
            _self._v_twice[val] = _mx_val
            return _mx_val
    """)
    assert dedent(getsource(locked.no_param)) == dedent("""\
    def no_param(_self):
        if _self._has_no_param:
            return _self._v_no_param
        with _self._mx_lock:
            if _self._has_no_param:
                return _self._v_no_param
            _mx_val = _self._v_no_param = _self._f_no_param()
            _self._has_no_param = True
            return _mx_val
    """)
