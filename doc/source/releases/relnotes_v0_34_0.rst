====================================
modelx v0.34.0 (unreleased)
====================================

This release is in development, and these notes are not complete yet.

To update modelx to the latest version, use the following command::

    >>> pip install modelx --upgrade

Anaconda users should use the ``conda`` command instead::

    >>> conda update modelx


Enhancements
============

* Tools can tell what a value is from the name of its class
  (:ref:`toolapi-kinds`). A tool first checks that
  ``type(v).__module__`` is a str that starts with ``"modelx."``,
  then reads ``type(v).__name__``. The names of twelve classes are
  frozen tool API from this release: ``Model``, ``UserSpace``,
  ``ItemSpace``, ``DynamicSpace``, ``Cells``, ``DynamicCells``,
  ``Macro``, ``ReferenceProxy``, ``DynamicReferenceProxy``,
  ``PandasData``, ``ExcelRange`` and ``ModuleData``, and so is the
  promise that each is defined in a module of the :mod:`modelx` package.
  The module paths are not tool API. The check reads no attribute of
  the object, so it never reaches a user's member of a Model or a Space
  and never runs a formula, and it answers on a deleted object and on
  an object of a closed Model. Measured on CPython 3.11.15, it takes
  about 0.15 µs on a modelx object and 0.12 µs on any other value,
  the call included.

  A class name cannot warn when a tool reads it, so a listed name is
  renamed or split only after it has been marked as deprecated on
  :ref:`toolapi` and in these notes for at least two minor releases
  (:ref:`toolapi-deprecation`).

* modelx has two new classes: :class:`~modelx.core.cells.DynamicCells`,
  a subclass of :class:`~modelx.core.cells.Cells`, and
  :class:`~modelx.core.reference.DynamicReferenceProxy`, a subclass of
  :class:`~modelx.core.reference.ReferenceProxy`.
  A Cells of an :class:`~modelx.core.space.ItemSpace` or of a
  :class:`~modelx.core.space.DynamicSpace` is a DynamicCells,
  and the proxy of a Reference that an ItemSpace makes
  is a DynamicReferenceProxy: an argument of the ItemSpace,
  a Reference that its Space formula returns in ``'refs'``,
  and the ``_self``, ``_space`` and ``_model`` of the ItemSpace and of
  the DynamicSpaces in it.
  Together with ItemSpace and DynamicSpace, the class now tells
  whether an object is one that modelx made for an ItemSpace.
  A Reference of a Space seen through its ItemSpace, and a global
  Reference, keep a ReferenceProxy.

* :meth:`ReferenceProxy._is_derived()
  <modelx.core.reference.ReferenceProxy._is_derived>` is :obj:`True`
  for a Reference that a sub Space inherits from a base Space and has
  not redefined, and :obj:`False` for any other Reference.
  It is :obj:`None` for a proxy that does not stand for a Reference,
  so a tool that asks every proxy in a model gets an answer from each.
  ``_is_derived`` requested in
  :meth:`~modelx.core.model.Model._get_attrdict` now adds a key to
  the records of References, as it did only to those of Cells: on the
  model that modelx's spyder-modelx tests use, 33 Reference records gain
  it, 8 of them :obj:`True`.
  :meth:`ReferenceProxy.is_derived()
  <modelx.core.reference.ReferenceProxy.is_derived>` stays for
  modelx-bridge 0.10, and returns the same.

* Nodes have a ``_get_repr(fullname=True, add_value=False)`` method,
  :meth:`ItemNode._get_repr <modelx.core.node.ItemNode._get_repr>` and
  :meth:`ReferenceNode._get_repr
  <modelx.core.reference.ReferenceNode._get_repr>`.
  It gives the display name of the node's object followed by
  the node's arguments by parameter name, as in
  ``'Model1.Proj[1][5].bar()'`` or
  ``'BasicTerm_S.Projection[2].claims(t=3)'``, so a tool no longer
  formats the arguments itself. With ``add_value=True`` it adds
  ``=`` and the value, which is what ``repr()`` of a node shows.
  ``repr()`` of a node is unchanged, except for the ItemSpace labels
  fixed below: on a model without ItemSpaces, 37 nodes gave the same
  strings as with the code it replaces.

