"""Build an export-compatible model in memory, without importing a package."""
import ast
import builtins
from contextlib import contextmanager
from functools import lru_cache, wraps
from importlib import import_module
from inspect import Parameter
from pathlib import Path
import pickle
import symtable
import sys
from textwrap import indent
import threading
from types import CodeType, FunctionType, MemberDescriptorType, MethodType
from typing import NamedTuple, Optional
from weakref import WeakValueDictionary

from . import _mx_sys
from ._structure import (
    Cells, BaseSpace, describe_reference, formula_builtin_names, item_unpack, key_expression,
    macro_definitions, normalize, public_names, relative_copy, resolve_locked_spaces, slot_names,
)


class _Model(_mx_sys.BaseModel):

    def __init__(self, name, path, children):
        self._parent = None
        self._model = self
        self._name = name
        self.path = path
        self._mx_lock = threading.RLock()
        self._mx_spaces = {}
        for child in children:
            space = child(self)
            self._mx_spaces[space._name] = space
            setattr(self, space._name, space)


class _Space(_mx_sys.BaseSpace):
    __slots__ = ('_space', '_parent', '_model', '_mx_spaces', '_mx_cells',
                 '_mx_roots', '_mx_itemspaces', '_mx_lock', '_mx_namespace', '_mx_methods')

    def __init__(self, parent):
        self._mx_namespace = {}
        self._space = self
        self._parent = parent
        self._model = parent._model
        self._mx_cells = None
        self._mx_roots = []
        self._mx_itemspaces = {}
        cls = type(self)
        if cls._mx_shared:
            self._mx_lock = self._model._mx_lock
        self._mx_methods = _Methods(self)
        self._mx_spaces = {}
        for child in cls._mx_children:
            space = child(self)
            self._mx_spaces[space._name] = space
            setattr(self, space._name, space)

    @property
    def _cells(self):
        result = self._mx_cells
        if result is None:
            result = {name: getattr(self, normalize(name)) for name in self._mx_cell_names}
            self._mx_cells = result
        return result


class _ItemSpace(_Space):
    __slots__ = ()

    def __getitem__(self, key):
        if self._mx_unpack == 'always' or (self._mx_unpack == 'tuple' and type(key) is tuple):
            return self(*key)
        return self(key)

    def __delitem__(self, key):
        del self._mx_itemspaces[key]

    def _mx_get_item(self, key):
        item = self._mx_itemspaces.get(key)
        if item is not None:
            return item
        lock = getattr(self, '_mx_lock', None)
        if lock is None:
            return self._mx_new_item(key)
        with lock:
            item = self._mx_itemspaces.get(key)
            return item if item is not None else self._mx_new_item(key)

    def _mx_new_item(self, key):
        root = type(self)(self)
        params = self._mx_params
        args = (key,) if len(params) == 1 else key
        ancestors = self._mx_roots
        for item, base in zip(root._mx_walk(), self._mx_walk()):
            for name, kind, value, copy in type(base)._mx_refs:
                existing = getattr(base, name)
                owner = existing.__self__ if copy == 'cell' else existing
                if copy and owner._mx_is_in(self):
                    existing = _mx_sys.BaseSpace._mx_get_object(item, value)
                setattr(item, name, existing)
            for ancestor in ancestors:
                for name in ancestor._mx_params:
                    setattr(item, name, getattr(ancestor, name))
            for name, value in zip(params, args):
                setattr(item, name, value)
            item._mx_roots.extend(ancestors)
            item._mx_roots.append(root)
        self._mx_itemspaces[key] = root
        return root


_SPECIAL_NAMES = frozenset({'_self', '_space', '_model', '_parent', '_name', '_cells'})
_BUILTINS = vars(builtins)
_BUILTIN_NAMES = frozenset(formula_builtin_names())
_FRAME_NAMES = {'dir', 'eval', 'exec', 'globals', 'locals', 'super', 'vars',
                '__builtins__', '__class__', '__name__', '__file__'}
_FRAME_ATTRS = {'_getframe', 'currentframe', '__globals__', 'f_globals', 'f_locals'}
_ADAPTER_GLOBALS = {'__name__': __name__}
_memoize = lru_cache(maxsize=None)


class _FormulaSpec(NamedTuple):
    code: CodeType
    params: tuple
    defaults: Optional[tuple]
    doc: Optional[str]
    annotations: dict
    cached: bool
    facade_lookup: bool
    bare_builtins: frozenset


