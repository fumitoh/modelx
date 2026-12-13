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
import warnings
from inspect import signature
from collections import namedtuple
from collections.abc import (
    Mapping, Callable, Sequence, ItemsView, ValuesView
)
from itertools import combinations

from modelx.core.base import (
    Impl, Derivable, Interface, get_mixin_slots
)
from modelx.core.execution.trace import (
    OBJ, KEY, get_node, get_node_repr, tuplize_key, key_to_node
)
from modelx.core.formula import (
    Formula, NullFormula, NULL_FORMULA, replace_docstring
)
from modelx.core.util import is_valid_name, check_param_names
from modelx.core.errors import NoneReturnedError
from modelx.core.node import NodeFactory, NodeFactoryImpl
from modelx.core.binding.boundfunc import AlteredFunction


class CellsMaker:
    def __init__(self, *, space, name, is_cached):
        self.space = space  # SpaceImpl
        self.name = name
        self.is_cached = is_cached

    def __call__(self, func):
        return self.create_or_change_cells(func)

    def create_or_change_cells(self, func):

        self.name = func.__name__ if self.name is None else self.name
        if is_valid_name(self.name) and self.name in self.space.cells:
            cells = self.space.cells[self.name]
            if self.is_cached is None:
                self.space.spmgr.set_cells_formula(cells, func)
            else:
                self.space.spmgr.set_cells_property(
                    cells=cells,
                    flags=UserCellsImpl.PROP_FORMULA & UserCellsImpl.PROP_CACHE,
                    func=func,
                    enable_cache=self.is_cached)
            return cells.interface
        else:
            is_cached = True if self.is_cached is None else self.is_cached
            return self.space.spmgr.new_cells(
                self.space, name=self.name, formula=func, is_cached=is_cached).interface


ArgsValuePair = namedtuple("ArgsValuePair", ["args", "value"])


def _iter_stored(impl):
    """Yield ``(key, value)`` for each value that ``impl`` stores,
    where ``key`` is the full stored key, a tuple of all the arguments.

    Mapping's own values() and items() look each key that iter(cells)
    yields up again as ``cells[key]``, and Cells.__getitem__ reads a
    tuple as the whole argument tuple. For h(x) holding h((1, 2)), they
    raised TypeError; holding h((1,)) only, they ran the formula for
    h(1), stored it and raised RuntimeError (dictionary changed size
    during iteration); holding both, they gave h(1)'s value for the
    key (1,). For a(x, *args) they read every key as other arguments,
    ran the formula and raised RuntimeError. A stored key goes through
    neither tuplize_key nor binding, so it is read as it was stored,
    and faster: over 100,000 values of h(x), list(h.values()) took
    53 ms, against 95 ms through cells[key].
    """
    # An uncached Cells stores nothing: setting is_cached to False
    # clears every value, input values too, and __setitem__ refuses.
    # For an uncached Cells eval_node never takes its stored branch,
    # so get_value_from_key would run the formula.
    if not impl.is_cached:
        return
    # get_value_from_key goes through executor.eval_node, so a formula
    # that reads values() or items() through a Reference to a Cells
    # still records an edge from each node it reads, as cells[key] did,
    # and is cleared when one of them changes. Reading impl.data[key]
    # directly would record none, and the formula would keep a stale
    # value, as one that reads series does.
    # The loop runs over impl.data itself, not a copy, as iter(cells)
    # does, so a Cells changed between two steps behaves as a dict
    # does. Nothing runs between taking a key and reading it, so every
    # key read is stored and eval_node never runs the formula.
    get_value = impl.get_value_from_key
    for key in impl.data:
        yield key, get_value(key)


class CellsValuesView(ValuesView):
    """What :meth:`Cells.values` returns: the stored values.

    It reads only the values that the Cells stores and never runs the
    formula.
    """

    __slots__ = ()

    def __iter__(self):
        for _, value in _iter_stored(self._mapping._impl):
            yield value

    def __contains__(self, value):
        # ValuesView.__contains__ reads mapping[key] itself instead of
        # going through __iter__, so it had the same defect.
        for v in self:
            if v is value or v == value:
                return True
        return False