* A Space of a model exported by
  :meth:`Model.export <modelx.core.model.Model.export>` has
  ``_mx_clear_items()``, which deletes every ItemSpace of the Space, as
  :meth:`UserSpace.clear_items<modelx.core.space.UserSpace.clear_items>`
  does in modelx. An exported model could delete its ItemSpaces only one
  at a time, with ``del space[args]``, so a script that ran many of them
  had to remember every key it had asked for.

  * An ItemSpace that is asked for again is created and calculated again,
    and one that the script kept keeps its values.
  * The values that other Cells have calculated from the deleted
    ItemSpaces are kept, unlike in modelx.
  * On a Space without parameters it does nothing.

  The method is in ``_mx_sys.py``, the module that is the same in every
  exported package, so no generated class changes, and a model compiled
  by modelx-cython has it as well. See :func:`~modelx.export_model`.

* :meth:`Model.export <modelx.core.model.Model.export>` and
  :func:`~modelx.export_model` have a new option, ``use_item_cap``.
  It exports the model with the code of a cap on the ItemSpaces of its
  parameterized Spaces, so that a run over many model points takes a
  bounded amount of memory. An exported model keeps every ItemSpace
  that it creates, and a script that asks for ``Projection[i]`` for one
  ``i`` after another had to delete each of them after use. With the
  option, the script sets a cap in the exported model, by
  ``Projection._mx_set_item_cap(n)``:

  * Each thread then holds at most ``n`` ItemSpaces of the Space. For
    the next arguments the object of the oldest one is emptied and used
    again, so no object is created and released for each model point.
  * ``Projection[i]`` returns a handle, which raises
    ``ItemDiscardedError`` once its ItemSpace is discarded, where the
    object would answer for other arguments.
  * A discarded ItemSpace that is asked for again raises
    ``ItemDiscardedError`` too, where it would be calculated again
    without notice: a thread asks for the ItemSpaces of a Space in one
    direction. ``space._mx_set_item_order(order)`` sets which
    parameters are checked, or turns the check off.
  * ``del space[args]`` does nothing under a cap, so a script that
    deletes each ItemSpace after use runs unchanged.
  * The cap is a setting of the run. A Space without one works as it
    does in a model exported without the option, and the option is off
    by default, which leaves the generated code as it was.

  The exported ``BasicTerm_SC`` of lifelib 0.17.5, over 2,000 model
  points on CPython 3.13.18, with ``Projection[i].pv_net_cf()`` for
  each, and the same model compiled by modelx-cython:

  .. list-table::
     :header-rows: 1

     * -
       - Exported, per point
       - Exported, memory held
       - Compiled, per point
       - Compiled, memory held
     * - Without the option, each point deleted after use
       - 940 µs
       -
       - 94 µs
       -
     * - Without the option, no point deleted
       -
       - 373 MB
       -
       - 75.8 MB
     * - A cap of 1
       - 864 µs
       - 0.1 MB
       - 84 µs
       - 0.1 MB
     * - A cap of 10
       - 876 µs
       - 1.9 MB
       - 84 µs
       - 0.5 MB
     * - A cap of 1,000
       - 926 µs
       - 187 MB
       - 96 µs
       - 38.1 MB

  The smallest cap that the formulas need is the one to choose. A
  request for arguments that the thread does not hold takes longer as
  the cap grows: in the compiled model 0.7 µs at a cap of 1, 1.5 µs at
  1,000 and 6.1 µs at 10,000. A Cells that a script calls through a
  handle takes about 30 ns more there than on the object.

  What to keep in mind:

  * The child Spaces of an ItemSpace are reused with it: they are
    cleared and get the new arguments. A child Space that is read from
    a handle is a handle as well, and so is what a Reference refers to
    in the same ItemSpace.
  * A parameterized Space that has another parameterized Space below
    it cannot be exported with the option yet: the export raises
    :obj:`NotImplementedError`.
  * A locked Space is exported without the code of the cap, and takes
    no cap.
  * The cap and the ordering check are set before any calculation.
  * Compiling a model exported with the option requires a modelx-cython
    later than v0.1.0, which does not compile a Space that has the code
    of the cap and child Spaces yet.

  See *A cap on ItemSpaces* in :func:`~modelx.export_model` for the
  members, the rules and a sample for threads.


Backward Incompatible Changes
==============================

* modelx requires Python 3.10 or later, where it allowed Python 3.7
  and later. It is tested on Python 3.10 to 3.14, on Linux, macOS and
  Windows: the tests on Python 3.7 and 3.8 ended with v0.32.0, and
  those on Python 3.9 after v0.33.0, when lifelib 0.17.3 began to
  require Python 3.10. Python 3.9 reached its end of life in October
  2025. ``pip`` on an older Python keeps to modelx v0.33.0.

