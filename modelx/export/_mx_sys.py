import sys
import collections
import pickle
import threading
from importlib import import_module
import pathlib
from typing import Dict
try:
    has_io = True
    from . import _mx_io
except ImportError:
    has_io = False


# The two errors of a cap on the ItemSpaces of a Space. A model that was
# exported without the cap code never raises them. They are defined in
# every export, so that a script can name them whichever way its model was
# exported: ``from <package>._mx_sys import ItemDiscardedError``.

class ItemDiscardedError(LookupError):
    """An ItemSpace that was discarded is asked for again, or is used"""


class ItemInUseError(RuntimeError):
    """An ItemSpace that is being calculated would have to be discarded"""


# What the cap code keeps for each thread. Only a model that was exported
# with the cap code uses it, and only for a Space that has a cap.

class ThreadItems:
    """The ItemSpaces that one thread holds for one Space with a cap

    ``held`` maps the key of each to its handle, which is what the Space
    returns for the key and which has the object of the ItemSpace. A dict
    keeps its keys in the order they were put in, and a key is put in when
    its ItemSpace is created or reused and never again while it is held.
    So the keys are in the order of creation. The first is the oldest,
    which the cap discards next. The last is the newest, which is always
    held, and with which the ordering check compares a key that is not.

    ``way`` is for the ordering check. It is the direction in which the
    keys run: 1 upwards, -1 downwards, and 0 until the second key shows
    it. For a Space with several parameters it is a list, with a direction
    for each ordered parameter.
    """

    __slots__ = ('held', 'way')

    def __init__(self):
        self.held = {}
        self.way = 0


def thread_items(store):
    """The ThreadItems of the calling thread in ``store``

    ``store`` is the ``threading.local`` of a Space with a cap. Each
    thread gets its own ThreadItems, made at its first use of the Space.
    """
    try:
        return store.items
    except AttributeError:
        items = store.items = ThreadItems()
        return items


# The ordering check of a Space with a cap. A thread asks for the
# ItemSpaces of such a Space in one direction, and a key that it does not
# hold has to lie beyond the key of the ItemSpace it created last.
# Otherwise the ItemSpace was discarded, or was skipped, and the request
# raises ItemDiscardedError where it would calculate the ItemSpace again.
#
# The class of a Space with one parameter has the check in its __call__.
# The functions below are the check for several parameters, and what the
# two forms share. None of them reads a field of a Space: a class
# compiled by modelx-cython keeps its fields to itself.

def item_order(names, order):
    """The positions in ``names`` of the parameters that ``order`` names

    ``names`` are the parameters of a Space, and ``order`` is what its
    ``_mx_set_item_order()`` is given: True for every parameter in the
    declared order, False for no check, or the names of the ordered
    parameters, most significant first. The result is what the Space
    keeps: a tuple of positions, which is empty for no check.
    """
    if order is True:
        return tuple(range(len(names)))
    if order is False:
        return ()
    try:
        if isinstance(order, str):      # a name alone, not a tuple of names
            raise TypeError
        positions = tuple(names.index(name) for name in order)
    except (TypeError, ValueError):
        positions = ()
    if not positions or len(set(positions)) != len(positions):
        raise ValueError(
            "the order must be True, False or a tuple of parameters out of "
            "%r, not %r" % (names, order))
    return positions


def _item_args(args):
    return ', '.join(map(repr, args))


def item_discarded(name, args, last):
    """The error for the ItemSpace of ``args`` that the check refuses

    ``name`` is the name of the Space, and ``args`` and ``last`` are the
    arguments of the ItemSpace asked for and of the one that the thread
    created last. The check cannot tell an ItemSpace that was discarded
    from one that the thread has skipped, and the message says so.
    """
    return ItemDiscardedError(
        "%s[%s] is discarded or was skipped: this thread has moved on "
        "to [%s]" % (name, _item_args(args), _item_args(last)))


def item_unordered(name, args, last, error):
    """The error for arguments that the check cannot compare

    ``error`` is the TypeError that the comparison raised.
    """
    return TypeError(
        "%s[%s] cannot be compared with [%s], which this thread has moved "
        "on to: %s. A parameter whose arguments cannot be compared has to "
        "be left out of the order, with _mx_set_item_order()" % (
            name, _item_args(args), _item_args(last), error))


