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

"""modelx core API functions.

Functions listed here are available directly in ``modelx`` module,
either by::

    import modelx as mx

or by::

    from modelx import *

"""
import sys
import sys as _sys
import ast as _ast
import itertools as _itertools
import warnings
from types import FunctionType as _FunctionType
import zipfile
from contextlib import contextmanager

from modelx.core import mxsys as _system
from modelx.core.cells import CellsMaker as _CellsMaker
from modelx.core.macro import MacroMaker as _MacroMaker
from modelx.core.space import BaseSpace as _Space
from modelx.core.model import Model as _Model
from modelx.core.base import get_interface_dict as _get_interfaces
from modelx.core.util import is_valid_name as _is_valid_name
import modelx.serialize as _serialize

def configure_python():
    """Configure Python system settings for modelx.

    This function modifies Python's ``sys`` module settings to optimize
    modelx behavior, particularly for recursion limits and error handling.
    It is called automatically when importing modelx, so users typically
    don't need to call it manually.

    The configuration includes:

    * Adjusting recursion limits for formula calculations
    * Setting up custom exception handling
    * Configuring stack inspection settings

    Note:
        This function is called automatically during ``import modelx``.
        Manual invocation is rarely needed except when restoring settings
        after calling :func:`restore_python`.

    See Also:
        * :func:`restore_python`: Restore original Python settings
        * :func:`set_recursion`: Set formula recursion limit

    """
    _system.configure_python()


def restore_python():
    """Restore Python system settings to their original state.

    Reverts all modifications made by :func:`configure_python` to Python's
    ``sys`` module, restoring settings to their state before modelx was imported.

    This is useful when:

    * Debugging issues that may be caused by modelx's sys modifications
    * Running code that conflicts with modelx's settings
    * Cleaning up before unloading modelx

    After calling this function, modelx may not function correctly until
    :func:`configure_python` is called again.

    Example:
        >>> import modelx as mx
        >>> mx.restore_python()  # Restore original settings
        >>> # ... run other code ...
        >>> mx.configure_python()  # Re-enable modelx settings

    See Also:
        * :func:`configure_python`: Configure Python settings for modelx

    """
    _system.restore_python()


def setup_ipython():
    """Configure IPython shell for modelx error handling.

    Customizes IPython's exception display to provide modelx-specific
    traceback information when formula errors occur. This enhances the
    debugging experience by showing formula call stacks and context.

    When enabled:

    * Formula errors show modelx-specific traceback
    * Cell call chains are displayed clearly
    * Local variables in formulas can be inspected

    This function is automatically called when using modelx in IPython,
    Jupyter notebooks, or Spyder with spyder-modelx plugin.

    Example:
        >>> import modelx as mx
        >>> mx.setup_ipython()
        # Now formula errors show modelx-enhanced tracebacks

    See Also:
        * :func:`restore_ipython`: Restore IPython's default error display
        * :func:`get_traceback`: Get detailed formula traceback

    """
    _system.setup_ipython()


def restore_ipython():
    """Restore IPython's default error display.

    Reverts IPython's exception handling to its default behavior,
    removing modelx-specific traceback customizations applied by
    :func:`setup_ipython`.

    This is useful when:

    * You want standard Python tracebacks instead of modelx-enhanced ones
    * Debugging modelx itself rather than models
    * Working with other libraries that have their own traceback customizations

    Example:
        >>> import modelx as mx
        >>> mx.restore_ipython()
        # Now errors show standard IPython tracebacks

    See Also:
        * :func:`setup_ipython`: Set up modelx error display in IPython

    """
    _system.restore_ipython()


def set_recursion(maxdepth=1000):
    """Set the maximum recursion depth for formula calculations.

    Controls how deeply formulas can call other formulas before raising
    a recursion error. This is separate from Python's recursion limit
    and applies specifically to modelx formula execution.

    The default value of 1000 is suitable for most models. Increase it
    for models with very deep call chains, or decrease it to catch
    infinite recursion errors earlier.

    Args:
        maxdepth (int): Maximum depth of the modelx call stack.
            Must be a positive integer. Defaults to 1000.

    Example:
        >>> import modelx as mx
        >>> mx.set_recursion(2000)  # Allow deeper recursion
        >>> 
        >>> @mx.defcells
        ... def factorial(n):
        ...     return n * factorial(n-1) if n > 1 else 1
        >>> 
        >>> factorial(1500)  # Would fail with default limit

    Warning:
        Setting this too high may cause Python to run out of stack space
        before modelx detects the recursion limit.

    See Also:
        * :func:`get_recursion`: Get current recursion limit

    """
    _system.callstack.maxdepth = maxdepth


def get_recursion():
    """Get the current formula recursion limit.

    Returns the maximum depth allowed for formula call chains,
    as set by :func:`set_recursion`.

    Returns:
        int: Current maximum recursion depth for formulas.

    Example:
        >>> import modelx as mx
        >>> mx.get_recursion()
        1000
        >>> mx.set_recursion(2000)
        >>> mx.get_recursion()
        2000

    See Also:
        * :func:`set_recursion`: Set the recursion limit

    """
    return _system.callstack.maxdepth


def new_model(name=None):
    """Create a new model.

    Creates a new :class:`~modelx.core.model.Model` object, which serves as
    the top-level container for spaces, cells, and references. The newly
    created model automatically becomes the current model.

    Models are independent namespaces that can be saved, loaded, and
    managed separately. Multiple models can exist simultaneously.

    Args:
        name (str, optional): Name for the model. Must be a valid Python
            identifier. If not provided, an automatic name is assigned
            in the format ``ModelN`` where ``N`` is an integer (e.g.,
            ``Model1``, ``Model2``, etc.).

    Returns:
        :class:`~modelx.core.model.Model`: The newly created model.

    Example:
        >>> import modelx as mx
        >>> 
        >>> # Create model with automatic name
        >>> m1 = mx.new_model()
        >>> m1.name
        'Model1'
        >>> 
        >>> # Create model with specific name
        >>> m2 = mx.new_model('MyModel')
        >>> m2.name
        'MyModel'
        >>> 
        >>> # The new model becomes current
        >>> mx.cur_model() is m2
        True

    See Also:
        * :func:`cur_model`: Get or set the current model
        * :func:`get_models`: Get all models as a dictionary
        * :func:`read_model`: Load a model from files

    """
    return _system.new_model(name).interface


def new_space(name=None, bases=None, formula=None):
    """Create a new space in the current model.

    Creates a new :class:`~modelx.core.space.UserSpace` in the current model.
    If no current model exists, a new model is created automatically.
    The newly created space becomes the current space.

    Spaces are containers for cells (formulas), child spaces, and references.
    They can inherit from base spaces and can be parameterized to create
    dynamic space instances.

    Args:
        name (str, optional): Name for the space. Must be a valid Python
            identifier. If not provided, an automatic name is assigned
            in the format ``SpaceN`` where ``N`` is an integer.
        bases (optional): Base space(s) for inheritance. Can be:
            
            * A single :class:`~modelx.core.space.UserSpace`
            * A sequence of :class:`~modelx.core.space.UserSpace` objects
            
        formula (callable or str, optional): Parameter formula for creating
            dynamic space instances. If provided, the space becomes parameterized.

    Returns:
        :class:`~modelx.core.space.UserSpace`: The newly created space.

    Example:
        >>> import modelx as mx
        >>> 
        >>> # Create space with automatic name
        >>> s1 = mx.new_space()
        >>> s1.name
        'Space1'
        >>> 
        >>> # Create space with specific name
        >>> s2 = mx.new_space('Projection')
        >>> 
        >>> # Create space with inheritance
        >>> base = mx.new_space('Base')
        >>> derived = mx.new_space('Derived', bases=base)
        >>> 
        >>> # Create parameterized space
        >>> s3 = mx.new_space('Analysis', formula=lambda product: None)
        >>> s3.parameters
        ('product',)

    See Also:
        * :func:`cur_space`: Get or set the current space
        * :meth:`~modelx.core.model.Model.new_space`: Model method for creating spaces
        * :class:`~modelx.core.space.UserSpace`: Space class documentation

    """
    if cur_model() is None:
        new_model()
    return cur_model().new_space(name, bases, formula)