class _FormulaPlan(NamedTuple):
    specs: dict
    bindings: frozenset
    translated: dict
    space_reason: Optional[str] = None


class _Translation(NamedTuple):
    reason: str
    whole_space: bool = False


@lru_cache(maxsize=512)
def _method_code(params):
    """Arrange for public calls to pass a complete positional key."""
    key = '_mx_cell'
    while key in params:
        key += '_'
    args = ', '.join(params)
    signature = ', '.join(('_self', *params))
    ns = {}
    exec(f'def make({key}):\n'
         f'    def method({signature}):\n'
         f'        return _self._mx_methods[{key}]({args})\n'
         f'    return method\n', ns)
    return ns['make'](None).__code__


def _symbol_tables(table):
    yield table
    for child in table.get_children():
        yield from _symbol_tables(child)


def _direct_formulas(space, params):
    """Accept formulas whose globals mean the same thing on an export Space."""
    cells = dict(space.cells)
    cell_names = set(cells)
    refs = {name for name in space.refs if not name.startswith('_')}
    children = set(space.spaces)
    names = cell_names | refs | children | params | _SPECIAL_NAMES
    if any(normalize(name) != name for name in names):
        return _FormulaPlan({}, frozenset(), {}, 'normalized name')
    if cell_names & (refs | children | params):
        return _FormulaPlan({}, frozenset(), {}, 'overlapping cell binding')

    subscriptable_cells = cell_names | {name for name in refs if isinstance(space.refs[name], Cells)}
    arities = {name: len(cell.formula.signature.parameters) for name, cell in cells.items()
               if cell.is_cached}
    specs, bindings = {}, set()
    reasons = {}
    for name, cell in cells.items():
        spec, translation = _formula_spec(cell, cell_names, refs,
                                          subscriptable_cells, arities)
        if spec is None:
            reasons[name] = translation.reason
            if translation.whole_space:
                return _FormulaPlan({}, frozenset(), reasons, translation.reason)
            continue
        spec, facade_globals = spec
        specs[name] = spec
        bindings.update(facade_globals)
    return _FormulaPlan(specs, frozenset(bindings - specs.keys()), reasons)


@lru_cache(maxsize=4096)
def _lexical_facts(source):
    """Cache source facts only. Binding and signature policy are per Space."""
    node = ast.parse(source).body[0]
    if isinstance(node, ast.Expr):
        node = node.value
    if not isinstance(node, (ast.FunctionDef, ast.Lambda)) or getattr(node, 'decorator_list', ()):
        return None, _Translation('function definition')
    if any(not isinstance(default, ast.Constant) for default in node.args.defaults):
        return None, _Translation('nonliteral default')

    annotated = [(a.arg, a.annotation) for a in node.args.args]
    annotated.append(('return', getattr(node, 'returns', None)))
    annotations = []
    for key, value in annotated:
        if isinstance(value, ast.Constant):
            annotations.append((key, False, value.value))
        elif isinstance(value, ast.Name):
            annotations.append((key, True, value.id))
        elif value is not None:
            return None, _Translation('extended signature')

    nodes = tuple(ast.walk(node))
    calls = {n.func: n for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    call_shapes, subscriptions, values = set(), set(), set()
    for n in nodes:
        if isinstance(n, (ast.Global, ast.ClassDef)):
            return None, _Translation('global assignment or class definition', whole_space=True)
        if isinstance(n, ast.Attribute) and n.attr in _FRAME_ATTRS:
            return None, _Translation('frame-dependent attribute', whole_space=True)
        identifier = (n.attr if isinstance(n, ast.Attribute) else n.arg if isinstance(n, ast.arg)
                      else n.id if isinstance(n, ast.Name) else None)
        if identifier and identifier.startswith('__') and not identifier.endswith('__'):
            return None, _Translation('private name')
        if identifier == '__debug__':
            return None, _Translation('compiler constant')
        if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name):
            subscriptions.add(n.value.id)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            if n not in calls:
                values.add(n.id)
            else:
                call = calls[n]
                count = None if call.keywords or any(isinstance(a, ast.Starred)
                                                     for a in call.args) else len(call.args)
                call_shapes.add((n.id, count))

    table = symtable.symtable(source, '<modelx formula>', 'exec')
    globals_ = set()
    for scope in _symbol_tables(table):
        for symbol in scope.get_symbols():
            key = symbol.get_name()
            if key == '_self' and symbol.is_local():
                return None, _Translation('local binding of _self')
            if symbol.is_global() and symbol.is_referenced():
                globals_.add(key)
    if globals_ & _FRAME_NAMES:
        return None, _Translation('frame-dependent global', whole_space=True)
    return (globals_, call_shapes, subscriptions, values, annotations), None


