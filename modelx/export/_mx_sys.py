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

    ``held`` maps the key of each to the ItemSpace. They are also kept in
    the order they were created, oldest first, as a list that is linked
    through the ItemSpaces themselves by ``_mx_older`` and ``_mx_newer``.
    """

    __slots__ = ('held', 'first', 'last')

    def __init__(self):
        self.held = {}
        self.first = None       # the oldest created among those held
        self.last = None        # the newest

    def link_last(self, item):
        """Put ``item`` into the order as the newest"""
        item._mx_older = self.last
        item._mx_newer = None
        if self.last is None:
            self.first = item
        else:
            self.last._mx_newer = item
        self.last = item

    def unlink(self, item):
        """Take ``item`` out of the order, from any place in it"""
        older, newer = item._mx_older, item._mx_newer
        if older is None:
            self.first = newer
        else:
            older._mx_newer = newer
        if newer is None:
            self.last = older
        else:
            newer._mx_older = older
        item._mx_older = item._mx_newer = None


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
            "locked, or the model was exported without the cap code")

    @property
    def _mx_item_order(self):
        """The parameters that the ordering check covers: False, none"""
        return False

    def _mx_set_item_order(self, order):
        """Set the ordering check, which this Space does not have"""
        raise RuntimeError(
            "this Space has no ordering check to set: it has no parameters, "
            "it is locked, or the model was exported without the cap code")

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