def defcells(space=None, name=None, is_cached=None, *funcs):
    """Decorator to create or update a cells from a Python function.

    Note:
        :func:`cached` is an alies for :func:`defcells`.

    This convenience function serves as a decorator to create a new cells or
    update the formula of an existing cells directly from a Python function definition.
    It replaces the need to manually call :py:meth:`~modelx.core.space.UserSpace.new_cells`
    or :py:meth:`~modelx.core.space.UserSpace.set_formula`
    on the parent space, or to set the :py:attr:`~modelx.core.space.UserSpace.formula` property.

    Examples:

        **1. As a decorator without arguments**

        The code below creates a cells named ``foo`` in the current space.
        If ``foo`` already exists in the current space, updates its formula.

        If the current space does not exist, a new space is created.
        If the current model does not exist, a new model is also created::

            >>> import modelx as mx

            >>> @mx.defcells
            ... def foo(x):
            ...     return x

            >>> foo
            <Cells Model1.Space1.foo(x)>

        If a cells with the same name already exists in the current space,
        its formula is updated based on the decorated function::

            >>> bar = foo

            >>> @mx.defcells
            ... def foo(x):
            ...     return 2 * x

            >>> foo is bar
            True

        **2. As a decorator with arguments**

        The code below creates an uncached cells in a specified space
        with the specified name, "bar".
        If the cells named "bar" already exists in the specified space,
        update its formula and ``is_cached`` property::

            >>> space = mx.new_space("Foo")

            >>> @mx.defcells(space=space, name='bar', is_cached=False)
            ... def foo(x):
            ...     return x

            >>> foo
            <Cells Model1.Foo.bar(x)>

            >>> foo.is_cached
            False

        **3. As a function**

        Creates multiple cells from multiple function definitions::

            def foo(x):
                return x

            def bar(y):
                return foo(y)

            foo, bar = defcells(foo, bar)

    Args:
        space (optional): For usage 2, specifies the space to create the cells in. Defaults to the current space of the current model.
        name (optional): For usage 2, specifies the name of the created cells. Defaults to the function name.
        is_cached (optional): For usage 2, a boolean indicating whether the cells should be cached. Defaults to :obj:`True` when creating a new cell and :obj:`False` when updating an existing cell.
        *funcs: For usage 3, function objects. (``space`` and ``name`` can also accept function objects for this usage.)

    Returns:
        For usage 1 and 2, the newly created single cells is returned.
        For usage 3, a list of newly created cells is returned.

    .. seealso:: :func:`uncached`

    .. versionchanged:: 0.27.0: :func:`cached` is introduced as an alies.

    .. versionchanged:: 0.27.0: The ``is_cached`` parameter is introduced.

    .. versionchanged:: 0.1.0
        If the current space does not exist, a new space is created.
        If the current model does not exist, a new model is created.

    .. versionchanged:: 0.1.0
        If a cells with the same name already exists in the current space,
        its formula is updated based on the decorated function.
    """
    if isinstance(space, _FunctionType) and name is None:
        # called as a function decorator
        func = space
        space = _system.get_curspace()
        return _CellsMaker(
            space=space, name=func.__name__, is_cached=is_cached
        ).create_or_change_cells(func)

    elif (isinstance(space, _Space) or space is None) and (
        isinstance(name, str) or name is None
    ):
        # return decorator itself
        if space is None:
            space = _system.get_curspace().interface

        return _CellsMaker(space=space._impl, name=name, is_cached=is_cached)

    elif all(
        isinstance(func, _FunctionType) for func in (space, name) + funcs
    ):
        if isinstance(is_cached, _FunctionType):
            return [defcells(func) for func in (space, name, is_cached) + funcs]
        else:
            return [defcells(func) for func in (space, name) + funcs]

    else:
        raise TypeError("invalid defcells arguments")


cached = defcells

def uncached(space=None, name=None, *funcs):
    """Decorator to create or update an uncached cells from a Python function.

    This decorator is an alies for :func:`defcells(is_cached=False)<defcells>`.

    Example:

        .. code-block:: python

            import modelx as mx

            @mx.uncached
            def foo(x):
                return x

    .. seealso:: :func:`defcells`

    .. versionadded:: 0.27.0
    """
    return defcells(space, name, is_cached=False, *funcs)


def defmacro(model=None, name=None, *funcs):
    """Decorator to create or update a macro from a Python function.
    
    This convenience function serves as a decorator to create a new macro or
    update an existing macro directly from a Python function definition.
    Macros are Python functions that can be saved within a Model and executed
    to manipulate or query the model.
    
    All macros in a model share the same dedicated global namespace.
    In the namespace, the model is defined as a global variable, ``mx_model``
    as well as by its model name.
    
    Examples:
    
        **1. As a decorator without arguments**
        
        The code below creates a macro in the current model.
        If a macro with the same name already exists, updates its formula.
        
        If the current model does not exist, a new model is created::
        
            >>> import modelx as mx
            
            >>> m = mx.new_model('MyModel')
            
            >>> @mx.defmacro
            ... def get_model_name():
            ...     return mx_model._name
            
            >>> get_model_name
            <Macro MyModel.get_model_name>
            
            >>> m.get_model_name()
            'MyModel'
        
        **2. As a decorator with arguments**
        
        The code below creates a macro in a specified model with the specified name::
        
            >>> m = mx.new_model('MyModel')
            
            >>> @mx.defmacro(model=m, name='print_name')
            ... def print_model_name(message):
            ...     print(f"{message} {get_model_name()}")
            
            >>> print_model_name
            <Macro MyModel.print_name>
            
            >>> m.print_name("This model is")
            This model is MyModel
        
        **3. As a function**
        
        Creates multiple macros from multiple function definitions::
        
            def foo():
                return mx_model._name
            
            def bar():
                return foo()
            
            foo, bar = defmacro(foo, bar)
    
    Args:
        model (optional): For usage 2, specifies the model to create the macro in.
            Defaults to the current model.
        name (optional): For usage 2, specifies the name of the created macro.
            Defaults to the function name.
        *funcs: For usage 3, function objects. (``model`` and ``name`` can also
            accept function objects for this usage.)
    
    Returns:
        For usage 1 and 2, the newly created single macro is returned.
        For usage 3, a list of newly created macros is returned.
    
    .. versionadded:: 0.30.0
    """
    if isinstance(model, _FunctionType) and name is None:
        # called as a function decorator
        func = model
        cur_model_obj = cur_model()
        if cur_model_obj is None:
            cur_model_obj = new_model()
        return _MacroMaker(
            model=cur_model_obj._impl, name=func.__name__
        ).create_or_change_macro(func)
    
    elif (isinstance(model, _Model) or model is None) and (
        isinstance(name, str) or name is None
    ):
        # return decorator itself
        if model is None:
            cur_model_obj = cur_model()
            if cur_model_obj is None:
                cur_model_obj = new_model()
            model = cur_model_obj
        
        return _MacroMaker(model=model._impl, name=name)
    
    elif all(
        isinstance(func, _FunctionType) for func in (model, name) + funcs
    ):
        return [defmacro(func) for func in (model, name) + funcs]
    
    else:
        raise TypeError("invalid defmacro arguments")