def check_item_order(items, order, key, name):
    """The ordering check of a Space with several parameters

    ``key`` is not held by the thread of ``items``. It is compared with
    the last key in ``items.held``, that of the ItemSpace that the thread
    created last. ``order`` has the positions of the ordered
    parameters, which run like nested loops, the first one outermost.
    Each runs one way, which its first step sets, and starts again when a
    parameter outside it moves. Where some parameter is not ordered, keys
    that agree on every ordered parameter may come in any order and more
    than once: one that was discarded is calculated again.

    Raises ItemDiscardedError for a key out of order. Otherwise returns
    the directions of the ordered parameters, which ``items.way`` is to
    keep once the ItemSpace is held.
    """
    if not items.held:
        return [0] * len(order)
    last = next(reversed(items.held))
    way = items.way
    if way.__class__ is not list or len(way) != len(order):
        way = [0] * len(order)      # the setting was changed in the run
    try:
        for j, p in enumerate(order):
            if key[p] == last[p]:
                continue
            # the first ordered parameter that differs decides
            d = 1 if key[p] > last[p] else -1 if key[p] < last[p] else 0
            if d == 0 or way[j] == -d:
                raise item_discarded(name, key, last)
            # the parameters inside it start again
            return way[:j] + [d] + [0] * (len(order) - j - 1)
    except TypeError as error:
        raise item_unordered(name, key, last, error) from None
    # every ordered parameter has the argument it had
    if len(order) == len(key):
        raise item_discarded(name, key, last)
    return way


# The handle of a Space with a cap: what the Space returns for an
# ItemSpace, in place of the object, which the next key may be given. Its
# class is generated beside the class of the Space. The two functions
# below make its errors, and that of a request that would discard an
# ItemSpace while it is being calculated.

def item_stale(name, args):
    """The error for a handle whose ItemSpace was discarded

    ``name`` is the name of the Space and ``args`` are the arguments that
    the handle was made for. The script got it from ``Space[args]`` and
    kept it, and the cap or ``_mx_clear_items()`` has discarded the
    ItemSpace since.
    """
    return ItemDiscardedError(
        "%s[%s] is discarded: it was obtained before the cap or "
        "_mx_clear_items() discarded it, and can no longer be used" % (
            name, _item_args(args)))


def item_in_use(name, args, new=None, cap=0):
    """The error for the ItemSpace of ``args``, which is being calculated

    The cap, ``cap``, would discard it to make room for the ItemSpace of
    ``new``. Without ``new`` it is ``_mx_clear_items()`` that would
    discard it.
    """
    if new is None:
        return ItemInUseError(
            "%s[%s] would be discarded by _mx_clear_items() while it is "
            "being calculated" % (name, _item_args(args)))
    return ItemInUseError(
        "%s[%s] would be discarded to make room for %s[%s] while it is "
        "being calculated: the cap is %d" % (
            name, _item_args(args), name, _item_args(new), cap))


class BaseMxObject:

    __slots__ = ()


class BaseParent(BaseMxObject):

    # Annotations only: they create no class attributes and so never
    # conflict with the __slots__ of a subclass.
    __slots__ = ()

    _mx_spaces: Dict[str, 'BaseSpace']
    _parent: 'BaseParent'
    _model: 'BaseModel'
    _name: str

    def _mx_walk(self, skip_self: bool = False):
        """Generator yielding spaces in breadth-first order"""
        if skip_self:
            que = collections.deque(self._mx_spaces.values())
        else:
            que = collections.deque([self])
        while que:
            parent = que.popleft()
            yield parent
            for child in parent._mx_spaces.values():
                que.append(child)

    def _mx_assign_refs(self, io_data, pickle_data):
        raise NotImplementedError


class BaseModel(BaseParent):

    path = pathlib.Path(__file__).parent

    def _mx_load_io(self):

        ios = {}
        io_data = {}
        if has_io:
            for k, v in _mx_io.ios.items():
                cls = io_types[v['type']]
                load_from = self.path / k
                ios[k] = cls(k, load_from, v)

            for k, v in _mx_io.iospecs.items():
                cls = iospec_types[v['type']]
                io_data[k] = cls(ios[v['io']], v['kwargs']).load_value()

        p = self.path / '_mx_pickled'
        if p.exists():
            with open(p, mode='rb') as f:
                pickle_data = pickle.load(f)
        else:
            pickle_data = {}

        for m_or_s in self._mx_walk():
            m_or_s._mx_assign_refs(io_data, pickle_data)


