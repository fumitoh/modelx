# Copyright (c) 2017-2026 Fumito Hamamura <fumito.ham@gmail.com>

# This library is free software: you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation version 3.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public
# License along with this library.  If not, see <http://www.gnu.org/licenses/>.

import collections
import pathlib
import sys
import textwrap
import types
import pprint
import inspect
import unicodedata
import warnings
try:
    from functools import cached_property
except ImportError:     # - Python 3.7
    cached_property = property
import pickle

from modelx.core import mxsys
from modelx.core.base import Interface
from modelx.core.parent import BaseParent
from modelx.core.model import Model
from modelx.core.space import BaseSpace, DynamicSpace
from modelx.core.cells import Cells
from modelx.serialize.ziputil import write_str_utf8, copy_file
from modelx.core.util import abs_to_rel_tuple

from .transformer import (
    FormulaTransformer, lambda_to_func, is_lambda_expr, get_func_attrs,
    SELF_NAME)

this_dir = pathlib.Path(__file__).parent

MODEL_VAR = 'mx_model'
MODEL_MODULE = '_mx_model'
SPACE_MODULE = '_mx_classes'
DATA_MODULE = '_mx_io'  # _mx_io is hard-coded in _mx_sys
MACRO_MODULE = '_mx_macros'
SPACE_PKG_PREFIX = '_m_'
SPACE_CLS_PREFIX = '_c_'

# The methods of the generated classes name their instance ``_self``, not
# ``self``, so that a formula is free to use ``self``. The name is SELF_NAME
# of transformer.py, which also says why no parameter can have it: the
# templates below take it as their ``{SELF}`` field, the fragments built
# from strings use the constant, and FormulaTransformer gives it to the
# methods made from formulas. _mx_sys.py is not generated and keeps ``self``.

# The attribute of the generated Model class and of every locked Space class
# that holds the threading.RLock shared by the locked Spaces of a model. Its
# assignment in a Space __init__ is also the marker modelx-cython reads to tell
# a locked Space class from an unlocked one.
LOCK_ATTR = '_mx_lock'

# The cap on the ItemSpaces of a Space (devnotes/007-ItemSpaceCapDesign.md),
# generated only when the Exporter is given ``use_item_cap``. Each object of
# a parameterized Space class then has a generation, which CLEAR_METHOD
# raises when it empties the values of the object's Cells.
GEN_ATTR = '_mx_gen'
CLEAR_METHOD = '_mx_clear'

# Under a cap ``Space[args]`` returns a handle in place of the ItemSpace.
# The class of the handles of a Space is generated beside the class of the
# Space, and has this prefix where that one has SPACE_CLS_PREFIX.
HANDLE_CLS_PREFIX = '_h_'

# The attributes that the cap code gives each object of such a class, with
# the values that __init__ assigns. The templates of SpaceTranslator write
# the names out.
CAP_ATTRS = (
    (GEN_ATTR, '0'),
    ('_mx_in_use', 'False'),    # a Cells of the object is being calculated
    ('_mx_cap', '0'),           # the cap of the Space, 0 for none
    ('_mx_tls', 'None'),        # the per-thread store of a Space with a cap
)

# One more such attribute, whose value depends on the Space: the parameters
# that the ordering check covers, as their positions among the parameters of
# the Space, most significant first. It is every parameter when an object is
# made, and an empty tuple for no check.
ORDER_ATTR = '_mx_order'


def resolve_locked_spaces(model: Model, spec):
    """Return the fullnames of the Spaces that ``spec`` asks to lock.

    ``spec`` is :obj:`None` or an iterable whose items are Spaces of
    ``model`` or their names relative to the model, dotted for a nested
    Space (``"Parent.Child"``). Each Space named is locked together with
    every Space below it, so the result holds the descendants as well.
    Validation happens here, before the export writes anything.
    """
    if spec is None:
        return frozenset()
    if isinstance(spec, (str, BaseSpace)):
        raise TypeError(
            "locked_spaces must be an iterable of Spaces or Space names, "
            "not %r" % (spec,))

    listed = [_resolve_space(model, item) for item in spec]

    result = set()
    for space in listed:
        que = collections.deque([space])
        while que:
            s = que.popleft()
            result.add(s.fullname)
            que.extend(s.spaces.values())

    # Exactly-once holds per Space instance. A locked Space below an
    # unlocked parameterized Space is copied into each of its ItemSpaces,
    # and each copy computes its Cells once.
    for space in listed:
        parent = space.parent
        while isinstance(parent, BaseSpace):
            if parent.formula is not None and parent.fullname not in result:
                warnings.warn(
                    "locked_spaces: %r is below the parameterized Space %r, "
                    "which is not locked. Each ItemSpace of %r has its own "
                    "copy of %r, so its Cells are computed once per "
                    "ItemSpace, not once per model."
                    % (space.fullname, parent.fullname,
                       parent.fullname, space.fullname))
                break
            parent = parent.parent

    return frozenset(result)


def _resolve_space(model: Model, item):
    """Return the Space of ``model`` that ``item`` designates."""
    if isinstance(item, str):
        obj = model
        for name in item.split('.'):
            spaces = obj.spaces
            if name not in spaces:
                raise ValueError(
                    "locked_spaces: %r is not a Space of Model %r"
                    % (item, model.name))
            obj = spaces[name]
        return obj
    elif isinstance(item, DynamicSpace):
        raise ValueError(
            "locked_spaces: %r is an ItemSpace; pass the parameterized "
            "Space it belongs to instead. Its ItemSpaces are locked with it."
            % (item,))
    elif isinstance(item, BaseSpace):
        if item.model is not model:
            raise ValueError(
                "locked_spaces: %r is not a Space of Model %r"
                % (item, model.name))
        return item
    else:
        raise TypeError(
            "locked_spaces: expected a Space or a Space name, got %r"
            % (item,))


def check_item_cap_spaces(model: Model, locked_spaces):
    """Refuse the Spaces that the cap code does not support yet.

    The cap code is generated for every parameterized Space that is not
    locked. Such a Space can have child Spaces without parameters, at any
    depth. For now it can have no parameterized Space below it: an
    ItemSpace with nested ItemSpaces cannot be reused yet.
    ``locked_spaces`` holds the fullnames of the locked Spaces, as
    :func:`resolve_locked_spaces` returns them. Validation happens here,
    before the export writes anything.
    """
    que = collections.deque(model.spaces.values())
    while que:
        space = que.popleft()
        que.extend(space.spaces.values())
        if space.formula is None or space.fullname in locked_spaces:
            continue

        below = collections.deque(space.spaces.values())
        while below:
            s = below.popleft()
            if s.formula is not None:
                raise NotImplementedError(
                    "use_item_cap: %r is a parameterized Space below the "
                    "parameterized Space %r. The cap code does not support "
                    "nested ItemSpaces yet."
                    % (s.fullname, space.fullname))
            below.extend(s.spaces.values())


def normalize(name):
    """Return ``name`` as the compiler stores it.

    Python normalises every identifier in a source file to NFKC, but a
    ``__slots__`` entry is a string and is not normalised. A Reference named
    with a fullwidth letter, which :meth:`str.isidentifier` accepts and modelx
    keeps verbatim, is therefore assigned under its normalised name and has to
    be declared under that name too.
    """
    return unicodedata.normalize('NFKC', name)


def get_space_formula_attrs(space: BaseSpace):
    """Return the FuncAttrs of a parameterized Space's formula.

    ``space.formula`` must not be None. The parameter assignments and the
    ``__slots__`` entries for them are both derived from the result, so that
    the two cannot disagree.
    """
    src = space.formula.source
    if is_lambda_expr(src):
        src = lambda_to_func(src, '_formula')
    return get_func_attrs(src)