* modelx is now built from ``pyproject.toml``, and ``setup.py`` is gone.
  Installing modelx with ``pip`` or ``conda`` works as before, and the
  package has the same modules. The change matters to those who build
  modelx from its source or read its metadata:

  * An editable install requires ``pip`` 21.3 or later. The commands of
    ``setup.py``, such as ``python setup.py develop``, are no longer
    available.
  * A build requires setuptools 77.0.3 or later. ``pip`` gets it for the
    build by itself, unless ``--no-build-isolation`` is given.
  * The license is in the metadata as the SPDX expression
    ``LGPL-3.0-only``, in the field ``License-Expression``. It replaces
    the field ``License`` and the license classifier. The home page is
    now in ``Project-URL``, and the name of the author in
    ``Author-email``.

* A Cells of an ItemSpace or of a DynamicSpace is now a
  :class:`~modelx.core.cells.DynamicCells`, and the proxy of a
  Reference that an ItemSpace makes is a
  :class:`~modelx.core.reference.DynamicReferenceProxy`
  (see Enhancements).
  ``isinstance(c, Cells)`` and ``isinstance(r, ReferenceProxy)`` are
  :obj:`True` for them as before, but ``type(c) is Cells`` is
  :obj:`False` for a DynamicCells, and a test of a class name such as
  ``type(c).__name__ == 'Cells'`` misses it: test
  ``in {'Cells', 'DynamicCells'}`` instead.
  ``repr()`` and :attr:`~modelx.core.cells.Cells.info` show the new
  names: ``repr(Proj[1].bar)`` is ``<DynamicCells Model1.Proj[1].bar()>``,
  where it was ``<Cells Model1.Proj[1].bar()>``, the ``.info`` header
  reads ``DynamicCells: Model1.Proj[1].bar()``, and the proxy of the
  argument ``i`` of ``Proj[1]`` is
  ``<DynamicReferenceProxy Model1.Proj[1].i>``.
  The ``'type'`` of the dicts of ``_get_attrdict`` and ``_baseattrs``
  stays ``'Cells'`` and ``'Reference'``, so spyder-modelx shows them as
  before. The ``'value_type'`` of a Reference whose value is a Cells of
  an ItemSpace is the class name of the value, now ``'DynamicCells'``.

* ``_is_dynamic()``, ``_is_static()`` and ``_is_root()`` are removed
  from :class:`~modelx.core.space.UserSpace`,
  :class:`~modelx.core.space.ItemSpace` and
  :class:`~modelx.core.space.DynamicSpace`. Nothing in modelx called
  them, nor did spyder-modelx, spymx-kernels 0.4.0, modelx-bridge 0.10.0
  or modelx-mcp 0.1.0.
  The class of the Space gives each answer, after the module check of
  :ref:`toolapi-kinds`, and this works on modelx 0.33 too:

  * ``s._is_dynamic()``: ``type(s).__name__ in ('ItemSpace', 'DynamicSpace')``;
  * ``s._is_static()``: ``type(s).__name__ == 'UserSpace'``;
  * ``s._is_root()``: ``type(s).__name__ == 'ItemSpace'``.

  On every Space that has not been deleted, these give what the methods
  returned. A deleted Space still answers by its class, where
  ``_is_dynamic()`` raised
  :class:`~modelx.core.errors.DeletedObjectError`.

* ``(key, value) in cells.items()`` reads only the stored values of the
  Cells, as :meth:`Cells.items<modelx.core.cells.Cells.items>` itself does.
  It is :obj:`False` when no value is stored for ``key``; it used to run
  the formula for ``key``, store the value and compare it. Like
  ``key in cells``, it no longer applies default arguments: for a Cells
  ``g(t, k=1)`` that returns ``(t, k)`` and holds ``g(1)``,
  ``((1,), (1, 1)) in g.items()`` used to be :obj:`True` and is now
  :obj:`False`, while ``((1, 1), (1, 1)) in g.items()`` is :obj:`True`
  as before.

