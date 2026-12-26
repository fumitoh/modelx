"""Compare fresh Fast and disk export portfolios on lifelib 0.17.6.

Run from the checkout with PYTHONPATH=. and one BLAS thread. Examples::

    python benchmarks/bench_execution.py VA_US_SEC --repeats 6
    python benchmarks/bench_execution.py --catalog --repeats 1
    python3.14t -X gil=0 benchmarks/bench_execution.py --workers 4

The catalog contains original policy keys, SHA-256 digests and value counts
from stock export. The default four portfolios replicate rows for timing.
"""
import argparse
import csv
import gc
import hashlib
import importlib
import json
import platform
import os
import subprocess
import shutil
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from statistics import median
from time import perf_counter, process_time

import lifelib
import modelx as mx
import numpy as np
import pandas as pd
from modelx.export.fast import _shared_spaces

COPIES = {"MYGA_US_SEC": 3, "ULSG_US_SEC": 4, "VA_US_SEC": 1, "Term_UK_SEC": 3}
gil_enabled = getattr(sys, "_is_gil_enabled", lambda: True)


def inputs(root, name, copies, reference=None):
    lib = Path(lifelib.__file__).parent / "libraries"
    src = next(lib.glob("*/products/*/" + name))
    shutil.copytree(src, root / name)
    for path in src.parent.glob("*.csv"):
        shutil.copyfile(path, root / path.name)

    if reference:
        return reference["keys"]

    def replicate(filename, stride=None):
        path = root / filename
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        if stride is None:
            stride = len(rows)
            assert [int(row["point_id"]) for row in rows] == list(range(1, stride + 1))
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            for i in range(copies):
                for row in rows:
                    point = dict(row, point_id=int(row["point_id"]) + i * stride)
                    if "policy_id" in point:
                        point["policy_id"] += "-rep" + str(i)
                    writer.writerow(point)
        return stride

    size = replicate("model_point_table_sec.csv")
    if name == "Term_UK_SEC":
        replicate("wop_pipeline_sec.csv", size)  # Keep each point's waiver history.
    return range(size * copies)


def checksum(rows, keys=None):
    h = hashlib.sha256()
    for i, reports in zip(range(len(rows)) if keys is None else keys, rows, strict=True):
        for frame in reports:
            values = frame.to_numpy(dtype="<f8")
            assert values.size and np.isfinite(values).all()
            meta = (i, values.shape, frame.columns.tolist(), frame.index.tolist(),
                    frame.columns.names, frame.index.names, frame.dtypes.astype(str).tolist())
            h.update(repr(meta).encode())
            h.update(values.tobytes())
    return h.hexdigest()


def batch(view, keys, pool):
    projection = view.Projection

    def calculate(key):
        return (projection[key].result_cf(),)

    gc.collect()
    started = perf_counter()
    cpu = process_time()
    rows = list(map(calculate, keys) if pool is None else pool.map(calculate, keys))
    for key in keys:
        del projection[key]
    cpu_ms = 1000 * (process_time() - cpu)
    elapsed = 1000 * (perf_counter() - started)
    gc.collect()
    timing = dict(wall_ms=elapsed, cpu_ms=cpu_ms, with_gc_ms=1000 * (perf_counter() - started))
    return (checksum(rows, keys), sum(row[0].size for row in rows)), timing


def lock_paths(view):
    def path(space):
        names = []
        while space._parent is not None:
            names.append(space._name)
            space = space._parent
        return '.'.join(reversed(names))

    return sorted(path(s) for s in view._mx_walk(skip_self=True) if hasattr(s, '_mx_lock'))


def compare(name, args, reference):
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        keys = list(inputs(root, name, COPIES.get(name), reference))
        pkg = '_bench_' + name
        sys.path.insert(0, str(root))
        stack.callback(sys.path.remove, str(root))
        views, activation, samples = {}, {}, []
        order = ['fast', 'export'] if args.fast_first else ['export', 'fast']
        for engine in order:
            with closing(mx.read_model(root / name)) as model:
                locks = sorted(s.split('.', 1)[1] for s in _shared_spaces(model))
                gc.collect()
                start = perf_counter()
                if engine == 'fast':
                    view = stack.enter_context(model.execution('fast'))
                else:
                    model.export(root / pkg, locked_spaces=locks)
                    view = importlib.import_module(pkg).mx_model
                activation[engine] = 1000 * (perf_counter() - start)
                assert lock_paths(view) == locks
                views[engine] = view
                if engine == 'fast':
                    start = perf_counter()
                    with model.execution('fast'):
                        activation['reentry'] = 1000 * (perf_counter() - start)
                else:
                    for module in tuple(sys.modules):
                        if module == pkg or module.startswith(pkg + '.'):
                            stack.callback(sys.modules.pop, module, None)

        pool = stack.enter_context(ThreadPoolExecutor(args.workers)) if args.workers > 1 else None
        expected = (reference['digest'], reference['values']) if reference else None
        for iteration in range(args.repeats + 1):
            sample = {}
            for engine in order:
                result, sample[engine] = batch(views[engine], keys, pool)
                if expected is None:
                    expected = result
                if result != expected:
                    raise AssertionError((name, engine, result, expected))
            if iteration:
                samples.append(sample)
                order.reverse()
        if gil_enabled() and args.workers > 1:
            raise RuntimeError('parallel runs require the GIL to stay disabled')
        plans = [type(s)._mx_plan for s in views['fast']._mx_walk(skip_self=True)]
        return dict(product=name, points=len(keys), digest=expected[0], values=expected[1],
                    direct=sum(len(plan.specs) for plan in plans),
                    cells=sum(len(type(s)._mx_cell_names)
                              for s in views['fast']._mx_walk(skip_self=True)),
                    catalog=bool(reference), workers=args.workers, locks=locks,
                    activation_ms=activation, samples=samples,
                    paired_ratio=median(r['fast']['wall_ms'] / r['export']['wall_ms']
                                        for r in samples),
                    python=platform.python_version(), gil=gil_enabled(),
                    numpy=np.__version__, pandas=pd.__version__, lifelib=lifelib.__version__,
                    cpus=sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None,
                    revision=args.revision)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('products', nargs='*')
    parser.add_argument('--catalog', action='store_true')
    parser.add_argument('--fast-first', action='store_true')
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--repeats', type=int, default=6)
    args = parser.parse_args()
    if not __debug__ or lifelib.__version__ != '0.17.6':
        parser.error('enable assertions and install lifelib==0.17.6')
    if min(args.repeats, args.workers) <= 0 or (args.workers > 1 and gil_enabled()):
        parser.error('use positive counts and disable the GIL for parallel measurements')
    repo = Path(__file__).resolve().parents[1]
    args.revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True).strip()
    if subprocess.check_output(['git', 'status', '--porcelain'], cwd=repo):
        args.revision += '-dirty'
    catalog = {}
    if args.catalog:
        with Path(__file__).with_name('lifelib-0.17.6.jsonl').open() as rows:
            catalog = {r['name']: r for r in map(json.loads, rows)}
    available = catalog or COPIES
    if set(args.products) - available.keys():
        parser.error('unknown product for this portfolio')
    for product in args.products or available:
        print(json.dumps(compare(product, args, catalog.get(product))), flush=True)
