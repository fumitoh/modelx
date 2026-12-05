# Capped ItemSpaces: many model points in bounded memory

Design record of a session with the maintainer, 2026-11-29 to 2026-12-05. Self-contained.

**Status:** design only. Nothing here is implemented in modelx or in modelx-cython. Every
figure was measured in the session, most of them on prototypes made by patching exported and
mx2cy-generated code. The prototype scripts lived in the session's scratchpad and are not in
the repository, so section 6 reproduces the code that matters.

**Repos at the time:** modelx `fec516d` (`main`, 0.33.0 in development), modelx-cython
`d22426f` (`main`), lifelib 0.17.5.
**Interpreters:** CPython 3.13.18 with Cython 3.3.2, numpy 2.5.3 and pandas 3.0.5; CPython
3.14.10 free-threaded for the thread tests. Linux, 4 virtual CPUs.
**Origin:** fumitoh/modelx#276. Related: fumitoh/modelx#290 (the `collect` proposal, section 9)
and fumitoh/modelx#297 (section 5.9).

Section 4 lists the decisions and says which the maintainer made and which are proposals that
the measurements support but that are not confirmed yet. Section 12 lists what is open and
what was not tested.

---

## 1. Why

modelx keeps every value it calculates, as a spreadsheet does. For a run over many model points
that causes two memory problems:

1. The whole model point table is loaded before the run.
2. One projection ItemSpace is created per model point, and all of its values are kept.

They matter most for the exported model and its compiled version, which are the ones meant for
production runs.

What a kept model point costs today, on lifelib `BasicTerm_SC` (39 Cells in `Projection`, up to
241 monthly steps, 10,000 model points):

| Backend | Kept per model point | Time per point |
| --- | ---: | ---: |
| live modelx | 3.5 MB | 42 ms |
| exported package | 199 KB | 1.06 ms |
| compiled (mx2cy) | 49 KB | 0.11 ms |

- In live modelx about three quarters of the memory is the networkx dependency graph (3,203
  nodes and 7,525 edges per model point).
- The compiled figure is 17 Cells of `t` × 241 × (8-byte value + 4-byte flag); the object is
  49,728 bytes. One million points kept this way need about 49 GB.

Two properties of the generated code shape the design:

- **Deleting relies on the garbage collector.** `del Projection[i]` frees nothing until the
  cyclic collector runs: with `gc.disable()` the memory grew exactly as if nothing had been
  deleted (+1,941 MB exported, +474 MB compiled, for 10,000 points). Every exported Space
  refers to itself (`self._space = self` in `SpaceTranslator.class_template`), and an ItemSpace
  is appended to its own `_mx_roots` (`itemspace_methods`).
- **Inputs are loaded whole, at import.** The exported package parses every bundled file when
  it is imported (`BaseModel._mx_load_io` in `modelx/export/_mx_sys.py`), and only as a
  complete Excel or CSV file through pandas (`MiniPandasData._read_pandas`).

## 2. Vocabulary

| Term | Meaning in this note |
| --- | --- |
| cap | The largest number of ItemSpaces of one parameterized Space that a thread holds at a time. |
| held | An ItemSpace is held while `Space[args]` finds it. |
| discard | Forget that an ItemSpace holds given arguments: remove it from the lookup table. Its memory and values are untouched. |
| clear | Wipe the calculated values of an ItemSpace (reset the "has a value" flags of its Cells, drop cached Python objects). |
| rebind | Assign new arguments to an ItemSpace. |
| reuse | Discard, clear and rebind an existing ItemSpace instead of creating a new one. |
| handle | The small object that `Space[args]` returns for a capped Space. It stands for one ItemSpace bound to one set of arguments. |
| ordering check | The rule that turns "asked for a discarded ItemSpace" into an error (section 5.3). |
| outer / nested ItemSpace | `Projection[i]` and `Projection[i].InnerProj[t0]`. |
| child Space | A Space without parameters below an ItemSpace, such as `Projection[i].Assumptions`. |

## 3. The design in brief

A parameterized Space gets a cap.

| Cap | Meaning |
| --- | --- |
| `None` | No limit. Today's behaviour, on today's code path. |
| `1` | One ItemSpace per thread, reused for each new model point (a "stream"). |
| `K` | The `K` most recently created ItemSpaces are held, per thread. |

The cap is a setting of the run. It is chosen on the exported or compiled model at run time
(section 7) and is not part of the model.

When a thread asks for an ItemSpace it does not hold and the cap is reached, the oldest one it
holds is discarded, cleared and rebound to the new arguments. No memory is allocated after the
first `K`. Asking again for a discarded ItemSpace raises an error.

Formulas do not change, and no member is added to the user's namespace of a Space. An aggregate
is an ordinary Cells:

```python
def total_cf():                       # in a Space that refers to Projection
    tot = np.zeros((5, 241))
    for i in range(n_points):
        tot += Projection[i].cashflows()
    return tot
```

End to end on the compiled prototype of `BasicTerm_SC`, with cap 1, the checked handle, the
ordering check, this aggregate, and the model point columns memory-mapped: 1,000,000 model
points in 92.3 s on one thread, one ItemSpace held, process at 143 MB, no growth of the
process's own memory during the run. The total equals the unmodified compiled model's to 3e-14.

## 4. Decisions

"Maintainer" means the maintainer chose it in the session. "Proposed" means it was recommended
with the measurements in section 11 and not objected to, but not explicitly confirmed.

