"""The instance is named ``_self`` in the generated methods.

The exporter turns every formula into a method of the class generated for its
Space, and qualifies the names of the model in it with the name of the
instance. That name is ``_self`` and not ``self``, so that a formula is free
to use ``self`` for anything (fumitoh/modelx#299):

* a parameter of a Cells or of a Space, which made ``def f(self, self)`` and a
  :obj:`SyntaxError` when the exported package was imported,
* a local variable or a parameter of a nested function, which hid the
  instance, and
* a Reference or a Cells, which worked before and still does.

In a formula ``_self`` is modelx's own name for the Space, and in the
generated method it is the instance, which stands for that Space. No
parameter can take the name, because modelx refuses one that starts with an
underscore (fumitoh/modelx#302).
"""
import ast
import pathlib
from inspect import getsource
from textwrap import dedent

import pytest

import modelx as mx
from test_locked_spaces import import_export
from test_slots import generated_modules


LOCKED = ['S', 'P', 'R', 'N']

# How each package is exported: with and without ``__slots__``, and with the
# locked templates, which name the instance too.
VARIANTS = {
    'slots': {},
    'noslots': {'use_slots': False},
    'locked': {'locked_spaces': LOCKED},
    'locked_noslots': {'use_slots': False, 'locked_spaces': LOCKED},
}


@pytest.fixture(scope='module')
def self_names():
    """A model whose formulas use the names ``self`` and ``_self``."""
    m = mx.new_model('SelfNames')

    s = m.new_space('S')
    s.new_cells('a', formula='lambda x: 10 * x')
    s.new_cells('param', formula='lambda self: 2 * self')
    s.new_cells('param_calls', formula='lambda self: a(self) + self')
    s.new_cells('nested_param', formula=dedent("""\
        def nested_param(xs):
            def g(self):
                return a(self)
            return [g(x) for x in xs]"""))
    s.new_cells('local_var', formula=dedent("""\
        def local_var(x):
            self = x + 1
            return a(self)"""))
    s.new_cells('reads_self', formula='lambda x: _self.a(x) + 1')
    s.new_cells('reads_space', formula='lambda x: _space.a(x) + 1')
    s.new_cells('me', formula='lambda: _self')

    # A parameter of a Space is assigned on the Spaces below it too.
    p = m.new_space('P', formula='lambda self: None')
    p.new_cells('twice', formula='lambda: 2 * self')
    c = p.new_space('C')
    c.new_cells('thrice', formula='lambda: 3 * self')

    r = m.new_space('R')
    r.self = 7
    r.new_cells('f', formula='lambda x: x + self')

    n = m.new_space('N')
    n.new_cells('self', formula='lambda x: 3 * x')
    n.new_cells('f', formula='lambda x: self(x) + 1')

    yield m
    m.close()


@pytest.fixture(scope='module')
def exports(self_names, tmp_path_factory):
    """The exported packages of ``self_names``, by the name of the variant."""
    root = tmp_path_factory.mktemp('self_names')
    return {
        name: import_export(self_names, root, 'SelfNames_' + name, **kwargs)
        for name, kwargs in VARIANTS.items()}


# (what the formula does with the name, how to ask for the value, the value)
CASES = [
    ('a parameter of a Cells',
     lambda r: [r.S.param(1), r.S.param(2)], [2, 4]),
    ('a parameter of a Cells that calls another Cells',
     lambda r: [r.S.param_calls(1), r.S.param_calls(2)], [11, 22]),
    ('a parameter of a Space',
     lambda r: [r.P[5].twice(), r.P[5].C.thrice()], [10, 15]),
    ('a parameter of a nested function',
     lambda r: r.S.nested_param((1, 2)), [10, 20]),
    ('a local variable',
     lambda r: r.S.local_var(1), 20),
    ('a Reference',
     lambda r: r.R.f(1), 8),
    ('a Cells',
     lambda r: [r.N.self(2), r.N.f(2)], [6, 7]),
    ('_self read in a formula',
     lambda r: r.S.reads_self(2), 21),
    ('_space read in a formula',
     lambda r: r.S.reads_space(2), 21),
]


@pytest.mark.parametrize('variant', list(VARIANTS))
@pytest.mark.parametrize('ask, expected', [c[1:] for c in CASES],
                         ids=[c[0] for c in CASES])
def test_values(self_names, exports, variant, ask, expected):
    """The exported model returns what modelx returns."""
    nomx = exports[variant].mx_model
    assert ask(self_names) == expected
    assert ask(nomx) == expected


@pytest.mark.parametrize('variant', list(VARIANTS))
def test__self_is_the_instance(exports, variant):
    """``_self`` in a formula is the object that stands for the Space."""
    nomx = exports[variant].mx_model
    assert nomx.S.me() is nomx.S
    assert nomx.S.me() is nomx.S._space


@pytest.mark.parametrize('variant', list(VARIANTS))
def test_every_method_names_the_instance__self(exports, variant):
    """Every method of every generated class, the class of the model included."""
    root = pathlib.Path(exports[variant].__file__).parent
    checked = set()
    for path in generated_modules(root):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for cls in tree.body:
            if not isinstance(cls, ast.ClassDef):
                continue
            for func in cls.body:
                if not isinstance(func, ast.FunctionDef):
                    continue
                where = (path.name, cls.name, func.name)
                first = func.args.args[0].arg
                if any(isinstance(d, ast.Name) and d.id == 'staticmethod'
                       for d in func.decorator_list):
                    assert first == '_mx_space', where
                else:
                    assert first == '_self', where
                    checked.add(cls.name)

    assert checked == {
        '_c_SelfNames', '_c_S', '_c_P', '_c_C', '_c_R', '_c_N'}


def test_generated_text(exports):
    """The qualifier is ``_self``, and a ``_self`` in a formula stays bare."""
    space = exports['slots'].mx_model.S

    assert dedent(getsource(space._f_param_calls)) == dedent("""\
    def _f_param_calls(_self, self):
        return _self.a(self) + self
    """)
    assert dedent(getsource(space._f_nested_param)) == dedent("""\
    def _f_nested_param(_self, xs):
        def g(self):
            return _self.a(self)
        return [g(x) for x in xs]
    """)
    assert dedent(getsource(space._f_local_var)) == dedent("""\
    def _f_local_var(_self, x):
        self = x + 1
        return _self.a(self)
    """)
    assert dedent(getsource(space._f_reads_self)) == dedent("""\
    def _f_reads_self(_self, x):
        return _self.a(x) + 1
    """)
    assert dedent(getsource(space._f_reads_space)) == dedent("""\
    def _f_reads_space(_self, x):
        return _self._space.a(x) + 1
    """)

    # The method that caches the values takes the parameters of the formula
    # after the instance.
    assert getsource(space.param).splitlines()[0].strip() == (
        'def param(_self, self):')
