import importlib
import sys

import modelx as mx
import pytest


def _export_and_import(model, tmp_path, name, **kwargs):
    pkg_dir = tmp_path / name
    model.export(pkg_dir, **kwargs)
    sys.path.insert(0, str(tmp_path))
    try:
        mod = importlib.import_module(name)
        return mod.mx_model
    finally:
        sys.path.pop(0)
        for mod_name in list(sys.modules):
            if mod_name == name or mod_name.startswith(name + '.'):
                del sys.modules[mod_name]


@pytest.mark.parametrize('use_slots', [True, False])
def test_ref_to_deleted_cells_in_parameterized_space(tmp_path, use_slots):
    m = mx.new_model('DeadCells')
    try:
        p = m.new_space('P', formula='lambda i: None')
        p.new_cells('val', formula='lambda: 10 * i')
        p.new_cells('tmp', formula='lambda: 1')
        p.gone = p.tmp
        del p.tmp

        assert m.P[1].val() == 10
        mx_model = _export_and_import(m, tmp_path, f'dead_cells_{use_slots}', use_slots=use_slots)
        assert mx_model.P.gone is None
        assert mx_model.P[1].val() == 10
        assert mx_model.P[1].gone is None
    finally:
        m.close()


@pytest.mark.parametrize('use_slots', [True, False])
def test_ref_to_deleted_space_in_parameterized_space(tmp_path, use_slots):
    m = mx.new_model('DeadSpace')
    try:
        p = m.new_space('P', formula='lambda i: None')
        p.new_cells('val', formula='lambda: 10 * i')
        sub = p.new_space('Sub')
        p.lost = sub
        del p.Sub

        assert m.P[1].val() == 10
        mx_model = _export_and_import(m, tmp_path, f'dead_space_{use_slots}', use_slots=use_slots)
        assert mx_model.P.lost is None
        assert mx_model.P[1].val() == 10
        assert mx_model.P[1].lost is None
    finally:
        m.close()


@pytest.mark.parametrize('use_slots', [True, False])
def test_ref_to_itemspace_of_same_space(tmp_path, use_slots):
    m = mx.new_model('ItemSpaceRef')
    try:
        p = m.new_space('P', formula='lambda i: None')
        p.new_cells('val', formula='lambda: 10 * i')
        p.one = p[1]

        assert m.P[2].val() == 20
        mx_model = _export_and_import(m, tmp_path, f'item_ref_{use_slots}', use_slots=use_slots)
        assert mx_model.P.one is None
        assert mx_model.P[2].val() == 20
        assert mx_model.P[2].one is None
    finally:
        m.close()


@pytest.mark.parametrize('use_slots', [True, False])
def test_reassigned_relative_refs_before_itemspace_creation(tmp_path, use_slots):
    m = mx.new_model('ReassignedRefs')
    try:
        p = m.new_space('P', formula='lambda i: None')
        a = p.new_space('A')
        a.new_cells('f', formula='lambda: i + 1')
        p.new_cells('val', formula='lambda: 10 * i')
        p.short = a
        p.fn = a.f

        mx_model = _export_and_import(m, tmp_path, f'reassigned_{use_slots}', use_slots=use_slots)
        # Valid relative refs still resolve inside the ItemSpace when untouched
        assert mx_model.P[2].short is mx_model.P[2].A
        assert mx_model.P[2].fn() == 3

        # Plain values or non-Space bound methods assigned before creating an ItemSpace
        mx_model.P.short = 12345
        mx_model.P.fn = 'abc'.upper
        assert mx_model.P[3].val() == 30
        assert mx_model.P[3].short == 12345
        assert mx_model.P[3].fn() == 'ABC'

        mx_model.P.short = None
        mx_model.P.fn = None
        assert mx_model.P[4].short is None
        assert mx_model.P[4].fn is None
    finally:
        m.close()


@pytest.mark.parametrize('use_slots', [True, False])
def test_child_space_below_parameterized_space_deleted_and_reassigned_refs(tmp_path, use_slots):
    m = mx.new_model('ChildRefs')
    try:
        p = m.new_space('P', formula='lambda i: None')
        child = p.new_space('Child')
        target = child.new_space('Target')
        child.new_cells('val', formula='lambda: i + 5')
        child.new_cells('tmp', formula='lambda: 1')
        child.gone = child.tmp
        del child.tmp
        child.short = target

        mx_model = _export_and_import(m, tmp_path, f'child_refs_{use_slots}', use_slots=use_slots)
        mx_model.P.Child.short = 999
        assert mx_model.P[1].Child.val() == 6
        assert mx_model.P[1].Child.gone is None
        assert mx_model.P[1].Child.short == 999
    finally:
        m.close()