| # | Decision | Choice | Status |
| --- | --- | --- | --- |
| 1 | How memory is bounded | A setting of the run, not a new operation in formulas. No `collect` (section 9). | Maintainer |
| 2 | The setting | A cap per parameterized Space: `None`, `1` or `K` (section 3). | Maintainer |
| 3 | Scope of the cap | Per thread: with N threads, N sets of ItemSpaces. | Maintainer |
| 4 | Asking for a discarded ItemSpace | An error. | Maintainer |
| 5 | When the cap can be chosen | At run time if possible. The prototype does it at run time at no measurable cost. | Maintainer's preference, feasible |
| 6 | Nesting | Nested ItemSpaces, and ItemSpaces that contain nested ItemSpaces, support the cap. | Maintainer |
| 7 | Which ItemSpace is discarded | The oldest created. Not all at once (sections 9, 11.5). | Proposed |
| 8 | How "discarded" is known | The ordering check: keys ascend per thread, compared as tuples of the arguments (section 5.3). | Maintainer (agreed 2026-12-05); the handling of several parameters in 5.3 is proposed |
| 9 | What `Space[args]` returns | A checked handle, generated per Space class (section 5.4). | Proposed |
| 10 | Which thread owns an ItemSpace | The calling thread. Not a table of key ranges (section 5.5). | Proposed |
| 11 | Discarding everything | A separate action for the driving script, not the overflow rule (section 5.8). | Proposed |
| 12 | What reuse does to a tree | The four steps of section 5.9; nested objects are reused even without a cap. | Proposed |
| 13 | Where the generated code is switched on | An export option naming the Spaces that can be capped; the cap itself is set at run time (section 7). | Proposed, to confirm |
| 14 | Backends | Exported and compiled models first. Live modelx later (section 10). | Proposed |
| 15 | Model point input | A typed columnar input, memory-mapped or read in chunks (section 8.3). | Proposed |

## 5. Semantics

### 5.1 What `Space[args]` does

1. Build the key from the arguments with the defaults applied, as today.
2. If the cap is `None`, take today's path.
3. Look the key up among the ItemSpaces the calling thread holds. If found, return its handle.
4. Otherwise:
   1. If the ordering check is on and the key is not above the highest key this thread has
      asked for, raise the "discarded" error (section 5.3 says how keys are compared).
   2. If the thread holds fewer than `K`, create an ItemSpace as today and hold it.
   3. Otherwise take the oldest created one. If it is in use (section 5.4), raise. Discard it,
      clear it and rebind it to the new arguments.
5. Return the handle.

"Oldest created" was chosen over "least recently used" because it costs nothing when the
requested ItemSpace is already held. Least recently used was not measured.

Clearing leaves References and the structure of the ItemSpace alone. This is safe in an
exported model because it has no dependency graph: as long as formulas are deterministic,
dropping a value costs time and never changes a result.

### 5.2 What stays available

The `K` ItemSpaces a thread created most recently. Everything older is discarded.

### 5.3 Asking again for a discarded ItemSpace

The error needs a way to know that a key was held before. Remembering every key costs 562 MB
per 10 million keys, which defeats the purpose. The rule, which the maintainer agreed to, is
about order instead:

> Each thread asks for the ItemSpaces of a capped Space in ascending key order. A key that is
> not held and is not above the highest key the thread has asked for raises.

- With the check on, the error is `Projection[1] is discarded`, in every discarding approach
  that was tried.
- With the check off, the point is calculated again from scratch and the right value is
  returned. This is correct but can be very slow (section 5.6).
- The check cannot tell "discarded" from "never asked for": after asking for 1, 2 and 10,
  asking for 5 raises as well. The message covers both: `InnerProj[0, 0, 0] is discarded or
  was skipped: this thread has moved on to [0, 6, 0]`.
- The check is optional per Space, because some Spaces are not visited in ascending order.
- It is kept per thread. It starts again when everything is discarded (section 5.8) and, for a
  nested Space, when the enclosing ItemSpace is reused.
- To look at one point after a run, set the cap of that Space back to `None`, or discard
  everything.

**How keys are ordered when a Space has several parameters.**

1. **The key** is the tuple of all arguments in the order of the parameters of the Space
   formula, with the defaults applied, as the exporter builds `_mx_key` today.
   `InnerProj[t]` and `InnerProj[t, 0, 0]` are the same key `(t, 0, 0)`. With one parameter
   the key is the argument itself.
2. **By default keys are compared as Python compares tuples**: by the first parameter, then by
   the second where the first are equal, and so on. Each argument is compared with its own
   `<`. Ascending order is therefore the order of nested loops with the first parameter as the
   outermost loop.
3. **The run can name the ordered parameters, most significant first**, per Space. Which
   parameter is the outer loop belongs to the run, not to the model: `Projection[idx, scen_id]`
   driven with the scenarios as the outer loop needs the order `("scen_id", "idx")`.
4. **A parameter left out of that list is not ordered.** ItemSpaces that agree on the ordered
   parameters may then be asked for in any order. To keep the error exact among them, the
   thread remembers the keys it has created for the current values of the ordered parameters,
   and forgets them when those values move on. The memory is one such group of keys. Leaving
   every parameter out would mean remembering every key, which is the 562 MB per 10 million
   keys above.
5. **The arguments of an ordered parameter must be comparable with each other.** If comparing
   them raises `TypeError`, the check reports which Space and arguments, and that parameter
   has to be left out of the order.
6. **The order is that of the argument values**, not the order in which a table lists them.
   Model points identified by an unsorted ID are asked for by position, as `BasicTerm_SC`
   does with `idx`, or with the check off.