def get_models():
    """Get all models as a dictionary.

    Returns a dictionary mapping model names to their corresponding
    :class:`~modelx.core.model.Model` objects. This includes all models
    that have been created in the current Python session and haven't
    been deleted.

    Returns:
        dict: Dictionary with model names as keys and Model objects as values.

    Example:
        >>> import modelx as mx
        >>> 
        >>> m1 = mx.new_model('Model1')
        >>> m2 = mx.new_model('Model2')
        >>> 
        >>> models = mx.get_models()
        >>> models
        {'Model1': <Model Model1>, 'Model2': <Model Model2>}
        >>> 
        >>> # Access specific model
        >>> models['Model1']
        <Model Model1>

    Note:
        In Python 3.7+, you can also access models via the ``modelx.models``
        attribute or directly as ``modelx.ModelName``.

    See Also:
        * :func:`new_model`: Create a new model
        * :func:`cur_model`: Get or set the current model
        * :func:`read_model`: Load a model from files
        * :attr:`modelx.models`: Attribute for accessing models dictionary

    """
    return _get_interfaces(_system.models)


if _sys.version_info >= (3, 7):
    def __getattr__(name: str):
        if name == "models":
            return get_models()
        elif name in get_models():
            return get_models()[name]
        raise AttributeError(f"module {__name__} has no attribute {name}")

    def __dir__():
        names = list(globals())
        names.append("models")
        names.extend(get_models())
        return names


def get_object(name: str, as_proxy=False):
    """Get a modelx object by its full dotted name.

    Retrieves a modelx object (model, space, cells, or reference) using
    its complete dotted name path. This is useful for accessing objects
    programmatically when you have their string representation.

    Args:
        name (str): Full dotted name of the object, such as:
            
            * ``'Model1'`` for a model
            * ``'Model1.Space1'`` for a space
            * ``'Model1.Space1.foo'`` for cells or reference
            
        as_proxy (bool, optional): If :obj:`True`, return references
            as proxy objects instead of their actual values.
            Defaults to :obj:`False`.

    Returns:
        The requested modelx object.

    Each part of ``name`` after the model name is read as an attribute
    of the object before it: a child space, a cells, a reference,
    which gives its value, or an item space by its ``__SpaceN`` name.
    If a reference's value is a modelx object, the parts after it are
    looked up in that object.
    The last part can also be an attribute that is not a modelx object:
    ``'Model1.Space1.cells'`` gives the space's
    :attr:`~modelx.core.space.UserSpace.cells`.

    **Known limitation:** with ``as_proxy=True``, the lookup ends at the
    first part that names a reference, and any parts after it are
    ignored: if ``x`` is a reference in ``Space1``,
    ``get_object('Model1.Space1.x.real', as_proxy=True)``
    returns the proxy of ``x``.
    This is not part of the frozen contract and may change.

    **Known limitation:** a name that continues past an object
    that is not a modelx object, such as the value of a reference
    or a leaf attribute (``'Model1.Space1.x.real'``, where ``x``
    refers to 1), raises :obj:`AttributeError` on this release.
    The type and the message of this exception are not part of the
    frozen contract and may change.

    Raises:
        NameError: If the first part is not the name of an open model,
            or a later part is not found in the object before it.

    Example:
        >>> import modelx as mx
        >>> 
        >>> m = mx.new_model('MyModel')
        >>> s = m.new_space('MySpace')
        >>> c = s.new_cells('foo', lambda x: x * 2)
        >>> 
        >>> # Get objects by name
        >>> mx.get_object('MyModel')
        <Model MyModel>
        >>> 
        >>> mx.get_object('MyModel.MySpace')
        <UserSpace MyModel.MySpace>
        >>> 
        >>> mx.get_object('MyModel.MySpace.foo')
        <Cells MyModel.MySpace.foo(x)>

    See Also:
        * :func:`get_models`: Get all models

    """
    return _system.get_object(name, as_proxy)


def _get_node(name: str, args: str):
    """Get node from object name and arg string

    Not Used. Left for future reference purpose.
    """
    obj = get_object(name)
    args = _ast.literal_eval(args)
    if not isinstance(args, tuple):
        args = (args,)

    return obj.node(*args)


def cur_model(model=None):
    """Get or set the current model.

    When called without arguments, returns the current model. When called
    with a model argument, sets that model as current and returns it.

    The current model is used as the default model for operations like
    :func:`new_space`, :func:`defcells`, and other functions that operate
    on models.

    Args:
        model (str or :class:`~modelx.core.model.Model`, optional):
            The model to set as current. Can be:
            
            * A :class:`~modelx.core.model.Model` object
            * A string with the model name
            * :obj:`None` (default) to just get the current model

    Returns:
        :class:`~modelx.core.model.Model` or None: The current model,
        or :obj:`None` if no model exists.

    Example:
        >>> import modelx as mx
        >>> 
        >>> m1 = mx.new_model('Model1')
        >>> m2 = mx.new_model('Model2')
        >>> 
        >>> # Get current model
        >>> mx.cur_model()
        <Model Model2>
        >>> 
        >>> # Set current model by object
        >>> mx.cur_model(m1)
        <Model Model1>
        >>> 
        >>> # Set current model by name
        >>> mx.cur_model('Model2')
        <Model Model2>

    See Also:
        * :func:`new_model`: Create a new model
        * :func:`cur_space`: Get or set current space
        * :func:`get_models`: Get all models

    """
    if model is None:
        if _system.currentmodel is not None:
            return _system.currentmodel.interface
        else:
            return None
    else:
        if isinstance(model, _Model):
            _system.currentmodel = model._impl
        else:
            _system.currentmodel = _system.models[model]

        return _system.currentmodel.interface


def cur_space(space=None):
    """Get or set the current space of the current model.

    When called without arguments, returns the current space. When called
    with a space argument, sets that space as current and returns it.

    The current space is used as the default space for operations like
    :func:`defcells` decorator and determines where new cells are created
    when no space is explicitly specified.

    Setting a space as current also sets its parent model as the current model.

    Args:
        space (str or :class:`~modelx.core.space.UserSpace`, optional):
            The space to set as current. Can be:
            
            * A :class:`~modelx.core.space.UserSpace` object
            * A string with the space name (relative to current model)
            * :obj:`None` (default) to just get the current space

    Returns:
        :class:`~modelx.core.space.UserSpace` or None: The current space,
        or :obj:`None` if no current space exists.

    Example:
        >>> import modelx as mx
        >>> 
        >>> m = mx.new_model('Model1')
        >>> s1 = m.new_space('Space1')
        >>> s2 = m.new_space('Space2')
        >>> 
        >>> # Get current space
        >>> mx.cur_space()
        <UserSpace Model1.Space2>
        >>> 
        >>> # Set current space by object
        >>> mx.cur_space(s1)
        <UserSpace Model1.Space1>
        >>> 
        >>> # Set current space by name
        >>> mx.cur_space('Space2')
        <UserSpace Model1.Space2>

    See Also:
        * :func:`new_space`: Create a new space
        * :func:`cur_model`: Get or set current model

    """
    if space is None:
        if _system.currentmodel is not None:
            if _system.currentmodel.currentspace is not None:
                return _system.currentmodel.currentspace.interface
            else:
                return None
        else:
            return None
    else:
        if isinstance(space, _Space):
            cur_model(space.model)
            _system.currentmodel.currentspace = space._impl
        else:
            _system.currentmodel.currentspace = _system.currentmodel.spaces[
                space
            ]

        return cur_space()