class Exporter:

    def __init__(self, model: Model, path, use_slots: bool = True,
                 locked_spaces=None, use_item_cap: bool = False):
        self.model = model
        self.path = pathlib.Path(path)
        self.use_slots = use_slots
        self.locked_spaces = resolve_locked_spaces(model, locked_spaces)
        # Whether the cap code is generated: the option of the same name
        # of Model.export and export_model.
        self.use_item_cap = bool(use_item_cap)
        if self.use_item_cap:
            check_item_cap_spaces(model, self.locked_spaces)

    def gen_parents(self):
        """Generator yielding model and spaces in breadth-first order"""
        que = collections.deque([self.model])
        while que:
            parent = que.popleft()
            yield parent
            for child in parent.spaces.values():
                que.append(child)

    def export(self):
        io_manager = DataManager(self.model)

        # Create self.path dir and Write Model module
        write_str_utf8(
            ModelTranslator(self.model, io_manager,
                            use_lock=bool(self.locked_spaces)).code,
            self.path / (MODEL_MODULE + '.py'))

        # Write _mx_sys.py
        copy_file(this_dir / '_mx_sys.py', self.path / '_mx_sys.py')
        
        # Write _mx_macros.py if macros exist
        if self.model.macros:
            write_str_utf8(
                MacroTranslator(self.model).code,
                self.path / (MACRO_MODULE + '.py'))

        for parent in self.gen_parents():

            if parent is self.model:
                init_line = f'from .{MODEL_MODULE} import ({MODEL_VAR}, {self.model.name})'
                if self.model.macros:
                    # Add macros to __init__.py imports
                    macro_names = ', '.join(self.model.macros.keys())
                    init_line += f'\nfrom .{MACRO_MODULE} import ({macro_names})'
            else:
                init_line = f"from . import {SPACE_MODULE}"

            cur_dir = self.path / "/".join(
                SPACE_PKG_PREFIX + n for n in parent.fullname.split(".")[1:])

            if parent is self.model or parent.spaces:
                write_str_utf8(init_line, cur_dir / '__init__.py')

                # Write space modules
                write_str_utf8(
                    SpaceTranslator(parent, io_manager, self.use_slots,
                                    self.locked_spaces,
                                    self.use_item_cap).code,
                    cur_dir / (SPACE_MODULE + '.py'))

        # Write IO metadata
        ios = io_manager.get_literal_ios()
        specs = io_manager.get_literal_specs()

        if io_manager.ios or io_manager.iospecs:
            code = textwrap.dedent("""\
            ios = (
            {ios})

            iospecs = (
            {iospecs})
            """).format(ios=ios, iospecs=specs)
            write_str_utf8(
                code,
                self.path / (DATA_MODULE + '.py'))
            io_manager.write_ios(self.path)

        # Write pickle data
        io_manager.pickle(self.path / '_mx_pickled')


class DataManager:

    def __init__(self, model: Model):
        self.model = model
        self.iospecs = {id(spec.value): spec for spec in model.iospecs}
        self.ios = {id(v): v for v in mxsys.iomanager.get_ios(model).values()}
        self.pickle_data = {}   # id(value): value

    def get_code(self, value):
        key = id(value)
        if key in self.iospecs:
            return f"io_data[{key}]"
        else:   # pickle
            if key not in self.pickle_data:
                self.pickle_data[key] = value
            else:
                assert value is self.pickle_data[key]
            return f"pickle_data[{key}]"

    def get_literal_ios(self):
        ios = {
            pathlib.PurePath(v.path).as_posix(): {
                'type': v.__class__.__name__,
                **v.persistent_args
            }
            for v in self.ios.values()}
        if sys.version_info < (3, 8):
            return str(ios)
        else:
            return pprint.pformat(ios, sort_dicts=False)

    def get_literal_specs(self):
        specs = {k: {'type': v.__class__.__name__,
                     'io': pathlib.PurePath(v.io.path).as_posix(),
                     'kwargs': v._on_serialize({})}
                 for k, v in self.iospecs.items()}
        if sys.version_info < (3, 8):
            return str(specs)
        else:
            return pprint.pformat(specs, sort_dicts=False)

    def write_ios(self, root):
        mxsys.iomanager.write_ios(self.model, root)

    def pickle(self, path):
        if self.pickle_data:
            with open(path, 'wb') as f:
                pickle.dump(self.pickle_data, f)


class ParentTranslator:

    module_template = ''
    threading_import = ''   # set by ModelTranslator when the model has a lock
    space_dict_template = textwrap.dedent("""\
    {SELF}._mx_spaces = {{
    {elements}
    }}
    """)

    def __init__(self, parent: BaseParent, io_manager: DataManager):
        self.parent = parent
        self.io_manager = io_manager

    @cached_property
    def code(self):
        return self.module_template.format(
            dots=self.dots,
            threading_import=self.threading_import,
            MODEL_VAR=MODEL_VAR,
            SPACE_MODULE=SPACE_MODULE,
            child_imports=self.child_imports,
            name=self.parent.name,
            class_defs=self.class_defs,
        )

    @cached_property
    def dots(self):
        return '.' * len(self.parent._idtuple)

    @cached_property
    def child_imports(self):
        result = []
        for k, v in self.parent.spaces.items():
            if v.spaces:
                result.append('from . import ' + SPACE_PKG_PREFIX + k)

        return '\n'.join(result)

    def class_defs(self):
        raise NotImplementedError

    def ref_names(self, parent):
        """Names of the References assigned as attributes of ``parent``.

        The single source of truth for :meth:`ref_assigns`,
        :meth:`ref_copies` and, in :class:`SpaceTranslator`, for the
        ``__slots__`` entries of the References.
        """
        return [k for k in parent.refs if k[0] != "_"]

    def space_names(self, parent):
        """Names of the child Spaces assigned as attributes of ``parent``.

        The single source of truth for :meth:`space_assigns`,
        :meth:`space_dict` and, in :class:`SpaceTranslator`, for the
        ``__slots__`` entries of the child Spaces.
        """
        return [k for k in parent.spaces if k[0] != "_"]

    def ref_assigns(self, parent, copy=False):
        result = []
        for k in self.ref_names(parent):
            if copy:
                result.append(SELF_NAME + '.' + k + ' = other.' + k)
            else:
                result.append(
                    SELF_NAME + '.' + k + ' = '
                    + self.ref_value(parent, parent.refs[k]))

        if result:
            result.insert(0, "# Reference assignment")
        else:
            result.append('pass')

        return "\n".join(result)

    def ref_copies(self, parent):
        result = []
        for k in self.ref_names(parent):
            v = parent.refs[k]

            base_k = 'base.' + k
            self_k = SELF_NAME + '.' + k

            if isinstance(v, (Cells, BaseSpace)):

                proxy = parent._get_object(k, as_proxy=True)
                refmode = proxy.refmode
                if refmode == 'auto' or refmode == 'relative':
                    if_clause = 'if ' + (base_k + '.__self__' if isinstance(v, Cells) else base_k) + '._mx_is_in(base_root) else ' + base_k
                    result.append(self_k + ' = ' + self.ref_value(parent, v) + ' ' + if_clause)
                elif refmode == 'absolute' or (
                        refmode is None and isinstance(proxy.parent, Model)):
                    # refmode is None for model-level (global) references,
                    # which are inherited unchanged across spaces.
                    result.append(self_k + ' = ' + base_k)
                else:
                    raise RuntimeError('must not happen')
            else:
                result.append(self_k + ' = ' + base_k)

        if result:
            result.insert(0, "# Reference assignment")
        else:
            result.append('pass')

        return "\n".join(result)

    def ref_value(self, parent, value):

        literal_types = [bool, int, float, str, type(None)]
        if isinstance(value, Interface):
            if value._is_valid():
                ids = list(abs_to_rel_tuple(value._idtuple, parent._idtuple))
                # example of ids -> attrs:
                # ('...', 'foo', 'bar') -> ['_self', '_parent', '_parent', 'foo', 'bar']
                attrs = [SELF_NAME] + ['_parent'] * (len(ids[0]) - 1) + ids[1:]
                return '.'.join(attrs)
            else:
                return 'None'
        elif any(type(value) is t for t in literal_types):
            return pprint.pformat(value)
        elif (isinstance(value, types.ModuleType)
              and value in sys.modules.values()):
            # Module
            return "_mx_sys.import_module('" + value.__name__ + "')"
        else:   # Save Data or Pickle
            return self.io_manager.get_code(value)

    def space_dict(self, parent):
        elms = []
        for k in self.space_names(parent):
            elms.append("'" + k + "': " + SELF_NAME + '.' + k)

        return self.space_dict_template.format(
            SELF=SELF_NAME,
            elements=textwrap.indent(",\n".join(elms), ' ' * 4)
        )


