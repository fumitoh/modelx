from inspect import getsource
from textwrap import dedent


def test_cacheless_cells(cache_sample, tmp_path, open_runtime, runtime_backend):

    output = dedent("""\
    def foo(_self, other, x):
        return other(x)
    """)

    m = cache_sample
    m.Base.foo.is_cached = False
    with open_runtime(m, tmp_path, "cache_sample_nomx") as nomx:
        assert nomx.Base.baz(2) == 4
        assert nomx.Sub.baz(2) == 4
        for space in (nomx.Base, nomx.Sub):
            calls = []
            space.foo(calls.append, 2)
            space.foo(calls.append, 2)
            assert calls == [2, 2]
            if runtime_backend == "export":
                assert dedent(getsource(space.foo)) == output


