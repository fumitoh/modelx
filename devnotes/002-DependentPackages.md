# Dependent Packages: spymx-kernels and modelx-cython

Two packages maintained in sibling repositories depend on modelx. They use the
public modelx API and, in several places, reach into modelx implementation
details. This document catalogs those dependencies so that future changes to
the modelx specification (public API, private helpers, the export/"nomx"
format, and the serializer) can be checked against them.

The catalog was produced by a full audit of both repositories on 2026-07-19,
with every referenced modelx symbol verified to exist (or not) in the modelx
working copy at the snapshot commit below. Line numbers cited here refer to the
snapshot commits and will drift over time. What was added later says when, and
names the commits that its own locations refer to.

## Snapshot

| Repository | Local path | Version | Commit (HEAD, main) | Commit date | Remote |
|---|---|---|---|---|---|
| modelx (reference) | `../modelx` | 0.31.1 + 15 commits (`v0.31.1-15-gc2e9a1b`) | `c2e9a1b47282fbecb36ac427fdf869379dbdd847` | 2026-07-19 | https://github.com/fumitoh/modelx |
| spymx-kernels | `../spymx-kernels` | 0.3.0 (tag `v0.3.0` = HEAD) | `a59b8a256ba8438555ed04b5120a24accc24f33e` | 2026-07-03 | https://github.com/fumitoh/spymx-kernels |
| modelx-cython | `../modelx-cython` | 0.0.8 + 4 commits (`v0.0.8-4-gfaa65e2`) | `faa65e29768f7d795146a7fa01b1e71b52d3bb08` | 2025-12-13 | https://github.com/fumitoh/modelx-cython |

Risk ratings used below:

- **low** — public, documented API; normal deprecation policy applies.
- **medium** — semi-public: stable in practice, or documented class on an
  internal import path, or a surface deliberately maintained for a dependent
  (e.g. `_get_attrdict` for spyder-modelx) but without a formal guarantee.
- **high** — private implementation detail or codegen convention with no
  contract; a rename or restructure in modelx breaks the dependent silently.

---

## 1. spymx-kernels

Provides the Jupyter/Spyder kernels used by the spyder-modelx plugin.

**How it depends on modelx:**

- modelx is **not declared** in `setup.py` (`install_requires` lists only
  `spyder-kernels>=1.8.1`). It is a runtime-only dependency: every `mx_*` comm
  handler does `import modelx` lazily inside the function body, so the kernel
  starts without modelx and each handler raises `ImportError` if it is absent.
- There are **two parallel kernel implementations** with the same modelx
  surface: `spymx_kernels/console/kernel.py` (current, comm_handler-based, for
  spyder-kernels 3.x) and `spymx_kernels/console/kernel_5.py` (legacy, for
  Spyder 4/5-era frontends, wired live via `start_kernel.py:79`). **Any
  modelx-side change must be propagated to both files**, or Spyder 5 users
  break silently. Line numbers below cite kernel.py; kernel_5.py has the same
  code at shifted lines.
- The repo has no test suite, so breakage from modelx changes will not be
  caught by spymx-kernels CI.

### 1.1 Public API used (risk: low)

All verified present at the snapshot commit.

| modelx symbol | Representative use (kernel.py) | Usage |
|---|---|---|
| `modelx.new_model` | :92 | create model (also `_get_or_create_model` :253) |
| `modelx.read_model` | :99 | load model from frontend-supplied path |
| `modelx.write_model` | :109 | save model; `backup` passed **positionally** (3rd arg) |
| `modelx.zip_model` | :107 | save as zip; 3 positional args |
| `modelx.get_models` | :107 | name→Model dict lookup (6 sites) |
| `modelx.cur_model` | :253 | default/fallback model (4 sites) |
| `modelx.get_object` (incl. `as_proxy=True`) | :118 | resolve dotted fullnames from the frontend (13 sites); the proxy form returns `ReferenceProxy` — a documented contract |
| `Model.new_space` / `UserSpace.new_space(name=, bases=)` | :130 | create space |
| `UserSpace.new_cells(name=, formula=)` | :227 | create cells from formula string |
| `Cells.set_formula` / `UserSpace.set_formula` | :240 | assign new formula |
| `Model.close` | :142 | delete model |
| `Model.cur_space` | :219 | default parent for new cells |
| `Model.__delattr__` / `UserSpace.__delattr__` | :137 | child deletion via `obj.__delattr__(name)` (equivalent to `del parent.name`) |
| `Cells.node` / `BaseSpace.node` (NodeFactory) | :341 | build Node for MxAnalyzer; also eval'd as text `'{expr}.node{argstr}'` (:523) |
| `Node.preds` / `Node.succs` | :361 | fetched via `getattr(node, adjacency_string)` for the dependency tracer |
| `BaseSpace.spaces` / `.cells` / `.refs` | :187 | iterate children in `mx_import_names` |
| `Cells.__contains__` / `Cells.__call__` | :474 | `args in obj` cache check, then `obj(*args)` |
| `Interface.name` / `Interface.parent` | :146, :177 | variable naming; walking out of ItemSpaces |

### 1.2 Private / implementation-detail surface