def start_stacktrace(maxlen=10000):
    """Activate stack tracing.

    Start tracing the call stack of formula calculations held internally
    in modelx.

    The tracing is useful when the user wants to get the information on
    the execution of cells formulas, such as
    how much time each formula takes from start to finish, or
    what formulas are called in what order to identify performance bottlenecks.

    While the tracing is active, the history of
    loading and unloading cells and its arguments to/from the call stack
    is recorded with timestamps
    and available through calling :func:`get_stacktrace` function.
    The tracing continues until the user calls :func:`stop_stacktrace`.

    Warning:
        Activating stack tracing may slow down formula calculations.
        You should activate it only when needed for inspection purposes.

    Args:
        maxlen(:obj:`int`, optional): Max number of records to be kept. When
            exceeding, records are removed from the oldest. Defaults to 10000.

    See Also:
        * :func:`stop_stacktrace`: Deactivate stack tracing
        * :func:`get_stacktrace`: Retrieve recorded stack trace
        * :func:`clear_stacktrace`: Clear stack trace records

    .. versionchanged:: 0.1.0 `maxlen` parameter is added.
    .. versionadded:: 0.0.25
    """
    return _system.start_stacktrace(maxlen=maxlen)


def stop_stacktrace():
    """Deactivate stack tracing.

    Stop tracing the call stack of formula calculations started
    by :func:`start_stacktrace`.
    If the tracing is not active, a runtime error is raised.

    See Also:
        * :func:`start_stacktrace`: Activate stack tracing
        * :func:`get_stacktrace`: Retrieve recorded stack trace
        * :func:`clear_stacktrace`: Clear stack trace records

    .. versionadded:: 0.0.25
    """
    return _system.stop_stacktrace()


def clear_stacktrace():
    """Clear stack trace.

    If the tracing is not active, a runtime error is raised.

    See Also:
        * :func:`start_stacktrace`: Activate stack tracing
        * :func:`stop_stacktrace`: Deactivate stack tracing
        * :func:`get_stacktrace`: Retrieve recorded stack trace

    .. versionadded:: 0.0.25
    """
    return _system.clear_stacktrace()


def get_stacktrace(summarize=False):
    """Get stack trace.

    If ``summarize`` is set to ``False`` (default),
    returns the call stack trace. The stack trace is a list
    of tuples each of which represents one of two types of operations,
    push("ENTER") or pop("EXIT") to/from the call stack.
    The table blow shows data sored in the tuple elements.

    ===== =========================================
    Index Content
    ===== =========================================
        0 "ENTER" or "EXIT"
        1 Stack position
        2 Time (Seconds elapsed from the epoch_)
        3 String to represent Cells object
        4 A tuple of arguments to the Cells object
    ===== =========================================

    .. _epoch: https://docs.python.org/3/library/time.html#epoch

    If ``summarize`` is set to ``True``, returns a summary of the trace.
    The summary is a :obj:`dict`, whose keys are the representation
    strings of the called Cells, and whose values are dicts
    containing the following statistics of the Cells.

    ================== ======================================================
    Key                Value
    ================== ======================================================
    "calls"            Number of calls to the Cells
    "duration"         Total time in seconds elapsed in the Cells
    "first_entry_at"   Time (from the epoch_) of the first entry to the Cells
    "last_exit_at"     Time (from the epoch_) of the last exit from the Cells
    ================== ======================================================

    The call stack trace must be activated by :func:`start_stacktrace`
    before using :func:`get_stacktrace`, otherwise a runtime error is raised.
    When setting ``summarize`` to ``True``,
    make sure that :func:`start_stacktrace`
    was called with its parameter ``maxlen`` being set to ``None``,
    otherwise :func:`get_stacktrace` may raise an Error because of
    incomplete trace records.

    Returns:
        A list of tuples each of which is a record of stack history,
        or a dict containing the summary information.

    Example:
        The sample code below creates and executes a sample model,
        and stores a trace summary of the execution
        as Pandas DataFrame::

            import time
            import pandas as pd
            import modelx as mx

            m = mx.new_model()

            m.time = time

            @mx.defcells
            def foo(x):
                time.sleep(0.1)     # Waits 0.1 second
                return foo(x-1) + 1 if x > 0 else bar()

            @mx.defcells
            def bar():
                time.sleep(0.2)     # Waits 0.2 second
                return 0

            mx.start_stacktrace(maxlen=None)

            foo(5)

            df = pd.DataFrame.from_dict(
                mx.get_stacktrace(summarize=True), orient="index")

            mx.stop_stacktrace()

        The DataFrame shows how many times each formula was called,
        how much time each formula took, time at which
        the execution enters into each formula for the first time,
        and time at which the execution leaves each formula for the last.

        ====================== ======== ======================= ======================= =====================
        Cells                     calls               duration     first_entry_at         last_exit_at
        ====================== ======== ======================= ======================= =====================
        Model1.Space1.foo(x)         6   0.6097867488861084       1605873067.2099519      1605873068.0203028
        Model1.Space1.bar()          1   0.20056414604187012      1605873067.8197386      1605873068.0203028
        ====================== ======== ======================= ======================= =====================

    See Also:
        * :func:`start_stacktrace`: Activate stack tracing
        * :func:`stop_stacktrace`: Deactivate stack tracing
        * :func:`clear_stacktrace`: Clear stack trace records

    .. versionchanged:: 0.11.0 `summarize` parameter is added.
    .. versionadded:: 0.0.25
    """
    return _system.get_stacktrace(summarize)


@contextmanager
def trace_stack(maxlen=10000):
    """Context manager to activate stack trace in with statements"""
    start_stacktrace(maxlen)
    try:
        yield None
    finally:
        clear_stacktrace()
        stop_stacktrace()


def write_model(model, model_path, backup=True, log_input=False, version=None):
    """Write model to files.

    Write ``model`` to text files in a folder(directory) tree at ``model_path``.

    In the format written by default,
    model attributes, such as its name and refs, are output in the file
    named *__init__.py*, directly under `model_path`, and the format
    version is recorded in *_system.json* beside it.
    For each space in the model, a folder is created with the same name
    as the space, and the space is output in the file *__init__.py*
    in the folder. The tree structure of the spaces
    is represented by the tree of folders, i.e. the folders of the
    child spaces of a space are created in the folder of the space.

    Generated text files are Python pseudo-scripts, i.e. they are
    syntactically correct but semantically not-correct Python scripts,
    that can only be interpreted through :py:func:`~read_model` function.

    Dynamic spaces and cells values are not stored.

    Spaces and cells created
    by :py:meth:`~modelx.core.space.UserSpace.new_space_from_excel` and
    :py:meth:`~modelx.core.space.UserSpace.new_cells_from_excel`
    are written out in the same way as other spaces and cells:
    their definitions are output to the text files, and the values
    read from the source Excel files are saved as input values
    in data files under *_data* folders.
    The source Excel files themselves are not copied, and they are
    not needed when the model is read back
    by :py:func:`~read_model` function, which restores the spaces
    and cells from the saved data without invoking the methods again.

    Method :py:meth:`~modelx.core.model.Model.write` performs the same operation.

    Warning:
        The order of members of each type (Space, Cells, Ref)
        is not preserved by :func:`write_model` and :func:`read_model`.

    Args:
        model: Model object to write.
        model_path(str): Folder path where the model will be output.
        backup(bool, optional): Whether to backup the directory/folder
            if it already exists. Defaults to ``True``.
            If ``True``, an existing folder at ``model_path`` is renamed
            to ``model_path`` followed by ``_BAK1``, after the existing
            backups ``_BAK1`` and ``_BAK2`` are renamed to ``_BAK2`` and
            ``_BAK3``. Up to 3 backups are kept, ``_BAK1`` being the newest,
            and the backup that would become the fourth is deleted.
            If ``False``, an existing folder at ``model_path`` is deleted
            before the model is written, and existing backups are left
            as they are.
        log_input(bool, optional): If ``True``, input values in Cells are
            output to *_input_log.txt* under ``model_path``. Defaults
            to ``False``.
        version(int, optional): Format version to write model.
            Defaults to the most recent version.

    .. versionchanged:: 0.22.0
        The source Excel files for spaces and cells created by
        :py:meth:`~modelx.core.space.UserSpace.new_space_from_excel` and
        :py:meth:`~modelx.core.space.UserSpace.new_cells_from_excel`
        are no longer copied into the output folder tree. Instead,
        the values read from the files are saved as input values.

    .. versionchanged:: 0.8.0 ``log_input`` parameter is added.

    .. versionchanged:: 0.1.0 ``version`` parameter is added.

    .. versionadded:: 0.0.22            

    """
    return _serialize.write_model(
        _system, model, model_path, is_zip=False,
        backup=backup, log_input=log_input, version=version)


