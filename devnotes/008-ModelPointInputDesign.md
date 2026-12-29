# Model points as a typed columnar input

Design record of a session with the maintainer, 2026-11-29 to 2026-12-05. Self-contained.

**Status:** a proposal. The maintainer has not confirmed it, and nothing is implemented in
modelx or in modelx-cython. It was tried only by assigning a stand-in object over a Reference
of a compiled model (section 4).

**Repos at the time:** modelx `fec516d` (`main`, 0.34.0 in development), modelx-cython
`d22426f` (`main`), lifelib 0.17.5.
**Interpreter:** CPython 3.13.18 with Cython 3.3.2, numpy 2.5.3, pandas 3.0.5 and pyarrow
26.0.1. Linux only.
**Origin:** fumitoh/modelx#276.
**Companion note:** `devnotes/007-ItemSpaceCapDesign.md`, on the ItemSpaces kept per model
point. The two are independent: either can be done without the other.

---

## 1. Why

A run over many model points has two memory problems. The ItemSpace kept per model point is the
subject of the companion note. This note is about the other one: **the whole model point table
is loaded before the run.**

What happens today:

- **In modelx** the table is a `PandasData`: a DataFrame read from an Excel or CSV file when
  the model is read (`modelx/io/pandasio.py`; no other file type is supported).
- **In the exported package** every bundled file is parsed when the package is imported,
  because the generated module creates the model object at import
  (`BaseModel._mx_load_io` in `modelx/export/_mx_sys.py`). The file is read whole with
  `pd.read_excel` or `pd.read_csv` (`MiniPandasData._read_pandas`).
- **The formulas then take columns out of it.** In lifelib `BasicTerm_SC`:

```python
# Data
def age_at_entry():
    return model_point_table["age_at_entry"].to_numpy(dtype="int64")

# Projection[idx]
def age_at_entry():
    return data.age_at_entry()[idx]
```

So the DataFrame is a middleman, and each attribute Cells of `Data` holds an array as long as
the table. That array shares its memory with the DataFrame when the column already has the
requested type, and is an extra copy when it does not.

What that costs:

| | Memory |
| --- | ---: |
| A table of 2,000,000 rows and 20 columns as a DataFrame | 620 to 777 MB |
| One `int64` or `float64` attribute of 100,000,000 model points | 763 MB |

## 2. The proposal

The model never needs the model point table as a table. It asks for a column as an array and
reads elements from it. The proposal is an IOSpec for which `table["age_at_entry"]` returns a
typed array: a plain array of one numeric type. The formulas of a model shaped like
`BasicTerm_SC` stay as they are; only where the numbers come from changes.

There are two ways to supply the array.

### 2.1 Memory-mapped

Memory mapping asks the operating system to make a file look like an array without reading it:

```python
arr = np.load("age_at_entry.npy", mmap_mode="r")   # returns at once, reads only the header
arr[1_234_567]                                      # the system reads just that part of the file
```

- `arr` behaves like an array of the full length. The process holds only the parts it has
  touched, and the system can drop them when memory is short, so the table can be larger than
  the machine's memory.
- The file has to store the numbers in raw binary, as they sit in memory. `.npy` and
  uncompressed Arrow files do. Excel, CSV and Parquet files do not, so such a table is
  converted once.
- **The compiled code works unchanged.** mx2cy already compiles `data.age_at_entry()[idx]` as
  a read from a block of `int64` values, declared `const`, and a read-only mapped array is such
  a block.

Conditions:

- **Only single-element reads stay out of memory.** A type conversion (asking for `int64` from
  a column stored as `int32`) or a formula on the whole column (`age_at_entry() // 5`) creates
  a real array of the full length. So the file must store each column in the type the model
  asks for, and attributes derived from others must be calculated per model point.
- **What has been read stays in memory as file cache** until the system wants the memory back.
  A run that releases each part once it is processed (`madvise`) stays flat (section 5).

This is the way that suits a model that calculates one model point at a time, and it needs
nothing beyond the IOSpec.

### 2.2 Read in chunks

The table is read a chunk at a time, for example 100,000 rows:

1. Load rows 0 to 99,999 as arrays.
2. Run the model on them and add the results to the totals.
3. Throw away those arrays and everything calculated from them.
4. Repeat with the next 100,000 rows.

- The memory in use is one chunk, whatever the length of the file.
- Within a chunk, `idx` counts from the start of the chunk.
- Only the columns that the formulas read need loading.

It is needed in two cases:

