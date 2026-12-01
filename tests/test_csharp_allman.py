"""C# annotator: Allman-style braces and multi-line type headers (issue #119)."""

import pytest

from token_savior.csharp_annotator import annotate_csharp


def _cls(meta, name):
    found = [c for c in meta.classes if c.name == name]
    assert len(found) == 1, f"{name} not found in {[c.name for c in meta.classes]}"
    return found[0]


def _fn(meta, qname):
    found = [f for f in meta.functions if f.qualified_name == qname]
    assert len(found) == 1, f"{qname} not in {[f.qualified_name for f in meta.functions]}"
    return found[0]


ISSUE_ALLMAN = "namespace N;\npublic class Foo\n{\n    public int Bar(int x)\n    {\n        return x;\n    }\n}\n"
ISSUE_KR = "namespace N;\npublic class Foo {\n    public int Bar(int x) {\n        return x;\n    }\n}\n"


def test_issue_repro_allman_and_kr_agree():
    a = annotate_csharp(ISSUE_ALLMAN)
    k = annotate_csharp(ISSUE_KR)
    for m in (a, k):
        assert [c.name for c in m.classes] == ["Foo"]
        assert _fn(m, "Foo.Bar").parent_class == "Foo"
        assert [x.name for x in _cls(m, "Foo").methods] == ["Bar"]
    assert (_cls(a, "Foo").line_range.start, _cls(a, "Foo").line_range.end) == (2, 8)
    assert (_fn(a, "Foo.Bar").line_range.start, _fn(a, "Foo.Bar").line_range.end) == (4, 7)


@pytest.mark.parametrize("kind", ["class", "struct", "interface", "record", "record struct", "record class"])
def test_allman_type_kinds(kind):
    src = f"public {kind} T\n{{\n    void M();\n}}\n"
    m = annotate_csharp(src)
    t = _cls(m, "T")
    assert (t.line_range.start, t.line_range.end) == (1, 4)
    assert _fn(m, "T.M").parent_class == "T"


def test_allman_enum():
    m = annotate_csharp("public enum Color : byte\n{\n    Red,\n    Green\n}\n")
    c = _cls(m, "Color")
    assert (c.line_range.start, c.line_range.end) == (1, 5)
    assert m.functions == []


def test_multiline_base_list_and_where_clauses():
    src = (
        "public class Repo<T, U>\n"
        "    : BaseRepo<T>,\n"
        "      IRepo<T>\n"
        "    where T : class, new()\n"
        "    where U : struct\n"
        "{\n"
        "    public T Get(int id)\n"
        "    {\n"
        "        return default;\n"
        "    }\n"
        "}\n"
    )
    m = annotate_csharp(src)
    c = _cls(m, "Repo")
    assert c.base_classes == ["BaseRepo", "IRepo"]
    assert (c.line_range.start, c.line_range.end) == (1, 11)
    assert _fn(m, "Repo.Get").line_range.start == 7


def test_where_clause_only_on_next_line_with_brace():
    src = "public class G<T>\n    where T : new()\n{\n    public void M() { }\n}\n"
    m = annotate_csharp(src)
    assert (_cls(m, "G").line_range.start, _cls(m, "G").line_range.end) == (1, 5)
    assert _fn(m, "G.M").parent_class == "G"


def test_attribute_same_line_and_comment_before_brace():
    src = "[Serializable] public class A // trailing comment\n{\n    public void M() { }\n}\n"
    m = annotate_csharp(src)
    assert _cls(m, "A").line_range.end == 4
    assert _fn(m, "A.M").parent_class == "A"


def test_positional_records():
    src = (
        "public record Pt(int X, int Y);\n"
        "public record PrintRequest(\n"
        "    string? PrinterIp,\n"
        "    int Port,\n"
        "    Dictionary<string, int> Opts = null)\n"
        "{\n"
        "    public int Sum() => Port;\n"
        "}\n"
        "public record Derived(int Z) : Pt(1, 2);\n"
    )
    m = annotate_csharp(src)
    pt = _cls(m, "Pt")
    assert (pt.line_range.start, pt.line_range.end) == (1, 1)
    pr = _cls(m, "PrintRequest")
    assert (pr.line_range.start, pr.line_range.end) == (2, 8)
    assert _fn(m, "PrintRequest.Sum").parent_class == "PrintRequest"
    d = _cls(m, "Derived")
    assert (d.line_range.start, d.line_range.end) == (9, 9)
    assert d.base_classes == ["Pt"]