* No parameter of a Cells formula or of a Space formula may start with an
  underscore (:ref:`formula-parameter-names`).
  modelx raises :obj:`ValueError`, naming the parameter and the Cells or the
  Space, wherever a Cells or a Space is given such a formula:
  ``new_cells``, :func:`~modelx.defcells`, ``new_cells_from_module``,
  ``new_space(formula=...)``, the ``formula`` property and ``set_formula``
  of a Cells and of a Space, the ``parameters`` property of a Space, and
  ``reload``. Every kind of parameter is checked: positional, keyword-only,
  ``*args`` and ``**kwargs``. These routes accepted such a parameter without
  a warning.
  :func:`~modelx.read_model` raises the same error for a model saved with
  such a parameter, and leaves no model behind. Rename the parameter in the
  files of the model, which are Python source.
  Macros are not affected.

  :meth:`Model.export <modelx.core.model.Model.export>` generates names that
  start with an underscore beside the parameters, as attributes and methods
  of the Space classes and as local variables of their methods.
  A parameter with such a name could break the exported model after a
  successful export. For example, with a Space parameter named
  ``_mx_roots`` the exported model raised :obj:`AttributeError` where
  modelx returned a value, with one named ``_mx_space`` the exported
  package raised :obj:`SyntaxError` when it was imported, and one named
  ``_mx_base`` held a Space object in place of the argument.
  The exporter no longer checks the names of parameters itself: it refused a
  Space parameter named ``_mx_lock`` in a locked Space and, under
  ``use_slots=True``, one named after a member of ``_mx_sys.BaseSpace``
  (:doc:`relnotes_v0_33_0`).
  No model of lifelib 0.17.5, and no sample model in the tests of modelx,
  has such a parameter.

* No Reference of a Model may start with an underscore
  (:ref:`reference-names`).
  ``model._x = value`` raises :obj:`ValueError`, as ``space._x = value``
  does, and :meth:`Model.new_pandas <modelx.core.model.Model.new_pandas>`,
  :meth:`~modelx.core.model.Model.new_module` and
  :meth:`~modelx.core.model.Model.new_excel_range` raise :obj:`KeyError`
  for such a name, as they do on a Space.
  A Model accepted such a name without a warning, ``__builtins__``
  included: ``model.__builtins__ = value`` replaced the ``__builtins__``
  that modelx itself keeps among the References of the Model.

  Such a Reference worked only in the model that it was set on.
  No version of :func:`~modelx.write_model` saved it, so a formula that
  read it raised :obj:`NameError` in the model read back.
  :meth:`Model.export <modelx.core.model.Model.export>` left it out too,
  so the formula raised :obj:`AttributeError` in the exported model,
  or read the attribute that the exporter generates under that name:
  with ``model._mx_cells = 7``, a formula ``return _mx_cells`` returned
  7 in modelx and a dictionary of the exported Space in the exported model.

  No saved model holds such a Reference, so every saved model is read as
  before. :func:`~modelx.read_model` raises the same :obj:`ValueError`
  for a model whose files were edited to hold one, and leaves no model
  behind.
  The ``refs`` parameter of ``new_space`` and the ``'refs'`` that a Space
  formula returns still accept such a name
  (see the known limitation under :ref:`toolapi-underscore`).

* The methods that :meth:`Model.export <modelx.core.model.Model.export>`
  generates name their instance ``_self``, where they named it ``self``
  (see Bug Fixes). The text of every generated class changes with it,
  the class of the Model included. The values are the same.

  * A tool that reads the generated source has to follow the name.
    modelx-cython does: a version that looks for ``self`` cannot compile
    a package exported by this version of modelx, so update modelx-cython
    together with modelx.
  * A formula that binds ``_self`` itself, as a local variable or as a
    parameter of a nested function, now hides the instance in the
    exported model, as one that bound ``self`` did: the exported model
    raises :obj:`AttributeError` where modelx returns a value.
    ``_self`` is modelx's own name for the Space in a formula.
  * With ``use_slots=False`` the generated classes declare no
    ``__slots__``, as before, but their text is no longer the one that
    modelx v0.32.0 generates.
  * The methods that cache the values of a Cells keep a value in a local
    variable named ``_mx_val``, where it was ``val`` (see Bug Fixes).
    modelx-cython writes these methods itself for the compiled model,
    which needs the same change there.


Bug Fixes
============