def _formula_spec(cell, cell_names, refs, subscriptable_cells, arities):
    formula = cell.formula
    f = formula.func
    if not formula.source or f.__closure__ or f.__code__.co_freevars:
        return None, _Translation('missing source or closure')
    if any(p.kind != Parameter.POSITIONAL_OR_KEYWORD or p.name == '_self'
           for p in formula.signature.parameters.values()):
        return None, _Translation('extended signature')
    facts, reason = _lexical_facts(formula.source)
    if facts is None:
        return None, reason
    globals_, calls, subscriptions, values, annotated = facts
    if subscriptions & globals_ & subscriptable_cells:
        return None, _Translation('Cells subscription')
    annotations = {}
    for key, is_name, value in annotated:
        if is_name and (value not in _BUILTIN_NAMES or value in refs or value in cell_names):
            return None, _Translation('extended signature')
        if key != 'return' or not cell.is_cached:
            annotations[key] = _BUILTINS[value] if is_name else value

    # Export qualifies builtins only when the Space declares a Cell or Reference
    # of that name. Parameters and child Spaces alone do not shadow builtins.
    facade_globals = globals_ - (_BUILTIN_NAMES - refs) - cell_names
    # A non-positional call needs Python argument binding only in its caller.
    # Do not penalize unrelated callers of a Cell with the same spelling.
    public = bool(values & globals_ & cell_names) or any(
        name in globals_ and name in arities and count != arities[name]
        for name, count in calls)
    spec = _FormulaSpec(f.__code__, tuple(formula.signature.parameters), f.__defaults__,
                        f.__doc__ if not cell.is_cached else None, annotations, cell.is_cached,
                        public, frozenset(globals_ & (_BUILTIN_NAMES - refs - cell_names)))
    return (spec, facade_globals | (globals_ & cell_names)), None


class _FormulaBuiltins(dict):
    """Resolve globals that need a lookup on the facade at call time."""
    __slots__ = ('space', 'direct')

    def __init__(self, space, direct=False):
        self.space = space
        self.direct = direct

    def __missing__(self, name):
        space = self.space
        cls = type(space)
        if self.direct and name in cls._mx_plan.specs:
            return space._mx_methods[name]
        if name in cls._mx_plan.bindings or name in cls._mx_cell_names:
            return getattr(space, name)
        return _BUILTINS[name]


def _shared_spaces(model):
    """A parameterized root can itself be a shared lookup table."""
    shared = {s.name for s in model.spaces.values() if s.formula is None}
    pending = [model]
    while pending:
        parent = pending.pop()
        pending.extend(parent.spaces.values())
        for ref in parent.refs.values():
            if isinstance(ref, (Cells, BaseSpace)) and ref._is_valid():
                root = ref._idtuple[1]
                if parent is model or root != parent._idtuple[1]:
                    shared.add(root)
    return resolve_locked_spaces(model, shared)


_thread_tables = threading.local()


def _table_index():
    try:
        return _thread_tables.index
    except AttributeError:
        _thread_tables.index = WeakValueDictionary()
        return _thread_tables.index


class _ThreadTable(threading.local):
    """Hold a serialized table and one materialization per reading thread."""

    # Slots on threading.local are shared. Only the serialized bytes are
    # shared, while value lives in the reading thread's own dictionary.
    __slots__ = ('payload',)

    def __getattr__(self, name):
        if name != 'value':
            raise AttributeError(name)
        self.value = pickle.loads(self.payload)
        _table_index()[id(self.value)] = self
        return self.value


def _thread_table(value):
    table = _table_index().get(id(value))
    if table is not None and table.value is value:
        return table
    table = _ThreadTable()
    table.payload = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
    table.value = value
    _table_index()[id(value)] = table
    return table


def _free_threaded():
    return hasattr(sys, "_is_gil_enabled") and not sys._is_gil_enabled()