7. **Only ascending.** A parameter that the formulas visit backwards needs the check off for
   that Space, or to be left out of the order.

Checked on the logic prototype (section 11.8):

- lifelib's `TradLife_A_EX1` first asks for its ItemSpaces in ascending tuple order, so the
  default works for it: `Projection[idx, scen_id]` as `(0, 1), (1, 1), (2, 1)`, and
  `InnerProj[t0, risk, shock]` as `(0, 0, 0), (0, 1, 0), ... (0, 7, 0), (1, 0, 0)`.
- For `Inner[t0, shock]` driven with `shock` as the outer loop, the default order raises at
  `Inner[0, 1]`; the orders `("shock", "t0")` and `("shock",)` run.

The check in general form, as prototyped (`pos` holds the positions of the ordered parameters,
`partial` says that some parameter is not ordered):

```python
part = tuple(args[p] for p in pos)                  # the ordered arguments of the key asked for
if st.high is not None:
    if part < st.high or (part == st.high and (not partial or key in st.group)):
        raise DiscardedError(...)                   # not held, and not above what was asked for
if st.high is None or part > st.high:
    st.high = part
    st.group = set()                                # the keys remembered for the previous values go
if partial:
    st.group.add(key)
```

### 5.4 The handle

With reuse, `Projection[1]` and `Projection[2]` are the same object. The rule of 5.3 covers
asking for `Projection[1]` again. It does not cover a reference obtained before the move. On
the prototype, each of these returned a wrong value with no error:

| Misuse | Got | Correct |
| --- | ---: | ---: |
| `a = Projection[1]`, then `Projection[2]`, then `a.pv_net_cf()` | 2026.12 | 1181.55 |
| `[Projection[i] for i in range(5)]`, summed afterwards | 1188.47 | 4731.43 |
| A method kept from point 1, called after point 2 | 0.00 | -844.58 |
| A `Projection` formula that asks for another point | 2097.33 | 1228.12 |

So `Space[args]` returns a handle that remembers which arguments it was issued for.

- **Stale use.** Each ItemSpace has a generation number that goes up when it is cleared. The
  handle records the generation and raises when it no longer matches.
- **In use.** A call made through a handle marks the ItemSpace as in use until it returns. An
  ItemSpace in use cannot be reused; the request that would do so raises. This catches a
  formula of one point asking for more points than the cap can hold. A formula that touched 9
  other points under a cap of 7 gave 30 wrong values out of 30 without the handle, and stopped
  with an error 30 times out of 30 with it.
- **Calls inside a point do not go through the handle.** Cells calling Cells on `self` are as
  fast as today.
- **Generated, not generic.** The handle class has one checked forwarding method per Cells,
  generated with the Space class. A generic handle that looks each Cells up by name costs 0.38
  µs per call from outside; the generated one costs 0.02 µs (section 11.3).
- **What it changes for users.** `Projection[i]` is a handle, not the Space object, so
  `type()` and `isinstance` checks on it give a different answer.
- **Trees.** The handle has to cover child Spaces and nested ItemSpaces too (section 5.9).

### 5.5 Threads

- **An ItemSpace belongs to the thread that asked for it.** Each thread has its own set, up to
  the cap. Two threads can then never share one by mistake, and the number of threads does not
  have to be configured, though it can serve as a limit.
- **A formula runs on one thread.** N sets of ItemSpaces only help when the driving script
  starts N threads. Each thread's partial total then needs somewhere to live. Ordinary Cells
  can hold it:

```python
def chunk_cf(k):                      # one chunk of model points; each thread takes other chunks
    tot = np.zeros((5, 241))
    for i in range(k * chunk_size, min((k + 1) * chunk_size, n_points)):
        tot += Projection[i].cashflows()
    return tot

def total_cf_chunked():               # adds the chunks in order, on one thread
    tot = np.zeros((5, 241))
    for k in range(-(-n_points // chunk_size)):
        tot += chunk_cf(k)
    return tot
```

- **The Space holding the chunk Cells must stay out of `locked_spaces`.** That lock makes the
  formulas of a locked Space run one at a time, which would serialize the chunks.
- **A capped Space cannot be a locked Space.** Its ItemSpaces are private to a thread.
- **Create shared state before the threads start.** The per-thread store of a capped Space and
  the dict caches of a Space written by several threads were created up front in the tests;
  generated code should create them in `__init__`, not on first use.
- **Totals do not depend on the number of threads**, because the chunks are added in chunk
  order. All thread runs gave bit-identical totals.

### 5.6 Writing aggregates

- **Each point must hand over everything in one visit.** The natural aggregate per `t`,
  `sum(Projection[i].net_cf(t) for i in ids)`, visits every point again for every `t`. With
  cap 1 and the ordering check it raises. Without the check it ran 100 times slower than one
  pass over the points.
- **Use a Cells per point that returns all outputs**, such as `cashflows()` above, and sum
  those.
- **Or raise the cap to the chunk size.** Then `for t: for i in chunk: Projection[i].net_cf(t)`
  works chunk by chunk: with cap 1 it computed 180,000 points in 11.5 s, with the cap equal to
  the chunk size of 500 it computed 3,000 in 0.3 s.
- **A chunk larger than the cap** recomputes every point for every `t`, as cap 1 does.
- **The array per point has a cost.** `total_cf()` took about 30 µs per point more than an
  aggregate of one number per point, about half of it numpy converting Python lists into the
  array. mx2cy could reduce that; it is not a property of the design.