* A formula that uses the name ``self`` no longer breaks the exported
  model. :meth:`Model.export <modelx.core.model.Model.export>` turns each
  formula into a method, and it named the instance of that method
  ``self``:

  * With a parameter named ``self``, of a Cells or of a Space, the
    generated method was ``def f(self, self)``. The exported package
    raised :obj:`SyntaxError` when it was imported, so the whole model
    was lost, not only that Cells.
  * A local variable named ``self``, or a parameter of a nested function
    with that name, hid the instance, and the exported model raised
    :obj:`AttributeError` where modelx returned a value.

  The instance is now named ``_self``, which no parameter can be
  (:ref:`formula-parameter-names`).
  A formula that reads ``_self``, modelx's own name for the Space, works
  in the exported model too; it raised :obj:`AttributeError`.
  A Reference or a Cells named ``self`` worked before and still does.

* A Cells with a parameter named ``val`` no longer returns wrong values
  in the exported model. The method that
  :meth:`Model.export <modelx.core.model.Model.export>` generates to
  cache the values of a Cells kept the result of the formula in a local
  variable named ``val`` before it stored it. With a parameter of that
  name the result replaced the argument, and was stored under itself:

  * A call whose argument equalled an earlier result returned that
    result, with no error. For ``lambda val: 2 * val`` asked for 1, 2
    and 4, the exported model returned 2, 2 and 8, where modelx returns
    2, 4 and 8.
  * Nothing was cached under the argument, so the formula ran again at
    every call.

  The variable is now named ``_mx_val``, which no parameter can be
  (:ref:`formula-parameter-names`).
  A Cells without parameters, and a parameter of a Space named ``val``,
  were not affected.

* A Space that is given a new formula, by its ``formula`` or ``parameters``
  property or by ``set_formula``, keeps its formula and its ItemSpaces when
  the new formula fails to parse or is refused. It was left without a
  formula, because the old formula and its ItemSpaces were deleted before
  the new formula was made.

* :meth:`Cells.values<modelx.core.cells.Cells.values>` and
  :meth:`Cells.items<modelx.core.cells.Cells.items>` now return the stored
  values of a Cells with one parameter whose argument is a tuple, and of a
  Cells with ``*args`` after another parameter.
  They used to look each key up again as ``cells[key]``, which reads a
  tuple as the tuple of all the arguments. For a Cells ``h(x)``, with
  ``h((1, 2))`` stored they raised :obj:`TypeError`; with ``h((1,))``
  stored they returned the value of ``h(1)`` in its place, or, when
  ``h(1)`` was not stored, ran its formula, stored the value and raised
  :obj:`RuntimeError`. For a Cells ``f(a, *args)``, they ran the formula
  and raised :obj:`RuntimeError` whatever the arguments.
  Each value is now read by the key it is stored under, which also makes
  ``values()`` about 40% and ``items()`` about 30% faster: 53 ms instead
  of 95 ms for ``list(h.values())`` over 100,000 values.
  ``values()`` and ``items()`` return ``CellsValuesView`` and
  ``CellsItemsView`` objects, which are instances of
  :class:`collections.abc.ValuesView` and
  :class:`collections.abc.ItemsView`.

  ``key in cells``, ``cells[key]``, ``cells.get(key)`` and
  ``dict(cells)`` still read a tuple key as the tuple of all the
  arguments; see :ref:`cells-value-operations`.

* An ItemSpace now shows its arguments in its display string whatever
  ``add_params`` is, and an ItemSpace of an ItemSpace shows the
  arguments of its parent item, so
  ``_get_repr(fullname=True, add_params=False)`` is the display name of
  every object and no ``__SpaceN`` name shows in it
  (:ref:`toolapi-identity`). For ``Proj`` with the formula
  ``lambda i: None`` and a child Space ``Child`` with a formula:

  * ``Proj[1]._get_repr(fullname=True, add_params=False)`` was
    ``'Model1.__Space1'`` and is ``'Model1.Proj[1]'``;
  * ``Proj[1][5]._get_repr(fullname=True)`` was
    ``'Model1.__Space1[5]'`` and is ``'Model1.Proj[1][5]'``, and with
    ``add_params=False`` it was ``'Model1.__Space2'``, which left out
    ``Proj[1]``;
  * ``Proj[1].Child[2]._get_repr(fullname=True, add_params=False)`` was
    ``'Model1.Proj[1].__Space1'`` and is ``'Model1.Proj[1].Child[2]'``.

  The same strings show in ``repr()``, as in
  ``<DynamicCells Model1.Proj[1][5].bar()>``, where it was
  ``<Cells Model1.__Space1[5].bar()>``, in the ``.info`` header, in the
  ``'repr'`` and ``'repr_parent'`` keys of the dicts of
  ``_get_attrdict`` and ``_baseattrs``, in the ``repr()`` of nodes, and
  in the ``_input_log.txt`` that ``write_model(..., log_input=True)``
  writes. The names that identify objects, ``_name``, ``_idstr`` and
  ``_evalrepr``, are unchanged.