class ModelTranslator(ParentTranslator):
    
    module_template = textwrap.dedent("""\
    from . import _mx_sys{threading_import}
    from . import {SPACE_MODULE}
    
    {class_defs}
    
    {MODEL_VAR} = {name} = _c_{name}()
    """)
    
    class_template = textwrap.dedent("""\
    class _c_{name}(_mx_sys.BaseModel):
    
        def __init__({SELF}):
        
            # modelx variables
            {SELF}._parent = None
            {SELF}._model = {SELF}
            {SELF}._name = "{name}"
                
    {space_assigns}
    {space_dict}
    
            {SELF}._mx_load_io()
    
        def _mx_assign_refs({SELF}, io_data, pickle_data):

    {ref_assigns}
    """)

    lock_init = textwrap.dedent("""\
    # Lock shared by the locked Spaces
    {SELF}.{LOCK_ATTR} = threading.RLock()

    """).format(SELF=SELF_NAME, LOCK_ATTR=LOCK_ATTR)

    def __init__(self, parent: BaseParent, io_manager: DataManager,
                 use_lock: bool = False):
        super().__init__(parent, io_manager)
        self.use_lock = use_lock
        if use_lock:
            self.threading_import = '\nimport threading'

    @cached_property
    def class_defs(self):
        space_assigns = self.space_assigns(self.parent)
        if self.use_lock:
            # Created before the Spaces, whose __init__ copies the reference.
            space_assigns = self.lock_init + space_assigns

        return self.class_template.format(
            SELF=SELF_NAME,
            name=self.parent.name,
            space_assigns=textwrap.indent(space_assigns, ' ' * 8),
            space_dict=textwrap.indent(self.space_dict(self.parent), ' ' * 8),
            ref_assigns=textwrap.indent(self.ref_assigns(self.parent), ' ' * 8)
        )

    def space_assigns(self, parent):
        result = []
        for k in self.space_names(parent):
            result.append(
                SELF_NAME + '.' + k + " = " + SPACE_MODULE + "."
                + SPACE_CLS_PREFIX + k + "(" + SELF_NAME + ")")
        if result:
            result.insert(0, "# Space assignments")

        return "\n".join(result)