class CellsItemsView(ItemsView):
    """What :meth:`Cells.items` returns: the stored ``(key, value)``
    pairs, with the keys that ``iter(cells)`` yields.

    It reads only the values that the Cells stores and never runs the
    formula.
    """

    __slots__ = ()

    def __iter__(self):
        impl = self._mapping._impl
        # The same test as Cells.__iter__, so the keys are the ones that
        # iter(cells) yields, for every signature: the argument itself
        # for one parameter (for a Cells whose only parameter is *args,
        # the stored tuple of arguments), and the stored key otherwise.
        if len(impl.formula.parameters) == 1:
            for key, value in _iter_stored(impl):
                yield key[0], value
        else:
            yield from _iter_stored(impl)

    def __contains__(self, item):
        # ItemsView.__contains__ reads mapping[key] itself instead of
        # going through __iter__, so it had the same defect, and for a
        # key that was not stored it ran the formula: with h(1) not
        # stored, (1, 10) in r.items() in a formula, r referring to
        # h(x) = 10 * x, ran h(1), stored it, and returned True.
        key, value = item
        impl = self._mapping._impl
        if len(impl.formula.parameters) == 1:
            key = (key,)
        # eval_node's own test for a stored read, so the formula never
        # runs. As for ``key in cells``, no default is applied.
        if impl.is_cached and impl.has_node(key):
            v = impl.get_value_from_key(key)
            return v is value or v == value
        return False