def zip_model(model, model_path, backup=True, log_input=False,
              compression=zipfile.ZIP_DEFLATED, compresslevel=None,
              version=None):
    """Archive model to a zip file

    Write ``model`` to a single zip file. The contents are the
    same as the directory tree output by the :func:`write_model` function.

    Args:
        model: Model object to archive.
        model_path(str): Path to the zip file.
        backup(bool, optional): Whether to backup an existing file with
            the same name if it already exists. Defaults to ``True``.
            Up to 3 backups are kept, as by :func:`write_model`.
            The ``_BAK1`` to ``_BAK3`` suffixes are added after
            the extension, as in ``model.zip_BAK1``.
            If ``False``, an existing file is replaced, and existing
            backups are left as they are.
        log_input(bool, optional): If ``True``, input values in Cells are
            output to *_input_log.txt* under ``model_path``. Defaults
            to ``False``.
        compression(optional): Identifier of the ZIP compression method
            to use. This method uses `zipfile.ZipFile`_ class internally
            and ``compression`` and ``compresslevel`` arguments are
            passed to `zipfile.ZipFile`_ constructor.
            See `zipfile.ZipFile`_ manual page for available identifiers.
            Defaults to `zipfile.ZIP_DEFLATED`_.
        compresslevel(optional):
            Integer identifier to indicate the compression level to use.
            If not specified, the default compression level is used.
            See `zipfile.ZipFile`_ explanation on the Python Standard
            Library site for available integer identifiers for
            each compression method.
            For Python 3.6, this parameter is ignored.

        version(int, optional): Format version to write model.
            Defaults to the most recent version.
            This parameter should be left unspecified in normal cases.

    .. _zipfile.ZipFile:
       https://docs.python.org/3/library/zipfile.html#zipfile.ZipFile

    .. _zipfile.ZIP_DEFLATED:
       https://docs.python.org/3/library/zipfile.html#zipfile.ZIP_DEFLATED

    See Also:
        :func:`write_model`

    .. versionchanged:: 0.9.0
        ``compression`` and ``compresslevel`` parameters are added.

    .. versionadded:: 0.8.0

    """
    return _serialize.write_model(
        _system, model, model_path, is_zip=True,
        backup=backup, log_input=log_input,
        compression=compression, compresslevel=compresslevel,
        version=version)


def read_model(model_path, name=None):
    """Read model from files.

    Read model from a folder(directory) tree or a zip file ``model_path``.
    The model must be saved either by :py:func:`~write_model`,
    :py:meth:`Model.write<modelx.core.model.Model.write>`,
    :py:func:`~zip_model`
    or :py:meth:`Model.zip<modelx.core.model.Model.zip>`.

    The model read becomes the current model.
    If an open model already has the name that the model is read with
    (the saved name, or ``name`` if given), the open model is renamed
    to ``<name>_BAK<n>``, and a :obj:`UserWarning` gives its new name.
    ``<n>`` is taken from a counter that runs for the whole session
    and is shared by all names, so it is not always 1.

    If the read fails part way, the exception is raised,
    and what the read leaves behind depends on the format version
    the model was saved in:

    * Versions 4 to 8, the formats of modelx 0.9.0 and later
      (8 is the version this release writes by default):
      the half-built model is closed, an open model that the read renamed
      to ``<name>_BAK<n>`` gets its name back, and the model that was
      current before the call is current again.
      The same models are then open as before the call,
      under the same names, although their order in
      :func:`get_models` can change, and
      the :obj:`UserWarning` about the renaming has already been issued.
    * Versions 1 to 3, the formats of modelx before 0.9.0:
      see the known limitation below.

    **Known limitation:** after a failed read of a model saved in
    versions 1 to 3, the half-built model is closed, but an open model
    that the read renamed keeps its ``<name>_BAK<n>`` name,
    and no model is current.
    On this release, these readers also fail with :obj:`AttributeError`
    on any cells defined by a formula, so a model in these formats
    that has one cannot be read.
    This is not part of the frozen contract and may change.

    The cases listed under Raises are found before anything is built,
    so they leave the open models and the current model as they were.

    Args:
        model_path(str): Path to a model folder or a zipped model file.
        name(str, optional): Model name to overwrite the saved name.

    Returns:
        A Model object constructed from the files.

    Raises:
        FileNotFoundError: If ``model_path`` does not exist.
        ValueError: If ``model_path`` is neither a folder nor a zip file,
            if it has neither ``_system.json`` nor, for the oldest format,
            ``_model.py`` at its root, or if the model was saved in
            a format version that this release cannot read.

    .. versionadded:: 0.0.22
    """
    return _serialize.read_model(_system, model_path, name=name)


def get_recalc():
    """Return :obj:`True` if dependent values are recalculated,
    :obj:`False` if they are cleared.

    If this option is set to :py:obj:`True`, when a value is assigned to a cell
    by the user to overwrite the cell's existing value, values of the cells
    that depend on the overwritten cell are recalculated.
    If the option is set to :obj:`False`, the dependent values are cleared.
    By default, the option is set to :obj:`True`.

    Returns:
        bool: `True` if dependents are recalculated, `False` if cleared.

    See Also:
        * :func:`set_recalc`: Set the recalculation option
    """
    return _system._recalc_dependents


def set_recalc(recalc):
    """Set the recalculation option.

    If this option is set to :py:obj:`True`, when a value is assigned to a cell
    by the user to overwrite the cell's existing value, values of the cells
    that depend on the overwritten cell are recalculated.
    If the option is set to :obj:`False`, the dependent values are cleared.
    By default, the option is set to :obj:`False`.

    Args:
        recalc(bool):  :obj:`True` to recalculate, :obj:`False`
            to clear values.

    See Also:
        * :func:`get_recalc`: Get the current recalculation option
    """
    _system._recalc_dependents = bool(recalc)


def get_error():
    """Returns exception raised during last formula execution

    If the last formula execution is failed, returns the exception,
    otherwise returns None.
    """
    if _system.executor.excinfo:
        return _system.executor.excinfo[1]
    else:
        return None


