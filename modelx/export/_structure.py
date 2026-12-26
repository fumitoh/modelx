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

"""Layout and reference rules shared by Fast and standalone export."""
import collections
import builtins
import inspect
import sys
import types
import unicodedata
import warnings

from modelx.core.base import Interface
from modelx.core.cells import Cells
from modelx.core.model import Model
from modelx.core.space import BaseSpace, DynamicSpace
from modelx.core.util import abs_to_rel_tuple


def formula_builtin_names():
    return {name for name in vars(builtins)
            if not (name.startswith("__") and name.endswith("__"))}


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


def normalize(name):
    """Return ``name`` as the compiler stores it.

    Python normalises every identifier in a source file to NFKC, but a
    ``__slots__`` entry is a string and is not normalised. A Reference named
    with a fullwidth letter, which :meth:`str.isidentifier` accepts and modelx
    keeps verbatim, is therefore assigned under its normalised name and has to
    be declared under that name too.
    """
    return unicodedata.normalize('NFKC', name)


def public_names(mapping):
    return [name for name in mapping if not name.startswith("_")]


def key_expression(names):
    """Export stores a scalar for one parameter and a tuple otherwise."""
    return names[0] if len(names) == 1 else '(' + ', '.join(names) + ')'


def item_unpack(total, required):
    if total == required == 1:
        return "never"
    return "always" if required > 1 else "tuple"


def macro_definitions(model):
    definitions = []
    for name, macro in model.macros.items():
        formula = macro.formula
        if formula and formula.source:
            definitions.append(formula.source)
        else:
            try:
                signature = inspect.signature(formula.func if formula else lambda: None)
            except (TypeError, ValueError):
                signature = "()"
            definitions.append(f"def {name}{signature}:\n    pass")
    return "\n\n".join(definitions)


def describe_reference(parent, value):
    if isinstance(value, Interface):
        if value._is_valid():
            relative = abs_to_rel_tuple(value._idtuple, parent._idtuple)
            return "path", ("_parent",) * (len(relative[0]) - 1) + relative[1:]
        return "literal", None
    if type(value) in (bool, int, float, str, type(None)):
        return "literal", value
    if isinstance(value, types.ModuleType) and value in sys.modules.values():
        return "module", value.__name__
    return "input", value


def relative_copy(parent, name, value):
    if not isinstance(value, (Cells, BaseSpace)):
        return False
    proxy = parent._get_object(name, as_proxy=True)
    if proxy.refmode in ("auto", "relative"):
        return True
    if proxy.refmode == "absolute" or (proxy.refmode is None and isinstance(proxy.parent, Model)):
        return False
    raise RuntimeError("unexpected reference mode")


def slot_names(space, names, class_names):
    """Normalize and validate instance attributes before creating a class."""
    slots = {}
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
        slots[name] = None
    return tuple(slots)


def validate_parameters(owner):
    """Every parameter of a cached Cell or Space must enter its positional key."""
    for param in owner.formula.signature.parameters.values():
        if param.kind != inspect.Parameter.POSITIONAL_OR_KEYWORD:
            raise ValueError(
                f"{owner.fullname} cannot be exported with {param.kind.name.lower().replace('_', '-')} "
                f"parameter {param.name!r}. Cached Cells and parameterized Spaces "
                "require positional-or-keyword parameters.")