* ``_direct_bases`` of an ItemSpace or a DynamicSpace now lists its one
  base, the UserSpace whose members it has, as ``bases`` does
  (:ref:`toolapi-inheritance`). It named Spaces that are not its bases:
  for ``P`` with the bases ``Base1`` and ``Base2`` and a child Space
  ``Child``, ``P[1]._direct_bases`` and ``P[1].Child._direct_bases``
  both gave ``[Base1, Base2]``, and with another Space ``S(B)`` in the
  model they gave ``[Base1, B, Base2]``. They now give ``[P]`` and
  ``[P.Child]``. The inheritance graph took the internal name of a
  dynamic Space, such as ``'P.__Space1'``, which is not in the graph,
  for the names of its characters, so the bases came from the Spaces
  named ``P`` and ``S``.

* The names in ``extattrs`` of ``_get_attrdict`` are now looked up on
  the class of each object, never on the object itself
  (:ref:`toolapi-wire`). On a Model or a Space, a name that its class
  does not define reached the user's member of that name, if there was
  one, such as a Reference, a Cells or a Space, and called it when it
  was callable. On a model with global References named ``__len__``,
  ``_is_derived``, ``formula`` and ``parameters``, a Space Reference and
  a Cells named ``argvalues``, and a Space formula returning a
  Reference named ``_is_derived``, the names that spyder-modelx requests
  for its tree called those user functions 20 times in one walk, and
  those for its Properties pane called the Model's ``formula`` and
  ``parameters`` globals; they now call none, and the only keys left
  out are those whose values came from those members.
  (A Model no longer takes the first two of these names for a global
  Reference; see Backward Incompatible Changes.)
  On five lifelib models, the dicts are the same as before.
  A property whose value is callable, such as the ``value`` of a proxy
  of a Reference to a function, is no longer called.

* The dicts of the ``refs`` view of an ItemSpace no longer raise for
  a Reference that the Space formula returns under a key that is not a
  str, as in ``lambda i: {"refs": {1: "one"}}``, which no formula can
  read. ``_get_attrdict`` of the view, of the ItemSpace and of every
  object that has it in its tree, the Model's included, raised
  :obj:`KeyError`, as did ``_baseattrs`` of the view, and the Model's
  ``_baseattrs`` raised :obj:`RuntimeError`; the dicts now leave such
  a key out.
  A global Reference or a returned Reference named ``''`` made them
  raise :obj:`IndexError`; it is now listed.

* ``RefView._baseattrs_private`` no longer raises :obj:`RuntimeError`.
  It gives the ``_baseattrs`` of every Reference in the view, those
  whose names start with an underscore included.

* The ``_get_attrdict`` and ``_baseattrs`` of an
  :class:`~modelx.core.node.ItemNode` with no stored value, of a Cells
  or of a Space, no longer raise :obj:`ValueError`. ``'predslen'``,
  ``'succslen'`` and ``'precedentslen'`` are :obj:`None` there,
  as ``'value'`` already was.

* :meth:`ReferenceProxy.is_derived()
  <modelx.core.reference.ReferenceProxy.is_derived>` returns
  :obj:`None` on a proxy that does not stand for a Reference, as
  ``_is_derived()`` does. Through an ItemSpace or a DynamicSpace in
  one, the proxy of a Reference that refers to the ItemSpace's own
  copy of its value (see :ref:`reference-proxy-identity`), such as
  ``P[1].rel`` for ``P.rel = P.Child`` or ``P[1].Child.up`` for
  ``P.Child.up = P``, made it raise :obj:`AttributeError` when the
  value was a Space, and it returned :obj:`True` when the value was a
  Cells. A Reference to a Space whose name begins with
  the name of the Space, such as ``PX`` for ``P``, made it raise
  :obj:`AttributeError` too. These proxies are known limitations of
  :ref:`toolapi`.

* :func:`copy.copy` of a :class:`~modelx.core.reference.ReferenceProxy`
  works on Python 3.11 and later, and keeps its class. The copy's
  ``value`` raised :obj:`AttributeError`, because from Python 3.11 the
  copy took the state of the proxy from :class:`object`, a tuple,
  where on Python 3.10 it took the Reference.
