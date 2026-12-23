from contextlib import contextmanager
import sys

import pytest

from export_helpers import import_export


@pytest.fixture
def bounded_python_recursion():
    # modelx raises the interpreter limit for its own depth-checked evaluator.
    # Export-style calls use the Python stack directly.
    previous = sys.getrecursionlimit()
    sys.setrecursionlimit(200)
    try:
        yield
    finally:
        sys.setrecursionlimit(previous)


@pytest.fixture(scope="session", params=["export", "fast"])
def runtime_backend(request):
    return request.param


@pytest.fixture(scope="session")
def open_runtime(runtime_backend):
    """Run behavioral assertions through the public API of either backend."""
    @contextmanager
    def open_model(model, root, package, *, use_slots=True, locked_spaces=None):
        if runtime_backend == "fast":
            with model.execution("fast", use_slots=use_slots) as view:
                yield view
        else:
            yield import_export(model, root, package, use_slots=use_slots,
                                locked_spaces=locked_spaces).mx_model

    return open_model