class Cells(Interface, Mapping, Callable, NodeFactory):
    """Callable object with a formula that computes and caches values based on arguments.

    Cells represent formulas in modelx that can compute values for different
    argument combinations. They function like spreadsheet cells but with
    parameters, allowing you to define recursive formulas with automatic
    dependency tracking and caching.

    Key Characteristics:

    * **Callable**: Invoke like a function to compute values
    * **Cached**: Results are stored and reused (configurable via :attr:`is_cached`)
    * **Parameterized**: Accept arguments like regular Python functions
    * **Recursive**: Can reference themselves and other cells
    * **Dependency-tracked**: The modelx system tracks formula dependencies automatically
    * **Dictionary-like** (Not available within formulas): Access cached values via subscription (``cells[args]``) 

    Creation:
        Cells can be created in several ways:

        **Using decorator** (recommended)::

            >>> @mx.defcells
            ... def present_value(t):
            ...     if t == 0:
            ...         return 0
            ...     return cashflow(t) / (1 + disc_rate()) ** t + present_value(t-1)

        **Using new_cells method**::

            >>> def pv_formula(t):  # Can be any valid identifier, such as '_'
            ...     return cashflow(t) / (1 + disc_rate()) ** t
            >>> space.new_cells(name='pv', formula=pv_formula)


    Usage:
        Cells can be called like functions or accessed like dictionaries::

            >>> present_value(10)  # Call with argument
            95420.5

            >>> present_value[10]  # Access cached value
            95420.5

            >>> 10 in present_value  # Check if value exists
            True

    Caching Behavior:
        By default, computed values are cached. For unhashable arguments,
        set :attr:`is_cached` to :obj:`False`::

            >>> @mx.defcells
            ... def process_data(data: list):  # list is unhashable
            ...     return sum(data)

            >>> process_data.is_cached = False
            >>> process_data([1, 2, 3])
            6

    Input vs Calculated Values:
        Cells distinguish between input values (assigned directly) and
        calculated values (computed by formula)::

            >>> cells[5] = 100  # Input value
            >>> cells.is_input(5)
            True

            >>> cells(10)  # Calculated value
            250
            >>> cells.is_input(10)
            False

    See Also:
        :func:`~modelx.defcells`: Decorator to create cells
        :func:`~modelx.cached`: Decorator for cached cells (default)
        :func:`~modelx.uncached`: Decorator for uncached cells
        :meth:`~modelx.core.space.UserSpace.new_cells`: Create cells programmatically
        :class:`~modelx.core.space.UserSpace`: Container for cells

    .. versionchanged:: 0.1.0
        Separated :meth:`clear` (calculated values only) from 
        :meth:`clear_all` (all values including input)
    """

    __slots__ = ()

    def rename(self, name):
        """Rename the Cells

        Rename the Cells to ``name``.
        The values of this Cells are cleared.
        The derived Cells of this Cells, if any, are also cleared and renamed.
        If the Cells is a base Cells of a dynamic Cells,
        the root space of the dynamic Cells
        (i.e. the inner most :class:`~modelx.core.space.ItemSpace`
        containing the dynamic Cells) is deleted.

        Args:
            name(:obj:`str`): The new name for the Cells

        .. versionadded:: 0.16.0
        """
        if isinstance(self._impl, DynamicCellsImpl):
            raise ValueError("'%s' is dynamic" % self.name)
        self._impl.spmgr.rename_cells(self._impl, name)

    def copy(self, parent, name=None):
        """Make a copy of itself

        Make a copy of the Cells in the :class:`~modelx.core.space.UserSpace`
        passed as ``parent``. If ``name`` is given,
        the copied cells is renamed to the name.

        Args:
            parent(:class:`~modelx.core.space.UserSpace`): Parent
                of the copied cells
            name(:obj:`str`, optional): New name to replace the original name
        """
        return self._impl.spmgr.copy_cells(
            parent._impl, self._impl, name).interface

    def __contains__(self, key):
        return self._impl.has_node(tuplize_key(self, key))

    def __getitem__(self, key):
        return self._impl.get_value(tuplize_key(self, key))

    def __call__(self, *args, **kwargs):
        return self._impl.get_value(args, kwargs)

    def match(self, *args, **kwargs):
        """Returns the best matching args and their value.

        If the cells returns None for the given arguments,
        continue to get a value by passing arguments
        masking the given arguments with Nones.
        The search of non-None value starts from the given arguments
        to the all None arguments in the lexicographical order.
        The masked arguments that returns non-None value
        first is returned with the value.
        """
        return self._impl.find_match(args, kwargs)

    def __len__(self):
        return len(self._impl.data)

    def __setitem__(self, key, value):
        """Set value of a particular cell"""
        if self._impl.is_cached:
            self._impl.set_value(tuplize_key(self, key), value)
        else:
            raise ValueError("cannot set value because is_cached is False")

    def __iter__(self):
        def inner():  # For single parameter
            for key in self._impl.data.keys():
                yield key[0]

        if len(self._impl.formula.parameters) == 1:
            return inner()
        else:
            return iter(self._impl.data)

    def values(self):
        """Return a view of the stored values.

        The view reads only the values that the Cells stores:
        it never runs the formula and never adds a value.
        See :ref:`cells-value-operations`.

        .. versionchanged:: 0.34.0
            Each value is read by the key it is stored under.
            It used to be looked up again as ``cells[key]``,
            which reads a tuple as the tuple of all the arguments,
            and so read other arguments for a Cells with one parameter
            whose argument is a tuple,
            and for a Cells with ``*args`` after another parameter.
        """
        return CellsValuesView(self)

    def items(self):
        """Return a view of the stored ``(key, value)`` pairs.

        The keys are those that ``iter(cells)`` yields.
        The view reads only the values that the Cells stores:
        it never runs the formula and never adds a value.
        ``(key, value) in cells.items()`` is :obj:`False`
        when no value is stored for ``key``,
        and applies no default arguments.
        See :ref:`cells-value-operations`.

        .. versionchanged:: 0.34.0
            Each value is read by the key it is stored under.
            It used to be looked up again as ``cells[key]``,
            which reads a tuple as the tuple of all the arguments,
            and so read other arguments for a Cells with one parameter
            whose argument is a tuple,
            and for a Cells with ``*args`` after another parameter.
            ``(key, value) in cells.items()`` no longer runs the formula
            for a ``key`` that is not stored,
            and no longer applies default arguments.
        """
        return CellsItemsView(self)

    def __hash__(self):
        return hash(id(self))

    # ----------------------------------------------------------------------
    # Clear value

    def clear(self):
        """Clear all calculated values.

        .. versionchanged:: 0.1.0

        - :meth:`clear` now only clears calculated values, not input values.
          Use :meth:`clear_all` for clearing both input and calculated values.
        - For clearing a value for specific arguments, use :meth:`clear_at`.

        See Also:
            * :meth:`clear_all`: Clear both input and calculated values
            * :meth:`clear_at`: Clear value for specific arguments
        """
        return self._impl.clear_all_values(clear_input=False)

    def clear_all(self):
        """Clear all values.

        Clear all values, both input and calculated values stored in the cells.

        .. versionadded:: 0.1.0

        See Also:
            * :meth:`clear`: Clear only calculated values
            * :meth:`clear_at`: Clear value for specific arguments
        """
        return self._impl.clear_all_values(clear_input=True)

    def clear_at(self, *args, **kwargs):
        """Clear value for given arguments.

        Clear the value associated with the given arguments.

        .. versionadded:: 0.1.0

        See Also:
            * :meth:`clear`: Clear all calculated values
            * :meth:`clear_all`: Clear both input and calculated values
        """
        node = get_node(self._impl, args, kwargs)
        return self._impl.clear_value_at(node[KEY])

    # ----------------------------------------------------------------------
    # Coercion to single value: Deprecated

    def _depr_msg(self):
        if not self._impl.system.callstack.is_empty():
            calling = ' in ' + get_node_repr(self._impl.system.callstack.last())
        else:
            return  # Do not show warnings outside modelx

        msg = ("{cells} is coerced to its value{calling}."
               + " The auto-coercion is deprecated and will be removed."
               + " Call it explicitly with '()'.")

        warnings.warn(msg.format(
            cells=self._evalrepr,
            calling=calling
        ))

    def __bool__(self):
        """True if self != 0. Called for bool(self)."""
        self._depr_msg()
        return self._impl.single_value != 0

    def __add__(self, other):
        """self + other"""
        self._depr_msg()
        return self._impl.single_value + other

    def __radd__(self, other):
        """other + self"""
        self._depr_msg()
        return self.__add__(other)

    def __neg__(self):
        """-self"""
        self._depr_msg()
        return -self._impl.single_value

    def __pos__(self):
        """+self"""
        self._depr_msg()
        return +self._impl.single_value

    def __sub__(self, other):
        """self - other"""
        self._depr_msg()
        return self + -other

    def __rsub__(self, other):
        """other - self"""
        self._depr_msg()
        return -self + other

    def __mul__(self, other):
        """self * other"""
        self._depr_msg()
        return self._impl.single_value * other

    def __rmul__(self, other):
        """other * self"""
        self._depr_msg()
        return self.__mul__(other)

    def __truediv__(self, other):
        """self / other: Should promote to float when necessary."""
        self._depr_msg()
        return self._impl.single_value / other

    def __rtruediv__(self, other):
        """other / self"""
        self._depr_msg()
        return other / self._impl.single_value

    def __pow__(self, exponent):
        """self ** exponent
        should promote to float or complex when necessary.
        """
        self._depr_msg()
        return self._impl.single_value ** exponent

    def __rpow__(self, base):
        """base ** self"""
        self._depr_msg()
        return base ** self._impl.single_value

    def __abs__(self):
        """Returns the Real distance from 0. Called for abs(self)."""
        raise NotImplementedError

    # ----------------------------------------------------------------------
    # Comparison operations

    def __eq__(self, other):
        """self == other"""
        self._depr_msg()
        if self._impl.is_scalar():
            return self._impl.single_value == other
        elif isinstance(other, Cells):
            return self is other
        else:
            raise TypeError

    def __lt__(self, other):
        """self < other"""
        self._depr_msg()
        return self._impl.single_value < other

    def __le__(self, other):
        """self <= other"""
        self._depr_msg()
        return self.__eq__(other) or self.__lt__(other)

    def __gt__(self, other):
        """self > other"""
        self._depr_msg()
        return self._impl.single_value > other

    def __ge__(self, other):
        """self >= other"""
        self._depr_msg()
        return self.__eq__(other) or self.__gt__(other)

    # ----------------------------------------------------------------------
    # Conversion to Pandas objects

    def to_series(self, *args):
        """Convert the cells itself into a Pandas Series and return it."""
        return self._impl.to_series(args)

    @property
    def series(self):
        """Alias of :meth:`to_series`."""
        return self._impl.to_series(())

    def to_frame(self, *args):
        """Convert the cells itself into a Pandas DataFrame and return it.

        if no `args` are passed, the returned DataFrame contains as many
        values as the cells have.

        if A sequence of arguments to the cells is passed as `args`,
        the returned DataFrame contains values only for the specified `args`.

        Args:
            args: A sequence or iterable of arguments to the cells.

        Returns:
            a DataFrame with a column named after the cells,
            with indexes named after the parameters of the cells.
        """

        return self._impl.to_frame(args)

    @property
    def frame(self):
        """Alias of :meth:`to_frame`."""
        return self._impl.to_frame(())

    # ----------------------------------------------------------------------
    # Properties

    @property
    def formula(self):
        """Property to get, set, delete formula."""
        return self._impl.formula

    @formula.setter
    def formula(self, formula):
        if isinstance(self._impl, DynamicCellsImpl):
            raise ValueError("'%s' is dynamic" % self.name)
        self._impl.spmgr.set_cells_formula(self._impl, formula)

    @formula.deleter
    def formula(self):
        if isinstance(self._impl, DynamicCellsImpl):
            raise ValueError("'%s' is dynamic" % self.name)
        self._impl.spmgr.del_cells_formula(self._impl)

    @property
    def parameters(self):
        """A tuple of parameter strings."""
        return self._impl.formula.parameters

    def set_formula(self, func):
        """Set formula from a function.
        Deprecated since version 0.0.5. Use formula property instead.
        """
        self._impl.spmgr.set_cells_formula(self._impl, func)

    def clear_formula(self):
        """Clear the formula.
        Deprecated since version 0.0.5. Use formula property instead.
        """
        self._impl.spmgr.set_cells_formula(self._impl)

    @property
    def is_cached(self):
        """Property to get or set whether the Cells is cached.

        When this property is set to :obj:`True`, return values are cached,
        meaning the arguments (which must be hashable) are used as keys
        to store the computed return values. By default, this property is set to
        :obj:`True` unless specified otherwise.

        Example:

            By default, the :obj:`is_cached` property is set to :obj:`True`::

                >>> @mx.defcells
                ... def get_pv(cashflows: list):
                ...     rate = 0.05
                ...     disc = 1 / (1 + rate)
                ...     return sum(v * disc**(i + 1) for i, v in enumerate(cashflows))

                >>> get_pv.is_cached
                True

            When the property is set to :obj:`True`, calling the cells with unhashable
            arguments (like a list) raises a :obj:`TypeError` because the arguments
            must be hashable to be used as a cache key::

                >>> get_pv([1, 2, 3])
                TypeError: unhashable type: 'list'

            Setting the :attr:`is_cached` property to :obj:`False` allows the cells to compute
            its result without caching::

                >>> get_pv.is_cached = True


                >>> get_pv([1, 2, 3])
                5.3579527048914795

        .. seealso::

            * :func:`~modelx.cached`
            * :func:`~modelx.uncached`

        """
        return self._impl.is_cached

    @is_cached.setter
    def is_cached(self, enable_cache):
        if self._impl.is_cached == enable_cache:
            return
        else:
            self._impl.spmgr.set_cache(self._impl, enable_cache)

    @property
    def value(self):
        """Get, set, delete the scalar value.
        The cells must be a scalar cells.
        """
        return self._impl.single_value

    @value.setter
    def value(self, value):
        if self._impl.is_cached:
            self._impl.set_value((), value)
        else:
            raise ValueError("cannot set value because is_cached is False")

    @value.deleter
    def value(self):
        self._impl.clear_value_at(())

    # ----------------------------------------------------------------------
    # Dependency

    def is_input(self, *args, **kwargs):
        """``True`` if this is input.

        Return ``True`` if this cell is input, ``False`` if calculated.
        Raise an error if there is no value.

        .. versionadded:: 0.1.0
        """
        node = get_node(self._impl, args, kwargs)

        if self._impl.has_node(node[KEY]):
            return node[KEY] in self._impl.input_keys
        else:
            raise ValueError("Value not found")

    # ----------------------------------------------------------------------
    # Override base class methods

    @property
    def _baseattrs(self):
        """A dict of members expressed in literals"""

        result = super()._baseattrs
        # 'Cells' for a DynamicCells too, where Interface writes the class
        # name: spyder-modelx reads this key, and its snapshots keep their
        # values (devnotes/ToolAPIDesign.md, decision 15).
        result["type"] = "Cells"
        result["params"] = ", ".join(self.parameters)
        return result

    def _get_attrdict(self, extattrs=None, recursive=True):

        result = super()._get_attrdict(extattrs, recursive)
        result["type"] = "Cells"     # also for a DynamicCells, as above
        result["parameters"] = self.parameters

        if extattrs:
            self._get_attrdict_extra(result, extattrs, recursive)

        return result

    def _is_derived(self):
        """Whether the Cells is a copy, not defined in its own Space.

        :obj:`True` if the Cells was copied from a base Space and has
        not been redefined in its own Space, and for every Cells in an
        ItemSpace or a DynamicSpace.
        Setting an input value does not change it,
        and assigning a formula makes it :obj:`False`.

        Returns:
            bool: :obj:`True` for a derived Cells, :obj:`False` otherwise.
        """
        return self._impl.is_derived()

    def _is_defined(self):
        """Whether the Cells is defined in its own Space.

        Returns:
            bool: ``not self._is_derived()``.
        """
        return not self._impl.is_derived()

    @Interface.doc.setter
    def doc(self, doc):
        self._impl.set_doc(doc, insert_indents=False)

    def set_doc(self, doc, insert_indents=False):
        """Set the :attr:`~doc` property

        By default, :meth:`set_doc` works the same
        as :attr:`Cells.doc` property setter.

        If ``doc`` is a multi-line string
        and :obj:`True` is passed to the ``insert_indents`` parameter,
        the second and subsequent lines of ``doc`` are auto-indented.

        Example:
            This example shows how the docstring of a Cells can
            be set with or without indentation from an unindented string::

                >>> @mx.defcells
                ... def foo(x):
                ...     return x

                >>> doc = \"\"\"This is foo
                ...
                ... multiple line docstring
                ... \"\"\"

                >>> foo.set_doc(doc)    # Or foo.doc = doc

                >>> foo.formula
                def foo(x):
                    \"\"\"This is foo

                multiple line docstring
                \"\"\"
                    return x

                >>> foo.set_doc(doc, insert_indents=True)

                >>> foo.formula
                def foo(x):
                    \"\"\"This is foo

                    multiple line docstring
                    \"\"\"
                    return x

        Args:
            doc (:obj:`str`): a documentation string
            insert_indents (:obj:`bool`, optional): Whether to auto-indent
                subsequent lines in ``doc``. Defaults to :obj:`False`

        See Also:
            :attr:`~doc`

        .. versionadded:: 0.14.0
        """
        self._impl.set_doc(doc, insert_indents=insert_indents)


