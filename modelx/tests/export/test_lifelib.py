import importlib
import shutil
import sys
import math
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import modelx as mx
import pytest
from modelx.export.exporter import Exporter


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
def basiclife_and_savings(request, tmp_path_factory):
    import lifelib
    library, name, arg = request.param

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    model = mx.read_model(tmp / name)
    nomx_path = tmp_path_factory.mktemp('nomx_models')
    model.export(nomx_path / (name + '_nomx'))

    try:
        sys.path.insert(0, str(nomx_path))
        nomx = importlib.import_module((name + '_nomx')).mx_model
        yield model, nomx, arg
    finally:
        sys.path.pop(0)
        model.close()


def test_basiclife_and_savings(basiclife_and_savings):
    source, target, arg = basiclife_and_savings

    pd.testing.assert_frame_equal(
        source.Projection.result_pv(),
        target.Projection.result_pv())

    if arg:
        pd.testing.assert_frame_equal(
            source.Projection[arg].result_pv(),
            source.Projection[arg].result_pv()
        )


def test_appliedlife(tmp_path_factory):
    import lifelib
    library, name = 'appliedlife', 'IntegratedLife'

    work_dir = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, work_dir)

    model = mx.read_model(work_dir / name)
    model.export(work_dir / (name + '_nomx'))

    try:
        sys.path.insert(0, str(work_dir))
        nomx = importlib.import_module((name + '_nomx')).mx_model

        pd.testing.assert_frame_equal(
            model.Run[1].GMXB.result_pv(),
            nomx.Run[1].GMXB.result_pv()
        )

        pd.testing.assert_frame_equal(
            model.Run[1].GMXB.result_sample(),
            nomx.Run[1].GMXB.result_sample()
        )

    finally:
        sys.path.pop(0)
        model.close()


def test_annuallife(tmp_path_factory):
    import lifelib
    library, name = 'annuallife', 'TradLife_A_EX1'

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    model = mx.read_model(tmp / name)

    # Export next to the source model so that input.xlsx, which the model
    # reads from its parent directory at run time, is found by the exported
    # model as well. Remove a bundled copy of the exported model if any.
    nomx_dir = tmp / (name + '_nomx')
    shutil.rmtree(nomx_dir, ignore_errors=True)
    model.export(nomx_dir)

    try:
        sys.path.insert(0, str(tmp))
        nomx = importlib.import_module(name + '_nomx').mx_model
        for i in (0, 299):
            assert math.isclose(
                model.Projection[i].risk_margin(0),
                nomx.Projection[i].risk_margin(0)
            )
    finally:
        sys.path.pop(0)
        model.close()


def test_annuallife_threaded(tmp_path_factory):
    """TradLife_A with its shared Spaces locked, run from a thread pool.

    Every model point shares InputData, Economic, Assumptions, PolicyAttrs and
    CommTable, so those are locked; the workbook must be read once and the
    values must equal those of the modelx model.
    """
    import lifelib
    library, name = 'annuallife', 'TradLife_A'
    locked = ['InputData', 'Economic', 'Assumptions', 'PolicyAttrs',
              'CommTable']

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    model = mx.read_model(tmp / name)
    nomx_dir = tmp / (name + '_nomx')
    shutil.rmtree(nomx_dir, ignore_errors=True)
    model.export(nomx_dir, locked_spaces=locked)

    points = list(range(0, 300, 10))
    try:
        sys.path.insert(0, str(tmp))
        nomx = importlib.import_module(name + '_nomx').mx_model
        assert nomx.InputData._mx_lock is nomx._mx_lock

        loads = []
        cls = type(nomx.InputData)
        orig = cls._f_input_workbook

        def counted(self):
            loads.append(threading.get_ident())
            return orig(self)

        cls._f_input_workbook = counted

        def run(chunk):
            return {i: nomx.Projection[i].pv_net_cf(0) for i in chunk}

        results = {}
        with ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(run, points[k::4]) for k in range(4)]
            for f in futures:
                results.update(f.result(timeout=300))

        assert len(loads) == 1
        for i in points:
            assert math.isclose(model.Projection[i].pv_net_cf(0), results[i])
    finally:
        sys.path.pop(0)
        model.close()


def test_assets(tmp_path_factory):
    import lifelib
    library, name, arg = 'assets', 'BasicBonds', None

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    model = mx.read_model(tmp / name)
    nomx_path = tmp_path_factory.mktemp('nomx_models')
    model.export(nomx_path / (name + '_nomx'))

    try:
        sys.path.insert(0, str(nomx_path))
        nomx = importlib.import_module((name + '_nomx')).mx_model
        assert model.Bonds.market_values() == nomx.Bonds.market_values()
    finally:
        sys.path.pop(0)
        model.close()


def test_economic(tmp_path_factory):
    import lifelib
    library, name, arg = 'economic', 'BasicHullWhite', None

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    model = mx.read_model(tmp / name)
    nomx_path = tmp_path_factory.mktemp('nomx_models')
    model.export(nomx_path / (name + '_nomx'))

    try:
        sys.path.insert(0, str(nomx_path))
        nomx = importlib.import_module((name + '_nomx')).mx_model.HullWhite
        space = model.HullWhite
        for cells in ['mean_short_rate', 'mean_disc_factor', 'var_short_rate']:
            assert np.array_equal(getattr(nomx, cells)(),
                                  getattr(space, cells)(),
                                  equal_nan=True)
    finally:
        sys.path.pop(0)
        model.close()