def _is_table(value):
    pd = sys.modules.get('pandas')
    return pd is not None and isinstance(value, (pd.DataFrame, pd.Series, pd.Index))


def _snapshot(formula):
    @wraps(formula)
    def evaluate(*args, **kwargs):
        result = formula(*args, **kwargs)
        if _is_table(result):
            # Seal the table under the export lock, before any worker sees it.
            return _thread_table(result)
        return result
    return evaluate


def _local_result(method):
    @wraps(method)
    def read(*args, **kwargs):
        result = method(*args, **kwargs)
        return result.value if type(result) is _ThreadTable else result
    return read


def _table_ref(name, member, table):
    """Keep the original slot or dict entry for explicit overrides."""
    def read(obj):
        if member:
            value = member.__get__(obj)
        else:
            try:
                value = vars(obj)[name]
            except KeyError:
                raise AttributeError(name) from None
        return table.value if value is table else value

    def assign(obj, value):
        # ItemSpace construction copies a reference from the current thread.
        if value is table.value:
            value = table
        if member:
            member.__set__(obj, value)
        else:
            vars(obj)[name] = value

    def delete(obj):
        if member:
            member.__delete__(obj)
        else:
            try:
                del vars(obj)[name]
            except KeyError:
                raise AttributeError(name) from None

    return property(read, assign, delete)


def _isolate_refs(obj, tables):
    cls = type(obj)
    for name in (public_names(vars(obj)) if not isinstance(obj, _Space) else
                 (r[0] for r in cls._mx_refs)):
        value = getattr(obj, name, None)
        table = tables.get(id(value))
        if table is not None:
            member = vars(cls).get(name)
            if not isinstance(member, MemberDescriptorType):
                member = None
            setattr(cls, name, _table_ref(name, member, table))
            setattr(obj, name, value)


class _UnaryMemo(dict):
    """Use a scalar dictionary key and Python only on a cache miss."""
    __slots__ = ('evaluate',)

    def __missing__(self, key):
        result = self.evaluate(key)
        self[key] = result
        return result


class _LockedMemo(_UnaryMemo):
    __slots__ = ('lock',)

    def __missing__(self, key):
        with self.lock:
            if key in self:
                return self[key]
            return super().__missing__(key)


def _cell_cache(formula, count, lock, isolate):
    evaluate = _snapshot(formula) if isolate else formula
    # functools can distinguish 1 from 1.0 on a single argument. Export
    # uses scalar dict keys for this case. Shared misses also need locking.
    if lock is None and count != 1:
        return _memoize(evaluate)
    if lock is None:
        store = _UnaryMemo()
    else:
        store = _LockedMemo()
        store.lock = lock
    if count == 1:
        store.evaluate = evaluate
        memo = store.__getitem__
    else:
        store.evaluate = lambda args: evaluate(*args)

        def memo(*args):
            return store[args]

    return _local_result(memo) if isolate else memo


def _public_method(clsname, name, params, defaults, doc, annotations):
    closure = (lambda: name).__closure__
    method = FunctionType(_method_code(params), _ADAPTER_GLOBALS, name, defaults, closure)
    method.__qualname__ = clsname + '.' + name
    method.__doc__ = doc
    if annotations:
        method.__annotations__ = annotations.copy()
    return method


@lru_cache(maxsize=128)
def _item_code(params):
    key = key_expression(params)
    signature = ', '.join(('_self', *params))
    ns = {}
    exec(f'def __call__({signature}):\n    return _self._mx_get_item({key})\n', ns)
    return ns['__call__'].__code__


@lru_cache(maxsize=128)
def _item_definition(name, signature, key):
    head = f'def __call__(_self, {signature}):'
    return compile(f'class {name}:\n    {head}\n        return _self._mx_get_item({key})\n',
                   '<modelx Space signature>', 'exec')


@lru_cache(maxsize=128)
def _literal_space_defaults(source):
    node = ast.parse(source).body[0]
    if isinstance(node, ast.Expr):
        node = node.value
    return all(isinstance(default, ast.Constant) for default in node.args.defaults)