class DynamicCells(Cells):
    """A Cells of an ItemSpace, or of a DynamicSpace in one.

    modelx makes a DynamicCells for each Cells of a Space when it builds
    an :class:`~modelx.core.space.ItemSpace` of the Space, and of its
    child Spaces when it builds their
    :class:`~modelx.core.space.DynamicSpace` copies. A Cells of a
    :class:`~modelx.core.space.UserSpace` is a :class:`Cells`, whether it
    is defined there or inherited from a base Space.

    A DynamicCells is a Cells, so ``isinstance(c, Cells)`` is :obj:`True`
    for it, while ``type(c) is Cells`` is :obj:`False`. Its formula is
    that of the Cells it was copied from: setting or deleting its
    ``formula`` and :meth:`~Cells.rename` raise an error. Input values
    are still accepted.

    A tool tells a DynamicCells from a Cells by the name of its class,
    ``'DynamicCells'``, after checking that the class is defined in a
    module of the ``modelx`` package, as for every kind of object (see
    :ref:`toolapi-kinds`). ``repr()`` and :attr:`~Cells.info` show that
    name, as in ``<DynamicCells Model1.Space1[1].foo(x)>``. The
    ``'type'`` of its :meth:`~Cells._get_attrdict` and ``_baseattrs`` is
    ``'Cells'``, as for any Cells.

    .. versionadded:: 0.34.0
    """

    __slots__ = ()