- **A file that cannot be mapped**, such as Parquet or CSV, when converting it is not wanted.
- **A vectorized model**, such as lifelib `BasicTerm_M`. It has no `Projection[idx]`: each
  Cells calculates all model points at once, so every array it holds is as long as the table.
  For 2,000,000 model points and 241 time steps, one Cells of `t` holds 2,000,000 × 241 × 8
  bytes, about 3.9 GB; with chunks of 100,000 it holds about 190 MB. Mapping the input does
  not help there, because the memory is in the calculated arrays.

It needs one thing that mapping does not: when the chunk moves on, every value calculated from
the old chunk has to be cleared. The exported model has no dependency tracking, so it has to
be told which Cells those are. That is open (section 6). In live modelx, assigning a new
DataFrame to the Reference already clears what depends on it.

### 2.3 Strings

Columns of strings are stored as integer codes. That keeps them in the same typed form as the
other columns, and it lets mx2cy type them: `sex()` is a Python object in the compiled
`BasicTerm_SC` today.

### 2.4 What the exported model needs besides the IOSpec

- **Not to parse the bundled files at import.**
- **A way to bind the input for a run.** Today the model object is created, with its inputs,
  when the package is imported. In the prototype a stand-in object was assigned over
  `Data.model_point_table` after the import and before the first calculation. Values already
  calculated from the previous table are not cleared by that.

## 3. Where the code would go

An outline only; none of it was designed in detail.

| Place | Change |
| --- | --- |
| `modelx/io/` | An IOSpec and its IO class beside `PandasData` and `PandasIO`, and a method to create it on Model and UserSpace, as `new_pandas` is. |
| Serializer | The new IOSpec written and read like the others. |
| `modelx/export/exporter.py` | `DataManager.get_literal_ios` and `get_literal_specs` carry it into `_mx_io.py` as they do for `PandasData`. |
| `modelx/export/_mx_sys.py` | A class for it in `io_types` and `iospec_types` that opens the file without reading it; `_mx_load_io` no longer reads such inputs. |
| modelx-cython | Nothing for numeric mapped columns. Integer codes for strings get a C type like any other integer column. |

## 4. What was tried

The compiled `BasicTerm_SC` was run with its model point columns memory-mapped. The columns
were written once as one `.npy` file each, and this stand-in was assigned over the Reference:

```python
class Column:
    def __init__(self, name):
        self.name = name
    def to_numpy(self, dtype=None):
        return np.load(f"mp_cols/{self.name}.npy", mmap_mode="r")

class MappedTable:                              # stands in for the DataFrame
    def __getitem__(self, name):
        return Column(name)

from BasicTerm_SC_nomx_cy import mx_model as m
m.Data.model_point_table = MappedTable()        # before anything is calculated
```

No formula and no generated code was changed. With 1,000,000 model points (the 10,000 lifelib
points repeated) and one reused ItemSpace as in the companion note:

| | |
| --- | --- |
| Total | equal to the unmodified compiled model's to 3e-14 |
| Memory of the process's own | no growth during the run |
| File cache | +22.9 MB, the three columns that the formulas read |

## 5. Measurements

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

The last two rows show that the release has to be designed in. Left alone, the system keeps
what has been read until it needs the memory for something else.

The figures for a vectorized model in section 2.2 are arithmetic, not measurements.

## 6. Open and not tested

Open:

- The maintainer's confirmation of the proposal as a whole.
- How the proposal fits decision 28 of `devnotes/007-ItemSpaceCapDesign.md` (2026-12-11): a
  Reference of a Space of an exported or a compiled model may be assigned only before any
  run, before any Cells is calculated and before any ItemSpace is created. Binding the input
  after the import and before the first calculation (sections 2.4 and 4) is within that
  rule. Reading in chunks (section 2.2) assigns a new input after a run has begun, which the
  rule does not allow for now; fumitoh/modelx#304 is about allowing it, and it needs the
  clearing that section 2.2 already lists as open (fumitoh/modelx#116).
- The API and its names, and the file format or formats (`.npy` per column, Arrow).
- How an input is bound to an exported model for a run (section 2.4).
- For chunks: how the exported model knows which Cells to clear when the chunk moves on, and
  how a model point is identified when `idx` counts within the chunk.
- How formulas compare a string column stored as codes, where they compare strings today.
- Whether a model that reads a row at a time, as lifelib `BasicTerm_S` does with
  `model_point_table.loc[point_id]`, is supported or has to be reshaped to columns first.

Not tested:

- Anything on Windows or macOS. All figures are from Linux, and `madvise` is not available on
  Windows.
- A run in chunks from start to end, and a vectorized model.
- An Arrow file with the compiled model. The compiled run used `.npy` files; the Arrow figure
  in section 5 is from reading the file directly.
- String columns under either way.
- Live modelx.