def get_traceback(show_locals=False):
    """Traces back the last formula error.

    Returns traceback information if an error is thrown during the last formula
    execution. Otherwise, returns an empty list.
    The traceback information is a list of tuples, each of which
    has 2 or 3 elements depending on ``show_locals``.
    The first element is a *Node* object representing a call to a formula.
    The second element is the line number at which point, the formula
    either called the next formula or raised the error.
    When ``show_locals`` is :obj:`True`, there exists another elemet.
    The third element is a :obj:`dict` of the local variables
    referenced by the formula execution.

    Args:
        show_locals(:obj:`bool`, optional):
            Whether to show the local variabls of each call.
            :obj:`False` by default.

    Example:

        .. code-block:: python

            >>> import modelx as mx

            >>> @mx.defcells
            ... def foo(x):
            ...     a = 1
            ...     return bar(x) + a

            >>> @mx.defcells
            ... def bar(y):
            ...     b = 2
            ...     return 2 * y / 0  # raises ZeroDivisionError

            >>> foo(1)
            modelx.core.errors.FormulaError: Error raised during formula execution
            ZeroDivisionError: division by zero
            Formula traceback:
            0: Model1.Space1.foo(x=1), line 3
            1: Model1.Space1.bar(y=1), line 3
            Formula source:
            def bar(y):
                b = 2
                return 2 * y / 0 #  raise ZeroDivizion

            >>> mx.get_traceback(show_locals=True)
            [(Model1.Space1.foo(x=1), 3, {'x': 1, 'a': 1}),
             (Model1.Space1.bar(y=1), 3, {'y': 1, 'b': 2})]

    .. seealso:: :func:`trace_locals`             
    .. versionchanged:: 0.22.0 ``show_locals`` option is added.
    .. versionchanged:: 0.21.0 The 3rd element is added.

    """
    if _system.executor.errorstack:
        return _system.executor.errorstack.get_traceback(show_locals)
    else:
        return []


def trace_locals(index=-1):
    """Retuns the local variables of a formula execution in the last traceback.

    This function is a shotcut for
    :func:`get_traceback()[index][2]<get_traceback>`, and
    returns a :obj:`dict` of the local variables referenced by
    the formula execution at ``index`` in the traceback list.
    By default, ``index`` is -1, so the local variables
    of the last formula execution in which the error is raised, are returned.

    If the last formula execution is sucessful, i.e. the traceback list is
    empty, then returns :obj:`None`.

    Args:
        index(optional): The position of the formula exectuion in the traceback list.

    Example:

        .. code-block:: python

            >>> import modelx as mx

            >>> @mx.defcells
            ... def foo(x):
            ...     a = 1
            ...     return bar(x) + a

            >>> @mx.defcells
            ... def bar(y):
            ...     b = 2
            ...     return 2 * y / 0  # raises ZeroDivisionError

            >>> foo(1)
            modelx.core.errors.FormulaError: Error raised during formula execution
            ZeroDivisionError: division by zero
            Formula traceback:
            0: Model1.Space1.foo(x=1), line 3
            1: Model1.Space1.bar(y=1), line 3
            Formula source:
            def bar(y):
                b = 2
                return 2 * y / 0 #  raise ZeroDivizion

            >>> mx.trace_locals()
            {'y': 1, 'b': 2}

            >>> mx.trace_locals(-2)
            {'x': 1, 'a': 1}

    .. versionadded: 0.21.0

    .. seealso:: :func:`get_traceback`

    """
    if _system.executor.errorstack:
        return _system.executor.errorstack.get_traceback(show_locals=True)[index][2]
    else:
        return None


def use_formula_error(use=None):
    """Specifies whether to replace error raised during formula execution

    By default, modelx traps errors raised during formula execution,
    and raise ``FormulaError`` instead. :func:`get_formula_error` can be used
    to get the original errors.
    You can change the behaviour by passing ``False`` to this function,
    so that the original errors are raised.
    If no argument is given, returns the current setting.
    """
    if use is not None:
        _system.executor.is_formula_error_used = bool(use)

    return _system.executor.is_formula_error_used


def handle_formula_error(handle=None):
    """Specifies whether to raise FormulaError

    If :obj:`True` is given to ``handle``,
    modelx does not raise FormulaError, but instead output the error message to stderr.
    If :obj:`False` is given to ``handle``,
    modelx raises FormulaError, which is the default behaviour.

    If no ``handle`` is given, i.e. ``handle`` is :obj:`None`,
    just returns, the current setting.

    Args:
        handle(:obj:`bool`, optional): Whether to handle FormulaError

    .. versionadded:: 0.22.0
    """
    if handle is not None:
        _system.executor.is_formula_error_handled = bool(handle)

    return _system.executor.is_formula_error_handled