def test_file_scoped_namespace_and_block_namespace_allman():
    src = (
        "namespace A.B\n{\n    public class X\n    {\n        public void M()\n        {\n        }\n    }\n}\n"
    )
    m = annotate_csharp(src)
    assert (_cls(m, "X").line_range.start, _cls(m, "X").line_range.end) == (3, 8)
    assert _fn(m, "X.M").line_range.start == 5


def test_nested_types_do_not_leak_methods():
    src = (
        "public class Outer\n"
        "{\n"
        "    public void A()\n"
        "    {\n"
        "    }\n"
        "    private class Inner\n"
        "    {\n"
        "        public void Hidden()\n"
        "        {\n"
        "        }\n"
        "    }\n"
        "    public void B()\n"
        "    {\n"
        "    }\n"
        "}\n"
    )
    m = annotate_csharp(src)
    o = _cls(m, "Outer")
    assert (o.line_range.start, o.line_range.end) == (1, 15)
    assert [x.name for x in o.methods] == ["A", "B"]
    assert all(f.parent_class == "Outer" for f in m.functions)
    assert _fn(m, "Outer.B").line_range.start == 12


def test_comments_and_strings_do_not_create_types():
    src = (
        "public class Real\n"
        "{\n"
        "    // class Fake\n"
        "    // {\n"
        "    /* struct Nope\n"
        "       {  */\n"
        "    public string S = \"class Str {\";\n"
        "    public void M() { }\n"
        "}\n"
    )
    m = annotate_csharp(src)
    assert [c.name for c in m.classes] == ["Real"]


def test_class_word_in_statement_is_not_a_type():
    src = "public class R\n{\n    public void M()\n    {\n        var t = typeof(class);\n    }\n}\n"
    m = annotate_csharp(src)
    assert [c.name for c in m.classes] == ["R"]


def test_two_allman_classes_in_one_file():
    src = (
        "public class A\n{\n    public void X()\n    {\n    }\n}\n\n"
        "public interface IB\n{\n    void Y();\n}\n"
    )
    m = annotate_csharp(src)
    assert _fn(m, "A.X").parent_class == "A"
    assert _fn(m, "IB.Y").parent_class == "IB"
    assert (_cls(m, "IB").line_range.start, _cls(m, "IB").line_range.end) == (8, 11)


# --- methods -------------------------------------------------------------


def test_method_with_multiline_parameters_allman():
    src = (
        "public class C\n{\n"
        "    public void M(\n        int a,\n        int b,\n        int c,\n        int d)\n"
        "    {\n        var x = 1;\n    }\n"
        "    public void N() { }\n}\n"
    )
    m = annotate_csharp(src)
    mm = _fn(m, "C.M")
    assert (mm.line_range.start, mm.line_range.end) == (3, 10)
    assert mm.parameters == ["a", "b", "c", "d"]
    assert _fn(m, "C.N").line_range.start == 11


def test_bodiless_method_not_glued_to_next_body():
    src = (
        "public abstract class C\n{\n"
        "    public abstract void A();\n"
        "    public void B()\n    {\n    }\n}\n"
    )
    m = annotate_csharp(src)
    a = _fn(m, "C.A")
    assert (a.line_range.start, a.line_range.end) == (3, 3)
    b = _fn(m, "C.B")
    assert (b.line_range.start, b.line_range.end) == (4, 6)


def test_generic_method_where_on_next_line():
    src = (
        "public class C\n{\n"
        "    public T Make<T>()\n        where T : new()\n    {\n        return new T();\n    }\n}\n"
    )
    m = annotate_csharp(src)
    f = _fn(m, "C.Make")
    assert (f.line_range.start, f.line_range.end) == (3, 7)


def test_expression_bodied_method_on_next_line():
    src = "public class C\n{\n    public int P(int x)\n        => x + 1;\n}\n"
    m = annotate_csharp(src)
    f = _fn(m, "C.P")
    assert (f.line_range.start, f.line_range.end) == (3, 4)
