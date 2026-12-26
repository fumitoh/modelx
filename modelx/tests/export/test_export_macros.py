from contextlib import closing
import pytest
import modelx as mx
from export_helpers import macro_namespace


@pytest.fixture
def macro_model():
    """Create a model with macros for testing"""
    m = mx.new_model('MacroTestModel')
    
    @mx.defmacro
    def get_model_name():
        return mx_model._name
    
    @mx.defmacro
    def add_numbers(a, b):
        return a + b
    
    @mx.defmacro
    def call_other_macro():
        return get_model_name() + "_suffix"
    
    yield m
    m.close()


def test_export_macros_creates_file(macro_model, tmp_path):
    """Test that exporting model with macros creates _mx_macros.py"""
    export_path = tmp_path / 'exported_model'
    macro_model.export(export_path)
    
    # Check that _mx_macros.py exists
    macro_file = export_path / '_mx_macros.py'
    assert macro_file.exists()


def test_export_macros_file_content(macro_model, tmp_path):
    """Test that _mx_macros.py contains the macro definitions"""
    export_path = tmp_path / 'exported_model'
    macro_model.export(export_path)
    
    macro_file = export_path / '_mx_macros.py'
    content = macro_file.read_text()
    
    # Check imports
    assert 'from ._mx_model import' in content
    assert 'mx_model' in content
    assert 'MacroTestModel' in content
    
    # Check macro definitions
    assert 'def get_model_name()' in content
    assert 'def add_numbers(a, b)' in content
    assert 'def call_other_macro()' in content


def test_export_macros_in_init(macro_model, tmp_path):
    """Test that __init__.py imports macros"""
    export_path = tmp_path / 'exported_model'
    macro_model.export(export_path)
    
    init_file = export_path / '__init__.py'
    content = init_file.read_text()
    
    # Check that macros are imported
    assert 'from ._mx_macros import' in content
    assert 'get_model_name' in content
    assert 'add_numbers' in content
    assert 'call_other_macro' in content


def test_export_macros_executable(macro_model, tmp_path, open_runtime, runtime_backend):
    with open_runtime(macro_model, tmp_path, 'exported_model') as view:
        macros = macro_namespace(runtime_backend, view, 'exported_model')
        assert macros.get_model_name() == 'MacroTestModel'
        assert macros.add_numbers(3, 4) == 7
        assert macros.call_other_macro() == 'MacroTestModel_suffix'


def test_export_model_without_macros(tmp_path):
    """Test that exporting model without macros doesn't create _mx_macros.py"""
    m = mx.new_model('NoMacros')
    export_path = tmp_path / 'exported_no_macros'
    m.export(export_path)
    
    # Check that _mx_macros.py does NOT exist
    macro_file = export_path / '_mx_macros.py'
    assert not macro_file.exists()
    
    # Check that __init__.py doesn't import macros
    init_file = export_path / '__init__.py'
    content = init_file.read_text()
    assert '_mx_macros' not in content
    
    m.close()


def test_export_macros_with_kwargs(tmp_path, open_runtime, runtime_backend):
    with closing(mx.new_model('KwargsModel')) as m:
        @mx.defmacro
        def greet(name, greeting="Hello"):
            return f"{greeting}, {name}!"

        with open_runtime(m, tmp_path, 'exported_kwargs') as view:
            macros = macro_namespace(runtime_backend, view, 'exported_kwargs')
            assert macros.greet("World") == "Hello, World!"
            assert macros.greet("World", greeting="Hi") == "Hi, World!"


def test_export_macro_access_model(tmp_path, open_runtime, runtime_backend):
    with closing(mx.new_model('AccessModel')) as m:
        s = m.new_space('TestSpace')

        @mx.defcells(space=s)
        def foo(x):
            return x * 2

        @mx.defmacro
        def use_model():
            return mx_model.TestSpace.foo(5)

        with open_runtime(m, tmp_path, 'exported_access') as view:
            macros = macro_namespace(runtime_backend, view, 'exported_access')
            assert macros.use_model() == 10
            assert view.TestSpace.foo(5) == 10


def test_macro_named_path(tmp_path, open_runtime, runtime_backend):
    with closing(mx.new_model('PathMacro')) as model:
        model.new_macro('path', 'def path():\n    return mx_model.path')
        with open_runtime(model, tmp_path, 'PathMacroExport') as view:
            macro = (macro_namespace(runtime_backend, view, 'PathMacroExport').path
                     if runtime_backend == 'export' else view._mx_macros['path'])
            assert macro() == view.path