This is the load-bearing part. The `_get_attrdict` family plus
`Model._get_from_name` / `Model._get_assoc_values` are effectively a **wire
format consumed by spyder-modelx** — the dict schemas they return are parsed
by the frontend in a separate process.

| modelx symbol | Defined at (modelx, snapshot) | Use (kernel.py) | Risk | Notes |
|---|---|---|---|---|
| `modelx.core.mxsys` (system singleton) | `core/system.py:403`, re-exported `core/__init__.py:15` | :86 (`get_modelx()` returns it to callers) | high | private module-level singleton |
| `Interface._get_attrdict(extattrs=, recursive=)` | `core/base.py:683` | :269 (10 call sites) | medium | the core serialization channel to Spyder; underscore-private but deliberately maintained for spyder-modelx (release notes v0.13.1, v0.16.1, v0.30.1) |
| `BaseNode._get_attrdict` | `core/node.py:92` | :342, :362, :384, :525 | medium | kernel consumes the top-level `'value'` key; `extattrs` is ignored at top level (only nested in `'obj'`) |
| `BaseIOSpec._get_attrdict` | `io/baseio.py:462` (overrides in `io/pandasio.py:273`, `io/excelio.py:570`) | :407 | medium | kernel rewrites its `'value'` key |
| `ReferenceProxy._get_attrdict` | `core/reference.py:209` | :411 | medium | adds `'type'`/`'value_type'` |
| **attrdict dict-schema contract** (keys `'value'`, `'formula'`, `'spec'`, `'refs'`, `'valid'` …) | spread across the above | :315-316, :343, :366, :388, :405-411, :527-528 | **high** | undocumented dict schema used as a wire format; has changed before (`'valid'` added v0.30.1, `'refs'` shape changed v0.16.1); only additive discipline keeps it compatible |
| `Model._get_from_name` | `core/model.py:631` | :126, :217 | high | resolves names relative to a model |
| `Model._get_assoc_values` | `core/model.py:663` | :397 (consumes keys `'value'`, `'spec'`, `'refs'` at :405-411) | high | private method **and** private dict schema built from `_impl.valreg` internals |
| `modelx.core.reference.ReferenceProxy` (class import) | `core/reference.py:132` | :170, :333, :466, :496 (isinstance) | medium | class is autoclass-documented, import path is internal |
| `ReferenceProxy.value`; `.name` via `__getattr__` delegation | `core/reference.py:176-179`, `:169-174` | :180-181 | medium | `.name` only works because `__getattr__` forwards Interface properties |
| `modelx.core.base.Interface` (class import) | `core/base.py:347` | :285 etc. (6 imports; only :467, :497 load-bearing) | medium | isinstance dispatch |
| `modelx.core.cells.Interface` (re-export path) | `core/cells.py:19` (incidental import from base) | :419 | high | works only because cells.py happens to import Interface; **any import cleanup in cells.py silently breaks it** — spymx-kernels should import from `modelx.core.base` |
| `modelx.core.space.ItemSpace` | `core/space.py:2158` | :164 import; attribute-chain `mx.core.space.ItemSpace` isinstance at :176 | medium | interface class stayed in space.py after the Phase-8 refactor (import documented as permanent for pickle compat at space.py:2217-2226); the `mx.core.space` attribute chain must keep working |
| `modelx.core.space.BaseSpace` | `core/space.py:71` | :169 import, :190 isinstance | medium | undocumented base class |
| `modelx.core.parent.BaseParent` | `core/parent.py:23` | :166 import (live branch for modelx > 0.19), :186 isinstance | medium | undocumented base class |
| `modelx.io.baseio.BaseIOSpec` | `io/baseio.py:289` | :426 (live branch for modelx >= 0.20) | medium | this class has been renamed twice already (BaseDataClient → BaseDataSpec → BaseIOSpec), demonstrating the path's volatility |
| `Interface.__repr__` / `BaseIOSpec.__repr__` output | `core/base.py:569` | :429 (`_to_sendval` returns `repr(value)`) | medium | repr string is displayed verbatim in Spyder's MxDataViewer; format changes are user-visible |
| pickling protocol: `Interface.__reduce__` / `__getstate__` / `__setstate__` outside serialization | `core/base.py:580-594` | :482, :501-512 (`cloudpickle.dumps` of values that may contain Interface objects, unpickled in the Spyder frontend process) | **high** | `__getstate__` returns `self._impl`, so the **whole `*Impl` object graph must remain cloudpicklable outside a serialization context** |

### 1.3 Version gates and dead code paths

spymx-kernels branches on the modelx version in two places; the legacy
branches reference symbols that no longer exist in current modelx (harmless
because the gates keep them from executing, but they constrain the version
attributes themselves):

- `mx.VERSION > (0, 19)` (kernel.py:165) selects `modelx.core.parent.BaseParent`;
  the else-branch imports `modelx.core.spacecontainer.BaseSpaceContainer`,
  a module **removed** from current modelx. Requires `VERSION` to stay a
  numeric 3-tuple (`modelx/__init__.py:23`).
- `modelx.__version__` parsed as `int` triples (kernel.py:417-426) selects
  `BaseDataClient` (< 0.18, **gone**) / `BaseDataSpec` (< 0.20, **gone**) /
  `BaseIOSpec` (>= 0.20, live). Requires the first three dot-separated
  components of `__version__` to stay numeric (no `0.32.0rc1`-style segment).

