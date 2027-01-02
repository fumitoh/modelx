# Capped ItemSpaces: many model points in bounded memory

Design record of a session with the maintainer, 2026-11-29 to 2027-01-02. Self-contained.

**Status:** the design is decided, and it is being implemented by the plan of section 12,
which says which PRs are done. Phase D of that plan is implemented and on `main`: the cap
in the exported model, for a parameterized Space that has no Space below it. Phase E, the
compiled model, is implemented and on `main` of modelx-cython: mx2cy compiles such an
export, the compiled model gives the right values under a cap, and the path of a request
for an ItemSpace and the handle have C types. Of phase F, the option is public and
documented in both repositories: with F1, `use_item_cap` is an option of `Model.export`
and `export_model`, with F2, modelx-cython has a page for it and requires Python 3.10,
and with F3, `devnotes/002-DependentPackages.md` lists what modelx-cython mirrors of the
cap code. What is left of phase F is the two releases, with the lower bound on modelx that
modelx-cython can declare only after the first. They wait until every milestone is
completed (decision 51). Phase G, the child Spaces, is implemented and on `main` of both
repositories. In the exported model a capped Space can have child Spaces, which are reused
with each of its ItemSpaces, and a child Space that is read from a handle is a handle too
(G1 and G2). mx2cy compiles such an export, with the reuse of a tree and the handles of
the child Spaces in C types (G3). Phase H, the nested ItemSpaces, is not implemented.
Decision 53 changed its design before it was built: the objects of nested ItemSpaces are
dropped when an ItemSpace above them is reused. Section 12.10 lists the points that the
decision leaves open.
Every figure was measured in the session.
Those of sections 1 to 11 are mostly from prototypes made by patching exported and
mx2cy-generated code, and those in the records of section 12 are from the code of each PR.
The prototype scripts lived in the session's scratchpad and are not in the repository, so
section 6 reproduces the code that matters.

**Scope:** the model exported by `Model.export` and its version compiled by modelx-cython.
Live modelx models are not supported.

**Repos at the time:** modelx `fec516d` (`main`, 0.34.0 in development), modelx-cython
`d22426f` (`main`), lifelib 0.17.5.
**Interpreters:** CPython 3.13.18 with Cython 3.3.2, numpy 2.5.3 and pandas 3.0.5; CPython
3.14.10 free-threaded for the thread tests. Linux, 4 virtual CPUs.
**Origin:** fumitoh/modelx#276. Related: fumitoh/modelx#290 (the `collect` proposal, section 9),
fumitoh/modelx#297 (section 5.10), fumitoh/modelx#298 (the `val` fault, section 10.10),
fumitoh/modelx#299 (the name `self`, section 7), fumitoh/modelx#300 (a formula that binds
`_self`, section 7), fumitoh/modelx#302 (the rule on parameter names, section 7) and
fumitoh/modelx#303 (a Reference of the model that starts with an underscore, section 10.10).
fumitoh/modelx#304 (assigning a Reference of a Space after a run) and fumitoh/modelx#305 (a
Reference of the model) follow from decision 28 (section 10.15). fumitoh/modelx#116 asks for
a way to clear the values of an exported model. fumitoh/modelx#306 (a macro named
`mx_model`, section 10.16) is an edge case found on the way. fumitoh/modelx#307 (changing
the cap after a run) follows from decision 31 (sections 5.12 and 10.18). fumitoh/modelx#308
(organizing the prefixes and the fixed names of both packages) is a task of its own
(section 7). fumitoh/modelx#347 (a Reference into the same ItemSpace, read from a handle as
a handle) follows from decision 52 (section 5.4). fumitoh/modelx#349 (an exported model
that fails at its first ItemSpace when a Reference refers to a deleted object) is an edge
case found on the way (section 12.9).
**Companion note:** `devnotes/008-ModelPointInputDesign.md`, on loading the model point table.

Section 4 lists the decisions, all of which the maintainer made or agreed to. Section 11 lists
what is still open and what was not tested.

---

## 1. Why

modelx keeps every value it calculates, as a spreadsheet does. For a run over many model points
that causes two memory problems:

1. The whole model point table is loaded before the run.
2. One projection ItemSpace is created per model point, and all of its values are kept.

They matter most for the exported model and its compiled version, which are the ones meant for
production runs, and this design is for those two only.

This note is about the second problem. The first is a separate matter and has its own note,
`devnotes/008-ModelPointInputDesign.md`.

What a kept model point costs today, on lifelib `BasicTerm_SC` (39 Cells in `Projection`, up to
241 monthly steps, 10,000 model points):

| Model | Kept per model point | Time per point |
| --- | ---: | ---: |
| exported package | 199 KB | 1.06 ms |
| compiled (mx2cy) | 49 KB | 0.11 ms |

The compiled figure is 17 Cells of `t` × 241 × (8-byte value + 4-byte flag); the object is
49,728 bytes. One million points kept this way need about 49 GB.

One property of the generated code shapes the design: **deleting relies on the garbage
collector.** `del Projection[i]` frees nothing until the cyclic collector runs: with
`gc.disable()` the memory grew exactly as if nothing had been deleted (+1,941 MB exported,
+474 MB compiled, for 10,000 points). Every exported Space refers to itself
(`self._space = self` in `SpaceTranslator.class_template`), and an ItemSpace is appended to its
own `_mx_roots` (`itemspace_methods`).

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
| child Space | A Space below an ItemSpace that is created with it, such as `Projection[i].Assumptions`. A parameterized child Space, such as `Projection[i].InnerProj`, is one too. |

## 3. The design in brief

A parameterized Space gets a cap.

| Cap | Meaning |
| --- | --- |
| `None` | No limit. Today's behaviour, on today's code path. |
| `1` | One ItemSpace per thread, reused for each new model point (a "stream"). |
| `K` | The `K` most recently created ItemSpaces are held, per thread. |

The cap is a setting of the run. It is chosen on the exported or compiled model at run time
(section 7) and is not part of the model. The model has to be exported with the cap code,
which the export option `use_item_cap` switches on and which is off by default (decision
13). For the moment the cap is changed only before any calculation (section 5.12).

```python
m.export("BasicTerm_SC_nomx", use_item_cap=True)        # in modelx

from BasicTerm_SC_nomx import mx_model                  # the exported or compiled model
Projection = mx_model.Projection
Projection._mx_set_item_cap(1)                          # one ItemSpace per thread
Projection._mx_item_cap                                 # 1
Projection._mx_item_order                               # ("idx",): the ordering check is on (section 5.3)
Projection._mx_clear_items()                            # discard everything (section 5.8)
```

When a thread asks for an ItemSpace it does not hold and the cap is reached, the oldest one it
holds is discarded, cleared and rebound to the new arguments. No memory is allocated after the
first `K`. Asking again for a discarded ItemSpace raises an error, `ItemDiscardedError`.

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
ordering check, this aggregate, and the model point columns memory-mapped as the companion
note describes: 1,000,000 model points in 92.3 s on one thread, one ItemSpace held, process at
143 MB, no growth of the process's own memory during the run. The total equals the unmodified
compiled model's to 3e-14.

## 4. Decisions

The maintainer chose or agreed to every one of these in the session.

| # | Decision | Choice |
| --- | --- | --- |
| 1 | How memory is bounded | A setting of the run, not a new operation in formulas. No `collect` (section 9). |
| 2 | The setting | A cap per parameterized Space: `None`, `1` or `K` (section 3). |
| 3 | Scope of the cap | Per thread: with N threads, N sets of ItemSpaces. |
| 4 | Asking for a discarded ItemSpace | An error. |
| 5 | When the cap can be chosen | At run time if possible. The prototype does it at run time at no measurable cost. |
| 6 | Nesting | Nested ItemSpaces, and ItemSpaces that contain nested ItemSpaces, support the cap. |
| 7 | Which ItemSpace is discarded | The oldest created. Not all at once (sections 9, 10.5). |
| 8 | How "discarded" is known | The ordering check: each thread asks for the keys of a Space in one direction, upwards or downwards, which the check takes from the thread's first step. With several parameters the keys move like nested loops, each parameter in its own direction. The maintainer first agreed to ascending keys only and then took the automatic direction (sections 5.3 and 10.14). |
| 9 | What `Space[args]` returns | A checked handle, generated per Space class (section 5.4). |
| 10 | Whose set an ItemSpace goes into | The set of the thread that makes the `Space[args]` call. modelx keeps no table that assigns keys to threads (section 5.5). |
| 11 | Discarding everything | A separate action for the driving script, not the overflow rule (section 5.8). |
| 12 | What reuse does to a tree | For child Spaces, steps 1 and 2 of section 5.9. For nested ItemSpaces, step 3 of section 5.10, and their objects are dropped (decision 53). It was: steps 3 and 4 of section 5.10, with the nested objects reused even without a cap. Decision 53 replaced that part, and step 4 went with it. |
| 13 | Where the generated code is switched on | By an export option, `use_item_cap`, that is True or False. True: the cap code is generated for every parameterized Space and the Spaces below it, and the cap is a run-time setting whose default, `None`, takes the path without a cap. False: no cap code is generated at all. The maintainer first decided against an option and then reversed that, because of what the cap code adds to the generated code (sections 7 and 10.9). The option is off by default. |
| 14 | Which models | The exported model and its compiled version only. Live modelx models are not supported. |
| 15 | Names of parameters | No parameter of a Space or of a Cells may start with an underscore. modelx itself refuses such a parameter where a formula is set. The exporter does not check it, as it does not check other names. This keeps the names that the exporter generates apart from the model's own (section 7). It is a task of its own, fumitoh/modelx#302, and PR A1 of section 12: the maintainer first made it the first step of the cap work and then took it out. The other PRs rely on it. It merges before the Tool API plan. |
| 16 | The instance parameter of a generated Space method | `_self` instead of `self`, so that the name `self` in a formula cannot meet it (section 7, fumitoh/modelx#299). |
| 17 | A formula that binds `_self` | modelx refuses it where the formula is set. An edge case, so its priority is low (section 7, fumitoh/modelx#300). |
| 18 | `del Space[args]` on a capped Space | Replaced by decision 46. It was: `del` discards that ItemSpace now, in the set of the calling thread, and its object is kept and is the first to be reused (section 10.11 has the prototype). |
| 19 | Changing the cap | It discards every ItemSpace of the Space. The cap is set through a method. What the calling thread holds and what was created without a cap goes at once; every other thread discards what it holds at its next use of the Space (section 5.12). Not built for now (decision 33). |
| 20 | When a thread looks for a change of cap | Before it chooses between the dictionary of the Space and its own set, if the Space has ever had a cap. So every thread discards at its next use whatever the new cap is, `None` included (section 5.12). Not built for now (decision 33). |
| 21 | Discarding everything: an ItemSpace in use, and the handles | The action raises the error of section 5.4 when an ItemSpace of the thread is in use, and discards nothing. The handles issued for what it discards go stale at once. The action and a change of cap are then one routine (section 5.8). |
| 22 | Discarding everything for a Space that has no cap | The action empties the dictionary of the Space, which all threads share. With a cap it stays the calling thread's own (section 5.8). |
| 23 | A model exported without the cap code | Setting a cap raises an error that says the model was exported without the cap code. The discard-everything action exists and empties the dictionary of the Space. Both are plain methods of the hand-written base class, so the generated classes stay as they are today (sections 5.8 and 7). |
| 24 | The run-time names | `Space._mx_set_item_cap(cap)` sets the cap and `Space._mx_item_cap` reads it. `Space._mx_clear_items()` is the discard-everything action, named after `clear_items()` of modelx. They keep the `_mx_` prefix because they are on the Space object beside the model's own names (sections 6 and 7). |
| 25 | The ordering check: its default and its setting | It is on by default for a capped Space. `Space._mx_set_item_order(order)` sets it and `Space._mx_item_order` reads it. It takes `True` for every parameter in the declared order, `False` for no check, or a tuple of parameter names, most significant first. Changing it discards every ItemSpace of the Space, as a change of cap does; with decision 33 a change stores the value and discards nothing. On a model exported without the cap code it reads `False`, and setting it raises (section 5.3). |
| 26 | A Reference of the model whose name starts with an underscore | modelx refuses it, with an error at once and no release that only warns, as for decision 15. It is a task of its own, fumitoh/modelx#303, and PR A2 of section 12. The two other routes that take such a name, `new_space(refs=)` and a Reference that a Space formula returns, are left as they are, because the exported model does not support such a Reference anyway (section 10.10). |
| 27 | `use_item_cap=True` together with `use_slots=False` | Allowed. The cap code is generated in the output without `__slots__` too (section 7). |
| 28 | Assigning a Reference of an exported or a compiled model | A Reference of a Space may be assigned only before any run: before any Cells is calculated and before any ItemSpace is created. A Reference of the model is not changed. Any other change is made in the modelx model, which is then exported and compiled again. The rule is stated in the documentation; the models do not refuse an assignment. Allowing more is for later: fumitoh/modelx#304 for a Space, fumitoh/modelx#305 for the model (section 10.15). |
| 29 | Turning the handle off | Not possible. A Space with a cap always returns the handle (section 5.4). |
| 30 | The two errors of the cap | `ItemDiscardedError`, a `LookupError`: an ItemSpace that was discarded is asked for again, or is used through a handle. `ItemInUseError`, a `RuntimeError`: an ItemSpace that is being calculated would have to be discarded. Both are defined in `_mx_sys.py` of every export, and a script gets them from `<package>._mx_sys`. They are not imported into the package itself (sections 5.13 and 10.16). |
| 31 | When the cap may be changed | For the moment, only before any calculation. It is read here as decision 28 is: before any Cells is calculated and before any ItemSpace is created. No ItemSpace then exists that a change could discard, so decisions 19 and 20 have nothing to do, and their code is left out for now (decision 33). |
| 32 | The cap of a nested Space | A field of each Space object, as for a top-level Space. It is set on the Space the modeler defined, such as `Proj.Inner`. The object inside an outer ItemSpace takes it from the Space it is copied from when the outer ItemSpace is created, in the step that copies the References (sections 5.10 and 10.18). |
| 33 | What the two setters do, with decision 31 | `_mx_set_item_cap` and `_mx_set_item_order` check the value and store it. Nothing is discarded and no change is counted. The code of decisions 19 and 20, and the discarding of decision 25, are left out of the first implementation; they stay the design for a cap that can change between runs (sections 5.12, 6 and 10.18). |
| 34 | The setting of the ordering check, with decision 31 | The rule covers it too: for the moment it is changed only before any calculation (section 5.3). |
| 35 | How the rule of decision 31 is kept | It is stated in the documentation only, as decision 28 is. The two methods do not refuse a change that comes later. Lifting the rule is a task of its own, fumitoh/modelx#307, which records what happens when the rule is not kept and how a cap that changes between runs would be built (sections 5.12 and 10.18). |
| 36 | `del` of a nested ItemSpace whose Space has no cap | The object is dropped, as today and as for any Space without a cap, whether or not the outer Space has a cap. Since decision 53 the reuse of the ItemSpace above drops it as well, so `del` and that reuse do the same. A script that wants the objects of nested ItemSpaces reused gives the nested Space a cap: the cap reuses them, within one ItemSpace above (decision 53), and `del` does nothing there (decision 46; sections 5.11 and 10.19). |
| 37 | The local variable `val` of the generated cache methods | It gets the `_mx_` prefix: `_mx_val` (fumitoh/modelx#298). modelx-cython writes the name in two templates of its own, which change in step (section 7). Organizing the prefixes as a whole is a task of its own, fumitoh/modelx#308. |
| 38 | Discarding the least recently used ItemSpace | Not needed. The oldest created stays the one that is discarded when the cap is reached (decision 7, section 5.1). |
| 39 | A locked Space and the cap | A locked Space can be a parameterized Space, as today, and can have ItemSpaces without a cap. It cannot have a cap. With the option on, a locked Space and every Space below it are generated without the cap code, as today, and `_mx_set_item_cap()` raises on it (sections 5.5 and 7). |
| 40 | When the option becomes public | Once the cap for a single Space works in the exported and in the compiled model: PR F1 of section 12, after E3. Until the PRs for trees are in, a model whose parameterized Space has a child Space or a nested parameterized Space is refused at export with the option on. |
| 41 | The companion changes of section 8 | One byte per flag is in the plan: PR C1 of section 12. `del` that frees the ItemSpace at once and no cache for a Cells with a single caller are left out of it and stay proposals. Section 10.20 has the size of each. |
| 42 | How modelx-cython follows the `_self` rename | In one line: `MX_SELF` becomes `"_self"`. modelx-cython does not accept both names. The modelx PR (B2) merges first and this one (B1) follows at once, so the CI of modelx-cython `main` fails in between. The tests of modelx-cython that are written with `self` change in the same PR, and modelx-cython then compiles only exports that have `_self` (sections 10.10 and 12.4). Reading the name from the package, so that both are accepted, is in section 9. |
| 43 | The instance in the class of the model | `_self` too, as in the Space classes, although no formula is compiled into that class and no name can clash there. One name then covers every generated class, and PR B1 stays one line (decision 42). The class keeping `self` was tried and works, with one more line in modelx-cython (section 9). |
| 44 | Where the pull requests of a phase go | Into an intermediate branch, which then goes into `main` as one pull request. Each task keeps its own small pull request against that branch and is reviewed on its own. Phase D is the first: D1 to D6 go into `feature/item-cap-d`. Phase E is the second: its tasks go into `feature/item-cap-e` of modelx-cython. Phase G is the third: G1 and G2 go into `feature/item-cap-g` of modelx, decided when the pull request of G1 was opened. A group stays within one repository and one phase. The CI runs for pull requests into `feature/**` by a permanent trigger in the workflow, so nothing is reverted at the end (section 12.1). |
| 45 | How a thread keeps the order of creation | By the order of the dict that maps its keys to its ItemSpaces. A dict keeps its keys in the order they were put in, a key is put in when its ItemSpace is created or reused, and the oldest is the first key, read with `next(iter(...))`. The ItemSpace has no field for the order and none for its key. The prototypes kept a list linked through the ItemSpaces instead, which does the same at every step and takes the same time at caps of 1 and 10. Known limit: with the dict a new key at the cap takes longer as the cap grows, about 0.4 µs at a cap of 1,000 and 2.6 µs at 10,000 in typed code, where the linked list takes 0.05 µs at any cap. `collections.OrderedDict` does not grow so, but it cannot be in a field typed `dict`, which every request for an ItemSpace that is held would pay for in a compiled model (section 10.22). |
| 46 | `del Space[args]` on a capped Space | It does nothing, for any key, held or not, and raises no error. The ItemSpace stays held until the cap discards it in its turn, or `_mx_clear_items()` does. Without a cap `del` is as today. Replaces decision 18. Under a cap `del` has no use of its own, because the cap bounds the memory, and only the scripts that already call it have to keep working: a script that deletes each ItemSpace after use, as lifelib's run scripts do, runs unchanged. What it costs: with `del` after each point a thread keeps up to the cap of ItemSpaces where it kept one object, for the exported `BasicTerm_SC` 2.0 MB at a cap of 10 and 187 MB at 1,000, against 0.1 MB. And `del` no longer makes an ItemSpace calculate again under a cap: `_mx_clear_items()` does that (sections 5.11 and 10.11). |
| 47 | The objects that `_mx_clear_items()` discards | They are dropped, not kept in a free list for reuse. Replaces that part of D4 as first built. The action is for the driving script and is rare: the cap alone bounds the memory of a run that asks for one model point after another, so such a run has no need of it. What it costs: a script that calls the action again and again under a large cap can hold much more than the cap until the garbage collector runs (section 5.8). |
| 48 | A discarded ItemSpace, where some parameter is not ordered | It may be asked for again while the ordered parameters keep their values, and is calculated again. The thread does not remember the keys it has created for those values, as section 5.3 first had it. Leaving a parameter out of the order means that it is not checked, as `False` means for every parameter. What it costs: a run that goes back and forth between more of them than the cap holds calculates them again each time, with no error (section 5.3). |
| 49 | What the ordering check compares a key with | The newest key in the dict of the thread, `next(reversed(held))`, in place of the fields `high` and `seen` of section 6. The cap discards the oldest, so the newest ItemSpace is always held, and nothing was created since everything was discarded exactly where the dict is empty. The record of a thread keeps the dict and the direction. The direction is still found by the check (decision 8). `reversed` of a dict needs Python 3.8 (section 5.3). |
| 50 | The oldest Python version | 3.10, for modelx itself: `python_requires` goes from 3.7 to 3.10. Decided at the review of F1. Decision 49 made a model exported with the cap code need Python 3.8 where modelx allowed 3.7, and F1 had either to say so in the documentation or to raise the requirement. The CI tests 3.10 to 3.14, so 3.10 is the oldest version that is tested. The documentation no longer gives a version for the option. The code that allows for older versions stays as it is (section 12.8). |
| 51 | When modelx v0.34.0 is released | After all the milestones have been completed, as the maintainer said when G1 started. They are read here as the phases of the plan that were left then, G and H. Whether A3, which is low priority, is one of them was not said. So the option reaches a release with the trees, and the limits that the docstring and the release notes state between two tasks of those phases are not released. The lower bound on modelx that modelx-cython declares waits until then as well (section 12.8, F2). |
| 52 | A Reference that refers into the same ItemSpace, read from a handle | Left as a documented limit, decided when G2 was written. For a Reference that refers to a Space or to a Cells of the same ItemSpace, such as a short name for a child Space, a handle gives the object itself, where the same Space read by its name is a handle. Nothing checks that object once the ItemSpace is reused, and a Cells that is called through it does not mark the ItemSpace as in use. The docstring of `export_model` lists it. A way to cover it is recorded as fumitoh/modelx#347, and is not a task of the plan (sections 5.4 and 12.9, G2). |
| 53 | The nested ItemSpaces of an ItemSpace that is reused | When an ItemSpace is given other arguments, every parameterized Space in its tree discards its ItemSpaces, and the objects are dropped: as for any Space without a cap, and as decision 47 has it for `_mx_clear_items()`. Nested ItemSpaces are not reused unless their own Space has a cap, and a script that wants them reused gives the nested Space one (H2). A nested Space that has a cap drops its objects as well when an ItemSpace above it is reused, and makes up to its cap of them anew for the next outer point: the maintainer confirmed that when it was asked, the same day. Decided on 2027-01-02, after a first H1 had been written to decision 12. That work was discarded before it was pushed. It replaces the part of decision 12 that had the nested objects reused even without a cap. Step 4 of section 5.10 goes with that part: no nested object outlives a reuse of an ItemSpace above it, so none has the arguments of an earlier point. That was checked, also for three levels and for nested Spaces with caps of their own (section 10.23). In decision 36 it replaces the ground: `del` dropped the objects that the reuse above kept, and now both drop them. The rule of decision 36 stands, and the reuse that it leaves to a nested cap is within one ItemSpace above. What it costs on lifelib's `TradLife_A_EX1`: 1,921 nested objects over 12 points for 161, 1.6 ms of the 60.6 ms of a point in the exported model, and 30 MB that wait for the garbage collector after those points, more in a longer run (sections 5.10 and 10.23). Section 12.10 lists what it leaves open. |

## 5. Semantics

### 5.1 What `Space[args]` does

1. Build the key from the arguments with the defaults applied, as today.
2. If the cap is `None`, take today's path.
3. Look the key up among the ItemSpaces the calling thread holds. If found, return its handle.
4. Otherwise:
   1. If the ordering check is on and the key does not lie beyond the key this thread asked
      for last, in the direction the thread runs, raise the "discarded" error (section 5.3
      says how keys are compared).
   2. If the thread holds fewer than `K`, hold a new one: in an object that holds no
      ItemSpace if the thread has one (section 5.8), else in one created as today.
   3. Otherwise take the oldest created one. If it is in use (section 5.4), raise. Discard it,
      clear it and rebind it to the new arguments.
5. Return the handle.

"Oldest created" was chosen over "least recently used" because it costs nothing when the
requested ItemSpace is already held. Least recently used was not measured, and the
maintainer decided that it is not needed (decision 38).

Clearing leaves References and the structure of the ItemSpace alone. This is safe in an
exported model because it has no dependency graph: as long as formulas are deterministic,
dropping a value costs time and never changes a result.

### 5.2 What stays available

The `K` ItemSpaces a thread created most recently. Everything older is discarded. `del`
does not take one of them away (section 5.11).

### 5.3 Asking again for a discarded ItemSpace

The error needs a way to know that a key was held before. Remembering every key costs 562 MB
per 10 million keys, which defeats the purpose. The rule, which the maintainer agreed to, is
about order instead:

> Each thread asks for the ItemSpaces of a capped Space in one direction, upwards or
> downwards, whichever way it starts. A key that is not held and does not lie beyond the key
> the thread asked for last raises.

- With the check on, the error is an `ItemDiscardedError` (section 5.13) that says
  `Projection[1] is discarded`, in every discarding approach that was tried.
- With the check off, the point is calculated again from scratch and the right value is
  returned. This is correct but can be very slow (section 5.6).
- The check cannot tell "discarded" from "never asked for": after asking for 1, 2 and 10,
  asking for 5 raises as well. The message covers both: `InnerProj[0, 0, 0] is discarded or
  was skipped: this thread has moved on to [0, 6, 0]`.
- **The check is on by default, and each Space has its own setting** (decision 25), because
  some Spaces are not visited in order. `Space._mx_set_item_order(order)` sets it and
  `Space._mx_item_order` reads it:
  - `True`, the default: every parameter is ordered, in the order the Space declares them.
  - `False`: no check.
  - A tuple of parameter names, most significant first (items 3 and 4 below).

  It is a method for the reason the cap is: a mistyped name raises. `_mx_item_order` reads
  `False` or the tuple of names, and cannot be assigned.
- **Changing the setting stores it** (decision 33), as setting the cap does (section 5.12).
  Nothing is discarded, and the check goes on from the key the thread asked for last; the
  discard-everything action starts it afresh. Like the cap, the setting may be changed
  only before any calculation (decision 34). Without a cap the check has no
  effect, but the setting can be made beforehand. As first decided, a change discarded
  every ItemSpace of the Space by the routine of a change of cap; that is not built for
  now.
- **On a model exported without the cap code**, `_mx_item_order` reads `False` and
  `_mx_set_item_order()` raises the error that says so, as for the cap (decision 23).
- **The direction is taken from the first step.** The second new key a thread asks for may
  lie either way from the first, and that sets the direction until everything is discarded.
  After `Projection[5]`, asking for `Projection[3]` is accepted, and `Projection[4]` is then
  refused. The run does not say which way it goes, because the modeller often cannot know: a
  recursive formula asks for nested ItemSpaces upwards or downwards depending on the order
  of its operands (section 10.14). The first form of this rule had ascending keys only.
- **The order is per thread, not across threads.** Each thread has its own last key and its
  own direction, and the keys of different threads may interleave in any way. With cap 3,
  thread 1 asking for 1, 3, 5 and thread 2 asking for 2, 4, 6 raise nothing, whatever the
  order between the two threads, and neither do one thread going upwards and another going
  downwards. A thread asking again for one it holds gets the handle it got before, with
  nothing calculated (section 10.6).
- **A thread finds only the ItemSpaces it holds itself.** Thread 1 asking for 2, which thread 2
  holds, gets the error: 2 is not held by thread 1 and does not lie beyond its last key. A
  thread that has not gone past a key yet creates its own ItemSpace for it and calculates it
  again. The driving script therefore gives each key to one thread, and the message of the
  error speaks of "this thread".
- The check starts again, and the direction with it, when everything is discarded (section
  5.8) and, for a nested Space, when the enclosing ItemSpace is reused.
- To look at one point after a run, set the cap of that Space back to `None`, or discard
  everything.

**How keys are ordered when a Space has several parameters.**

1. **The key** is the tuple of all arguments in the order of the parameters of the Space
   formula, with the defaults applied, as the exporter builds `_mx_key` today.
   `InnerProj[t]` and `InnerProj[t, 0, 0]` are the same key `(t, 0, 0)`. With one parameter
   the key is the argument itself.
2. **The keys move like nested loops**: the first parameter is the outermost loop, then the
   second, and so on. Each argument is compared with its own `<`. Each loop runs one way,
   upwards or downwards, taken from the first step it makes. When an outer parameter moves,
   the parameters inside it start again and may then run either way.
3. **The run can name the ordered parameters, most significant first**, per Space. Which
   parameter is the outer loop belongs to the run, not to the model: `Projection[idx, scen_id]`
   driven with the scenarios as the outer loop needs
   `Projection._mx_set_item_order(("scen_id", "idx"))`.
4. **A parameter left out of that list is not ordered.** ItemSpaces that agree on the ordered
   parameters may then be asked for in any order, and more than once: one that was discarded
   is calculated again, with the right value and no error (decision 48). Once an ordered
   parameter has moved on, going back to its earlier values raises as before. So a parameter
   that is not ordered belongs in the innermost loop, with a cap that covers those of its
   values that the run goes back to. As first decided and built, the thread remembered the
   keys it had created for the current values of the ordered parameters and raised for a
   discarded one. That set grew with the number of such keys, whatever the cap.
5. **The arguments of an ordered parameter must be comparable with each other.** If comparing
   them raises `TypeError`, the check reports which Space and arguments, and that parameter
   has to be left out of the order.
6. **The order is that of the argument values**, not the order in which a table lists them.
   Model points identified by an unsorted ID are asked for by position, as `BasicTerm_SC`
   does with `idx`, or with the check off.
7. **Either direction, found by the check.** The run does not say which way a parameter runs.
   Where the declaration of the Space does not, it still says which parameter is the outer
   loop (item 3).

Checked on the logic prototype (sections 10.8 and 10.14):

- lifelib's `TradLife_A_EX1` first asks for its ItemSpaces in ascending tuple order, so the
  default works for it: `Projection[idx, scen_id]` as `(0, 1), (1, 1), (2, 1)`, and
  `InnerProj[t0, risk, shock]` as `(0, 0, 0), (0, 1, 0), ... (0, 7, 0), (1, 0, 0)`.
- For `Inner[t0, shock]` driven with `shock` as the outer loop, the default order raises at
  `Inner[0, 1]`; the orders `("shock", "t0")` and `("shock",)` run.

The check in general form, as prototyped, which is before decision 48: `st.group` and the
lines that use it are gone from the code (`pos` holds the positions of the ordered parameters,
`partial` says that some parameter is not ordered):

```python
part = tuple(args[p] for p in pos)                  # the ordered arguments of the key asked for
moved = st.high is None                             # st.high: those of the key asked for last
if not moved:
    for j, (a, b) in enumerate(zip(part, st.high)):
        if a != b:                                  # the first ordered parameter that differs
            d = 1 if a > b else -1
            if st.way[j] == -d:                     # it has been running the other way
                raise ItemDiscardedError(...)
            st.way[j] = d                           # 0 until its first step
            st.way[j + 1:] = [0] * (len(st.way) - j - 1)    # the loops inside it start again
            moved = True
            break
    else:                                           # the same ordered arguments
        if not partial or key in st.group:
            raise ItemDiscardedError(...)
if moved:
    st.high = part
    st.group = set()                                # the keys remembered for the previous values go
if partial:
    st.group.add(key)
```

The code keeps neither the key asked for last nor whether there is one (decision 49). Both are
in the dict of the thread, whose last key is that of the newest ItemSpace. The listing above
and that of section 6 have them as the fields `high` and `seen`. The last key is read with
`next(reversed(held))`, and `reversed()` takes a dict from Python 3.8 on. So a model exported
with the cap code needs Python 3.8, where a default export runs on 3.7 (D5 in section 12.6).
Since F1 modelx itself requires Python 3.10 (decision 50), so this is no limit of the
option any more.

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
  handle records the generation and raises `ItemDiscardedError` when it no longer matches.
- **In use.** A call made through a handle marks the ItemSpace as in use until it returns. An
  ItemSpace in use cannot be reused; the request that would do so raises `ItemInUseError`.
  This catches a formula of one point asking for more points than the cap can hold. A formula
  that touched 9 other points under a cap of 7 gave 30 wrong values out of 30 without the
  handle, and stopped with an error 30 times out of 30 with it.
- **Calls inside a point do not go through the handle.** Cells calling Cells on `self` are as
  fast as today.
- **Generated, not generic.** The handle class has one checked forwarding method per Cells,
  generated with the Space class. A generic handle that looks each Cells up by name costs 0.38
  µs per call from outside; the generated one costs 0.02 µs (section 10.3).
- **What it changes for users.** `Projection[i]` is a handle, not the Space object, so
  `type()` and `isinstance` checks on it give a different answer.
- **What a handle gives** (settled in D6). It has a method for each Cells. Anything else
  is read from the ItemSpace: a parameter, a Reference, and `_parent`, `_model` and
  `_name`. `_space` is the handle itself, and `_cells` has the handle's methods: read
  from the ItemSpace, the two would give the object away.
- **A child Space is read as a handle** (settled in G2). `Projection[i].Assumptions` is a
  handle of the child Space, at any depth, made from the handle it is read from. It has a
  method for each Cells of the child Space, and reads anything else from the object of
  that Space. It is stale when the ItemSpace is, and raises with the message of the
  ItemSpace. A Cells that is called through it marks the ItemSpace as in use. Its
  `_parent` is the handle it was read from. Each read makes another handle, so
  `h.Assumptions is h.Assumptions` is false.
- **What a handle does not take** (settled in D6):
  - It cannot be asked for an ItemSpace. `Projection[1][5]` raises `TypeError` under a
    cap, where without one it gives an ItemSpace with the values of `Projection[5]`.
  - It takes no assignment. `Projection[1].x = value` raises `AttributeError`, where on
    the object the value would stay when the object is given to the next key.
  - It reads none of Python's own double-underscore names from the ItemSpace.
- **Not covered.** A formula that returns its own Space, `_space`, gives its caller the
  object itself. Nothing checks what a Cells returns. A Reference that refers to a Space
  or to a Cells of the same ItemSpace is read from a handle as the object too, where the
  same Space read by its name is a handle (decision 52). fumitoh/modelx#347 has a way to
  cover it (section 12.9, G2).
- **No switch** (decision 29). A Space with a cap always returns the handle. The prototype
  had a setting that turned it off, `_mx_checked`, for the measurements of section 10.3 and
  to reach the object in tests. Turning it off saves 24 to 27 ns per Cells call from
  outside a model point, which did not show end to end, and brings back the wrong values
  of the table above. A script that wants the object itself runs without a cap:

  | Export | Cap of the Space | `Space[args]` returns | Handle classes in the export |
  | --- | --- | --- | --- |
  | `use_item_cap=False` | No cap to set | The ItemSpace itself | None |
  | `use_item_cap=True` | `None` | The ItemSpace itself | Generated, not used |
  | `use_item_cap=True` | A number | The handle | Generated and used |
- **Trees.** The handle has to cover child Spaces (section 5.9) and nested ItemSpaces
  (section 5.10) too. It covers child Spaces since G2. Nested ItemSpaces are for H3.

### 5.5 Threads

- **`Space[args]` uses the set of the thread that makes the call.** Each thread has its own
  set of ItemSpaces, up to the cap. `Space[args]` looks the key up in the calling thread's set
  and, if it is not there, creates or reuses an ItemSpace in that set. Nothing is configured:
  the driving script allocates model points to threads simply by which thread asks for them.
  Two threads can then never use the same ItemSpace by mistake. The number of threads can
  still be given as a limit.
- **The alternative was a table of key ranges**, set up beforehand, with `Space[args]`
  choosing the set by the key and not by the calling thread. The table would have to match
  what the script does, and a thread that asked for a key in another thread's range would
  work on that thread's ItemSpaces at the same time as it does. It was not prototyped.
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
- **A locked Space cannot have a cap** (decision 39). The ItemSpaces of a capped Space are
  private to a thread, and the lock is for Spaces that threads share. A locked Space can
  still be a parameterized Space and have ItemSpaces without a cap, as today. With the
  option on, a locked Space and every Space below it are generated as today, without the
  cap code: its ItemSpaces are in the dictionary of the Space, under the lock,
  `_mx_item_cap` is `None`, and `_mx_set_item_cap()` raises.
- **Create shared state before the threads start.** The per-thread store of a capped Space and
  the dict caches of a Space written by several threads were created up front in the tests;
  generated code should not create them at the first use by a formula. The dict caches
  belong in `__init__`. The per-thread store is made by the method that sets the cap, the
  first time a cap is set (section 6), so a Space that never had a cap has none.
- **Totals do not depend on the number of threads**, because the chunks are added in chunk
  order. All thread runs gave bit-identical totals.
- **The cap is set before the threads start** (decision 31), and the method makes the
  per-thread store then. A change of cap that reaches threads that are running is not built
  for now (section 5.12).
- **Sample scripts.** Section 5.14 has two: a total over the model points calculated on a
  thread pool, as a function of the driving script and as a Cells of the model.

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
  multiply (section 5.10).
- **Speed falls as the cap grows**: 69 µs per point at cap 1 and 10, 77 µs at 100, 82 µs at
  1,000 (section 10.5). The likely reason is that the ItemSpace being worked on is no longer
  in the CPU's fast cache.
- So the default for a stream run is cap 1, raised only as far as the formulas need.

### 5.8 Discarding everything at a boundary

A separate action, `Space._mx_clear_items()` (decision 24), that discards all ItemSpaces
the calling thread holds for a Space and restarts the ordering check. For a Space that has
no cap it empties the dictionary of the Space (decision 22, below). The driving script
calls it where it knows a chunk is finished.
It is cheap, because it clears no values: it drops the objects (decision 47, below). It is also
what reuse does to nested ItemSpaces, without the refusal of decision 21 (section 5.10), and
what a change of cap does in every thread (section 5.12).

Decision 21:

- **In use.** If an ItemSpace of the thread is being calculated, the action raises the error
  of section 5.4 and discards nothing.
- **Handles.** The handles issued for the discarded ItemSpaces go stale at once, although
  their objects keep the values. Otherwise a handle taken before the discard would keep
  working for good, because the object is dropped and never reused.

With both, the action is the routine that a change of cap would use (section 5.12; not
built for now). Making the handles stale is one
step per ItemSpace: discarding 1,000 took 155 µs, against 76 µs without it (section 10.12).

Decision 47, the objects of the discarded ItemSpaces are dropped:

- **What was there before.** D4 first kept them in a free list of the thread, and a request
  below the cap reused one before it created an object.
- **Why it went.** The free list served only a script that calls the action repeatedly. A
  run without the action reuses the object of the oldest ItemSpace at the cap, and never
  has a free one: 40,000 points of the exported `BasicTerm_SC` at a cap of 1,000 peaked at
  218 MB with the free list and without it. The list also kept all the values in memory
  after the last call.
- **What it costs.** A dropped object refers to itself, by `_space` and by `_mx_roots`, so
  only the garbage collector releases it. An object that became old while it was held waits
  for a full collection, which Python 3.13 puts off until the objects that wait are a
  quarter of those that survived the last one. An ItemSpace of `BasicTerm_SC` counts as two,
  whatever its values take. With the action after each of 40 chunks of 1,000 points, at a
  cap of 1,000 (CPython 3.13.9, Windows, one thread, plain Python):

  | | Peak | After the last call |
  | --- | ---: | ---: |
  | With the free list | 215 MB | 214 MB |
  | Dropped | 1,893 MB | 288 MB, depends on when the collector ran |
  | Dropped, and the script calls `gc.collect()` after the action | 204 MB | 6 MB |

- **What to tell the user** (F1). A script that calls the action repeatedly under a large
  cap should call `gc.collect()` after it.

Decision 22, for a Space that has no cap:

- **The action empties the dictionary of the Space.** The dictionary is shared, so the
  ItemSpaces are gone for every thread. A thread that is using one keeps its object, and
  the values in it stay right. Asked for again, an ItemSpace is created and calculated
  again.
- **Why.** Nothing else deletes every ItemSpace of such a Space. An exported model has only
  `del Space[args]`, and a compiled one cannot even list what exists (section 10.13).
  `del Space[args]` acts on the dictionary too where the Space has no cap, and does
  nothing under a cap (decision 46).
- **No error for an ItemSpace in use.** Without a cap `Space[args]` returns the ItemSpace
  itself, as today, and nothing marks it as in use.
- **A Space that never had a cap** gets no per-thread store from the action, and is no
  slower after it.
- **A change of cap and a thread that catches up**, in the form that is not built for now
  (section 5.12), discard the calling thread's own only. The method that sets the cap
  empties the dictionary itself.

Decision 23, for a model exported without the cap code (decision 13): the action exists
there too. No Space of such a model has a cap, so it empties the dictionary of the Space,
as in decision 22. On a Space without parameters it does nothing. A script that calls the
action at its boundaries therefore runs on either kind of export, and an export without the
cap code has a way to delete every ItemSpace of a Space, which it lacks today (section
10.13).

It is deliberately not the rule for what happens when the cap is reached; see section 9.

### 5.9 An ItemSpace with child Spaces

Two kinds of Space can sit below an ItemSpace. This section is about the first, section 5.10
about the second.

```text
Projection[i]                 an ItemSpace
├── Assumptions               a child Space: it has no parameters            this section
└── InnerProj                 a parameterized child Space                    this section
    └── InnerProj[t0]         a nested ItemSpace                             section 5.10
```

A child Space is part of its ItemSpace. It is created with it and its Cells are calculated from
the ItemSpace's arguments. One without parameters has no ItemSpaces, no cap and no ordering
check of its own.

When the ItemSpace is reused for new arguments, two things have to be done for each child
Space, at every depth below it:

1. **Clear the child Space.** Its Cells hold values of the old arguments.
2. **Assign the new arguments on the child Space.** The exporter stores a copy of every
   enclosing argument on each Space of the tree (`inherited_param_names`), and the formulas of
   the child Space read that copy.

Leaving out either one gave wrong values with no error (section 10.8).

- **The References are not copied again.** A new ItemSpace copies the References of its
  Space when it is created, and a reused one keeps those it had. By decision 28 a Reference
  is assigned only before any run, when no ItemSpace exists yet, so an ItemSpace, new or
  reused, always has the References its Space had when the run began. Copying them again at
  reuse is what assigning a Reference after a run would need first (fumitoh/modelx#304,
  section 10.15).
- **A parameterized child Space is also a child Space.** `Projection[i].InnerProj` has Cells of
  its own, which a formula can call without creating an ItemSpace, and its own copies of the
  arguments. Steps 1 and 2 apply to it. Section 5.10 is about the ItemSpaces created from it.
- **The handle has to cover the child Spaces.** A reference kept to a child Space returned
  0.03 for 0.02 after its ItemSpace was reused. `handle.Assumptions` therefore has to be a
  handle as well, invalid once the ItemSpace has been reused. It is one since G2 (section
  12.9). A Reference to a child Space is still read as the object (decision 52).
- **Size and time.** The cap counts ItemSpaces, and each one has the size of its whole tree.
  Clearing takes time in proportion to the tree. Generated code should clear the child Spaces
  by direct calls, which the exporter can emit because it knows the static tree, and could skip
  a child Space in which nothing was calculated.

### 5.10 An ItemSpace with nested ItemSpaces

A nested ItemSpace is an ItemSpace of a parameterized child Space, such as
`Projection[i].InnerProj[t0]`. It is created on demand, and it has arguments of its own besides
those of the ItemSpaces that enclose it. Its parameterized Space can be given a cap of its own.

One thing is needed, when the outer ItemSpace is reused:

3. **When the outer ItemSpace is reused, discard its nested ItemSpaces.** They were calculated
   for the old arguments of the outer ItemSpace. This is the discarding of everything of
   section 5.8, applied to every parameterized Space in the tree of the outer ItemSpace, with
   or without a cap of its own. The objects are dropped, as section 5.8 drops them (decision
   53). Step 3 makes no check for an ItemSpace in use and raises nothing ("Step 3 and an
   ItemSpace in use", below).

Leaving it out gave wrong values with no error (sections 10.8 and 10.23).

There was a step 4, and decision 53 took it away:

4. *When a nested ItemSpace is reused, copy the enclosing ItemSpaces' arguments onto it
   again.* Decision 12 first kept the objects of the nested ItemSpaces when the outer
   ItemSpace was reused, and the next outer point took them one by one. An object taken so
   had the copies of the outer arguments of an earlier point, and without step 4 it gave
   wrong values (section 10.8).

No object needs it now, because none outlives a reuse of an ItemSpace above it:

- A nested ItemSpace gets its copies of the enclosing arguments when its object is made. It
  takes them from the ItemSpaces above it, as they are then.
- The object is used again only by the cap of its own Space, inside the same outer
  ItemSpace. That reuse clears it and assigns its own arguments, as every reuse does.
- Every reuse of an ItemSpace above it, at any level, drops it first, by step 3. So an
  object that is there was made after the ItemSpaces above it got their present arguments.
- With three levels: when the cap of the middle Space reuses one of its ItemSpaces, step 3
  applies to the tree of that ItemSpace, and the ItemSpaces nested in it are dropped. When
  the outermost is reused, those of the middle level are dropped, and the third level goes
  with them.

This was checked on a prototype that has step 3 and no step 4 (section 10.23). Three
levels, nested Spaces with caps of their own and without, a parameterized Space below a
child Space, and a nested Space whose parameter has the name of the outer one gave no wrong
entry in 21 runs, and none under 8 threads.

- **A nested ItemSpace can have child Spaces of its own.** Section 5.9 then applies to it:
  steps 1 and 2 for its child Spaces when the cap of its own Space reuses it.
- **Deeper nesting follows the same rules.** A nested ItemSpace that contains a parameterized
  Space is the outer ItemSpace for it. Two levels were tested first (section 10.8), and three
  on the prototype of decision 53, as logic only (section 10.23).
- **Where nested ItemSpaces are held.** On the parameterized child Space object inside each
  outer ItemSpace. Only a top-level Space needs a per-thread store; a nested one already
  belongs to one thread's ItemSpace when the outer Space is capped.
- **A nested object lives no longer than the arguments of the ItemSpaces above it.** It
  belongs to one outer ItemSpace and never passes to another. With an outer cap of 3, each
  of the three outer ItemSpaces keeps the nested ItemSpaces of its own point while it is
  held, so those of three points are in memory. When the fourth point reuses the outer
  ItemSpace of the first, the nested ItemSpaces of the first are dropped, and those of the
  fourth are made.
- **Caps multiply.** Outer cap 4 and nested cap 2 hold 8 nested ItemSpaces. Caps are therefore
  set per Space.
- **Where the cap of a nested Space is kept** (decision 32). It is a field of each Space
  object, as for a top-level Space. The script sets it on the Space the modeler defined,
  `Projection.InnerProj._mx_set_item_cap(10)`, before any calculation (decision 31). The
  `InnerProj` object inside each outer ItemSpace takes the value from the Space it is copied
  from when the outer ItemSpace is created, in the step that copies the References, and
  keeps it when the outer ItemSpace is reused. On the test model, 8 combinations of an
  outer and a nested cap gave the same values and the same numbers of objects as a cap kept
  per class (section 10.18). That run kept the objects of the nested ItemSpaces, as decision
  12 then had it. The setting of the ordering check has to be copied in the same way; that
  was not run.
- **A nested Space reuses objects only by a cap of its own** (decision 53). Without one it
  holds all the nested ItemSpaces of the current outer point, and when the outer ItemSpace
  moves to the next point their objects are dropped. The next point makes all of its nested
  ItemSpaces anew. So "no cap" means for a nested Space what it means for any Space: no
  limit, and no reuse. With a cap, the Space reuses its objects among the nested ItemSpaces
  of one outer point, and makes as many as the cap for each outer point.

  The four combinations of an outer and an inner cap, as run on the prototype (section
  10.23):

  | Outer Space | Inner Space | Outer ItemSpaces | Inner ItemSpaces |
  | --- | --- | --- | --- |
  | Has a cap | Has no cap | Reused | Not reused. They are made anew for each outer point, and dropped at the next |
  | Has a cap | Has a cap | Reused | Reused among the inner ItemSpaces of one outer point. When the outer ItemSpace moves to its next point they are dropped, and up to the cap of them are made anew |
  | Has no cap | Has a cap | Not reused. Each is made once and kept, as today | Reused inside each outer ItemSpace, which holds up to the inner cap of them for a thread |
  | Has no cap | Has no cap | Not reused | Not reused. As today, on the path without a cap |

  The second row was asked of the maintainer, and confirmed: the objects of a nested Space
  that has a cap are dropped too, and are not kept for the next outer point. Keeping them
  would bring step 4 back for them.

  What it costs without a cap, on `TradLife_A_EX1`. For `risk_margin(0)` each of its first
  model points asks for 160 nested ItemSpaces: 16 values of `t0` times 10 projections.

  - *Objects.* Over 12 model points, 1,921 nested objects are made. Keeping them, as
    decision 12 first had it, made 161, all for the first point, with the same results
    (section 10.8).
  - *Time.* In the pure-Python export, making and dropping the 160 costs 1.6 ms of the 60.6
    ms that a point takes. In the compiled model an ItemSpace is far larger and costlier to
    make (section 10.7), so it matters more there. That was not measured for this model:
    H4 measures it.
  - *Memory.* A dropped object refers to itself, so only the garbage collector releases it
    (section 5.8). After those 12 points 30 MB were waiting for the collector, where the
    run that kept the objects had grown by 1.8 MB. The cap does not bound what waits. On
    the prototype of decision 53 it was 149 MB after 60 points, and up to 1.8 GB during
    240 points, of which the later ones ask for up to 1,030 nested ItemSpaces each (section
    10.23).
  - *A run without a cap leaves as much today*, when the script deletes each point after
    use, as lifelib's run scripts do: 275 MB after the same 60 points, and up to 1.7 GB
    during the 240. The outer cap does not add to the garbage of such a script, and does
    not take it away.

  What a script does about the garbage:

  - *It gives the nested Space a cap* (H2), where the formulas ask for the nested
    ItemSpaces in an order that a cap can follow. `TradLife_A_EX1` needs 10 (below). A
    point then makes 10 nested objects and not 160 or more: 1.0 MB after the 60 points,
    and 7.6 MB at most during the 240.
  - *Or it calls `gc.collect()`* after each point, or every few. After each point, what is
    in memory is what one point holds: 7 MB over the 60 points, and 382 MB at the largest
    of the 240. A call took 62 to 98 ms where a point took 36 to 85 ms, because a full
    collection looks at every object of the process. A call every 10 points kept the first
    60 within 28 MB, and did little for the large points.
  - *Or it leaves it to the collector*, where the memory is there.

  Freeing the dropped objects at once, as section 8.1 does for `del`, is not in the plan
  (sections 12.10 and 12.11).

  `del` of one of these nested ItemSpaces drops its object too, as for any Space without a
  cap (decision 36, section 5.11).
- **A nested cap that is too small recomputes silently** when the ordering check is off.
  `TradLife_A_EX1` asks for 10 nested ItemSpaces per valuation time and comes back to the base
  one for every risk. With a nested cap of 8 it returned identical results but calculated 176
  nested ItemSpaces per point instead of 160, and 256 with a cap of 1. With the ordering check
  on, both raise at once. The cap it needs is 10.
- **The ordering check of a nested Space** restarts when its outer ItemSpace is reused:
  step 3 restarts it. Its keys are tuples of several arguments; section 5.3 says how they
  are ordered.
- **The handle has to cover the nested ItemSpaces.** A reference that a script keeps into
  the tree gives wrong values once the outer ItemSpace is reused. The parameterized child
  Space itself is reused with its ItemSpace, as any child Space is. A nested ItemSpace is
  dropped: the kept object still returns what it had calculated, and what it calculates
  afterwards it reads from the ItemSpaces above it, which have the new arguments. On the
  prototype that gave 20 for 10 (section 10.23). With the objects kept, as decision 12
  first had it, such a reference returned 311.69 for 305.89. A handle into the tree is
  therefore invalid once any enclosing ItemSpace has been reused, which is one comparison
  per level of nesting.
- **In use, up the tree.** A call into a nested ItemSpace has to mark its enclosing
  ItemSpaces as in use as well (H3). Not tested.
- **Step 3 and an ItemSpace in use.** `_mx_clear_items()` raises when an ItemSpace of the
  thread is in use, and discards nothing (decision 21). Step 3 does not raise: it has no
  check, because it must not stop. By the time it runs the reuse has begun. On the
  prototype, with `_mx_clear_items()` itself as step 3, a Cells of a nested ItemSpace that
  asked the outer Space for another point got `ItemInUseError` from the middle of the
  reuse. The outer object was then cleared, had the new arguments, and was held under no
  key (section 10.23).
  - *The refusal is made once, before anything changes.* The request that would reuse an
    ItemSpace raises `ItemInUseError` when that ItemSpace is in use (section 5.4, since
    D6). With the mark going up the tree, an ItemSpace is in use whenever one nested in it
    is. So that one check stands for the whole tree, and a reuse is refused as a whole or
    done as a whole.
  - *Until H3 the mark does not go up.* A call that enters at a nested ItemSpace marks
    nothing above it. If its formula asks for more outer points than the outer cap holds,
    the outer ItemSpace is reused under it, and step 3 drops the nested ItemSpace while it
    is calculated. It goes on, on an object that no Space holds, and reads the ItemSpaces
    above it with their new arguments: `(20, 20)` for `(20, 10)` on the prototype, with no
    error. A call that enters at the outer ItemSpace marks it, and is refused as today.
  - *A nested Space without a cap* marks nothing of its own, as any Space without a cap
    (decision 22). Under an outer cap its ItemSpaces are reached through the handle of the
    outer ItemSpace, which H3 extends down the tree.
- **References returned by a Space formula** (as lifelib's `nestedlife.InnerProj` does) are
  not exported today: the exported model raises `AttributeError`. If the exporter supports
  them later, they depend on the arguments and must be set again on reuse.
- **References from a nested Space to its enclosing Space** (fumitoh/modelx#297). In the
  exported model, a Reference from a nested parameterized Space to its enclosing Space, or to a
  child Space or a Cells of it, is bound to the enclosing ItemSpace. That is the intended
  behaviour, and the exported model needs no change. modelx itself binds such a Reference to
  the static Space; that is the bug of #297, to be fixed in modelx.
  - The cap needs nothing for these References. They point into the outer ItemSpace that the
    nested ItemSpace belongs to, and a nested object is dropped before that ItemSpace gets
    other arguments. On the prototype of decision 53, seven combinations of caps gave the
    same results as the export without the cap code (section 10.23). With the objects kept,
    five had (section 10.8).
  - Until modelx is fixed, a model with such a Reference gives different results in modelx and
    in its export, so its export cannot be checked against modelx. lifelib's `TradLife_A_EX1`
    does not use one: it reaches the outer projection with `_space._parent._parent`.

### 5.11 `del Space[args]`

Decision 46, which replaces decision 18. On a capped Space, `del Space[args]` does nothing.

- **Any key.** Held by the thread, discarded, never created, held by another thread, or no
  key that the Space can have: nothing happens, and no error is raised.
- **The ItemSpace stays held**, with its values and its handles, until the cap discards it
  in its turn or `_mx_clear_items()` does (section 5.8). The order of creation does not
  change.
- **Asking for it again** gives the ItemSpace that is held, with the values it has. Nothing
  is calculated again. A script that deleted an ItemSpace in order to calculate it again
  calls `_mx_clear_items()` under a cap.
- **Never an error.** No ItemSpace is discarded, so the errors of sections 5.3 and 5.4 are
  not raised by `del`.
- **Threads.** It touches nothing, in any thread.
- **Cap `None`.** As today: the ItemSpace is taken out of the dictionary of the Space and
  its object is dropped. A key that is not there raises `KeyError`. Asking again creates
  and calculates it again.
- **A nested Space without a cap** is a Space without a cap (decision 36): `del` of one of
  its ItemSpaces drops the object, as today (section 10.19). Since decision 53 the move of
  the outer ItemSpace to its next point drops the objects as well (section 5.10). A script
  that wants the objects reused gives the nested Space a cap.

With a cap of 3:

| Step | Held | Objects |
| --- | --- | --- |
| Create 1, 2, 3 | 1, 2, 3 | 3 |
| `del Projection[2]` | 1, 2, 3 | 3. Nothing changes. |
| Ask for 2 | 1, 2, 3 | 3. The same object, and nothing is calculated. |
| Ask for 4 | 2, 3, 4 | 3. The oldest created, 1, went. |
| Ask for 5 | 3, 4, 5 | 3. 2 went in its turn, not before. |

Why. `del` was added to the exported model to free the memory of an ItemSpace, and lifelib's
run scripts call it after each point (section 10.11). Under a cap the cap bounds the memory,
so `del` has no use of its own there. Only the scripts that already call it have to keep
working, and the cap is a setting of the run: with `del` doing nothing they run unchanged.

What it costs. With `del` after each point, a thread keeps up to the cap of ItemSpaces,
where under decision 18 it kept one object. Memory held after 2,000 model points of the
exported `BasicTerm_SC`, each deleted after use (section 10.11):

| Cap | Decision 18 | Decision 46 |
| --- | ---: | ---: |
| `None` | 0.1 MB | 0.1 MB |
| 1 | 0.1 MB | 0.3 MB |
| 10 | 0.1 MB | 2.0 MB |
| 1,000 | 0.1 MB | 187 MB |

- It is what the cap holds without any `del`: 0.19 MB for each ItemSpace.
- Nothing frees it early. `_mx_clear_items()` keeps the values until the objects are
  reused (section 5.8). A script that needs less memory sets a smaller cap.
- In the compiled model an ItemSpace of `BasicTerm_SC` is an object of 37,488 bytes
  (PR C1 of section 12), so about 0.4 MB at a cap of 10 and 37 MB at 1,000, before the
  Python objects that its Cells cache. Measured in E1 (section 12.7), with those objects:
  0.13 MB at a cap of 1, 0.47 MB at 10 and 38.1 MB at 1,000.

Decision 18 had `del` discard the ItemSpace at once and keep its object as the first to be
reused, so that "ask, use, `del`" ran on one object whatever the cap. It was built and
tested, on the prototype (section 10.11) and in D4, and was taken out at the review of D4.
Section 9 has the alternatives.

### 5.12 Changing the cap

Decisions 31 to 35. For the moment the cap may be changed only before any calculation:
before any Cells is calculated and before any ItemSpace is created. The method that sets it
stores the value and does nothing else.

- **How it is set.** By `Space._mx_set_item_cap(cap)` (decision 24), a method that takes
  `None` or a positive integer. Any other value raises `ValueError`, and a mistyped name
  raises as any missing method does. `Space._mx_item_cap` reads the cap, as `None` or the
  number, and cannot be assigned. A model exported without the cap code has no cap to set
  (decision 13): there the method raises an error that says so, and it does the same on a
  Space that has no parameters (decision 23). `_mx_item_cap` is `None` in both cases.
- **What the method does** (decision 33). It checks the value and stores it. The first time
  a cap is set it makes the per-thread store of the Space, so the store exists before any
  thread starts. It discards nothing and counts nothing.
- **A nested Space** (decision 32). The cap is set on the Space the modeler defined. Each
  object inside an outer ItemSpace takes it when that ItemSpace is created (section 5.10).
- **If the rule is broken.** The rule is stated in the documentation only (decision 35):
  nothing in the method refuses a change made after ItemSpaces exist. Such a change
  discards nothing. On the
  prototype no value was wrong in 30,000 random steps, on one thread. What it costs is
  memory: a thread keeps as many objects as the largest cap it has had, ItemSpaces created
  without a cap stay in the dictionary of the Space while a cap is set, and a nested cap
  does not reach the outer ItemSpaces that exist (section 10.18).

**Not built for now: a cap that changes between runs.** Decisions 19 and 20 describe it,
and lifting the rule of decision 31 needs it (fumitoh/modelx#307). A change of cap then
discards every ItemSpace of the Space:

- **The value it already has.** Nothing happens, and nothing is discarded.
- **The calling thread.** Everything it holds is discarded at once, as by the action of
  section 5.8. The handles issued for them go stale at once, the ordering check starts
  again, and the thread keeps no more objects than the new cap: none when the new cap is
  `None`.
- **ItemSpaces created without a cap.** The dictionary of the Space is emptied at once,
  whichever thread created them.
- **Other threads.** Each discards what it holds, in the same way, at its next
  `Space[args]` or `del Space[args]`, whatever the new cap is. It finds the change by
  comparing a counter that the Space keeps with the value it saw last. It does so before it
  chooses between the dictionary of the Space and its own set (decision 20), so a cap set
  to `None` reaches it too. Until then its ItemSpaces stay in memory and its handles work.
- **In use.** An ItemSpace that is being calculated is not discarded (section 5.4). The
  method raises that error and changes nothing. A thread that finds the change while it is
  using one of its ItemSpaces raises it at that request and discards nothing; its first
  request after the calculation applies the change.
- **Asking again.** An ItemSpace discarded this way can be asked for again. It is created
  and calculated again.
- **When.** Between runs, while no other thread is calculating. A thread that is in the
  middle of a request when the cap changes finishes that request under the old setting. An
  ItemSpace that it was creating without a cap is then left in the dictionary of the Space
  until the next change of cap (section 10.12).
- **What the comparison costs.** About 3 ns at a request for a Space with a cap. A Space
  whose cap was removed still makes it, and looks up the thread's set to do so: 36 ns at a
  request. A Space that never had a cap makes none (section 10.12).
- **With child Spaces or nested ItemSpaces.** Each tree is discarded as in sections 5.9 and
  5.10. Not prototyped. The cap and the counter of a nested Space would then be read from
  the Space the object was copied from (section 10.17).

With a cap of 5, on the prototype (section 10.12):

| Step | Held by the thread | Objects |
| --- | --- | --- |
| Ask for 1 to 5 | 1, 2, 3, 4, 5 | 5 |
| Set the cap to 2 | Nothing. The handles taken for 1 to 5 raise. | 2 |
| Ask for 1, 2 and 3 | 2, 3 | 2 |
| Set the cap to 2 again | 2, 3 | 2 |
| Set the cap to `None` | Nothing | 0 |

Why this one. A change of cap is rare, so what it keeps matters less than a rule that is
simple to state and to build and that holds in every thread. Refusing the change while
ItemSpaces exist takes more code once every thread is checked, and a script that keeps a
thread pool alive would have to discard in each of its threads first. Keeping the newest
ItemSpaces takes about as much code as this design but has more cases. Section 9 has the
three others.

### 5.13 The two errors

Decision 30. The cap raises two errors of its own.

| Error | Base class | Raised when |
| --- | --- | --- |
| `ItemDiscardedError` | `LookupError` | `Space[args]` is refused by the ordering check (5.3), or a handle is used after its ItemSpace was discarded (5.4) |
| `ItemInUseError` | `RuntimeError` | An ItemSpace that is being calculated would have to be discarded: by the cap, by `_mx_clear_items()` (5.8), and, in the form that is not built for now, by a change of the cap or of the order (5.12). `del` discards nothing under a cap (5.11) |

- **Where a script gets them.** From the `_mx_sys` module of the package, which is loaded
  when the package is imported:

  ```python
  from BasicTerm_SC_nomx import mx_model
  from BasicTerm_SC_nomx._mx_sys import ItemDiscardedError, ItemInUseError
  ```

  `_mx_sys.py` is the same hand-written file in every export, so the two classes are there
  with or without the cap code, like the members of decision 23. Without the cap code they
  are never raised.
- **Not in the package itself.** `from BasicTerm_SC_nomx import ItemInUseError` does not
  work. The namespace of the package holds the name of the model and the names of its
  macros, which the modeler chooses, and a macro of the same name would take the place of
  the class (section 10.16).
- **No `_mx_` prefix.** They are in a module, not on a Space object beside the model's own
  names.
- **Without an import.** `except LookupError` and `except RuntimeError` catch them. Each
  exported package, and each compiled one, has its own two classes, so this is also how a
  script that runs several packages catches them all.
- **The base class of the first** is `LookupError` itself. As an `IndexError` the error
  would end `list(Space)` and `x in Space` at the refused key with no error, and as an
  `AttributeError` it would make `hasattr` on a stale handle answer `False` (section 10.16).
- **The error of decision 23**, raised where a cap is set on a model exported without the
  cap code, is a plain `RuntimeError` and is not one of the two.

### 5.14 Sample scripts: a capped model on a thread pool

Two forms of the same run: the total of `pv_net_cf()` over the model points of lifelib's
`BasicTerm_SC`, with the points calculated on a pool of threads under a cap. Both use the
names of decisions 13 and 24. `_mx_set_item_cap()` is in the exported model since D3 and in
the compiled one since E1. The option of `Model.export` came with F1: until then only the
`Exporter` took it (section 12.1). Section 10.21 has what was run on the prototype.

**As a function of the driving script.**

```python
from concurrent.futures import ThreadPoolExecutor

# The model was exported in modelx with
#     m.export("BasicTerm_SC_nomx", use_item_cap=True, locked_spaces=["Data"])
# and compiled with mx2cy.
from BasicTerm_SC_nomx_cy import mx_model

proj = mx_model.Projection
proj._mx_set_item_cap(1)                      # before any calculation: one ItemSpace per thread


def total_pv(proj, n_points, threads=4, block=64):

    def values(start):                        # runs on a pool thread
        stop = min(start + block, n_points)
        return [proj[i].pv_net_cf() for i in range(start, stop)]

    tot = 0
    with ThreadPoolExecutor(threads) as pool:
        blocks = pool.map(values, range(0, n_points, block), buffersize=2 * threads)
        for block_values in blocks:           # blocks come back in the order of the points
            for v in block_values:
                tot += v
    return tot


print(total_pv(proj, 10_000))
```

**As a Cells of the model.** In modelx, the Cells is defined and the model is exported:

```python
import modelx as mx
from concurrent.futures import ThreadPoolExecutor

m = mx.read_model("BasicTerm_SC")             # lifelib's model

S = m.new_space("Summary")
S.proj = m.Projection                         # References of the Space
S.n_points = 10_000
S.threads = 4
S.block = 64
S.ThreadPoolExecutor = ThreadPoolExecutor


@mx.defcells(space=S)
def total_pv():

    def values(start):                        # runs on a pool thread
        stop = min(start + block, n_points)
        return [proj[i].pv_net_cf() for i in range(start, stop)]

    tot = 0
    with ThreadPoolExecutor(threads) as pool:
        blocks = pool.map(values, range(0, n_points, block), buffersize=2 * threads)
        for block_values in blocks:           # blocks come back in the order of the points
            for v in block_values:
                tot += v
    return tot


m.export("BasicTerm_SC_nomx", use_item_cap=True, locked_spaces=["Data"])
```

Then the compiled model is run:

```python
from BasicTerm_SC_nomx_cy import mx_model as m

m.Projection._mx_set_item_cap(1)              # before any calculation: one ItemSpace per thread
print(m.Summary.total_pv())
```

Why they are written this way:

- **The pool calculates, the caller adds.** `map` returns the blocks in the order of the
  points, so the additions happen in the order of a one-thread loop and the total is the
  same, bit for bit (section 10.21).
- **Blocks, not single points.** Handing over one point at a time costs too much. On
  free-threaded Python 3.14, over 10,000 points of the compiled model with its shared
  arrays read in place (fumitoh/modelx-cython#69), 4 threads reached 2.21 times the speed
  of the one-thread loop with one task per point, and 3.49 times with blocks of 64.
- **`buffersize` limits how far ahead the pool runs**, so the results that wait to be added
  stay few. It exists from Python 3.14. Without it `map` hands every block to the pool at
  once; the formula then also runs on Python 3.13.
- **Added in a loop, not with `sum()`.** Since Python 3.12 `sum()` rounds floats in another
  way, and its total differed from the loop's by 1.4e-09.
- **The cap is set first** (decision 31) and is per thread (decision 3). With a cap of 1 and
  4 threads, 4 ItemSpaces exist at a time. The sets of the pool threads are released when
  the pool ends, and the garbage collector frees them at its next run.
- **The ordering check passes.** Each pool thread takes its blocks in rising order, so its
  keys ascend (section 5.3).
- **`Data` is locked, `Summary` is not** (section 5.5). Every thread reads `Data`. The
  Cells of `Summary` runs on the calling thread and waits for the pool.
- **The Cells is not for modelx itself.** modelx is not safe to use from several threads,
  so `total_pv()` is calculated in the exported or the compiled model only.
- **The References of `Summary`**, such as `n_points`, are those of the modelx model. In
  the exported model they are assigned only before any run (decision 28).

## 6. Generated code, as prototyped

The prototype patched the mx2cy output of `BasicTerm_SC` (Cython pure Python mode). Seven
names are decided (decisions 24, 25 and 30): `_mx_set_item_cap`, `_mx_item_cap`,
`_mx_clear_items`, `_mx_set_item_order`, `_mx_item_order`, `ItemDiscardedError` and
`ItemInUseError`. The other names are
placeholders, among them `_mx_cap`, the field that holds the cap as a number, with 0 for
`None`, and `_mx_ordered`, the field that says whether the ordering check is on, which is
set to true when a Space object is made. The prototypes of sections 10.9 to 10.13 were run under earlier
names for the three: `_mx_set_max_cache`, `_mx_max_cache` and `_mx_discard_all`. The last
build has the names of this section and gives the same results (section 10.13). The
prototypes up to section 10.15 called the two error classes `DiscardedError` and
`ReentrantError` and defined them in the generated module; the build of section 10.16 has
them as listed here, in `_mx_sys.py`, and gives the same results. The
prototypes also kept a setting that turns the handle off, which the listing does not have
(decision 29); the listing is the prototype with the handle on. It is the build of section
10.18, in which the two setters store the value (decision 33). The builds before it counted
the changes of cap and discarded on a change; that code is at the end of this section.
The listing differs from that build in three things: the order of creation, which it keeps as
decision 45 has it, `__delitem__`, which does nothing under a cap (decision 46), and the
objects that are discarded, which the builds kept in a free list (decision 47).
Local variables and the fields of the handle are written short here (`w`, `K`,
`st`, `h`, `_w`) so that the sketches can be read; generated code has to give them the `_mx_`
prefix (section 7, Names). The sketches also write the instance as `self`, as today's export
does; by decision 16 generated code names it `_self`. The pure-Python export would carry the
same logic with attribute assignments in place of `memset`.

The pure-Python export is built since, in D2 to D6. Its code differs from the listing in
its names and in two things about the handle. The dict of the thread holds the handles,
each of which has its object, where the listing has the dict hold the objects and each
object keep its handle in `_mx_handle`. And the method of a handle reads the mark and puts
it back, with one call of the Cells, where the listing has two branches. The records of D2
to D6 in section 12.6 say what each fixed. Follow the code where the two differ.

Per-thread record and the errors, in `_mx_sys`. The generated code reaches the errors as
`_mx_sys.ItemDiscardedError` and `_mx_sys.ItemInUseError`, the way it reaches
`_mx_sys.import_module` today. The ItemSpaces a thread holds are kept in creation order by
the dict of the record (decision 45): a dict keeps its keys in the order they were put in,
a key is put in when its ItemSpace is created or reused, and the first key is the oldest.
The builds kept the order as a list linked through the ItemSpaces, with `_mx_older` and
`_mx_newer` in each and `first` and `last` in the record. The two do the same at every step
(section 10.22), and the listing is written with the dict.

```python
class ItemDiscardedError(LookupError): pass
class ItemInUseError(RuntimeError): pass

@cython.cclass
class _TState:                  # what one thread holds for one capped Space
    cache: dict                 # key -> ItemSpace for those that are held, oldest first
    high: cython.longlong       # the key asked for last
    seen: cython.bint           # a key has been asked for since everything was discarded
    way: cython.int             # the way the keys run: 1 upwards, -1 downwards, 0 not known yet

def _mx_state(self):            # a method of the Space: the calling thread's record
    tls = self._mx_tls
    if tls is None:             # the per-thread store, made when a cap is first set
        tls = self._mx_tls = threading.local()
    try:
        return tls.st
    except AttributeError:      # the thread's first use of the Space
        st = tls.st = _TState()
        return st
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

The capped `__call__` of `Projection`, `del`, discarding everything and the two setters, as
in the prototype of section 10.18 (decisions 8, 21, 22, 25 and 31 to 33), but for
`__delitem__`, which is written as decision 46 has it. `Projection`
has one integer parameter, so the ordering check compares with the key asked for last;
section 5.3 gives the form for several parameters.

The measurements of sections 10.1 to 10.9 were made with an earlier form, in which the
record kept the objects in a ring. That form cannot take an ItemSpace out of the middle of
the order, which the `del` of decision 18 needed, and it is no faster (section 10.11). It
also had two "discard all" variants for the comparison in section 10.5. The measurements of
sections 10.11 to 10.21 were made with the linked list, and with the `del` of decision 18.
Nothing leaves the middle of the order now that `del` does nothing under a cap, and the
order stays in the dict of the thread (decision 45).

```python
def __call__(self, idx: cython.longlong):
    w: _c_Projection
    K: cython.longlong = self._mx_cap
    if K <= 0:                                          # no cap
        root = self._mx_itemspaces.get(idx)             # one lookup
        if root is None:
            root = self._mx_new_item(idx)               # today's creation code, as a method
            self._mx_itemspaces[idx] = root
        return root
    st: _TState = self._mx_state()                      # the calling thread's record
    found = st.cache.get(idx)
    if found is not None:
        w = found
    else:
        d: cython.int = 0
        if st.seen:                                     # which way from the key asked for last
            d = 1 if idx > st.high else -1 if idx < st.high else 0
            if self._mx_ordered and (d == 0 or d == -st.way):
                raise _mx_sys.ItemDiscardedError("Projection[%d] is discarded" % idx)
        if len(st.cache) >= K:                          # the cap is reached: the oldest goes
            old = next(iter(st.cache))                  # the first key of the dict
            w = st.cache[old]
            if w._mx_busy:                              # looked at before anything changes
                raise _mx_sys.ItemInUseError(
                    "Projection[%d] would be discarded while it is being calculated" % w.idx)
            del st.cache[old]                           # discard
            w._mx_clear()                               # clear
            w.idx = idx                                 # rebind
        else:
            w = self._mx_new_item(idx)
        st.cache[idx] = w                               # put in last: the newest created
        if d != 0:
            st.way = d                                  # the first step sets the way
        st.high = idx
        st.seen = True
    h = w._mx_handle                                    # one handle per ItemSpace and generation
    if h is None:
        h = w._mx_handle = _GHandle(w, w._mx_gen, idx)
    return h

def __delitem__(self, item):
    if self._mx_cap <= 0:                               # no cap: today's code
        del self._mx_itemspaces[item]
                                                        # under a cap: nothing (decision 46)

def _mx_clear_items(self):                              # the action of section 5.8
    self._mx_discard_own()                              # raises, with nothing discarded, if one is in use
    if self._mx_cap <= 0:                               # no cap: the dictionary of the Space
        self._mx_itemspaces.clear()

def _mx_discard_own(self):                              # what the calling thread holds
    if self._mx_tls is None:
        return                                          # never had a cap: no thread holds anything
    st: _TState = self._mx_state()
    for w in st.cache.values():
        if w._mx_busy:                                  # in use: nothing is discarded
            raise _mx_sys.ItemInUseError(
                "Projection[%d] would be discarded while it is being calculated" % w.idx)
    for w in st.cache.values():                         # dropped, not kept for reuse (decision 47)
        w._mx_gen += 1                                  # and their handles are stale at once
        w._mx_handle = None
    st.cache.clear()
    st.seen = False                                     # the ordering check starts again
    st.way = 0

@property
def _mx_item_cap(self):                                 # for the script to read
    return self._mx_cap if self._mx_cap > 0 else None

@property
def _mx_item_order(self):                               # the ordered parameters, or False
    return ("idx",) if self._mx_ordered else False

def _mx_set_item_order(self, order):                    # the method that sets the ordering check
    names = ("idx",)                                    # generated: the parameters of the Space
    given = order
    if order is True:
        order = names
    elif order is not False:
        try:
            order = None if isinstance(order, str) else tuple(order)
        except TypeError:
            order = None
        if not order or len(set(order)) != len(order) or not set(order) <= set(names):
            raise ValueError("the order must be True, False or a tuple of parameters out of %r, not %r"
                             % (names, given))
    self._mx_ordered = order is not False               # stored: nothing is discarded

def _mx_set_item_cap(self, cap):                        # the method that sets the cap
    if cap is None:
        K = 0
    elif isinstance(cap, int) and not isinstance(cap, bool) and cap >= 1:
        K = cap
    else:
        raise ValueError("the cap must be None or a positive integer, not %r" % (cap,))
    if K > 0 and self._mx_tls is None:
        self._mx_tls = threading.local()                # the per-thread store, before any thread starts
    self._mx_cap = K                                    # stored: nothing is discarded
```

Points of order:

- **The cap decides the path.** A Space without a cap reads the field and takes today's
  path. It has no per-thread store: the store is made when a cap is first set, not by the
  discard action.
- **Without a cap the key is looked up once.** Today's code tests the dictionary and then
  reads it, and a `del` made by another thread between the two raises `KeyError`. The
  discard action empties the dictionary, so it can fall between the two
  as well. With one lookup it cannot, and a request for an ItemSpace that exists is no
  slower: 38 ns against 42 ns for today's code (section 10.13). The exporter's template for
  locked Spaces has a single lookup for the same reason.
- **The ordering check raises for the key asked for last** when that key is not held. The
  builds needed it for a key after its own `del`. Now that `del` does nothing under a cap
  (decision 46), the key asked for last is always held, and the case should not arise. D5
  settles whether the test for it stays.
- **The cap is for the script to read, not to assign.** A direct assignment would skip the
  check of the value and the making of the per-thread store. `_mx_item_cap` is a property
  without a setter, and the field `_mx_cap` is not
  reachable from a script in the compiled model. The same holds for `_mx_item_order` and
  `_mx_ordered`.
- **`Projection` has one parameter**, so its only order is `("idx",)`. For a Space with
  several, `_mx_set_item_order` keeps the tuple and the check of section 5.3 uses it. That
  form was built as logic only (sections 10.8 and 10.14).

What every Space has from the hand-written base class, `BaseSpace` in `_mx_sys.py`
(decision 23). A model exported without the cap code has only these. With the cap code, the
members generated for a parameterized Space class take their place:

```python
@property
def _mx_item_cap(self):
    return None

def _mx_set_item_cap(self, cap):
    raise RuntimeError("this Space has no cap to set: it has no parameters, it is locked, "
                       "or the model was exported without the cap code")

@property
def _mx_item_order(self):
    return False

def _mx_set_item_order(self, order):
    raise RuntimeError("this Space has no ordering check to set: it has no parameters, "
                       "it is locked, or the model was exported without the cap code")

def _mx_clear_items(self):
    try:
        itemspaces = self._mx_itemspaces
    except AttributeError:                              # not a parameterized Space
        return
    if itemspaces is not None:
        itemspaces.clear()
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
            raise _mx_sys.ItemDiscardedError("Projection[%d] is discarded" % self._key)
        return getattr(w, name)

    def pv_net_cf(self):
        w: _c_Projection = self._w
        if w._mx_gen != self._gen:
            raise _mx_sys.ItemDiscardedError("Projection[%d] is discarded" % self._key)
        if w._mx_busy:
            return w.pv_net_cf()
        w._mx_busy = True
        try:
            return w.pv_net_cf()                        # a direct C call in the compiled model
        finally:
            w._mx_busy = False
```

Reuse of a tree, with the steps of sections 5.9 and 5.10. This was prototyped as general
Python on the pure-Python export, walking the tree at run time. Generated code should do the
same with direct calls, since the exporter knows the static tree:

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

The listing is the prototype as it was. Decision 53 has changed two things in it since: in
step 3 the objects are dropped, and the loop of step 4 goes (section 5.10).

Not built for now (decisions 19 and 20, fumitoh/modelx#307): the code of a cap that changes
between runs, as in the builds of sections 10.12 to 10.16. The Space counts the changes in
`_mx_epoch`, and each
thread's record keeps the count it saw last in `epoch`. `__call__` and `__delitem__` begin
with the comparison, and the two setters discard:

```python
def __call__(self, idx: cython.longlong):               # __delitem__ begins in the same way
    st: _TState = None
    K: cython.longlong = 0
    if self._mx_tls is not None:                        # the Space has, or has had, a cap
        st = self._mx_state()                           # the calling thread's record
        if st.epoch != self._mx_epoch:                  # the cap was changed by another thread
            self._mx_catch_up(st)
        K = self._mx_cap
    ...

def _mx_set_item_cap(self, cap):
    ...                                                 # the check of the value, as above
    if K == self._mx_cap:
        return                                          # the value it has: nothing happens
    self._mx_discard_own()                              # the calling thread's, at once
    self._mx_itemspaces.clear()                         # those created without a cap
    self._mx_cap = K
    self._mx_epoch += 1                                 # the other threads find it at their next use
    st: _TState = self._mx_state()
    st.epoch = self._mx_epoch

def _mx_set_item_order(self, order):
    ...                                                 # the check of the value, as above
    if order == self._mx_item_order:
        return
    self._mx_discard_own()                              # as a change of cap does
    self._mx_itemspaces.clear()
    self._mx_ordered = order is not False
    self._mx_epoch += 1
    if self._mx_tls is not None:                        # no store is made for a Space that never had a cap
        self._mx_state().epoch = self._mx_epoch

def _mx_catch_up(self, st):                             # the cap was changed by another thread
    self._mx_discard_own()                              # raises if one of this thread's is in use
    st.epoch = self._mx_epoch
```

- **The comparison comes before the choice of path** (decision 20). A Space that never had
  a cap has no per-thread store, so it makes one test of a pointer and then takes the path
  without a cap.
- **The cap is written before the counter, and read after the comparison.** A thread that
  has seen the new count then reads the new cap. The prototype relied on the two writes
  being seen in the order they are made, which plain assignments do not promise on a
  free-threaded build. A lock held by the method while it writes, and taken in
  `_mx_catch_up`, gives that order and is off the path of an ordinary request. Not built.
- **A nested Space** would read the cap and the counter from the Space it was copied from
  (section 10.17).

## 7. Where the code goes

modelx:

| Place | Change |
| --- | --- |
| `modelx/core/space.py`, `modelx/core/cells.py` | The check of decision 15, where a formula of a Space or of a Cells is made (Names, below). Not part of the exporter, and a task of its own (fumitoh/modelx#302). |
| `Exporter.__init__`, `export_model`, `Model.export` | One new parameter, `use_item_cap`, True or False and off by default: whether the cap code is generated (decision 13). No new check. |
| `SpaceTranslator` templates | With the option on, for every parameterized Space class that is not locked: the capped `__call__` and a `__delitem__` that does nothing under a cap in place of today's, the method that sets the cap, the discard-everything action, and the tree reuse. For it and for the class of every Space below it: `_mx_clear` from the cache variables, the handle class, and `__slots__` entries for the new attributes, collected next to the statements that assign them. A Space that is neither parameterized nor below a parameterized Space is generated as today. A locked Space and every Space below it are generated as today too (decision 39). With the option off, every class is generated without any of this. |
| `modelx/export/_mx_sys.py` | The per-thread record and the two error classes, `ItemDiscardedError` and `ItemInUseError`, which every export has (decision 30). Five plain members of `BaseSpace`, which every export has (decisions 23 to 25): `_mx_clear_items()` in the form that empties the dictionary, `_mx_set_item_cap()` and `_mx_set_item_order()`, which only raise, `_mx_item_cap`, which is `None`, and `_mx_item_order`, which is `False`. With the option on, the members generated for a parameterized Space class take their place. |
| Tests | The option is off by default, so the default output and the golden files of `test_default_output_matches_golden` in `modelx/tests/export/test_locked_spaces.py` do not change. The output with the option on, which differs for every model that has a parameterized Space, gets tests and golden files of its own. |
| `export_model` docstring, release notes | The rules of section 5, in particular 5.4 and 5.6, and the rule of decision 28 on assigning a Reference, which only the documentation states. |

Decision 13. The export option `use_item_cap`, True or False, switches the cap code on for
every parameterized Space and the Spaces below it, or leaves it out altogether:
`m.export(path, use_item_cap=True)`. The name follows `use_slots`, the other True or False
option of the export, and "item" is modelx's short word for ItemSpaces, as in
`clear_items()`.

The maintainer first decided against an option. With every cap at `None`, a model that
carries the cap code returns the same objects and values as today's and runs at the same
speed (section 10.9), so the code could always be generated and the cap be purely a setting
of the run. The decision was reversed because of the amount of code that this generates.
For `BasicTerm_SC`, where nearly all Cells are in the one parameterized Space, the cap code
adds 54% to the source of the classes module, 39% to the generated C, 38% to the binary and
26% to the time of the mx2cy build (section 10.9). Two thirds of the added source is the
handle class, which has one method per Cells.

With the option off none of it is generated. `Space[args]` returns the ItemSpace itself as
today, and there is no cap to set.

The option also decides a second cost. With the cap code, the exported source changes for
every model with a parameterized Space, and an older modelx-cython cannot compile it, as
happened when `__slots__` became the default. An export without the cap code stays as it is
today.

The option is off by default. A model has to be exported with the option before a cap can
be set on it at run time, and an export that does not ask for the cap code is not changed by
this design.

Decision 27. `use_item_cap=True` can be combined with `use_slots=False`. Nothing in the cap
code needs `__slots__`: the logic prototypes of sections 10.8 and 10.14 ran on exports
without it. A model that cannot be exported with `__slots__`, because a Cells shares its
name with a parameter or a Reference, would otherwise have no cap at all. One difference is
left. Without `__slots__` a script can add an attribute to an ItemSpace, and a reused
ItemSpace keeps it (section 10.15). Decision 28 allows the assignment of a Reference of a
Space before any run and nothing else, so this is left as it is. The documentation of
`use_slots=False` says that it
exports "as modelx v0.32.0 and earlier does"; that holds while `use_item_cap` is off.

Decision 23. On a model exported without the cap code, setting a cap raises an error that
says so, and the discard-everything action exists and empties the dictionary of the Space.
Both are plain methods of `BaseSpace` in the hand-written `_mx_sys.py`. The generated
classes therefore stay as they are today, and today's modelx-cython compiles the package
unchanged (section 10.13). The message of the error has to cover a Space without parameters
and a locked Space (decision 39) as well, since the method is on every Space.

An option that names the Spaces that can be capped was considered earlier and is not taken
(section 9).

modelx-cython:

| Place | Change |
| --- | --- |
| `_mx_sys.pxd` | The new fields and the record class. The two error classes need no entry: they are plain Python classes, and mx2cy compiled them unchanged (section 10.16). This file is the hand-written mirror of `_mx_sys.py` and the tightest coupling between the two repositories (`devnotes/002-DependentPackages.md`). |
| `parser.py`, `builder.py` | Take in the new members of the generated classes. No class has to be recognised as cappable: with the option on every parameterized Space class is, and the translator sees from the exported package whether the cap code is there. A setting that the driving script assigns is a C field of the compiled class, so it is declared `public`, as the prototype did. The cap is set through a method (decision 19), so its field is declared `readonly`. |
| `transformer.py` | Regenerate `_mx_clear` from the compiled cache layout (`memset` for flag arrays, nothing for uncached Cells); type the handle methods so that they call the compiled Cells directly; keep the capped `__call__`. |
| `cli.py` | No new option. mx2cy compiles the cap code when the exported package has it, and the compiled model then takes the cap at run time. |

E1 to E3 built this (section 12.7). Where their code differs from the table:

- The five fields of the cap are declared with each generated class, not in `_mx_sys.pxd`.
  That file got a helper for `_mx_clear` in E1. In E2 it got the record class and the
  function that gives a thread its own, which `_mx_sys.py` of a package then has to
  define.
- A class is taken for capped when its `__init__` assigns the cap.
- `tracer.py` changed as well.
- `__call__` is kept as exported, under declarations for its local variables.
- The methods of the handle are kept as exported too, with no declaration. The handle class
  is an extension class whose field for the object is typed, and Cython takes the type of
  the object in each method from that field. The class also gets properties that the
  exported one has not (E3).

**Names.** Decision 15: no parameter of a Space or of a Cells may start with an underscore.
modelx itself refuses such a parameter where a formula is set. The exporter does not check
it, as it does not check the names of Cells, References and Spaces, which modelx refuses when
they are made. The rule is a task of its own, fumitoh/modelx#302, which carries what this
section says about the check.

Why the rule is needed. What the exporter generates sits beside the model's own names. Its
attributes and methods are on the Space object with the Cells, References, child Spaces and
parameters, and its local variables are in the same methods as the parameters. Generated
names start with an underscore to stay apart. A Cells, a Reference, a Space or a macro never
has such a name in the exported model. A parameter could (section 10.10):

- **A Space parameter** is assigned as an attribute on every Space of the ItemSpace's tree.
  One named like a setting of the cap would be assigned over the setting of each nested
  parameterized Space, and one named like a local variable breaks `__call__`. Of 17 names of
  today's generated class tried as a parameter, 8 broke the exported model after a
  successful export.
- **A Cells parameter** is a local variable in the generated methods of that Cells.

With the rule, a generated name that starts with an underscore cannot be a name of the model.

The check, in modelx:

- **What it tests.** Every name in the formula's `parameters`, of every kind: positional,
  keyword-only, `*args` and `**kwargs`. The test is `is_valid_name`, the one that the names
  of Cells, References and Spaces pass. For a parameter it fails only on a leading
  underscore, because Python already refuses a keyword or a name that is not an identifier.
  The pandas helpers apply it to the parameter names they take from an index today.
- **Where.** A formula of a Space or of a Cells is made in four places, and every route
  passes one of them (section 10.10):
  - `ItemSpaceParent.set_formula` in `space.py`, the only place where a Space formula (a
    `ParamFunc`) is made: `new_space(formula=)` on a Model and on a Space, the `formula` and
    `parameters` setters, and `set_formula`.
  - `CellsImpl.__init__` in `cells.py`: `new_cells`, `defcells`, the functions of a module,
    and `copy`.
  - `CellsImpl.on_set_property`: the `formula` setter and `set_formula` of a Cells.
  - `CellsImpl.reload`: a Cells made from a module whose source has changed.
- **Where not.** A Space or a Cells derived from a base, a copy of a Space, an ItemSpace and
  its Cells reuse the formula object of their source, so nothing is checked when an
  ItemSpace is created. A macro's formula is the same `Formula` class as a Cells formula,
  and the rule does not cover macros, so the check cannot simply go where every `Formula`
  gets its parameters (`Formula._set_signature`).
- **What it raises.** `ValueError`, naming the parameter.
- **Before anything is changed.** `ItemSpaceParent.set_formula` deletes the old formula
  before it makes the new one. So a Space that had a formula is left without one when the
  new formula is refused, and the same happens today when the new formula fails to parse
  (section 10.10). The new formula has to be made and checked before the old one is deleted.
- **Reading a model.** `read_model` makes formulas in the first two of those places. So a
  model saved with such a parameter is refused when it is read: `ValueError`, and no model is
  left behind. This is what lets the exporter go without a check, since no model in memory
  can have such a parameter. The remedy is to rename the parameter in the model's files,
  which are Python source.
- **What it makes unreachable in the exporter.** Three pieces that only an underscore
  parameter reaches: the guard for a parameter named `_mx_lock`, the check of `__slots__`
  against the members inherited from `_mx_sys.BaseSpace`, and the mangling of a private
  parameter name such as `__x`.
- **Who is affected.** A model with such a parameter can no longer be made or read, so the
  release notes list the rule as a backward incompatible change. No lifelib model has one.
  In modelx's test suite, only three tests of the exporter fail with the check. They set
  such a parameter on purpose to reach the three pieces above, and go with them (section
  10.10).
- **What it does not change.** The exporter and the code it generates, so no golden file
  changes and modelx-cython is not touched.

What follows for the cap's generated code. Everything it adds starts with `_mx_`, as the
exporter's own names do:

- **The attributes and methods added to a Space class.**
- **The fields of the handle class.**
- **The local variables of generated methods whose arguments are the user's parameters.** The
  capped `__call__` takes the Space's parameters, and each forwarding method of the handle
  takes the parameters of its Cells. Today's `__call__` already prefixes its locals
  (`_mx_key`, `_mx_base`, `_mx_root`). Written as in section 6, a Space parameter named `K`
  or a Cells parameter named `w` would be overwritten by the local variable of that name.

No name of the prototype is taken. None occurs in the exporter or in modelx-cython, and
modelx-cython treats every method whose name starts with `_mx_` as a system method, not as a
Cells.

What the rule does not cover. Two names of today's generated code do not start with an
underscore and are in the same method as the user's parameters (section 10.10): the instance
parameter `self` of every generated method, and the local variable `val` of the cache
methods.

- **`self`.** Decision 16: the instance parameter of the methods generated for a Space is
  named `_self` (fumitoh/modelx#299). Today a parameter named `self` gives a `SyntaxError`
  when the exported package is imported, and a local variable or a nested function's
  parameter of that name hides the instance. With `_self` all of these work in a prototype.
  So does a formula that reads `_self`, which is modelx's own name for the Space and fails
  in the exported model today.
  - It relies on decision 15. A parameter named `_self` exports correctly today and would be
    the duplicate argument with this change alone.
  - In the exporter the name is in the templates of `SpaceTranslator`, the strings that
    build `self.<name>`, and two places of the formula transformer, which also has to leave
    a `_self` written in a formula as it is. In modelx-cython it is one constant, `MX_SELF`,
    which changes in one line right after the modelx PR (decision 42).
  - A formula that binds `_self` itself, by a local variable or by a nested function's
    parameter, hides the instance as `self` does today. Decision 17: modelx refuses such a
    formula where the formula is set, beside the check of decision 15
    (fumitoh/modelx#300). It is an edge case, so its priority is low.
- **`val`.** Decision 37: the local variable is named `_mx_val`. A parameter named `val`
  gives wrong values today (fumitoh/modelx#298).
  - With `_mx_val` in the generated module of the reproduction, the exported model is
    right: 2, 4, 8 for `lambda val: 2 * val` asked for 1, 2, 4, where it gives 2, 2, 8
    today.
  - modelx-cython builds the cache methods of the compiled model from two templates of its
    own, in `modelx_cython/transformer.py`, and they use `val` too. With only the exported
    model fixed, the model compiled by mx2cy at `d22426f` still gives 2, 2, 8. The two
    change together.
  - It relies on decision 15, as `_self` does.

The prefixes as a whole. Organizing the prefixes and the fixed names of exported and
compiled models is a task of its own, fumitoh/modelx#308: the same definitions in modelx
and in modelx-cython without either depending on the other, nothing hard-coded except
modelx's own names, and no prefix shared by different components. Until it is decided, the
names of this design follow today's convention, in which `_mx_` covers attributes, methods
and local variables alike.

The Tool API plan. Decision 9 of `devnotes/006-ToolAPIDesign.md` proposes a narrower form of
this rule: for Space-formula parameters only, a warning in 0.34 and an error in 0.36, and no
check while a model is read. This change merges into `main` before that plan and does not
follow it. It is an error at once, it covers the parameters of a Cells, and it applies when a
model is read. That document has to be brought in line when its PR 4 is written.

The same holds for decision 26. For a Reference of the model whose name starts with an
underscore the plan proposes a warning in 0.34 and an error in 0.36. The maintainer decided
for an error at once (fumitoh/modelx#303).

## 8. Companion changes

Each is independent of the cap and of the others. Decision 41: the one-byte flags of 8.2
are in the plan of section 12, as PR C1. The `del` of 8.1 and the Cells with a single
caller of 8.2 are not, and stay proposals. Section 10.20 has the size of each.

### 8.1 `del` that frees at once (for cap `None`)

Making and dropping one compiled ItemSpace costs up to 28 µs today, most of it page faults.
The garbage collector frees about 434 ItemSpaces (22 MB) at a time, the memory goes back to
the operating system, and each new ItemSpace has to fetch all of its 52 KB again (12.3 page
faults per ItemSpace). If `__delitem__` first breaks the ItemSpace's references to itself
(`_space`, its own entry in `_mx_roots`), it is freed at once and its memory is reused
straight away: 2.9 µs and no page faults. For a Space with child Spaces the same has to be
done down the tree; not tested. The page faults were measured on Linux with glibc, which
returns freed memory to the operating system; other platforms were not measured.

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
- **A table that assigns key ranges to threads**, with `Space[args]` choosing the set of
  ItemSpaces by the key instead of by the calling thread (section 5.5). A thread that asked
  for a key in another thread's range would use that thread's ItemSpaces at the same time as
  it does. Not prototyped.
- **An export option naming the Spaces that can be capped**, with the code generated only for
  them. Decision 13 has one switch for all parameterized Spaces instead. What an option
  saves is build time, binary size and an unchanged source for the exports that never set a
  cap, and one switch gives that without a list of names to check against the model.
- **Refusing `del Space[args]` on a capped Space.** The scripts that delete each ItemSpace
  after use, as lifelib's run scripts do, would stop working as soon as a cap is set.
- **A `del` that discards the ItemSpace on a capped Space**, which was decision 18 and
  was built (section 10.11, and D4 before its review). It discarded the ItemSpace at once,
  kept its object as the first to be reused, made its handles stale, and raised `KeyError`
  for a key that the thread did not hold and `ItemInUseError` for one in use. "Ask, use,
  `del`" then ran on one object whatever the cap. Decision 46 took it out: under a cap the
  cap bounds the memory, so `del` has no use of its own, and only the scripts that already
  call it have to keep working, which they do when `del` does nothing. When decision 18
  was made, the objection to a `del` that does nothing was that the values and the handles
  stay alive, so that a script that deletes in order to calculate again gets the old
  values. That holds, and such a script calls `_mx_clear_items()` (section 5.11).
- **A cap that cannot be changed while the Space has ItemSpaces.** The script would discard
  everything first, and the method that sets the cap would raise otherwise. To hold for
  every thread, the Space has to keep a list of the per-thread records: 55 lines in the
  prototype against 34 for decision 19 (section 10.12). The method can look at another
  thread's record but not change it, so a thread pool that stays alive between runs would
  have to run the discard on each of its threads, or be shut down, before the cap could
  change. A method that looks only at the calling thread is the smallest of all, 23 lines,
  but it lets a thread that is still alive stay above a lowered cap.
- **A change of cap that is not applied to what a thread already holds.** It needs no code.
  But each new ItemSpace replaces the oldest, so a thread stays above a lowered cap until
  it discards everything, and nothing reports it.
- **A change of cap applied at the next use, keeping the newest ItemSpaces.** It keeps
  values that decision 19 drops, in about as much code: 32 lines in the prototype, without
  a method that checks the value. But it has more cases. Which ItemSpaces go and which
  handles still work depends on the order of creation, and the routine discards the oldest
  one by one, which for an ItemSpace with child Spaces or nested ItemSpaces is a whole tree
  each time.
- **An ordering check that allows ascending keys only**, the first form of decision 8. A
  recursive formula asks for nested ItemSpaces upwards or downwards depending on the order
  of its operands, so the same model would run or raise according to how a formula happens
  to be written (section 10.14).
- **A direction for each parameter given by the run**, as `"-t0"` in the order tuple. It is
  one direction for the Space, so a thread that runs the other way raises, and an inner
  loop that changes its way cannot be declared at all. The modeller would have to find out
  which way a formula runs. It is about five lines less than the automatic direction.
- **Copying the References of the Space again when an ItemSpace is reused**, for now. It
  would let a Reference be assigned after a run under a cap (section 10.15). The maintainer
  chose to allow the assignment only before any run, which avoids the question. The step is
  the first one recommended in fumitoh/modelx#304. It cost 43 ns per reuse.
- **Other homes and other names for the two errors** (decision 30, section 10.16).
  Importing them into the package's `__init__.py`: that namespace holds the names of the
  model's macros, so a macro of the same name would take the place of a class.
  `DeletedObjectError`, the name modelx has for a deleted ItemSpace that is still used: it
  would be another class in another module, and a script that imports modelx's would not
  catch it. `IndexError` or `AttributeError` as the base class of the first: Python takes
  them for the end of a sequence and for a missing attribute, so the error would become a
  wrong answer. `KeyError`: it prints its message in quotes.
- **A cap of a nested Space read from the Space it was copied from**, for now (section
  10.17). It is what a cap that changes between runs needs (fumitoh/modelx#307). With the
  cap changed only
  before any calculation (decision 31), the copy made when the outer ItemSpace is created
  is enough (decision 32).
- **`del` that keeps the object of a nested ItemSpace whose Space has no cap** (decision
  36, section 10.19). Under an outer cap it would save the creation of an object for each
  nested ItemSpace that a script deletes: 1,600 against 1 or 8 in the test. It needs more
  code than today's line, no script of lifelib deletes a nested ItemSpace, and with no cap
  anywhere it gives a wrong value to a reference that the script kept. Since decision 53
  the reuse of the ItemSpace above drops these objects too.
- **Keeping the objects of nested ItemSpaces when the ItemSpace above them is reused**, even
  without a cap of their own, which decision 12 first had (decision 53, sections 5.10 and
  10.23). On `TradLife_A_EX1` it made 161 nested objects over 12 points for 1,921, saved
  1.6 ms of the 60.6 ms of a point in the exported model, and left nothing for the garbage
  collector. It needs a place in every nested Space object for the objects that wait, and
  step 4, and it gives a nested Space without a cap a reuse that no other Space without a
  cap has. A first H1 was written that way, and discarded before it was pushed. A nested
  cap gives the reuse where a script wants it. It was asked again for a nested Space that
  has a cap, and decided the same way. There it would save the objects that the cap makes
  for each outer point, 10 for `TradLife_A_EX1`, and it would need step 4 as well.
- **Discarding the least recently used ItemSpace** in place of the oldest created (decision
  38). It is not needed. It would move an ItemSpace to the end of the order at every request
  for one that is held, where the oldest-created rule does nothing there. It was not
  measured.
- **A generic handle** that looks Cells up by name: 0.38 µs per call against 0.02 µs.
- **Cython's fast instantiation techniques** for allocating ItemSpaces. A direct `__new__`
  call skips `__init__` and saves about 0.3 µs of 28. `@cython.freelist` cannot be applied to a
  Space class at all, because Cython supports it only on classes without a base class (its
  warning is "freelists cannot be used on subtypes, only the base class can manage them"); it
  is switched off on free-threaded builds in Cython 3.3.2; and on an object of 52 KB it saves
  nothing, because a reused object is zeroed in full again (1,184 ns against 1,191 ns on a
  class without a base). Reuse makes both irrelevant.
- **The class of the model keeping `self`** while the Space classes take `_self` (decision
  43). No name can clash in that class, so the rename is not needed there, and the generated
  model module would stay as it is. It takes two things. The exporter has to write two
  names, because the class of the model and the Space classes share the code that builds
  their References and child Spaces. And modelx-cython needs one more line than PR B1: its
  tracer finds the instance of `_mx_assign_refs` by name, in the class of the model too, and
  has to take the first argument instead. Tried on 13 December on `BasicTerm_SC`: with
  those two lines mx2cy compiled the package, and `pv_net_cf` of 500 model points was
  bit-identical. The maintainer kept one name for every generated class.
- **modelx-cython accepting both `self` and `_self`**, by reading the name of the instance
  parameter from the package it translates. One modelx-cython would then compile exports
  from before and after the rename, and its CI would pass between the two merges. It was
  the first plan for PR B1, estimated at 25 to 40 changed lines over the 17 places that
  use `MX_SELF`, and was not built. The maintainer chose the one-line change (decision
  42): the two packages move in step.

## 10. Measurements

All on lifelib `BasicTerm_SC` with its 10,000 model points unless stated, compiled with mx2cy,
one thread. The session's machine was replaced several times, so compare figures within a
table, not across tables. Run-to-run variation was a few percent; "best of n" and "median of
n" are over repeated runs.

### 10.1 Individual objects against cap 1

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

### 10.2 End to end

Cap 1, handle, ordering check, `total_cf()`, memory-mapped `.npy` columns holding 1,000,000
model points (the 10,000 lifelib points repeated). The input is the subject of the companion
note; the file cache in the table below is the part of the columns that was read.

| | |
| --- | --- |
| Time | 92.3 s, 92.3 µs per point, one thread |
| ItemSpaces held | 1 |
| Process memory | 143 MB; growth during the run +0.0 MB of its own, +22.9 MB of file cache |
| Total | equal to the unmodified compiled model's to 3e-14 |

### 10.3 The handle

Nanoseconds per operation, and the extra over no handle.

| Operation | No handle | Generic handle | Generated handle |
| --- | ---: | ---: | ---: |
| `Projection[i]`, a new point | 415 | +140 | +64 |
| `Projection[i]`, the same point again | 86 | +149 | +2 |
| One Cells call from outside, `p.pv_net_cf()` | 37 | +378 | +24 |
| `p.net_cf(t)` | 41 | +410 | +27 |

- In an aggregate with one call per point the generated handle costs about 0.1 µs per point.
  End to end the difference was not measurable (10.1).
- A script making 120 calls per point from Python pays about 3 µs per point with the generated
  handle and about 49 µs with the generic one.
- The handle object is 56 bytes; the ItemSpace is 52,680 bytes.
- All four misuse cases of section 5.4 raise with either handle.

**Build time and size, generated against generic.** Measured on 12 December on the build of
section 10.18 (lifelib `BasicTerm_SC` with the `Summary` Space of the tests; 40 Cells in
`Projection`), with CPython 3.13, Cython 3.3.2 and `-O3`: a clean build each time, median of
three rounds. The generic handle of these builds is two extension classes, 33 lines: the
handle, whose `__getattr__` checks the generation, and a call wrapper that marks the
ItemSpace as in use.

| Build | Source of the classes module | Generated C | Binary | Cython | C compiler | Build |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Today's code | 1,245 lines | 2,749 KB | 3,399 KB | 2.0 s | 18.7 s | 20.7 s |
| Cap code, generic handle | 1,513 lines | 3,306 KB | 4,095 KB | 2.2 s | 22.5 s | 24.6 s |
| Cap code, generated handle | 1,932 lines | 3,806 KB | 4,720 KB | 2.2 s | 24.6 s | 26.9 s |

- The generated handle takes 419 lines of source, 500 KB of generated C, 625 KB of binary
  and 2.3 s of the build more than the generic one: about 0.06 s of build per Cells, all
  of it in the C compiler. Of the 6.2 s that the cap code adds to the build, it is 2.3 s.
- A call from outside through this generic handle costs 256 ns more than without a handle
  for `p.pv_net_cf()` and 267 ns more for `p.net_cf(3)`; through the generated one, 23 and
  22 ns more. The 378 and 410 ns of the table above are from an earlier form of the generic
  handle.
- Both builds give the same values and raise `ItemDiscardedError` for a stale handle.
- The build times differ from those of section 10.9 (24.1 s and 30.3 s), which were taken
  on another day on an earlier form of the code.

### 10.4 Threads, cap 1

Free-threaded CPython 3.14, one ItemSpace per thread, `chunk_cf(k)` computed by the threads
and `total_cf_chunked()` afterwards. Points per second, median of 12 runs.

| Threads | No handle | Generic handle | Generated handle |
| ---: | ---: | ---: | ---: |
| 1 | 6,854 | 6,934 | 7,016 |
| 2 | 11,909 | 12,026 | 12,122 |
| 4 | 20,055 | 19,367 | 19,252 |

The columns differ by less than the run-to-run variation (single runs ranged from about 4,000
to 7,300 on one thread). Totals were identical in all 108 runs. Memory grew by at most 2.4 MB.

### 10.5 The cap and the discarding approach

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

### 10.6 Asking again

Cap 3; points 1, 2 and 3 held, then 4 asked for.

| | Discard oldest | Discard all, clear all at once | Discard all, clear each on reuse |
| --- | --- | --- | --- |
| Held afterwards | 2, 3, 4 | 4 | 4 |
| Ask for 1 again, ordering check on | error | error | error |
| Ask for 1 again, ordering check off | calculated again | calculated again | calculated again |
| Ask for 3 again | returned | error | error |
| A reference to 3 kept from before | works | error | works until its memory is reused |

The check is per thread. Cap 3, two threads, the oldest discarded; the order across the
threads was 2, 1, 3, 5, 4, 6. The same on CPython 3.13 and on free-threaded 3.14.

| Step | Outcome |
| --- | --- |
| Thread 2 asks for 2; thread 1 for 1, 3, 5; thread 2 for 4, 6 | no error; thread 1 holds 1, 3, 5 and thread 2 holds 2, 4, 6 |
| Thread 1 asks for 1 again, thread 2 for 2 again | each gets the handle it got before; nothing is calculated |
| Thread 1 asks for 2, thread 2 asks for 1 | error in both |
| Thread 1 asks for 7, then for 1 again | 7 is created and 1 discarded; asking for 1 raises |
| A third thread, which has asked for nothing yet, asks for 1 | a new ItemSpace of its own, calculated again |

### 10.7 Making and dropping one ItemSpace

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

### 10.8 Child Spaces and nested ItemSpaces

Logic only: the pure-Python export, patched at run time with general code. It checks
correctness, not speed.

Test model (`Proj[i]` with a child Space and a nested `Inner[t0, shock]` that has a child Space
of its own), 200 points: seven combinations of outer and nested cap gave no wrong value. As
exported it held 200 outer and 1,600 nested ItemSpaces; with outer cap 1 and nested cap 8 it
held 1 and 8. Leaving out any one of the four steps of sections 5.9 and 5.10 gave 199 wrong
values out of 200.

Which steps each kind of tree needs: four small models, 60 points each, outer cap 1 and nested
cap 8, with one step left out at a time. The figures are wrong values out of 60. With all four
steps every model gave no wrong value.

| Tree below `Proj[i]` | Without step 1 | Without step 2 | Without step 3 | Without step 4 |
| --- | ---: | ---: | ---: | ---: |
| A child Space only | 51 | 51 | 0 | 0 |
| A nested parameterized Space only | 0 | 0 | 59 | 59 |
| A nested ItemSpace that has a child Space | 59 | 59 | 59 | 59 |
| Nested, and the Cells of the parameterized child Space itself are called | 59 | 59 | 59 | 59 |

lifelib `TradLife_A_EX1` (`Projection[idx, scen_id].InnerProj[t0, risk, shock]`),
`risk_margin(0)`, 12 points. Every result was identical to the unmodified export.

| | Outer held | Nested held | Memory growth |
| --- | ---: | ---: | ---: |
| As exported | 12 | 1,920 | +75 MB |
| Outer cap 1, nested cap 8 | 1 | 8 | +0.0 MB |
| Outer cap 1, nested cap 1 | 1 | 1 | +0.0 MB |
| Outer cap 4, nested cap 2 | 4 | 8 | +0.0 MB |
| Outer cap 1, nested without a cap, objects dropped at each outer point | 1 | 160 | +31 MB |
| Outer cap 1, nested without a cap, objects kept and reused | 1 | 160 | +1.8 MB |

In the last two rows, dropping created 1,921 nested ItemSpace objects over the 12 points, 160
for each point; keeping created 161, all for the first point.

With an outer cap of 3 and no nested cap, objects kept and reused:

| Model point | Outer ItemSpace | Nested objects created | Outer ItemSpaces held | Nested objects in memory |
| ---: | --- | ---: | --- | ---: |
| 0 | new | 160 | 0 | 160 |
| 1 | new | 160 | 0, 1 | 320 |
| 2 | new | 160 | 0, 1, 2 | 480 |
| 3 | the one made for point 0, reused | 0 | 1, 2, 3 | 480 |
| 4 | the one made for point 1, reused | 0 | 2, 3, 4 | 480 |
| 5 | the one made for point 2, reused | 0 | 3, 4, 5 | 480 |

After point 1, `Projection[0]` and its 160 nested ItemSpaces were still held, and asking for
them again created nothing.

References from the nested Space to its enclosing Space (fumitoh/modelx#297): a test model
whose `Inner` reaches `Proj`, its child Space and one of its Cells through References. In the
exported model the three References of a nested ItemSpace point into its own outer ItemSpace.
With outer caps of 1 and 3 and nested caps of 1, 8 and none, all 60 values equalled those of
the unmodified export. modelx gave the same value for every `i`, which is the bug.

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

### 10.9 With the cap code and no cap set

The mx2cy output of the model as it is today against the same model with the cap code and the
generated handle, every cap left at `None`. Best and median of 15 rounds, one CPU.

| | Today | Cap code, cap `None` |
| --- | ---: | ---: |
| Per point: create, `pv_net_cf()`, `del` | 71.7 / 90.4 µs | 78.7 / 90.1 µs |
| `Projection[i]` for one already held | 60.8 / 69.1 ns | 61.7 / 71.3 ns |
| `p.pv_net_cf()`, value cached | 29.7 / 30.5 ns | 29.7 / 30.9 ns |
| Type of `Projection[i]` | the Space class | the Space class |
| Size of an ItemSpace | 52,632 bytes | 52,688 bytes |

The values were equal. The differences in time are within the run-to-run variation.

What it costs to build:

| | Today | With the cap code |
| --- | ---: | ---: |
| mx2cy build | 25.0 s | 30.2 s |
| Generated C | 2,752 KB | 3,692 KB |
| Binary | 3,400 KB | 4,584 KB |
| Source of the classes module | 1,597 lines | 2,260 lines |
| Import of the compiled package | 377 ms | 363 ms |

The same for the code of section 6, which has decisions 18 to 22. The build is the compile
step alone, from clean, best of 3:

| | Today | With the cap code | More |
| --- | ---: | ---: | ---: |
| Source of the classes module, lines that are not blank | 1,257 | 1,942 | 54% |
| Generated C | 2,749 KB | 3,815 KB | 39% |
| Binary, as built | 3,399 KB | 4,690 KB | 38% |
| Binary, stripped | 519 KB | 684 KB | 32% |
| Build | 24.1 s | 30.3 s | 26% |

Where the 685 added lines of source are:

| Part | Lines | What it grows with |
| --- | ---: | --- |
| The handle class | 452 | The Cells: 42 methods of about 11 lines, one per Cells and two fixed |
| Clearing | 49 | The Cells: about one line each |
| `__call__`, `__delitem__`, the method that sets the cap, discarding, the record, the errors | 184 | The parameterized Spaces |

So for each Space at or below a parameterized Space the cap code is about 12 lines per
Cells, and about 180 lines more for each parameterized Space. This is what the option of
decision 13 leaves out.

The pure-Python export was not built with the cap code. Its classes module for the stock
`BasicTerm_SC` has 967 lines that are not blank. The same three parts would add roughly 650
to 700, about two thirds more. This is an estimate, not a measurement.

### 10.10 Names

Which of a model's own names can start with `_mx_`. Tried with `_mx_order` on modelx `main`
and its export.

| Name of | Result |
| --- | --- |
| A Cells | Never. `new_cells("_mx_order", ...)` and `defcells` on a function of that name succeed, but the Cells is named after the formula or `Cells1`. `rename` raises `ValueError`. |
| A Reference in a Space, by attribute assignment or `set_ref` | Refused, `ValueError`. |
| A Reference in a Space, by `new_space(refs=)` | Accepted. Lost when the model is written and read back; `AttributeError` in the exported model where a formula reads it. |
| A Reference that a Space formula returns | Accepted. `AttributeError` in the exported model where a formula reads it. |
| A Reference of the model | Accepted: modelx does not check this name. The exporter leaves out every Reference whose name starts with an underscore, so it never becomes an attribute. A formula that reads it gets `AttributeError` in the exported model today, or the generated attribute of that name if there is one. |
| A Space, by `new_space` or `rename` | Refused, `ValueError`. |
| A macro | Refused, `ValueError`. |
| **A Space parameter** | **Accepted**, in the formula or by `space.parameters = (...)`. Exported as an attribute of that name on every Space of the ItemSpace's tree. |
| **A Cells parameter** | **Accepted.** A local variable of the generated methods. |

None of the accepted names gave a warning. Decision 15 refuses the last two. Decision 26
refuses a Reference of the model (fumitoh/modelx#303). There, `m._rate = 0.05` is lost when
the model is written and read back, because every version of the writer skips such names,
and a formula that reads `_mx_cells` returns the dictionary of the generated Space in the
exported model where modelx returns the Reference. With a prototype of the check in
`ModelImpl.set_attr`, the test suite of modelx gives the 2 failures it gives without it, and
16 tests of `modelx/tests/core/base/test_extattrs.py` stop in fixtures that set such a
Reference on purpose.

The two routes of the table that neither decision covers are left as they are. The
maintainer's reason is that the exported model does not support such a Reference:

| A Reference made by | Its name | modelx | The exported model |
| --- | --- | --- | --- |
| `new_space(refs=)` | `k` | 30 | 30 |
| `new_space(refs=)` | `_k` | 30 | `AttributeError`: the exporter leaves it out |
| A Space formula that returns it | `fr` | 201 | `AttributeError`: not supported under any name |
| A Space formula that returns it | `_fr` | 201 | `AttributeError` |

No issue was filed for the conflict between parameter names and generated names in
fumitoh/modelx before the session. The nearest records were fumitoh/modelx#271, case 2 (a
nested `def` whose own parameter is named `self`), and the 0.33.0 release note on a Space
parameter named after a member of `_mx_sys.BaseSpace`. The issues of modelx-cython could not
be read from the session. The `val` fault at the end of this section is now
fumitoh/modelx#298, and the rule of decision 15 is fumitoh/modelx#302.

What today's export does when a Space parameter has a name that the generated class uses too.
The model: a parameterized Space with a child Space and a nested parameterized Space, each
with one Cells that reads the parameter. "Right values" means only that these three Cells
returned them.

| Parameter named | Default export | `use_slots=False` |
| --- | --- | --- |
| `_mx_itemspaces`, `_mx_roots`, `_mx_spaces` (attributes) | Exports. Raises at run time. | The same |
| `_mx_base`, `_mx_root`, `_mx_s`, `_mx_b` (local variables of `__call__`) | Exports. The parameter holds a Space object, not the argument. | The same |
| `_mx_space` (argument of `_mx_assign_params`) | Exports. `SyntaxError` at import. | The same |
| `_mx_walk`, `_mx_copy_params`, `_mx_assign_params` (methods) | Refused at export by the `__slots__` check | Exports. Raises at run time. |
| `_mx_copy_refs`, `_mx_assign_refs` (methods) | Refused at export by the `__slots__` check | Exports. Right values. |
| `_mx_cells`, `_mx_is_cells_set`, `_mx_key`, and `_mx_lock` in a Space that is not locked | Exports. Right values. | The same |
| `_mx_order`, `_mx_max_cache` (not used today) | Exports. Right values. | The same |

Of the 17 names tried that today's generated class uses, the default export refuses 5, and 8
break after a successful export. So the prefix is not reserved against parameters today.

Who has a parameter that starts with an underscore. A scan of the model files, not a run:

| Models | Space-formula parameters | Parameters of other top-level functions, nearly all Cells | Starting with an underscore | Named `self` or `val` |
| --- | ---: | ---: | ---: | ---: |
| lifelib 0.17.5, 97 model folders | 144 | 7,900 | 0 | 0 |
| The sample models in `modelx/tests`, 20 model folders | 29 | 180 | 0 | 0 |

Where modelx makes a formula of a Space or of a Cells. Each route was run with an underscore
parameter, and the functions it passed on the way to `Formula._set_signature`, where every
formula gets its parameters, were recorded.

| Route | Where the formula is made |
| --- | --- |
| `new_space(formula=)` on a Model and on a Space, `UserSpace.formula =`, `UserSpace.set_formula`, `UserSpace.parameters =` | `ItemSpaceParent.set_formula`, `space.py` |
| `new_cells`, `defcells`, the functions of a module, `Cells.copy` | `CellsImpl.__init__`, `cells.py` |
| `Cells.formula =`, `Cells.set_formula` | `CellsImpl.on_set_property`, `cells.py` |
| `reload` of a Space made from a module whose source has changed | `CellsImpl.reload`, `cells.py` |
| `read_model` | The first two |
| A copy of a Space, a Space or a Cells derived from a base, the creation of an ItemSpace | Nowhere. The formula object is reused. |
| `Cells.rename` | The formula is made again from the old one, with the same parameters |

A prototype of the check of decision 15 at those four places, with macros left out. It was
loaded from outside; modelx was not changed.

| Tried | Result |
| --- | --- |
| Each route of the first four rows, and a keyword-only, `*args` or `**kwargs` name | `ValueError`. No Space or Cells is created, and a Cells keeps the formula it had. |
| A Space that had a formula, given a new one that is refused | Left with no formula. Without the check, the same happens when the new formula fails to parse. |
| A macro with such a parameter; a nested lambda and a loop variable inside a formula | Accepted. They are not parameters of a Space or of a Cells. |
| `read_model` of a model saved with such parameters | `ValueError`. No model is left behind. |
| The test suite of modelx, 1,873 tests run | The 2 tests that fail without the check fail (one needs QuantLib, which was not installed), and 5 more: `test_parameter_named_after_the_lock_is_rejected` (2 cases), `test_parameter_clashing_with_inherited_member_is_rejected` (2 cases) and `test_private_parameter_name_is_mangled`. All 5 are in `modelx/tests/export` and set such a parameter on purpose, through `space.parameters`. |

Which generated names do not start with an underscore. In every generated method that takes
the user's parameters (the cache methods, `__call__`, `_mx_assign_params`), the names that
the method binds itself were listed. The only ones without an underscore are `self` and
`val`. That holds for the default export, the export with `locked_spaces`, the export with
`use_slots=False`, and the source that mx2cy compiles for `BasicTerm_SC`, in whose 47 formula
methods mx2cy binds no name of its own either.

The instance parameter named `_self` (decision 16). A prototype in a copy of the package,
compared with today's export. fumitoh/modelx#299 has the full table.

| Tried | Today | With `_self` |
| --- | --- | --- |
| A parameter named `self`, of a Cells or of a Space | `SyntaxError` at import | Right values |
| A local variable or a nested function's parameter named `self` (fumitoh/modelx#271, case 2) | `AttributeError` | Right values |
| A Reference or a Cells named `self` | Right values | Right values |
| A formula that reads `_self` | `AttributeError` | Right values |
| A local variable or a nested lambda's parameter named `_self` | Right values | `AttributeError` |
| A parameter named `_self`, which decision 15 refuses | Right values | `SyntaxError` at import |
| The export tests, 134 collected | 1 fails (it needs QuantLib) | The same 1, and 23 that compare generated text. Every test that compares values passes. |
| `BasicTerm_SC` compiled, with `MX_SELF` of modelx-cython set to `_self`: `pv_net_cf` of 500 model points | | Bit-identical to today's compiled package |

The two packages have to change together. modelx-cython with only `MX_SELF` set to
`_self` does not compile an export of today's modelx, which writes `self`: on
`BasicTerm_SC`, mx2cy stopped after 9 seconds with `KeyError: '_self'` at line 812 of
`tracer.py` (13 December, modelx-cython at `d22426f`).

- The constant is used at 17 places of `parser.py`, `tracer.py`, `usage.py` and
  `transformer.py`.
- The tracer of modelx-cython reads the instance from `_mx_assign_refs` of the class of
  the model as well as of the Space classes. On an export in which only the Space classes
  have `_self` and the class of the model keeps `self`, mx2cy with the constant changed
  stopped with the same `KeyError: '_self'`. With `_self` in every generated class it
  compiled `BasicTerm_SC`, and `pv_net_cf` of 500 model points was bit-identical to the
  package compiled from the export of modelx before the change.
- One other place writes the name without the constant: the `.pxd` class template in
  `transformer.py`, which declares `_mx_copy_refs` with `self`. In the two compiled
  prototypes that declaration kept `self` while the method had `_self`, and Cython built
  both without a warning.
- The tests of modelx-cython hold about 180 lines of exported-style text and of
  assertions on generated text that are written with `self`, in seven files: the name
  occurs 43 times in `test_parser.py`, 22 in `test_powers.py`, 3 in
  `test_review_regressions.py`, 43 in `test_samples.py`, 18 in `test_tracer.py`, 61 in
  `test_usage.py` and 5 in `test_uslib.py`. A first count of 45 lines, made with a search
  for three patterns, missed most of them. One more check reads the generated C code,
  where Cython names the instance `__pyx_v__self`.

No formula of lifelib 0.17.5 (12,218 in 97 model folders) or of the sample models in
`modelx/tests` (237) uses `self` or `_self` in any way.

A formula that binds `_self` (decision 17). fumitoh/modelx#300 has the list of forms.

| Tried | Result |
| --- | --- |
| 18 ways of binding `_self` in a formula, exported today | All return modelx's value |
| The same 18, exported with the prototype of decision 16 | 17 fail: 15 with `AttributeError`, `del _self` with `UnboundLocalError`, and `global _self` with a `SyntaxError` when the package is imported. `(_self := ...)` as the argument of a Cells call still works. |
| A formula that rebinds `_self` to another Space with a Cells of the same name, with the prototype of decision 16 | 300 where modelx returns 30, with no error |
| `_space` or `_model` bound as a local variable | Right values today and with the prototype of decision 16 |
| A detector on the source of the formula, with `symtable` and with `ast`, on the 18 forms and on 7 uses that are not bindings | Both right on all 25, on Python 3.13 and 3.14 |
| The detectors over the 12,218 formulas of lifelib | `symtable` 0.42 s in total, 35 microseconds per formula. `ast` 0.94 s, 77 microseconds per formula. |
| A prototype of the check, loaded from outside | Refuses a new Cells, a new formula for a Cells, a Space formula and `read_model` of a saved model. Accepts a formula that reads `_self` and a macro that binds it. |
| The test suite of modelx with that prototype | The same result as without it: 1,871 pass, and the same 2 fail |

A mistyped setting, `Space._mx_max_cahce = 1000`: `AttributeError` in the default export,
accepted silently with `use_slots=False`.

Found on the way, in today's exporter and outside this design: the generated cache methods
use a local variable named `val`. A Cells with a parameter of that name stores each value
under the wrong key. For `lambda val: 2 * val` asked for 1, 2, 4, modelx returns 2, 4, 8 and
both the exported and the compiled model return 2, 2, 8. Filed as fumitoh/modelx#298.

### 10.11 `del Space[args]` on a capped Space

Decision 46 has replaced decision 18 since most of this section was written: under a cap
`del` does nothing now. The section is kept as the record of decision 18 and of its
prototype, and its last part has decision 46.

How `del` is used today:

- modelx 0.26.0 added `del Space[args]` to the exported model, "for freeing up the memory
  space used for the ItemSpace" (its release notes).
- lifelib 0.17.5 has 26 statements that delete an ItemSpace of `Projection`: 12 in the run
  scripts `uslib/products/*/run_sec.py`, whose `release()` drops each point's ItemSpace once
  it has been read, and 14 in `uslib/tests`. All are of the form "ask for the ItemSpace, use
  it, `del` it".
- With cap `None` on the compiled prototype: `del` of an ItemSpace that is not there raises
  `KeyError`, and asking again after a `del` creates and calculates it again.

What the earlier prototype, with the ring, does with it. It still has today's method,
`del self._mx_itemspaces[item]`. A capped Space keeps nothing there, so `del Projection[1]`
raises `KeyError` for an ItemSpace that the thread holds.

A prototype of decision 18, on the compiled `BasicTerm_SC`. The record of a
thread keeps the ItemSpaces it holds in creation order, as a list linked through them, and the
objects that hold no ItemSpace in a free list.

| Tried | Result |
| --- | --- |
| Cap 3: ask for 1, 2, 3, then `del` 2, then ask for 4, 5 and 6 | Held: `[1, 3]`, then `[1, 3, 4]`, `[3, 4, 5]`, `[4, 5, 6]`. 3 objects throughout. The values equal the uncapped ones. |
| A handle kept from before the `del` | `ItemDiscardedError` |
| Asking again for the deleted ItemSpace | `ItemDiscardedError` with the ordering check on. With it off, calculated again, right value. |
| `del` of a key the thread does not hold, and of one the cap has discarded | `KeyError` for both |
| `del` of an ItemSpace marked as in use | `ItemInUseError` |
| Another thread deletes a key that the first thread holds | `KeyError`. It then creates and deletes its own, and the first thread's ItemSpace is untouched. |
| "Ask, use, `del`" for 40 points under a cap of 1000, in a thread of its own | 1 object allocated |
| 30,000 random steps of asking, `del` and discarding everything, with caps from 1 to 40, the ordering check on and off | After every step the keys held, their order, the number of objects, the values and the handles agree with a plain specification of "the `K` most recently created that still exist". |

Time per point, in µs, best and median of 21 rounds on one CPU. The medians are far from the
best times here, so only differences of more than about 10 µs mean anything.

| | Best | Median |
| --- | ---: | ---: |
| Cap `None`, `del` after each point (today) | 65.4 | 98.3 |
| Cap 1, no `del` | 55.3 | 84.3 |
| Cap 1, `del` after each point | 56.8 | 85.0 |
| Cap 1000, no `del` | 72.9 | 96.9 |
| Cap 1000, `del` after each point | 59.9 | 88.1 |
| Cap 1, no `del`, with the earlier ring in place of the linked list | 58.6 | 85.8 |
| Cap 1000, no `del`, with the ring | 82.4 | 102.2 |

So `del` under a cap costs nothing that can be measured, the linked list is no slower than the
ring, and with `del` after each point a cap of 1000 runs like a cap of 1, because the freed
object is reused at once.

What the prototype showed about the earlier sketch of section 6, which is corrected there now:

- **The ring is not enough.** A `del` takes an ItemSpace out of the middle of the creation
  order. With the ring, the object that is reused for a newer ItemSpace keeps its old place
  and is discarded too early: a simulation of the ring with a free list, for the first row
  of the table above, ends with `[3, 5, 6]` held in place of `[4, 5, 6]`. The order needs
  removal from the middle, which the linked list gives. So does the dict of the thread,
  which decision 45 takes in its place (section 10.22).
- **The ordering check needs "not above", not "below".** The earlier sketch tested
  `idx < st.high`. After `del` of the highest key, that key is not held and equals the
  highest, and that test would let it be created again. Section 5.1 already said "not above".
- **The cap has to be tested first.** The first build took a free object before it compared
  the number held with the cap. After the cap was lowered from 3 to 2 during a run, a thread
  then held 3. With the test "held is not below the cap, so the oldest goes" first, it holds
  2. Lowering the cap below the number already held is not handled.

**Decision 46: under a cap `del` does nothing.** Decided at the review of D4
(fumitoh/modelx#326), which had built decision 18 on the exported model: `del` of an
ItemSpace that the thread held cleared it at once and put its object with the free ones,
and a key that the thread did not hold raised `KeyError`. The same PR then took that path
out. The generated method tests the cap and, under one, returns.

| Tried, on the exported test models of D4 | Result |
| --- | --- |
| Cap 3: ask for 1, 2, 3, then `del` 2 | Held: `[1, 2, 3]`, as before. The same objects, values and generations, and nothing is calculated again. Then 4 discards 1, and 5 discards 2 in its turn. |
| `del` of a key that is held, was discarded, was never created, or cannot be a key of the Space, such as a list | Nothing, and no error |
| "Ask, use, `del`" for 40 points under caps 1, 3 and 1,000, in the main thread and in a thread of its own | The values are right, and the thread ends with as many objects as the cap, or 40 under the cap of 1,000 |
| 3,000 random steps of asking, `del` and `_mx_clear_items()`, caps 1 to 40 | After every step the keys held, their order, the free objects and the values agree with a specification that has no `del` in it |
| `del` in another thread | Nothing, there or here |
| Without a cap, and on a locked Space | As today: the ItemSpace leaves the dictionary, and `KeyError` for a key that is not there |

What it costs, on the exported `BasicTerm_SC` of lifelib 0.17.5, Python 3.13, 2,000 model
points, each deleted after use. The time is the best of three runs:

| | µs per point | Memory held at the end |
| --- | ---: | ---: |
| Today, no cap | 881 | 0.1 MB |
| Cap 1 | 813 | 0.3 MB |
| Cap 10 | 821 | 2.0 MB |
| Cap 1,000 | 858 | 187 MB |
| Cap 10, with the `del` of decision 18 | 813 | 0.1 MB |
| Cap 1,000, with the `del` of decision 18 | 801 | 0.1 MB |

- **Memory.** With decision 46 a thread keeps up to the cap of ItemSpaces, 0.19 MB each,
  where with decision 18 it kept one empty object. It is what the cap holds without any
  `del`.
- **Time.** `del` under a cap takes 60 ns: a call and the test of the cap. So a cap with
  `del` runs as that cap runs without it, which took 814, 831 and 818 to 863 µs at caps of
  1, 10 and 1,000. With decision 18 a cap of 1,000 with `del` ran like a cap of 1, because
  the freed object was reused at once. The runs of one configuration differ by up to 5%.
- **Calculating again.** Under a cap `del` followed by a request gives the ItemSpace that
  is held, with its values. `_mx_clear_items()` followed by a request calculates again.

What decision 46 does to the findings above:

- **Removal from the middle of the order** is not needed any more: the cap takes the
  oldest, and `_mx_clear_items()` takes all. The order stays in the dict of the thread
  (decision 45), which gives it at no cost.
- **"Not above", not "below"**, for the ordering check: the case was a key after its own
  `del`. The key asked for last is always held now, so the case should not arise. D5
  settles whether the test for it stays.
- **The cap tested first** still matters, for the objects that `_mx_clear_items()` has
  freed, and only where the cap is lowered during a run.

### 10.12 Changing the cap during a run

Prototypes of the designs that were considered for a change of cap, each added to the one
of section 10.11. Decision 19 took "changing the cap discards every ItemSpace of the Space";
section 9 has the others.

"Applied at the next use": the record of a thread has one more field, the cap it last applied.

| Tried | Result |
| --- | --- |
| Cap 5 with 1 to 5 held, then cap 2 | Nothing changes until the thread's next request. Then 4 and 5 are held, in 2 objects, with nothing calculated again. Asking for 3 raises `Projection[3] is discarded`, and so does a handle taken for 3 before. A handle taken for 5 before still works. |
| The 3 objects that were dropped | Alive while the script keeps the handles it took for them, freed once it drops those. |
| Cap 5, everything discarded (5 free objects), then cap 1 | After the next request: 1 object, none free |
| Cap 1 raised to 4, then 2 to 6 asked for | 3, 4, 5, 6 held, in 4 objects |
| Cap set to `None`, an ItemSpace created, cap 4 again | Under `None` it is created as today. The thread's set is untouched and is found again under cap 4, with nothing calculated again. Under `None` again, the ItemSpace created before is still there. |
| A second thread holds 4; the first thread sets the cap to 2 | The second thread still holds 4 until its own next request, and 2 after it |
| The cap is lowered while the oldest ItemSpace is marked as in use | The next request raises `ItemInUseError` and discards nothing. The request after the ItemSpace is free applies the cap. |
| `del` of an ItemSpace that the lowered cap discards | `KeyError`: the cap is applied first |
| 30,000 random steps of asking, `del`, discarding everything and changing the cap between 1 and 8 (raised 2,045 times, lowered 2,085 times) | After every request the keys held, their order and the number of objects agree with a specification in which a thread applies a changed cap at its next request. No more is held, and no more objects exist, than the cap. |

The cost of the comparison, best and median of 21 rounds on one CPU:

| | Without it | With it |
| --- | ---: | ---: |
| `Projection[i]` for one that is held, ns | 66.1 / 70.1 | 66.5 / 70.0 |
| Cap 1, µs per point | 56.0 / 58.0 | 55.5 / 58.3 |
| Cap 1000, µs per point | 73.0 / 76.2 | 74.0 / 75.2 |

"Not applied to what a thread already holds": the `__call__` of section 10.11 as it is, and one
line in the discard-everything action that drops the objects beyond the cap.

| Tried | Result |
| --- | --- |
| Cap 5 with 1 to 5 held, then cap 2, then 6, 7 and 8 asked for | 4, 5, 6, 7, 8 held, in 5 objects: each new ItemSpace replaces the oldest |
| Then everything discarded, and 9, 10 and 11 asked for | 10 and 11 held. 5 objects without the line, 2 with it. |
| Cap 2 raised to 4, then 12, 13 and 14 asked for | 11, 12, 13, 14 held |
| Cap set to `None`, an ItemSpace created, cap 4 again, `None` again | As in the table above: the thread's set and the dictionary each keep what they have |
| 30,000 random steps of asking, `del`, discarding everything and changing the cap between 1 and 8 | After every step the keys held, their order and the number of objects agree with a specification of this design. Every value is right. A thread never has more objects than the highest cap since it last discarded everything. It held more than the cap of the moment at 10 to 14 percent of the steps, by up to 7. |

"Changing the cap discards every ItemSpace of the Space": the cap is set by a method,
`_mx_set_max_cache(cap)` in the prototype. The Space counts the changes, and the record of a
thread remembers the count it has seen.

| Tried | Result |
| --- | --- |
| Cap 5 with 1 to 5 held, then the cap set to 2 | Nothing held at once, 2 objects kept. Then 1, 2 and 3 can be asked for again with the ordering check on, and 2 and 3 are held. |
| Cap 2 raised to 4 | Nothing held at once |
| The cap set to the value it has | Nothing happens |
| The cap set to `None` | Nothing held, no objects kept |
| An ItemSpace created without a cap, then a cap set and removed again | The ItemSpace is gone; asked for again, it is created and calculated again |
| `0`, `-1`, `2.5`, `"3"` and `True` as the cap | `ValueError` for each |
| A second thread holds 4; the first thread sets the cap to 2 | The second thread still holds 4 until its own next request. That request discards them and holds 1, in at most 2 objects. |
| A second thread holds 4; the first thread sets the cap to `None` | The second thread's 4 ItemSpaces stay in its record, unused, while there is no cap: its requests then go to the dictionary of the Space and make no comparison. They are discarded at its first request after a cap is set again, or when the thread ends. |
| The cap set, or everything discarded, while an ItemSpace is marked as in use | `ItemInUseError`, and nothing is changed |
| Handles taken before the change, in the first build | They kept working until their object was reused, and those whose object was dropped kept working for good. They never returned a wrong value. |
| The same, once discarding makes the handles stale | `ItemDiscardedError` for all of them at once |
| 30,000 random steps of asking, `del`, discarding everything and setting the cap between 1 and 8 (changed about 4,300 times) | After every step the keys held, their order and the number of objects agree with a specification of this design. No more is ever held, and no more objects exist, than the cap. 232,147 uses of kept handles: each worked exactly while its ItemSpace was held. |
| A second thread is using one of its 3 ItemSpaces when the first thread sets the cap from 4 to 2 | A request that the second thread makes from inside that calculation raises `ItemInUseError` and discards nothing, and the value in use stays right. Its first request after the calculation discards the 3 and applies the cap. |
| All of the above on free-threaded Python 3.14 | The same results |
| Free-threaded Python 3.14: the first thread changes the cap between 1 and 8 as fast as it can for 10 s while 4 other threads calculate, which is not a supported use | About 6 million changes: no fault, no wrong value. Once the changes stop, each thread holds no more than the cap, in no more objects, after its next 2 requests. |
| The same between `None` and 3, about 20,000 changes in 30 s | No fault, no wrong value. After 37% of the changes from `None` to 3 at least one ItemSpace was in the dictionary of the Space under the cap: a thread that was creating it when the cap was set put it there. It stays until the next change of cap. |

In a first form of the last test the threads also deleted each other's ItemSpaces while
there was no cap. A request then raised `KeyError` now and then. That is today's code and
not this design: without a cap `__call__` tests the dictionary and reads it in two steps,
and another thread's `del` can fall between them. The exporter says so itself, and its
template for locked Spaces uses a single lookup for that reason. A change of cap empties
the dictionary, so it can do the same to a thread that is calculating without a cap.
Section 10.13 has the single lookup that removes this.

Its cost, best and median of 15 rounds on one CPU:

| | The prototype of 10.11 | With the counter |
| --- | ---: | ---: |
| `Projection[i]` for one that is held, ns | 68.6 / 69.5 | 72.1 / 73.3 |
| Cap 1, µs per point | 58.6 / 59.3 | 58.3 / 58.7 |
| Cap 1000, µs per point | 73.5 / 78.1 | 72.7 / 76.2 |
| Discarding everything with 1,000 held, µs | 75.9 / 130.7 | 155.2 / 214.5, with the handles made stale |

A second build closes the gap of the row on `None` (decision 20). A thread compares the
counter before it chooses between the dictionary of the Space and its own record, if the
Space has ever had a cap. A Space that never had one has no per-thread store, which is one
test of a pointer.

| Tried | Result |
| --- | --- |
| The other tests of the table above, on both Pythons | The same output, line for line |
| A second thread holds 4; the first thread sets the cap to `None` | At its next request the second thread discards the 4 and keeps no objects |
| The two runs on free-threaded Python 3.14 with the cap changing while 4 threads calculate | As above: no fault, no wrong value, and 38% in place of 37% |

Its cost, best and median of 15 rounds on one CPU. The machine was less steady in this round
than in the earlier ones, so the best values are the ones to compare.

| | The prototype of 10.11 | Decision 19 as first built | With decision 20 |
| --- | ---: | ---: | ---: |
| Never had a cap: `Projection[i]` for one that exists, ns | 42.9 / 43.8 | 37.8 / 48.2 | 44.2 / 47.2 |
| Never had a cap: create, calculate and `del`, µs per point | 69.8 / 77.5 | 66.9 / 75.3 | 68.3 / 80.5 |
| Cap 3: `Projection[i]` for one that is held, ns | 71.3 / 72.0 | 75.7 / 79.9 | 73.0 / 73.3 |
| Cap 1, µs per point | 57.8 / 72.0 | 57.2 / 67.6 | 58.0 / 67.2 |
| Cap 1000, µs per point | 70.1 / 79.5 | 71.3 / 77.9 | 72.6 / 89.3 |
| A cap was set and removed: `Projection[i]` for one that exists, ns | 42.8 / 56.7 | 42.8 / 48.7 | 78.6 / 90.5 |
| A cap was set and removed: create, calculate and `del`, µs per point | 71.8 / 86.7 | 66.8 / 83.8 | 68.4 / 83.3 |

Decision 20 costs 36 ns per request for a Space whose cap was removed, and nothing that
shows anywhere else. It is 5 lines more than the first build.

The last build of this section is this one with two more lines: the discard action returns
at once for a Space that never had a cap, so that calling it does not give such a Space a
per-thread store. It has decisions 18 to 21 together. Section 6 lists it with the two
changes of section 10.13.

| Tried | Result |
| --- | --- |
| Every test of this section for decision 19, on both Pythons | The same results |
| The discard action on a Space that never had a cap | Nothing is discarded, no per-thread store is made, and `Projection[i]` takes the same time after it as before |
| Free-threaded Python 3.14, the cap changing while 4 threads calculate | About 5.8 million changes between 1 and 8 in 10 s: no fault, no wrong value. Between `None` and 3: the same, and something was in the dictionary of the Space after 40% of the changes from `None` to 3. |

It is 47 lines more than the prototype of section 10.11, the 6 lines of decision 21
included.

"The cap cannot be changed while the Space has ItemSpaces": the same method, which raises in
place of discarding. It was built twice.

In the first build the method looks only at the record of the thread that calls it. Nothing
else is added: `__call__` and `__delitem__` are the same text as in the prototype of section
10.11.

| Tried | Result |
| --- | --- |
| The cap set before anything exists | Set |
| The cap lowered or raised while the thread holds 5 | `CapChangeError`, and nothing is changed |
| The cap set to the value it has | Nothing happens |
| Everything discarded, then the cap set from 5 to 2 | Set. 2 objects kept. A handle taken before the discard raises `ItemDiscardedError`. |
| The cap set to `None` after everything was discarded | Set. No objects kept. |
| A cap set while an ItemSpace created without a cap exists | `CapChangeError`. After discard-everything, which empties the dictionary when there is no cap, it is set. |
| A second thread holds 4, the first thread holds none and sets the cap from 4 to 2 | Set, because this build does not look at the second thread's record. The second thread then held 4 under the cap of 2, and after asking for two more still 4. After it discarded everything itself it held 2, with its 4 objects still allocated. |
| 30,000 random steps of asking, `del`, discarding everything and setting the cap between 1 and 8 (changed about 2,850 times, refused about 1,380 times) | After every step the outcome, the keys held, their order and the number of objects agree with a specification of this design. |

That the method missed the second thread is a property of this build, not of the design. The
Space is one object shared by all threads, and the method belongs to it. What the method
cannot reach is each thread's record: the prototypes keep it in thread-local storage
(`threading.local()`), which gives a thread its own record and no other.

In the second build the Space also keeps a list of the records of all its threads:

- The list holds weak references. A thread adds its record, under a lock, the one time the
  record is made. The same lock guards the first creation of the thread-local store.
- The method takes the lock and looks at every record that is still alive. It reads the
  records of other threads and changes nothing in them.
- The references are weak so that a record still goes when its thread ends. The entries of
  ended threads are dropped when the next record is added.
- The method drops the calling thread's spare objects beyond a lowered cap at once. Another
  thread drops its own at its next request that takes a spare object: 3 lines in
  `__call__`, on a path that a Space at its cap does not take.

| Tried | Result |
| --- | --- |
| A second thread holds 4, the first thread holds none and sets the cap from 4 to 2 | `CapChangeError`, and nothing is changed. The message says how many ItemSpaces were created without a cap, how many the calling thread holds, and how many other threads hold some. |
| The second thread discards everything, the first thread sets the cap to 2 | Set. The second thread then asks for 3 points: it holds 2, in 2 objects, where it had 4. |
| The second thread ends while it holds 2 | Its record is gone at once, before any garbage collection, and the cap can be changed. Its 2 ItemSpace objects are freed by the next garbage collection, as before. |
| 40 points on a pool of 4 threads under a cap of 3, the pool then idle | `CapChangeError`: 4 other threads hold some. The cap is set after every pool thread has run the discard-everything action, or after the pool is shut down. |
| No cap, and an ItemSpace created by a thread that has ended | `CapChangeError`: 1 created without a cap. Set after discard-everything. |
| 301 threads, each holds one ItemSpace and ends | The list has 2 entries, 1 of them alive |
| 6,000 random steps: 6 threads and the main thread ask, `del` and discard, and the main thread tries to set the cap between 1 and 8 | Changed 506 times and refused 1,387 times: refused exactly when some thread held an ItemSpace. No thread ever held more than the cap, or had more objects than the cap once it had created an ItemSpace under it. |
| The tests of the first build on one thread, with their 30,000 random steps | The same results |
| All of the above on free-threaded Python 3.14 | The same results |
| Free-threaded Python 3.14: the main thread tries to change the cap for 15 to 20 s while 1 to 4 other threads calculate, which is not a supported use | 5 to 10 million looks at the records of running threads: no fault, no wrong value. With caps 1 to 8 the cap changed 188,628 times under one running thread, which never held more than the cap. With `None` among the caps, a thread that was in the middle of creating an ItemSpace when the cap changed kept that one where the old setting puts it: in one run 1 ItemSpace was left in the dictionary of the Space under a cap, in another 1 in each of 3 threads' records without a cap. |

Its cost, best and median of 15 rounds on one CPU:

| | The method looks at the calling thread | The Space lists every thread's record |
| --- | ---: | ---: |
| `Projection[i]` for one that is held, ns | 71.4 / 76.6 | 73.9 / 79.4 |
| Cap 1, µs per point | 57.4 / 62.9 | 57.3 / 60.9 |
| Cap 1000, µs per point | 73.3 / 79.2 | 71.6 / 78.0 |
| One change of cap with nothing held, ns | 71 / 78 | 180 / 203, and 724 with 64 other threads alive |
| Making a thread's record, once per thread and Space, ns | 1,148 / 1,276 | 1,405 / 1,560 |

Lines added to the prototype of section 10.11 by each design, the declarations included, and
not counting the 6 lines of the two changes to discard-everything that all three have:

| | Lines | `__call__` and `__delitem__` |
| --- | ---: | --- |
| Changing the cap discards everything (decision 19) | 34 | A comparison is added to each |
| The cap cannot be changed while ItemSpaces exist, the method looks at the calling thread | 23 | Unchanged |
| The same, the Space lists every thread's record | 55 | 3 lines in `__call__`, where a spare object is taken |

### 10.13 Deleting every ItemSpace of a Space that has no cap

What exists today, checked on an export of `BasicTerm_SC` and on its compiled version:

| | Exported model | Compiled model |
| --- | --- | --- |
| `del Space[args]`, since modelx 0.26.0 | Deletes that one. `KeyError` if it does not exist. | The same |
| A method that deletes all | None. `clear_items()` and `clear_all()` exist in modelx only. | None |
| A way to list them | None that is public: no `len()`, no names | None |
| The dictionary of the Space, `_mx_itemspaces` | A script can read and empty it, but it is internal | It cannot be reached from Python |

So a script deletes them all by remembering every key it asked for and deleting each, as
lifelib's run scripts do after each point (section 10.11).

With decisions 18 to 21:

- `del Space[args]` works as today (decision 18).
- A change of cap empties the dictionary (decision 19). Setting a cap and removing it again
  therefore deletes them all, as a side effect.
- The discard-everything action leaves them alone, in the last build of section 10.12.

Decision 22 followed from this. Its build: the action also empties the dictionary when the
Space has no cap. The routine that a change of cap and a thread that catches up use stays
the calling thread's own.

| Tried | Result |
| --- | --- |
| A Space that never had a cap, 4 ItemSpaces, then the action | None is left after the next garbage collection. No per-thread store is made, and `Projection[i]` takes the same time after as before (45.8 and 46.4 ns). Asked for again, an ItemSpace is created and calculated again. |
| No cap, another thread has created `Projection[7]`, the first thread calls the action | It is gone for the other thread too, because the dictionary is shared. Asked for again, it is a new object with the right value. |
| Cap 4, both threads hold ItemSpaces, the first thread calls the action | The first thread holds nothing. The other still holds its 3. |
| Another thread catches up with a cap set to `None`, after the first has created 2 without a cap | The other thread discards its own 3. The 2 in the dictionary stay, as the same objects. |
| The tests of section 10.12 for decision 19 | The same results |
| All of the above on free-threaded Python 3.14 | The same results |
| Free-threaded Python 3.14, no cap: one thread calls the action about 5,000 times a second for 20 s while 4 others ask for the same ItemSpaces again and again | No wrong value. `KeyError` at 27 of 635,178 requests, and at 20 of 715,017 in a second run: the dictionary was emptied between the test and the read of today's lookup. With the GIL, none in 49 million requests, during which the action ran 1,021 times. |

It is 4 lines more than the last build of section 10.12.

With the key looked up once on the path without a cap, as in section 6:

| Tried | Result |
| --- | --- |
| The stress run above | No wrong value and no exception in 607,682 requests |
| Every other test of this section and of section 10.12 for decision 19, on both Pythons | The same results |

| A Space that never had a cap, best and median of 15 rounds | Today's generated code | The cap code, tested and then read | The cap code, one lookup |
| --- | ---: | ---: | ---: |
| `Projection[i]` for one that exists, ns | 42.4 / 50.1 | 44.5 / 63.8 | 38.1 / 44.2 |
| Create, calculate and `del`, µs per point | 67.7 / 72.8 | 67.1 / 70.3 | 67.9 / 74.3 |

A model exported without the cap code (decision 13, the default). For decision 23, two
methods were added by hand to `BaseSpace` in the `_mx_sys.py` of a stock export of
`BasicTerm_SC`: the discard-everything action in the form that only empties the
dictionary, and a method that sets the cap and only raises. The classes module was left as
exported, and the package was compiled with modelx-cython as it is today.

| Tried, on the exported and on the compiled model | Result |
| --- | --- |
| 3 ItemSpaces, then the action | None is left. Asked for again, an ItemSpace has the right value. |
| The action on a Space without parameters | Nothing happens |
| Setting a cap | `RuntimeError` saying that the model was exported without the cap code |
| mx2cy | Translates and compiles the package unchanged |
| The same two methods under the cap code of section 6 | The generated methods of `Projection` take their place: every test of this section and of section 10.12 for decision 19 gives the same results. On `Data`, which has no parameters, setting a cap raises the error of the base class and the action does nothing. |

The last build has the names of decision 24 and is the code of section 6: the cap code
under `_mx_set_item_cap`, `_mx_item_cap` and `_mx_clear_items`, on a base class with the
three members of decision 23.

| Tried | Result |
| --- | --- |
| Every test of this section and of section 10.12 for decision 19, on both Pythons, the stress runs included | The same results |
| `Projection._mx_item_cap` | `None` without a cap, the number with one |
| `Projection._mx_item_cap = 5` | `AttributeError`: not writable |
| `Projection._mx_cap`, the field | `AttributeError`: a script cannot reach it in the compiled model |
| On `Data`, which has no parameters | `_mx_item_cap` is `None`, `_mx_set_item_cap(3)` raises the error of the base class, `_mx_clear_items()` does nothing |

Seen while testing, and separate from this design: `list(Space)`, `for x in Space` and
`x in Space` never end on an exported parameterized Space today
(fumitoh/modelx-cython#70). The class has `__getitem__` and no `__iter__`, so Python asks
for `Space[0]`, `Space[1]` and so on, and each one is created. `for x in Projection`
created 50,127 ItemSpaces in 0.5 s, and `list(Projection)` ran the process out of memory.
In the compiled model the process grows by about 1.6 GB a second, and Ctrl-C does not stop
`x in Space` or `list(Space)`. modelx itself refuses with `TypeError: 'Space' is not
iterable`. The same method in the exported class fixes both models, and mx2cy compiles it
unchanged (tested). The maintainer rates it an edge case.

### 10.14 The direction of the ordering check

Decision 8 first had the keys ascend. A recursive formula asks for the ItemSpaces of a nested
Space upwards or downwards depending only on the order of its operands. In modelx, with
`Inner[t0]` a nested parameterized Space and `RM(0)` asked for:

| Formula of `RM(t)` | `Inner[t0]` is asked for with `t0` = |
| --- | --- |
| `RM(t + 1) / 1.05 + Inner[t].scr()` | 5, 4, 3, 2, 1, 0 |
| `Inner[t].scr() + RM(t + 1) / 1.05` | 0, 1, 2, 3, 4, 5 |

Three versions of the check were built side by side, with the same interface:

- **Ascending only**, as decision 8 first stood.
- **A given direction.** The run gives a direction for each ordered parameter: `"-t0"` in
  the order tuple runs downwards. It is one direction for the Space, for every thread.
- **Automatic.** A thread's keys move like nested loops over the ordered parameters, the
  first one outermost. Each loop runs one way, which is taken from its first step. When an
  outer parameter moves, the parameters inside it start again and may run either way. There
  is no setting.

All three keep the guarantee: between two discards of everything a thread creates a key at
most once, so a discarded ItemSpace is never calculated again without an error.

The recursive formula on the exported model, with the nested Space capped at 1:

| | `RM(t+1)/1.05 + Inner[t].scr()` | `Inner[t].scr() + RM(t+1)/1.05` |
| --- | --- | --- |
| Ascending only | Error at `Inner[10]` | Runs |
| A given direction, `t0` downwards | Runs | Error at `Inner[1]` |
| Automatic | Runs | Runs |

Where it runs, 12 ItemSpaces are calculated, one per `t0`, and the value is modelx's.

What each accepts, on `Inner[t0, shock]` with a cap of 2:

| The run | Ascending only | A given direction | Automatic |
| --- | --- | --- | --- |
| `t0` outer, both upwards | Runs | Runs | Runs |
| `t0` outer and downwards | Error | Runs with `("-t0", "shock")` | Runs |
| `t0` upwards, `shock` downwards | Error | Runs with `("t0", "-shock")` | Runs |
| `shock` changes its way each time `t0` moves | Error | Error under every declaration | Runs |
| `shock` outer | Runs with the order `("shock", "t0")` | The same | The same |
| `shock` outer, `t0` downwards | Error | Runs with `("shock", "-t0")` | Runs with `("shock", "t0")` |
| Back to a `t0` that was left | Error | Error | Error |
| Arguments that cannot be compared | `TypeError` | `TypeError` | `TypeError` |

Automatic takes the direction from the first step, so it does not find which parameter is
the outer loop. That still comes from the declaration of the Space or from the order tuple.

| Tried | Result |
| --- | --- |
| Each version against a specification that remembers every key and judges the whole sequence: every sequence of requests of length 5 to 7, for Spaces of 1 to 3 parameters and every choice of ordered parameters | 797,348 sequences for ascending only and for automatic, 3,469,292 for a given direction with every direction: each request accepted or refused as the specification says |
| 20,000 random sequences each, with keys out of turn and restarts | About 130,000 requests each, all as the specification says. No key accepted twice. |
| In the capped pool of section 10.8, `Inner[t0, shock]` with a cap of 2, 300 random runs each | No wrong value, and no ItemSpace calculated twice between two discards of everything |
| The compiled prototype with one integer parameter: about 27,000 random steps each, with `del` and discards | Every request as the rule says. No key created twice between two discards. |
| The compiled prototype: `del` of the last key and then that key again; a held ItemSpace asked for again; the check off | Error; the ItemSpace that is held; nothing refused. In all three. |
| Two threads under one setting, one upwards and one downwards | Automatic: both run. The other two: the thread that goes downwards gets the error. |
| lifelib `TradLife_A_EX1`, `risk_margin(0)`, ascending only against automatic | The same. With a nested cap of 10 both run, with identical results and 160 nested ItemSpaces per point. With 8 and with 1 both raise at the same request, which goes back to a discarded ItemSpace. |
| The compiled tests and the random sequences on free-threaded Python 3.14 | The same results |

How much code each takes:

| | Ascending only | A given direction | Automatic |
| --- | --- | --- | --- |
| The check for several parameters, shared code that is written once | 25 lines | 38 lines, 13 more | 36 lines, 11 more |
| The check generated for a Space with one integer parameter | As in section 6 | 3 lines more: 8 added or changed, 5 of them in place of others | 10 lines more: 17 added or changed, 7 of them in place of others |
| What the run has to say | Nothing | The direction of each parameter that runs downwards | Nothing |

The 13 lines of a given direction are a small class that compares the other way round and
the reading of the `-`. The lines of automatic are the search for the first ordered
parameter that differs and the record of which way each runs.

Time, cap 1 with the check on, µs per point, best and median of 15 rounds:

| | Ascending only | A given direction | Automatic |
| --- | ---: | ---: | ---: |
| Upwards | 57.7 / 67.6 | 56.9 / 64.4 | 57.7 / 64.7 |
| Downwards | | 57.0 / 65.5 | 57.8 / 62.9 |

What automatic changes besides the direction. The first step decides: after
`Projection[5]`, asking for `Projection[3]` is accepted, where ascending only refuses it
although `Projection[3]` was never created; `Projection[4]` is then refused. Each thread
finds its own direction.

The setting of the check (decision 25), built on the automatic version: `_mx_set_item_order`
and `_mx_item_order` on `Projection`, on by default, and the two members of the base class.
It is 30 lines in the classes module and 6 in the base class.

| Tried | Result |
| --- | --- |
| Before anything is set | `_mx_item_order` is `("idx",)`. With a cap of 1 and nothing else set, asking for 1, 2, 3, 2 raises at the second 2. Reading the setting makes no per-thread store. |
| `True`, `False`, `("idx",)`, `["idx"]` | Accepted. It then reads `("idx",)`, `False`, `("idx",)`, `("idx",)`. |
| `("x",)`, `()`, `"idx"`, `1`, `None`, `("idx", "idx")` | `ValueError` for each |
| `Projection._mx_item_order = False` | `AttributeError`: not writable |
| Cap 3 with 1, 2, 3 held, the check switched off | Nothing held. A handle taken before raises `ItemDiscardedError`. 3, 1, 2, 1 can then be asked for in that order. |
| Switched on again | Nothing held. Then 5 and 4 are accepted and 6 is refused. |
| Set to the value it has | Nothing is discarded |
| Changed while an ItemSpace is in use | `ItemInUseError`, and nothing is changed |
| Changed while an ItemSpace created without a cap exists | That ItemSpace is gone |
| Another thread holds 11, 12, 13, going upwards; the first thread changes the setting and changes it back | The other thread's next request, for 5, is accepted: its ItemSpaces were discarded and its check started again |
| On `Data`, which has no parameters | `_mx_item_order` is `False`, and `_mx_set_item_order(True)` raises the error of the base class |
| Every earlier test of sections 10.12 to 10.14 on this build, on both Pythons | The same results |

The automatic version was taken (decision 8). The code of section 6 has it. The tests of
sections 10.12 and 10.13 were run again on that build, on both Pythons, with the same
results; the random test of section 10.12 was run with its own rule changed to the one
direction, and all 30,000 steps agree.

### 10.15 What a reused ItemSpace keeps

Found while checking decision 27. A new ItemSpace copies the References of its Space when it
is created (`_mx_copy_refs`). A reused one keeps those it had: reuse clears the values and
assigns the new arguments (sections 5.9 and 5.10), and nothing more.

A Space `P[i]` with a Reference `rate = 0.05` and a Cells `f` that returns `rate * (i + 1)`,
on the logic prototype of section 10.8:

| The script | Without a cap | Cap 1 |
| --- | --- | --- |
| `P[0].f()`, then `P.rate = 0.10`, then `P[1].f()` | 0.05, then 0.20 | 0.05, then 0.10 |
| The same with everything discarded before the change | | 0.05, then 0.10 |

Without a cap `P[1]` is a new ItemSpace and takes the new `rate`. With a cap it is the object
that was `P[0]`, with the old one. The values differ and nothing reports it. Discarding
everything does not help, because the objects are kept.

With one step added to reuse, the References of the Space copied again as at creation:

| Tried | Result |
| --- | --- |
| The script above, cap 1, with and without the discard | 0.05, then 0.20, as without a cap |
| The compiled prototype: a Reference of `Projection` changed between two model points | Before: `Projection[1]` has the changed Reference without a cap and the old one with cap 1. With the step: the changed one in both. |
| Every earlier test of sections 10.8 and 10.12 to 10.14 with the step, the compiled ones on both Pythons | The same results |
| The cost of the step | 43 ns for the four References of `Projection`, called from Python. Per point it does not show: 58.4 against 57.2 µs at cap 1 and 70.7 against 70.6 at cap 1000, best of 25 rounds. |

An attribute that a script adds to an ItemSpace, which only an export without `__slots__`
allows:

| | Result |
| --- | --- |
| Without a cap: `P[0].note = "checked"`, then `P[1]` | `P[1]` has no `note` |
| Cap 1: the same | `P[1]` has `note`, since it is the same object |
| The default export, with `__slots__` | `P[0].note = "checked"` raises `AttributeError` |

Decision 28 followed, in three steps. The maintainer first said that exported and compiled
models are not meant to be modified. Then: a Reference may be assigned only on a clean
slate, before any calculation and before any ItemSpace is created, or when the model is
back in that state. Then, to keep the reuse of ItemSpaces out of it: only before any run,
and a Reference of the model not at all. Assigning after a run is left to
fumitoh/modelx#304, and a Reference of the model to fumitoh/modelx#305.

What today's exported model does, without a cap. The model: `Data.level()` is `base * g`
with `base = 100` and `g = 2`, and `P[i].f()` is `Data.level() * rate * (i + 1)` with
`rate = 0.05`. As exported, `P[0].f()` is 10.0. modelx gives 30.0 in every row.

| | The assignment | `P[0].f()` |
| --- | --- | --- |
| Before any run | `P.rate = 0.15`, a Reference of the Space | 30.0 |
| Before any run | `Data.base = 300`, a Reference of another Space | 30.0 |
| Before any run | `mx_model.g = 6`, a Reference of the model | 10.0: no effect. Each Space has its own copy of the model's Reference. With `Data.g = 6` as well it is 30.0. |
| After `P[0].f()` | `P.rate = 0.15` | 10.0, the value it had. `P[1].f()` is 60.0, with the new rate: the two disagree. |
| After `P[0].f()` | `Data.base = 300`, then every ItemSpace deleted | 10.0. `Data.level()` is still 200, and nothing in an exported model clears it (fumitoh/modelx#116). |

So "before any run" is what works today for a Reference of a Space. The compiled model
gives the same five results. Two things stand in the way of more:

- A Reference of the model that is assigned on the model object does not reach the Spaces,
  even before any run. Each Space has its own copy, and a Space with a Reference of its own
  under the same name looks the same in the generated class. By decision 28 such a
  Reference is not changed (fumitoh/modelx#305).
- A model in which a Space without parameters has calculated a value cannot get back to a
  clean slate, because nothing clears that value (fumitoh/modelx#116).

What "back in the state of a clean slate" would mean for a capped Space. After everything
was discarded it holds no ItemSpace, but it keeps the objects for reuse, and they have the
References they were created with. The row "the same with everything discarded before the
change" above is this case: 0.05, then 0.10 where a new ItemSpace gives 0.20. With the step,
a capped Space in which everything was discarded behaves as a new one. This is why the
assignment is allowed only before any run for now, and the step is the first one that
fumitoh/modelx#304 recommends.

Nothing refuses an assignment today, whatever the state of the model, and by decision 28
nothing will: the rule is stated in the documentation. Who makes one:

- lifelib 0.17.5: no script that runs an exported model assigns anything on it.
- modelx's export tests: `test_macro_cannot_create_a_reference_under_slots` has a macro that
  adds a Reference to a Space of the exported model, and asserts that it works without
  `__slots__`. The documentation of the export speaks of "a macro or a formula that assigns
  a Reference".
- The companion note tried its idea by assigning a stand-in over a Reference of a compiled
  model.

Whether a model can refuse the assignment of a Reference was tried on `BasicTerm_SC`,
before the maintainer decided for the documentation alone. fumitoh/modelx#304 has it as an
optional step:

| | Today | Tried |
| --- | --- | --- |
| The compiled model | `Projection.np = x` is accepted: mx2cy declares the fields of the References `public` | The 10 fields declared `readonly`: the model loads and gives the same values, and the assignment raises `AttributeError: attribute 'np' ... is not writable`. It costs nothing, since compiled code writes the fields directly. |
| The exported model | Accepted | A `__setattr__` on each Space class that refuses the names of its References once the model is loaded, with the model's own assignments of References written as `object.__setattr__`: the assignment raises. 104 attribute assignments per model point pass through it, since most values are kept in dictionaries. 726 against 674 µs per point at best and 958 against 939 at the median of 21 rounds, which is about 2% and within what this machine varies. |

### 10.16 The error classes: names, base classes and where they are defined

Decision 30. The cap raises two errors of its own:

| Decided | In the prototypes before | Base class | Raised when |
| --- | --- | --- | --- |
| `ItemDiscardedError` | `DiscardedError` | `LookupError` | `Space[args]` is refused by the ordering check (section 5.3), or a handle is used after its ItemSpace was discarded (section 5.4) |
| `ItemInUseError` | `ReentrantError` | `RuntimeError` | An ItemSpace that is being calculated would have to be discarded: by the cap, by `del`, by `_mx_clear_items()`, by a change of the cap or of the order, or by a thread that catches up with such a change |

The names use "item" as the names of decisions 13, 24 and 25 do, and the words of the
decisions: "discarded" and "in use". "Reentrant" names one cause only: a thread that catches
up with a change made by another thread (section 5.12) has re-entered nothing. Neither
name is used in modelx, modelx-cython or lifelib 0.17.5.

modelx itself has one error for the second case of the first row: a deleted ItemSpace that a
script kept and uses raises `modelx.core.errors.DeletedObjectError`, an `Exception`. The same
name was not taken: it would be another class in another module, so a script that
imports modelx's would not catch it, and under a cap the object is not deleted but reused.

**The base class of the first.** Tried in plain Python, with a stand-in that refuses key 3
and a stand-in for a stale handle:

| Base class | `list(Space)` | `x in Space` | `hasattr(handle, name)` | `getattr(handle, name, 0)` | `str(error)` |
| --- | --- | --- | --- | --- | --- |
| `LookupError` | raises | raises | raises | raises | the message |
| `IndexError` | `[0, 10, 20]`, no error | `False`, no error | raises | raises | the message |
| `KeyError` | raises | raises | raises | raises | the message in quotes |
| `AttributeError` | raises | raises | `False`, no error | `0`, no error | the message |

`IndexError` ends the old way of iterating, which is the one an exported Space answers to
(fumitoh/modelx-cython#70), and `AttributeError` is what `hasattr` and `getattr` with a
default take for "no such attribute". Either would turn the error into a wrong answer.

**Where they are defined.** The prototype defined the two classes in the generated module.
The design puts them in `_mx_sys.py`, the hand-written module that is the same in every
export, as it does the members of decision 23. Built that way and run on CPython 3.13.18
and free-threaded CPython 3.14.10, with Cython 3.3.2:

- The prototype of section 6, with its 45 `raise` statements written as
  `raise _mx_sys.ItemDiscardedError(...)` and `raise _mx_sys.ItemInUseError(...)`: every
  earlier test, the stress runs of sections 10.12 and 10.13 among them, gives the same
  results on both Pythons. The generated module needs no new
  import and no new name: it reads `_mx_sys.import_module` in the same way today.
- A stock export of `BasicTerm_SC` with the two classes added to `_mx_sys.py` and a method
  added to the generated class that raises them, compiled by modelx-cython as it is
  (`main` at `d22426f`). mx2cy needed no change. In the exported and in the compiled
  package alike:

  | Check | Result |
  | --- | --- |
  | `<package>._mx_sys.ItemDiscardedError`, after `import <package>` alone | The class the model raises |
  | `except LookupError` and `except RuntimeError`, with no import | Catch them |
  | An error pickled and read back | Same class, same message |
  | Raised in a worker process (`ProcessPoolExecutor`, started by fork and by spawn), caught in the parent | Same class |
  | `Projection[1].pv_net_cf()` | 1181.547003, as without the classes |

**The package's own namespace was tried too.** A line
`from ._mx_sys import (ItemDiscardedError, ItemInUseError)` in the generated `__init__.py`
makes them `<package>.ItemDiscardedError`. It works in both packages, because mx2cy copies
`__init__.py`. It was not taken, for two reasons:

- That namespace holds names chosen by the modeler: the model's name and the name of every
  macro (`from ._mx_macros import (...)`). modelx accepts a macro of any valid name that is
  not a Space or a Reference of the model, so one called `ItemInUseError` is accepted and
  would take the place of the class. `_mx_sys` holds no name chosen by the modeler. The
  same gap exists today for `mx_model`: a macro of that name is accepted, the other macros
  of the model then fail in modelx itself, and the exported package's `mx_model` is the
  macro. That is an edge case of modelx and not part of this design
  (fumitoh/modelx#306).
- Written for every export, the line changes the generated `__init__.py`, which decision
  13 leaves as it is for an export without the cap code. Written only with the option, the
  package has the two names in some exports and not in others, while `_mx_sys` has them in
  all.

### 10.17 Where a nested Space keeps its cap

A proposal, not a decision (section 11).

The cap of a top-level Space is a field of the Space object, and that object is the one
that answers `Space[args]`. A nested parameterized Space has no single such object. In
today's exported model of the test model of section 10.8, `Proj[i]` with the nested
`Inner[t0, shock]`:

| Checked | Result |
| --- | --- |
| `Proj.Inner`, `Proj[1].Inner` and `Proj[2].Inner` | Three objects of the same generated class, each with its own dictionary of nested ItemSpaces |
| A pointer from `Proj[1].Inner` to `Proj.Inner` | None is kept. The two are paired only while `Proj[1]` is created, in the loop that copies the References |
| A field set on `Proj.Inner` | Not seen by `Proj[1].Inner`, created before, nor by `Proj[3].Inner`, created after |

So the cap of `Inner` is either a field of each of these objects, copied from `Proj.Inner`
when the outer ItemSpace is created, as a Reference is, or it is read from `Proj.Inner`
through a pointer that each copy keeps.

| | A field of each object | Read from the Space it was copied from |
| --- | --- | --- |
| Set on `Proj.Inner` before the run | Reaches the outer ItemSpaces created afterwards | Reaches all |
| Changed between runs, which decision 19 allows | Does not reach the outer ItemSpaces that exist. Under an outer cap those are reused for the rest of the process, so they keep the old cap, as a reused ItemSpace keeps its References (section 10.15) | Reaches every outer ItemSpace of every thread at its next use, by the counter of decision 19 |
| Different caps in two outer ItemSpaces | Possible. No use for it is known | Not possible |
| What it takes | The field, copied in the loop that copies the References | A pointer in each Space object of the tree of an ItemSpace, set in that loop |

What the second costs was measured on the prototype of section 6, with its request path
reading the cap, the counter and the setting of the ordering check through such a pointer.
Nanoseconds for `Projection[5]` when it is held under a cap of 3, best of 15 rounds on
CPython 3.13.18 and of 7 on free-threaded CPython 3.14.10:

| The settings are read | Python 3.13 | Free-threaded 3.14, one thread |
| --- | ---: | ---: |
| From the object itself, as in section 6 | 68.5 | 118.4 |
| Through the pointer, directly: `self._mx_src._mx_cap` | 69.5 | 122.8 |
| Through the pointer, bound to a local variable first | 71.2 | 133.3 |

- A Space that never had a cap: 36.7 ns in all three, on Python 3.13.
- A point with a cap of 1: 57 µs with the pointer and without, within the variation between
  rounds.
- With 4 threads asking at the same time on free-threaded 3.14, the direct read did not
  differ from the object's own fields beyond the variation between runs.
- Bound to a local variable, the pointer makes Cython take a reference on the Space at
  every request. On a free-threaded build that is an update of a count that all threads
  share. The generated code has to read through the pointer directly.

Not built: the nested form itself. The measurement is on a single Space whose pointer
points to itself, so it does not include reading from another object.

Proposed before decision 31: read from the Space it was copied from. With the cap
changed only before any calculation, the first column of the table is enough (section
10.18). What follows is what a cap that can change between runs would need.

- `Proj.Inner._mx_set_item_cap(cap)` is the one place where the cap of `Inner` is set, and
  `_mx_item_cap` reads the same value on every copy. The method raises on a copy.
- The counter of decision 19 and the setting of the ordering check (decision 25) are kept
  in the same place.
- After a change, each copy discards its nested ItemSpaces at its next use, as another
  thread does (section 5.12): the Space does not know its copies.

### 10.18 The cap changed only before any calculation: the simplest form

Decision 31 is the rule; this is what it allows. The maintainer agreed to the list at the
end (decisions 32 to 35).

Under the rule every ItemSpace, of every thread and at every level of nesting, is created
after the cap was set. So nothing has to be discarded by a change, no thread has to find
out about one, and a nested Space object can take its cap when it is created.

| Part | As decided before the rule | The simplest form under the rule |
| --- | --- | --- |
| `_mx_set_item_cap(cap)` | Discards the calling thread's ItemSpaces, empties the dictionary, counts the change (decision 19) | Checks the value and stores it. The first time a cap is set it makes the per-thread store |
| `_mx_set_item_order(order)` | The same discarding and counting (decision 25) | Checks the value and stores it |
| A request, `del` | Compares the thread's counter with the Space's and catches up (decisions 19 and 20) | Reads the cap. No counter, no catching up |
| The cap of a nested Space | Open: section 10.17 | A field of each Space object. The copy inside an outer ItemSpace takes it from the Space it is copied from, in the step that copies the References |
| The discard-everything action, `del`, the handle, the ordering check, the two errors | | Unchanged |

Built on the prototype of section 6 (CPython 3.13.18 and free-threaded CPython 3.14.10):

| Measured | As decided | The simplest form |
| --- | ---: | ---: |
| Non-blank lines that the cap code adds to the generated module and its declarations, one capped Space | 749 | 713 |
| `Projection[5]` for one that exists, no cap, ns | 36.6 | 35.7 |
| `Projection[5]` for one that is held, cap 3, ns | 69.2 | 67.5 |
| A new point each time, cap 1, µs per point | 55.7 | 56.0 |

The 36 lines are 5% of the cap code. What the rule removes is mostly rules: the counter,
what another thread does at its next use, the error from a setter while an ItemSpace is in
use, and the 36 ns that a Space pays after its cap was removed (section 5.12).

With the rule kept, the cap and the ordering setting set once in a new process:

| Test | Result |
| --- | --- |
| Random requests, `del` and discard-everything against the specification, caps `None`, 1, 2, 3, 5 and 8, the ordering check on and off: 24 runs of 4,000 steps on Python 3.13, and 8 runs on free-threaded 3.14 with the caps `None`, 1, 3 and 8 | Every step as the specification says, the kept handles included |
| 4 threads on free-threaded 3.14, caps 1 and 3, 4,800 points each run | No wrong value, no error, each thread holds no more than the cap |
| The nested test model of section 10.8 on the logic prototype, the cap a field of each object copied when the outer ItemSpace is created: 8 combinations of an outer and a nested cap, 200 points each | The same values and the same numbers of objects as with the cap a constant of the class. Every copy has the cap of `Proj.Inner` |

With the rule broken, nothing is discarded by a change:

| Test | Result |
| --- | --- |
| The cap and the ordering setting changed at random moments, 30,000 steps with 4,491 calls that set the cap and 2,892 that set the ordering, on both Pythons | No wrong value in 30,000 steps and 231,574 uses of kept handles and objects |
| What stays in memory | The thread held more objects than the cap at 20,062 of the 30,000 moments, up to 8, the largest cap it had been given. Up to 26 ItemSpaces created without a cap stayed in the dictionary of the Space while a cap was set |
| Cap 5 with 1 to 5 held, then the cap set to 2, then 6, 7 and 8 asked for | The 5 objects stay: 4 to 8 are held, and a handle taken for 1 before the change still worked after it. In the build where a change discards, 7 and 8 are held in 2 objects and the handle raises |
| The nested cap changed on `Proj.Inner` after 100 of 200 points, outer cap 3 | No wrong value. The copies inside the 3 outer ItemSpaces kept the old cap |

So breaking the rule costs memory and never a value, in what was run. It was run on one
thread only.

As proposed:

- The cap is a field of each Space object, copied for a nested Space as above. Decision 32.
- The two setters store the value. The code of decisions 19 and 20 is left out for now, and
  with it the clause of decision 25 that a change of the ordering setting discards.
  Decision 33.
- The rule covers the ordering setting too: it shares the routine that is left out.
  Decision 34.
- The rule is stated in the documentation only, as decision 28 is. Decision 35.
- Lifting the rule later needs what sections 5.12, 6 and 10.17 describe. It is
  fumitoh/modelx#307.

### 10.19 `del` of a nested ItemSpace whose Space has no cap

Decision 36.

If the nested Space has a cap, `del` does nothing and the cap reuses the objects (decision
46; when this section was written, decision 18 applied and `del` kept the object). This
section is about a nested Space without one. For a Space without a cap, `del Space[args]`
is today's code: the ItemSpace leaves the dictionary and its object is dropped (section
5.11). But under an outer cap the objects of such a nested Space are kept when the outer
ItemSpace moves to its next point, and the next point reuses them (decision 12, section
5.10). So
two cases differ by the outer Space:

| The outer Space | `Space[args]` gives | The nested objects | `del` of a nested ItemSpace |
| --- | --- | --- | --- |
| Has a cap | Handles, down the tree (section 5.10) | Kept when the outer ItemSpace moves on | Open: dropped or kept |
| Has no cap | The objects themselves, as today | Never reused | Dropped, as today. Kept would give wrong values (below) |

For the open case:

| | The object is dropped | The object is kept |
| --- | --- | --- |
| Like | `del` on any Space without a cap | `del` on a capped Space as decision 18 had it, and what the outer ItemSpace does to its nested ItemSpaces when it moves on (step 3 of section 5.10) |
| The next request for a nested ItemSpace | Creates an object | Reuses that object first |
| Memory | Returned at once | Kept until the outer ItemSpace itself is dropped. No more objects than were held at one time |
| A handle kept to it | Still works, on an object that is no longer the Space's, until the outer ItemSpace is reused | Raises |
| What it takes | Today's line | The nested Space object has to know that its outer ItemSpace is reused, by a flag copied when the tree is created as the cap is (decision 32); `del` has to refuse an ItemSpace in use; the object is cleared and dropped (decision 47) |

The nested test model of section 10.8 on the logic prototype, the nested Space without a
cap, 200 outer points with 8 nested ItemSpaces each, deleted by the script.

With an outer cap of 1:

| The script | `del` | Wrong values | Nested objects created |
| --- | --- | ---: | ---: |
| Asks for one, uses it, deletes it | Dropped | 0 | 1,600 |
| | Kept | 0 | 1 |
| Asks for all 8, uses them, deletes all | Dropped | 0 | 1,600 |
| | Kept | 0 | 8 |

Without any `del` the same run creates 8. So with "dropped", a script that deletes nested
ItemSpaces under an outer cap brings back the creations that decision 12 removed. In the
compiled model making and dropping one ItemSpace of `Projection` takes 28 µs, or 2.9 µs
with the companion change of section 8.1, against 0.6 µs for a reuse (section 10.7).

With no cap anywhere, so that no handle exists: the script keeps `Proj[1].Inner[0, 0]`,
deletes it, and asks for `Proj[1].Inner[3, 1]`.

| `del` | The kept reference | Its `pv()` before and after |
| --- | --- | --- |
| Kept | Is now the object of `Inner[3, 1]` | 305.8865, then 349.2720, the value of `Inner[3, 1]`, with no error |
| Dropped, as today | Still its own object | 305.8865 both times |

No script or notebook of lifelib 0.17.5 deletes a nested ItemSpace: all 26 `del` statements
on an ItemSpace are `del model.Projection[...]`, on a top-level Space.

Decided: dropped, as today, wherever the Space has no cap. It is one rule for every Space,
it needs no new code, and it is right in both cases. A script that wants the objects of
nested ItemSpaces reused gives the nested Space a cap. The cap then reuses them, and `del`
does nothing (decision 46, which replaced the decision 18 that applied here).
"Kept" for every nested Space without a cap was proposed first; the run with no cap
anywhere shows that to be wrong.

### 10.20 The companion changes of section 8, built for their size

The maintainer asked how much code each of the three takes. Two were built. The third is an
estimate. Tests are not counted in any of them.

| Change | Code | Where |
| --- | --- | --- |
| `del` frees the ItemSpace at once (8.1) | 20 lines: a method of 19 lines on `BaseSpace` in `_mx_sys.py`, and one changed line in the `__delitem__` template | modelx. mx2cy at `d22426f` compiled the result unchanged |
| One byte per flag (8.2) | 11 lines: 9 changed and 2 added | modelx-cython: `typedefs.py`, `transformer.py` and `_mx_sys.pxd` |
| No cache for a Cells with a single caller (8.2) | Not built. Estimated at 100 to 150 lines | modelx-cython: `usage.py`, the rewrite of the Cells, and a key of the spec |

**`del` frees at once.** The generated `__delitem__` becomes
`self._mx_itemspaces.pop(item)._mx_release()`, and the method is:

```python
def _mx_release(self):
    space: BaseSpace                            # typed for the compiled model
    item: BaseSpace
    for space in list(self._mx_walk()):
        try:
            items = space._mx_itemspaces
        except AttributeError:                  # exported: a Space without parameters has none
            items = None
        if items:                               # nested ItemSpaces first
            for item in list(items.values()):
                item._mx_release()
            items.clear()
        space._space = None
        space._parent = None
        space._mx_roots.clear()
        space._mx_cells.clear()
        space._mx_is_cells_set = False
```

Objects of the generated classes that are alive, with the garbage collector switched off,
after 20 points were calculated and deleted:

| Model | Made | Left right after `del`, today | With the change |
| --- | ---: | ---: | ---: |
| `BasicTerm_SC`, exported | 20 | 20 | 0 |
| `BasicTerm_SC`, compiled by mx2cy at `d22426f` | 20 | 20 | 0 |
| The nested test model of section 10.8, exported | 400 | 400 | 0 |
| A test model whose nested Space has References into its own tree (section 5.10), exported | 220 | 220 | 60 |

- **The 60 that are left** are the outer ItemSpace, its child Space and its nested Space of
  each point. The References between them still hold them together until the collector
  runs. Clearing those needs the names of the References of each class, which the exporter
  knows: a few more lines, not built.
- **One text for both forms.** In the compiled model `_space`, `_mx_cells` and
  `_mx_itemspaces` are C fields that plain Python code cannot reach. The two loop variables
  are therefore declared as `BaseSpace`, which the exported model ignores.
- **A reference that the script kept.** A value calculated before the `del` is still
  returned. In the nested test model a Cells not yet calculated then raises
  `AttributeError`, where it calculates today, because its formula goes through `_space`
  and `_parent`. In `BasicTerm_SC` it still calculates.
- **Not run:** the compiled form of a model with child Spaces or nested ItemSpaces.

**One byte per flag.** Built in a copy of modelx-cython: a constant for the type of a flag,
the four places that declare a flag, and the two accessors of the flags of locked Spaces.

- `BasicTerm_SC`, compiled: an ItemSpace goes from 49,728 to 37,488 bytes; 59.7 µs per
  point against 61.1 µs; the same values.
- Locked Spaces: Python has no acquire and release pair for one byte, so the accessors use
  `_Py_atomic_load_uint8` and `_Py_atomic_store_uint8`. On free-threaded 3.14, 8 threads over
  300 shared ItemSpaces of a locked Space gave no wrong value in 5 rounds.
- Four lines of the tests of modelx-cython name `bint` and may have to follow.

**No cache for a Cells with a single caller.** What the estimate rests on:

- The analysis: a second classifier beside the one in `usage.py`, on the same visitor and
  resolver. It counts the call sites of each Cells and leaves out a Cells that is called in
  a loop or a comprehension, that calls itself, whose caller has no cache, or that is in a
  locked Space.
- The rewrite: the Cells is put into the form that the exporter writes for a Cells without
  a cache, which the pipeline already handles (`has_formula_def`, in eleven places).
- A key of the spec to keep the cache of a Cells that a script calls directly.

With these sizes the maintainer kept one byte per flag in the plan and took the other two
out (decision 41).

### 10.21 The sample scripts of section 5.14, run

Free-threaded CPython 3.14.10, the compiled prototype of section 10.18, 4 threads, blocks of
64. In the prototype the handle has to be switched on by hand; the rest is as in section
5.14. "Held" counts the ItemSpace objects alive when the run ends, and "left" those alive
after the pool has ended and the garbage collector has run.

As a function of the driving script, 4,000 points. The total is 5857806.1292305505 in every
row:

| Cap | Run | Held | Left |
| --- | --- | ---: | ---: |
| 1 | A one-thread loop | 1 | 1 |
| 1 | `total_pv()` | 4 | 0 |
| 64 | A one-thread loop | 64 | 64 |
| 64 | `total_pv()` | 256 | 0 |
| `None` | A one-thread loop | 4,000 | 4,000 |
| `None` | `total_pv()` | 4,000 | 4,000 |

As a Cells of the model, 2,000 points. The prototype was built for this on a `BasicTerm_SC`
that has the `Summary` Space, exported with `locked_spaces=["Data"]`. The total is
2880846.3990904107 in every row:

| Cap | Cells | Held | Left |
| --- | --- | ---: | ---: |
| 1 | The one-thread loop as a Cells | 1 | 1 |
| 1 | `total_pv()` | 4 | 0 |
| 64 | The one-thread loop as a Cells | 64 | 64 |
| 64 | `total_pv()` | 256 | 0 |
| `None` | The one-thread loop as a Cells | 2,000 | 2,000 |
| `None` | `total_pv()` | 2,000 | 2,000 |

- Under a cap each pool thread holds no more than the cap, and nothing is left once the
  pool has ended. The one-thread loop runs on the main thread, whose set stays.
- Without a cap the ItemSpaces are in the dictionary of the Space and stay there.
- How the time falls with the number of threads is not the subject here. With mx2cy as it
  is, it is held back by the reading of the shared arrays, fumitoh/modelx-cython#69.

### 10.22 The order of creation: a linked list, the dict, or an `OrderedDict`

Asked at the review of D3 (fumitoh/modelx#322), which kept the order of creation as the
linked list of section 10.11: can the dict of the thread keep it? A dict keeps its keys in
the order they were put in. Three forms were compared, each a copy of D3 in which nothing
else differs.

| Form | The oldest is taken by | The newest is put in by |
| --- | --- | --- |
| Linked list | `first`, unlinking it, and `del held[key]` with the key that the ItemSpace stores | linking it last, and `held[key] = item` |
| Dict | `held.pop(next(iter(held)))` | `held[key] = item` |
| `OrderedDict` | `held.popitem(last=False)[1]` | `held[key] = item` |

**The linked list and the dict do the same at every step.** Both were written as plain
Python after the listing of section 6, with the free list, `del`, the discard-everything
action, the ordering check on and off, and ItemSpaces marked as in use. They were run in
step on random requests: 100 runs of 5,000 steps with caps from 1 to 40, on Python 3.13
and on free-threaded Python 3.14.

- At every step the two returned the same object or raised the same error, held the same
  keys in the same order, and had the same free list.
- In the linked form the dict was in the order of the links at every step. Both forms put
  the same keys into the dict and take the same keys out, so the links repeat an order
  that the dict has.
- The steps: 168,221 requests answered, 53,248 `del`, everything discarded 8,163 times,
  and `ItemInUseError` raised 110,933 times, `ItemDiscardedError` 90,388 times and
  `KeyError` 33,662 times.

**On the exported `BasicTerm_SC`**, Python 3.13. Each form ran three times, in turn, each
run in a new process. The best run of each:

| Cap | Form | µs per point | A request for an ItemSpace that is held, ns | A new key at the cap with nothing calculated, ns |
| ---: | --- | ---: | ---: | ---: |
| 1 | Linked list | 790.6 | 178 | 1,082 |
| 1 | Dict | 786.1 | 165 | 1,043 |
| 1 | `OrderedDict` | 788.1 | 172 | 1,106 |
| 10 | Linked list | 791.4 | 176 | 1,085 |
| 10 | Dict | 782.8 | 168 | 1,032 |
| 10 | `OrderedDict` | 800.9 | 191 | 1,080 |
| 1,000 | Linked list | 834.0 | 174 | 1,193 |
| 1,000 | Dict | 825.1 | 173 | 1,463 |
| 1,000 | `OrderedDict` | 851.3 | 188 | 1,114 |

- A point is a new key that is calculated, so each one discards the oldest: 1,500 points
  a round at caps 1 and 10, and 3,000 at cap 1,000.
- The last column is the case that is worst for the dict: 200,000 new keys in a row at the
  cap with nothing calculated, which leaves the discard, the clearing and the new
  arguments.
- The time per point and the request for one that is held do not differ between the forms:
  the three runs of one form differ by up to 8%, the forms by up to 3%.
- At cap 1,000 a new key costs the dict 270 ns more than the linked list. That is 0.03%
  of a point of the exported model.

**The order alone**, where one step is "the oldest goes and a new key comes": in plain
Python, as the exported model runs it, and in three small Cython classes with C types, a
stand-in for the typed request path of E2. ns per step, the best pass:

| Cap | Python: linked list | Python: dict | Python: `OrderedDict` | Typed: linked list | Typed: dict | Typed: `OrderedDict` |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 186 | 121 | 160 | 49 | 61 | 99 |
| 10 | 195 | 125 | 168 | 51 | 64 | 102 |
| 100 | 184 | 180 | 160 | 46 | 126 | 94 |
| 1,000 | 186 | 435 | 165 | 49 | 406 | 98 |
| 10,000 | 191 | 2,251 | 157 | 47 | 2,566 | 117 |
| 100,000 | 189 | 71,468 | 362 | 55 | 84,331 | 108 |

- **The dict grows in proportion to the cap.** Taking a key out leaves its slot in the
  table of the dict until the dict rebuilds the table, and `next(iter(held))` starts at
  the first slot and passes every slot that was left since. With the oldest taken out
  each time, those slots are all at the front.
- **The linked list and the `OrderedDict` do not grow.** An `OrderedDict` keeps a linked
  list of its own beside the dict, at 48 bytes more a key: 85,400 bytes against 36,952
  for 1,000 keys. The list linked through the ItemSpaces takes three fields in each, 24
  bytes.
- In typed code the dict is 12 ns behind the linked list at caps of 1 and 10, 0.4 µs at
  1,000 and 2.5 µs at 10,000. A point of the compiled `BasicTerm_SC` takes 57 µs, so that
  is 0.6% of a point at 1,000 and 4.4% at 10,000. At 100,000 a new key takes 84 µs, more
  than the point.
- No single step stands out. At cap 1,000 in plain Python, timed one by one, 99 steps in
  100 took under 0.9 µs with the dict and about 0.5 µs with the other two.

**What the dict takes away from D3:**

- Three fields of every object of a capped class: `_mx_key`, `_mx_older` and `_mx_newer`.
  The class has three fields from the cap code in place of six: `_mx_gen`, `_mx_cap` and
  `_mx_tls`.
- From `_mx_sys.py`, 24 of 310 lines: `first`, `last`, `link_last()` and `unlink()` of the
  record. The record keeps the dict and stays a class, because D4 adds the free list and
  D5 the fields of the ordering check. The generated module of `BasicTerm_SC`, with one
  capped class, goes from 1,379 lines to 1,372.
- All the tests of D3 pass in the three forms, but for the one of `link_last()` and
  `unlink()`, which has nothing left to test.

**Against the later tasks:**

- **D4.** `del` takes the key out of the dict wherever it is, and with that out of the
  order: `del held[key]`. Discarding everything is `held.clear()`. Decision 46 has since
  made `del` do nothing under a cap, so no key leaves the middle of the order.
- **D6.** `ItemInUseError` has to be raised before anything changes. So the request looks
  at the oldest first, `held[next(iter(held))]`, and takes it out once it is known not to
  be in use, where D3 takes it out in one step with `pop`. The key for the message is the
  one read from the dict, and the handle keeps its own.
- **E2, a request for an ItemSpace that is held.** The dict stays a field typed `dict`,
  and the request is the lookup that E2 plans. An `OrderedDict` cannot be in such a field:
  Cython refuses it with "Expected dict, got collections.OrderedDict". In a field without
  a type, the lookup of a key that is held took 25.9 ns against 13.7 ns. That is 12 ns
  more on every such request, the one that formulas make most where ItemSpaces are
  nested.
- **E2, how the oldest is read.** In the stand-in, `next(iter(held))` took 406 ns a step
  at cap 1,000, and a `for` loop over the dict that stops at once took 1,196 ns. At caps 1
  and 10 the loop was 5 to 9 ns faster. E2 measures the two on the compiled model. It did
  (section 12.7): the loop is 30 to 40 ns faster at caps of 1 and 10 and slower from 100
  on, so `next(iter(held))` stays.

**Decided:** the dict (decision 45).

- At caps up to about 100 it does what the linked list does, at the same speed in both
  forms of the model, with the least code and no field in the ItemSpace.
- **Known limit: a large cap.** The time of a new key grows with the cap, as the tables
  show. The documentation of F1 says so. If caps of many thousands come into use, the
  linked list of section 10.11 takes the same time at any cap, and the two can be
  exchanged: only the request, `del` and the discard-everything action know which one is
  there.

### 10.23 Nested ItemSpaces dropped at every reuse above: decision 53

Run on 2027-01-02, when decision 53 was made, to see whether step 4 of section 5.10 is
still needed and what the decision costs. Logic only, as in section 10.8. The exports are
of today's exporter (modelx `a776a93`), made with its refusal of nested Spaces switched off
at run time. When an export is imported it is patched so that step 3 is done: each
parameterized Space object of a reused tree calls its own `_mx_clear_items()` when it is
cleared. There is no step 4 in it. Python 3.13.18 on Linux unless stated. Nothing of it is
in the repository.

**Is step 4 needed.** Two test models, 40 outer points each. An entry is what one Space of
one point gives: its values, and the copies of the arguments that its object holds. Every
entry was compared with the export without the cap code.

| Model | Entries in a run | Runs | Wrong entries | Without step 3 |
| --- | ---: | ---: | ---: | ---: |
| Three levels: `P[i]` with a child Space; `N[t]` with a child Space and Cells of the Space itself; `D[k]` in `N[t]`, with a child Space; and `S[i]`, whose parameter has the name of the outer one | 480 | 14 | 0 | 351 of 480 |
| Three levels again, with a parameterized Space below a child Space, `C.M[j]`; `D[k]` asked of the Space `N` itself as well as of `N[t]`; `S[i]`; and References from `N` to `P`, to its child Space and to one of its Cells | 680 | 7 | 0 | 546 of 680 |

- The runs of the first model: outer caps of 1 and 3 without nested caps; an outer cap of
  1 with a cap of 2 on `N`, with 1 on `N` and on `D`, with 2 on both, and with 3 and 2;
  an outer cap of 3 with 2 and 1. Each with `__slots__` and without.
- The runs of the second: outer caps of 1 and 3 without nested caps, and five with caps
  on some or all of `M`, `S`, `N` and `D`.
- A nested cap was set by hand on the Space object inside the outer ItemSpace, since
  nothing copies it yet (H2).
- Objects of the class of `N` made over the 40 points of the first model, with an outer
  cap of 1: 121 without a nested cap, which is 3 for each point and the Space object in
  the outer ItemSpace; 81 with a cap of 2 on `N`; 41 with a cap of 1.
- Under 8 threads, each taking every eighth of 120 points: four combinations of caps, no
  wrong entry of 1,440 and no error, on Python 3.13.18 and on free-threaded Python 3.14.6.

**The four combinations of an outer and an inner cap.** The first model, 40 outer points,
each asking for 3 ItemSpaces of `N`. The objects that were made, without the Space
objects. No entry was wrong in any of the six runs.

| Cap of `P` | Cap of `N` | Objects made for `P[i]` | Objects made for `N[t]` |
| --- | --- | ---: | ---: |
| 1 | None | 1 | 120 |
| 1 | 1 | 1 | 40 |
| 1 | 2 | 1 | 80 |
| None | 1 | 40 | 40 |
| None | 2 | 40 | 80 |
| None | None | 40 | 120 |

- Under an outer cap the objects for `N[t]` are made for each outer point: as many as the
  point asks for, or as the cap of `N` allows.
- Without an outer cap nothing above `N` is reused, and the cap of `N` works on its own
  inside each outer ItemSpace.

**An ItemSpace in use.** The first model, with an outer cap of 1 and two Cells of `N` that
ask the Space `P` for the next point: `next_outer()`, and `mixed()`, which returns
`(next_outer(), up())`, where `up()` reads a Cells of the outer ItemSpace. The first two
calls enter at the nested ItemSpace, so the outer ItemSpace is not marked as in use. The
third enters at the outer ItemSpace, on a model made for it.

| `N` | The call | Result |
| --- | --- | --- |
| Has a cap, so `N[0]` is a handle and marks `N[0]` as in use | `P[1].N[0].next_outer()` | `ItemInUseError` from `_mx_clear_items()`, in the middle of the reuse of the outer object. After it the Space `P` holds no ItemSpace, the outer object is cleared and has the arguments of `P[2]`, and the handle of `P[1]` is stale |
| Has no cap, so nothing is marked | `P[1].N[0].mixed()` | `(20, 20)` for `(20, 10)`, with no error. The object of `N[0]` is no longer held by its Space |
| Has a cap, or has none | `P[1].through()`, a Cells of `P` that calls `N[0].next_outer()` | `ItemInUseError` from the request for `P[2]`, before anything changes: `P` still holds `P[1]`, and nothing is cleared or dropped |

So step 3 must not check, and the mark of a nested ItemSpace has to reach the ItemSpaces
above it (section 5.10). A call that enters at the outer ItemSpace is refused as a whole
today.

**A reference that a script keeps** to the object of `P[1].N[0]`, without a nested cap,
after `P[2]` was asked for under an outer cap of 1:

| Read from the kept object | Got | Of `P[1].N[0]` |
| --- | --- | --- |
| A Cells that was calculated before | 100 | 100 |
| A Cells calculated afterwards, which reads a Cells of the outer ItemSpace | 20 | 10 |
| A Cells calculated afterwards, through the References | `(20, 2.5, 20, 2)` | `(10, 1.5, 10, 1)` |

The object is no longer the Space's. The Space object `N` itself, kept the same way, has
the arguments of `P[2]`: it is reused with its ItemSpace.

**lifelib `TradLife_A_EX1`**, `risk_margin(0)`, with an outer cap of 1:

| Run | Values against the export without the cap code | Objects of the class of `InnerProj` made |
| --- | --- | ---: |
| 12 points, no nested cap | The same | 1,921 |
| 12 points, a nested cap of 10 | The same | 121 |
| 12 points, a nested cap of 8 | `ItemDiscardedError` at the first point: `InnerProj[0, 0, 0]`, after `[0, 6, 0]` | |
| 12 points, no nested cap, without step 3 | 11 of 12 differ | 161 |
| 240 points, no nested cap | The same | |
| 240 points, a nested cap of 10 | The same | |

Each of the first 100 model points asks for 160 nested ItemSpaces. From point 100 on a
point asks for more, up to 1,030 at point 101, and for fewer towards the end: 990, 890,
790, 690, 590, 110 and 110 at every 20th point.

**What waits for the garbage collector.** The same model and outer cap, each run in a new
process. "Objects" is the largest number of objects of the class of `InnerProj` that were
alive after a point, those that wait for the collector included: 162 are the 160 of a
point and two Space objects. "Memory" is the largest growth of the process after its
first point.

| Run | 60 points: objects | Memory | 240 points: objects | Memory |
| --- | ---: | ---: | ---: | ---: |
| Nothing is done about the garbage | 3,122 | +149 MB | 9,226 | +1,772 MB |
| `gc.collect()` every 10 points | 670 | +28 MB | 8,577 | +1,735 MB |
| `gc.collect()` after each point | 162 | +7 MB | 1,032 | +382 MB |
| A nested cap of 10 | 34 | +1.0 MB | 171 | +7.6 MB |
| Step 3 frees what it drops at once, by the method of section 10.20 | 162 | +0.8 MB | 1,032 | +197 MB |
| The export without the cap code, each point deleted after use | 6,924 | +275 MB | 9,211 | +1,673 MB |

- With nothing done, the collector made one full collection in the 60 points and 9 in the
  240. Over the 60 points the objects that were alive grew steadily: 162 after the first
  point, 1,096 after the 21st and 2,931 after the 56th.
- The last row is a run as lifelib's scripts make it today. It leaves more than the run
  under the cap. The likely reason: step 3 takes the nested ItemSpaces out of the
  dictionary of their Space, so the collector can free the young ones early, where a
  deleted point holds all of its nested ItemSpaces until a full collection.
- With a nested cap of 10, the 171 are the 12 that are held and those of the last points
  that wait.
- A `gc.collect()` took 62 to 98 ms, as the median of a run, and a point 36 to 85 ms. The
  machine was not quiet, so neither is a measurement of speed.
- Freeing at once was run to see what it would give, and is not in the plan (sections 8.1
  and 12.11). Its values were the same as those of the export without the cap code over
  24 points.

**What today's exporter lacks for nested Spaces**, beside step 3, seen with the refusal
off:

- A locked Space that has parameters, below a capped Space, gets no method that clears
  it, and neither does a Space below it. The request that reuses the outer object raises
  `AttributeError`. A locked child Space without parameters has the method since G1.
- The class of handles of the outer Space gets a property for a parameterized child
  Space. It gives an object of the class of handles of that Space's own ItemSpaces, made
  for the Space object, which cannot be asked for an ItemSpace: `TypeError: '_h_N' object
  is not subscriptable`.

## 11. Open questions and what was not tested

Open: the points that decision 53 leaves for phase H, which section 12.10 lists for the
maintainer. Every other question raised in the session is decided (section 4).

Not tested:

- The compiled form of the reuse of a tree; the handle for child Spaces and nested ItemSpaces;
  marking enclosing ItemSpaces as in use; more than two levels of nesting. The handle for
  child Spaces is built and tested since, in G2 in the exported model and in G3 in the
  compiled one, where the reuse of a tree is compiled too. Three levels of nesting were run
  since on the prototype of decision 53, as logic only (section 10.23).
- The capped `__call__` and the handle in the pure-Python export (only the compiled form was
  built for a single Space, and only the logic for trees). Built and tested since for a
  single Space, in D3 to D6, and compiled as the exporter writes them, in E1.
- A formula that raises in the middle of a point. The ItemSpace is left partly filled and the
  next rebind clears it, by reasoning only. Tested since: in D3, and in D6 for the mark of
  an ItemSpace in use.
- More than 4 threads, but for the tests of D3 to D6, which run 8 on the exported model,
  and that of E1, which runs 8 on the compiled one; nested Spaces under threads. The
  prototype of decision 53 ran nested Spaces under 8 threads, as logic only (section
  10.23).
- The ordering check with several parameters in compiled form (only the logic was run, in pure
  Python). Tested since: in E1, for a Space with two parameters, in the code as the exporter
  writes it.
- Breaking the self-references in `del` for a Space with child Spaces.
- `del` on a capped Space for an ItemSpace with child Spaces or nested ItemSpaces was an
  open point under decision 18. Under decision 46 `del` does nothing there, so it is not
  one.
- A change of cap (decision 19) for a Space with child Spaces or nested ItemSpaces, and in
  the pure-Python export. It is not built for now (decision 33).
- The cap of a nested Space copied when the outer ItemSpace is created (decision 32) in
  generated code. Only the logic was run, in pure Python.
- Step 3 as decision 53 has it, in generated code and in the compiled model. Only the
  logic was run, on an export that was patched when it was imported (section 10.23).
- What making and dropping the nested ItemSpaces of each point takes in the compiled
  model, and what waits for the garbage collector there (H4).
- What waits for the garbage collector on another platform. The figures of section 10.23
  are of Python 3.13 on Linux.

## 12. Implementation plan by pull request

A draft for the maintainer's review. Each pull request (PR) is one task, in one repository,
small enough to be reviewed on its own. modelx is `fumitoh/modelx`; modelx-cython is
`fumitoh/modelx-cython`. The PRs of a phase can go into an intermediate branch, which
reaches `main` as one PR (decision 44, section 12.1).

### 12.1 Rules for every PR

- **Tests.** Every PR leaves the tests of its repository passing. One test of modelx fails
  for a reason outside this work: `test_assets` in `modelx/tests/export/test_lifelib.py`,
  where QuantLib is not installed. A second,
  `test_compare_statements_agains_asttokens_using_lifelib`, failed on `main` at `fec516d`,
  where this note was written, and has been fixed on `main` since (`fe1637c`).
- **The default export does not change**, byte for byte, in any PR that is not marked
  *golden*. `test_default_output_matches_golden` in
  `modelx/tests/export/test_locked_spaces.py` checks it. A *golden* PR regenerates
  `modelx/tests/export/samples/golden_exports.json` with `regenerate_golden()`.
- **The output with the option on is held in the same way** since F1, by
  `test_option_output_matches_golden` in `modelx/tests/export/test_item_cap.py` and
  `samples/golden_exports_item_cap.json`. A PR that changes the generated cap code
  regenerates that file with `regenerate_golden()` of that module.
- **The order between the two repositories.** The CI of modelx-cython installs modelx from
  `main` on GitHub. So where modelx changes a text that modelx-cython reads, the
  modelx-cython PR that accepts both the old and the new text merges first. A modelx-cython
  test that needs a new option of the exporter looks for it in the signature and is skipped
  without it, as `export_has_locked_spaces()` does in `test_annuallife.py`. The one
  exception is the `_self` rename (decision 42): B2 merges in modelx first and B1 follows
  in modelx-cython at once, and the CI of modelx-cython `main` fails in between.
- **The switch was internal until F1.** `Exporter(model, path, use_item_cap=True)` reaches
  the cap code from D2 on. `Model.export` and `export_model` got the parameter in F1
  (fumitoh/modelx#336).
- **A locked Space is generated as today** (decision 39), with the switch on or off, and so
  is every Space below it.
- **Trees are refused until their phase.** With the switch on, a model whose parameterized
  Space has a child Space raised `NotImplementedError` at export until G1
  (fumitoh/modelx#345), and one with a nested parameterized Space does until H1.
- **Names.** The decided names are in decisions 13, 24, 25, 30 and 37. The names of
  internal fields, of the per-thread record and of the handle class are placeholders in
  section 6. Each is fixed in the PR that adds it, under the convention in force then
  (fumitoh/modelx#308). Those of the exported model are fixed by D2 to D6, whose records
  list them.
- **Tests come from the session.** The prototypes and their test scripts are not in the
  repository. Each PR writes its tests anew, after the tables of section 10 that it names.
- **Intermediate branches** (decision 44). The PRs of a phase can go into a branch named
  `feature/...`, which then goes into `main` as one PR. Each task keeps its own PR against
  that branch, under the rules above. Phase D is the first, with `feature/item-cap-d`.
  Phase E is the second, with `feature/item-cap-e` in modelx-cython. Phase G is the third,
  with `feature/item-cap-g` in modelx.
  - The CI of both repositories ran only for PRs into `main`. It now runs for PRs into
    `feature/**` as well. The trigger is permanent, so nothing is reverted at the end.
    - In modelx it came with fumitoh/modelx#317, and ran for the first PR into
      `feature/item-cap-d`, fumitoh/modelx#318.
    - In modelx-cython it came with fumitoh/modelx-cython#76, the first PR into
      `feature/item-cap-e`. GitHub reads the trigger from the PR itself, so the CI ran
      for that PR already.
  - A group stays within one repository and one phase. The CI of modelx-cython installs
    modelx from `main`, so E1 to E3 can be tested only once D1 to D6 are on `main`. They
    are, since fumitoh/modelx#330.
  - When `main` moves, it is merged into the branch. The branch is not rebased, so the
    commits of the PRs that were merged into it stay as they were reviewed.
  - The switch was internal until F1, as above, so a phase that reached `main` this way
    was no more public than one that reached it PR by PR. Since F1 the option is public,
    and the branch keeps `main` from the state between two tasks: with G1 alone, a child
    Space that is read from a handle is not checked.
  - How the last PR is merged, as one commit or with a commit for each task, is chosen
    when it is opened. Phase D went in with a merge commit, which keeps the commits of
    its tasks as they are on the branch, and so did phase E and the branch of phase G.
  - Phase E was decided when E1 started: each of its tasks goes into the branch first.
    Phase G was decided when the pull request of G1 was opened: G1 and G2 go into
    `feature/item-cap-g`, which started from `main` at `c52b07d`. G3 is alone in
    modelx-cython, whose CI installs modelx from `main`, so it can be tested only once
    that branch is on `main`. It is, since fumitoh/modelx#351, and G3 went into `main`
    of modelx-cython directly (fumitoh/modelx-cython#86). Still proposed, to be
    decided when it starts: H1 to H3. A task that stands alone, such as A3 or F1, goes
    to `main` directly.

### 12.2 Overview

| PR | Repository | What | After | Decisions, issues |
| --- | --- | --- | --- | --- |
| A1 | modelx | A parameter that starts with an underscore is refused | | 15, fumitoh/modelx#302 |
| A2 | modelx | A Reference of the model that starts with an underscore is refused | | 26, fumitoh/modelx#303 |
| A3 | modelx | A formula that binds `_self` is refused. Low priority | B2 | 17, fumitoh/modelx#300 |
| B2 | modelx | `_self` in the generated methods. *Golden* | A1 | 16, fumitoh/modelx#299 |
| B1 | modelx-cython | `MX_SELF` becomes `"_self"`, in one line | B2 | 16, 42 |
| B3 | modelx | `_mx_val` in the cache methods. *Golden* | A1, B2 | 37, fumitoh/modelx#298 |
| B4 | modelx-cython | `_mx_val` in the compiled cache methods | | 37, fumitoh/modelx#298 |
| C1 | modelx-cython | One byte per flag | | 41, section 8.2 |
| D1 | modelx | What every exported model has: the two errors and the members of the base class | | 22, 23, 24, 25, 30 |
| D2 | modelx | The internal switch, and clearing | D1 | 13 |
| D3 | modelx | The capped `__call__`: reuse, per thread, and the method that sets the cap | D2 | 2, 3, 5, 7, 10, 24, 31, 33, 38, 39, 45 |
| D4 | modelx | The discard-everything action under a cap, and `del`, which does nothing there | D3 | 11, 21, 22, 46, 47 |
| D5 | modelx | The ordering check and its setting | D4 | 4, 8, 25, 34, 48, 49 |
| D6 | modelx | The handle, and the ItemSpace in use | D5 | 9, 21, 29, 30 |
| E1 | modelx-cython | Compile an export that has the cap code | D6 | 14 |
| E2 | modelx-cython | Typed request path | E1 | |
| E3 | modelx-cython | Typed handle | E1 | 9 |
| E4 | modelx-cython | A CI job on free-threaded Python. Covered since E1, with no PR of its own | E1 | 3 |
| F1 | modelx | The option becomes public, with its documentation | E3 | 13, 14, 27, 28, 31, 34, 35, 40, 50 |
| F2 | modelx-cython | Documentation and release | F1 | 50 |
| F3 | modelx | The notes of the repository | F1 | |
| G1 | modelx | Reuse of an ItemSpace with child Spaces | D6 | 12 |
| G2 | modelx | The handle over child Spaces | G1 | 9, 12, 52, fumitoh/modelx#347 |
| G3 | modelx-cython | Child Spaces in the compiled model | G2, E3 | 9, 12, 52, cython/cython#8330 |
| H1 | modelx | Nested ItemSpaces under an outer ItemSpace that is reused | G1 | 6, 12, 36, 53 |
| H2 | modelx | The cap of a nested Space | H1 | 32, 53 |
| H3 | modelx | The handle over nested ItemSpaces | H2, G2 | 6, 9, 53 |
| H4 | modelx-cython | Nested ItemSpaces in the compiled model | H3, G3 | 6, 53 |

B1 keeps its id although it now merges after B2 (decision 42).

Done so far, in the order they were merged: A1 (fumitoh/modelx#310), A2
(fumitoh/modelx#311), B2 (fumitoh/modelx#313), B1 (fumitoh/modelx-cython#72), B3
(fumitoh/modelx#314), B4 (fumitoh/modelx-cython#74), C1 (fumitoh/modelx-cython#75) and
phase D (fumitoh/modelx#330), phase E (fumitoh/modelx-cython#82), F1
(fumitoh/modelx#336), F2 (fumitoh/modelx-cython#83, and fumitoh/modelx-cython#84 for
the figures of its page), which leaves its part of the release open, F3
(fumitoh/modelx#343), G1 and G2 of phase G (fumitoh/modelx#351), and G3
(fumitoh/modelx-cython#86). Phases B, C, D, E and G are complete, and phase F is but for
the two releases. A3 and phase H remain.

Phase D went into `main` as one pull request, from the branch `feature/item-cap-d`
(decision 44). Its tasks had been merged into the branch one by one: D1
(fumitoh/modelx#318), D2 (fumitoh/modelx#320), D3 (fumitoh/modelx#322), D4
(fumitoh/modelx#326), D5 (fumitoh/modelx#327) and D6 (fumitoh/modelx#328).
fumitoh/modelx#324, which numbered the notes of `devnotes/`, had been merged into the
branch as well, and came with it.

Phase E went the same way in modelx-cython, from the branch `feature/item-cap-e`. Its
tasks had been merged into the branch one by one: the CI trigger
(fumitoh/modelx-cython#76), E1 (fumitoh/modelx-cython#77), E2 (fumitoh/modelx-cython#79)
and E3 (fumitoh/modelx-cython#80). E4 turned out to be covered already.

G1 and G2 of phase G went the same way in modelx, from the branch `feature/item-cap-g`.
They had been merged into the branch one by one: G1 (fumitoh/modelx#345) and G2
(fumitoh/modelx#348). G3 is in modelx-cython, and was not part of the branch: it went
into `main` there directly, as fumitoh/modelx-cython#86.

Phases A, B and C do not depend on the cap and can go at any time, in their own order.
Phase D is the cap in the exported model, phase E the same in the compiled model, phase F
the release of the option, phases G and H the trees. Decisions 1 and 14 need no code: the
cap is a setting of the run, and nothing is added to live modelx models.

### 12.3 Phase A: rules on names, in modelx itself

Each has an issue of its own and touches neither the exporter's output nor modelx-cython.

**A1 (modelx): A parameter that starts with an underscore is refused** (decision 15,
fumitoh/modelx#302)
- `is_valid_name` is applied to every parameter of a formula of a Space or of a Cells, of
  every kind. `ValueError`, naming the parameter. An error at once, with no release that
  only warns.
- Files:
  - `modelx/core/space.py`: `ItemSpaceParent.set_formula`. The new formula is made and
    checked before the old one is deleted, so that a refusal leaves the Space as it was.
  - `modelx/core/cells.py`: `CellsImpl.__init__`, `CellsImpl.on_set_property` and
    `CellsImpl.reload`.
  - The three exporter tests that set such a parameter on purpose, and the exporter code
    that only they reach: `test_parameter_named_after_the_lock_is_rejected`,
    `test_parameter_clashing_with_inherited_member_is_rejected` and
    `test_private_parameter_name_is_mangled`.
  - The reference page of formulas and parameters, the release notes (a backward
    incompatible change), and decision 9 of `devnotes/006-ToolAPIDesign.md`, which is brought in
    line.
- Tests: each of the four places; positional, keyword-only, `*args` and `**kwargs`
  parameters; a Space keeps its formula when the new one is refused; `read_model` of a
  saved model with such a parameter raises and leaves no model behind.
- It merges before the name checks of the Tool API plan. What is exposed while it is not
  in: with B2 alone, a parameter named `_self`, which exports correctly today, gives a
  `SyntaxError` when the exported package is imported; and a parameter can meet any name
  that the exporter generates, as it can today (section 10.10). No model of lifelib 0.17.5
  or of modelx's tests has such a parameter.

**A2 (modelx): A Reference of the model that starts with an underscore is refused**
(decision 26, fumitoh/modelx#303)
- Files: `ModelImpl.set_attr` in `modelx/core/model.py`;
  `modelx/tests/core/base/test_extattrs.py`, where 16 tests set such a name on purpose; the
  release notes; `devnotes/006-ToolAPIDesign.md`.
- Tests: `m._rate = 0.05` raises `ValueError: Invalid name '_rate'`; the `__builtins__`
  that modelx keeps is still in place; every saved model still reads.

**A3 (modelx): A formula that binds `_self` is refused** (decision 17,
fumitoh/modelx#300)
- Beside the check of A1: a local variable or a nested function's parameter named `_self`.
- Low priority. It protects nothing in the exported model before B2 is in.

### 12.4 Phase B: the text of every generated method

**B2 (modelx): `_self` in the generated methods** (decision 16,
fumitoh/modelx#299). *Golden*
- Files: the templates of `SpaceTranslator` in `modelx/export/exporter.py`; the strings
  that build `self.<name>`; two places of `modelx/export/transformer.py`, which also leaves
  a `_self` written in a formula as it is. `_mx_sys.py` keeps `self`: it is not generated.
- The class of the model changes too, although no formula is compiled into it (decision
  43). modelx-cython reads `_mx_assign_refs` of that class as well, and with the one-line
  change of B1 it stops on a package whose model class keeps `self` (section 10.10).
- Tests: a parameter named `self`; a local variable and a nested function's parameter named
  `self`; a formula that reads `_self`; each with `use_slots` on and off and with
  `locked_spaces`.
- The CI of modelx-cython `main` fails from the merge of this PR until B1 is in (decision
  42), so B1 is ready before this one merges.

**B1 (modelx-cython): `MX_SELF` becomes `"_self"`** (decisions 16 and 42). Done:
fumitoh/modelx-cython#72.
- One line in `modelx_cython/consts.py`. The 17 places that use the constant, in
  `parser.py`, `tracer.py`, `usage.py` and `transformer.py`, needed no change.
- The `.pxd` class template in `transformer.py` wrote `self` for `_mx_copy_refs` without
  the constant, and takes the constant now.
- It merged after B2, not before. Its CI installs modelx from `main`, so it could pass
  only once B2 was there.
- Tests: about 180 lines of exported-style text and of assertions on generated text
  changed to `_self`, not the 45 counted beforehand (section 10.10). Some were checks
  that would have gone on passing without testing anything: assertions that a generated
  line is absent, the decoys of the code filter, and chains expected not to resolve. A
  new test translates a model whose formulas use `self` and `_self`.
- Not foreseen: the repository keeps two example exports, `examples/BasicTerm_S_nomx`
  and `examples/BasicTerm_SC_nomx`, made by a modelx that wrote `self`. mx2cy stopped on
  them, so they were exported again. The docstrings and the documentation that quote
  generated code were brought in line too.
- Not foreseen: the CI could not set up Python 3.9 on `ubuntu-latest`, which is Ubuntu
  26.04. The matrix now runs 3.10 to 3.14 (fumitoh/modelx-cython#73), as modelx's does.
- From this PR on, modelx-cython compiles only exports that have `_self`; on an export of
  modelx 0.33 mx2cy stops with `KeyError: '_self'`. `pyproject.toml` names `modelx`
  without a version. The minimum version did not go into this PR: modelx `main` still
  carries 0.33.0 as its version, and the CI installs it from there. It is set when the
  modelx release that has B2 exists (F2 at the latest).

**B3 (modelx): `_mx_val` in the cache methods** (decision 37, fumitoh/modelx#298).
*Golden*
- Files: the four templates `cache_method_noparam`, `cache_method`,
  `cache_method_noparam_locked` and `cache_method_locked`.
- Tests: the reproduction of the issue. `lambda val: 2 * val` asked for 1, 2, 4 gives 2,
  4, 8; the Cells with two parameters and the recursive one of the issue; with `use_slots`
  on and off and with `locked_spaces`.
- After B2 only because both regenerate the same golden file.
- It does not break modelx-cython, as B2 did: the test suite of modelx-cython `main`, with
  B1 in, passes against it (253 passed, 16 December). The compiled model kept the
  fault until B4: compiled from the new export, `twice(1)` and then `twice(2)` of the
  issue's example still gave 2 and 2.

**B4 (modelx-cython): `_mx_val` in the compiled cache methods** (decision 37,
fumitoh/modelx#298). Done: fumitoh/modelx-cython#74.
- Files: the two templates of the cache methods in `modelx_cython/transformer.py`: the
  method of a Cells cached in an array, and its form for a locked Space. The name is a
  new constant, `MX_VAL` in `modelx_cython/consts.py`, as the instance name is `MX_SELF`.
  modelx-cython builds these methods itself, so B3 did not reach them: with only the
  exported model fixed, the compiled one still gave 2, 2, 8 (section 7).
- A Cells cached in a dict is not built from these templates. It keeps the body that
  modelx exports, so it has the name from B3.
- In the compiled model the fault was more than a wrong value. The method checked the
  range of the array with the argument and then wrote at the result, which can lie
  outside the array.
- Tests: the reproduction, compiled, gives 2, 4, 8. A test compiles a model made in the
  test, with the three Cells of the issue and one that takes a string, in a plain Space
  and in a locked one. Another checks the text of both templates and of the body kept
  for a Cells cached in a dict. Both fail on the templates as they were.
- Independent of B3. mx2cy compiled the export of B3 as it was.

If the organizing of the prefixes (fumitoh/modelx#308) is taken up, it belongs here,
before phase D: it renames what phase D adds, and it regenerates the same golden file.

### 12.5 Phase C: one byte per flag

Decision 41. Of the three companion changes of section 8, this one is in the plan. It is
independent of the cap.

**C1 (modelx-cython): One byte per flag** (decision 41, section 8.2). Done:
fumitoh/modelx-cython#75.
- The `_has_` flags are `unsigned char` in place of C `int`: 49,728 to 37,488 bytes for an
  ItemSpace of `BasicTerm_SC` by `sys.getsizeof`, as on the prototype of section 10.20,
  with the same values. The release note of modelx-cython gives the size of the class,
  which is 16 bytes less in each.
- 12 lines in `typedefs.py`, `transformer.py` and `_mx_sys.pxd`, where the prototype had
  11: two constants for the type, `CY_FLAG_T` and `CY_FLAG_T_P`, the four places that
  declare a flag, the two accessors, and a cast in the store of a build with the GIL.
- The whole saving is in the arrays, three bytes for each entry. The flag of a Cells
  without parameters is one byte too, but the alignment of the next field takes the three
  bytes back.
- The flags of locked Spaces are read and written through `_mx_load_flag` and
  `_mx_store_flag`, which are `_Py_atomic_load_uint8` and `_Py_atomic_store_uint8` on a
  free-threaded build. These are sequentially consistent, where the accessors of an `int`
  were an acquire load and a release store.
- Speed, which the prototype had measured for the plain model only. No difference shows:
  66.5 µs per point before and 66.4 after on CPython 3.13, and 287.6 before and 282.6
  after with `Projection` locked on free-threaded 3.14. Eight threads over 300 shared
  ItemSpaces of the locked Space gave no wrong value in 15 rounds, and the fastest round
  of each run took 0.35 to 0.38 s, before and after.
- Tests: one of the generated declarations, and one that compiles two Spaces which differ
  only in the length of an array, 1,000 entries against 2,000, plain and locked. Their
  classes differ in size by nine bytes an entry.
- Not foreseen: the compiled test also guards the accessors. With one-byte flags behind
  accessors that still load a C `int`, a locked Space on a free-threaded build returns a
  value that was never filled, because the load reads the flags of the next three entries
  as well. The test fails there, and the existing test under eight threads does not.
- The four lines of the tests that name `bint` are about boolean values and stayed as they
  are.

### 12.6 Phase D: the cap for a single Space, in the exported model

All in modelx, and all on `main`. The PRs of this phase went into `feature/item-cap-d`,
which then went into `main` as one PR, fumitoh/modelx#330 (decision 44). The tests are in
a new `modelx/tests/export/test_item_cap.py` and run with `use_slots` on and off (decision
27). The thread tests also run in the free-threaded job of the CI, which runs
`modelx/tests/export`.

**D1 (modelx): What every exported model has** (decisions 22, 23, 24, 25, 30). Done:
fumitoh/modelx#318, into `feature/item-cap-d`.
- In the hand-written `modelx/export/_mx_sys.py`, 55 lines:
  - the two errors, `ItemDiscardedError(LookupError)` and `ItemInUseError(RuntimeError)`;
  - on `BaseSpace`: `_mx_item_cap`, which is `None`; `_mx_set_item_cap(cap)`, which raises
    `RuntimeError` saying that the model was exported without the cap code, that the
    Space has no parameters, or that it is locked; `_mx_item_order`, which is `False`; `_mx_set_item_order(order)`,
    which raises the same; `_mx_clear_items()`, which empties the dictionary of a
    parameterized Space and does nothing on a Space without parameters.
- No generated text changes. Every new member starts with an underscore, and no slot
  that is not generated can (decision 15), so no slot shadows one. A1 removed the
  exporter's `INHERITED_ATTRS`, which only a parameter could reach.
- Tests, on a default export: the five members; `_mx_clear_items()` deletes every
  ItemSpace, asking again creates and calculates again, and an object that the script kept
  keeps its values; the errors are found in `<package>._mx_sys` and survive pickling.
  `test_mx_sys_is_copied_verbatim` passes as it is. They are the first 86 tests of
  `modelx/tests/export/test_item_cap.py`, on exports with and without `__slots__` and
  with locked Spaces, and on twelve kinds of Space object.
- Documentation: `_mx_clear_items()` is in the `export_model` docstring and the release
  notes. It is useful without the cap: an exported model has no other way to delete every
  ItemSpace of a Space (section 10.13). The other four members and the two errors are not
  documented: they do nothing yet, and F1 documents them with the option.
- What the docstring states about `_mx_clear_items()`, agreed at the review:
  - It is not safe while another thread asks for ItemSpaces of the same Space, as
    `del Space[args]` is not: the default `__call__` tests the dictionary and then reads
    it (section 10.13).
  - The memory of the deleted ItemSpaces is returned at the garbage collector's next run.
    With the collector off, 20 of 20 were alive right after the call, and none after a
    collection.
  - The values that other Cells calculated from the deleted ItemSpaces are kept, unlike
    `clear_items()` of modelx.
- modelx-cython needed no change. In the session, mx2cy at `d22426f` compiled an export
  with the two methods and one with the two errors (sections 10.13 and 10.16), and the
  two properties in the prototype only. Its `main` at `14863cf` compiles an export of this
  PR as it is, plain and with locked Spaces, the two properties of the base class
  included, and its tests pass against it (259 passed).

**D2 (modelx): The internal switch, and clearing** (decision 13). Done:
fumitoh/modelx#320, into `feature/item-cap-d`.
- `Exporter.__init__(..., use_item_cap=False)`, passed on to `SpaceTranslator`. Not in
  `Model.export` or `export_model` yet. In `exporter.py`, 80 lines added and 3 changed.
- With the switch on, each parameterized Space class that is not locked gets
  `_mx_clear()`, generated from the cache variables that the exporter already lists for
  `__init__` and `__slots__`, and the generation number that it raises.
  - The names are the placeholders of section 6, kept: `_mx_gen` and `_mx_clear`. The
    exporter holds them as `GEN_ATTR` and `CLEAR_METHOD`.
  - `_mx_clear()` is written from the statements that `__init__` assigns the caches with,
    so the two cannot drift apart: a new empty dict for a Cells with parameters, `None`
    and `False` for one without, and nothing for a Cells without a cache.
  - The generation is 0 when an object is made and is never set back, so a handle of an
    earlier generation can never match again.
  - Nothing calls `_mx_clear()` before D3.
- The two refusals of section 12.1 for trees. `Exporter.__init__` raises them, before
  anything is written, as it does for `locked_spaces`. For a Space that has both a child
  Space and a nested parameterized Space below it, the message is the one about nested
  ItemSpaces, which is lifted last.
- Tests: after `_mx_clear()` every Cells calculates again and gives the same value, for a
  Cells without parameters, with parameters, and without a cache; the switch off generates
  nothing. 43 tests in `test_item_cap.py`. Broken in five ways in a copy, the change was
  caught each time.
- What the switch does to the exported source, over 25 sample models: 12 of the tests of
  modelx and 13 of lifelib 0.17.5.
  - Off: no `.py` file of any of them changes.
  - On: 19 are exported and 6 are refused for a Space below a parameterized Space. Of the
    19, `_mx_classes.py` changes in the 8 that have a parameterized Space, by 7 to 139
    lines (65 for `BasicTerm_SC`), and no other file changes.
- Found for D3: an ItemSpace made from an ItemSpace, such as `P[1][5]`, is kept in the
  dictionary of that object, which `_mx_clear()` leaves alone. In modelx and in the export
  alike its values are those of `P[5]` and do not depend on the outer argument, so they
  stay right when the object is reused. Whether reuse empties that dictionary is settled
  in D3.
- Seen for E1: mx2cy at `14863cf` stops on an export made with the switch on, at
  `_self._v_val = None` in `_mx_clear()`, with "Cannot assign None to long long". That is
  the reason E1 gives for writing `_mx_clear` anew from the compiled cache layout.

**D3 (modelx): The capped `__call__`** (decisions 2, 3, 5, 7, 10, 24, 31, 33, 38, 39, 45).
Done: fumitoh/modelx#322, into `feature/item-cap-d`.
- In `_mx_sys.py`, 32 lines: `ThreadItems`, the record of one thread for one Space, which
  holds the dict `held`; and `thread_items(store)`, which gives the calling thread its own
  record in the per-thread store of a Space.
  - One deviation from the plan, which had the second as `BaseSpace._mx_state()`. A method
    of `BaseSpace` that reads the new field `_mx_tls` would stop modelx-cython from
    compiling `_mx_sys.py`, for every export, until its `_mx_sys.pxd` declares the field.
    The function takes the store and reads no field of a Space.
- Generated for each parameterized Space class that is not locked, 99 lines added to
  `exporter.py` and 6 changed:
  - the fields `_mx_cap`, which is 0 for no cap, and `_mx_tls`, the per-thread store;
  - `_mx_new_item()`, today's creation code as a method;
  - `__call__` as in section 6, without the ordering check, the free list and the handle.
    It returns the ItemSpace itself;
  - `_mx_item_cap` and `_mx_set_item_cap(cap)`. The cap is `None` or a positive `int`.
    Anything else, `True` and `False` included, raises `ValueError` and changes nothing.
    The method stores the value, and makes the per-thread store the first time a cap is
    set, so that it exists before any thread uses the Space.
- The order of creation is the order of the dict of the thread and takes no field
  (decision 45). The plan had fields for it, after the linked list of the prototypes; the
  review of the PR compared the two (section 10.22).
- Names fixed here: `ThreadItems`, `thread_items` and its `held`, where section 6 has
  `_TState`, `_mx_state` and `cache`; `_mx_cap`, `_mx_tls` and `_mx_new_item`, which are
  the placeholders of section 6; and `_mx_items`, the local variable of the generated
  methods that holds the record of the thread, where the sketches have `st`.
- Settled here, the point that D2 left: when an object is reused, the ItemSpaces that were
  made from the object itself, such as `P[1][5]`, are dropped. A reused object is then as
  a new one.
- A locked Space (decision 39): with the switch on, a locked Space and every Space below
  it are generated as today, without the cap code. Its `_mx_set_item_cap()` is the one of
  the base class, which raises.
- Not there before D4 to D6, under a cap: a reference that a script keeps to an ItemSpace
  that was reused reads the values of another key, with no error; nothing stops a formula
  from asking for more keys than the cap holds; an ItemSpace that was discarded can be
  asked for again; and `del` and `_mx_clear_items()` do not reach the ItemSpaces of a
  thread.
- Tests, 94 in `test_item_cap.py` and one for lifelib:
  - cap `None`: the same objects and values as today, with the dictionary read once;
  - caps 1, 3 and one larger than the number of keys: every value equals the uncapped
    one, no thread has more than the cap, the oldest created goes, and an ItemSpace that is
    held is returned as it is, each step against a plain specification;
  - 2,000 random requests for caps 1, 2, 3, 5 and 8, and a run of 4,000 new keys at caps
    1, 7 and 64;
  - a formula that raises in the middle of a point, then the next point is right. The
    session had reasoned this and not run it;
  - `_mx_set_item_cap`: `ValueError` for 0, -1, `True`, `False`, 1.5, 2.0, `"1"` and a
    list;
  - 1, 4 and 8 threads: each thread has its own set, no object is shared, and the total is
    the same to the last bit. Two threads that ask for one key get two objects;
  - lifelib `BasicTerm_SC` under caps 1 and 10: 40 model points give the values of the
    default export, in 1 and in 10 objects;
  - a locked parameterized Space exported with the switch: its ItemSpaces are created
    without a cap and shared by the threads, with today's values; `_mx_item_cap` is `None`
    and the method raises; an unlocked Space of the same model takes a cap.
  - Broken in ten ways in a copy, the change was caught each time.
- Measured on the exported `BasicTerm_SC`, 2,000 model points, Python 3.13:

  | | µs per point | Memory held |
  | --- | ---: | ---: |
  | Today, each point deleted after use | 858 | |
  | Today, no point deleted | | 373 MB |
  | The switch on and no cap, each point deleted | 857 | 373 MB with none deleted |
  | Cap 1 | 794 | 0.3 MB |
  | Cap 10 | 801 | 2.0 MB |
  | Cap 1,000 | 826 | |

  A request for an ItemSpace that exists takes 92 ns today, 112 ns with the switch on and
  no cap, and about 180 ns under a cap.
- The exported source: with the switch off, only `_mx_sys.py` changes, by the 32 lines.
  With it on, the generated module of `BasicTerm_SC` has 1,372 lines, against 1,268 with
  it off.
- modelx-cython needed no change: its `main` at `14863cf` compiles a default export that
  holds the new `_mx_sys.py`, and its tests pass against it (259 passed). An export made
  with the switch on is still refused by mx2cy, as D2 found, until E1.

**D4 (modelx): The discard-everything action under a cap, and `del`** (decisions 11,
21, 22, 46, 47). Done: fumitoh/modelx#326, into `feature/item-cap-d`, as one commit.
- Generated for each parameterized Space class that is not locked, 32 lines added to
  `exporter.py` and 3 changed:
  - `_mx_clear_items()`, in place of the one of `BaseSpace`. It discards what the calling
    thread holds, drops the objects (decision 47), and raises their generation, which D6
    reads. Without a cap it empties the dictionary of the Space, as the base one does;
  - a `__delitem__` that does nothing under a cap (decision 46). Without a cap it is
    today's.
- `_mx_sys.py` is as D3 left it: the record of a thread holds its dict alone.
- How the PR got there. It first had the `del` of decision 18, which discarded the
  ItemSpace and put its object with the free ones, and a free list of the thread that
  `_mx_clear_items()` filled and `__call__` took from. Decision 46 came at its review and
  took the first out, and decision 47 took the second out. It was first opened as
  fumitoh/modelx#325, which GitHub could not merge after fumitoh/modelx#324 had renamed
  the notes, although git merges it without a conflict.
- Settled here:
  - `_mx_discard_own()` of section 6 is not a method of its own. Its code is in
    `_mx_clear_items()`, which is its only caller for now.
  - Without a cap, `_mx_clear_items()` also discards what the calling thread holds from
    an earlier cap, as in section 6. It matters only where the cap is changed after
    ItemSpaces exist, which decision 31 says it is not.
  - "For any key" is taken as it stands: under a cap `del P[[1]]` does nothing, where
    without a cap a list raises `TypeError` as today.
- Tests, 48 in `test_item_cap.py` and two for lifelib:
  - under a cap `del` changes nothing, for a key that is held, was discarded, was never
    created or cannot be a key, and the ItemSpace goes in its turn;
  - "ask, use, `del`" runs unchanged under caps of 1, 3 and 1,000, and the thread keeps up
    to the cap;
  - after the action nothing is held, the generation of each object is raised, and a
    request that follows gets a new object;
  - with cap `None` the dictionary is emptied for every thread, no per-thread store is
    made, and `del` is today's;
  - 3,000 random steps of asking, `del` and the action for caps of 1 to 40, against a
    specification that has no `del` in it;
  - 1, 4 and 8 threads with `del` after each point or the action after each chunk: no
    thread reaches another's ItemSpaces, and the total is the same to the last bit;
  - lifelib `BasicTerm_SC` under a cap of 10, with `del` after each point and with the
    action after every five.
- What the two decisions cost is measured where they are recorded: sections 5.11 and
  10.11 for decision 46, and section 5.8 for decision 47.
- The exported source: with the switch off nothing changes. With it on, the generated
  module of `BasicTerm_SC` has 1,387 lines, 15 more than after D3.
- modelx-cython needed no change: a default export is that of D3.

**D5 (modelx): The ordering check and its setting** (decisions 4, 8, 25, 34, 48, 49).
Done: fumitoh/modelx#327, into `feature/item-cap-d`, as one commit.
- Generated for each parameterized Space class that is not locked, 86 lines added to
  `exporter.py` and 4 changed:
  - the check in `__call__`, for a key that the thread does not hold. A Space with one
    parameter has it written out, and a Space with several calls the shared one;
  - `_mx_set_item_order()` and `_mx_item_order`, which check the value and store it, and
    the field `_mx_order`, which holds it as the positions of the ordered parameters;
  - an `_mx_clear_items()` that starts the check afresh.
- In `_mx_sys.py`, 116 lines added and 2 changed:
  - `way`, the direction, in the record of a thread;
  - `check_item_order()`, the check for several parameters (section 5.3);
  - `item_order()`, which checks the value of the setting;
  - `item_discarded()` and `item_unordered()`, which make the two errors of the check.
- How the PR got there. Its first form kept three more things in the record of a thread:
  the key asked for last and whether there was one, as section 6 lists them, and the keys
  created for the current values of the ordered parameters. Decision 48 came at its review
  and took the keys out, and decision 49 took out the other two.
- Settled here:
  - The test `d == 0` of section 6 stays, for another reason than the one it had. A key
    that is not held never equals the key asked for last: with the test taken out, the
    test of every short sequence still passes. It is needed for a key that is neither
    above nor below the last one, such as NaN, which would be accepted without it.
  - Arguments that cannot be compared raise `TypeError`, which names the Space and the
    arguments and says that the parameter has to be left out of the order (item 5 of
    section 5.3).
  - A request that the check refuses leaves the check as it was: the direction is stored
    once the ItemSpace is held.
  - A setting that is changed in the run holds from the next request. The directions start
    again where their number no longer fits the setting.
- Tests, 72 in `test_item_cap.py` and one more step in a lifelib test:
  - every sequence of requests up to a length of 7 for small Spaces, against a
    specification that remembers every key (section 10.14);
  - both directions, taken from the first step; several parameters as nested loops, each in
    its own direction;
  - where some parameter is not ordered, a discarded ItemSpace is calculated again
    (decision 48);
  - the setting: `True`, `False`, a tuple of names; `ValueError` for a bare string, an empty
    tuple, a repeated name and an unknown name;
  - the check starts afresh after the discard-everything action, and `del` changes nothing
    for it (decision 46);
  - arguments that cannot be compared, a key that is neither above nor below, and keys of
    NumPy integers;
  - two threads in opposite directions, and 1, 4 and 8 threads each in its own order;
  - lifelib `BasicTerm_SC` under a cap: going back to point 1 raises.
- What the check costs, in the exported `BasicTerm_SC` with nothing calculated. A new key
  at a cap of 1 takes 989 ns with the check and 849 ns with the check off, against 833 ns
  before; at a cap of 1,000, 1,337 ns and 1,214 ns against 1,175 ns. With two parameters it
  takes 1,012 ns with both ordered, 760 ns with one and 455 ns with the check off, because
  the shared check is a call. A request for an ItemSpace that is held takes 139 ns as
  before.
- Checked on the merged code:
  - the suite of modelx-cython passes, so it needed no change;
  - broken in 37 ways in a copy, the code fails the tests each time;
  - the tests that use threads pass 12 times out of 12 on free-threaded Python 3.14 and
    6 out of 6 on Python 3.13.
- The exported source, over the 25 sample models. With the switch off `_mx_sys.py` has 114
  lines more and nothing else changes. With it on, 28 lines are added to the class of a
  Space with one parameter and 20 to that of a Space with several, and one line goes; the
  generated module of `BasicTerm_SC` has 1,414 lines, 27 more than after D4.
- Python 3.8 (decision 49). A model exported with the cap code needs it for
  `reversed()` of a dict; a small one gave the same results on Python 3.8.20 and 3.13.
  The exporter itself still runs on Python 3.7: the two things it takes from 3.8,
  `functools.cached_property` and `sort_dicts` of `pprint.pformat`, both have a fallback.
  `setup.py` allows 3.7 and CI starts at 3.10. What to do about it is open, and F1 has it.

**D6 (modelx): The handle, and the ItemSpace in use** (decisions 9, 21, 29, 30). Done:
fumitoh/modelx#328, into `feature/item-cap-d`, as one commit. It completes phase D.
- Generated for each parameterized Space class that is not locked, 144 lines added to
  `exporter.py` and 14 changed:
  - a second class beside the class of the Space, `_h_<Space>`, for its handles. A handle
    has the object, the generation that the object had when the handle was made, and the
    key. It has a method for each Cells of the Space, cached or not, with the parameters
    of the Cells, and `__getattr__` for the rest. Each raises `ItemDiscardedError` once
    the generation of the object is no longer that of the handle;
  - the mark of an ItemSpace in use, the field `_mx_in_use` of the object. The method of
    a handle for a Cells sets it, calls the Cells of the object, and puts it back as it
    was;
  - in `__call__`: under a cap it returns the handle, and the dict of the thread holds the
    handle of each ItemSpace. Before it reuses the object of the oldest one, it looks
    whether that object is in use, and raises `ItemInUseError` with the dict as it was.
    Without a cap it returns the ItemSpace itself, as today;
  - in `_mx_clear_items()`: it raises `ItemInUseError` if an ItemSpace of the thread is
    in use, whichever one, and has then discarded nothing.
- In `_mx_sys.py`, 44 lines added and 6 changed: `item_stale()` and `item_in_use()`,
  which make the two errors, and the docstring of `ThreadItems`.
- Settled here, the two points that the plan left:
  - The handle class is named `_h_<Space>`, from the constant `HANDLE_CLS_PREFIX`. It is
    a prefix of its own, which fumitoh/modelx#308 asks of every kind of generated name,
    and the list of that issue gains it.
  - `_space` of a handle is the handle, and `_cells` has the handle's methods. Read from
    the object they would give the object away. `_parent`, `_model` and `_name` are read
    from the ItemSpace.
- Settled here as well, where the code differs from section 6 or changes what a script
  sees. Section 5.4 has what a script sees:
  - The dict of the thread holds the handles, and a handle has the object. Section 6 has
    the dict hold the objects, and each object keep its handle in a field, `_mx_handle`.
    The code needs no such field and no line that resets it, and a request for an
    ItemSpace that is held is one lookup, as before D6.
  - The mark is on the object, not on the handle, so that a copy of a handle shares it.
    Its name is `_mx_in_use`, for the placeholder `_mx_busy`.
  - The method of a handle reads the mark and puts it back, with one call of the Cells,
    where section 6 has two branches with the call in each. It is one line less for each
    Cells.
  - A handle cannot be asked for an ItemSpace: `P[1][5]` raises `TypeError` under a cap.
  - A handle takes no assignment. It has its slots whatever `use_slots` is.
  - A handle reads none of Python's own double-underscore names from the object.
    Otherwise `handle.__getitem__(5)` would work where `handle[5]` does not, and
    `copy.copy` of a handle would fail. A copy is a second handle of the same ItemSpace.
  - The messages are longer than those of section 6:
    - `P[1] is discarded: it was obtained before the cap or _mx_clear_items() discarded
      it, and can no longer be used`;
    - `P[10] would be discarded to make room for P[11] while it is being calculated: the
      cap is 1`;
    - `P[1] would be discarded by _mx_clear_items() while it is being calculated`.
  - Names fixed here: `_h_<Space>` and `HANDLE_CLS_PREFIX`; `_mx_in_use`; the fields
    `_mx_root`, `_mx_gen` and `_mx_key` and the method `_mx_stale` of a handle;
    `item_stale` and `item_in_use`; and the local variables `_mx_handle`, `_mx_old` and
    `_mx_in_use` of the generated methods.
- Not covered: a formula that returns its own Space, `_space`, gives its caller the object
  itself. Nothing checks what a Cells returns.
- Tests, 57 in `test_item_cap.py` and more steps in the two lifelib tests:
  - the four misuses of section 5.4 raise where they returned wrong values. Run on the
    code before D6, on a Space whose `val()` gives `10 * i` under a cap of 1, they
    returned 20 for 10, 350 for 250, 90 for 80, and 210 for 230;
  - a formula that asks for more keys than the cap holds raises, under caps of 1, 2, 3
    and 7, and nothing has changed after the error; 30 points that each ask for 9 others
    all raise under a cap of 7 and are all right under a cap of 10;
  - handles raise at once after the discard-everything action, and work after `del`; the
    handle of an ItemSpace that is held keeps working, for the last 1, 3 and 8 of 20 keys
    under those caps;
  - a handle whose ItemSpace was discarded raises for every Cells, a parameter, a
    Reference, `_space` and `_cells`, with `hasattr` and with a default. A Cells is a
    method of the handle, so for a Cells the error comes when it is called;
  - the type of what `Space[args]` returns with and without a cap, and which classes get
    a handle class;
  - the mark: set while a Cells is called through the handle and only then, left as it is
    by a call that comes through the handle meanwhile, and taken off after an error;
  - an ItemSpace in use is not discarded, by the cap or by the action, whichever of the
    held ones is in use, and one that is not the oldest does not stop the cap;
  - 3,000 random steps with every handle kept, for caps of 1 to 8: a handle answers for
    its own key or raises;
  - threads: what one thread discards leaves the handles of another, and a pool of 1, 4
    and 8 threads that keep the handles of each chunk gives the same total;
  - the earlier tests compare the objects behind the handles where they compared what the
    Space returned. 88 of them failed with the handle.
- What it costs, in the exported `BasicTerm_SC`, Python 3.13. Nothing is calculated but in
  the last row:

  | | Before | With the handle |
  | --- | ---: | ---: |
  | A new key at a cap of 1 | 1.00 µs | 1.15 µs |
  | A new key at a cap of 1,000 | 1.34 µs | 1.52 µs |
  | A request for an ItemSpace that is held | 0.14 µs | 0.14 µs |
  | `pv_net_cf()` called from outside | 0.04 µs | 0.08 µs |
  | `net_cf(3)` called from outside | 0.06 µs | 0.09 µs |
  | A parameter read from outside | 0.02 µs | 0.09 µs |
  | One model point under a cap of 1 | 617 µs | 621 µs |

  Without a cap nothing is added: the Space returns the object.
- Checked on the code that was merged:
  - the whole suite, and all 16 checks of the CI;
  - the export tests on free-threaded Python 3.14 without the GIL, and the 48 tests that
    use threads 12 more times there and 6 times with the GIL;
  - the suite of modelx-cython, which needed no change;
  - a small model exported with the switch, on Python 3.8.20, a copy of a handle
    included;
  - broken in 45 ways in a copy, the code fails the tests each time.
- The exported source, over the 25 sample models. With the switch off `_mx_sys.py` has 38
  lines more and nothing else changes. With it on, the generated module of `BasicTerm_SC`
  has 1,891 lines: 477 more than after D5, and 623 more than with the switch off. The
  handle class of `Projection` is 465 of them, 11 for each of its 39 Cells and 36 that
  every handle class has.
- For phase E: an export made with the switch now has a second kind of class in
  `_mx_classes.py`, the field `_mx_in_use`, and handles in the dict of the thread.

### 12.7 Phase E: the cap for a single Space, in the compiled model

All in modelx-cython, after D6, and all on its `main`. The PRs of this phase went into
`feature/item-cap-e`, which then went into `main` as one PR, fumitoh/modelx-cython#82
(decision 44). The tests export with the internal switch and are skipped where modelx does
not have it.

**E1 (modelx-cython): Compile an export that has the cap code** (decision 14). Done:
fumitoh/modelx-cython#77, into `feature/item-cap-e`, with a merge commit. mx2cy stopped on
such an export, as D2 found. It now translates and compiles it, with no new option, and the
compiled model gives the values of the exported one. Speed was not the aim: that is E2 and
E3.
- 250 lines added and 7 changed, in seven files of `modelx_cython`:
  - `parser.py` and `builder.py`: a class has the cap code when its `__init__` assigns
    `_self._mx_cap`, as a locked class is known by the assignment of its lock.
    `ModuleVisitor.capped_classes` and `ClassInfo.is_capped` say which.
  - `typedefs.py` and `transformer.py`: the five fields of the cap, from the tuple
    `CAP_FIELDS`, declared for such a class in the generated `.pxd` file and in the class.

    | Field | Declared as | Why so |
    | --- | --- | --- |
    | `_mx_gen` | `public long long` | The handle reads it. |
    | `_mx_in_use` | `public bint` | The handle sets it and puts it back. |
    | `_mx_cap` | `readonly long long` | Only `_mx_set_item_cap()` sets it. |
    | `_mx_tls` | `object` | |
    | `_mx_order` | `tuple` | |

  - `transformer.py`: `_mx_clear` written for the compiled caches. Each statement of the
    exported body that assigns a cache is replaced by what the compiled cache needs. A
    statement that assigns none stays as it is: the one that raises the generation.

    | Cache of the Cells | In `_mx_clear` |
    | --- | --- |
    | A C array, for integer parameters | `_mx_sys._mx_clear_flags(...)` on the array of its flags, all at once |
    | A dict | `_v_<name> = None`. The Cells makes the dict again at its next call |
    | A C number, without parameters | `_has_<name> = False` |
    | Any other value without parameters | `_has_<name> = False`, and `_v_<name> = None` so that the value goes at once |
    | None: the Cells is not cached | Nothing |

  - `_mx_sys.pxd`: `_mx_clear_flags`, which is the `memset`, and `_mx_itemspaces` of
    `BaseSpace` declared `public`.
  - `tracer.py`: the ItemSpaces of a Space are also read from the dict of the thread.
  - `consts.py`: the names that the code above looks for in the exported text.
- The rest of the cap code is compiled as modelx exported it: `__call__`, `__delitem__`,
  `_mx_clear_items`, the methods of the cap and of the ordering check, and the handle
  class `_h_<Space>`. The handle class stays a plain Python class: mx2cy takes the classes
  named `_c_...` for Space classes, so it passes through as it is.
- Settled here, where the code differs from the plan or from section 7:
  - The per-thread record is not declared in `_mx_sys.pxd`. It compiles as the plain class
    that `_mx_sys.py` has, and E2 makes it an extension class.
  - `_mx_itemspaces` is `public`, so it can be read from Python in every compiled model,
    as in an exported one. `__call__` of the cap code empties this dict of the object that
    it gives to another key, and reaches the object through a variable without a type.
  - `_mx_gen` and `_mx_in_use` are `public`, because the handle is a plain Python class
    until E3.
  - The tracer, which the plan did not name. mx2cy reads the arguments of a Space from the
    ItemSpaces that the sample script left. Under a cap they are in the dict of the
    thread, not in the dictionary of the Space, and a sample that set a cap gave a package
    that did not compile. `MxCallTraceLogger._itemspaces` reads both, so a sample script
    may set a cap.
  - The documentation of modelx-cython has the change already: an entry in
    `doc/source/releases.md` and a section, "Capped spaces", in `architecture.md`. modelx
    does not offer the option yet, and the plan has the documentation in F2.
  - E4 is covered, below.
- A package without the cap code is translated as before. Only `_mx_sys.pxd`, which is the
  same file for every package, differs. In a package with the cap code, the classes that
  have none of it, those of the Spaces without parameters and of the locked ones, get the
  text they got.
- The translated source of `BasicTerm_SC`, in lines:

  | File | Before the cap | With the cap code, before E1 | With the cap code and E1 |
  | --- | ---: | ---: | ---: |
  | `_mx_classes.py` | 1,433 | 2,055 | 2,043 |
  | `_mx_classes.pxd` | 220 | 220 | 225 |
  | `_mx_sys.py` | 199 | 438 | 438 |
  | `_mx_sys.pxd` | 80 | 80 | 97 |

  - The middle column does not compile.
  - `_mx_clear` of `Projection` has 44 statements for the 61 of the exported one: for 17
    arrays, 1 dict, 17 numbers and 4 other values, and the one that raises the generation.
  - Compiled, the C file of the classes is 3.55 MB against 2.60 MB for the default export,
    and the binary 4.31 MB against 3.11 MB. Translating and building took 33 s against
    27 s, on the machine of the pull request.
- Measured on the compiled `BasicTerm_SC`, 2,000 model points, Python 3.13.18. The time is
  the best pass of eight runs of seven passes each. The memory is what `tracemalloc`
  reports as held after the points.

  | | Time per point | Memory held |
  | --- | ---: | ---: |
  | The default export, each point deleted after use | 93 µs | |
  | The default export, none deleted | | 75.8 MB |
  | With the cap code and no cap, each point deleted | 93 µs | |
  | With the cap code and no cap, none deleted | | 75.8 MB |
  | A cap of 1 | 85 µs | 0.13 MB |
  | A cap of 10 | 86 µs | 0.47 MB |
  | A cap of 1,000 | 98 µs | 38.1 MB |

  - Without a cap, the cap code costs nothing that shows. A cap of 1 or 10 takes about 8%
    less time than deleting each point, and a cap of 1,000 about 5% more.
  - The times were taken again for this record, on a machine that was slower and less even
    than the one of the pull request. The exported model that took 621 µs a point for D6
    took 877 to 1,220 µs on it.
  - The description of the pull request has one run each, on the faster machine. In the
    order of the table: 74, 68, 58, 63 and 74 µs. The gap that it shows between the default
    export and the cap code without a cap did not repeat, and that of a cap of 1 is smaller
    than it shows.
  - The memory is the same in both.
- Tests, 12:
  - `test_item_cap.py`, new, with 8 tests that translate and do not compile, so the `unit`
    jobs of the CI run them: which classes are recognised, and that a handle class is not
    taken for a Space; the fields, and that every field that `__init__` of a capped class
    assigns is declared; `_mx_clear` for each kind of cache, statement by statement; that
    the rest of the cap code is as exported, method by method; what `_mx_sys.pxd` gets;
    that a class without the cap code is translated as in a package without it; and that
    a sample that sets caps gives the translation that one without gives.
  - One more in `test_parser.py` and one in `test_tracer.py`.
  - `test_item_cap` in `test_samples.py`, on a new sample, `item_cap`. Its Space `P[i]` has
    a Cells cached in each way that modelx-cython caches one, `Q[a, b]` has two
    parameters, one Space is in a module of its own, one has no Cells and one is locked.
    The script `assert_cy.py` takes the compiled model and the exported one through the
    same 101 steps and asks for the same outcome at each: without a cap and under caps, an
    object given to another key, the ordering check, `del` and `_mx_clear_items()`, the
    handle, an ItemSpace in use, 1,500 random steps under each of four caps with every
    handle kept, and eight threads. On free-threaded Python it also checks that the
    compiled package did not turn the GIL back on.
  - `test_basicterm_sc_item_cap` in `test_samples.py`: lifelib's `BasicTerm_SC`, compiled,
    gives the values of the exported model without a cap and under caps of 1 and 10, and
    what was kept of a discarded model point raises.
  - All are skipped where the `Exporter` of modelx has no `use_item_cap`.
- Checked on the code that was merged:
  - the whole suite on Python 3.13.18, against modelx `main` at `a3ddaf5`: 271 passed and
    7 skipped;
  - all 25 checks of the CI: 15 `unit` jobs, on Python 3.10 to 3.14 on Linux, macOS and
    Windows; 9 `integration` jobs, which have lifelib and run the whole suite; and the job
    on free-threaded Python;
  - the new tests but the lifelib one, on free-threaded Python 3.14.6 without the GIL;
  - broken in 22 ways in a copy, the code fails the tests that only translate each time.
    Six of the ways change what the compiled model does, and the compiled run fails for
    each of those as well.

**E2 (modelx-cython): Typed request path** (decision 45). Done:
fumitoh/modelx-cython#79, into `feature/item-cap-e`, with a merge commit. A request for an
ItemSpace, `Space[args]`, goes through `__call__`. E1 compiled the `__call__` of a capped
class as modelx exported it, and under a cap it reached what the calling thread holds
through Python attributes and Python calls. E2 gives that path C types, and rewrites
nothing of the exported body.
- 129 lines added and 11 changed, in three files of `modelx_cython`:
  - `_mx_sys.pxd` declares `ThreadItems` an extension class, with `held` typed `dict` and
    `way` an object, both `public`, and `thread_items()` a `cpdef` function.
  - `transformer.py` writes declarations at the top of `__call__` of a capped class.

    | Variable | Declared for | As |
    | --- | --- | --- |
    | `_mx_cap` | Every capped class | `long long` |
    | `_mx_items` | Every capped class | `_mx_sys.ThreadItems` |
    | `_mx_root` | Every capped class | The class itself |
    | `_mx_way` | A Space with one parameter | `int` |
    | `_mx_key`, `_mx_last` | A Space whose one parameter is a C integer | `long long` |

    A Space with several parameters has its key in a tuple, and its ordering check in
    `check_item_order()` of `_mx_sys.py`, which gives a list for the directions. So it
    gets the first three.
  - `consts.py`: the names of the variables and of the class.
- What each part gives, as seen in the generated C:
  - With `ThreadItems` and `thread_items()` declared, the dict of the thread is read as a
    C field, and a key is looked up in it without a method call. This is most of the
    gain. Cython then infers the type of `_mx_items` from that of the function.
  - `_mx_root` cannot be inferred: its value comes out of a dict, or from a method without
    a return type. Declared, the fields of the object are read as C fields.
  - `_mx_last` as a C integer makes the ordering check compare C integers.
  - Cython had already inferred C types for `_mx_key`, `_mx_cap` and `_mx_way` in E1. They
    are declared so that this does not rest on inference.
- Settled here:
  - **A package has to have `ThreadItems` and `thread_items()` in its `_mx_sys.py`.**
    `_mx_sys.pxd` declares them, so a package exported before fumitoh/modelx#330 no longer
    compiles: the build stops with `Non-extern C function 'thread_items' declared but not
    defined`. Every export of modelx `main` has both, with or without the cap code.
    - The two packages in `examples/` of modelx-cython were exported before that. They are
      exported again, which also gives them `_mx_val` (B3).
    - Not taken: `mx2cy` leaving the declarations out of the `.pxd` file for a package
      without the class, in a few lines of `cli.py`. modelx-cython does not accept both
      forms, as for the `_self` rename (decision 42).
    - For modelx: `ThreadItems`, its `held` and `way`, and `thread_items()` cannot be
      renamed or taken out in modelx alone any more.
  - `_mx_itemspaces` is not `public` any more, in any compiled model, as before E1.
  - `_mx_clear` stays a plain method. Declared a C method in a hand-edited copy, it gave
    no gain that shows: 886 ns against 889 ns for a new key. G3 makes it a C method
    after all, for the Spaces below a capped Space (section 12.9).
  - The oldest ItemSpace is still read by `next(iter(...))`, as exported. The figures are
    below.
- Measured on the compiled `BasicTerm_SC`, Python 3.13.18. Nanoseconds for a request with
  nothing calculated, the loop of the script taken off, the best of three runs.

  | | E1 | E2 | E2, the oldest read by a loop |
  | --- | ---: | ---: | ---: |
  | Without a cap | 55 | 54 | 55 |
  | An ItemSpace that is held, at a cap of 1 | 146 | 87 | 85 |
  | An ItemSpace that is held, at a cap of 1,000 | 168 | 105 | 103 |
  | A new key at a cap of 1 | 1,076 | 795 | 764 |
  | A new key at a cap of 10 | 1,081 | 816 | 776 |
  | A new key at a cap of 100 | 1,153 | 862 | 903 |
  | A new key at a cap of 1,000 | 2,003 | 1,608 | 2,224 |
  | A new key at a cap of 10,000 | 7,170 | 6,748 | 10,546 |

  - A request for an ItemSpace that is held takes 87 ns, of which 54 are the request
    without a cap. The session had about 70 ns on its prototype, where a point took 57 µs.
    Here a point takes 85 µs.
  - A model point takes what it took: 85 µs under a cap of 1 in E1 and in E2, against
    94 µs for the default export with each point deleted. A new key is 1% of a point.
  - The loop that stops at once is 30 to 40 ns faster than `next(iter(...))` at caps of 1
    and 10, and slower from 100 on: by 0.6 µs at 1,000 and by 3.8 µs at 10,000. So the
    exported form stays.
  - The ordering check with several parameters runs compiled since E1, and with the typed
    record here.
  - About 20 ns of a request are `__getitem__` calling `__call__`, with or without a cap.
    That is not changed.
  - The machine was the slower one of E1's record, so these figures compare with each
    other.
- Tests:
  - `test_item_cap.py`, 9 tests that translate and do not compile, 1 of them new: the
    declarations for each kind of key, which are one integer, one string, one that the
    sample gave no type, and two parameters; none for a locked class; that every declared
    variable is one that the exported body assigns, so that the test fails when modelx
    renames one; what `_mx_sys.pxd` declares; and that `_mx_sys.py` of modelx has the
    class and the function with these members.
  - The sample `item_cap` gets `S[name]`, a Space that takes a string, whose key stays a
    Python object. `assert_cy.py` takes the two models through 107 steps, 6 more, and
    checks what only the compiled package has: `ThreadItems` is an extension class whose
    `held` takes only a dict, and `_mx_itemspaces` is not reached from a script.
- Checked on the code that was merged:
  - the whole suite on Python 3.13.18, against modelx `main` at `40036ad`: 272 passed and
    7 skipped;
  - all 25 checks of the CI;
  - the tests that translate and the two samples that run threads, on free-threaded Python
    3.14.6 without the GIL: 61 passed;
  - broken in 30 ways in a copy, the code fails the tests that only translate each time.
    Five of the ways change what the compiled model does, and the compiled sample fails
    for each of those as well.
- The translated source of `BasicTerm_SC`: `_mx_classes.py` has the six declarations, 2,049
  lines for 2,043, and `_mx_sys.pxd` has 114 lines for 97. A default export differs in
  `_mx_sys.pxd` only.
- Found on the way: a parameterized Space that the sample never asks for cannot be asked
  in the compiled model, with or without the cap code. It is fumitoh/modelx-cython#78.

**E3 (modelx-cython): Typed handle** (decision 9). Done: fumitoh/modelx-cython#80, into
`feature/item-cap-e`, with a merge commit. Under a cap `Space[args]` returns a handle, an
object of the class `_h_<Space>` that D6 generates. E1 and E2 compiled that class as the
plain Python class that modelx exports, so each of its methods reached the object of the
ItemSpace through Python attributes, and called the Cells through a Python call. E3 makes
it an extension class whose field for the object has the Space class for its type.
- 263 lines added and 19 changed, in five files of `modelx_cython`:
  - `parser.py` and `builder.py`: a handle class is a top-level class named `_h_...`.
    `ModuleVisitor.handle_classes` has them, `ClassInfo.handle_name` gives the one of a
    capped class, and `ClassInfo.forwarded_names` the names that get a property.
  - `typedefs.py`: the three attributes of a handle, in the tuple `HANDLE_FIELDS`, and two
    fields of `CAP_FIELDS` declared anew.

    | Attribute | Declared as | Why so |
    | --- | --- | --- |
    | `_mx_root` of a handle | `readonly`, the Space class | With the type, the methods of the handle reach the object in C. `__call__` reads it from a handle that it takes out of the dict, without a type. |
    | `_mx_gen` of a handle | `long long` | |
    | `_mx_key` of a handle | `object` | A key is any Python object. |
    | `_mx_gen` of a Space class | `long long`, `public` in E1 | Only compiled code reads it now. |
    | `_mx_in_use` of a Space class | `readonly bint`, `public` in E1 | Only compiled code sets it. A formula of the sample reads it, through `_space`. |

  - `transformer.py`, for the handle class: `@_mx_cy.cclass`; the three attributes
    declared in the class, in place of `__slots__`, and in a `cdef class` block of the
    `.pxd` file, after that of the Space class; the Space class as the type of the
    parameter of `__init__` for the object; and a read-only property for each of
    `forwarded_names`.
  - `transformer.py`, for a capped Space class: `_mx_handle` declared with the handle
    class in `__call__`, and `_mx_items` and `_mx_handle` declared in `_mx_clear_items`.
  - `consts.py`: the names.
- The rest of the handle class is compiled as modelx exported it: the method for each
  Cells, `__getattr__`, `_mx_stale()`, and the properties `_space` and `_cells`.
- What each part gives, as seen in the generated C:
  - Each method of the handle reads the object into a local variable. Cython infers the
    Space class for that variable from the typed field, so no method needs a declaration.
    The generation and the mark are then read as C fields, and the Cells is called through
    the C method table: its argument is converted to C, and its result back.
  - In `_mx_clear_items` the mark and the generation of each object are read and written
    as C fields, through the typed `_mx_handle`. That is what lets `_mx_gen` be private.
  - A property is found at once. `__getattr__` of an extension class is reached only after
    the ordinary lookup has made an `AttributeError`.
- Settled here:
  - **The compiled handle has properties that the exported one has not**, one for each
    name that a handle reads from the object and that the translation knows: `_parent`,
    `_model` and `_name`, and the References and the parameters of the Space. Each does
    what `__getattr__` does for its name: it raises for a stale handle, and gives the
    value of the object. With `__getattr__` alone, a parameter read through the handle
    took 285 ns, against 101 ns for the plain class of E2. With the property it takes
    16 ns. A property is 6 lines: `Projection` of `BasicTerm_SC` gets 7.
  - **A name without a property is slower than in E2**, 285 ns against 101 ns. That is a
    member such as `_mx_item_cap`, or the parameter of a Space that the sample never asks
    for (fumitoh/modelx-cython#78).
  - **What a script reaches.** `_mx_gen` of the object, and `_mx_gen` and `_mx_key` of a
    handle, cannot be read from a script in the compiled model. `_mx_root` of a handle and
    `_mx_in_use` of the object can be read and not set. In the exported model a script
    can read and set all five.
  - **No method of the handle gets a declaration**, where section 6 declares the object in
    each. The methods are the `def` methods of the export, so a Cells takes keyword
    arguments through a handle as it does in the exported model.
  - **A Cells that its Space class keeps as a plain Python method is called through Python
    by the handle too.** Checked for a Cells that is called with a keyword argument
    somewhere in the model, which mx2cy leaves as such a method
    (fumitoh/modelx-cython#81).
  - **Not taken: the plain class with typed variables.** The class stays a Python class,
    and each of its methods declares the type of the object. It is the smaller change and
    needs no property, but it gains less, and `_mx_gen` stays `public`. The forms on
    hand-edited copies of E2's translation, in nanoseconds:

    | | E2 | Plain class, typed variables | Extension class | Extension class with properties |
    | --- | ---: | ---: | ---: | ---: |
    | `pv_net_cf()` through the handle | 111 | 63 | 51 | 49 |
    | `net_cf(3)` through the handle | 127 | 67 | 65 | 61 |
    | A parameter read through the handle | 102 | 92 | 285 | 17 |
    | A new key at a cap of 1 | 824 | 799 | 685 | 683 |

- Measured on the compiled `BasicTerm_SC`, Python 3.13.18. Nanoseconds, the loop of the
  script taken off, the best of three runs.

  | | E2 | E3 |
  | --- | ---: | ---: |
  | `pv_net_cf()` on the object, without a cap | 22 | 21 |
  | `pv_net_cf()` through the handle | 108 | 51 |
  | `pols_if(3)` through the handle | 114 | 54 |
  | `net_cf(3)` through the handle | 122 | 62 |
  | A parameter read through the handle | 101 | 16 |
  | A new key at a cap of 1 | 801 | 658 |
  | A new key at a cap of 1,000 | 1,583 | 1,397 |
  | An ItemSpace that is held, at a cap of 1 | 86 | 85 |

  - A Cells called from outside costs about 30 ns more through the handle than on the
    object, where it cost about 90 ns more in E2. The session had 24 ns more on its
    prototype (section 10.3), on a machine about one and a half times as fast.
  - A model point takes what it took: 84 µs under a cap of 1, against 85 µs in E2 and
    91 µs for the default export with each point deleted. The memory held is that of E2:
    0.47 MB at a cap of 10 and 38.1 MB at 1,000, after 2,000 points.
  - The build is not larger: 3.48 MB of generated C for 3.53 MB in E2, and a binary of
    4.06 MB for 4.26 MB.
  - E2 was measured again for this table, so its figures differ a little from those of
    its own record.
- Tests:
  - `test_item_cap.py`, 10 tests that translate and do not compile, 1 of them new: the
    handle class with its decorator and its three attributes, in the class and in the
    `.pxd` file; every method and the two properties of modelx as exported, but for the
    type in `__init__`; which names each class gets a property for, and their text; no
    such class for a Space without the cap code; and the declarations of `__call__` and
    of `_mx_clear_items`.
  - `test_parser.py`: only a top-level class with the prefix `_h_` is a handle class.
  - The sample `item_cap`: `assert_cy.py` takes the two models through the same 107
    steps, which already called Cells through handles with keyword arguments, copied a
    handle and used discarded ones. One step now also reads three names that have no
    property. It also checks what a script reaches in the compiled model, as above.
- Checked on the code that was merged:
  - the whole suite on Python 3.13.18, against modelx `main` at `e7c46e3`: 273 passed and
    7 skipped;
  - all 25 checks of the CI;
  - the tests that translate and the two samples that run threads, on free-threaded Python
    3.14.6 without the GIL: 62 passed;
  - broken in 39 ways in a copy, the code fails the tests that only translate each time.
    Seven of the ways change what the compiled model does, and the compiled sample fails
    for each of those as well.
- The translated source of `BasicTerm_SC`: `_mx_classes.py` has 2,100 lines for 2,049, and
  `_mx_classes.pxd` 233 for 225. A default export is translated as before.
- Found on the way: a Cells that is called with a keyword argument somewhere in the model
  has no C method, whoever calls it. It is fumitoh/modelx-cython#81.

**E4 (modelx-cython): A CI job on free-threaded Python.** Covered since E1, with no PR of
its own.
- The plan said that the CI had no such job. That was wrong: the workflow has had one, on
  Python 3.14t, since it was added in September (`ed6b057`). It runs the tests but for the
  lifelib samples, and builds the sample `locked_spaces` and runs it from eight threads.
- Since E1 it also builds the capped sample `item_cap` and runs it, eight threads
  included. In the CI of fumitoh/modelx-cython#77 the job passed 264 tests, with
  `test_item_cap` of `test_samples.py` among them, and skipped 6.
- Not run there: `test_basicterm_sc_item_cap`, because the job installs no lifelib. The
  `integration` jobs run it, with the GIL.
- So nothing is left for a PR, unless the lifelib sample is wanted in that job too.

**After the phase: lifelib's `_SEC` models under a cap.** A check made once, by hand, on
the code of fumitoh/modelx-cython#82. None of it is in the tests of either repository.
- lifelib 0.17.5 has twelve `_SEC` models, one for each product of its `uslib`. Each has
  the shape that phases D and E serve: one parameterized Space, `Projection[idx]`, with no
  Space below it, and 64 to 241 Cells. modelx exports each of them with the switch on.
- The tests of modelx-cython compile none of them. From lifelib they compile
  `BasicTerm_S`, `BasicTerm_SC`, `TradLife_A`, `TradLife_A_EX1` and `ULSG_US_S`, and only
  `BasicTerm_SC` under a cap. lifelib builds its `_SEC` models with a tool of its own,
  which marks each module that mx2cy translates with the Cython directives
  `infer_types=True` and `cpow=True`.
- The check, for each model:
  - It is exported with the cap code, and compiled with its own `spec_sec.py` and
    `sample_sec.py`.
  - The reference is the exported model of a default export, on every model point of the
    committed table, which has 6 to 26 points.
  - Compared are every Cells of `Projection` without an argument, and every Cells of `t`
    alone at two values of `t`: 42,297 values over the twelve models. An error is compared
    by its type.
  - The compiled model runs without a cap and under caps of 1, 2 and 5, with the points in
    ascending order, and once more after `_mx_clear_items()`.
- No value differs, in any model under any cap. In ten models every value is the same bit
  for bit. In `MYGA_US_SEC` and `RILA_US_SEC`, 8 and 42 values differ in the last bits,
  without a cap as under one. So that is the compiled model against the exported one, and
  not the cap. Built with `cpow`, these two are the same bit for bit as well: without it
  Cython computes a power of C floating-point numbers on complex numbers.
- Each ItemSpace that is held takes from 0.4 MB, in `Term_US_SEC`, to 5.9 MB, in
  `VUL_US_SEC`.
- `DIA_US_SEC` and `VUL_US_SEC` do not compile with mx2cy as it is, with or without the
  cap code. Cython stops with "complex types are unordered", at a `**` that has a local
  variable for an operand, which the rewrite of fumitoh/modelx-cython#50 leaves as
  exported. For this check they were built with `cpow` set by hand in the generated setup
  file, the directive that lifelib builds all twelve with. The other ten compile as mx2cy
  writes them.
- Not covered: threads, other orders of the points, and more points than the committed
  tables have.

### 12.8 Phase F: the release of the option

**F1 (modelx): The option becomes public** (decisions 13, 14, 27, 28, 31, 34, 35, 40,
50). Done: fumitoh/modelx#336, into `main` with a merge commit. The cap code was generated
only by an `Exporter` that was given `use_item_cap`. It is now an option of the two public
functions, and documented.
- 13 lines added and 8 changed in four files of `modelx`, the docstrings apart:
  - `Model.export` and `export_model` take `use_item_cap`, off by default, and pass it on
    to the `Exporter`.
  - The messages of `_mx_set_item_cap()` and `_mx_set_item_order()` in `_mx_sys.py` name
    the option, as agreed at the review of D1: "this Space has no cap to set: it has no
    parameters, it is locked, or the model was exported without use_item_cap=True".
  - No generated code changes. Against the `main` before it, the only file of an export
    that differs is `_mx_sys.py`, by those two messages.
- The documentation:
  - The docstring of `export_model` has a section, *A cap on ItemSpaces*, of about 160
    lines. It has what the list of the plan had:

    | The plan | In the section |
    | --- | --- |
    | What the option generates | What a cap is, that it is a setting of the run, and a loop over model points under a cap of 1 |
    | The members that a script uses | The two methods that set, the two properties that read, `_mx_clear_items()`, and what they give on a Space that has no cap |
    | Sections 5.3 to 5.8 | Each thread has its own ItemSpaces; the oldest is reused; the handle; the ordering check, with several parameters too; how a total has to be written; the ItemSpace in use; choosing the cap |
    | Sections 5.11 and 5.12 | `del` does nothing under a cap; `_mx_clear_items()`, with `gc.collect()` after it; the cap is set before any calculation |
    | Where the errors are | The import from `_mx_sys` of the package, and their base classes |
    | The three rules that only the documentation states | As decisions 28, 31, 34 and 35 have them |
    | A sample for threads | The first form of section 5.14, a function of the driving script, without `buffersize`, so that it runs before Python 3.14 |
    | The limits | The two refusals for trees, a locked Space, `_space`, what the option adds to the generated code, and a modelx-cython later than v0.1.0 |

  - The sections *Deleting ItemSpaces* and *Free threading* of that docstring point to
    the new one where a cap changes what they say.
  - `Model.export` documents the parameter.
  - The release notes of v0.34.0 have an entry for the option, with the figures below.
- Settled here:
  - **modelx requires Python 3.10** (decision 50). `python_requires` of `setup.py` is
    `>=3.10`, and the classifiers for 3.7, 3.8 and 3.9 are gone. The installation page
    says so, and the release notes have it under *Backward Incompatible Changes*. The
    documentation of the option gives no version. Left as they are: the code that allows
    for older versions, in the serializers and the exporter, and the remarks about
    Python 3.6 and 3.7 in docstrings and in the tutorial.
  - **All of the documentation is in the docstring of `export_model`**, as planned. It
    was listed for review, and the PR merged as it was.
  - **The time of a new key by cap, and what the handle costs, are in the release notes**
    and not in the docstring, which only says that arguments that a thread does not hold
    take longer as the cap grows.
  - **The output with the option on has a golden file of its own**,
    `samples/golden_exports_item_cap.json`, of 90 KB, for the twelve sample models of the
    default golden file. It has the modules that the option changes, which are the
    `_mx_classes.py` of three models with and without `__slots__`, and the message for
    the three models that it refuses. The six others give the default output with the
    option on, which the test checks against the default golden file.
- Measured, all in one day on one machine: lifelib's `BasicTerm_SC` (lifelib 0.17.5) over
  2,000 model points on CPython 3.13.18, `Projection[i].pv_net_cf()` for each. The
  exported model was exported through the option, and the compiled one is that of
  fumitoh/modelx-cython#82. These are the figures of the release notes.

  | | Exported, per point | Exported, memory held | Compiled, per point | Compiled, memory held |
  | --- | ---: | ---: | ---: | ---: |
  | Without the option, each point deleted after use | 940 µs | | 94 µs | |
  | Without the option, no point deleted | | 373 MB | | 75.8 MB |
  | A cap of 1 | 864 µs | 0.1 MB | 84 µs | 0.1 MB |
  | A cap of 10 | 876 µs | 1.9 MB | 84 µs | 0.5 MB |
  | A cap of 1,000 | 926 µs | 187 MB | 96 µs | 38.1 MB |

  - The machine was slower than that of phase D. The description of fumitoh/modelx#330
    has 739 µs per point for the exported model by default and 628 µs under a cap of 1,
    and D6's record has 621 µs under a cap of 1. The ratio of a cap of 1 to the default
    is 0.92 here and 0.85 there.
  - A request for arguments that the thread does not hold, in the compiled model:
    0.66 µs at a cap of 1, 0.68 µs at 10, 0.72 µs at 100, 1.45 µs at 1,000 and 6.1 µs at
    10,000.
  - The generated module of `BasicTerm_SC` has 1,891 lines with the option and 1,268
    without. Of the 623 more, 463 are the handle class of `Projection`.
- Tests: `modelx/tests/export/test_item_cap.py` has 425, 25 more.
  - The two functions have the option, off by default and after their other options, and
    both document it.
  - Each gives the output of the `Exporter`, byte for byte, with the option and each of
    the other options, and without it.
  - A run through each function: fifty keys under a cap of 1 are served by one object,
    and give the values of a model exported without the option.
  - Each refuses a tree, before anything is written.
  - The golden test of the option, and a test of what its file covers.
  - The test that said the switch was internal is gone.
- Checked on the code that was merged:
  - the whole suite on Python 3.13.18: 2,470 passed and 7 skipped, with `test_assets`
    left out;
  - all 16 checks of the CI;
  - `modelx/tests/export` on free-threaded Python 3.14.6 without the GIL, before the last
    commit, which changes the package metadata and documentation: 631 passed;
  - the whole suite of modelx-cython `main` against it, before the last two commits,
    which change no code: 273 passed and 7 skipped;
  - both samples of the docstring run as written on the exported `BasicTerm_SC`, and the
    one for threads gives the total of a loop on one thread bit for bit, with the GIL and
    without it;
  - Sphinx builds the two docstrings with no warning, in a small project made for the
    check;
  - broken in 25 ways in a copy, the change fails the tests of the option each time.

**F2 (modelx-cython): Documentation and release** (decision 50). Done, but for the
release: fumitoh/modelx-cython#83, into `main` with a merge commit. It has documents, the
package metadata and tests, and changes no code of `modelx_cython`.
fumitoh/modelx-cython#84 came after it, for the figures of the page.
- What it has:
  - **A page for users**, *A cap on ItemSpaces* (`doc/source/itemcap.md`, 165 lines),
    after the page on free threading: exporting with `use_item_cap` and compiling; running
    under a cap, with the rules in short and the rest left to the docstring of
    `export_model`; the sample for threads, on a model exported with `Data` locked; what
    the cap saves and costs; the limits.
  - **The pages that said modelx does not offer the option are corrected**: the release
    notes and the section on capped spaces of the architecture page. Both point to the new
    page, and so do the tutorial and the page on free threading.
  - **modelx v0.34.0 is named** where the release notes said "the development version of
    modelx", and the README and the installation page ask for modelx v0.34.0+, where they
    asked for v0.23.0+. The release notes get a *Requirements* entry.
  - **Python 3.10 is the minimum** (decision 50). `requires-python` of `pyproject.toml` is
    `>=3.10`, and the classifiers of 3.8 and 3.9 are gone. The CI tested 3.10 to 3.14
    already: only the comment on its matrix changes.
  - **The tests export through the option.** `test_item_cap.py`, two tests of
    `test_samples.py` and the sample `item_cap` call `Model.export` with
    `use_item_cap=True`, where they called the `Exporter`, and the condition that skips
    them looks at `Model.export`. The exported packages are the same.
- Left for the release, in this order:
  - modelx v0.34.0 is released.
  - **The lower bound on modelx**, `"modelx>=0.34.0"` in `pyproject.toml`, which the plan
    had in this PR. It cannot go in before: modelx `main` reports 0.33.0 until its release
    commit, and with the bound `pip install -e .` stops with `No matching distribution
    found for modelx>=0.34.0`. That is the command that the three jobs of the CI of
    modelx-cython run, after they install modelx from GitHub. Tried in an environment made
    for the check. A comment in `pyproject.toml` says that the bound is to come.
  - The version of modelx-cython, which is still 0.1.0, the heading *Unreleased* of its
    release notes, and the recipe on conda-forge, which needs the same bound and the same
    Python.
  - The two packages in `examples/`, exported again. Their `_mx_sys.py` differs from what
    modelx exports now in the two messages that F1 reworded. They translate and compile as
    they are.
- Settled here. The four points were listed for review, and the PR merged as it was:
  - **The page is an addition to the plan**, which names the README. The option had no
    page for users in modelx-cython, and the free-threaded export has one. The page repeats
    a part of the docstring of `export_model`: the loop, the sample for threads and the
    rules in short.
  - **The page had figures of its own**, measured for it (below). That was taken back by
    fumitoh/modelx-cython#84, as the next point says.
  - **modelx v0.34.0 is named before it is released**, 18 times in 7 files. If the release
    gets another number, these change with it.
  - **The order of the releases** is the one above.
- **The page has the figures of the release notes of modelx**, since
  fumitoh/modelx-cython#84, which was rebase-merged after this PR. The times that were
  measured for the page came out about 15% lower than those of F1's record, which the
  release notes of modelx v0.34.0 have. So the two repositories gave different times for
  the same compiled model, on the same code. The memory and the sizes agreed. F1's set has
  the exported and the compiled model measured on one day, so it is the page that changed:
  - Its table has the rows and the values of the release notes: 94 µs per point with each
    point deleted, 84 µs under caps of 1 and 10, and 96 µs under a cap of 1,000. Two of
    its cells are empty, as they are there.
  - The two sentences under it have 0.7 µs, 1.5 µs and 6.1 µs for arguments that a thread
    does not hold, and about 30 ns for the handle.
  - The time with the cap code and no cap, 92 µs, is that of fumitoh/modelx-cython#82, of
    the same day. The release notes do not have it. It is a line under the table.
  - The sample for threads gives its ratio to a loop on one thread, 2.6 on four cores,
    where it gave the seconds of the faster day.
  - A sentence names the release notes of modelx v0.34.0 as the place of the same
    figures. If they change there, the page follows.
  - A script compared the page with the release notes: the five rows of the table and the
    four other figures are the same. The PR changes that page alone. It was merged before
    its CI had finished, and the CI does not build the documentation.
- Measured for the page, all in one day on one machine, and on the page until
  fumitoh/modelx-cython#84: lifelib's `BasicTerm_SC` (lifelib 0.17.5) compiled by the code
  of `main`, over 2,000 model points after a first one on CPython 3.13.18,
  `Projection[i].pv_net_cf()` for each. The time is the best of five processes, and the
  memory is what is still allocated at the end.

  | | Per point | Memory held |
  | --- | ---: | ---: |
  | Without the option, no point deleted | 88 µs | 75.8 MB |
  | Without the option, each point deleted after use | 79 µs | 0.1 MB |
  | With the cap code and no cap, each point deleted after use | 79 µs | 0.1 MB |
  | A cap of 1 | 71 µs | 0.1 MB |
  | A cap of 10 | 71 µs | 0.5 MB |
  | A cap of 1,000 | 84 µs | 38.1 MB |

  - The machine was faster than on the day of F1's record. The build of E3 itself ran at
    72 µs per point under a cap of 1, where it had run at 84 µs, and the translated
    modules are the same files, but for the ids of the input data. The ratio of a cap of
    1 to the default with each point deleted is 0.90 here and 0.89 there.
  - A request for arguments that the thread does not hold: 0.61 µs at a cap of 1 and at
    10, 0.62 µs at 100, 1.39 µs at 1,000 and 5.7 µs at 10,000.
  - `pv_net_cf()` from a script: 21 ns on the object and 44 ns through the handle.
  - An ItemSpace of `Projection` takes 37,528 bytes, and a handle 56.
  - The translated module has 2,100 lines with the cap code and 1,433 without, and the
    compiled module takes 4.06 MB and 3.11 MB.
  - The sample for threads of the page: 10,000 model points in blocks of 64 on a pool of
    four threads, under a cap of 1. On free-threaded Python 3.14.6 with four cores it
    took 0.31 s, and a loop on one thread 0.80 s. On Python 3.13.18 with the GIL the pool
    took 0.82 s and the loop 0.77 s. The two totals are the same bit for bit on both.
- Tests: none is new. The 12 tests that export with the option do so through
  `Model.export`.
- Checked on the code that was merged:
  - the whole suite on Python 3.13.18 against modelx `main` (39da273): 273 passed and 7
    skipped, as before;
  - on free-threaded Python 3.14.6 without the GIL, the command of the CI job: 267 passed
    and 5 skipped;
  - all 25 checks of the CI, and those of `main` after the merge;
  - the documentation builds with no warning, as it does on `main` (Sphinx 9.2.0 and
    myst-parser 5.2.1), and the new page and its links were looked at in a browser;
  - both scripts of the page run as written on the compiled `BasicTerm_SC`;
  - what the page says of a Space that has no cap to set holds in the compiled model:
    `RuntimeError` on a Space without parameters, on a locked Space, and on a Space of a
    model exported without the option;
  - an install on Python 3.8.20 is refused, and the installed package declares
    `Requires-Python: >=3.10`, with its dependencies as before.

**F3 (modelx): The notes of the repository.** Done: fumitoh/modelx#343, rebase-merged
into `main`. It changes `devnotes/002-DependentPackages.md` alone, the catalog of what
spymx-kernels and modelx-cython use of modelx. The status line of this note follows with
this record.
- What the catalog has now, each part dated 2027-01-01 and with the commits that its
  locations refer to, modelx `45d4cd2` and modelx-cython `1b62c96`:
  - **The couplings of the cap code**, at the end of its section 2.2, each with its
    location on both sides and a risk:

    | What modelx generates | What modelx-cython does with it |
    | --- | --- |
    | The marker of a capped class, `_self._mx_cap = 0` in `__init__` | Takes the class as capped |
    | The five attributes of a capped object, and the types of their values | Declares them as C fields, three of them out of reach of Python code |
    | `_mx_clear`, by its name and the form of its body | Rewrites it for the compiled caches |
    | The local variables of the capped `__call__` and of `_mx_clear_items` | Declares them with C types, by name |
    | The class `_h_<Space>`: its prefix, its slots, its constructor, `_mx_stale()` | Makes it an extension class, and adds properties |
    | `ThreadItems` with `held` and `way`, and `thread_items()`, in `_mx_sys.py` | Declares them in `_mx_sys.pxd`. modelx cannot rename them, add to them or take them out alone |
    | `space._mx_tls.items.held`, and `_mx_root` of a handle | The tracer reads the parameters of a Space from there, after a sample that sets a cap |
    | The refusal of a tree | Has nothing for a child Space of a capped Space |
    | The rest of the cap code, and the functions of `_mx_sys.py` | Compiles them as exported |
    | The section of the docstring of `export_model`, and the figures of the release notes | Repeats both on its page |

  - **What `_mx_sys.py` has to allow for**, because modelx-cython compiles it as it is: no
    function of it reads `_mx_gen`, `_mx_tls` or `_mx_order` of a Space, `held` and `way`
    have to be reachable from Python code, and `_mx_clear_items()` of the base class allows
    for `_mx_itemspaces` being `None`.
  - **The public option** in the list of the API that the tests of modelx-cython use:
    `Model.export` with `use_item_cap`, and the reading of its signature. Nothing of
    modelx-cython calls the `Exporter` of modelx now.
  - **Two rows in the checklist** of its section 3: one for the cap code, which says to
    try the compiled model under a cap, and one for the documentation that modelx-cython
    repeats.
  - **What has changed since its snapshot**, at the top of its section 2: what
    modelx-cython asks for, the bound on modelx that waits for the release, and that
    modelx-cython recognises three optional parts of an export by their markers.
- **What a change on the modelx side alone does.** The catalog calls a coupling high when
  a change in modelx breaks the dependent silently, so 19 such changes were tried. One
  name was changed in a copy of the exported package of the model of modelx-cython's
  `tests/test_item_cap.py`, which still ran as plain Python each time, and `mx2cy`
  translated and compiled the copy:

  | What happens | Changes | Which |
  | --- | ---: | --- |
  | The build stops | 3 | `_mx_cap` renamed; `_mx_clear` renamed; `thread_items` renamed |
  | It builds, and the compiled package cannot be imported | 2 | A capped object gets one more attribute; `_mx_gen` renamed |
  | It builds and runs, and fails only under a cap | 8 | `ThreadItems.held` renamed; one more attribute on `ThreadItems` or on a handle; `_mx_root` renamed, or the local variable of that name alone; the prefix `_h_` changed; `_mx_clear_items` or the local variable `_mx_handle` renamed |
  | It fails only where the sample sets a cap | 1 | The attribute `items` of the `threading.local` renamed |
  | It builds and runs | 5 | The local variables `_mx_items`, `_mx_way`, `_mx_key` and `_mx_last` renamed; `_mx_stale` renamed |

  - Most of these breaks show neither in the build nor in a run without a cap. Two things
    catch them: a change of the generated cap code changes
    `samples/golden_exports_item_cap.json` on this side, and the sample `item_cap` of
    modelx-cython runs the compiled model under caps.
  - Two of the three that stop the build do so on the cache assignments of `_mx_clear`,
    which are then not rewritten: `Cannot assign None to double`. The third is
    `Non-extern C function 'thread_items' declared but not defined`.
  - The compiled code reaches `_mx_itemspaces` and `_mx_gen` of an object, which are C
    fields out of reach of Python code, through the variables that the translation types
    by their names, `_mx_root` and `_mx_handle`. That is why a renamed local variable can
    stop the model, and not only slow it.
  - Of the five that build and run, only `_mx_last` shows: a request for arguments that
    the thread does not hold takes 505 ns for 462 ns. A renamed `_mx_stale` still gives
    the right error: the property that calls it finds no such method and falls back on
    `__getattr__` of the handle, which raises it.
- Settled here. Both were listed for review, and the PR merged as it was:
  - **The catalog keeps its snapshot of 2026-07-19, and the additions are dated.** A new
    audit of both repositories would renew every line number of it, which is a larger
    task than this one.
  - **Two things in the catalog are out of date for other reasons, and were left**: its
    paragraph on `__slots__`, which modelx-cython reads since v0.1.0, and the couplings of
    locked Spaces, which are not in it (section 12.11).
- Found on the way, and not changed: a comment in `typedefs.py` of modelx-cython, above
  `CAP_FIELDS`, still says that the generation and the mark of an object in use are
  public, and that the handle is a plain Python class. E3 changed both. The code is right.
- Checked:
  - every location of the new part was read on both sides, at the two commits;
  - each of the 19 changes: the changed export ran as plain Python, and the compiled model
    was run without a cap and under caps, as the unchanged one was, which passed;
  - the catalog renders, with its two new tables;
  - all 17 checks of the CI.

### 12.9 Phase G: child Spaces

G1 and G2 are in modelx, and on `main`. Their PRs went into `feature/item-cap-g`, which
then went into `main` as one PR, fumitoh/modelx#351 (decision 44), with a merge commit.
G3 is in modelx-cython, after them, and on its `main` (fumitoh/modelx-cython#86).
Checked on the head of `feature/item-cap-g` when it went in:
- Outside `devnotes/` its code was that of G2, file for file, so the checks of G2 stand.
- The 16 models of five libraries of lifelib 0.17.5, exported by `main` as it was and by
  the branch. The ids of the data objects, which differ from one process to the next, are
  set aside.
  - A default export gives the same modules for all 16: 99 modules, 66,394 lines.
  - With the option, 13 give the same modules. `simplelife`, which was refused for its
    two child Spaces, is exported, as 7 modules of 7,446 lines. `TradLife_A_EX1` and
    `nestedlife` are refused as before, for their nested ItemSpaces.
- modelx-cython `main`, its whole suite against the branch: 273 passed and 7 skipped, as
  against `main` of modelx before.
- All 17 checks of the CI, on the PR.

**G1 (modelx): Reuse of an ItemSpace with child Spaces** (decision 12, section 5.9). Done:
fumitoh/modelx#345, rebase-merged into `feature/item-cap-g` as two commits, the code with
its tests and the documentation. With the option on, a parameterized Space that has child
Spaces was refused. It is exported now, and under a cap the child Spaces of an ItemSpace
are reused with it.
- Generated, 90 lines added to `exporter.py` and 13 removed, 34 of the new ones comments
  or docstrings:
  - **The two steps of section 5.9 for each Space below a capped Space**, as direct calls
    in the branch of `__call__` that reuses an object. The exporter writes them from the
    static tree, a parent before its children. For `P[i]` with the child Spaces `A` and
    `C`, and `B` below `A`:

    ```python
    _mx_root._mx_clear()
    _mx_root._mx_itemspaces.clear()
    _self._mx_assign_params(_mx_root, i)
    # The Spaces below the ItemSpace: each is cleared, and gets
    # the new arguments
    _mx_root.A._mx_clear()                          # step 1
    _self._mx_assign_params(_mx_root.A, i)          # step 2
    _mx_root.C._mx_clear()
    _self._mx_assign_params(_mx_root.C, i)
    _mx_root.A.B._mx_clear()
    _self._mx_assign_params(_mx_root.A.B, i)
    ```

  - **`_mx_clear()` for the class of every Space below a capped Space**, made from its
    cache variables as that of the capped class is, and `pass` for a class without a
    cache. It has no generation: the object is reused with its ItemSpace.
  - `check_item_cap_spaces` no longer refuses a child Space. A parameterized Space below
    another is still refused, at any depth (H1).
  - Nothing else. The class of a capped Space without child Spaces is generated as
    before, byte for byte. So is every class with the switch off, and the class of a Space
    that is in no ItemSpace, or below a locked parameterized Space.
- `_mx_sys.py` is as it was.
- The documentation. The section of the docstring of `export_model` says that the child
  Spaces of an ItemSpace are cleared and get the new arguments with it. Its limitations
  lose the refusal of a child Space, and gain two that G2 and G3 take away. The release
  notes follow.
- Settled here. The first three were listed for review, and the PR merged as it was:
  - **A locked Space below a capped Space is cleared like the others**, as the plan
    proposed. Its class is generated as a locked class is, with `_mx_clear()` added. The
    clearing takes no lock: under a cap the object belongs to the thread that holds its
    ItemSpace.
  - **The calls are written out in `__call__`**, two lines for each Space below. The other
    form is a `_mx_clear()` that calls those of its child Spaces. Written out, both steps
    are in one place, as in the prototype of section 6, and `_mx_clear()` stays the text
    of one object, which is what modelx-cython rewrites.
  - **No Space is skipped.** Section 5.9 says that the generated code could skip a child
    Space in which nothing was calculated. Every Space of the tree is cleared at each
    reuse.
  - **`_mx_clear_items()` needs nothing for a tree.** It drops the objects (decision 47),
    and their child Spaces go with them. The line of the plan that had the action do the
    same for a tree was written before that decision.
- **The pull requests of phase G go into `feature/item-cap-g`** (decision 44), decided
  when this one was opened. Since F1 the option is public, so the branch also keeps `main`
  from the state between G1 and G2.
- What G1 leaves as it is, until G2. A child Space that is read from a handle, such as
  `Projection[i].Assumptions`, is the object itself. A script that keeps it gets the
  values of other arguments once its ItemSpace is reused, with no error, and a Cells that
  is called on it does not mark its ItemSpace as in use. The docstring says so under its
  limitations, and a test holds it.
- Measured on the exported test model, Python 3.13.18, nanoseconds for one request with
  nothing calculated:

  | | A tree of 5 Spaces | A Space without child Spaces |
  | --- | ---: | ---: |
  | Under a cap of 1: the objects are reused | 1,230 | 770 |
  | Without a cap, deleted after: the objects are created | 7,100 | 1,850 |

  - A Space below costs about 115 ns at a reuse.
  - With the five Cells of the tree calculated for each point, a point takes 2.1 µs under
    a cap of 1, and 8.0 µs in the model exported without the option with each point
    deleted.
- Tests: `test_item_cap.py` has 472, 47 more. The model is `P[i]` with the child Spaces
  `A`, `C` and `E`, and `B` below `A`; `Q[a, b]` with a child Space; and `R[n]` with none.
  It is exported with and without `__slots__`, and with `P.C` locked.
  - Under no cap and caps of 1, 3 and 50, every Cells of every Space of the tree gives its
    value for each set of arguments. A cap of 1 gives the values of the model exported
    without the switch.
  - The next arguments get the same objects, emptied before anything is asked of them,
    each with the new argument and with the Reference it had.
  - **Each step is needed**, as in section 10.8. With the calls of either step taken out
    of the generated text, a tree gives wrong values and no error: 5 of 9 without the
    clearing, and 8 of 9 without the arguments.
  - The generated text: `_mx_clear()` of each class below a capped Space, and the two
    calls for each Space of the tree.
  - A formula of a child Space that raises: nothing of it is kept, the ItemSpace is not
    left in use, and the next arguments are right.
  - `_mx_clear_items()` drops the trees. Without a cap a tree is as today. No thread
    reaches a Space of another thread's ItemSpaces.
  - The refusals that remain. The golden file of the option gains the sample
    `RelativeRefs`, which was refused, with four modules, and nothing else in it changes.
  - No lifelib model tests it. `simplelife` has the shape, `Projection[PolicyID, ScenID]`
    with two child Spaces, but reads Excel ranges, which an exported model does not
    support. `nestedlife` and `TradLife_A_EX1` have nested ItemSpaces.
- Checked on the code that was merged:
  - the whole suite on Python 3.13.18: 2,517 passed and 7 skipped, with `test_assets`
    left out;
  - all 17 checks of the CI;
  - `modelx/tests/export` on free-threaded Python 3.14.6 without the GIL: 678 passed;
  - modelx-cython `main` against it: its 66 tests that translate, and its samples with
    the cap, with locked Spaces and with References to Spaces;
  - broken in 18 ways in a copy, the new code fails the tests 17 times, with the golden
    test left out too. The 18th showed a condition that did nothing, which is gone;
  - the docstring builds in Sphinx with no warning.
- The exported source, for a sample with four Spaces below `Projection[point_id]`: 21
  lines more than the cap code of phase D writes with its refusal switched off, in three
  modules, and none fewer. Under a cap of 1 that earlier export gave the values of the
  first point for every later one, with no error.

**G2 (modelx): The handle over child Spaces** (decisions 9, 12, 52). Done:
fumitoh/modelx#348, rebase-merged into `feature/item-cap-g` as two commits, the code with
its tests and the documentation. A child Space that was read from a handle was the object
itself. What a handle gives for a child Space is a handle now, at any depth.
- Generated, 134 lines added to `exporter.py` and 20 removed, 60 of the new ones comments,
  blank lines or docstrings:
  - **A class of handles for each Space below a capped Space**, `_h_<Space>`, beside its
    class, as a capped Space has one. For `A` below `P[i]`, shown with one of its Cells
    and with its child Space `B`:

    ```python
    class _h_A:

        __slots__ = ('_mx_up', '_mx_space', '_mx_root', '_mx_gen')

        def __init__(_self, up, space):
            _self._mx_up = up
            _self._mx_space = space
            _self._mx_root = up._mx_root
            _self._mx_gen = up._mx_gen

        def _mx_stale(_self):
            return _self._mx_up._mx_stale()

        # __getattr__, _space, _parent and _cells, each with the same check

        def val(_self):
            _mx_root = _self._mx_root
            if _mx_root._mx_gen != _self._mx_gen:
                raise _self._mx_stale()
            _mx_in_use = _mx_root._mx_in_use
            _mx_root._mx_in_use = True
            try:
                return _self._mx_space.val()
            finally:
                _mx_root._mx_in_use = _mx_in_use

        @property
        def B(_self):
            if _self._mx_root._mx_gen != _self._mx_gen:
                raise _self._mx_stale()
            return _m_A._mx_classes._h_B(_self, _self._mx_space.B)
    ```

  - **A handle of a child Space is made from the handle it is read from.** It keeps that
    handle and the object of its own Space, and takes the object of the ItemSpace and the
    generation from the handle above. So one comparison says whether it is stale, at any
    depth, and the mark of an ItemSpace in use is one attribute away.
  - A method for each Cells of the Space, which marks the ItemSpace as in use and calls
    the Cells of the object of its Space. A property for each child Space. `__getattr__`
    reads any other name from the object of its Space. `_space` is the handle itself, and
    `_cells` has its methods.
  - **The handle of an ItemSpace gets a property for each of its child Spaces**, like `B`
    above: `return _m_P._mx_classes._h_A(_self, _self._mx_root.A)`.
  - Nothing else. The class of a capped Space without child Spaces is generated as
    before, byte for byte, with its handle. So is every class with the switch off. A
    Space that is in no ItemSpace, or below a locked parameterized Space, gets no class
    of handles. A locked Space below a capped Space gets one.
- `_mx_sys.py` is as it was.
- The documentation. The section of the docstring of `export_model` says that a child
  Space that is read from a handle is a handle, at any depth, and that a Cells called
  through it marks the ItemSpace as in use. The limitation that G1 had put there is gone.
  The release notes follow.
- Settled here. The four were listed for review, and the PR merged as it was:
  - **`_parent` of a child handle is the handle it was read from.** Read from the object,
    it would give the object of the Space above.
  - **Each read makes another child handle**, so `h.A is h.A` is false. Keeping them would
    cost a slot for each child Space in every handle.
  - **A stale child handle raises with the message of the ItemSpace**, such as
    `P[1] is discarded: ...`, since that is what was discarded. Its `_mx_stale()` asks
    the handle above.
  - **Two more fixed names in the generated code**, `_mx_up` and `_mx_space`.
- **A Reference into the same ItemSpace is still read as the object** (decision 52). A
  Reference that refers to a Space or to a Cells of the same ItemSpace, such as a short
  name for a child Space, goes through `__getattr__`, which returns what the object has.
  - On a small model under a cap of 1, a kept `Policy.asmp`, a Reference to the child
    Space beside it, gave 0.02 for 0.01 once the next point was asked for, with no error.
    A Cells that asks for the next point gave 0.022 for 0.021 when called through the
    Reference, where it raises `ItemInUseError` when called through the name of the Space.
  - Only a script that reads such a Reference from a handle is exposed. Formulas use the
    objects, which are reused together: formulas that use such References gave the values
    of the export without the option under caps of 1 and 3.
  - lifelib's `simplelife` has seven such References, `Projection.pol` and
    `Projection.asmp` among them, its short names for `Projection.Policy` and
    `Projection.Assumptions`. `nestedlife` has twelve.
  - The docstring lists it under its limitations, and a test holds it as it is.
  - A way to cover it is recorded as fumitoh/modelx#347: a property of the class of
    handles for each such Reference, which the exporter knows at export time. It is
    written and tested on the branch `claude/item-cap-handle-refs-179881994729551`, two
    commits that apply on top of G2, with no pull request: 76 lines added to `exporter.py`
    and 7 removed, 9 generated lines for each such Reference, and 20 more tests. From a
    script, reading a Reference to a child Space then takes 260 ns in place of 91 ns, and
    a model point takes the same time. In a compiled model the handle would still give
    the object: the typed handle of E3 writes a property of its own for every Reference,
    after the exported ones, and that one takes over. G3 has changed that: the typed
    handle leaves out a name for which the exported class has a property (see G3).
- Found on the way, and not a matter of the cap: fumitoh/modelx#349. On `main`, with the
  default export, a model in which a Reference of a parameterized Space refers to a Cells
  or a Space that was deleted stops with `AttributeError` at its first ItemSpace.
- Measured on the exported test model, Python 3.13.18, nanoseconds for a call from a
  script:

  | | Through handles | On the objects |
  | --- | ---: | ---: |
  | A Cells of a child Space, its handle kept | 110 | 27 |
  | The same, the child handle read each time | 326 | 27 |
  | A Cells two levels down, the handles read each time | 465 | 30 |
  | A parameter of a child Space, its handle kept | 86 | 5 |

  - Reading a child handle takes 174 ns. Inside a model point nothing changes: the
    formulas call each other on the objects.
  - A class of handles of a Space below has 40 lines, 11 more for each Cells and 6 for
    each child Space. In the test model `_m_P/_mx_classes.py` goes from 221 lines to 397.
- Tests: `test_item_cap.py` has 505, 33 more. The model of G1 gains two Cells without a
  cache in `A`, one that reads whether its ItemSpace is in use and one that asks `P` for
  the next key, and a Reference to a Cells.
  - The generated text: every Space below a capped Space has its class of handles, with
    its slots, a method for each Cells and a property for each child Space, and the
    handle of each capped Space has a property for each of its child Spaces.
  - What a child handle is: its type, the object of its Space, the values through it,
    and its `_parent`, `_space` and `_cells`, two levels down too.
  - **The kept reference of section 5.9 raises.** Once its ItemSpace is discarded, by the
    cap or by `_mx_clear_items()`, a kept child handle raises whatever it is asked, where
    the object answers 3 for 2.
  - A call through a child handle marks the ItemSpace as in use, and an error takes the
    mark off. A Cells of a child Space that asks for the next key raises `ItemInUseError`
    under a cap of 1, and gives its value under a cap of 2.
  - What a child handle does not take: a subscript, an assignment, and Python's own
    names.
  - Random steps with every child handle kept: each answers for its own arguments or
    raises. Threads that keep their child handles.
  - The golden file of the option changes only in the four modules of `RelativeRefs`.
- Checked on the code that was merged:
  - the whole suite on Python 3.13.18: 2,550 passed and 7 skipped, with `test_assets`
    left out;
  - all 17 checks of the CI;
  - `modelx/tests/export` on free-threaded Python 3.14.6 without the GIL: 711 passed;
  - modelx-cython `main` against it: its 66 tests that translate, and its samples with
    the cap, with locked Spaces and with References to Spaces;
  - broken in 22 ways in a copy, the new code fails the tests each time, with the golden
    test left out too;
  - the docstring builds in Sphinx with no warning.

**G3 (modelx-cython): Child Spaces in the compiled model** (decisions 9, 12, 52). Done:
fumitoh/modelx-cython#86, rebase-merged into `main` of modelx-cython as five commits. It
stands alone in modelx-cython, so it had no intermediate branch (section 12.1). mx2cy
stopped the build on an export in which a capped Space has child Spaces, with `Cannot
assign None to long long` in the `_mx_clear()` of a child class. It compiles such an
export now, and the compiled model runs like the exported one: the objects of the child
Spaces go to the next key with their ItemSpace, and a child Space that is read from a
handle is a handle.
- 587 lines added and 81 changed, in six files of `modelx_cython`, their comments and
  docstrings included:
  - `builder.py`: **each Space class knows the class above it.** modelx exports the
    classes of the child Spaces of `<Space>` into the package `_m_<Space>`, so the class
    above follows from the name of the module. `link_classes()` sets `ClassInfo.parent`
    and `children` once every module is read. A class below a capped Space has no marker
    of its own: `cap_root` is the nearest capped class above it, and `is_below_capped`
    says that there is one. `handle_name` gives the class of the handles of such a class
    too, `handle_fields` the attributes of a handle with their types, and `handle_object`
    the attribute that has the object of its own Space.
  - `parser.py`: `ModuleVisitor.clear_classes`, the classes that define `_mx_clear`, and
    `param_assigns`, what `_mx_assign_params` of a class assigns, read from its body.
  - `typedefs.py`: the four attributes of a handle of a Space below, in the tuple
    `BELOW_HANDLE_FIELDS`.

    | Attribute | Declared as | Why so |
    | --- | --- | --- |
    | `_mx_up` | the class of the handles of the Space above | `__init__` reads `_mx_gen` of the handle it is made from, a C field that Python code cannot reach. So the variable it is read through needs that class for its type. |
    | `_mx_space` | `readonly`, the Space class | With the type, the methods of the handle call the Cells in C. |
    | `_mx_root` | `readonly`, the capped class | The generation and the mark of an ItemSpace in use are read and set as C fields. |
    | `_mx_gen` | `long long` | |

  - `transformer.py`, for `_mx_clear()`: it is written for the compiled caches in every
    class that defines it, where E1 did so in a capped class only, and it is a C method,
    with `@_mx_cy.ccall` and a `cpdef` line in the `.pxd` file. A locked class below a
    capped Space keeps an empty dict for a Cells that is cached in one, because its Cells
    do not make the dict again.
  - `transformer.py`, for the capped `__call__`: each call
    `_self._mx_assign_params(_mx_root.<path>, <args>)` is replaced by the statements of
    that method on the object, so the new arguments are set as C fields
    (`_assign_params_in_place`).
  - `transformer.py`, for the class of the handles of a Space below: an extension class,
    as that of a capped Space is since E3. The four attributes are declared in place of
    `__slots__` and in the `.pxd` file, and the two parameters of `__init__` have their
    types. `_mx_up` and `_mx_root` have classes of the modules above for their types, by
    their full names, and the `.pxd` file cimports those modules.
  - `cli.py`: `link_classes()` once the modules are read, and the switch for the function
    of the build failure below. `consts.py`: the names.

  For `A` below `T[i]` of the sample, in the `.pxd` file:

  ```cython
  cdef class _h_A:

      cdef ItemCap_nomx_cy._mx_classes._h_T _mx_up
      cdef readonly _c_A _mx_space
      cdef readonly ItemCap_nomx_cy._mx_classes._c_T _mx_root
      cdef long long _mx_gen
  ```

  And where `__call__` of `T` gives an object to another key:

  ```python
          _mx_root._mx_clear()            # a C method
          _mx_root._mx_itemspaces.clear()
          _mx_root.i = i                  # was _self._mx_assign_params(_mx_root, i)
          _mx_root.A._mx_clear()
          _mx_root.A.i = i                # was _self._mx_assign_params(_mx_root.A, i)
  ```

- The rest of a class of handles is compiled as modelx exported it: the method for each
  Cells, `__getattr__`, `_mx_stale()`, the properties `_space`, `_parent` and `_cells`,
  and the property for each child Space.
- In modelx, the docstring of `export_model` and the release notes of v0.34.0 lose the
  limit that G1 had put there, that modelx-cython does not compile a capped Space with
  child Spaces. That change came with this record, in one pull request.
- Settled here. The typed reuse, what a script reaches of a child handle, and the function
  of the build failure below were listed for review, and the PR merged as it was:
  - **The reuse is typed, which reverses a choice of E2.** E2 left `_mx_clear()` a plain
    method, because a C method showed no gain for a Space without child Spaces. In a
    tree, each Space below costs two Python calls at a reuse. Compiled, with the reuse
    as modelx exports it and typed, in nanoseconds:

    | | As exported | Typed |
    | --- | ---: | ---: |
    | A request that reuses a tree of five Spaces | 485 | 277 |
    | The same for a Space without child Spaces | 316 | 265 |
    | A model point | 575 | 359 |

    A Space below costs about 42 ns at a reuse as exported and about 3 ns typed. The
    price: modelx-cython now reads the body of `_mx_assign_params()` of modelx, which it
    compiled as exported before.
  - **A call stays as exported where the translation cannot put the statements in its
    place.** That is where `_mx_assign_params` is anything but one assignment of a
    parameter after another, and the model then runs as it did before G3. It is also
    where the class at the path has no field for a parameter, as for a Space that the
    sample never asks for, which cannot be used in the compiled model in any case
    (fumitoh/modelx-cython#78): an assignment in place would stop the build there.
  - **What a script reaches of a handle of a child Space:** `_mx_space`, the object of
    the child Space, and `_mx_root`, the object of the ItemSpace, which it can read and
    not set, as `_mx_root` of the handle of an ItemSpace. `_mx_up` and `_mx_gen` are for
    the compiled code only. In the exported model a script can read and set all four.
  - **A class of handles gets no property for a name that the exported class defines.**
    E3 gave the compiled handle a property for each name that it reads from the object.
    modelx writes the one for a child Space, and `_parent` of a handle of a Space below.
    A property of the translation would come later in the class and take its place, so
    the translation leaves those names out. It follows that the compiled handle keeps a
    property that modelx writes for a Reference into the same ItemSpace
    (fumitoh/modelx#347, decision 52): an export made by that issue's branch compiles,
    and through 9 steps its compiled handles give what the exported ones give, handles
    for those References among it. Without that branch such a Reference is read as the
    object in both models.
- Found on the way, and not a matter of the cap: on `main` of modelx-cython, with a
  default export, a model did not build when a class cached an array in a memoryview, as
  one does whose array is read by element, and the model had one of two shapes. The C
  compiler stopped with `unknown type name '__Pyx_memviewslice'`. The sample of G3 met it
  because it has Spaces three levels deep beside a Space that caches an array.
  - The two shapes: a Space of the model caches the array, and another Space has a child
    Space that has a child Space of its own; or a child Space caches the array, and
    another Space has a child Space. With two levels and the array in a Space of the
    model, the model built.
  - **The cause is a bug in Cython**, reported as cython/cython#8330. Every module of a
    translated model has the struct of each class of the model in its C file, and the
    struct of a class with a memoryview needs the C type of one. A module that names no
    memoryview should get that type from the `.pxd` file that names one. Cython keeps the
    `.pxd` files that it loads for a module under the names by which they are cimported,
    and not under their full names. Each `__init__.pxd` of a translated model reads
    `from . cimport _mx_classes`, so the files of all the modules get the same name: each
    replaces the one loaded before it, and the C declarations that the replaced file
    needs are lost. Only the file loaded last is left, beside the module's own, which
    Cython keeps under its full name.
  - **The first commit of the PR works around it.** Where a module of a model names a
    memoryview type, the `.pxd` file of every module that names none gets a function
    that names one, which nothing calls. The module then names the type in its own file.

    ```cython
    cdef inline bint _mx_memview_decl(const double[:] x) noexcept:
        return True
    ```

    It can go when every version of Cython that modelx-cython supports keeps the files
    under their full names. modelx-cython requires Cython 3.2 or later.
  - How it was found. The PR first gave a wrong cause, a Reference to the Space above. A
    sample model that the maintainer asked for showed that no Reference is needed, and
    the branch was rewritten once for it, on the maintainer's word. A second session
    then traced the cause in Cython's source, from a package of 37 lines without modelx
    in it, and the cause was written into the PR as a commit of its own.
  - Checked in this session, with Cython 3.3.2. Printed from Cython while it compiled
    the module of `B` of a generated package with `Data` and `A.B.C`: the entry
    `_mx_classes` held the file of the module of `C`, and the file of the module of
    `Data` was gone. With the key changed to the full name of the module in a copy of
    Cython, the model built as `main` translated it, without the function. Cython 3.0.12
    and 3.2.9 fail as 3.3.2 does. The other session found the same for 3.1.8 and for the
    development branch of 2026-12-30.
  - It is wider than memoryviews: two `.pxd` files of the same name in two packages, each
    with an inline function, give a module that compiles and cannot be imported. mx2cy
    writes no such function that is called.
- Measured on a test model, Python 3.13.18, nanoseconds, the least of four runs:

  | | Exported | Compiled |
  | --- | ---: | ---: |
  | A request that reuses a tree of five Spaces | 923 | 277 |
  | The same for a Space without child Spaces | 561 | 265 |
  | A tree created and deleted, without a cap | 5,498 | 3,814 |
  | A Cells of a child Space, its handle kept | 52 | 33 |
  | Reading a child Space from a handle | 123 | 30 |
  | A Cells of a child Space, the child handle read each time | 200 | 61 |
  | A Cells two levels down, the handles read each time | 349 | 98 |
  | A parameter of a child Space, its handle kept | 59 | 12 |
  | A model point, the Cells of the tree calculated | 1,538 | 358 |

  - The two columns were measured together. The machine was faster than for G2's record,
    whose figures for the exported model are higher.
  - The translated source of `BasicTerm_SC`, which has no child Space, differs from what
    `main` gave before in four lines: the `cpdef` line and the decorator of
    `_mx_clear()`, and `_mx_root.idx = idx` for the call of `_mx_assign_params`.
    `_mx_classes.py` has 2,101 lines for 2,100, and `_mx_classes.pxd` 234 for 233.
  - A package without the cap code is translated as before, but for that function where
    the model has a memoryview.
- Tests:
  - `test_item_cap.py`, 19 tests that translate and do not compile, 9 of them new, on a
    model with trees: the classes and how they are linked; `_mx_clear()` of each kind of
    class; the reuse, and what is put in place of a call; the classes of handles of the
    Spaces below; a name that modelx defines; and a sample that sets a cap.
  - `test_memoryview_decl.py`, new, 4 tests on default exports: the two shapes that did
    not build, the two-level model that did, and a model without a memoryview.
  - The sample `item_cap` gets a tree: `T[i]` with child Spaces two levels deep, one of
    them locked, and a child Space below `Box.Item[n]`. `assert_cy.py` takes the exported
    and the compiled model through the same 137 steps, 107 before: the values through
    child handles under caps, kept handles, the mark of an ItemSpace in use,
    `_mx_clear_items()`, random steps, and eight threads.
- Checked:
  - on the code that was merged, the whole suite on Python 3.13.18, against the code of
    modelx `main` at `10b2457`: 286 passed and 7 skipped;
  - all 25 checks of the CI, on the head that was merged, the job on free-threaded
    Python among them;
  - the command of that job on free-threaded Python 3.14.6 without the GIL, run when the
    fix had 2 tests where it has 4: 278 passed and 5 skipped;
  - the exported and the compiled test model through the same 115 steps, with no
    difference;
  - broken in 36 ways in a copy, the new code of the translator fails the tests 30 times
    at once. Of the other six, three showed code that did nothing, which is gone, and
    three showed code that no test covered, which has tests now;
  - the documentation of modelx-cython builds with no warning.
- Found while this record was written, for `devnotes/002-DependentPackages.md`: what a
  change of the names of G2 on the modelx side alone does. One name was changed in a copy
  of the export of the model with child Spaces of the tests, and `mx2cy` translated and
  compiled the copy.
  - `_mx_up` renamed, `_mx_space` of the handles renamed, or one more attribute given to
    a handle of a Space below: it builds, and runs without a cap. Under a cap a child
    Space that is read from a handle is the object itself, with no error, and a kept one
    answers for other arguments once its ItemSpace is reused. The constructor of the
    child handle raises `AttributeError` inside the property of the handle above, and
    Python answers an `AttributeError` of a property by calling `__getattr__`, which
    gives the object.
  - `_mx_assign_params` renamed, or given a statement that is not an assignment of a
    parameter: it builds and runs. The calls stay as exported, and a request that reuses
    the tree of five Spaces of that model takes 810 ns for 540 ns. Its Spaces have more
    caches to empty than those of the model measured above.
  - The first is the only break of the cap code found so far that shows neither in the
    build nor as an error under a cap. The sample `item_cap` does catch it: with `_mx_up`
    renamed in its export, its script stops where it copies a child handle. mx2cy could
    refuse a class of handles whose `__slots__` are not the names that it declares. That
    is not written: fumitoh/modelx-cython#87 asks for it.

### 12.10 Phase H: nested ItemSpaces

Decision 53 changed this phase before any of it was merged. The objects of nested
ItemSpaces are dropped when an ItemSpace above them is reused, nothing is kept for the
next outer point, and step 4 is gone (section 5.10). H1 is rewritten for it. H2 to H4 keep
their subjects, and each entry says what the decision changes in it. The points that are
open for the maintainer are at the end of this section.

**H1 (modelx): Nested ItemSpaces under an outer ItemSpace that is reused** (decisions
6, 12, 36, 53, section 5.10)
- The second refusal of section 12.1 goes.
- Step 3, in the reuse that G1 writes: every parameterized Space in the tree of the
  ItemSpace that is reused discards its ItemSpaces, and their objects are dropped. That is
  the dictionary of each such Space object and, where the object has a cap, what the
  calling thread holds, with the ordering check started afresh and the handles stale. The
  object that is reused empties its own dictionary already.
- Step 3 has no check for an ItemSpace in use and raises nothing, so a reuse cannot stop
  halfway. The one check is that of D6, made before anything changes (section 5.10).
- Nothing is kept, and nothing is added to the reuse of a nested ItemSpace: no step 4,
  and no field or method for objects that wait.
- A locked Space that has parameters, below a capped Space. It has no cap code (decision
  39), and its ItemSpaces are dropped as any other's: its dictionary is emptied. The
  exporter gives it, and the Spaces below it, the method that clears a Space of a reused
  tree, which they lack today (section 10.23). To settle in the PR: whether the emptying
  takes the lock.
- A parameterized child Space that is read from a handle. Today's exporter would write a
  handle for it that cannot be asked for an ItemSpace (section 10.23). Proposed until H3:
  the handle gives the Space object itself, as G1 gave a child Space before G2 (open
  point 2).
- `del` of a nested ItemSpace whose Space has no cap drops the object, as today (decision
  36). Nothing is built for it.
- Tests: the nested test model of section 10.8 with outer caps 1, 3 and 5 and no nested
  cap, against the export without the option; step 3 left out is caught by a test; three
  levels; a parameterized Space below a child Space; a nested Space whose parameter has
  the name of an enclosing one; References from a nested Space to its enclosing Space; a
  nested Space object that was given a cap by hand is discarded too, and one of its
  ItemSpaces in use does not stop the reuse; a locked nested Space; no nested object is
  used for a second outer point: lifelib `TradLife_A_EX1` over 12 model points gives the
  same values and makes 1,921 nested objects, 160 for each point; threads.
- The `export_model` docstring: the refusal for nested ItemSpaces leaves it. In its place,
  until the later tasks: a nested Space reuses nothing without a cap of its own, what
  that leaves for the garbage collector, and `gc.collect()` (section 5.10); a cap that is
  set on a nested Space does not reach the objects yet (H2); the handles do not cover the
  nested ItemSpaces yet (H3). What mx2cy makes of such an export before H4 is checked in
  the PR, and the docstring says it. A line in the release notes.

**H2 (modelx): The cap of a nested Space** (decisions 32, 53)
- The cap and the setting of the ordering check are copied when the outer ItemSpace is
  created, in the step that copies the References. A nested Space object makes its
  per-thread store when it takes a cap. The ordering check of a nested Space starts afresh
  when its outer ItemSpace is reused.
- What decision 53 changes:
  - The cap of a nested Space is now the only thing that reuses nested objects, and it
    reuses them within one outer point. A point makes as many nested objects as the cap,
    where it asks for that many.
  - What the thread holds for a nested Space is discarded by step 3 of H1 when the
    ItemSpace above is reused, and the ordering check starts afresh there. H2 adds
    nothing to the reuse.
  - The Space object inside an outer ItemSpace stays when that ItemSpace is reused, and
    keeps its cap, as before. With three levels, the Space objects of the third level are
    inside nested ItemSpaces, which are now made for each outer point, so the copy and
    the store are made that often. The PR measures what that takes.
  - The docstring of H1 then tells a script to give the nested Space a cap, before it
    tells it to call `gc.collect()`.
- Tests: the 8 combinations of an outer and a nested cap of section 10.18, with the cap
  found on every copy, for their values; the number of nested objects that a point makes,
  which is the nested cap and no longer the figure of section 10.18; `TradLife_A_EX1`
  with a nested cap of 10, which is what it needs and makes 10 nested objects for each of
  its first points (121 objects of the class over 12 points on the prototype of section
  10.23), and of 8, which raises with the check on; an outer Space without a cap and a
  nested one with a cap, under threads.

**H3 (modelx): The handle over nested ItemSpaces** (decisions 6, 9, 53)
- A handle to a nested ItemSpace, to a child Space of one, or to the nested Space itself
  is valid only while every enclosing ItemSpace is unchanged: one comparison per level. A
  call into a nested ItemSpace marks its enclosing ItemSpaces as in use.
- What decision 53 changes:
  - The mark of the enclosing ItemSpaces is now also what makes a reuse all or nothing.
    Step 3 does not check, so the check of D6 on the ItemSpace that is reused has to
    stand for its whole tree (section 5.10). Until H3 a call that enters at a nested
    ItemSpace is not protected.
  - A nested ItemSpace whose outer ItemSpace was reused is an object that no Space holds.
    It is not given to another key, so only the comparison with the ItemSpaces above
    makes its handle stale. With that comparison, step 3 needs no step for each ItemSpace
    to make the handles stale, and H3 can take the one of H1 out.
  - The handle of the outer ItemSpace gives a handle for a parameterized child Space, in
    place of the object of H1, and that handle can be asked for an ItemSpace.
- Tests: a kept handle into the tree raises once an ItemSpace above is reused, where the
  object gives 20 for 10 (section 10.23; with the objects kept it was 311.69 for 305.89,
  section 5.10); a Cells of a nested ItemSpace that asks the outer Space for more points
  than its cap holds raises `ItemInUseError` and changes nothing, where the prototype
  gave `(20, 20)` for `(20, 10)`; three levels of nesting, which were run as logic only.

**H4 (modelx-cython): Nested ItemSpaces in the compiled model** (decisions 6, 53)
- The compiled form of H1 to H3, not built in the session.
- What decision 53 changes: nothing is kept, so there is no kept object to compile. In
  its place the PR measures for `TradLife_A_EX1` what the decision costs in the compiled
  model, where an ItemSpace is far larger and costlier to make than in the exported one:
  what making and dropping the nested ItemSpaces of a point takes, what waits for the
  garbage collector, and what a nested cap of 10 saves. Section 10.7 has 28 µs for making
  and dropping one ItemSpace of `Projection` of `BasicTerm_SC`, against 0.6 µs for a
  reuse.
- From G3: `ClassInfo.cap_root` of a class is the nearest capped class above it, and the
  types of the fields of a handle of a Space below follow from it. A class of handles
  below a capped Space is an extension class only where the class above has one too
  (`handle_name`). What a capped Space below a capped Space needs of them was not looked
  at.

**For the maintainer to decide.** Decision 53 is written into this note as it was given.
These are the points where it leaves a choice, or where the note takes one reading of it.
The first is decided since, and the other four are open.

1. **A nested Space that has a cap, when the ItemSpace above is reused.** Decided: its
   objects are dropped too, as "every parameterized Space in its tree" says. The
   maintainer confirmed it when asked, on 2027-01-02 (decision 53, and the four
   combinations of section 5.10). That is what makes step 4 unnecessary. A nested cap
   reuses objects within one outer point only: `TradLife_A_EX1` with a nested cap of 10
   makes 10 nested objects for each point, 121 objects of the class over 12 points on the
   prototype, where it made 1,921 without a nested cap, and would make 11 if a nested
   Space that has a cap kept its objects. Keeping them there would bring back step 4 and
   a place for the objects that wait.
2. **Until H3**, two things that H3 puts right. Both are proposed as limits that the
   docstring states, since H1 to H3 reach `main` together:
   - A parameterized child Space that is read from a handle is the Space object itself.
     The alternative is an error until H3.
   - A call that enters at a nested ItemSpace is not protected against a reuse above it
     (section 5.10). The error of the first point would close this path too, because a
     script then has no way to a nested ItemSpace but through the Cells of the outer one.
3. **The garbage.** Proposed: the documentation only, as section 5.10 has it. The
   alternative is that step 3 frees what it drops at once, by the method of section
   10.20. It is 20 lines, and on the prototype nothing was left waiting: 0.8 MB for 149
   MB after 60 points. Decision 41 took that method out for `del`. Its drawback there
   was that a reference which a script kept could no longer calculate. Under an outer
   cap such a reference gives a wrong value without it, and raises from H3 on, so the
   drawback weighs less here. A Reference into the same tree would still hold its
   objects until the collector runs (section 10.20). Its time was not measured.
4. **The branch.** Proposed, as for phases D, E and G (decision 44): H1 to H3 go into
   `feature/item-cap-h` of modelx, which then goes into `main` as one pull request. To
   decide when the pull request of H1 is opened.
5. **Section 10.** Sections 10.8 and 10.17 to 10.19 are left as they were written. They
   record runs in which the objects of nested ItemSpaces were kept. Section 10.23 is new.
   Whether the older ones should say at their head that decision 53 came after them.

### 12.11 Not in this plan

Each is a task of its own.

- A cap that can change between runs: fumitoh/modelx#307.
- A Reference that can be assigned after a run: fumitoh/modelx#304, which needs a way to
  clear the values of an exported model, fumitoh/modelx#116.
- Organizing the prefixes and the fixed names: fumitoh/modelx#308 (see phase B).
- Assigning a Reference of the model in an exported model: fumitoh/modelx#305.
- The References of a nested Space to its enclosing Space, in modelx itself:
  fumitoh/modelx#297.
- A macro named `mx_model`: fumitoh/modelx#306.
- `x in Space` and `list(Space)` that never end: fumitoh/modelx-cython#70.
- A parameterized Space that the sample script never asks for, which cannot be used in the
  compiled model: fumitoh/modelx-cython#78.
- A Cells that is called with a keyword argument somewhere in the model, which gets no C
  method: fumitoh/modelx-cython#81. Every call of it goes through Python, that of a handle
  included.
- A `**` that has a local variable for an operand, which stops the build where its result
  is compared: `DIA_US_SEC` and `VUL_US_SEC` of lifelib (section 12.7).
  fumitoh/modelx-cython#63 describes an inference through local assignments.
- A message from `mx2cy` for a package that an older modelx exported. It stops with
  `KeyError: '_self'` on an export of modelx v0.33.0 or earlier. The lower bound on modelx
  keeps a user from it only where the package was exported by the modelx that is
  installed (section 12.8, F2). No issue is open for it.
- A new audit of `devnotes/002-DependentPackages.md`, whose snapshot is of 2026-07-19. Its
  paragraph on `__slots__` is out of date since modelx-cython v0.1.0, and the couplings of
  locked Spaces are not in it: the marker `_self._mx_lock`, the field `_mx_lock` of
  `_mx_sys.pxd`, and the bodies that modelx-cython regenerates. No issue is open for it.
- A Reference into the same ItemSpace that is read from a handle as a handle:
  fumitoh/modelx#347 (decision 52). Its code is on a branch, with its tests (section 12.9,
  G2). The compiled model needs nothing more since G3: an export of that branch compiles,
  and its compiled handles give handles for those References.
- The function that names a memoryview type in the `.pxd` files of a translated model,
  which works around a bug in Cython, cython/cython#8330 (section 12.9, G3). It can go
  when every version of Cython that modelx-cython supports keeps the `.pxd` files that it
  loads under their full names. No issue is open for it in modelx-cython.
- A check in mx2cy that the attributes of a class of handles are the ones that it
  declares: fumitoh/modelx-cython#87. Without it, a change of those names on the modelx
  side alone gives a compiled model in which a child Space that is read from a handle is
  the object itself, with no error (section 12.9, G3, and
  `devnotes/002-DependentPackages.md`).
- An exported model that fails at its first ItemSpace when a Reference of a parameterized
  Space refers to a deleted object, or is given a plain value before a run:
  fumitoh/modelx#349.
- `del` that frees the ItemSpace at once (section 8.1), taken out by decision 41. It is 20
  lines, but a reference that a script kept to a deleted ItemSpace could no longer
  calculate through `_space` or `_parent` (section 10.20). Without it the garbage collector
  still frees the ItemSpace, at its next run. No issue is open for it. Decision 53 gives
  it a second use: step 3 could free the nested ItemSpaces that it drops in the same way,
  which left nothing for the collector on the prototype (section 10.23). That is open
  point 3 of section 12.10.
- No cache for a Cells with a single caller (section 8.2), taken out by decision 41. Not
  built, and estimated at 100 to 150 lines (section 10.20). No issue is open for it.
