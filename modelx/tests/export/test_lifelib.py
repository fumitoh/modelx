import shutil
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import numpy as np
import pandas as pd
import modelx as mx
import pytest


samples = [
    ['basiclife', 'BasicTerm_S', 1],
    ['basiclife', 'BasicTerm_M', None],
    ['basiclife', 'BasicTerm_SE', 1],
    ['basiclife', 'BasicTerm_ME', None],
    ['savings', 'CashValue_SE', 1],
    ['savings', 'CashValue_ME', None],
    ['savings', 'CashValue_ME_EX4', None]
]

@pytest.fixture(scope="session", params=samples)
def basiclife_and_savings(request, tmp_path_factory, open_runtime):
    import lifelib
    library, name, arg = request.param

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    with closing(mx.read_model(tmp / name)) as model:
        nomx_path = tmp_path_factory.mktemp('nomx_models')
        with open_runtime(model, nomx_path, name + '_nomx') as target:
            yield model, target, arg


def test_basiclife_and_savings(basiclife_and_savings):
    source, target, arg = basiclife_and_savings

    pd.testing.assert_frame_equal(
        source.Projection.result_pv(),
        target.Projection.result_pv())

    if arg:
        pd.testing.assert_frame_equal(
            source.Projection[arg].result_pv(),
            target.Projection[arg].result_pv()
        )


def test_appliedlife(tmp_path_factory, open_runtime):
    import lifelib
    library, name = 'appliedlife', 'IntegratedLife'

    work_dir = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, work_dir)

    with closing(mx.read_model(work_dir / name)) as model:
        with open_runtime(model, work_dir, name + '_nomx') as target:
            pd.testing.assert_frame_equal(
                model.Run[1].GMXB.result_pv(), target.Run[1].GMXB.result_pv())
            pd.testing.assert_frame_equal(
                model.Run[1].GMXB.result_sample(), target.Run[1].GMXB.result_sample())


def test_annuallife(tmp_path_factory, open_runtime):
    import lifelib
    library, name = 'annuallife', 'TradLife_A_EX1'

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    # Export next to the source so both paths can read input.xlsx from
    # their model path's parent. Remove a bundled export if present.
    shutil.rmtree(tmp / (name + '_nomx'), ignore_errors=True)
    with closing(mx.read_model(tmp / name)) as model:
        with open_runtime(model, tmp, name + '_nomx') as target:
            for i in (0, 299):
                assert math.isclose(model.Projection[i].risk_margin(0),
                                    target.Projection[i].risk_margin(0))


def test_annuallife_threaded(tmp_path_factory, monkeypatch, open_runtime):
    """TradLife_A with its shared Spaces locked, run from a thread pool.

    Every model point shares InputData, Economic, Assumptions, PolicyAttrs and
    CommTable, so those are locked; the workbook must be read once and the
    values must equal those of the modelx model.
    """
    import lifelib
    import openpyxl
    library, name = 'annuallife', 'TradLife_A'
    locked = ['InputData', 'Economic', 'Assumptions', 'PolicyAttrs',
              'CommTable']

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    shutil.rmtree(tmp / (name + '_nomx'), ignore_errors=True)

    points = list(range(0, 300, 10))

    def check(nomx):
        # Economic and CommTable are shared despite being parameterized.
        for helper in locked:
            assert getattr(nomx, helper)._mx_lock is nomx._mx_lock

        loads = []
        orig = openpyxl.load_workbook

        def counted(*args, **kwargs):
            loads.append(threading.get_ident())
            return orig(*args, **kwargs)

        def run(chunk):
            return {i: nomx.Projection[i].pv_net_cf(0) for i in chunk}

        results = {}
        with monkeypatch.context() as patch, ThreadPoolExecutor(4) as pool:
            patch.setattr(openpyxl, "load_workbook", counted)
            futures = [pool.submit(run, points[k::4]) for k in range(4)]
            for f in futures:
                results.update(f.result(timeout=300))

        assert len(loads) == 1
        for i in points:
            assert math.isclose(model.Projection[i].pv_net_cf(0), results[i])

    with closing(mx.read_model(tmp / name)) as model:
        with open_runtime(model, tmp, name + '_nomx', locked_spaces=locked) as target:
            check(target)


def test_assets(tmp_path_factory, open_runtime):
    import lifelib
    library, name = 'assets', 'BasicBonds'

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    with closing(mx.read_model(tmp / name)) as model:
        with open_runtime(model, tmp, name + '_nomx') as target:
            assert model.Bonds.market_values() == target.Bonds.market_values()


def test_economic(tmp_path_factory, open_runtime):
    import lifelib
    library, name = 'economic', 'BasicHullWhite'

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    with closing(mx.read_model(tmp / name)) as model:
        root = tmp_path_factory.mktemp('nomx_models')
        with open_runtime(model, root, name + '_nomx') as target:
            for cell in ['mean_short_rate', 'mean_disc_factor', 'var_short_rate']:
                assert np.array_equal(getattr(target.HullWhite, cell)(),
                                      getattr(model.HullWhite, cell)(),
                                      equal_nan=True)


def test_smithwilson(tmp_path_factory, open_runtime):
    import lifelib
    library, name = 'smithwilson', 'model'

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    with closing(mx.read_model(tmp / name)) as model:
        root = tmp_path_factory.mktemp('nomx_models')
        with open_runtime(model, root, 'smithwilson_nomx') as target:
            for i in range(10, 101, 5):
                assert math.isclose(target.SmithWilson.R(i), model.SmithWilson.R[i])