### 5.7 Choosing the cap

- **Memory** is cap × threads × size of one ItemSpace tree. For a nested Space the caps
  multiply (section 5.9).
- **Speed falls as the cap grows**: 69 µs per point at cap 1 and 10, 77 µs at 100, 82 µs at
  1,000 (section 11.5). The likely reason is that the ItemSpace being worked on is no longer
  in the CPU's fast cache.
- So the default for a stream run is cap 1, raised only as far as the formulas need.

### 5.8 Discarding everything at a boundary

A separate action that discards all ItemSpaces the calling thread holds for a Space and
restarts the ordering check. The driving script calls it where it knows a chunk is finished.
It is cheap, because the ItemSpaces are cleared when they are reused, not at once. It is also
what reuse does to nested ItemSpaces (section 5.9).

It is deliberately not the rule for what happens when the cap is reached; see section 9.

### 5.9 Nested ItemSpaces

Reusing an ItemSpace that has Spaces below it must do four more things. Leaving out any one of
them gave 199 wrong values out of 200 in the test model, with no error:

1. **Clear the child Spaces too.** They hold values of the old point.
2. **Assign the new arguments on the child Spaces too.** The exporter stores a copy of every
   enclosing argument on each Space of the tree (`inherited_param_names`).
3. **Discard the nested ItemSpaces** of every parameterized Space in the tree. They were
   calculated for the old point.
4. **Copy the enclosing arguments again when a nested ItemSpace is reused.** Its copy of the
   outer argument is stale.

Further points:

- **Where nested ItemSpaces are held.** On the parameterized child Space object inside each
  outer ItemSpace. Only a top-level Space needs a per-thread store; a nested one already
  belongs to one thread's ItemSpace when the outer Space is capped.
- **Caps multiply.** Outer cap 4 and nested cap 2 hold 8 nested ItemSpaces. Caps are therefore
  set per Space.
- **Reuse nested objects even without a cap.** Otherwise every outer point creates and frees
  its nested ItemSpaces again, 160 per point for `risk_margin(0)` of `TradLife_A_EX1`, each at
  the allocation cost of section 11.7. For a nested Space, "no cap" should mean no limit within
  one outer point, with the objects kept for the next.
- **A nested cap that is too small recomputes silently** when the ordering check is off.
  `TradLife_A_EX1` asks for 10 nested ItemSpaces per valuation time and comes back to the base
  one for every risk. With a nested cap of 8 it returned identical results but calculated 176
  nested ItemSpaces per point instead of 160, and 256 with a cap of 1. With the ordering check
  on, both raise at once. The cap it needs is 10.
- **The ordering check of a nested Space** restarts when its outer ItemSpace is reused. Its
  keys are tuples of several arguments; section 5.3 says how they are ordered.
- **The handle covers the whole tree.** A reference kept to a child Space, to a nested
  ItemSpace, to a child Space of a nested ItemSpace, or to the nested parameterized Space
  itself returned wrong values after the outer ItemSpace was reused (for example 0.03 for
  0.02, and 311.69 for 305.89). Such a handle is invalid once any enclosing ItemSpace has been
  reused, which is one comparison per level of nesting.
- **In use, up the tree.** A call into a nested ItemSpace has to mark its enclosing ItemSpaces
  as in use as well. Not tested.