### 1.4 File formats

None directly. Model paths from the frontend are passed straight to
`read_model` / `write_model` / `zip_model`; spymx-kernels never parses
`_system.json`, model directories, or exported packages itself.

---

## 2. modelx-cython

The `mx2cy` toolchain: exports a model with `Model.export()`, traces it,
rewrites the generated sources, and compiles them with Cython.

**How it depends on modelx:**

- Declared in `pyproject.toml` `[project].dependencies` as `"modelx"` —
  **unpinned**, no version bounds. README.md:84 documents "modelx v0.23.0+"
  but that floor is not encoded in package metadata. Since almost all coupling
  below targets the exporter's generated code, any modelx release that changes
  the export layout breaks fresh modelx-cython installs immediately.
- The runtime package (`modelx_cython/*.py`) contains **zero
  `import modelx` statements** — modelx is imported only in tests. All runtime
  coupling is **structural**, against the code that `Model.export()`
  (`modelx/export/exporter.py` + `modelx/export/_mx_sys.py`) generates:
  file names, identifier prefixes, generated method names/signatures, module
  globals, and runtime object internals.
- No version checks or fallback code paths exist anywhere in the package —
  it tracks exactly one exporter output shape.

**Since the snapshot** (2027-01-01: modelx `45d4cd2`, which is v0.33.0 + 82
commits, with 0.34.0 in development; modelx-cython `1b62c96`, which is v0.1.0 +
43 commits):

- The README and the installation page of modelx-cython ask for modelx v0.34.0+
  and Python 3.10+, and `requires-python` is `>=3.10`. The dependency on modelx
  is still **unpinned**. `"modelx>=0.34.0"` goes into `pyproject.toml` once
  that version is released, and a comment there says so: until then modelx
  `main` reports 0.33.0, and pip would refuse it
  (devnotes/007-ItemSpaceCapDesign.md, section 12.8, F2).
- The package still imports nothing of modelx outside its tests, and still has
  no version check. It translates only a package that modelx v0.34.0 or later
  exported. On an older one `mx2cy` stops with `KeyError: '_self'`.
- It no longer tracks one output shape. It recognises three optional parts of
  an export by markers in the generated text, and translates a package with or
  without each: `__slots__`, the lock of a locked Space, and the cap code,
  which the last part of section 2.2 is about.

### 2.1 Public API used (tests only; risk: low)

| modelx symbol | Use | Notes |
|---|---|---|
| `modelx.read_model` | `tests/test_samples.py:27, :59`; every sample `assert_cy.py` | |
| `Model.export` | `tests/test_samples.py:27, :59` | documented (versionadded 0.22.0) but docstring flags the feature **experimental**, so output-format churn is nominally fair game — in practice constrained by everything in 2.2 |
| `modelx.get_models` | `tests/test_samples.py:60` | ⚠ the test does `del mx.get_models()[model]` intending to unload the model — but `get_models()` returns a **fresh dict** each call (`core/api.py`, `get_interface_dict` at `core/base.py:21-22`), so the deletion is a silent no-op. Bug on the modelx-cython side; do not "fix" it from the modelx side by making the dict live. |
| `Space.__getitem__` (itemspaces), `Cells.__call__` | sample `assert_cy.py` files | result comparison against compiled models |
| exported top-level names `mx_model` and `<ModelName>` | sample scripts (`benchmark.py`, `sample.py`) | the one **documented** export-layout promise (`export_model` docstring) |
| `Model.export(..., use_item_cap=True)`, also with `locked_spaces` | `tests/test_item_cap.py:132`, `:729`, `tests/test_samples.py:370`, `tests/samples/item_cap/build_model.py:145`; shown in `doc/source/itemcap.md` | added 2027-01-01. The option is public from 0.34.0. From E1 to F2 of devnotes/007 these tests called `modelx.export.exporter.Exporter`, which nothing of modelx-cython calls now |
| `inspect.signature(Model.export)`, with `Model` imported from `modelx.core.model` | `tests/test_item_cap.py:62-64`, `tests/test_samples.py:84-90` | added 2027-01-01. Skips the tests of the cap where `Model.export` has no `use_item_cap`. A public class on an internal import path: **medium** |

### 2.2 Export/"nomx" format couplings (the core of the dependency)

These are all conventions of the code generated by
`modelx/export/exporter.py` and the runtime support module
`modelx/export/_mx_sys.py`. None have a compatibility contract; modelx-cython
mirrors them as string constants and templates. **Treat every item here as a
compatibility checklist when touching `modelx/export/`.**