class BaseSpace(BaseParent):

    # Subclasses generated with use_slots=False declare no __slots__ of
    # their own and so still get a __dict__, exactly as before.
    __slots__ = ()

    # Instance variables
    _mx_is_cells_set: bool
    _mx_cells: dict

    @property
    def _cells(self):
        if not self._mx_is_cells_set:
            for name in getattr(sys.modules[self.__class__.__module__],
                                "_v_cells_names_" + self._name):
                self._mx_cells[name] = getattr(self, name)
            self._mx_is_cells_set = True

        return self._mx_cells


    def _mx_is_in(self, parent: BaseParent):
        p = self
        while True:
            if p is parent:
                return True
            elif p is None:
                return False
            else:
                p = p._parent


    def _mx_get_object(self, keys):
        obj = self
        for name in keys:
            if name[0] == ".":
                for _ in name[1:]:
                    obj = obj._parent
            else:
                obj = getattr(obj, name)

        return obj

    # What every Space answers about a cap on its ItemSpaces. The class of
    # a parameterized Space that is exported with the cap code defines
    # these members itself, and they take the place of the ones below.

    @property
    def _mx_item_cap(self):
        """The cap on the ItemSpaces of this Space: None, it has none"""
        return None

    def _mx_set_item_cap(self, cap):
        """Set the cap, which this Space does not have"""
        raise RuntimeError(
            "this Space has no cap to set: it has no parameters, it is "
            "locked, or the model was exported without use_item_cap=True")

    @property
    def _mx_item_order(self):
        """The parameters that the ordering check covers: False, none"""
        return False

    def _mx_set_item_order(self, order):
        """Set the ordering check, which this Space does not have"""
        raise RuntimeError(
            "this Space has no ordering check to set: it has no parameters, "
            "it is locked, or the model was exported without "
            "use_item_cap=True")

    def _mx_clear_items(self):
        """Delete every ItemSpace of this Space

        An ItemSpace that is asked for again is created and calculated
        again. One that a script kept keeps its values. Nothing happens
        on a Space without parameters.
        """
        try:
            itemspaces = self._mx_itemspaces
        except AttributeError:
            return                  # a Space without parameters has none
        # In a model compiled by modelx-cython the field is on every Space,
        # and holds None where the Space has no parameters.
        if itemspaces is not None:
            itemspaces.clear()


def is_space_in(obj, parent):
    """Return True if ``obj`` is a BaseSpace inside ``parent``."""
    return isinstance(obj, BaseSpace) and obj._mx_is_in(parent)


def is_cells_in(obj, parent):
    """Return True if ``obj`` is a bound Cells method of a BaseSpace inside ``parent``."""
    owner = getattr(obj, '__self__', None)
    return isinstance(owner, BaseSpace) and owner._mx_is_in(parent)


class MiniBaseSharedIO:

    def __init__(self, path, load_from, kwargs):
        self.path = path
        self.load_from = load_from
        self.kwargs = kwargs

    def __getattr__(self, item):
        return self.kwargs[item]

    def load_io(self, root):
        raise NotImplementedError


class MiniBaseIOSpec:

    def __init__(self, io, kwargs):
        self._io = io
        self.kwargs = kwargs

    def load_value(self):
        raise NotImplementedError


class MiniPandasIO(MiniBaseSharedIO):

    def load_io(self, root):
        pass


class MiniPandasData(MiniBaseIOSpec):

    def load_value(self):
        self._on_unserialize(self.kwargs)
        return self._value

    def _on_unserialize(self, state):
        if self._io.file_type is None:
            self._io.file_type = state["filetype"]
        self._read_args = state["read_args"]
        if "squeeze" in state:
            self._squeeze = state["squeeze"]
        elif "squeeze" in self._read_args:
            self._squeeze = self._read_args.pop("squeeze")
        else:
            self._squeeze = False
        self.name = state["name"]
        self._sheet = state["sheet"] if "sheet" in state else None
        self._read_pandas()

    def _read_pandas(self):
        import pandas as pd

        if self._io.file_type == "excel":
            self._value = pd.read_excel(
                self._io.load_from, **self._read_args)
        elif self._io.file_type == "csv":
            self._value = pd.read_csv(
                self._io.load_from, **self._read_args)
        else:
            raise ValueError

        if self._squeeze:
            self._value = self._value.squeeze("columns")

        if isinstance(self._value, pd.Series):
            self._value.name = self.name

        if hasattr(self, "_is_hidden") and self._is_hidden:
            self._value._mx_dataclient = self


io_types = {
    'PandasIO': MiniPandasIO
}


iospec_types = {
    'PandasData': MiniPandasData
}