- **References returned by a Space formula** (as lifelib's `nestedlife.InnerProj` does) are
  not exported today: the exported model raises `AttributeError`. If the exporter supports
  them later, they depend on the arguments and must be set again on reuse.
- **fumitoh/modelx#297.** A Reference from a nested parameterized Space to its enclosing Space
  is bound to the static Space in modelx and to the enclosing ItemSpace in the exported model
  (2 against 32 in the minimal case). It is independent of the cap. lifelib's
  `TradLife_A_EX1` avoids it by reaching the outer projection with `_space._parent._parent`.

## 6. Generated code, as prototyped

The prototype patched the mx2cy output of `BasicTerm_SC` (Cython pure Python mode). Names are
placeholders. The pure-Python export would carry the same logic with attribute assignments in
place of `memset`.

Per-thread record and the errors, in `_mx_sys`:

```python
class DiscardedError(LookupError): pass
class ReentrantError(RuntimeError): pass

@cython.cclass
class _TState:                  # what one thread holds for one capped Space
    pool: list                  # the ItemSpace objects, at most K
    cache: dict                 # key -> ItemSpace, for those that are held
    head: cython.Py_ssize_t     # position of the oldest created
    high: cython.longlong       # highest key asked for
```

Clearing, generated per Space class from its cache variables:

```python
@cython.ccall
def _mx_clear(self):
    self._mx_gen += 1                                   # invalidates the handles issued so far
    self._mx_handle = None
    memset(self._has_age, 0, cython.sizeof(self._has_age))        # one line per Cells of t
    ...
    self._has_pv_net_cf = False                         # one line per Cells without parameters
    ...
    self._v_cashflows = None                            # cached Python objects are dropped
```

The capped `__call__` of `Projection`. The prototype also had two "discard all" variants for
the comparison in section 11.5; they are left out here. `Projection` has one integer parameter,
so the ordering check is a single comparison; section 5.3 gives the form for several
parameters.

```python
def __call__(self, idx: cython.longlong):
    w: _c_Projection
    K: cython.longlong = self._mx_max_cache
    if K <= 0:                                          # no cap: today's code
        if idx in self._mx_itemspaces:
            return self._mx_itemspaces[idx]
        root = self._mx_new_item(idx)                   # today's creation code, as a method
        self._mx_itemspaces[idx] = root
        return root
    st: _TState = self._mx_state()                      # the calling thread's record
    found = st.cache.get(idx)
    if found is not None:
        w = found
    else:
        if self._mx_order and idx < st.high:
            raise DiscardedError("Projection[%d] is discarded" % idx)
        if len(st.pool) < K:
            w = self._mx_new_item(idx)
            st.pool.append(w)
        else:
            w = st.pool[st.head]                        # the oldest created
            st.head = (st.head + 1) % K
            if w._mx_busy:
                raise ReentrantError(
                    "Projection[%d] would be discarded while it is being calculated" % w.idx)
            st.cache.pop(w.idx, None)                   # discard
            w._mx_clear()                               # clear
            w.idx = idx                                 # rebind
        st.cache[idx] = w
        if idx > st.high:
            st.high = idx
    h = w._mx_handle                                    # one handle per ItemSpace and generation
    if h is None:
        h = w._mx_handle = _GHandle(w, w._mx_gen, idx)
    return h
```

The handle, with one generated method per Cells (40 methods, about 480 lines, for
`Projection`):

```python
@cython.cclass
class _GHandle:
    _w: _c_Projection
    _gen: cython.longlong
    _key: cython.longlong

    def __getattr__(self, name):                        # References, anything not generated
        w: _c_Projection = self._w
        if w._mx_gen != self._gen:
            raise DiscardedError("Projection[%d] is discarded" % self._key)
        return getattr(w, name)

    def pv_net_cf(self):
        w: _c_Projection = self._w
        if w._mx_gen != self._gen:
            raise DiscardedError("Projection[%d] is discarded" % self._key)
        if w._mx_busy:
            return w.pv_net_cf()
        w._mx_busy = True
        try:
            return w.pv_net_cf()                        # a direct C call in the compiled model
        finally:
            w._mx_busy = False
```

Reuse of a tree. This was prototyped as general Python on the pure-Python export, walking the
tree at run time. Generated code should do the same with direct calls, since the exporter
knows the static tree:

```python
def reuse(root, pspace, args):          # root: the ItemSpace, pspace: its parameterized Space
    for s in tree(root):                # root and the child Spaces below it
        clear(s)                                        # step 1
        if is_parameterized(s):
            discard_all(s)                              # step 3: objects stay, cleared on reuse
    for s in tree(root):
        for r in pspace._mx_roots:      # the enclosing ItemSpaces
            r._mx_copy_params(s)                        # step 4
        pspace._mx_assign_params(s, *args)              # step 2
```

## 7. Where the code goes

modelx:

| Place | Change |
| --- | --- |
| `Exporter.__init__`, `export_model`, `Model.export` | A parameter naming the Spaces that can be capped, resolved and validated before anything is written, as `resolve_locked_spaces` does. Naming a Space covers the Spaces below it, since their classes need the clearing code and the nested parameterized Spaces need the reuse code. |
| `SpaceTranslator` templates | `_mx_clear` from the cache variables; the capped `__call__` beside `itemspace_methods`; the handle class; the tree reuse; `__slots__` entries for the new attributes, collected next to the statements that assign them. |
| `modelx/export/_mx_sys.py` | The per-thread record, the error classes, the discard-everything action. |
| Tests | Default output must stay byte-identical when the option is absent: `test_default_output_matches_golden` in `modelx/tests/export/test_locked_spaces.py`. |
| `export_model` docstring, release notes | The rules of section 5, in particular 5.4 and 5.6. |

Decision 13 follows from two facts. The handle and clearing code is large (the handle alone is
one method per Cells), so generating it for every Space of every export would bloat them. And
the default export has a golden byte-identity test. The cost is that a Space must be named at
export to be cappable at run time.

modelx-cython:

| Place | Change |
| --- | --- |
| `_mx_sys.pxd` | The new fields and the record class. This file is the hand-written mirror of `_mx_sys.py` and the tightest coupling between the two repositories (`devnotes/DependentPackages.md`). |
| `parser.py`, `builder.py` | Recognise a cappable class by a marker in `__init__`, as a locked class is recognised by its lock assignment. |
| `transformer.py` | Regenerate `_mx_clear` from the compiled cache layout (`memset` for flag arrays, nothing for uncached Cells); type the handle methods so that they call the compiled Cells directly; keep the capped `__call__`. |
| `cli.py` | No new option. The compiled model takes the cap at run time. |

## 8. Companion changes

Each is independent of the cap and of the others. All are proposed.

### 8.1 `del` that frees at once (for cap `None`)

Making and dropping one compiled ItemSpace costs up to 28 µs today, most of it page faults.
The garbage collector frees about 434 ItemSpaces (22 MB) at a time, the memory goes back to
the operating system, and each new ItemSpace has to fetch all of its 52 KB again (12.3 page
faults per ItemSpace). If `__delitem__` first breaks the ItemSpace's references to itself
(`_space`, its own entry in `_mx_roots`), it is freed at once and its memory is reused
straight away: 2.9 µs and no page faults. For a Space with child Spaces the same has to be
done down the tree; not tested.

### 8.2 Smaller caches per ItemSpace in modelx-cython

- **No cache for a Cells with a single caller.** A Cells with exactly one call site in the
  model, outside any loop, is evaluated at most once per cached value of its caller. Emulated
  by setting `is_cached = False` on 9 of the 18 Cells of `t` in `BasicTerm_SC` (eight with one
  caller, plus `duration`): the object went from 49,728 to 23,664 bytes and a run took 19% less
  time compiled and 27% less exported, with identical results. `usage.py` already resolves call
  sites across the model.
- **1-byte flags.** The `_has_` arrays are C `int`. As `unsigned char` the object goes from
  49,728 to 37,488 bytes at the same speed.

With cap 1 the size of one ItemSpace hardly matters; these help nested Spaces and larger caps.

### 8.3 Model points as a typed columnar input

The model never needs the model point table as a table. It asks for a column as an array and
reads elements from it; `BasicTerm_SC.Data` already has this shape. The proposal is an IOSpec
where `table["age_at_entry"]` returns a typed array, with two ways to supply it:

- **Memory-mapped** (`.npy` or uncompressed Arrow). Nothing is loaded until read, and the
  compiled code works unchanged, because it already reads such a column as a block of `int64`.
- **Read in chunks** (Parquet or CSV). The run loads a chunk, runs it and clears. Vectorized
  models such as `BasicTerm_M` need this, because every array there is as long as the table.

Conditions for the memory-mapped way:

- Only single-element reads stay out of memory. A type conversion or an operation on the whole
  column creates a real array of the full length, so the file must store each column in the
  type the model asks for, and derived attributes must be calculated per point.
- The parts already read stay in memory as file cache until the operating system wants the
  memory back, unless the run releases them (`madvise`); see section 11.9.
- Strings are stored as integer codes. That also lets mx2cy type them; `sex()` is a Python
  object in the compiled model today.

It also needs the exported model not to parse the bundled files at import, and a way to bind
the input for a run. In the prototype a stand-in object was assigned over
`Data.model_point_table` before the first calculation.

## 9. Rejected

- **A `collect` operation** (`Space.collect(over=..., outputs=...)`, as first proposed in this
  session; fumitoh/modelx#290 proposes a similar one). The maintainer rejected it: it is
  convoluted, it complicates the modelx specification, it adds members to the Space namespace,
  and an aggregating formula should not have `collect` in its definition. What it would have
  gained is
  speed in gathering values: summing five cashflow vectors per point took 79 µs with a
  generated C loop against 101 µs with the ordinary formulas of section 3 (two different
  prototypes, so only roughly comparable). That gap is the array built per point (section 5.6)
  and is for mx2cy to close.
- **Discarding all ItemSpaces when the cap is reached.** It is not faster: the clearing is one
  ItemSpace per new point either way, and done in bulk it runs on memory that is not in the
  CPU cache (2,309 ns per ItemSpace against 329 ns). It guarantees less: after a discard only
  the new ItemSpace is available, so a formula using neighbouring points stops at the first
  discard, and a chunk that does not line up with the cap is partly recomputed (4,600 points
  computed instead of 3,000). The variant that clears each ItemSpace only when it is reused
  holds the same ItemSpaces in memory as "discard the oldest" and merely forgets where they
  are; it also leaves an in-between state in which `Space[key]` raises while an earlier
  reference to the same ItemSpace still works.
- **Remembering every discarded key.** 562 MB per 10 million keys. A bitmap would do for dense
  integer keys (12 MB per 100 million) but not for tuples.
- **Allocating ItemSpaces to threads by key range.** A thread that touched a key in another
  thread's range would share an ItemSpace with it silently.
- **A generic handle** that looks Cells up by name: 0.38 µs per call against 0.02 µs.
- **Cython's fast instantiation techniques** for allocating ItemSpaces. A direct `__new__`
  call skips `__init__` and saves about 0.3 µs of 28. `@cython.freelist` cannot be applied to a
  Space class at all, because Cython supports it only on classes without a base class (its
  warning is "freelists cannot be used on subtypes, only the base class can manage them"); it
  is switched off on free-threaded builds in Cython 3.3.2; and on an object of 52 KB it saves
  nothing, because a reused object is zeroed in full again (1,184 ns against 1,191 ns on a
  class without a base). Reuse makes both irrelevant.

## 10. Live modelx

Not covered by this design.

- Discarding an ItemSpace while the formula that used it is still running raises a
  `FormulaError` (`KeyError: ()`) today, because clearing cascades through the dependency
  graph to the running formula. Live modelx needs a way to discard an ItemSpace without
  invalidating its consumer, and to attach the consumer to whatever the ItemSpace read from
  outside itself.
- Most of the 3.5 MB per model point is the dependency graph, so the gain there would come
  from not recording the graph inside a reused ItemSpace.

## 11. Measurements

All on lifelib `BasicTerm_SC` with its 10,000 model points unless stated, compiled with mx2cy,
one thread. The session's machine was replaced several times, so compare figures within a
table, not across tables. Run-to-run variation was a few percent; "best of n" and "median of
n" are over repeated runs.

### 11.1 Individual objects against cap 1

Aggregates written as ordinary Cells. Best of 5.

| Aggregate | Individual objects | Cap 1 |
| --- | --- | --- |
| `total_pv()`, summing `Projection[i].pv_net_cf()` | 100 µs per point, +502 MB | 69 µs per point, +0.0 MB |
| `total_cf()`, summing `Projection[i].cashflows()` | 139 µs per point, +595 MB | 101 µs per point, +0.1 MB |

Both columns are the same compiled package with a run-time setting. With the setting off, the
patched package ran at 104 µs against 100 µs unpatched, within noise.

The same on a later, slower machine, with the generated handle. Best of 9.

| Aggregate | Individual objects | Cap 1, no handle | Cap 1, handle |
| --- | ---: | ---: | ---: |
| `total_pv()` | 135 µs | 84 µs | 83 µs |
| `total_cf()` | 188 µs | 119 µs | 117 µs |

### 11.2 End to end

Cap 1, handle, ordering check, `total_cf()`, memory-mapped `.npy` columns holding 1,000,000
model points (the 10,000 lifelib points repeated).

| | |
| --- | --- |
| Time | 92.3 s, 92.3 µs per point, one thread |
| ItemSpaces held | 1 |
| Process memory | 143 MB; growth during the run +0.0 MB of its own, +22.9 MB of file cache |
| Total | equal to the unmodified compiled model's to 3e-14 |

### 11.3 The handle

Nanoseconds per operation, and the extra over no handle.

| Operation | No handle | Generic handle | Generated handle |
| --- | ---: | ---: | ---: |
| `Projection[i]`, a new point | 415 | +140 | +64 |
| `Projection[i]`, the same point again | 86 | +149 | +2 |
| One Cells call from outside, `p.pv_net_cf()` | 37 | +378 | +24 |
| `p.net_cf(t)` | 41 | +410 | +27 |

- In an aggregate with one call per point the generated handle costs about 0.1 µs per point.
  End to end the difference was not measurable (11.1).
- A script making 120 calls per point from Python pays about 3 µs per point with the generated
  handle and about 49 µs with the generic one.
- The handle object is 56 bytes; the ItemSpace is 52,680 bytes.
- All four misuse cases of section 5.4 raise with either handle.

### 11.4 Threads, cap 1

Free-threaded CPython 3.14, one ItemSpace per thread, `chunk_cf(k)` computed by the threads
and `total_cf_chunked()` afterwards. Points per second, median of 12 runs.

| Threads | No handle | Generic handle | Generated handle |
| ---: | ---: | ---: | ---: |
| 1 | 6,854 | 6,934 | 7,016 |
| 2 | 11,909 | 12,026 | 12,122 |
| 4 | 20,055 | 19,367 | 19,252 |

The columns differ by less than the run-to-run variation (single runs ranged from about 4,000
to 7,300 on one thread). Totals were identical in all 108 runs. Memory grew by at most 2.4 MB.

### 11.5 The cap and the discarding approach

One pass, each point asked for once. Microseconds per point, best of 21 rounds, one CPU.

| Cap | Discard oldest | Discard all, clear each on reuse | Discard all, clear all at once | Memory held |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 69.4 | 69.0 | 68.6 | 0.1 MB |
| 10 | 69.3 | 70.5 | 69.7 | 0.5 MB |
| 100 | 77.0 | 77.0 | 75.8 | 5 MB |
| 1,000 | 82.4 | 82.3 | 85.8 | 50 MB |
| never full (10,000 held) | 83.8 | | | 502 MB |

The machine had 2 MB of L2 cache per core: 10 ItemSpaces (0.5 MB) fit in it, 100 (5 MB) do not.

Clearing one ItemSpace took 329 ns when it was the one in use and 2,309 ns each when 1,000
were cleared one after another.

Patterns, 3,000 points, cap 1,000 unless stated:

| Pattern | Discard oldest | Discard all |
| --- | --- | --- |
| Formula using three neighbouring points, ordering check on | runs | stops at the first discard |
| The same, ordering check off | 3,000 points computed | 3,003 computed |
| Aggregate per `t` inside chunks of 600 | 3,000 computed | 4,600 computed |
| A reference kept from the previous point | works | error at the discard, when cleared at once |
| Aggregate per `t`, cap 1, chunks of 500 | 180,000 computed, 11.5 s | the same |
| Aggregate per `t`, cap 500, chunks of 500 | 3,000 computed, 0.3 s | the same |

Fifteen combinations of cap and approach returned the same results as the unlimited model.

With 4 threads on free-threaded 3.14, discarding the oldest, median of 9 runs:

| Cap | Points per second | Memory held |
| ---: | ---: | ---: |
| 1 | 17,953 | 2.4 MB |
| 100 | 16,499 | 26 MB |
| 1,000 | 14,936 | 245 MB |

### 11.6 Asking again

Cap 3; points 1, 2 and 3 held, then 4 asked for.

| | Discard oldest | Discard all, clear all at once | Discard all, clear each on reuse |
| --- | --- | --- | --- |
| Held afterwards | 2, 3, 4 | 4 | 4 |
| Ask for 1 again, ordering check on | error | error | error |
| Ask for 1 again, ordering check off | calculated again | calculated again | calculated again |
| Ask for 3 again | returned | error | error |
| A reference to 3 kept from before | works | error | works until its memory is reused |

### 11.7 Making and dropping one ItemSpace

Each variant in its own process.

| Variant | Time | Page faults per ItemSpace |
| --- | ---: | ---: |
| Today: ordinary call, `del` | 28.0 µs | 12.3 |
| Direct `__new__` | 27.1 µs | 12.3 |
| `@cython.freelist(1024)` (nothing generated) | 23.8 µs | 12.4 |
| Today's call; `del` breaks the self-references first | 2.9 µs | 0.0 |
| Reuse: clear and rebind (cap 1) | 0.6 µs | 0.0 |

The first figure varied from 11 to 28 µs depending on what else the process had allocated, and
the third row differs from it only by that variation. With `MALLOC_TRIM_THRESHOLD_` set high,
so that freed memory is not returned to the operating system, today's code took 4.4 µs with no
page faults, which confirms the cause.

### 11.8 Nested ItemSpaces

Logic only: the pure-Python export, patched at run time with general code. It checks
correctness, not speed.

Test model (`Proj[i]` with a child Space and a nested `Inner[t0, shock]` that has a child Space
of its own), 200 points: seven combinations of outer and nested cap gave no wrong value. As
exported it held 200 outer and 1,600 nested ItemSpaces; with outer cap 1 and nested cap 8 it
held 1 and 8.

lifelib `TradLife_A_EX1` (`Projection[idx, scen_id].InnerProj[t0, risk, shock]`),
`risk_margin(0)`, 12 points. Every result was identical to the unmodified export.

| | Outer held | Nested held | Memory growth |
| --- | ---: | ---: | ---: |
| As exported | 12 | 1,920 | +75 MB |
| Outer cap 1, nested cap 8 | 1 | 8 | +0.0 MB |
| Outer cap 1, nested cap 1 | 1 | 1 | +0.0 MB |
| Outer cap 4, nested cap 2 | 4 | 8 | +0.0 MB |
| Outer cap 1, nested without a cap, objects not reused | 1 | 160 | +31 MB |

`risk_life(0)`, 100 points: 100 outer and 1,000 nested ItemSpaces as exported (+64.5 MB); 1
and 8 with outer cap 1 and nested cap 8 (+0.9 MB); identical results.

These runs had no ordering check. `InnerProj` asks for 10 ItemSpaces per `t0`, so a nested cap
below 10 recomputes. The ordering check with several parameters (section 5.3), on
`risk_margin(0)` with outer cap 1 and 4 points:

| Nested cap | Order of `InnerProj[t0, risk, shock]` | Outcome | Nested ItemSpaces calculated per point |
| ---: | --- | --- | ---: |
| none | no check | reference | 160 |
| 10 | all parameters, as declared | ran, identical results | 160 |
| 8 | all parameters, as declared | error at `InnerProj[0, 0, 0]`, after `[0, 6, 0]` | |
| 1 | all parameters, as declared | error at `InnerProj[0, 0, 0]`, after `[0, 1, 0]` | |
| 10 | `t0` only | ran, identical results | 160 |
| 8 | `t0` only | error at `InnerProj[0, 0, 0]` | |
| 8 | no check | ran, identical results | 176 |
| 1 | no check | ran, identical results | 256 |

`Inner[t0, shock]` of the test model with cap 2:

| Driven with | Order | Outcome |
| --- | --- | --- |
| `t0` as the outer loop | as declared, `(t0, shock)` | ran |
| `shock` as the outer loop | as declared | error at `Inner[0, 1]`, after `[3, 0]` |
| `shock` as the outer loop | `("shock", "t0")` | ran |
| `shock` as the outer loop | `("shock",)` | ran |
| `t0` backwards | as declared | error |
| arguments of mixed types | as declared | `TypeError` naming the Space and the arguments |

### 11.9 Model point input

A table of 2,000,000 rows and 20 columns (14 integer, 3 float, 3 string):

| How the table reaches the model | Memory of the process's own | Ready in |
| --- | ---: | ---: |
| `read_csv` into a DataFrame (today) | 620 MB | 2.7 s |
| `read_parquet` into a DataFrame | 777 MB | 0.2 s |
| Parquet read in chunks of 100,000 rows, 5 columns | 64 MB, whatever the length | |
| Arrow file, memory-mapped | 0 MB, plus 68 MB of file cache | 0.02 s |

One `int64` column of 100,000,000 model points:

| | Memory used by the process |
| --- | ---: |
| In memory, as today | 763 MB |
| Mapped, after opening | 0.1 MB |
| Mapped, after reading the last 100,000 elements one at a time | 3 MB |
| Mapped, after reading all in order | 763 MB of file cache, none of its own |
| Mapped, the same with each part released once processed | 0.1 MB |

## 12. Open decisions and what was not tested

Open:

- Decisions 7 and 9 to 15 of section 4 need the maintainer's confirmation, and so does the
  handling of several parameters in section 5.3 (items 3 and 4 in particular).
- Whether a parameter can be ordered descending, for Spaces that the formulas visit backwards.
- Names: the export option, the run-time setting, the error classes, the discard-everything
  action. The prototype used `_mx_max_cache`, `_mx_order`, `_mx_checked`, `_mx_discard_all()`,
  `DiscardedError` and `ReentrantError`.
- Whether the ordering check is on by default for a capped Space. The maintainer asked for the
  error, which suggests yes, with a per-Space switch.
- Whether "least recently used" is ever needed in place of "oldest created".
- What `del Space[args]` means for a capped Space.

Not tested:

- The compiled form of nested reuse; the handle for child Spaces and nested ItemSpaces; marking
  enclosing ItemSpaces as in use.
- The capped `__call__` and the handle in the pure-Python export (only the compiled form was
  built for a single Space, and only the logic for trees).
- A formula that raises in the middle of a point. The ItemSpace is left partly filled and the
  next rebind clears it, by reasoning only.
- More than 4 threads; nested Spaces under threads.
- The ordering check with several parameters in compiled form (only the logic was run, in pure
  Python).
- Breaking the self-references in `del` for a Space with child Spaces.
- Live modelx.

## 13. Suggested order of work

1. `del` that frees at once (8.1) and the smaller caches (8.2). Small, independent, no API.
2. The cap for a single Space in the exporter and in modelx-cython: clearing, the capped
   `__call__`, the per-thread record, the ordering check, the generated handle.
3. Trees: the four steps of 5.9, nested Spaces, the handle over the tree.
4. The typed columnar input (8.3).
5. Live modelx.