_cells_impl_base = (AlteredFunction, Derivable, NodeFactoryImpl, Impl)


class CellsImpl(*_cells_impl_base):
    """Cells implementation"""

    interface_cls = Cells

    __slots__ = (
        "formula",
        "data",
        "input_keys",
        "is_cached"
    ) + get_mixin_slots(*_cells_impl_base)

    def __init__(
        self, *, space, name=None, formula=None, data=None, base=None,
        is_derived=False, is_cached=True, edit_source=True
    ):
        # Side-effect-free w.r.t. the parent's cells container (D-11):
        # the caller registers self into ``space.cells``.
        formula_temp = None
        use_func_name = False
        # Determine name
        if base:
            name = base.name
        elif is_valid_name(name):
            pass
        elif formula:
            formula_temp = Formula(formula, edit_source=edit_source)
            name = formula_temp.name
            if is_valid_name(name):
                use_func_name = True
            else:
                use_func_name = False
                name = space.cellsnamer.get_next(space.ns_dict)
        else:
            name = space.cellsnamer.get_next(space.ns_dict)

        Impl.__init__(
            self,
            system=space.system,
            parent=space,
            name=name
        )
        Derivable.__init__(self, is_derived)

        AlteredFunction.__init__(self, space)

        try:
            # Set formula
            if base:
                self.formula = base.formula
            elif formula is None:
                self.formula = NullFormula(NULL_FORMULA, name=name)
            elif isinstance(formula, Formula):
                self.formula = formula.__class__(formula, name=name)
            elif use_func_name:
                self.formula = formula_temp
            else:
                self.formula = Formula(
                    formula, name=name, edit_source=edit_source)

            # A base's formula was checked when it was made.
            if not base and formula is not None:
                check_param_names(self.formula.parameters, self)

            if base:
                self.is_cached = base.is_cached
            else:
                self.is_cached = is_cached

            # Set data
            self.data = {}
            if data is None:
                data = {}
            self.data.update(data)
            self.input_keys = set(data.keys())
        except BaseException:
            # Formula parsing can fail here; a half-built cells must not
            # stay registered as an observer of the space (the caller's
            # rollback journals the deregistration only after this
            # constructor returns).
            space.remove_observer(self)
            raise

    def on_notify(self, namespace):
        AlteredFunction.on_notify(self, namespace)
        self.clear_all_values(clear_input=False)

    # ----------------------------------------------------------------------
    # repr methods

    def repr_self(self, add_params=True):
        if add_params:
            return "%s(%s)" % (self.name, ", ".join(self.formula.parameters))
        else:
            return self.name

    def has_node(self, key):
        return key in self.data

    def is_scalar(self):  # TODO: Move to HasFormula
        return len(self.formula.parameters) == 0

    @property
    def single_value(self):
        if self.is_scalar():
            return self.get_value(())
        else:
            raise ValueError("%s not a scalar" % self.name)

    def on_inherit(self, updater, bases, txn):
        if (self.formula is not bases[0].formula
                or self.allow_none != bases[0].allow_none
                or self.is_cached != bases[0].is_cached):
            # Journaled writes; clear_obj is deferred to the pipeline
            # finalize stage and skipped when nothing changed. The
            # namespace entry (the bound ``call``) is unaffected by an
            # in-place rebind, so no container is marked dirty.
            old_is_cached = self.is_cached
            txn.set_attr(self, "formula", bases[0].formula)
            txn.set_attr(self, "allow_none", bases[0].allow_none)
            txn.set_attr(self, "is_cached", bases[0].is_cached)
            txn.set_attr(self, "is_altfunc_updated", False)
            if old_is_cached != bases[0].is_cached:
                # The deferred clear must dispatch on the pre-edit flag:
                # clear_obj selects the graph to clear by is_cached, and
                # the values were recorded under the old flag.
                model = self.model
                txn.changes.finalize_ops.append(
                    lambda: model.clear_obj(self, is_cached=old_is_cached))
            else:
                txn.add_modified(self)

    @property
    def doc(self):
        if not self.formula._is_lambda:
            return self.formula.func.__doc__
        else:
            return self._doc

    @property
    def module(self):
        return self.formula.module

    @staticmethod
    def _get_members(other):
        return other.cells

    # ----------------------------------------------------------------------
    # Get/Set values

    def on_eval_formula(self, key):
        if self.is_cached:
            return self._store_value(key, self.altfunc(*key))
        else:
            return self.altfunc(*key)

    def get_value(self, args, kwargs=None):
        node = get_node(self, args, kwargs)
        return self.system.executor.eval_node(node)

    def call(self, *args, **kwargs):
        node = get_node(self, args, kwargs)
        return self.system.executor.eval_node(node)

    def get_value_from_key(self, key):
        return self.system.executor.eval_node(key_to_node(self, key))

    def find_match(self, args, kwargs):

        node = get_node(self, args, kwargs)
        key = node[KEY]
        keylen = len(key)

        if not self.get_property("allow_none"):
            raise NoneReturnedError(get_node_repr(node))

        for match_len in range(keylen, -1, -1):
            for idxs in combinations(range(keylen), match_len):
                masked = [None] * keylen
                for idx in idxs:
                    masked[idx] = key[idx]
                value = self.get_value(masked)
                if value is not None:
                    return ArgsValuePair(tuple(masked), value)

        return ArgsValuePair(None, None)

    def set_value(self, args, value):

        node = get_node(self, args, {})
        key = node[KEY]
        self.set_value_from_key(key, value)

    def set_value_from_key(self, key, value):
        node = key_to_node(self, key)

        if self.system.callstack:
            if node == self.system.callstack[-1]:
                self._store_value(key, value)
            else:
                raise KeyError("Assignment in cells other than %s" % key)
        else:
            runner = None
            if (key not in self.input_keys and self.parent.is_dynamic()
                    and self.model.collect_spaces):
                # A new input can replace a value calculated in a private
                # Collect item. There is no Direct node for that calculation.
                parent = self.parent
                while parent.is_dynamic():
                    parent = parent.parent
                if parent in self.model.collect_spaces:
                    runner = parent.collect_runner
            if self.system._recalc_dependents:
                graph = self.model.tracegraph
                targets = graph.get_startnodes_from(node)
                if runner is not None:
                    for args in runner.data:
                        collect_node = key_to_node(runner, args)
                        targets.extend(graph.get_startnodes_from(collect_node) or [collect_node])
            self.clear_value_at(key)
            self._store_value(key, value)
            self.model.tracegraph.add_node(node)
            self.input_keys.add(key)
            if runner is not None:
                runner.clear()
            if self.system._recalc_dependents:
                for trg in targets:
                    trg[OBJ].get_value_from_key(trg[KEY])

    def _store_value(self, key, value):

        if value is not None:
            self.data[key] = value
        elif self.get_property("allow_none"):
            self.data[key] = value
        else:
            raise NoneReturnedError(get_node_repr((self, key, None)))

        return value

    # ----------------------------------------------------------------------
    # Clear value

    def on_clear_trace(self, key):
        del self.data[key]
        if key in self.input_keys:
            self.input_keys.remove(key)

    def clear_all_values(self, clear_input):
        for key in list(self.data):
            self.clear_value_at(key, clear_input)

    def clear_value_at(self, key, clear_input=True):
        if self.has_node(key):
            if clear_input or (key not in self.input_keys):
                self.model.clear_with_descs(key_to_node(self, key))

    # ----------------------------------------------------------------------
    # Pandas I/O

    def tuplize_arg_sequence(self, argseq):

        if len(argseq) == 1:
            if isinstance(argseq[0], Sequence) and len(argseq[0]) == 0:
                pass  # Empty sequence
            else:
                argseq = argseq[0]

        for arg in argseq:
            self.get_value(tuplize_key(self, arg, remove_extra=True))

        return tuple(tuplize_key(self, arg) for arg in argseq)

    def to_series(self, args):

        from modelx.io.pandas import cells_to_series

        args = self.tuplize_arg_sequence(args)
        return cells_to_series(self, args)

    def to_frame(self, args):
        from modelx.io.pandas import cells_to_dataframe

        args = self.tuplize_arg_sequence(args)
        return cells_to_dataframe(self, args)

    # ----------------------------------------------------------------------
    # Sanity Check

    def check_sanity(self):
        # Check consistency between data elements and nodes in trace graph
        nodes = self.model.tracegraph.get_nodes_with(self)
        assert set(self.data.keys()) == set(n[KEY] for n in nodes)
        return True