def _item_signature(space):
    """Use export's argument convention for signatures beyond plain literals."""
    signature = space.formula.signature
    defaults = space.formula.func.__defaults__
    params = tuple(signature.parameters.values())
    clsname = '_c_' + normalize(space.name)
    if (signature.return_annotation is Parameter.empty
            and all(p.kind == Parameter.POSITIONAL_OR_KEYWORD
                    and p.annotation is Parameter.empty for p in params)
            and (not defaults or _literal_space_defaults(space.formula.source))):
        names = tuple(map(normalize, signature.parameters))
        required = sum(p.default is Parameter.empty for p in params)
        call = FunctionType(_item_code(names), _ADAPTER_GLOBALS, '__call__', defaults)
        call.__qualname__ = clsname + '.__call__'
        return names, required, call

    from .exporter import get_space_formula_attrs

    attrs = get_space_formula_attrs(space)
    ns = dict(_ADAPTER_GLOBALS)
    exec(_item_definition(clsname, attrs.param_str, attrs.key_str), ns)
    return (tuple(map(normalize, attrs.params)), len(attrs.required_params),
            ns[clsname].__call__)


def _namespace_slot(name):
    """Give formula globals and slotted attributes a single owner."""
    def read(obj):
        try:
            return obj._mx_namespace[name]
        except KeyError:
            raise AttributeError(f"{type(obj).__name__!r} object has no attribute {name!r}") from None

    def write(obj, value):
        obj._mx_namespace[name] = value

    def delete(obj):
        try:
            del obj._mx_namespace[name]
        except KeyError:
            raise AttributeError(name) from None

    return property(read, write, delete)


class _Methods(dict):
    """Bind each Cell on first use. Direct sibling calls then use LOAD_GLOBAL."""
    __slots__ = ('space', 'facade', 'lock', 'isolate')

    def __init__(self, space):
        self.space = space
        self.lock = getattr(space, '_mx_lock', None)
        self.isolate = self.lock is not None and _free_threaded()
        cls = type(space)
        ns = space._mx_namespace
        ns.update(cls._mx_builtins, __name__=__name__, _self=space,
                  __builtins__=_FormulaBuiltins(space, cls._mx_slotted))
        if cls._mx_facade:
            self.facade = dict(cls._mx_builtins, __name__=__name__, _self=space,
                               __builtins__=_FormulaBuiltins(space))

    def __missing__(self, name):
        space = self.space
        cls = type(space)
        spec = cls._mx_plan.specs.get(name)
        if spec is None:
            body, count = cls._mx_adapted[name]
            method = MethodType(body, space)
        else:
            ns = self.facade if spec.facade_lookup else space._mx_namespace
            method = FunctionType(spec.code, ns, name, spec.defaults)
            count = len(spec.params)
        if spec is None or spec.cached:
            method = _cell_cache(method, count, self.lock, self.isolate)
        # Binding runs no user code. Concurrent readers must agree on the
        # published cache before any of them evaluates the formula.
        method = self.setdefault(name, method)
        if spec is not None and cls._mx_slotted:
            space._mx_namespace[name] = method
        return method


@lru_cache(maxsize=32)
def _translated_source(source, cells, cacheless):
    from .transformer import FormulaTransformer

    translator = FormulaTransformer(source, cells, cacheless)
    return translator.transformed.code, translator.func_attrs


def _adapted_formulas(space, refs, direct, clsname, base, attrs):
    from .transformer import formula_sources

    source, signatures = _translated_source(*formula_sources(space, refs, direct))
    ns = {'__name__': __name__, '_base': base, '_layout': attrs}
    header = f'class {clsname}(_base):\n    locals().update(_layout)\n'
    cached = {normalize(name) for name, cell in space.cells.items() if cell.is_cached}
    wrappers = []
    for name, sig in signatures.items():
        if normalize(name) in cached:
            params = ', ' + sig.param_str if sig.params else ''
            wrappers.append(
                f'def {name}(_self{params}):\n'
                f'    return _self._mx_methods[{normalize(name)!r}]({sig.arg_str})\n')
    # Class scope is necessary for Python's private-name and __class__ rules.
    exec(compile(header + indent(source + '\n' + '\n'.join(wrappers), '    '),
                 f'<modelx {space.fullname}>', 'exec'), ns)
    cls = ns[clsname]
    result = {}
    for name, sig in signatures.items():
        key = normalize(name)
        if key in cached:
            result[key] = getattr(cls, '_f_' + key), len(sig.params)
    return cls, result