def export_model(model, path, use_slots=True, locked_spaces=None,
                 use_item_cap=False):
    """Export a given model as a self-contained Python package.

    This function exports the provided ``model`` as a Python package.
    The resulting package is self-contained, meaning it does not require modelx.

    In the resulting package,
    classes are defined to represent the original model and its spaces.
    The cells from the original model are exported
    as methods within these space classes.

    Upon importing the generated package,
    an instance of the model class is created.
    This model can be accessed as ``mx_model``,
    or under the name of the original model within the package's namespace.

    Values of types :obj:`int`, :obj:`str`, and :obj:`float` that are assigned
    to references are output as literals within the package's modules.

    Values associated with PandasData objects are saved in files within the package.
    The metadata from these PandasData objects are output
    as dictionary literals in the *_mx_io.py* module of the package.

    Values not associated with any IOSpec objects
    (except for those of the types listed above) are serialized (pickled)
    and stored in the *_mx_pickled* file within the package.

    **Limitations**

    Not all modelx models can be exported. Current limitations include:

    * Relative references in ItemSpaces are not supported.
      All references within an ItemSpace are bound
      to the same objects their base references point to.

    * Objects associated with IOSpec other than PandasData,
      such as ExcelRange and ModuleData, are not supported.

    * modelx coerces a Cells object without parameters to its value
      when used as an operand of arithmetic operators
      (e.g., ``+``, ``-``, ``*``, ``/``).
      This coercion does not occur in the exported models
      and will be deprecated in future modelx releases.
      Users should ensure that such Cells are called using ``()``
      in the original model's formulas.

    * The formulas are exported as methods whose instance is named
      ``_self``, so a formula can use the name ``self`` freely.
      A formula that binds ``_self`` itself, as a local variable or as
      a parameter of a nested function, hides the instance: the
      exported model then raises :obj:`AttributeError` where modelx
      returns a value. ``_self`` is modelx's own name for the Space.

    **__slots__**

    The generated Space classes declare ``__slots__`` by default. This makes
    the exported model faster and smaller, because CPython stores slotted
    attributes in a fixed-size array and specialises the bytecode that reads
    them. The consequences to be aware of:

    * The attributes are fixed when the model is exported, so an attribute
      that does not exist by then cannot be added at run time. In particular,
      a macro or a formula that assigns a Reference the model does not
      already have raises :obj:`AttributeError` in the exported model.
    * Space objects in the exported model are not weak-referenceable, have no
      ``__dict__``, and cannot be pickled with pickle protocol 0 or 1.
    * The export raises :obj:`ValueError` when a name assigned as an
      attribute of a Space is also defined by the generated class, because
      ``__slots__`` cannot declare it. In practice that is a Cells sharing
      its name with a parameter of its own Space or of an enclosing Space,
      or with a Reference, including a model-level global.

    Pass ``use_slots=False`` in any of these cases to export classes
    without ``__slots__``, as modelx v0.32.0 and earlier does.

    **Deleting ItemSpaces**

    The exported model keeps every ItemSpace that it creates, as modelx
    does. ``del space[args]`` deletes one ItemSpace of a parameterized
    Space, and ``space._mx_clear_items()`` deletes all of them, as
    :meth:`~modelx.core.space.UserSpace.clear_items` does in modelx:

    * An ItemSpace that is asked for again is created and calculated
      again.
    * An ItemSpace object that a script has kept is not changed. It
      keeps its values and still calculates.
    * The values that other Cells have calculated from the deleted
      ItemSpaces are kept, unlike in modelx: the exported model does not
      track which value depends on which.
    * The memory of the deleted ItemSpaces is returned when the garbage
      collector of Python next runs, not at once.
    * On a Space without parameters ``_mx_clear_items()`` does nothing.
      It does not clear the values of any Cells.

    The name starts with ``_mx_`` because the method is on the Space
    object beside the Cells, the References and the Spaces of the model,
    none of which can have a name that starts with an underscore.

    A Space that has a cap, which the option ``use_item_cap`` makes
    possible, discards its oldest ItemSpaces by itself, and both
    ``del space[args]`` and ``space._mx_clear_items()`` work differently
    there: see *A cap on ItemSpaces* below.

    **Free threading**

    The exported model can be used from several threads at once on a
    free-threaded build of Python (3.13 or later built without the GIL,
    such as ``python3.14t``). ItemSpaces are independent of each other, so
    the usual pattern is to give each thread its own range of ItemSpaces,
    for example ``Projection[i]`` for a range of model points. Spaces that
    every thread calls, such as a Space holding input data or assumptions,
    are not safe on their own: two threads that ask for the same Cells
    value before it is cached both calculate it, and a formula whose side
    effects are not thread-safe, such as reading a workbook, can corrupt
    shared state.

    Pass such shared Spaces to ``locked_spaces`` to export them with a lock.
    A locked Space, together with the Spaces below it and its ItemSpaces,
    calculates each Cells value and creates each ItemSpace at most once
    among successful evaluations: a thread that finds a value not yet
    cached takes the lock shared by all the locked Spaces of the model,
    checks the cache again and calculates while the other threads wait. A
    cached value is returned without taking the lock, so the lock costs
    nothing once the value exists. Formulas of locked Spaces never run at
    the same time as each other. The lock is re-entrant, so Cells of locked
    Spaces can call each other and recurse freely. A formula that raises
    leaves no cached value and is run again by the next caller, as in
    modelx. Spaces not listed are exported exactly as before.

    Limitations to keep in mind:

    * Lock the Spaces that several threads share and whose Cells take a
      bounded set of arguments. Do not lock the Space whose ItemSpaces are
      partitioned across the threads, such as ``Projection``: every
      calculation in a locked Space waits for the one lock, and a lock that
      several threads wait for costs microseconds per calculation, not
      nanoseconds. Before starting the threads, run one ItemSpace per
      distinct set of shared inputs single-threaded, so that the shared
      values are already cached.
    * A formula of a locked Space must not wait for another thread that
      needs a Cells of a locked Space, for example by joining a thread or
      a thread pool inside the formula. It would deadlock. Keep the threads
      in the script that drives the model.
    * Cells whose ``is_cached`` is :obj:`False` are not locked. They run
      under the lock only while called from a locked Cells.
    * ``del space[args]`` on an ItemSpace is not safe while other threads
      call that Space, as before, and neither is
      ``space._mx_clear_items()``. On a Space that has a cap both are
      safe, because each thread then has its own ItemSpaces.
    * A locked Space below a parameterized Space that is not locked is
      copied into each of its ItemSpaces, and each copy calculates its
      Cells once. The export warns about such lists.
    * Space objects of a model exported with ``locked_spaces`` hold a
      :class:`threading.RLock` and cannot be pickled or deep-copied.
    * On a build of Python with the GIL, the lock still guarantees that
      each value is calculated once, at the same cost.
    * Only the exported package supports threads. The modelx model it was
      exported from does not.
    * A package that has not declared itself free-threading compatible
      re-enables the GIL when imported, with a warning. pandas 2 is one;
      run Python with the environment variable ``PYTHON_GIL=0`` to keep the
      GIL disabled in that case.
    * Compiling a model exported with ``locked_spaces`` requires
      `modelx-cython`_ v0.1.0 or later.

    **A cap on ItemSpaces**

    A run over many model points asks a parameterized Space for one
    ItemSpace after another, such as ``Projection[i]`` for each model
    point ``i``, and the exported model keeps every one of them. Pass
    ``use_item_cap=True`` to export the model with the code of a *cap*,
    a limit on the number of ItemSpaces that a Space holds. At its cap
    a Space creates no object for the next ItemSpace: it empties the
    object of its oldest one and gives that object the new arguments.
    The memory of the run then stays within the cap, and no object is
    created and released for each model point.

    The cap is a setting of the run, not of the export, and a Space has
    none until a script sets one::

        from BasicTerm_SC_nomx import mx_model as m

        m.Projection._mx_set_item_cap(1)    # before any calculation
        total = 0
        for i in range(10000):
            total += m.Projection[i].pv_net_cf()

    A Space without a cap works as it does in a model exported without
    the option. The members that a script uses are on every Space of
    every exported model, so a script written for a cap runs on any
    export up to where it sets one:

    * ``space._mx_set_item_cap(cap)`` sets the cap of a parameterized
      Space, a positive integer, and :obj:`None` removes it. Any other
      value raises :obj:`ValueError`. ``space._mx_item_cap`` reads the
      cap.
    * ``space._mx_set_item_order(order)`` sets the ordering check that
      is described below, and ``space._mx_item_order`` reads it.
    * ``space._mx_clear_items()`` deletes the ItemSpaces of the Space.

    On a Space that has no cap to set, ``_mx_item_cap`` is :obj:`None`,
    ``_mx_item_order`` is :obj:`False`, and the two methods that set
    them raise :obj:`RuntimeError`. That is so for a Space without
    parameters, for a locked Space, and for every Space of a model
    exported without the option.

    Under a cap:

    * Each thread has its own ItemSpaces of the Space, up to the cap,
      and ``space[args]`` finds only those of the thread that calls it.
      Two threads that ask for the same arguments each create and
      calculate an ItemSpace, so a script gives each set of arguments
      to one thread.
    * When a thread holds as many ItemSpaces as the cap, arguments that
      it does not hold take the object of the ItemSpace that the thread
      created first. The values in that object are cleared, and its
      ItemSpace is *discarded*. It is the oldest that goes, not the one
      that was used least recently.
    * The child Spaces of an ItemSpace are part of it, at any depth.
      When its object is given other arguments, its child Spaces are
      cleared and get those arguments with it.
    * ``space[args]`` returns a *handle* of the ItemSpace, not the
      object itself, which the next arguments may be given. A handle
      has the Cells of the Space as its methods, and reads the
      parameters and the References from the ItemSpace, so
      ``Projection[i].pv_net_cf()`` works as before. Once its ItemSpace
      is discarded, a handle raises ``ItemDiscardedError`` where the
      object would answer for other arguments. A handle is an object of
      a class of its own. It cannot be asked for an ItemSpace, so
      ``Projection[1][5]`` raises :obj:`TypeError`, and it takes no
      assignment.
    * A child Space that is read from a handle is a handle as well, at
      any depth: ``Projection[i].Assumptions`` raises
      ``ItemDiscardedError`` once ``Projection[i]`` is discarded, where
      the object of the child Space would answer for other arguments.
      Its ``_parent`` is the handle it was read from. A Reference that
      refers to a Space of the same ItemSpace, such as a short name for
      a child Space, is read from a handle as the handle of that Space,
      and one that refers to a Cells of it as the method of a handle.
    * A discarded ItemSpace that is asked for again would be calculated
      again from the start, without notice. So the order of the
      requests is checked: a thread asks for the ItemSpaces of a Space
      in one direction, upwards or downwards, whichever way its first
      step goes. Arguments that the thread does not hold, and that do
      not lie beyond those of the ItemSpace it created last, raise
      ``ItemDiscardedError``. The check cannot tell an ItemSpace that
      was discarded from one that was skipped: after ``Projection[1]``,
      ``Projection[2]`` and ``Projection[10]``, ``Projection[5]``
      raises as well.
    * So each ItemSpace has to give everything in one visit. A total
      that goes over the model points again for each period, such as
      ``sum(Projection[i].net_cf(t) for i in points)`` for each ``t``,
      asks for every ItemSpace once for each period. Sum a Cells that
      returns all the values of a model point, or set a cap that holds
      all the model points of such a total.
    * While a Cells that is called through a handle is being
      calculated, its ItemSpace is in use and cannot be discarded. A
      request that would discard it raises ``ItemInUseError``. A
      formula of one ItemSpace that reads other ItemSpaces of the same
      Space therefore needs a cap that holds them all. A Cells of a
      child Space that is called through its handle marks the ItemSpace
      in the same way.
    * ``del space[args]`` does nothing, for any arguments. A script that
      deletes each ItemSpace after use runs unchanged, and the Space
      still holds up to its cap. ``del`` does not make an ItemSpace
      calculate again there: ``space._mx_clear_items()`` does.
    * ``space._mx_clear_items()`` discards every ItemSpace that the
      calling thread holds, and the ordering check starts afresh. It
      raises ``ItemInUseError`` when one of them is in use. The objects
      are released when the garbage collector of Python runs, so a
      script that calls it again and again under a large cap calls
      :func:`gc.collect` after it.

    With several parameters, the ordering check compares the arguments
    as the counters of nested loops, the first parameter being the
    outermost loop, and each parameter runs in the direction of its own
    first step. ``space._mx_set_item_order(order)`` takes:

    * :obj:`True`, the default: every parameter is checked, in the
      order in which the Space has them. ``_mx_item_order`` then reads
      the tuple of their names.
    * A tuple of parameter names, the outermost loop first, such as
      ``("scen", "point_id")`` for ``Projection[point_id, scen]`` in a
      run that has the scenarios as its outer loop. A parameter that is
      left out is not checked: ItemSpaces that differ only in it can be
      asked for in any order, and one that was discarded is calculated
      again.
    * :obj:`False`: no check.

    The arguments of a checked parameter have to be comparable with
    each other: where they are not, the request raises :obj:`TypeError`.
    It is their values that are ordered, not the order in which a table
    lists them.

    The two errors are classes of the ``_mx_sys`` module of the exported
    package, and each package has its own::

        from BasicTerm_SC_nomx._mx_sys import (
            ItemDiscardedError, ItemInUseError)

    ``ItemDiscardedError`` is a :obj:`LookupError`, and
    ``ItemInUseError`` a :obj:`RuntimeError`.

    With threads, the cap is set before they start, and each model
    point is calculated by one thread. Here a pool of four threads
    calculates blocks of 64 model points, and the script adds the
    values in the order of the model points, so the total is the one
    of a loop on one thread::

        from concurrent.futures import ThreadPoolExecutor
        from BasicTerm_SC_nomx import mx_model as m

        proj = m.Projection
        proj._mx_set_item_cap(1)        # one ItemSpace for each thread
        n_points = 10000

        def values(start):              # runs on a thread of the pool
            stop = min(start + 64, n_points)
            return [proj[i].pv_net_cf() for i in range(start, stop)]

        total = 0
        with ThreadPoolExecutor(4) as pool:
            for block in pool.map(values, range(0, n_points, 64)):
                for value in block:
                    total += value

    The model of this script is exported with
    ``use_item_cap=True, locked_spaces=["Data"]``: every thread reads
    ``Data``, and each has its own ItemSpaces of ``Projection``. Each
    thread of the pool takes its blocks in rising order, so the
    ordering check passes.

    Three rules are stated here only. The exported model does not
    check them:

    * Set the cap and the ordering check before any calculation, that
      is, before any Cells is calculated and any ItemSpace is created.
      A later change discards nothing, so a Space can then hold more
      ItemSpaces than its cap.
    * Assign a Reference of a Space only before any calculation. The
      object of an ItemSpace keeps the References that it was created
      with when it is given other arguments.
    * Do not assign a Reference of the model in the exported model.
      Change it in the modelx model, and export again.

    Limitations to keep in mind:

    * A parameterized Space that has another parameterized Space below
      it, at any depth, cannot be exported with the option yet. The
      export raises :obj:`NotImplementedError`, and names the Space.
    * A locked Space, and every Space below it, is exported without the
      code of the cap. It has its ItemSpaces as before, which the
      threads share, and takes no cap. A locked Space below a Space
      that has the code is cleared with its ItemSpace, as any other
      child Space is.
    * A formula that returns its own Space, ``_space``, gives its caller
      the object of the ItemSpace, not a handle, and so does one that
      returns a Space or a Cells of its ItemSpace. Nothing checks such
      an object once the ItemSpace is discarded.
    * The generated code is larger with the option, mostly by the class
      of the handles, which has a method for each Cells of its Space.
      The module of lifelib's ``BasicTerm_SC`` has 1,891 lines with the
      option and 1,268 without it.
    * Choose the smallest cap that the formulas need: 1 for a run that
      finishes each model point before it asks for the next. The memory
      is the cap times the number of threads times the size of an
      ItemSpace, and arguments that a thread does not hold take longer
      as the cap grows.
    * Compiling a model exported with the option requires a
      `modelx-cython`_ later than v0.1.0. It does not compile a model
      in which a Space that has the code of the cap has child Spaces
      yet. In a compiled model a Reference that refers into the same
      ItemSpace is still read from a handle as the object.

    .. _modelx-cython: https://github.com/fumitoh/modelx-cython

    Args:
        model: The Model object to be exported.
        path: The path where the generated Python package will be located.
        use_slots(:obj:`bool`, optional): Whether the generated Space classes
            declare ``__slots__``. Defaults to :obj:`True`.
        locked_spaces(optional): Spaces to export with the lock described
            above, as an iterable of Space names relative to the model
            (``"Parent.Child"`` for a nested Space) or Space objects. Each
            listed Space is locked together with the Spaces below it.
            Defaults to :obj:`None`, which locks no Space.
        use_item_cap(:obj:`bool`, optional): Whether the code of the cap
            described above is generated, for every parameterized Space
            that is not locked. Defaults to :obj:`False`.

    .. seealso:: :meth:`~modelx.core.model.Model.export`
    .. versionadded:: 0.22.0
    .. versionchanged:: 0.33.0
        The ``use_slots`` and ``locked_spaces`` parameters are added, and
        the generated Space classes declare ``__slots__`` by default.
    .. versionchanged:: 0.34.0
        The Spaces of the exported model have ``_mx_clear_items()``, and
        the ``use_item_cap`` parameter is added.
    """
    from ..export.exporter import Exporter
    Exporter(model, path, use_slots=use_slots,
             locked_spaces=locked_spaces,
             use_item_cap=use_item_cap).export()