class SpaceTranslator(ParentTranslator):

    module_template = textwrap.dedent("""\
    from {dots} import _mx_sys
    {child_imports}

    {class_defs}
    """)

    class_template = textwrap.dedent("""\

    _v_cells_names_{name} = [{cells_name_list}]
    _v_space_params_{name} = [{space_param_list}]


    class _c_{name}(_mx_sys.BaseSpace):
    {slots_decl}
        def __init__({SELF}, parent):

            # modelx variables
            {SELF}._space = {SELF}
            {SELF}._parent = parent
            {SELF}._model = parent._model
            {SELF}._name = "{name}"

    {space_assigns}
    {space_dict}
            {SELF}._mx_cells = {{}}     # Populated on calling {SELF}._cells
            {SELF}._mx_is_cells_set = False
    {itemspace_dict}
            {SELF}._mx_roots = []     # Dynamic Space only

    {cache_vars}

        def _mx_assign_refs({SELF}, io_data, pickle_data):

    {ref_assigns}

        def _mx_copy_refs({SELF}, base, base_root):

    {ref_copies}

    {methods}

    {cache_methods}

    {itemspace_methods}
    
    {getitem}

    {delitem}
    {handle_class}""")

    # Attributes that ``class_template`` assigns in ``__init__`` on its own,
    # in the order they appear there. Everything else is contributed by one of
    # the placeholders and is collected in ``_get_class_def``.
    template_attrs = (
        '_space', '_parent', '_model', '_name',
        '_mx_cells', '_mx_is_cells_set', '_mx_roots')

    slots_template = """
    __slots__ = (
{names}
    )
"""

    cache_method_noparam = textwrap.dedent("""\
    def {name}({SELF}):
        if {SELF}._has_{name}:
            return {SELF}._v_{name}
        else:
            _mx_val = {SELF}._v_{name} = {SELF}._f_{name}()
            {SELF}._has_{name} = True
            return _mx_val

    """)

    cache_method = textwrap.dedent("""\
    def {name}({SELF}, {params}):
        if {idx_args} in {SELF}._v_{name}:
            return {SELF}._v_{name}[{idx_args}]
        else:
            _mx_val = {SELF}._f_{name}({args})
            {SELF}._v_{name}[{idx_args}] = _mx_val
            return _mx_val

    """)

    # The locked variants keep the cache-hit path of the templates above
    # byte for byte and take the model lock only on a miss. The value is
    # stored before the flag, so that a thread that reads the flag without
    # the lock sees the value once it sees the flag.
    cache_method_noparam_locked = textwrap.dedent("""\
    def {name}({SELF}):
        if {SELF}._has_{name}:
            return {SELF}._v_{name}
        with {SELF}._mx_lock:
            if {SELF}._has_{name}:
                return {SELF}._v_{name}
            _mx_val = {SELF}._v_{name} = {SELF}._f_{name}()
            {SELF}._has_{name} = True
            return _mx_val

    """)

    cache_method_locked = textwrap.dedent("""\
    def {name}({SELF}, {params}):
        if {idx_args} in {SELF}._v_{name}:
            return {SELF}._v_{name}[{idx_args}]
        with {SELF}._mx_lock:
            if {idx_args} in {SELF}._v_{name}:
                return {SELF}._v_{name}[{idx_args}]
            _mx_val = {SELF}._f_{name}({args})
            {SELF}._v_{name}[{idx_args}] = _mx_val
            return _mx_val

    """)

    itemspace_methods = textwrap.dedent("""\
    def _mx_copy_params({SELF}, other):
    {param_copies}

    @staticmethod
    def _mx_assign_params(_mx_space, {args}):
    {param_assigns}

    def __call__({SELF}, {params}):
        _mx_key = {idx_args}
        if _mx_key in {SELF}._mx_itemspaces:
            return {SELF}._mx_itemspaces[_mx_key]
        else:
            _mx_base = {SELF}
            _mx_root = _mx_base.__class__({SELF})
            for _mx_s, _mx_b in zip(_mx_root._mx_walk(), _mx_base._mx_walk()):
                _mx_s._mx_copy_refs(_mx_b, _mx_base)
                for _mx_r in {SELF}._mx_roots:
                    _mx_r._mx_copy_params(_mx_s)

                {SELF}._mx_assign_params(_mx_s, {args})
                _mx_s._mx_roots.extend({SELF}._mx_roots)
                _mx_s._mx_roots.append(_mx_root)

            {SELF}._mx_itemspaces[_mx_key] = _mx_root
            return _mx_root

    """)

    # A single lookup on the hit path, so that a concurrent ``del`` of the
    # key cannot turn the check-then-get of the template above into a
    # KeyError. The root is published into _mx_itemspaces only once its
    # whole subtree is built.
    itemspace_methods_locked = textwrap.dedent("""\
    def _mx_copy_params({SELF}, other):
    {param_copies}

    @staticmethod
    def _mx_assign_params(_mx_space, {args}):
    {param_assigns}

    def __call__({SELF}, {params}):
        _mx_key = {idx_args}
        _mx_root = {SELF}._mx_itemspaces.get(_mx_key)
        if _mx_root is not None:
            return _mx_root
        with {SELF}._mx_lock:
            _mx_root = {SELF}._mx_itemspaces.get(_mx_key)
            if _mx_root is not None:
                return _mx_root
            _mx_base = {SELF}
            _mx_root = _mx_base.__class__({SELF})
            for _mx_s, _mx_b in zip(_mx_root._mx_walk(), _mx_base._mx_walk()):
                _mx_s._mx_copy_refs(_mx_b, _mx_base)
                for _mx_r in {SELF}._mx_roots:
                    _mx_r._mx_copy_params(_mx_s)

                {SELF}._mx_assign_params(_mx_s, {args})
                _mx_s._mx_roots.extend({SELF}._mx_roots)
                _mx_s._mx_roots.append(_mx_root)

            {SELF}._mx_itemspaces[_mx_key] = _mx_root
            return _mx_root

    """)

    # The cap code. Without a cap, the ItemSpaces are in the dictionary of
    # the Space as above, with a single lookup as in the locked template.
    # With a cap they belong to the thread that asks for them: a thread
    # holds no more than the cap, and reuses the object of the oldest one it
    # created for a key that it does not hold. The dict of the thread has
    # its keys in the order they were put in, so the first is the oldest.
    # A reused object is cleared and gets the new arguments. It keeps its
    # References, and the ItemSpaces made from the object itself are
    # dropped. The child Spaces of the ItemSpace, at every depth, hold
    # values of the old arguments and a copy of those arguments, so each of
    # them is cleared and gets the new arguments as well: {tree_reuse} has
    # a direct call of each for every Space of the static tree, and is
    # empty for a Space that has no child Space. Their References stay too.
    #
    # With a cap the request returns a handle, not the object, which the
    # next key may be given. The dict of the thread holds the handle of
    # each ItemSpace, and a new one is made each time an object is created
    # or reused. An object that is in use, because one of its Cells is
    # being calculated for a caller outside it, is not reused: the request
    # raises ItemInUseError before anything has changed.
    #
    # The ordering check comes first for a key that the thread does not
    # hold. It compares the key with the last one in the dict, that of the
    # newest ItemSpace, which is always held. The direction is kept last,
    # once the ItemSpace is held: a request that fails leaves it as it was.
    # {order_check} and {order_keep} are one of the two pairs below.
    itemspace_methods_capped = textwrap.dedent("""\
    def _mx_copy_params({SELF}, other):
    {param_copies}

    @staticmethod
    def _mx_assign_params(_mx_space, {args}):
    {param_assigns}

    def _mx_new_item({SELF}, {args}):
        _mx_base = {SELF}
        _mx_root = _mx_base.__class__({SELF})
        for _mx_s, _mx_b in zip(_mx_root._mx_walk(), _mx_base._mx_walk()):
            _mx_s._mx_copy_refs(_mx_b, _mx_base)
            for _mx_r in {SELF}._mx_roots:
                _mx_r._mx_copy_params(_mx_s)

            {SELF}._mx_assign_params(_mx_s, {args})
            _mx_s._mx_roots.extend({SELF}._mx_roots)
            _mx_s._mx_roots.append(_mx_root)

        return _mx_root

    def __call__({SELF}, {params}):
        _mx_key = {idx_args}
        _mx_cap = {SELF}._mx_cap
        if _mx_cap <= 0:
            # No cap: the ItemSpaces of the Space, shared by the threads
            _mx_root = {SELF}._mx_itemspaces.get(_mx_key)
            if _mx_root is None:
                _mx_root = {SELF}._mx_new_item({args})
                {SELF}._mx_itemspaces[_mx_key] = _mx_root
            return _mx_root

        # A cap: the ItemSpaces that the calling thread holds, by their
        # handles
        _mx_items = _mx_sys.thread_items({SELF}._mx_tls)
        _mx_handle = _mx_items.held.get(_mx_key)
        if _mx_handle is None:
    {order_check}
            if len(_mx_items.held) >= _mx_cap:
                # Reuse the object of the oldest one the thread created,
                # which is the first in its dict, unless it is in use
                _mx_old = next(iter(_mx_items.held))
                _mx_root = _mx_items.held[_mx_old]._mx_root
                if _mx_root._mx_in_use:
                    raise _mx_sys.item_in_use(
                        {SELF}._name, {old_args}, {new_args}, _mx_cap)
                del _mx_items.held[_mx_old]
                _mx_root.{CLEAR_METHOD}()
                _mx_root._mx_itemspaces.clear()
                {SELF}._mx_assign_params(_mx_root, {args}){tree_reuse}
            else:
                _mx_root = {SELF}._mx_new_item({args})
            _mx_handle = {HANDLE}(_mx_root, _mx_key)
            _mx_items.held[_mx_key] = _mx_handle
    {order_keep}
        return _mx_handle

    """)

    # The ordering check of a Space with one parameter, written out in its
    # __call__. The key is the argument itself. It has to lie beyond the
    # key of the ItemSpace that the thread created last, in the direction
    # in which the thread runs, which its second key sets. A key that is
    # neither above nor below that one does not lie beyond it.
    order_check_one = textwrap.dedent("""\
    # The ordering check: the key has to lie beyond the last one
    _mx_way = 0
    if {SELF}.{ORDER_ATTR} and _mx_items.held:
        _mx_last = next(reversed(_mx_items.held))
        try:
            _mx_way = (1 if _mx_key > _mx_last
                       else -1 if _mx_key < _mx_last else 0)
        except TypeError as _mx_error:
            raise _mx_sys.item_unordered(
                {SELF}._name, (_mx_key,), (_mx_last,), _mx_error) from None
        if _mx_way == 0 or _mx_way == -_mx_items.way:
            raise _mx_sys.item_discarded(
                {SELF}._name, (_mx_key,), (_mx_last,))""")

    order_keep_one = textwrap.dedent("""\
    if _mx_way:
        # The direction of the thread, for the check of its next key
        _mx_items.way = _mx_way""")

    # The ordering check of a Space with several parameters, which
    # _mx_sys.py has once for every such Space.
    order_check_many = textwrap.dedent("""\
    # The ordering check: the key has to lie beyond the last one
    _mx_order = {SELF}.{ORDER_ATTR}
    if _mx_order:
        _mx_way = _mx_sys.check_item_order(
            _mx_items, _mx_order, _mx_key, {SELF}._name)""")

    order_keep_many = textwrap.dedent("""\
    if _mx_order:
        # The directions of the thread, for the check of its next key
        _mx_items.way = _mx_way""")

    lock_assign = textwrap.dedent("""\
    # Lock shared by the locked Spaces
    {SELF}.{LOCK_ATTR} = {SELF}._model.{LOCK_ATTR}""").format(SELF=SELF_NAME, LOCK_ATTR=LOCK_ATTR)

    getitem_asis = textwrap.dedent("""\
    def __getitem__({SELF}, item):
        return {SELF}.__call__(item)
    """).format(SELF=SELF_NAME)

    getitem_unpack = textwrap.dedent("""\
    def __getitem__({SELF}, item):
        return {SELF}.__call__(*item)
    """).format(SELF=SELF_NAME)

    getitem_select = textwrap.dedent("""\
    def __getitem__({SELF}, item):
        if item.__class__ is tuple:
            return {SELF}.__call__(*item)
        else:
            return {SELF}.__call__(item)
    """).format(SELF=SELF_NAME)

    delitem_asis = textwrap.dedent("""\
    def __delitem__({SELF}, item):
        del {SELF}._mx_itemspaces[item]
    """).format(SELF=SELF_NAME)

    # With the cap code. Under a cap del does nothing, for any key and
    # without an error. The cap bounds the memory, so del has no use of its
    # own there, and a script that deletes each ItemSpace after use runs
    # unchanged. The ItemSpace stays with its thread until the cap discards
    # it in its turn, or _mx_clear_items() does.
    delitem_capped = textwrap.dedent("""\
    def __delitem__({SELF}, item):
        # Under a cap this does nothing, whatever the key. The ItemSpaces
        # of a thread go when the cap or _mx_clear_items() discards them
        if {SELF}._mx_cap <= 0:
            del {SELF}._mx_itemspaces[item]
    """).format(SELF=SELF_NAME)

    # Generated with the cap code, for the class of a parameterized Space.
    # It makes the Cells of one object calculate again: the caches are
    # emptied by the statements that __init__ assigns them with, so that
    # the two cannot drift apart. The arguments and the References of the
    # object stay.
    clear_method = textwrap.dedent("""\
    def {CLEAR_METHOD}({SELF}):
        {SELF}.{GEN_ATTR} += 1
    {cache_assigns}
    """)

    # The same for the class of a Space below such a Space, which is part
    # of each of its ItemSpaces. It is for one object too, and leaves the
    # Spaces below it to the calls of ``tree_reuse_step``. The object has
    # no generation of its own: it is reused with its ItemSpace.
    clear_method_below = textwrap.dedent("""\
    def {CLEAR_METHOD}({SELF}):
    {cache_assigns}
    """)

    # What the reuse of an ItemSpace does for one Space below it, which
    # {path} leads to from the object: the two steps of section 5.9 of
    # devnotes/007-ItemSpaceCapDesign.md. Leaving out either one gives
    # values of the ItemSpace that had the object before, with no error.
    tree_reuse_comment = textwrap.dedent("""\
    # The Spaces below the ItemSpace: each is cleared, and gets
    # the new arguments""")
    tree_reuse_step = textwrap.dedent("""\
    _mx_root.{path}.{CLEAR_METHOD}()
    {SELF}._mx_assign_params(_mx_root.{path}, {args})""")

    # Generated with the cap code after the clearing method. They take the
    # place of the members of _mx_sys.BaseSpace, which answer for a Space
    # without a cap to set. The per-thread store is made here, the first
    # time a cap is set, so that it exists before any thread uses the Space.
    #
    # _mx_clear_items() discards what the calling thread holds, and without
    # a cap it empties the dictionary of the Space as the one of BaseSpace
    # does. The objects of the thread are dropped, not kept for reuse, and
    # their generation is raised, so that their handles raise from then
    # on. Each refers to itself, so its memory is released when the garbage
    # collector finds it, not by this call. The ordering check starts
    # afresh. If one of the objects is in use, the call raises
    # ItemInUseError and discards nothing.
    #
    # _mx_set_item_order() checks the value and stores it, as
    # _mx_set_item_cap() does. {names} are the parameters of the Space.
    cap_methods = textwrap.dedent("""\
    @property
    def _mx_item_cap({SELF}):
        return {SELF}._mx_cap if {SELF}._mx_cap > 0 else None

    def _mx_set_item_cap({SELF}, cap):
        if cap is None:
            _mx_cap = 0
        elif isinstance(cap, int) and not isinstance(cap, bool) and cap >= 1:
            _mx_cap = cap
        else:
            raise ValueError(
                "the cap must be None or a positive integer, not %r" % (cap,))
        if _mx_cap > 0 and {SELF}._mx_tls is None:
            {SELF}._mx_tls = _mx_sys.threading.local()
        {SELF}._mx_cap = _mx_cap

    @property
    def _mx_item_order({SELF}):
        return tuple(
            {names}[_mx_p] for _mx_p in {SELF}.{ORDER_ATTR}) or False

    def _mx_set_item_order({SELF}, order):
        {SELF}.{ORDER_ATTR} = _mx_sys.item_order({names}, order)

    def _mx_clear_items({SELF}):
        if {SELF}._mx_tls is not None:
            # The Space has a cap, or had one: the ItemSpaces that the
            # calling thread holds
            _mx_items = _mx_sys.thread_items({SELF}._mx_tls)
            for _mx_key, _mx_handle in _mx_items.held.items():
                if _mx_handle._mx_root._mx_in_use:
                    raise _mx_sys.item_in_use({SELF}._name, {key_args})
            for _mx_handle in _mx_items.held.values():
                _mx_handle._mx_root.{GEN_ATTR} += 1
            _mx_items.held.clear()
            # The ordering check starts afresh
            _mx_items.way = 0
        if {SELF}._mx_cap <= 0:
            # No cap: the ItemSpaces of the Space, shared by the threads
            {SELF}._mx_itemspaces.clear()
    """)

    # Generated with the cap code, after the class of a parameterized
    # Space: the class of the handles that the Space returns under a cap.
    # A handle is for one ItemSpace of one thread, as long as the object
    # has the generation it had when the handle was made. From then on the
    # object may be that of another key, and the handle raises
    # ItemDiscardedError whatever it is asked for.
    #
    # It has a method for each Cells of the Space, {methods}, which are
    # made from ``handle_method``, and a property for each child Space,
    # {children}, made from ``handle_child``: a child Space is read as a
    # handle too. So is what a Reference refers to in the same ItemSpace,
    # by the properties of {refs}, made from ``handle_ref``. Anything else
    # is read from the object: any other Reference, a parameter, or a
    # member of the Space class. The two names that would give away the
    # object itself are the handle's own: ``_space`` is the
    # handle, and ``_cells`` has its methods. A name that starts with two
    # underscores is one of Python's own and is not read from the object.
    # So a handle cannot be asked for an ItemSpace, and ``copy`` makes a
    # second handle from the fields of the first.
    #
    # The slots are declared whatever ``use_slots`` is. A handle then
    # refuses an assignment, which would otherwise stay on the handle and
    # hide the attribute of the object.
    handle_class = textwrap.dedent("""\


    # What {name}[...] returns under a cap. It stands for the ItemSpace of
    # its arguments, and raises ItemDiscardedError once that is discarded.
    class {HANDLE}:

        __slots__ = ('_mx_root', '{GEN_ATTR}', '_mx_key')

        def __init__({SELF}, root, key):
            {SELF}._mx_root = root
            {SELF}.{GEN_ATTR} = root.{GEN_ATTR}
            {SELF}._mx_key = key

        def _mx_stale({SELF}):
            return _mx_sys.item_stale("{name}", {key_args})

        def __getattr__({SELF}, name):
            if name.startswith('__'):
                raise AttributeError(name)      # one of Python's own names
            _mx_root = {SELF}._mx_root
            if _mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
                raise {SELF}._mx_stale()
            return getattr(_mx_root, name)

        @property
        def _space({SELF}):
            if {SELF}._mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
                raise {SELF}._mx_stale()
            return {SELF}

        @property
        def _cells({SELF}):
            if {SELF}._mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
                raise {SELF}._mx_stale()
            return {{_mx_name: getattr({SELF}, _mx_name)
                    for _mx_name in _v_cells_names_{name}}}
    {methods}{children}{refs}""")

    # Generated with the cap code, after the class of a Space below a
    # capped Space: the class of the handles of that Space. A child Space
    # is part of its ItemSpace, and its object is reused with it. So what
    # a handle gives for a child Space is a handle as well, which a handle
    # of this class is: for the child Space of one ItemSpace, as long as
    # the object of that ItemSpace has the generation it had.
    #
    # It is made from the handle it is read from, ``up``, and takes the
    # object of the ItemSpace and the generation from it. ``_mx_space`` is
    # the object of its own Space, whose Cells its methods call, and a call
    # marks the ItemSpace as in use, not the child Space: it is the
    # ItemSpace that a request may reuse. The rest is as in the handle of
    # an ItemSpace, and ``_parent`` is its own as well: it is the handle
    # above, where the object would give the object of the Space above.
    handle_class_below = textwrap.dedent("""\


    # What the handle of an ItemSpace gives for {name}, which is below
    # the ItemSpace: it raises ItemDiscardedError once that is discarded.
    class {HANDLE}:

        __slots__ = ('_mx_up', '_mx_space', '_mx_root', '{GEN_ATTR}')

        def __init__({SELF}, up, space):
            {SELF}._mx_up = up
            {SELF}._mx_space = space
            {SELF}._mx_root = up._mx_root
            {SELF}.{GEN_ATTR} = up.{GEN_ATTR}

        def _mx_stale({SELF}):
            return {SELF}._mx_up._mx_stale()

        def __getattr__({SELF}, name):
            if name.startswith('__'):
                raise AttributeError(name)      # one of Python's own names
            if {SELF}._mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
                raise {SELF}._mx_stale()
            return getattr({SELF}._mx_space, name)

        @property
        def _space({SELF}):
            if {SELF}._mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
                raise {SELF}._mx_stale()
            return {SELF}

        @property
        def _parent({SELF}):
            if {SELF}._mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
                raise {SELF}._mx_stale()
            return {SELF}._mx_up

        @property
        def _cells({SELF}):
            if {SELF}._mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
                raise {SELF}._mx_stale()
            return {{_mx_name: getattr({SELF}, _mx_name)
                    for _mx_name in _v_cells_names_{name}}}
    {methods}{children}{refs}""")

    # The method of a handle for one Cells. A call from outside the
    # ItemSpace comes through it, and marks the object as in use until it
    # returns. The Cells of the object call each other on the object
    # itself, as without a cap. A call that comes through the handle while
    # the object is in use leaves the mark as it found it. {target} is the
    # object whose Cells is called: that of the ItemSpace, or that of the
    # Space below it that the handle is for.
    handle_method = textwrap.dedent("""\

    def {name}({params}):
        _mx_root = {SELF}._mx_root
        if _mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
            raise {SELF}._mx_stale()
        _mx_in_use = _mx_root._mx_in_use
        _mx_root._mx_in_use = True
        try:
            return {target}.{name}({args})
        finally:
            _mx_root._mx_in_use = _mx_in_use
    """)

    # The property of a handle for one child Space of its Space: a new
    # handle of the class of that child Space, made from this one.
    # {target} is the object that has the child Space, as above, and
    # {module} the module of the classes of the child Spaces.
    handle_child = textwrap.dedent("""\

    @property
    def {name}({SELF}):
        if {SELF}._mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
            raise {SELF}._mx_stale()
        return {module}.{HANDLE}({SELF}, {target}.{name})
    """)

    # The property of a handle for one Reference of its Space that refers
    # to a Space or to a Cells of the same ItemSpace, such as a short name
    # for a child Space. Read from the object, it would be the object of
    # that Space, or a method of it, which the ItemSpace takes along when
    # it is reused. The handle gives the handle of that Space instead, or
    # the method of that handle for the Cells: {handle} is the path that
    # ``ref_value`` writes, from this handle, where {object} is that path
    # from the object, {target}.
    #
    # A Reference can be assigned before any run. So the property looks
    # at what the object has: {same} is ``is`` for a Space and ``==`` for
    # a Cells, whose method is made anew each time it is read. Anything
    # else that the Reference was given is returned as it is.
    handle_ref = textwrap.dedent("""\

    @property
    def {name}({SELF}):
        if {SELF}._mx_root.{GEN_ATTR} != {SELF}.{GEN_ATTR}:
            raise {SELF}._mx_stale()
        _mx_ref = {target}.{name}
        if _mx_ref {same} {object}:
            return {handle}
        return _mx_ref
    """)

    def __init__(self, parent: BaseParent, io_manager: DataManager,
                 use_slots: bool = True, locked_spaces=frozenset(),
                 use_item_cap: bool = False):
        super().__init__(parent, io_manager)
        self.use_slots = use_slots
        self.locked_spaces = locked_spaces
        self.use_item_cap = use_item_cap

    @cached_property
    def class_defs(self):
        defs = []
        for space in self.parent.spaces.values():
            defs.append(self._get_class_def(space))

        return '\n'.join(defs)

    def _get_class_def(self, space: BaseSpace):

        # Generate source.
        # To make sure to prefix refs with '_self.' that have builtin names,
        # Add dummy ref assignments to function definitions.
        # These assignments are removed by FormulaTransformer.
        lines = []
        for k in self.ref_names(space):
            lines.append(k + ' = None')

        for k, v in space.cells.items():
            src = v.formula.source
            if is_lambda_expr(src):
                src = lambda_to_func(src, k)
            lines.append(src)

        source = '\n'.join(lines)

        cells = set()   # Pass cells names for replacing subscription
        for d in [space.cells, space.refs]:
            for k, v in d.items():
                if isinstance(v, Cells):
                    cells.add(k)

        cacheless = set(k for k, v in space.cells.items() if v.is_cached == False)

        trans = FormulaTransformer(source, cells, cacheless)

        locked = space.fullname in self.locked_spaces

        # Names the generated class body binds. A __slots__ entry equal to
        # one of them makes the class definition raise ValueError. No slot
        # can take the name of a member inherited from _mx_sys, as every
        # one starts with an underscore and the only slots that do are the
        # generated ones: modelx refuses such a name for a Space, a Cells
        # and a parameter (fumitoh/modelx#302), and the exporter leaves out
        # such a Reference.
        class_names = {'__init__', '_mx_assign_refs', '_mx_copy_refs'}
        for name in trans.func_attrs:
            name = normalize(name)
            class_names.add(name)                   # the Cells method
            if name not in cacheless:
                class_names.add('_f_' + name)       # its underlying formula

        # __slots__ entries. Each name is collected next to the statement
        # that assigns the attribute, so that the two cannot drift apart.
        slot_names = list(self.template_attrs)
        slot_names.extend(self.space_names(space))      # space_assigns
        slot_names.append('_mx_spaces')                 # space_dict

        cache_vars = []
        cache_methods = []
        for func in trans.func_attrs.values():
            if func.name in cacheless:
                continue
            elif len(func.params) > 0:
                value_attr = "_v_" + func.name
                slot_names.append(value_attr)
                cache_vars.append(
                    SELF_NAME + "." + value_attr + " = {}")
                cache_methods.append((
                    self.cache_method_locked if locked
                    else self.cache_method).format(
                    SELF=SELF_NAME,
                    name=func.name,
                    params=func.param_str,
                    args=func.arg_str,
                    idx_args=func.key_str
                ))
            else:
                value_attr = "_v_" + func.name
                has_attr = "_has_" + func.name
                slot_names.append(value_attr)
                slot_names.append(has_attr)
                cache_vars.append(
                    SELF_NAME + "." + value_attr + " = None")
                cache_vars.append(
                    SELF_NAME + "." + has_attr + " = False")
                cache_methods.append((
                    self.cache_method_noparam_locked if locked
                    else self.cache_method_noparam).format(
                    SELF=SELF_NAME, name=func.name))
        cache_assigns = list(cache_vars)    # the statements alone
        if cache_vars:
            cache_vars.insert(0, "# Cache variables")
        if locked:
            # The lock is assigned above the caches; its slot is declared
            # right here so that the two cannot drift apart.
            cache_vars.insert(0, self.lock_assign)
            slot_names.append(LOCK_ATTR)

        slot_names.extend(self.ref_names(space))    # ref_assigns / ref_copies

        handle_class = ''
        # ItemSpace
        if space.formula:
            itemspace_dict = SELF_NAME + "._mx_itemspaces = {}"
            slot_names.append('_mx_itemspaces')
            attrs = get_space_formula_attrs(space)
            slot_names.extend(attrs.params)         # _mx_assign_params
            class_names.update([
                '_mx_copy_params', '_mx_assign_params',
                '__call__', '__getitem__', '__delitem__'])

            # How to pass args from __getitem__ to __call__
            if len(attrs.params) == len(attrs.required_params) == 1:
                getitem = self.getitem_asis
            elif len(attrs.required_params) > 1:
                getitem = self.getitem_unpack
            else:
                getitem = self.getitem_select

            # The cap code. A locked Space has none.
            capped = self.use_item_cap and not locked

            # The class of the handles, and the arguments of a key for the
            # message of an error. The key of a Space with one parameter is
            # the argument itself.
            handle = HANDLE_CLS_PREFIX + space.name
            key_args = '(%s,)' if len(attrs.params) == 1 else '%s'

            # The ordering check is written out for one parameter
            order = ('one' if len(attrs.params) == 1 else 'many')
            order_check, order_keep = (
                textwrap.indent(
                    getattr(self, part + order).format(
                        SELF=SELF_NAME, ORDER_ATTR=ORDER_ATTR), ' ' * 8)
                for part in ('order_check_', 'order_keep_'))

            itemspace_methods = (
                self.itemspace_methods_locked if locked
                else self.itemspace_methods_capped if capped
                else self.itemspace_methods).format(
                SELF=SELF_NAME,
                CLEAR_METHOD=CLEAR_METHOD,
                HANDLE=handle,
                tree_reuse=self.tree_reuse(space, attrs.arg_str),
                old_args=key_args % '_mx_old',
                new_args=key_args % '_mx_key',
                order_check=order_check,
                order_keep=order_keep,
                args=attrs.arg_str,
                params=attrs.param_str,
                idx_args=attrs.key_str,
                param_copies=textwrap.indent(
                    self.param_assigns(attrs.params, copy=True), ' ' * 4),
                param_assigns=textwrap.indent(
                    self.param_assigns(attrs.params), ' ' * 4)
            )
            delitem = self.delitem_capped if capped else self.delitem_asis

            if capped:
                # every parameter is ordered when the object is made
                every = repr(tuple(range(len(attrs.params))))
                for name, value in CAP_ATTRS + ((ORDER_ATTR, every),):
                    itemspace_dict += (
                        "\n" + SELF_NAME + "." + name + " = " + value)
                    slot_names.append(name)
                class_names.update([
                    '_mx_new_item', CLEAR_METHOD,
                    '_mx_item_cap', '_mx_set_item_cap', '_mx_clear_items',
                    '_mx_item_order', '_mx_set_item_order'])
                delitem += "\n" + self.clear_method.format(
                    SELF=SELF_NAME, GEN_ATTR=GEN_ATTR,
                    CLEAR_METHOD=CLEAR_METHOD,
                    cache_assigns=textwrap.indent(
                        "\n".join(cache_assigns), ' ' * 4)
                ).rstrip() + "\n"
                delitem += "\n" + self.cap_methods.format(
                    SELF=SELF_NAME, GEN_ATTR=GEN_ATTR,
                    ORDER_ATTR=ORDER_ATTR,
                    key_args=key_args % '_mx_key',
                    names=repr(tuple(attrs.params)))

                # A method of the handle for each Cells, cached or not,
                # and a property for each child Space
                handle_class = self.handle_class.format(
                    SELF=SELF_NAME, GEN_ATTR=GEN_ATTR,
                    HANDLE=handle,
                    name=space.name,
                    key_args=key_args % (SELF_NAME + '._mx_key'),
                    methods=self.handle_methods(trans, '_mx_root'),
                    children=self.handle_children(
                        space, SELF_NAME + '._mx_root'),
                    refs=self.handle_refs(
                        space, space, SELF_NAME + '._mx_root'))
        else:
            itemspace_dict = ''
            itemspace_methods = ''
            getitem = ''
            delitem = ''
            if self.capped_root(space) is not None:
                # A Space of the ItemSpaces of a capped Space. The reuse of
                # an ItemSpace clears it. A locked one is cleared like the
                # others: under a cap the object is its thread's own.
                class_names.add(CLEAR_METHOD)
                delitem = self.clear_method_below.format(
                    SELF=SELF_NAME, CLEAR_METHOD=CLEAR_METHOD,
                    cache_assigns=textwrap.indent(
                        "\n".join(cache_assigns) or 'pass', ' ' * 4)
                ).rstrip() + "\n"
                # and what a handle gives for it is a handle of this class
                target = SELF_NAME + '._mx_space'
                handle_class = self.handle_class_below.format(
                    SELF=SELF_NAME, GEN_ATTR=GEN_ATTR,
                    HANDLE=HANDLE_CLS_PREFIX + space.name,
                    name=space.name,
                    methods=self.handle_methods(trans, target),
                    children=self.handle_children(space, target),
                    refs=self.handle_refs(
                        space, self.capped_root(space), target))

        # _mx_copy_params on the enclosing ItemSpace roots assigns their
        # parameters here as well. See inherited_param_names.
        slot_names.extend(self.inherited_param_names(space))

        return self.class_template.format(
            SELF=SELF_NAME,
            name=space.name,
            slots_decl=self.slots_decl(space, slot_names, class_names),
            cells_name_list=textwrap.indent(self.cells_name_list(space), ' ' * 4),
            space_param_list=textwrap.indent(self.space_param_list(space), ' ' * 4),
            space_assigns=textwrap.indent(self.space_assigns(space), ' ' * 8),
            space_dict=textwrap.indent(self.space_dict(space), ' ' * 8),
            itemspace_dict=textwrap.indent(itemspace_dict, ' ' * 8),
            cache_vars=textwrap.indent("\n".join(cache_vars), ' ' * 8),
            ref_copies=textwrap.indent(
                self.ref_copies(space), ' ' * 8),
            ref_assigns=textwrap.indent(self.ref_assigns(space), ' ' * 8),
            methods=textwrap.indent(trans.transformed.code, ' ' * 4),
            cache_methods=textwrap.indent(''.join(cache_methods), ' ' * 4),
            itemspace_methods=textwrap.indent(itemspace_methods, ' ' * 4),
            getitem=textwrap.indent(getitem, ' ' * 4),
            delitem=textwrap.indent(delitem, ' ' * 4),
            handle_class=handle_class
        )

    def space_assigns(self, parent):
        result = []
        for k in self.space_names(parent):
            pkg = SPACE_PKG_PREFIX + parent.name + '.'
            result.append(
                SELF_NAME + '.' + k + " = " + pkg + SPACE_MODULE + "."
                + SPACE_CLS_PREFIX + k + "(" + SELF_NAME + ")")
        if result:
            result.insert(0, "# Space assignments")

        return "\n".join(result)

    def handle_methods(self, trans, target):
        """The methods of a class of handles, one for each Cells.

        ``trans`` has the Cells of the Space, cached or not, and
        ``target`` is the expression of the object whose Cells a method
        calls. Indented for the class.
        """
        return textwrap.indent(''.join(
            self.handle_method.format(
                SELF=SELF_NAME, GEN_ATTR=GEN_ATTR,
                name=func.name,
                params=', '.join(filter(None, [SELF_NAME, func.param_str])),
                args=func.arg_str,
                target=target)
            for func in trans.func_attrs.values()), ' ' * 4)

    def handle_children(self, space: BaseSpace, target):
        """The properties of a class of handles, one for each child Space.

        ``space`` is the Space that the class is for, and ``target`` the
        expression of its object. The class of the handles of a child
        Space is beside the class of that Space, in the module that
        :meth:`space_assigns` takes the class from. Indented for the
        class, and empty for a Space without child Spaces.
        """
        module = SPACE_PKG_PREFIX + space.name + '.' + SPACE_MODULE
        return textwrap.indent(''.join(
            self.handle_child.format(
                SELF=SELF_NAME, GEN_ATTR=GEN_ATTR,
                name=name,
                module=module,
                HANDLE=HANDLE_CLS_PREFIX + name,
                target=target)
            for name in self.space_names(space)), ' ' * 4)

    def handle_refs(self, space: BaseSpace, root: BaseSpace, target):
        """The properties of a class of handles for the References that
        refer into the same ItemSpace.

        ``space`` is the Space that the class is for, ``root`` the capped
        Space whose ItemSpaces it is a part of, which is ``space`` itself
        for the handle of an ItemSpace, and ``target`` the expression of
        the object of ``space``. A Reference gets a property when
        :meth:`ref_copies` makes it refer into each new ItemSpace: it is
        not absolute, and it refers to ``root``, to a Space below it, or
        to a Cells of one of them. Indented for the class, and empty for
        a Space without such a Reference.
        """
        result = []
        for name in self.ref_names(space):
            value = space.refs[name]
            if not (isinstance(value, (Cells, BaseSpace))
                    and value._is_valid()):
                continue
            proxy = space._get_object(name, as_proxy=True)
            if proxy.refmode not in ('auto', 'relative'):
                continue        # ref_copies() leaves it as it is
            if value._idtuple[:len(root._idtuple)] != root._idtuple:
                continue        # it refers to something outside the ItemSpace

            # The path that ref_value() writes, without its _self: up to
            # a Space above, then down
            path = self.ref_value(space, value)[len(SELF_NAME):]
            result.append(self.handle_ref.format(
                SELF=SELF_NAME, GEN_ATTR=GEN_ATTR,
                name=name,
                target=target,
                same='==' if isinstance(value, Cells) else 'is',
                object=target + path,
                handle=SELF_NAME + path))

        return textwrap.indent(''.join(result), ' ' * 4)

    def capped_root(self, space: BaseSpace):
        """The capped Space whose ItemSpaces ``space`` is a part of.

        The parameterized Space above ``space`` that gets the cap code,
        or :obj:`None`. Such a Space is not locked, so every Space below a
        locked parameterized Space is left out, as that Space is.
        :func:`check_item_cap_spaces` has refused a parameterized Space
        below another, so there is at most one above ``space``.
        """
        if not self.use_item_cap:
            return None
        parent = space.parent
        while isinstance(parent, BaseSpace):
            if parent.formula:
                return (None if parent.fullname in self.locked_spaces
                        else parent)
            parent = parent.parent
        return None

    def tree_reuse(self, space: BaseSpace, args):
        """The statements that reuse the Spaces below an ItemSpace.

        ``space`` is a parameterized Space and ``args`` are its arguments
        as ``__call__`` passes them on. Returns the two statements of
        ``tree_reuse_step`` for each Space of the static tree below
        ``space``, a parent before its children, indented as the branch
        of ``__call__`` that reuses an object is in its template, and with
        a newline in front. Returns an empty string when ``space`` has no
        child Space, so that its class is generated as before. Only the
        template of a capped Space has a place for the result.
        """
        paths = []
        que = collections.deque(
            (name, space.spaces[name]) for name in self.space_names(space))
        while que:
            path, below = que.popleft()
            paths.append(path)
            que.extend((path + '.' + name, below.spaces[name])
                       for name in self.space_names(below))
        if not paths:
            return ''

        steps = [self.tree_reuse_comment] + [
            self.tree_reuse_step.format(
                SELF=SELF_NAME, CLEAR_METHOD=CLEAR_METHOD,
                path=path, args=args)
            for path in paths]
        return "\n" + textwrap.indent("\n".join(steps), ' ' * 12)

    def inherited_param_names(self, space: BaseSpace):
        """Parameter names of the parameterized Spaces enclosing ``space``.

        ``__call__`` assigns a Space's own parameters on every Space in its
        subtree through ``_mx_assign_params``, and copies the parameters of
        every enclosing ItemSpace root onto them through ``_mx_copy_params``.
        A Space class therefore needs slots for the parameters of every
        parameterized ancestor Space, not only for its own.
        """
        result = []
        parent = space.parent
        while isinstance(parent, BaseSpace):
            if parent.formula:
                result[:0] = get_space_formula_attrs(parent).params
            parent = parent.parent

        return result

    def slots_decl(self, space: BaseSpace, names, class_names):
        """Render the ``__slots__`` declaration of ``space``'s class.

        ``names`` are the attributes assigned on instances of the class, in
        the order they are assigned, possibly with duplicates and not
        necessarily normalised. ``class_names`` are the names the class body
        binds, which a slot must not repeat. Returns an empty string when ``use_slots`` is false,
        in which case the generated class declares no ``__slots__``, as the
        one that modelx v0.32.0 generates.
        """
        if not self.use_slots:
            return ''

        slots = []
        for name in names:
            name = normalize(name)
            if name in class_names:
                raise ValueError(
                    "%s cannot be exported with use_slots=True: the name %r "
                    "is assigned as an attribute of the Space, but the "
                    "exported class also defines it, as a Cells of the same "
                    "name. __slots__ cannot declare a name that the class "
                    "already binds. Rename one of the two, or pass "
                    "use_slots=False to export without __slots__."
                    % (space.fullname, name))
            if name not in slots:
                slots.append(name)

        return self.slots_template.format(
            names=textwrap.fill(
                ' '.join("'" + n + "'," for n in slots),
                width=79,
                initial_indent=' ' * 8,
                subsequent_indent=' ' * 8,
                break_long_words=False,
                break_on_hyphens=False))

    def param_assigns(self, params, copy=False):
        params = list(params)
        result = []
        for k in params:
            if copy:
                result.append('other.' + k + ' = ' + SELF_NAME + '.' + k)
            else:
                result.append('_mx_space.' + k + ' = ' + k)

        if result:
            result.insert(0, "# Parameter assignment")
        else:
            result.append('pass')

        return "\n".join(result)

    def cells_name_list(self, space):
        str_elm = []
        if space.cells:
            str_elm.append("\n")
        for name in space.cells:
            str_elm.append("'" + name + "'")
            str_elm.append(",\n")
        return ''.join(str_elm)

    def space_param_list(self, space):
        str_elm = []
        if space.parameters:
            str_elm.append("\n")
            for name in space.parameters:
                str_elm.append("'" + name + "'")
                str_elm.append(",\n")
            return ''.join(str_elm)
        else:
            return ''