**The name of the instance (fumitoh/modelx#299):** the methods of every
generated class, the class of the model included, now name their instance
`_self`; the catalog below was written when it was `self`, so read `self` in
the generated text it quotes as `_self`. On the modelx-cython side the name is
the constant `MX_SELF` in `consts.py`, used by the parser, the tracer, the
transformer and the usage resolver. A modelx-cython whose `MX_SELF` is `"self"`
cannot compile a package exported with `_self`, and one whose `MX_SELF` is
`"_self"` cannot compile an older export, so the two change in step.

| Exporter convention (modelx side, snapshot location) | modelx-cython side | Risk |
|---|---|---|
| Module file names `_mx_model.py`, `_mx_classes.py`, `_mx_sys.py` (exporter.py:43-45, :75) | `consts.py:26-28` (`MX_MODEL_MOD`/`MX_SPACE_MOD`/`MX_SYS_MOD`), ~15 use sites in cli/tracer/transformer | medium |
| Name prefixes `_mx_` / `_m_` / `_c_` / `_f_` / `_v_` / `_has_` (exporter.py:42-48; transformer.py:153) | `consts.py:17-23`; every parser/transformer/config decision keys off these strings; also user-facing spec-file resolution (`config.py:53-72`) | **high** |
| Generated names `_mx_assign_refs`, `_mx_copy_refs`, `BaseModel`, `_v_space_params_<Space>` (exporter.py:323, :383, :387, :361; _mx_sys.py:41) | `consts.py:30-33`; tracing (`tracer.py:344, :419, :437`) and codegen | **high** |
| `_mx_sys.py` class/attribute layout: `BaseMxObject`/`BaseParent`/`BaseModel`/`BaseSpace` with attrs `_mx_spaces`, `_parent`, `_model`, `_name`, `_mx_is_cells_set`, `_mx_cells`, plus exporter-assigned `_space`, `_mx_itemspaces`, `_mx_roots` (_mx_sys.py:14-107; exporter.py:369, :379, :539) | **`modelx_cython/_mx_sys.pxd`** — a hand-written cdef mirror shipped into every compiled model (`cli.py:90-91`). **The single tightest coupling in either repo**: any attribute added/renamed in modelx's `_mx_sys.py` *or* the exporter's `__init__` templates silently desynchronizes compiled models; no automated check exists on either side | **high** |
| `BaseModel._mx_spaces` dict; `_mx_walk()` generator; `BaseSpace._mx_itemspaces` dict (only initialized when the space has a formula, exporter.py:538-539) | `tracer.py:423, :427, :439` walk the exported model tree | high |
| `_mx_model` module contains exactly one `BaseModel` subclass and one singleton (`mx_model = {name} = _c_{name}()`, exporter.py:299-306) | `tracer.py:418-421` discovers the model class/instance by scanning the module `__dict__` | high |
| Formulas renamed `_f_*`; per-class `_mx_assign_refs`; generated `__call__(self, {params})` for parametrized spaces (transformer.py:153; exporter.py:432) | `tracer.py:334-349` (`MxCodeFilter` profiles by filename suffix + name prefix); `transformer.py:548` | high |
| Refs assigned as plain `self.<ref> = <value>` statements inside `_mx_assign_refs`, nothing else non-underscore assigned there (exporter.py:216-230) | `tracer.py:376-379` treats every non-underscore `__dict__` entry of the traced instance as a ref; `parser.py:144-170` parses the method body lexically | high |
| In a generated space `__init__`, the **only** non-underscore `self.<name> = ...` assignments are child-space instantiations (exporter.py:358-381, :587-597) | `parser.py:139-142` infers child spaces from that pattern (TODO at parser.py:140 asks modelx.export to emit an authoritative child-space list instead) | high |
| Cache-priming assignments `self._v_<cells> = {}` / `= None` + `self._has_<cells> = False` in space `__init__` (exporter.py:519-531) | `transformer.py:411-437` (`remove_cache_assigns`) deletes exactly those | high |
| `_mx_copy_refs(self, base, base_root)` — exact parameter names and arity; class header `_c_{name}(_mx_sys.BaseSpace)` (exporter.py:364, :387) | `transformer.py:62-68` (pxd template), `:472-479` (renames the literal name `base`), `:531-534` (typed cast) | high |
| Child-space path `_m_<Parent>._mx_classes._c_<Child>`; package-dir naming `_m_<Space>` derived from class `_c_<Space>` (exporter.py:47, :94-95, :591-593) | `transformer.py:170-175, :374-380`; `builder.py:327-332` | high |
| `_mx_sys.py` copied verbatim to the exported package root (exporter.py:75) | `cli.py:105` makes `<model>/_mx_sys.py` the first Cython compilation unit | medium |
| Every space subpackage contains `_mx_classes.py` and its `__init__.py` imports it (exporter.py:92) | `cli.py:381` (location of 2027-01-02) writes `__init__.pxd` with `from . cimport _mx_classes`. So the `.pxd` files of all the modules of a model are cimported by one name, and Cython, which keeps the files it loads under that name, loses the C declarations that all but one of them need (cython/cython#8330). `transformer.py:190-217` works around it for the type of a memoryview, since fumitoh/modelx-cython#86 (devnotes/007, section 12.9, G3) | medium |
| Traced modules end in `_mx_model` or `_mx_classes` **only** | `cli.py:109` asserts this | high — see the `_mx_macros` gap below |

**Known gap — `_mx_macros`:** modelx commit `e01c237` added a new exported
module kind, `_mx_macros.py` (exporter.py:46, :79-81), imported from the
package `__init__`. modelx-cython predates it and does not know about it. The
`cli.py:109` assert does not fire today only because `MxCodeFilter` never
traces that filename, and the compiled copy carries `_mx_macros` as an
uncompiled plain module — mx2cy with macro-bearing models is untested
territory. Any further new module kinds in the exporter should be checked
against modelx-cython.

**Known break — `__slots__` on the exported Space classes:** modelx v0.33.0
makes `Model.export`/`export_model` declare `__slots__` on every generated
`_c_<Space>` class, and adds `__slots__ = ()` to `BaseMxObject`, `BaseParent`
and `BaseSpace` in `_mx_sys.py` in both modes. `tracer.py:625`
(`for name, val in tr0.arg_vals[MX_SELF].__dict__.items()` in
`MxCallTraceLogger.flush`) reads the traced Space instance's `__dict__` to
discover its refs, and a slotted instance has none, so type tracing fails for
every Space of every model. The generated model class is left unslotted and is
unaffected. Until modelx-cython walks `__slots__` across the MRO as well,
mx2cy input must be exported with `use_slots=False`. Once it is fixed,
`leave_ClassDef` should also strip the `__slots__` assignment where it attaches
`@cy.cclass`: Cython accepts `__slots__` inside a `cdef class` and ignores it
for storage, so it survives as an inert class attribute naming fields that are
unreachable via `getattr`.

#### The cap on ItemSpaces (`use_item_cap`, modelx v0.34.0)

Added on 2027-01-01, and brought up to G3 of devnotes/007 on 2027-01-02. The
locations are those of modelx `10b2457` and modelx-cython `1d0a193`. The design
and its plan are in devnotes/007-ItemSpaceCapDesign.md.

`Model.export(..., use_item_cap=True)` gives the class of each parameterized
Space that is not locked the code of a cap, and a class for its handles
beside it. `_mx_sys.py` has what that code needs in every export, with the
option or without it. modelx-cython has no option for the cap: it translates
the cap code where the exported package has it. What it mirrors of that code:

| Exporter convention (modelx side) | modelx-cython side | Risk |
|---|---|---|
| The marker of a capped class: the assignment `_self._mx_cap = 0` in `__init__` of `_c_<Space>` (exporter.py:81-86, `CAP_ATTRS`). A locked class gets no cap code, so no class has this marker and the lock | `parser.py:433-435` (`capped_classes`), `builder.py:874-884` (`ClassInfo.is_capped`). Everything below hangs on it. A class is taken as locked or as capped, never as both | **high** |
| The attributes of a capped object, and the types of their values: `_mx_gen` and `_mx_cap` integers, `_mx_in_use` a bool, `_mx_tls` `None` or a `threading.local`, `_mx_order` a tuple (exporter.py:70, :81-92: `GEN_ATTR`, `CAP_ATTRS`, `ORDER_ATTR`) | `typedefs.py:76-82` (`CAP_FIELDS`): C fields of the compiled class, `_mx_gen` and `_mx_cap` as `long long`, `_mx_in_use` as `bint`. Python code outside the class cannot reach `_mx_gen`, `_mx_tls` or `_mx_order`, and can read but not set `_mx_in_use` and `_mx_cap` | **high** |
| `_mx_clear(_self)`: its name, and its body, which raises the generation and then repeats the cache assignments of `__init__` (exporter.py:71, :927-931); and that of each class below a capped Space, which repeats the cache assignments alone (`clear_method_below`, exporter.py:937-940) | `parser.py:360-361` (`clear_classes`), `transformer.py:1135-1137`, `:1560-1598` (`_clear_method`): found by its name, in a capped class and, since G3, in any Space class that has it. The cache assignments are replaced by what empties the compiled caches, with `_mx_clear_flags` of `_mx_sys.pxd`, and every other statement stays. Since G3 it is a C method, with a `cpdef` line in the `.pxd` file (`:442-453`, `clear_def`) | **high** |
| The capped `__call__` (exporter.py:805-880): its local variables `_mx_cap`, `_mx_items`, `_mx_root` and `_mx_handle`, and for a Space with one parameter `_mx_way`, `_mx_key` and `_mx_last` | `transformer.py:1161-1165`, `:1304-1361` (`_declare_call_locals`): each is declared with a C type, by its name. The body is compiled as exported, but for the calls of the next row. It reaches `_mx_itemspaces` of the object, a C field, through `_mx_root` | **high** |
| `_mx_assign_params(<object>, <parameters>)` of a capped class (exporter.py:696, :729, :788): its name, and its body, one assignment of a parameter to an attribute of the object after another. Its calls where `__call__` gives an object to another key: `_self._mx_assign_params(_mx_root, <args>)`, and since G1 `_self._mx_assign_params(_mx_root.<path>, <args>)` for each Space below (`tree_reuse_step`, exporter.py:949-951) | Since G3: `parser.py:362-365`, `:370-406` (`_param_assigns`) reads the body, and `transformer.py:1363-1452` (`_assign_params_in_place`) puts its statements in place of each call, on the object that the call names, so that the arguments are set as C fields. A call is found by the name of the method, by `_mx_root` at the start of its first argument, and by a plain name for each parameter after it. Where the body is anything else, or the class of the object has no field for a parameter, the call stays as exported: a change here costs time, and not the values. The method itself is compiled as exported | medium |
| `_mx_clear_items(_self)` of a capped class: its name, and its local variables `_mx_items` and `_mx_handle` (exporter.py:994-1009) | `transformer.py:1139-1145`: found by its name. The two are declared, and the body reaches `_mx_gen` of each object through `_mx_handle` | **high** |
| The class of the handles: `_h_<Space>`, at the top level of the module of `_c_<Space>` (exporter.py:76, :1033-1070); its `__slots__`, `('_mx_root', '_mx_gen', '_mx_key')`; its `__init__`, whose second parameter is the object; `_mx_stale()`; a method for each Cells; `__getattr__`; and since G2 of devnotes/007 (fumitoh/modelx#348) a property for each child Space (`handle_child`, exporter.py:1156-1163) | `parser.py:366-368` (`handle_classes`), `builder.py:926-953` (`handle_name`), `typedefs.py:83-87` (`HANDLE_FIELDS`), `transformer.py:743-746`, `:1477-1558` (`_handle_class`): an extension class, with the three attributes declared in place of `__slots__`, `_mx_root` with the Space class for its type. It gets a property for `_parent`, `_model`, `_name` and each Reference and parameter, which reads `_mx_root` and `_mx_gen` and calls `_mx_stale()`. Since G3 it gets none for a name for which the exported class has a property, so the one that modelx writes for a child Space stays | **high** |
| In `_mx_sys.py`: the class `ThreadItems` with the attributes `held` and `way`, and the function `thread_items(store)` (_mx_sys.py:31-64) | `_mx_sys.pxd:101-114` declares `ThreadItems` an extension class with the two attributes, and `thread_items` a C function that returns one. modelx cannot rename them, add to them or take them out alone. `tests/test_item_cap.py:574` (`test_mx_sys_pxd`) compares the declarations with the exported file | **high** |
| Where a thread keeps what it holds under a cap: `space._mx_tls.items.held` maps each key to a handle, whose `_mx_root` is the ItemSpace (_mx_sys.py:55-64; exporter.py:818-837) | `tracer.py:881-895` (`_itemspaces`): after a sample that sets a cap, the tracer reads the parameters of the Space from the ItemSpaces it finds there | **high** |
| A parameterized Space below a capped Space is refused by `check_item_cap_spaces` (exporter.py:170). A child Space without parameters was too, until G1 of devnotes/007 (fumitoh/modelx#345). Since then the class of each Space below a capped Space gets `_mx_clear()` (`clear_method_below`), and the reuse in `__call__` calls it and `_mx_assign_params` for each of them, as `_mx_root.<path>` (`tree_reuse`). Since G2 (fumitoh/modelx#348) each of those classes has a class of handles beside it too, `_h_<Space>` (`handle_class_below`, exporter.py:1086-1129): its `__slots__` are `('_mx_up', '_mx_space', '_mx_root', '_mx_gen')`, and its `__init__` takes the handle above and the object of the Space, and reads `_mx_root` and `_mx_gen` of that handle | Since G3 of devnotes/007 (fumitoh/modelx-cython#86). `builder.py:1165-1196` (`link_classes`) gives each class the class above it, from the name of its module, `<path>._m_<Space>._mx_classes`. A class below a capped Space is told by that alone (`:900-924`, `cap_root` and `is_below_capped`): it has no marker. Its `_mx_clear()` is rewritten as that of a capped class is. Its class of handles is an extension class, as that of a capped Space is (`typedefs.py:92-97`, `BELOW_HANDLE_FIELDS`; `builder.py:962-1005`, `handle_fields`): the four attributes are declared by their names, `_mx_up` with the class of the handles of the Space above for its type, `_mx_space` with the Space class and `_mx_root` with the capped class, and the two parameters of `__init__` are typed. Python code cannot reach `_mx_up` or `_mx_gen`, and can read but not set the other two. The rest of the class is compiled as exported, the property for each child Space too. A nested ItemSpace has nothing yet: H4 of devnotes/007 follows | **high** |
| The rest of the cap code is compiled as exported: `_mx_new_item`, `_mx_assign_params` as a method, `_mx_copy_params`, `__delitem__`, `_mx_item_cap`, `_mx_set_item_cap`, `_mx_item_order` and `_mx_set_item_order` of a capped class; in `_mx_sys.py` the two errors, the members of the cap on `BaseSpace`, and the functions `item_order`, `item_discarded`, `item_unordered`, `check_item_order`, `item_stale` and `item_in_use` | Nothing mirrors them. Each has to compile under Cython with the declarations above, and to run on the C fields. `tests/test_item_cap.py:340` names those of the class, and the sample `item_cap` (`tests/test_samples.py:260`) runs the compiled model beside the exported one under caps | medium |
| The documentation of the option: the section *A cap on ItemSpaces* of the docstring of `export_model`, and the figures in the release notes of v0.34.0 | `doc/source/itemcap.md` repeats the rules in short, and has the figures of the release notes | low |

**What `_mx_sys.py` has to allow for.** It is compiled as it is into every
compiled model, under `_mx_sys.pxd`. Three things in it are there for that:

- No function of it reads `_mx_gen`, `_mx_tls` or `_mx_order` of a Space.
  They are C fields of a class that `_mx_sys` has no type for, so the cap code
  passes what such a function needs as arguments.
- `held` and `way` of `ThreadItems` are declared `public` for
  `check_item_order()`, which is given a `ThreadItems` without a type.
- `BaseSpace._mx_clear_items()` allows for `_mx_itemspaces` being `None`: in a
  compiled model every Space has the field.

**What a change on the modelx side alone does.** Tried on 2027-01-01 with the
model of `tests/test_item_cap.py`. One name was changed in a copy of the
exported package, which still ran as plain Python each time, and `mx2cy` then
translated and compiled the copy:

| Changed in the export alone | What modelx-cython makes of it |
|---|---|
| `_mx_cap` renamed; `_mx_clear` renamed | The build stops. Cython refuses the cache assignments of the method, which are not rewritten: `Cannot assign None to double` |
| `thread_items` renamed | The build stops: `Non-extern C function 'thread_items' declared but not defined` |
| A capped object gets one more attribute; `_mx_gen` renamed | It builds, and the compiled package cannot be imported: `AttributeError: '..._c_P' object has no attribute ...` |
| `ThreadItems.held` renamed; `ThreadItems` gets one more attribute; a handle gets one more attribute; `_mx_root` renamed; the prefix `_h_` changed | It builds, and runs without a cap. The first request under a cap raises `AttributeError` |
| The local variable `_mx_root` renamed, and the attribute of that name not | It builds, and runs without a cap. Under a cap, the first request that reuses an object raises `AttributeError` |
| `_mx_clear_items` renamed; the local variable `_mx_handle` renamed | It builds, and runs under a cap too, until `_mx_clear_items()` is called under a cap, which raises `AttributeError` |
| The attribute `items` of the `threading.local` renamed | It builds, and runs where the sample sets no cap. Where the sample sets one, the parameters of the Space get no field, and the first request raises `AttributeError`, with a cap or without |
| The local variables `_mx_items`, `_mx_way`, `_mx_key` or `_mx_last` renamed; `_mx_stale` renamed | It builds and runs. Only `_mx_last` shows, in the time of a request for arguments that the thread does not hold: 505 ns for 462 ns |

Tried again on 2027-01-02 for the names of the Spaces below a capped Space,
in the same way, with the model with child Spaces of `tests/test_item_cap.py`
(`build_tree`):

| Changed in the export alone | What modelx-cython makes of it |
|---|---|
| `_mx_up` renamed; `_mx_space` of the handles renamed; a handle of a Space below gets one more attribute | It builds, and runs without a cap. Under a cap a child Space that is read from a handle is **the object itself, with no error**, and a kept one answers for other arguments once its ItemSpace is reused. The constructor of the child handle raises `AttributeError` inside the property of the handle above, and Python answers an `AttributeError` of a property by calling `__getattr__`, which gives the object |
| `_mx_assign_params` renamed; its body given a statement that is not an assignment of a parameter | It builds and runs. The calls stay as exported, and a request that reuses a tree of five Spaces takes 810 ns for 540 ns |

So most of these breaks show neither in the build nor in a run without a cap,
and the first of the second table raises nothing under a cap either: it shows
only in what a child Space read from a handle is. modelx-cython has no check
that the attributes of a class of handles are the ones it declares:
fumitoh/modelx-cython#87 asks for one.
Two things catch them. On the modelx side, a change of the generated cap code
changes `modelx/tests/export/samples/golden_exports_item_cap.json`, which is
the moment to go through this list. On the modelx-cython side, the sample
`item_cap` of its tests runs the compiled model under caps, and reads the child
Spaces through handles that it keeps: with `_mx_up` renamed in its export, its
script stops.

### 2.3 Serializer-format couplings (test fixtures)

- Eleven sample model directories under `modelx_cython/tests/samples/`
  (ref_space, array_size, deep_recursion, duplicated_params, index_range,
  nested_params, no_spec, size_spec_change, various_types,
  varying_integral_types_of_args, varying_types_of_args) are committed
  **modelx-serialized models**: `__init__.py` starts
  `from modelx.serialize.jsonvalues import *`, and `_system.json` pins
  `{"modelx_version": [0,27,0] or [0,28,0], "serializer_version": 6}`.
  Every test calls `mx.read_model` on them, so **dropping serializer-v6 read
  support or changing `modelx.serialize.jsonvalues` breaks the entire
  modelx-cython test suite.** (Per the current deprecation plan, loading
  v4-v7 remains supported; only v2-v3 loading is slated for removal.)
- `test_mx2cy_with_lifelib` (`tests/test_samples.py:26-27`) loads models
  created by `lifelib.create('basiclife', ...)` — i.e., models serialized by
  whatever modelx version the installed lifelib release used. This couples the
  test to modelx's backward serializer-read window covering lifelib's
  published models, independent of any symbol usage.

---

## 3. Checklist for future modelx changes

When changing any of the following in modelx, check the listed dependents:

| If you change… | Check… |
|---|---|
| Any underscore member of Model, the Space classes, Cells, Macro, `ReferenceProxy`, the views, the nodes, `Formula` or the IOSpecs, or the classes in `modelx.core.errors` | `doc/source/reference/toolapi.rst` ("API for tools"). By the owner's rule these underscore members are **public**, for other software (spyder-modelx/spymx-kernels, modelx-bridge, modelx-mcp), not private. A member listed on that page is **frozen** from 0.34.0: its name, signature, return type and documented behaviour change only additively (a new optional keyword parameter, new dict keys), by a bug fix that makes it behave as the page describes, or through the deprecation rule in the next row. Behaviour that the page labels **Known limitation** (a defect, or behaviour a later PR of devnotes/006-ToolAPIDesign.md changes) is not frozen: fix it with a release note, and never pin it in a test. A listed member's kind and signature are also pinned by the golden in `modelx/tests/core/api/test_tool_api_surface.py` (after a permitted change, regenerate it with `python -m modelx.tests.core.api.test_tool_api_surface --write` and call out the diff in the commit message). An unlisted underscore member is still tool API: change it only with a release note. There is no runtime registry and no tool-API version number: tools detect a member with `getattr(type(obj), name, None)` and a behaviour change with `modelx.VERSION`, so record every such change in the release notes. |
| Renaming, re-signing or removing a member listed on `toolapi.rst` | The deprecation rule (toolapi.rst, "Deprecation"): mark the member deprecated on that page and under "Deprecations" in the release notes; using it warns with `ToolAPIDeprecationWarning`, a `UserWarning` subclass that will be added to `modelx.core.errors` for this purpose (it does not exist yet); keep it working, with the warning, for at least two minor releases; remove it only after that, once the released modelx-bridge and modelx-mcp pass their tests without it, and list the removal under "Backward Incompatible Changes". |
| `Interface._get_attrdict` / `BaseNode._get_attrdict` / `BaseIOSpec._get_attrdict` / `ReferenceProxy._get_attrdict`, or any key in the dicts they return | spymx-kernels **and** the spyder-modelx frontend (wire format). Keep changes additive. Both `kernel.py` and `kernel_5.py`. |
| `Model._get_from_name`, `Model._get_assoc_values` (incl. returned dict keys `value`/`spec`/`refs`) | spymx-kernels (both kernel files) |
| `modelx.core.mxsys` name/location; `modelx.core.{base,cells,space,parent,reference}` module layout; class names `Interface`, `BaseSpace`, `BaseParent`, `ItemSpace`, `ReferenceProxy`; `modelx.io.baseio.BaseIOSpec` | spymx-kernels imports these by internal path (isinstance dispatch). Note `modelx.core.cells.Interface` is reached via an incidental import in cells.py. |
| `Interface.__repr__` format; pickling behavior of Interface/`*Impl` objects outside serialization (`Interface.__reduce__`/`__getstate__`) | spymx-kernels (values are cloudpickled to the Spyder frontend; repr strings shown in MxDataViewer) |
| `VERSION` tuple shape or `__version__` string scheme | spymx-kernels version gates (numeric 3-tuple / numeric first three dot-components) |
| **Anything in `modelx/export/`** — file names, `_mx_*`/`_m_`/`_c_`/`_f_`/`_v_`/`_has_` prefixes, `_mx_sys.py` class/attribute layout, generated method names/signatures/bodies, module globals, new module kinds | modelx-cython (`consts.py`, `_mx_sys.pxd`, tracer/parser/transformer/builder/cli). The hand-maintained `_mx_sys.pxd` mirror is the most fragile artifact. |
| **The cap code** that `use_item_cap` generates: the marker `_self._mx_cap = 0`; the names in `CAP_ATTRS`, `ORDER_ATTR`, `GEN_ATTR`, `CLEAR_METHOD` and `HANDLE_CLS_PREFIX`; the local variables of the capped `__call__` and of `_mx_clear_items`; the slots and the constructor of the classes of the handles, those of the Spaces below a capped Space included; `_mx_assign_params`, its body and its calls where an object is reused; `ThreadItems`, its attributes, `thread_items()` and the attribute `items` of the `threading.local`; lifting the refusal of a tree | modelx-cython, by the last part of section 2.2: `consts.py`, `typedefs.py` (`CAP_FIELDS`, `HANDLE_FIELDS`, `BELOW_HANDLE_FIELDS`), `_mx_sys.pxd`, parser, builder, transformer and tracer. Try the compiled model **under a cap**: most of these breaks show neither in the build nor in a run without one. Read a child Space from a handle too, and look at its class: a break there raises nothing. A diff in `golden_exports_item_cap.json` is the sign that this row applies |
| The rules of a cap in the docstring of `export_model`, or the figures for the option in the release notes | `doc/source/itemcap.md` of modelx-cython, which repeats both |
| Serializer read-compat window (`serializer_version` dispatch), `modelx.serialize.jsonvalues` | modelx-cython test fixtures (v6) and the lifelib-based test |

**Improvement opportunities noted during the audit** (changes on the
dependents' side, recorded here so they are not lost):

- spymx-kernels: import `Interface` from `modelx.core.base` instead of
  `modelx.core.cells`; modelx should not be left undeclared in `setup.py`.
- modelx-cython: `del mx.get_models()[model]` in `test_samples.py:60` is a
  no-op (should use `Model.close()`); the `modelx` dependency in
  `pyproject.toml` should carry version bounds; `parser.py:140` TODO asks
  modelx.export to emit an authoritative child-space list, which would remove
  the most fragile parsing heuristic.
- modelx-cython, added 2027-01-01: `mx2cy` could refuse a package that an
  older modelx exported with a message of its own, where it stops with
  `KeyError: '_self'` today. The version bound above keeps a user from that
  only where the package was exported by the modelx that is installed.
