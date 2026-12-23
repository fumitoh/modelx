import importlib
import sys


def import_export(model, root, pkg, **kwargs):
    """Export a new package and import it without reusing an old model."""
    model.export(root / pkg, **kwargs)
    sys.path.insert(0, str(root))
    try:
        for name in tuple(sys.modules):
            if name == pkg or name.startswith(pkg + '.'):
                del sys.modules[name]
        return importlib.import_module(pkg)
    finally:
        sys.path.pop(0)


def macro_namespace(backend, view, package):
    """Macros live on the exported package or on the Fast view."""
    return sys.modules[package] if backend == "export" else view