def _new_cells_keep_source(space, formula):
    """Used by deserializer"""
    return space._impl.spmgr.new_cells(
        space._impl, formula=formula, edit_source=False).interface


def export_members(space: _Space, module='__main__'):
    """Export members of a space to a module's global namespace.

    This function defines global variables in the specified module
    for all static members (spaces, cells, refs) of the given ``space``.

    The global variables are named the same as the member names
    and reference the corresponding member objects.
    By default, the members are exported to the ``__main__`` module,
    making them accessible directly in the main script or interactive shell.

    Args:
        space: The space whose members are to be exported.
        module(str, optional): The name of the module to which
            the members will be exported. Defaults to ``'__main__'``.

    Example:

        .. code-block:: python

            >>> import modelx as mx

            >>> s = m.new_space()   # Create a new model and space

            >>> @mx.defcells
            ... def foo(x):
            ...     return x

            >>> del foo  # Remove foo from __main__

            >>> foo(5)  # Raises NameError: name 'foo' is not defined

            >>> mx.export_members(s) # Export members to __main__

            >>> foo(5)  # Now foo is accessible in __main__
            5
    """
    if not isinstance(space, _Space):
        raise TypeError("space must be a Space object")

    if not isinstance(module, str):
        raise TypeError("module must be a string")

    mod = sys.modules[module]
    for name, member in _itertools.chain(
            space.cells.items(), space.refs.items(), space.spaces.items()):
        setattr(mod, name, member)