def test_smithwilson(tmp_path_factory):
    import lifelib
    library, name, arg = 'smithwilson', 'model', None

    tmp = tmp_path_factory.mktemp('tmp') / library
    lifelib.create(library, tmp)

    model = mx.read_model(tmp / name)
    nomx_path = tmp_path_factory.mktemp('nomx_models')
    model.export(nomx_path / 'smithwilson_nomx')

    try:
        sys.path.insert(0, str(nomx_path))
        nomx = importlib.import_module('smithwilson_nomx').mx_model.SmithWilson
        space = model.SmithWilson
        for i in range(10, 101, 5):
            assert math.isclose(nomx.R(i), space.R[i])

    finally:
        sys.path.pop(0)
        model.close()

@pytest.fixture(scope="module")
def basicterm_sc(tmp_path_factory):
    import lifelib

    tmp = tmp_path_factory.mktemp('tmp') / 'basiclife'
    lifelib.create('basiclife', tmp)
    model = mx.read_model(tmp / 'BasicTerm_SC')
    yield model
    model.close()


@pytest.mark.parametrize('cap', [1, 10])
def test_basicterm_sc_item_cap(basicterm_sc, tmp_path, cap):
    """Under a cap the ItemSpaces are reused, and every value is the same.

    ``Projection`` is the one parameterized Space of the model, with a
    model point for each ItemSpace. The cap code is generated only with
    ``use_item_cap``, the option of ``Model.export`` that the Exporter
    takes. Under a cap ``Projection[point_id]`` is a handle, which has the
    object.
    """
    from test_locked_spaces import import_export

    plain = import_export(
        basicterm_sc, tmp_path, 'BasicTerm_SC_plain').mx_model.Projection
    package = import_export(
        basicterm_sc, tmp_path, 'BasicTerm_SC_cap%d' % cap,
        use_item_cap=True)
    capped = package.mx_model.Projection
    capped._mx_set_item_cap(cap)
    assert capped._mx_item_order == ('idx',)

    objects, handles = [], {}
    for point_id in range(1, 41):
        expected = plain[point_id]
        item = handles[point_id] = capped[point_id]
        assert type(item).__name__ == '_h_Projection'
        if all(item._mx_root is not obj for obj in objects):
            objects.append(item._mx_root)

        assert item.pv_net_cf() == expected.pv_net_cf()
        pd.testing.assert_frame_equal(item.result_pv(), expected.result_pv())
        pd.testing.assert_frame_equal(item.result_cf(), expected.result_cf())
        for t in (0, 1, 60, 120):
            assert item.pols_if(t) == expected.pols_if(t)
            assert item.net_cf(t) == expected.net_cf(t)

    # 40 model points in no more objects than the cap, where the model
    # without a cap keeps 40
    assert len(objects) == cap
    assert len(plain._mx_itemspaces) == 40
    assert not capped._mx_itemspaces

    # what the script kept of a model point that the cap has discarded
    # raises, where it would give the values of the point that has the
    # object now. What it kept of one that is held gives its values
    for point_id in range(1, 41):
        if point_id > 40 - cap:
            assert handles[point_id].pv_net_cf() == plain[point_id].pv_net_cf()
            continue
        with pytest.raises(package._mx_sys.ItemDiscardedError) as error:
            handles[point_id].pv_net_cf()
        assert str(error.value) == (
            'Projection[%d] is discarded: it was obtained before the cap or '
            '_mx_clear_items() discarded it, and can no longer be used'
            % point_id)

    # a model point that the cap has discarded is not calculated again:
    # the ordering check refuses it, and one that is held is still found
    with pytest.raises(package._mx_sys.ItemDiscardedError) as error:
        capped[1]
    assert str(error.value) == (
        'Projection[1] is discarded or was skipped: this thread has moved '
        'on to [40]')
    assert capped[40] is handles[40]
    assert capped[40]._mx_root is objects[(40 - 1) % cap]
    # without the check it is calculated again, to the same value
    capped._mx_set_item_order(False)
    assert capped[1].pv_net_cf() == plain[1].pv_net_cf()


@pytest.mark.parametrize('release', ['del', 'clear'])
def test_basicterm_sc_item_cap_release(basicterm_sc, tmp_path, release):
    """``del`` and ``_mx_clear_items()`` under a cap.

    ``del`` after each model point is what lifelib's run scripts do. Under
    a cap it does nothing, so the script runs unchanged and the cap holds
    its ten ItemSpaces. With ``_mx_clear_items()`` after every five
    points, the cap is never reached and each point has a new object.
    """
    from test_locked_spaces import import_export

    plain = import_export(
        basicterm_sc, tmp_path, 'BasicTerm_SC_plain').mx_model.Projection
    package = import_export(
        basicterm_sc, tmp_path, 'BasicTerm_SC_' + release, use_item_cap=True)
    capped = package.mx_model.Projection
    capped._mx_set_item_cap(10)

    objects = []
    for point_id in range(1, 41):
        expected = plain[point_id]
        item = capped[point_id]             # a handle, which has the object
        if all(item._mx_root is not obj for obj in objects):
            objects.append(item._mx_root)

        assert item.pv_net_cf() == expected.pv_net_cf()
        pd.testing.assert_frame_equal(item.result_pv(), expected.result_pv())
        for t in (0, 1, 60, 120):
            assert item.pols_if(t) == expected.pols_if(t)
            assert item.net_cf(t) == expected.net_cf(t)

        if release == 'del':
            del capped[point_id]
            assert item.pv_net_cf() == expected.pv_net_cf()     # still held
        elif point_id % 5 == 0:
            capped._mx_clear_items()
            with pytest.raises(package._mx_sys.ItemDiscardedError):
                item.pv_net_cf()

    assert len(objects) == (10 if release == 'del' else 40)
    assert not capped._mx_itemspaces
