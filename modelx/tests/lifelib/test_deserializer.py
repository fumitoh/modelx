import pathlib
import tokenize
import pytest
from modelx.serialize import deserializer
from modelx.serialize.serializer_6 import SourceStructure
from modelx.serialize.ziputil import read_str_utf8
import asttokens


def get_statmetns_atok(path):
    txt = pathlib.Path(path).read_text(encoding='utf-8')
    atok = asttokens.ASTTokens(txt, parse=True)
    return list(atok.get_text(stmt) for stmt in atok.tree.body)


def test_compare_statements_agains_asttokens_using_lifelib():
    import lifelib

    lib_dir = pathlib.Path(lifelib.__file__).parent / 'libraries'
    file_count = 0

    for path_ in lib_dir.rglob('__init__.py'):
        print(path_)
        srcstruct = SourceStructure(read_str_utf8(path_))
        file_count += 1
        for t, a in zip(deserializer.get_statement_tokens(path_), get_statmetns_atok(path_)):
            # serializer_8 writes a comment after a Reference to an IOSpec,
            # which get_statement_tokens keeps and asttokens leaves out.
            # Strip it only where RefAssignParser does: in REFDEFS.
            if t.section == "REFDEFS":
                while t[-1].type in (tokenize.COMMENT, tokenize.NL):
                    t.pop()
            assert t.str_ == a
            assert srcstruct.get_section(t.lineno[0]) == t.section

    assert file_count > 30