class UserCellsImpl(CellsImpl):

    __slots__ = ()

    # Property ID
    PROP_FORMULA = 1 << 0    # 0001
    PROP_CACHE = 1 << 1      # 0002

    def __init__(
        self, space, name=None, formula=None, data=None, base=None,
        is_derived=False, is_cached=True, edit_source=True
    ):
        CellsImpl.__init__(
            self, space=space, name=name, formula=formula, data=data,
            base=base, is_derived=is_derived,
            is_cached=is_cached, edit_source=edit_source
        )

    # ----------------------------------------------------------------------
    # Formula operations

    def reload(self, module=None):
        # _reload changes the formula in place, and the sub Cells may share
        # it, so the new definition is checked before it is loaded.
        if module is not None and self.formula.name in module.funcs:
            check_param_names(
                signature(module.funcs[self.formula.name]).parameters, self)
        oldsrc = self.formula.source
        newsrc = self.formula._reload(module).source
        if oldsrc != newsrc:
            self.model.clear_obj(self)

    def set_doc(self, doc, insert_indents=False):

        oldsrc = self.formula.source

        if not self.formula._is_lambda:
            funcdef = replace_docstring(
                oldsrc, doc, insert_indents=insert_indents
            )
        else:
            self._doc = doc
            funcdef = oldsrc

        self.spmgr.set_cells_formula(self, funcdef)

    def on_rename(self, name, txn):
        """Renames the Cells name

        Writes are journaled through ``txn``; trace clearing is deferred
        to the pipeline finalize stage via the modified list.
        """
        old_name = self.name
        txn.set_attr(self, "name", name)

        # Change function name
        if not self.formula._is_lambda:
            if self.is_derived():
                base = self.bases[0]
                txn.set_attr(self, "formula", base.formula)
            else:
                txn.set_attr(self, "formula", Formula(self.formula, name=name))

            txn.set_attr(self, "is_altfunc_updated", False)

        txn.rename_item(self.parent.cells, old_name, name)
        txn.add_modified(self)

    def on_set_property(self, flags, define, func, enable_cache, txn):
        """Set formula and/or is_cached

        Writes are journaled through ``txn``; trace clearing is deferred
        to the pipeline finalize stage via the modified list — except
        when ``is_cached`` flips, where the deferred clear must dispatch
        on the pre-edit flag (``clear_obj`` selects the graph to clear
        by ``is_cached``, and the values were recorded under the old
        flag), so it is queued explicitly with that flag instead.
        """
        cleared = False

        if self.is_derived() and define:
            txn.set_attr(self, "_is_derived", False)    # set_defined

        if flags & self.PROP_FORMULA:

            if isinstance(func, NullFormula):
                txn.set_attr(self, "formula", NULL_FORMULA)
            else:
                if isinstance(func, Formula):
                    cls = func.__class__
                else:
                    cls = Formula
                formula = cls(func, name=self.name)
                check_param_names(formula.parameters, self)
                txn.set_attr(self, "formula", formula)

            txn.set_attr(self, "is_altfunc_updated", False)

        if flags & self.PROP_CACHE:
            old_is_cached = self.is_cached
            if old_is_cached != enable_cache:
                model = self.model
                txn.changes.finalize_ops.append(
                    lambda: model.clear_obj(self, is_cached=old_is_cached))
                cleared = True
            txn.set_attr(self, "is_cached", enable_cache)

        if not cleared:
            txn.add_modified(self)


class DynamicCellsImpl(CellsImpl):

    interface_cls = DynamicCells

    __slots__ = ()


def shareable_parameters(cells):
    """Return parameter names if the parameters are shareable among cells.

    Parameters are shareable among multiple cells when all the cells
    have the parameters in the same order if they ever have any.

    For example, if cells are foo(), bar(x), baz(x, y), then
    ('x', 'y') are shareable parameters amounts them, as 'x' and 'y'
    appear in the same order in the parameter list if they ever appear.

    Args:
        cells: An iterator yielding cells.

    Returns:
        None if parameters are not share,
        tuple of shareable parameter names,
        () if cells are all scalars.
    """
    result = []
    for c in cells.values():
        params = c.formula.parameters

        for i in range(min(len(result), len(params))):
            if params[i] != result[i]:
                return None

        for i in range(len(result), len(params)):
            result.append(params[i])

    return result