class MacroTranslator:
    """Translator for macros to _mx_macros.py"""
    
    module_template = textwrap.dedent("""\
    from .{MODEL_MODULE} import ({MODEL_VAR}, {model_name})
    
    {macro_defs}
    """)
    
    def __init__(self, model: Model):
        self.model = model
    
    @cached_property
    def code(self):
        return self.module_template.format(
            MODEL_MODULE=MODEL_MODULE,
            MODEL_VAR=MODEL_VAR,
            model_name=self.model.name,
            macro_defs=self.macro_defs
        )
    
    @cached_property
    def macro_defs(self):
        """Generate function definitions for all macros"""
        result = []
        for name, macro in self.model.macros.items():
            # Get the source code of the macro's formula
            formula = macro.formula
            if formula and formula.source:
                result.append(formula.source)
            else:
                # If no source, create a stub with original signature
                try:
                    sig = inspect.signature(formula.func if formula else lambda: None)
                    result.append(f"def {name}{sig}:\n    pass")
                except (ValueError, TypeError):
                    # Fallback if signature inspection fails
                    # Note: This creates a parameter-less stub, which may not match
                    # the original function signature. This is a known limitation
                    # when source code is unavailable (e.g., in REPL contexts).
                    result.append(f"def {name}():\n    pass")
        
        return "\n\n".join(result)