def _reference_plan(obj, inputs):
    result = []
    for name in public_names(obj.refs):
        value = obj.refs[name]
        kind, target = describe_reference(obj, value)
        copy = None
        if kind == 'path':
            target = tuple(map(normalize, target))
            if relative_copy(obj, name, value):
                copy = 'cell' if isinstance(value, Cells) else 'space'
        elif kind == 'input':
            inputs[id(value)] = value
            target = id(value)
        result.append((normalize(name), kind, target, copy))
    return tuple(result)


def _space_type(space, parent_params, use_slots, locked, inputs):
    params, required, call = _item_signature(space) if space.formula else ((), 0, None)
    scope = parent_params | set(params)
    children = tuple(_space_type(space.spaces[name], scope, use_slots, locked, inputs)
                     for name in public_names(space.spaces))
    refs = _reference_plan(space, inputs)
    plan = _direct_formulas(space, scope)
    specs = plan.specs
    name = normalize(space.name)
    clsname = '_c_' + name
    attrs = dict(_name=name, _mx_params=params, _mx_children=children,
                 _mx_cell_names=tuple(map(normalize, space.cells)),
                 _mx_shared=space.fullname in locked, _mx_slotted=use_slots,
                 _mx_refs=refs, _mx_plan=plan,
                 _mx_builtins={key: _BUILTINS[key] for spec in specs.values()
                               for key in spec.bare_builtins},
                 _mx_facade=any(spec.facade_lookup for spec in specs.values()))
    if use_slots:
        names = [child._name for child in children] + [r[0] for r in refs] + list(scope)
        attrs['__slots__'] = slot_names(space, names, set(attrs['_mx_cell_names']))
    if space.formula:
        attrs['_mx_unpack'] = item_unpack(len(params), required)
        attrs['__call__'] = call
    base = _ItemSpace if space.formula else _Space
    if len(specs) == len(space.cells):
        cls, adapted = type(clsname, (base,), attrs), {}
    else:
        cls, adapted = _adapted_formulas(space, public_names(space.refs), specs, clsname, base, attrs)
    cls._mx_adapted = adapted
    for key, spec in specs.items():
        setattr(cls, key, _public_method(clsname, key, spec.params, spec.defaults,
                                        spec.doc, spec.annotations))
    return cls


def _build(model, use_slots):
    inputs = {}
    locked = _shared_spaces(model)
    children = tuple(_space_type(model.spaces[name], set(), use_slots, locked, inputs)
                     for name in public_names(model.spaces))
    refs = _reference_plan(model, inputs)
    cls = type('_c_' + normalize(model.name), (_Model,), {})
    result = cls(normalize(model.name), model.path if model.path is not None else Path.cwd(), children)
    # Copy once to retain aliases, including aliases inside object columns.
    inputs = pickle.loads(pickle.dumps(inputs, protocol=pickle.HIGHEST_PROTOCOL))
    tables = {}
    if _free_threaded():
        for value in inputs.values():
            if _is_table(value):
                table = _thread_table(value)
                tables[id(value)] = table
    for obj in result._mx_walk():
        for name, kind, value, _ in refs if obj is result else type(obj)._mx_refs:
            if kind == 'path':
                value = _mx_sys.BaseSpace._mx_get_object(obj, value)
            elif kind == 'module':
                value = import_module(value)
            elif kind == 'input':
                value = inputs[value]
            setattr(obj, name, value)
        if tables:
            _isolate_refs(obj, tables)
        if obj is not result:
            space_type = type(obj)
            # Migrate the prototype before it is published. Future ItemSpaces
            # use the property from construction, with no duplicate slot value.
            for name in space_type._mx_plan.bindings - _BUILTIN_NAMES:
                member = vars(space_type).get(name)
                if isinstance(member, MemberDescriptorType):
                    if hasattr(obj, name):
                        obj._mx_namespace[name] = getattr(obj, name)
                        delattr(obj, name)
                    setattr(space_type, name, _namespace_slot(name))
    if model.macros:
        macros = {'mx_model': result, normalize(model.name): result}
        exec(macro_definitions(model), macros)
        result._mx_macros = {name: macros[normalize(name)] for name in model.macros}
        for name, macro in result._mx_macros.items():
            if not hasattr(result, name):
                setattr(result, name, macro)
    return result


@contextmanager
def execution(model, mode, use_slots):
    if mode != 'fast':
        raise ValueError("Expected mode='fast'")
    yield _build(model, use_slots)
