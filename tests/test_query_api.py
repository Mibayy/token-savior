"""Tests for the structural query API (single-file and project-wide)."""

from token_savior.models import (
    ClassInfo,
    FunctionInfo,
    ImportInfo,
    LineRange,
    ProjectIndex,
    SectionInfo,
    StructuralMetadata,
)
from token_savior.query_api import (
    STRUCTURAL_QUERY_INSTRUCTIONS,
    ProjectQueryEngine,
    create_file_query_functions,
    create_project_query_functions,
)

# ---------------------------------------------------------------------------
# Fixtures: build small in-memory metadata and project index
# ---------------------------------------------------------------------------

SAMPLE_SOURCE_A = """\
import os
from collections import OrderedDict

class Engine:
    \"\"\"The main engine.\"\"\"

    def __init__(self, config):
        self.config = config

    def run(self, task):
        result = helper(task)
        return result

def helper(x):
    \"\"\"A helper function.\"\"\"
    return x + 1
"""

SAMPLE_SOURCE_B = """\
from engine_mod import Engine

class Runner:
    \"\"\"Runs the engine.\"\"\"

    def __init__(self):
        self.engine = Engine({})

    def execute(self, task):
        return self.engine.run(task)

def main():
    r = Runner()
    r.execute("task1")
"""


def _make_metadata_a() -> StructuralMetadata:
    """Build StructuralMetadata for sample source A (engine module)."""
    lines = SAMPLE_SOURCE_A.split("\n")
    return StructuralMetadata(
        source_name="engine_mod.py",
        total_lines=len(lines),
        total_chars=len(SAMPLE_SOURCE_A),
        lines=lines,
        line_char_offsets=[],  # not needed for query tests
        functions=[
            FunctionInfo(
                name="__init__",
                qualified_name="Engine.__init__",
                line_range=LineRange(7, 8),
                parameters=["self", "config"],
                decorators=[],
                docstring=None,
                is_method=True,
                parent_class="Engine",
            ),
            FunctionInfo(
                name="run",
                qualified_name="Engine.run",
                line_range=LineRange(10, 12),
                parameters=["self", "task"],
                decorators=[],
                docstring=None,
                is_method=True,
                parent_class="Engine",
            ),
            FunctionInfo(
                name="helper",
                qualified_name="helper",
                line_range=LineRange(14, 16),
                parameters=["x"],
                decorators=[],
                docstring="A helper function.",
                is_method=False,
                parent_class=None,
            ),
        ],
        classes=[
            ClassInfo(
                name="Engine",
                line_range=LineRange(4, 12),
                base_classes=[],
                methods=[
                    FunctionInfo(
                        name="__init__",
                        qualified_name="Engine.__init__",
                        line_range=LineRange(7, 8),
                        parameters=["self", "config"],
                        decorators=[],
                        docstring=None,
                        is_method=True,
                        parent_class="Engine",
                    ),
                    FunctionInfo(
                        name="run",
                        qualified_name="Engine.run",
                        line_range=LineRange(10, 12),
                        parameters=["self", "task"],
                        decorators=[],
                        docstring=None,
                        is_method=True,
                        parent_class="Engine",
                    ),
                ],
                decorators=[],
                docstring="The main engine.",
            ),
        ],
        imports=[
            ImportInfo(
                module="os",
                names=[],
                alias=None,
                line_number=1,
                is_from_import=False,
            ),
            ImportInfo(
                module="collections",
                names=["OrderedDict"],
                alias=None,
                line_number=2,
                is_from_import=True,
            ),
        ],
        dependency_graph={
            "Engine.run": ["helper"],
            "helper": [],
        },
    )


def _make_metadata_b() -> StructuralMetadata:
    """Build StructuralMetadata for sample source B (runner module)."""
    lines = SAMPLE_SOURCE_B.split("\n")
    return StructuralMetadata(
        source_name="runner_mod.py",
        total_lines=len(lines),
        total_chars=len(SAMPLE_SOURCE_B),
        lines=lines,
        line_char_offsets=[],
        functions=[
            FunctionInfo(
                name="__init__",
                qualified_name="Runner.__init__",
                line_range=LineRange(6, 7),
                parameters=["self"],
                decorators=[],
                docstring=None,
                is_method=True,
                parent_class="Runner",
            ),
            FunctionInfo(
                name="execute",
                qualified_name="Runner.execute",
                line_range=LineRange(9, 10),
                parameters=["self", "task"],
                decorators=[],
                docstring=None,
                is_method=True,
                parent_class="Runner",
            ),
            FunctionInfo(
                name="main",
                qualified_name="main",
                line_range=LineRange(12, 14),
                parameters=[],
                decorators=[],
                docstring=None,
                is_method=False,
                parent_class=None,
            ),
        ],
        classes=[
            ClassInfo(
                name="Runner",
                line_range=LineRange(3, 10),
                base_classes=[],
                methods=[
                    FunctionInfo(
                        name="__init__",
                        qualified_name="Runner.__init__",
                        line_range=LineRange(6, 7),
                        parameters=["self"],
                        decorators=[],
                        docstring=None,
                        is_method=True,
                        parent_class="Runner",
                    ),
                    FunctionInfo(
                        name="execute",
                        qualified_name="Runner.execute",
                        line_range=LineRange(9, 10),
                        parameters=["self", "task"],
                        decorators=[],
                        docstring=None,
                        is_method=True,
                        parent_class="Runner",
                    ),
                ],
                decorators=[],
                docstring="Runs the engine.",
            ),
        ],
        imports=[
            ImportInfo(
                module="engine_mod",
                names=["Engine"],
                alias=None,
                line_number=1,
                is_from_import=True,
            ),
        ],
        dependency_graph={
            "Runner.execute": ["Engine.run"],
            "main": ["Runner"],
        },
    )


MARKDOWN_SOURCE = """\
# Introduction
This is the intro.

## Getting Started
Follow these steps.

## API Reference
Detailed API docs here.
"""


def _make_metadata_md() -> StructuralMetadata:
    """Build StructuralMetadata for a markdown document."""
    lines = MARKDOWN_SOURCE.split("\n")
    return StructuralMetadata(
        source_name="README.md",
        total_lines=len(lines),
        total_chars=len(MARKDOWN_SOURCE),
        lines=lines,
        line_char_offsets=[],
        sections=[
            SectionInfo(title="Introduction", level=1, line_range=LineRange(1, 2)),
            SectionInfo(title="Getting Started", level=2, line_range=LineRange(4, 5)),
            SectionInfo(title="API Reference", level=2, line_range=LineRange(7, 8)),
        ],
    )


def _make_project_index() -> ProjectIndex:
    """Build a small in-memory ProjectIndex with 2 code files and 1 markdown."""
    meta_a = _make_metadata_a()
    meta_b = _make_metadata_b()
    meta_md = _make_metadata_md()

    return ProjectIndex(
        root_path="/project",
        files={
            "src/engine_mod.py": meta_a,
            "src/runner_mod.py": meta_b,
            "docs/README.md": meta_md,
        },
        global_dependency_graph={
            "Engine.run": {"helper"},
            "helper": set(),
            "Runner.execute": {"Engine.run"},
            "main": {"Runner"},
        },
        reverse_dependency_graph={
            "helper": {"Engine.run"},
            "Engine.run": {"Runner.execute"},
            "Runner": {"main"},
        },
        import_graph={
            "src/engine_mod.py": set(),
            "src/runner_mod.py": {"src/engine_mod.py"},
        },
        reverse_import_graph={
            "src/engine_mod.py": {"src/runner_mod.py"},
            "src/runner_mod.py": set(),
        },
        symbol_table={
            "Engine": "src/engine_mod.py",
            "Engine.__init__": "src/engine_mod.py",
            "Engine.run": "src/engine_mod.py",
            "helper": "src/engine_mod.py",
            "Runner": "src/runner_mod.py",
            "Runner.__init__": "src/runner_mod.py",
            "Runner.execute": "src/runner_mod.py",
            "main": "src/runner_mod.py",
        },
        total_files=3,
        total_lines=meta_a.total_lines + meta_b.total_lines + meta_md.total_lines,
        total_functions=6,  # 3 in A + 3 in B
        total_classes=2,
    )


# ---------------------------------------------------------------------------
# Single-file query tests
# ---------------------------------------------------------------------------


class TestFileQueryFunctions:
    """Tests for create_file_query_functions."""

    def setup_method(self):
        self.meta = _make_metadata_a()
        self.funcs = create_file_query_functions(self.meta)

    def test_get_structure_summary(self):
        summary = self.funcs["get_structure_summary"]()
        assert "engine_mod.py" in summary
        assert "Engine" in summary
        assert "helper" in summary
        assert "lines" in summary.lower() or "line" in summary.lower()

    def test_get_lines(self):
        result = self.funcs["get_lines"](1, 2)
        assert "import os" in result
        assert "from collections" in result

    def test_get_lines_clamped(self):
        # End beyond total_lines should be clamped
        result = self.funcs["get_lines"](1, 99999)
        assert "import os" in result

    def test_get_lines_invalid_range(self):
        result = self.funcs["get_lines"](10, 5)
        assert "Error" in result

    def test_get_lines_start_below_one(self):
        result = self.funcs["get_lines"](0, 5)
        assert "Error" in result

    def test_get_line_count(self):
        assert self.funcs["get_line_count"]() == self.meta.total_lines

    def test_get_functions(self):
        funcs = self.funcs["get_functions"]()
        names = [f["name"] for f in funcs]
        assert "helper" in names
        assert "run" in names
        assert "__init__" in names
        # Check structure
        helper = next(f for f in funcs if f["name"] == "helper")
        assert helper["qualified_name"] == "helper"
        assert helper["params"] == ["x"]
        assert helper["is_method"] is False

    def test_get_classes(self):
        classes = self.funcs["get_classes"]()
        assert len(classes) == 1
        assert classes[0]["name"] == "Engine"
        assert "run" in classes[0]["methods"]
        assert "__init__" in classes[0]["methods"]
        assert "method_signatures" in classes[0]

    def test_get_imports(self):
        imports = self.funcs["get_imports"]()
        assert len(imports) == 2
        modules = [i["module"] for i in imports]
        assert "os" in modules
        assert "collections" in modules

    def test_get_function_source_by_name(self):
        src = self.funcs["get_function_source"]("helper")
        assert "def helper" in src
        assert "return x + 1" in src

    def test_get_function_source_by_qualified_name(self):
        src = self.funcs["get_function_source"]("Engine.run")
        assert "def run" in src

    def test_get_function_source_not_found(self):
        result = self.funcs["get_function_source"]("nonexistent")
        assert "Error" in result

    def test_get_class_source(self):
        src = self.funcs["get_class_source"]("Engine")
        assert "class Engine" in src
        assert "def run" in src

    def test_get_class_source_level_2_lists_methods(self):
        src = self.funcs["get_class_source"]("Engine", level=2)
        assert "[L2] class Engine" in src
        assert "methods:" in src
        assert "- run(" in src

    def test_get_class_source_not_found(self):
        result = self.funcs["get_class_source"]("Nonexistent")
        assert "Error" in result

    def test_get_dependencies(self):
        deps = self.funcs["get_dependencies"]("Engine.run")
        assert any(d.get("name") == "helper" for d in deps)

    def test_get_dependencies_for_class_aggregates_method_dependencies(self):
        deps = self.funcs["get_dependencies"]("Engine")
        assert any(d.get("name") == "helper" for d in deps)

    def test_get_dependencies_empty(self):
        deps = self.funcs["get_dependencies"]("helper")
        assert deps == []

    def test_get_dependencies_not_found(self):
        deps = self.funcs["get_dependencies"]("nonexistent")
        assert any("error" in str(d).lower() for d in deps)

    def test_get_dependents(self):
        dependents = self.funcs["get_dependents"]("helper")
        assert any(d.get("name") == "Engine.run" for d in dependents)

    def test_search_lines(self):
        results = self.funcs["search_lines"]("def ")
        assert len(results) >= 2
        assert all("line_number" in r for r in results)
        assert all("content" in r for r in results)

    def test_search_lines_invalid_regex(self):
        results = self.funcs["search_lines"]("[invalid")
        assert "error" in results[0]


class TestFileQuerySections:
    """Tests for section-related single-file queries (text/markdown)."""

    def setup_method(self):
        self.meta = _make_metadata_md()
        self.funcs = create_file_query_functions(self.meta)

    def test_get_sections(self):
        sections = self.funcs["get_sections"]()
        assert len(sections) == 3
        titles = [s["title"] for s in sections]
        assert "Introduction" in titles
        assert "Getting Started" in titles
        assert "API Reference" in titles

    def test_get_section_content(self):
        content = self.funcs["get_section_content"]("Introduction")
        assert "intro" in content.lower()

    def test_get_section_content_not_found(self):
        result = self.funcs["get_section_content"]("Nonexistent")
        assert "Error" in result

    def test_structure_summary_shows_sections(self):
        summary = self.funcs["get_structure_summary"]()
        assert "Section" in summary
        assert "Introduction" in summary


# ---------------------------------------------------------------------------
# Project-wide query tests
# ---------------------------------------------------------------------------


class TestProjectQueryFunctions:
    """Tests for create_project_query_functions."""

    def setup_method(self):
        self.index = _make_project_index()
        self.funcs = create_project_query_functions(self.index)

    def test_get_project_summary(self):
        summary = self.funcs["get_project_summary"]()
        assert "/project" in summary
        assert "3" in summary  # total files
        assert "Classes:" in summary
        assert "functions:" in summary.lower()

    def test_list_files_all(self):
        files = self.funcs["list_files"]()
        assert len(files) == 3
        assert "src/engine_mod.py" in files

    def test_list_files_with_pattern(self):
        files = self.funcs["list_files"]("*.py")
        assert len(files) == 2
        assert "docs/README.md" not in files

    def test_list_files_with_subdir_pattern(self):
        files = self.funcs["list_files"]("src/*")
        assert len(files) == 2

    def test_get_structure_summary_project(self):
        # No file_path => project summary
        summary = self.funcs["get_structure_summary"]()
        assert "Project Structure Summary: /project" in summary
        assert "Top directories:" in summary
        assert "src" in summary
        assert summary != self.funcs["get_project_summary"]()

    def test_get_structure_summary_file(self):
        summary = self.funcs["get_structure_summary"]("src/engine_mod.py")
        assert "engine_mod.py" in summary
        assert "Engine" in summary

    def test_get_structure_summary_not_found(self):
        result = self.funcs["get_structure_summary"]("nonexistent.py")
        assert "Error" in result

    def test_get_lines(self):
        result = self.funcs["get_lines"]("src/engine_mod.py", 1, 2)
        assert "import os" in result

    def test_get_functions_all(self):
        funcs = self.funcs["get_functions"]()
        assert len(funcs) == 6  # 3 in A + 3 in B
        assert all("file" in f for f in funcs)

    def test_get_functions_per_file(self):
        funcs = self.funcs["get_functions"]("src/runner_mod.py")
        names = [f["name"] for f in funcs]
        assert "main" in names
        assert "execute" in names

    def test_get_classes_all(self):
        classes = self.funcs["get_classes"]()
        assert len(classes) == 2
        names = [c["name"] for c in classes]
        assert "Engine" in names
        assert "Runner" in names

    def test_get_classes_per_file(self):
        classes = self.funcs["get_classes"]("src/engine_mod.py")
        assert len(classes) == 1
        assert classes[0]["name"] == "Engine"
        assert classes[0]["method_signatures"] == ["Engine.__init__", "Engine.run"]

    def test_get_classes_dedupes_duplicate_method_names(self):
        meta = StructuralMetadata(
            source_name="factories.java",
            total_lines=10,
            total_chars=100,
            lines=[""] * 10,
            line_char_offsets=[],
            classes=[
                ClassInfo(
                    name="Factories",
                    line_range=LineRange(1, 10),
                    base_classes=[],
                    methods=[
                        FunctionInfo(
                            name="optionFlowImbalanceFactory",
                            qualified_name="Factories.optionFlowImbalanceFactory(String)",
                            line_range=LineRange(2, 3),
                            parameters=["name"],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="Factories",
                        ),
                        FunctionInfo(
                            name="optionFlowImbalanceFactory",
                            qualified_name="Factories.optionFlowImbalanceFactory(String,int)",
                            line_range=LineRange(5, 6),
                            parameters=["name", "window"],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="Factories",
                        ),
                    ],
                    decorators=[],
                    docstring=None,
                )
            ],
        )

        classes = create_file_query_functions(meta)["get_classes"]()

        assert classes[0]["methods"] == ["optionFlowImbalanceFactory"]
        assert classes[0]["method_signatures"] == [
            "Factories.optionFlowImbalanceFactory(String)",
            "Factories.optionFlowImbalanceFactory(String,int)",
        ]

    def test_get_imports_all(self):
        imports = self.funcs["get_imports"]()
        assert len(imports) == 3  # 2 in A + 1 in B

    def test_get_imports_per_file(self):
        imports = self.funcs["get_imports"]("src/runner_mod.py")
        assert len(imports) == 1
        assert imports[0]["module"] == "engine_mod"

    def test_get_imports_empty_file_returns_descriptive_marker(self):
        empty_meta = StructuralMetadata(
            source_name="src/empty_mod.py",
            total_lines=1,
            total_chars=12,
            lines=['"""empty."""'],
            line_char_offsets=[],
        )
        index = ProjectIndex(
            root_path="/project",
            files={"src/empty_mod.py": empty_meta},
            symbol_table={},
        )
        funcs = create_project_query_functions(index)
        imports = funcs["get_imports"]("src/empty_mod.py")
        assert len(imports) == 1
        assert imports[0]["_empty"] is True
        assert imports[0]["file"] == "src/empty_mod.py"
        assert "no imports" in imports[0]["message"]

    def test_get_function_source_by_name(self):
        src = self.funcs["get_function_source"]("helper")
        assert "def helper" in src

    def test_get_function_source_by_qualified_name(self):
        src = self.funcs["get_function_source"]("Engine.run")
        assert "def run" in src

    def test_get_function_source_with_file(self):
        src = self.funcs["get_function_source"]("main", "src/runner_mod.py")
        assert "def main" in src

    def test_get_function_source_not_found(self):
        result = self.funcs["get_function_source"]("nonexistent")
        assert "Error" in result

    def test_get_class_source(self):
        src = self.funcs["get_class_source"]("Runner")
        assert "class Runner" in src

    def test_get_class_source_level_2_lists_methods(self):
        src = self.funcs["get_class_source"]("Runner", level=2)
        assert "[L2] class Runner" in src
        assert "methods:" in src

    def test_get_class_source_level_2_prefers_class_over_constructor_named_symbol(self):
        source = "class SampleNode:\n    pass\n"
        lines = source.split("\n")
        constructor = FunctionInfo(
            name="SampleNode",
            qualified_name="pkg.SampleNode.SampleNode()",
            line_range=LineRange(1, 1),
            parameters=[],
            decorators=[],
            docstring=None,
            is_method=True,
            parent_class="SampleNode",
        )
        cls = ClassInfo(
            name="SampleNode",
            qualified_name="pkg.SampleNode",
            line_range=LineRange(1, 2),
            base_classes=[],
            methods=[constructor],
            decorators=[],
            docstring="Synthetic node.",
        )
        index = ProjectIndex(
            root_path="/project",
            files={
                "src/node.py": StructuralMetadata(
                    source_name="src/node.py",
                    total_lines=len(lines),
                    total_chars=len(source),
                    lines=lines,
                    line_char_offsets=[],
                    functions=[constructor],
                    classes=[cls],
                )
            },
            symbol_table={
                "SampleNode": "src/node.py",
                "pkg.SampleNode": "src/node.py",
                "pkg.SampleNode.SampleNode()": "src/node.py",
            },
        )
        funcs = create_project_query_functions(index)

        src = funcs["get_class_source"]("SampleNode", level=2)

        assert "[L2] class SampleNode" in src  # after the #121 elision marker
        assert "methods: 1" in src

    def test_get_class_source_not_found(self):
        result = self.funcs["get_class_source"]("Nonexistent")
        assert "Error" in result

    def test_find_symbol_function(self):
        result = self.funcs["find_symbol"]("helper")
        assert result["file"] == "src/engine_mod.py"
        assert result["type"] == "function"
        assert "line" in result

    def test_find_symbol_class(self):
        result = self.funcs["find_symbol"]("Engine")
        assert result["file"] == "src/engine_mod.py"
        assert result["type"] == "class"

    def test_find_symbol_method(self):
        result = self.funcs["find_symbol"]("Engine.run")
        assert result["file"] == "src/engine_mod.py"
        assert result["type"] == "method"

    def test_find_symbol_not_found(self):
        result = self.funcs["find_symbol"]("nonexistent")
        assert "error" in result

    def test_find_symbol_level_1_omits_preview(self):
        result = self.funcs["find_symbol"]("helper", level=1)
        assert "source_preview" not in result
        assert "signature" in result
        assert result["file"] == "src/engine_mod.py"

    def test_find_symbol_level_2_minimal(self):
        result = self.funcs["find_symbol"]("helper", level=2)
        assert {"name", "file", "line", "type"}.issubset(result.keys())
        assert result["type"] == "function"
        assert result.get("complete") is True

    def test_find_symbol_class_level_2_minimal(self):
        result = self.funcs["find_symbol"]("Engine", level=2)
        assert {"name", "file", "line", "type"}.issubset(result.keys())
        assert result["type"] == "class"
        assert result.get("complete") is True

    def test_get_dependencies(self):
        deps = self.funcs["get_dependencies"]("Engine.run")
        assert any(d.get("name") == "helper" for d in deps)

    def test_get_dependents(self):
        deps = self.funcs["get_dependents"]("Engine.run")
        assert any(d.get("name") == "Runner.execute" for d in deps)

    def test_get_dependents_strips_preview_and_docstring(self):
        deps = self.funcs["get_dependents"]("Engine.run")
        for entry in deps:
            assert "source_preview" not in entry
            assert "docstring" not in entry

    def test_get_dependencies_strips_preview_and_docstring(self):
        deps = self.funcs["get_dependencies"]("Engine.run")
        for entry in deps:
            assert "source_preview" not in entry
            assert "docstring" not in entry

    def test_get_call_chain_default_strips_preview_even_at_level_0(self):
        # level=0 on get_call_chain still strips preview because callers of
        # list tools don't want per-hop bodies (use get_function_source).
        result = self.funcs["get_call_chain"]("Runner.execute", "helper", level=0)
        for hop in result["chain"]:
            assert "source_preview" not in hop

    def test_get_dependents_for_class_aggregates_method_dependents(self):
        deps = self.funcs["get_dependents"]("Engine")
        assert any(d.get("name") == "Runner.execute" for d in deps)

    def test_get_full_context_depth_0_source_only(self):
        ctx = self.funcs["get_full_context"]("Engine.run", depth=0)
        assert "symbol" in ctx
        assert ctx["symbol"]["name"] == "Engine.run"
        assert "source" in ctx
        assert "def run" in ctx["source"]
        assert "dependencies" not in ctx
        assert "dependents" not in ctx

    def test_get_full_context_depth_1_default(self):
        ctx = self.funcs["get_full_context"]("Engine.run")
        assert "symbol" in ctx
        assert "source" in ctx
        assert "dependencies" in ctx
        assert "dependents" in ctx
        assert any(d.get("name") == "helper" for d in ctx["dependencies"])
        assert any(d.get("name") == "Runner.execute" for d in ctx["dependents"])

    def test_get_full_context_depth_2_includes_change_impact(self):
        ctx = self.funcs["get_full_context"]("Engine.run", depth=2)
        assert "change_impact" in ctx
        assert "direct" in ctx["change_impact"]

    def test_get_full_context_not_found(self):
        ctx = self.funcs["get_full_context"]("does_not_exist_xyz")
        assert "error" in ctx

    def test_get_full_context_class_uses_class_source(self):
        ctx = self.funcs["get_full_context"]("Runner", depth=0)
        assert "class Runner" in ctx["source"]

    def test_navigation_hints_on_find_symbol(self):
        from token_savior.server_handlers.code_nav import QFN_HANDLERS

        res = QFN_HANDLERS["find_symbol"](self.funcs, {"name": "helper"})
        assert "_hints" in res
        joined = " ".join(res["_hints"])
        assert "get_full_context('helper')" in joined
        assert "get_function_source('helper')" in joined
        assert "get_dependents('helper')" in joined

    def test_navigation_hints_find_symbol_opt_out(self):
        from token_savior.server_handlers.code_nav import QFN_HANDLERS

        res = QFN_HANDLERS["find_symbol"](
            self.funcs, {"name": "helper", "hints": False}
        )
        assert "_hints" not in res

    def test_navigation_hints_class_uses_class_source_tool(self):
        from token_savior.server_handlers.code_nav import QFN_HANDLERS

        res = QFN_HANDLERS["find_symbol"](self.funcs, {"name": "Runner"})
        joined = " ".join(res["_hints"])
        assert "get_class_source('Runner')" in joined

    def test_navigation_hints_on_get_functions(self):
        from token_savior.server_handlers.code_nav import QFN_HANDLERS

        res = QFN_HANDLERS["get_functions"](self.funcs, {})
        assert isinstance(res, list)
        assert "_hints" in res[-1]
        # Non-hint entries are plain function dicts
        for entry in res[:-1]:
            assert "_hints" not in entry

    def test_navigation_hints_on_get_classes(self):
        from token_savior.server_handlers.code_nav import QFN_HANDLERS

        res = QFN_HANDLERS["get_classes"](self.funcs, {})
        assert "_hints" in res[-1]

    def test_navigation_hints_list_opt_out(self):
        from token_savior.server_handlers.code_nav import QFN_HANDLERS

        res = QFN_HANDLERS["get_functions"](self.funcs, {"hints": False})
        for entry in res:
            assert "_hints" not in entry

    # --- read_lines --------------------------------------------------------
    # Le moteur savait lire une plage depuis toujours (`get_lines`), mais aucun
    # outil MCP ne l'exposait : quand l'agent tenait un numero de ligne il
    # partait en `sed`. Ces tests portent sur le handler, pas sur le moteur.

    def _read_lines(self, **args):
        from token_savior.server_handlers.code_nav import QFN_HANDLERS

        return QFN_HANDLERS["read_lines"](self.funcs, args)

    def test_read_lines_numerote_par_defaut(self):
        res = self._read_lines(file_path="src/engine_mod.py", start=1, end=2)
        assert "1  import os" in res
        assert "2  from collections import OrderedDict" in res

    def test_read_lines_sans_numeros(self):
        res = self._read_lines(
            file_path="src/engine_mod.py", start=1, end=2, numbers=False, hints=False
        )
        assert res == "import os\nfrom collections import OrderedDict"

    def test_read_lines_fenetre_par_defaut_sans_end(self):
        """Une trace d'erreur ne donne qu'une ligne : `end` doit etre optionnel."""
        res = self._read_lines(file_path="src/engine_mod.py", start=1)
        assert "import os" in res
        assert "return x + 1" in res  # fin du fichier, borne par total_lines

    def test_read_lines_nomme_le_symbole_englobant(self):
        """Le seul reproche possible a une plage : ne pas dire de quoi elle est
        un morceau. La ligne 15 est dans `helper` (14-16)."""
        res = self._read_lines(file_path="src/engine_mod.py", start=15, end=15)
        assert "inside helper (lines 14-16)" in res
        assert "get_function_source('helper')" in res

    def test_read_lines_hint_desactivable(self):
        res = self._read_lines(file_path="src/engine_mod.py", start=15, end=15, hints=False)
        assert "get_function_source" not in res

    def test_read_lines_plafonne_et_dit_ou_reprendre(self):
        """Sans plafond, `end=100000` redevient un `cat` du fichier entier."""
        res = self._read_lines(file_path="src/engine_mod.py", start=1, end=999, max_lines=2)
        assert "import os" in res
        assert "class Engine" not in res
        assert "tronque a 2 lignes" in res
        assert "start=3" in res

    def test_read_lines_arguments_manquants_sont_nommes(self):
        res = self._read_lines(file_path="src/engine_mod.py")
        assert "file_path" in res and "start" in res
        assert "Traceback" not in res

    def test_read_lines_fichier_hors_index_oriente(self):
        res = self._read_lines(file_path="src/absent.py", start=1, end=2)
        assert "not found in index" in res
        assert "list_files" in res

    def test_read_lines_start_au_dela_du_fichier(self):
        res = self._read_lines(file_path="src/engine_mod.py", start=999, end=1000)
        assert res.startswith("Error:")
        assert "Traceback" not in res

    def test_read_lines_start_invalide(self):
        res = self._read_lines(file_path="src/engine_mod.py", start=0, end=2)
        assert res.startswith("Error:")

    def test_get_call_chain(self):
        result = self.funcs["get_call_chain"]("Runner.execute", "helper")
        assert "chain" in result
        names = [s.get("name", s) for s in result["chain"]]
        assert names == ["Runner.execute", "Engine.run", "helper"]

    def test_get_call_chain_level_default_is_minimal(self):
        # Default level=2 -> no source_preview, no signature, no end_line.
        result = self.funcs["get_call_chain"]("Runner.execute", "helper")
        for hop in result["chain"]:
            assert "source_preview" not in hop
            assert "signature" not in hop
            assert "end_line" not in hop

    def test_get_call_chain_level_0_exposes_signature_but_no_preview(self):
        # level=0 adds signature/end_line back but get_call_chain always
        # strip_preview=True -- bodies belong to get_function_source.
        result = self.funcs["get_call_chain"]("Runner.execute", "helper", level=0)
        assert any("signature" in hop for hop in result["chain"])
        for hop in result["chain"]:
            assert "source_preview" not in hop

    def test_get_call_chain_direct(self):
        result = self.funcs["get_call_chain"]("Engine.run", "helper")
        assert "chain" in result
        names = [s.get("name", s) for s in result["chain"]]
        assert names == ["Engine.run", "helper"]

    def test_get_call_chain_from_class_aggregates_method_dependencies(self):
        result = self.funcs["get_call_chain"]("Engine", "helper")
        assert "chain" in result
        names = [s.get("name", s) for s in result["chain"]]
        assert names == ["Engine", "Engine.run", "helper"]

    def test_get_call_chain_same(self):
        result = self.funcs["get_call_chain"]("helper", "helper")
        assert "chain" in result
        names = [s.get("name", s) for s in result["chain"]]
        assert names == ["helper"]

    def test_get_call_chain_no_path(self):
        result = self.funcs["get_call_chain"]("helper", "main")
        assert "error" in result

    def test_get_call_chain_unknown_source(self):
        result = self.funcs["get_call_chain"]("nonexistent", "helper")
        assert "error" in result

    def test_get_call_chain_bridges_method_to_class_aliases(self):
        index = ProjectIndex(
            root_path="/project",
            files={
                "src/app.py": StructuralMetadata(
                    source_name="app.py",
                    total_lines=4,
                    total_chars=40,
                    lines=[""] * 4,
                    line_char_offsets=[],
                    functions=[
                        FunctionInfo(
                            name="start",
                            qualified_name="App.start",
                            line_range=LineRange(1, 2),
                            parameters=[],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="App",
                        )
                    ],
                    classes=[
                        ClassInfo(
                            name="App",
                            line_range=LineRange(1, 2),
                            base_classes=[],
                            methods=[
                                FunctionInfo(
                                    name="start",
                                    qualified_name="App.start",
                                    line_range=LineRange(1, 2),
                                    parameters=[],
                                    decorators=[],
                                    docstring=None,
                                    is_method=True,
                                    parent_class="App",
                                )
                            ],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
                "src/factories.py": StructuralMetadata(
                    source_name="factories.py",
                    total_lines=6,
                    total_chars=60,
                    lines=[""] * 6,
                    line_char_offsets=[],
                    functions=[
                        FunctionInfo(
                            name="make",
                            qualified_name="Factories.make",
                            line_range=LineRange(2, 3),
                            parameters=[],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="Factories",
                        )
                    ],
                    classes=[
                        ClassInfo(
                            name="Factories",
                            line_range=LineRange(1, 4),
                            base_classes=[],
                            methods=[
                                FunctionInfo(
                                    name="make",
                                    qualified_name="Factories.make",
                                    line_range=LineRange(2, 3),
                                    parameters=[],
                                    decorators=[],
                                    docstring=None,
                                    is_method=True,
                                    parent_class="Factories",
                                )
                            ],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
                "src/node.py": StructuralMetadata(
                    source_name="node.py",
                    total_lines=2,
                    total_chars=20,
                    lines=[""] * 2,
                    line_char_offsets=[],
                    classes=[
                        ClassInfo(
                            name="Node",
                            line_range=LineRange(1, 1),
                            base_classes=[],
                            methods=[],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
            },
            global_dependency_graph={
                "App.start": {"Factories.make"},
                "Factories": {"Node"},
                "Factories.make": set(),
                "Node": set(),
            },
            reverse_dependency_graph={
                "Factories.make": {"App.start"},
                "Node": {"Factories"},
            },
            symbol_table={
                "App": "src/app.py",
                "App.start": "src/app.py",
                "Factories": "src/factories.py",
                "Factories.make": "src/factories.py",
                "Node": "src/node.py",
            },
        )
        funcs = create_project_query_functions(index)

        result = funcs["get_call_chain"]("App.start", "Node")

        assert "chain" in result
        names = [step["name"] for step in result["chain"]]
        assert names == ["App.start", "Factories.make", "Factories", "Node"]

    def test_get_file_dependencies(self):
        deps = self.funcs["get_file_dependencies"]("src/runner_mod.py")
        assert "src/engine_mod.py" in deps

    def test_get_file_dependencies_none(self):
        deps = self.funcs["get_file_dependencies"]("src/engine_mod.py")
        assert deps == []

    def test_get_file_dependents(self):
        deps = self.funcs["get_file_dependents"]("src/engine_mod.py")
        assert "src/runner_mod.py" in deps

    def test_get_file_dependents_not_found(self):
        deps = self.funcs["get_file_dependents"]("nonexistent.py")
        # Error response is now a structured dict (was a bare string).
        # Check the rich shape so the agent gets a useful "did you mean"
        # plus a "run reindex" hint instead of a one-liner.
        assert isinstance(deps[0], dict)
        assert "error" in deps[0]
        assert "nonexistent.py" in deps[0]["error"]
        assert "hint" in deps[0]

    def test_search_codebase(self):
        results = self.funcs["search_codebase"]("class ")
        assert len(results) >= 2
        files = {r["file"] for r in results}
        assert "src/engine_mod.py" in files
        assert "src/runner_mod.py" in files

    def test_search_codebase_no_results(self):
        results = self.funcs["search_codebase"]("zzz_nonexistent_zzz")
        assert results == []

    def test_search_codebase_invalid_regex(self):
        results = self.funcs["search_codebase"]("[invalid")
        assert "error" in results[0]

    def test_get_change_impact(self):
        impact = self.funcs["get_change_impact"]("helper")
        direct_names = [d.get("name", d) if isinstance(d, dict) else d for d in impact["direct"]]
        transitive_names = [
            d.get("name", d) if isinstance(d, dict) else d for d in impact["transitive"]
        ]
        assert "Engine.run" in direct_names
        # Transitive: Runner.execute depends on Engine.run
        assert "Runner.execute" in transitive_names
        # Each direct entry must have confidence == 1.0 and depth == 1
        for entry in impact["direct"]:
            assert isinstance(entry, dict), "direct entry should be a dict"
            assert entry["confidence"] == 1.0, f"expected confidence 1.0, got {entry['confidence']}"
            assert entry["depth"] == 1, f"expected depth 1, got {entry['depth']}"
        # Each transitive entry must have confidence < 1.0 and depth >= 2
        for entry in impact["transitive"]:
            assert isinstance(entry, dict), "transitive entry should be a dict"
            assert entry["confidence"] < 1.0, (
                f"expected confidence < 1.0, got {entry['confidence']}"
            )
            assert entry["depth"] >= 2, f"expected depth >= 2, got {entry['depth']}"

    def test_get_change_impact_for_class_aggregates_method_dependents(self):
        impact = self.funcs["get_change_impact"]("Engine")
        direct_names = [d.get("name", d) if isinstance(d, dict) else d for d in impact["direct"]]
        assert "Runner.execute" in direct_names

    def test_get_change_impact_no_dependents(self):
        # main has no reverse dependents in our graph
        impact = self.funcs["get_change_impact"]("main")
        assert "error" in impact

    def test_get_change_impact_not_found(self):
        impact = self.funcs["get_change_impact"]("nonexistent")
        assert "error" in impact


# ---------------------------------------------------------------------------
# Truncation / output size control tests
# ---------------------------------------------------------------------------


class TestOutputSizeControls:
    """Tests for max_results and max_lines truncation parameters."""

    def setup_method(self):
        self.index = _make_project_index()
        self.funcs = create_project_query_functions(self.index)

    @staticmethod
    def _data_rows(result):
        """Strip trailing control markers (`_truncated`, `_hints`, `_empty`)."""
        return [
            r for r in result
            if not (isinstance(r, dict) and any(k.startswith("_") for k in r))
        ]

    def test_get_functions_max_results(self):
        # Default cap (A2) is 100; the fixture has 6 functions so the
        # cap is not hit and the shape matches the old unlimited contract.
        all_funcs = self.funcs["get_functions"]()
        assert len(all_funcs) == 6
        limited = self.funcs["get_functions"](max_results=2)
        # Truncation adds one `_truncated` marker after the data rows.
        assert len(self._data_rows(limited)) == 2
        assert any(
            isinstance(r, dict) and r.get("_truncated") is True for r in limited
        )

    def test_get_functions_max_results_zero_unlimited(self):
        result = self.funcs["get_functions"](max_results=0)
        assert len(result) == 6

    def test_get_classes_max_results(self):
        limited = self.funcs["get_classes"](max_results=1)
        assert len(self._data_rows(limited)) == 1
        assert any(
            isinstance(r, dict) and r.get("_truncated") is True for r in limited
        )

    def test_get_imports_max_results(self):
        all_imports = self.funcs["get_imports"]()
        assert len(all_imports) == 3
        limited = self.funcs["get_imports"](max_results=2)
        assert len(self._data_rows(limited)) == 2
        assert any(
            isinstance(r, dict) and r.get("_truncated") is True for r in limited
        )

    def test_list_files_max_results(self):
        all_files = self.funcs["list_files"]()
        assert len(all_files) == 3
        limited = self.funcs["list_files"](max_results=1)
        assert len(limited) == 1

    def test_search_codebase_max_results(self):
        limited = self.funcs["search_codebase"]("def ", max_results=2)
        assert len(limited) <= 2

    def test_get_change_impact_max_direct(self):
        impact = self.funcs["get_change_impact"]("helper", max_direct=1)
        assert len(impact["direct"]) <= 1

    def test_get_change_impact_max_transitive(self):
        impact = self.funcs["get_change_impact"]("helper", max_transitive=1)
        assert len(impact["transitive"]) <= 1

    def test_get_function_source_max_lines(self):
        full = self.funcs["get_function_source"]("helper")
        assert "truncated" not in full
        truncated = self.funcs["get_function_source"]("helper", max_lines=1)
        assert "truncated" in truncated
        # Should have at most 1 line of actual source + the truncation message
        lines = truncated.split("\n")
        assert lines[-1].startswith("... (truncated to 1 lines)")

    def test_get_class_source_max_lines(self):
        full = self.funcs["get_class_source"]("Engine")
        full_lines = full.split("\n")
        assert len(full_lines) > 3
        truncated = self.funcs["get_class_source"]("Engine", max_lines=3)
        assert "truncated" in truncated
        lines = truncated.split("\n")
        # 3 source lines + 1 truncation message
        assert len(lines) == 4

    def test_get_function_source_max_lines_no_truncation_needed(self):
        # If max_lines >= actual lines, no truncation message
        src = self.funcs["get_function_source"]("helper", max_lines=100)
        assert "truncated" not in src


class TestComponentQueries:
    def test_get_components_strips_destructured_marker(self):
        index = ProjectIndex(
            root_path="/project",
            files={
                "ui/components/Card.tsx": StructuralMetadata(
                    source_name="Card.tsx",
                    total_lines=10,
                    total_chars=120,
                    lines=["export function Card({ title }) {", "  return <div />", "}"],
                    line_char_offsets=[],
                    functions=[
                        FunctionInfo(
                            name="Card",
                            qualified_name="Card",
                            line_range=LineRange(5, 9),
                            parameters=["destructured", "title"],
                            decorators=[],
                            docstring=None,
                            is_method=False,
                            parent_class=None,
                        )
                    ],
                )
            },
        )
        funcs = create_project_query_functions(index)

        components = funcs["get_components"]()

        assert components == [
            {
                "name": "Card",
                "file": "ui/components/Card.tsx",
                "line_range": "5-9",
                "params": ["title"],
                "type": "component",
            }
        ]

    def test_get_components_repairs_collapsed_arrow_component_range(self):
        index = ProjectIndex(
            root_path="/project",
            files={
                "ui/components/CTAButton.tsx": StructuralMetadata(
                    source_name="CTAButton.tsx",
                    total_lines=8,
                    total_chars=160,
                    lines=[
                        "export const CTAButton = ({ title }: Props) => (",
                        "  <button>",
                        "    <span>{title}</span>",
                        "  </button>",
                        ");",
                        "",
                        "",
                        "",
                    ],
                    line_char_offsets=[],
                    functions=[
                        FunctionInfo(
                            name="CTAButton",
                            qualified_name="CTAButton",
                            line_range=LineRange(1, 1),
                            parameters=["destructured", "title"],
                            decorators=[],
                            docstring=None,
                            is_method=False,
                            parent_class=None,
                        )
                    ],
                )
            },
        )
        funcs = create_project_query_functions(index)

        components = funcs["get_components"]()

        assert components[0]["line_range"] == "1-5"


class TestCallChainAliasResolution:
    def test_get_call_chain_resolves_signatureless_neighbors(self):
        index = ProjectIndex(
            root_path="/project",
            files={
                "src/app.java": StructuralMetadata(
                    source_name="app.java",
                    total_lines=1,
                    total_chars=0,
                    lines=[""],
                    line_char_offsets=[],
                    functions=[
                        FunctionInfo(
                            name="main",
                            qualified_name="com.acme.App.main(String[])",
                            line_range=LineRange(1, 1),
                            parameters=["String[]"],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="App",
                        )
                    ],
                    classes=[
                        ClassInfo(
                            name="App",
                            qualified_name="com.acme.App",
                            line_range=LineRange(1, 1),
                            base_classes=[],
                            methods=[
                                FunctionInfo(
                                    name="main",
                                    qualified_name="com.acme.App.main(String[])",
                                    line_range=LineRange(1, 1),
                                    parameters=["String[]"],
                                    decorators=[],
                                    docstring=None,
                                    is_method=True,
                                    parent_class="App",
                                )
                            ],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
                "src/graphs.java": StructuralMetadata(
                    source_name="graphs.java",
                    total_lines=1,
                    total_chars=0,
                    lines=[""],
                    line_char_offsets=[],
                    functions=[
                        FunctionInfo(
                            name="register",
                            qualified_name="com.acme.GraphRegistry.register()",
                            line_range=LineRange(1, 1),
                            parameters=[],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="GraphRegistry",
                        )
                    ],
                    classes=[
                        ClassInfo(
                            name="GraphRegistry",
                            qualified_name="com.acme.GraphRegistry",
                            line_range=LineRange(1, 1),
                            base_classes=[],
                            methods=[
                                FunctionInfo(
                                    name="register",
                                    qualified_name="com.acme.GraphRegistry.register()",
                                    line_range=LineRange(1, 1),
                                    parameters=[],
                                    decorators=[],
                                    docstring=None,
                                    is_method=True,
                                    parent_class="GraphRegistry",
                                )
                            ],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
                "src/factories.java": StructuralMetadata(
                    source_name="factories.java",
                    total_lines=1,
                    total_chars=0,
                    lines=[""],
                    line_char_offsets=[],
                    functions=[
                        FunctionInfo(
                            name="sampleAggregationFactory",
                            qualified_name="com.acme.Factories.sampleAggregationFactory()",
                            line_range=LineRange(1, 1),
                            parameters=[],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="Factories",
                        )
                    ],
                    classes=[
                        ClassInfo(
                            name="Factories",
                            qualified_name="com.acme.Factories",
                            line_range=LineRange(1, 1),
                            base_classes=[],
                            methods=[
                                FunctionInfo(
                                    name="sampleAggregationFactory",
                                    qualified_name="com.acme.Factories.sampleAggregationFactory()",
                                    line_range=LineRange(1, 1),
                                    parameters=[],
                                    decorators=[],
                                    docstring=None,
                                    is_method=True,
                                    parent_class="Factories",
                                )
                            ],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
                "src/node.java": StructuralMetadata(
                    source_name="node.java",
                    total_lines=1,
                    total_chars=0,
                    lines=[""],
                    line_char_offsets=[],
                    classes=[
                        ClassInfo(
                            name="SampleAggregationNode",
                            qualified_name="com.acme.SampleAggregationNode",
                            line_range=LineRange(1, 1),
                            base_classes=[],
                            methods=[],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
            },
            global_dependency_graph={
                "com.acme.App.main(String[])": {"com.acme.GraphRegistry.register"},
                "com.acme.GraphRegistry.register()": {"com.acme.Factories.sampleAggregationFactory"},
                "com.acme.Factories.sampleAggregationFactory()": {"com.acme.SampleAggregationNode"},
            },
            reverse_dependency_graph={
                "com.acme.GraphRegistry.register": {"com.acme.App.main(String[])"},
                "com.acme.Factories.sampleAggregationFactory": {"com.acme.GraphRegistry.register()"},
                "com.acme.SampleAggregationNode": {"com.acme.Factories.sampleAggregationFactory()"},
            },
            symbol_table={
                "com.acme.App": "src/app.java",
                "com.acme.App.main(String[])": "src/app.java",
                "com.acme.GraphRegistry": "src/graphs.java",
                "com.acme.GraphRegistry.register()": "src/graphs.java",
                "com.acme.Factories": "src/factories.java",
                "com.acme.Factories.sampleAggregationFactory()": "src/factories.java",
                "com.acme.SampleAggregationNode": "src/node.java",
            },
        )
        funcs = create_project_query_functions(index)

        result = funcs["get_call_chain"]("com.acme.App", "com.acme.SampleAggregationNode")

        assert "chain" in result
        names = [step["name"] for step in result["chain"]]
        assert "com.acme.GraphRegistry.register()" in names
        assert "com.acme.Factories.sampleAggregationFactory()" in names

    def test_get_call_chain_matches_suffix_only_graph_nodes(self):
        index = ProjectIndex(
            root_path="/project",
            files={},
            global_dependency_graph={
                "SampleGraphApplication": {"RuntimeCoordinator.start"},
                "com.acme.runtime.RuntimeCoordinator.start()": {"GraphRegistry.register"},
                "com.acme.runtime.GraphRegistry.register()": {
                    "Factories.sampleAggregationFactory"
                },
                "com.acme.runtime.Factories.sampleAggregationFactory()": {
                    "com.acme.runtime.SampleAggregationNode"
                },
            },
            reverse_dependency_graph={},
            symbol_table={},
        )
        funcs = create_project_query_functions(index)

        result = funcs["get_call_chain"](
            "SampleGraphApplication",
            "SampleAggregationNode",
        )

        assert "chain" in result
        names = [step["name"] for step in result["chain"]]
        assert "com.acme.runtime.GraphRegistry.register()" in names
        assert "com.acme.runtime.Factories.sampleAggregationFactory()" in names

    def test_get_call_chain_does_not_jump_across_unrelated_sibling_methods(self):
        index = ProjectIndex(
            root_path="/project",
            files={
                "src/graphs.java": StructuralMetadata(
                    source_name="graphs.java",
                    total_lines=1,
                    total_chars=0,
                    lines=[""],
                    line_char_offsets=[],
                    functions=[
                        FunctionInfo(
                            name="register",
                            qualified_name="com.acme.GraphRegistry.register()",
                            line_range=LineRange(1, 1),
                            parameters=[],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="GraphRegistry",
                        )
                    ],
                    classes=[
                        ClassInfo(
                            name="GraphRegistry",
                            qualified_name="com.acme.GraphRegistry",
                            line_range=LineRange(1, 1),
                            base_classes=[],
                            methods=[
                                FunctionInfo(
                                    name="register",
                                    qualified_name="com.acme.GraphRegistry.register()",
                                    line_range=LineRange(1, 1),
                                    parameters=[],
                                    decorators=[],
                                    docstring=None,
                                    is_method=True,
                                    parent_class="GraphRegistry",
                                )
                            ],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
                "src/factories.java": StructuralMetadata(
                    source_name="factories.java",
                    total_lines=1,
                    total_chars=0,
                    lines=[""],
                    line_char_offsets=[],
                    functions=[
                        FunctionInfo(
                            name="sampleAggregationFactory",
                            qualified_name="com.acme.Factories.sampleAggregationFactory()",
                            line_range=LineRange(1, 1),
                            parameters=[],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="Factories",
                        ),
                        FunctionInfo(
                            name="alternateFactory",
                            qualified_name="com.acme.Factories.alternateFactory()",
                            line_range=LineRange(2, 2),
                            parameters=[],
                            decorators=[],
                            docstring=None,
                            is_method=True,
                            parent_class="Factories",
                        ),
                    ],
                    classes=[
                        ClassInfo(
                            name="Factories",
                            qualified_name="com.acme.Factories",
                            line_range=LineRange(1, 2),
                            base_classes=[],
                            methods=[
                                FunctionInfo(
                                    name="sampleAggregationFactory",
                                    qualified_name="com.acme.Factories.sampleAggregationFactory()",
                                    line_range=LineRange(1, 1),
                                    parameters=[],
                                    decorators=[],
                                    docstring=None,
                                    is_method=True,
                                    parent_class="Factories",
                                ),
                                FunctionInfo(
                                    name="alternateFactory",
                                    qualified_name="com.acme.Factories.alternateFactory()",
                                    line_range=LineRange(2, 2),
                                    parameters=[],
                                    decorators=[],
                                    docstring=None,
                                    is_method=True,
                                    parent_class="Factories",
                                ),
                            ],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
                "src/node.java": StructuralMetadata(
                    source_name="node.java",
                    total_lines=1,
                    total_chars=0,
                    lines=[""],
                    line_char_offsets=[],
                    classes=[
                        ClassInfo(
                            name="SampleAggregationNode",
                            qualified_name="com.acme.SampleAggregationNode",
                            line_range=LineRange(1, 1),
                            base_classes=[],
                            methods=[],
                            decorators=[],
                            docstring=None,
                        )
                    ],
                ),
            },
            global_dependency_graph={
                "com.acme.GraphRegistry.register()": {"com.acme.Factories.sampleAggregationFactory()"},
                "com.acme.Factories.sampleAggregationFactory()": {"com.acme.SampleAggregationNode"},
                "com.acme.Factories.alternateFactory()": {"com.acme.AlternateNode"},
            },
            reverse_dependency_graph={
                "com.acme.Factories.sampleAggregationFactory()": {"com.acme.GraphRegistry.register()"},
                "com.acme.SampleAggregationNode": {"com.acme.Factories.sampleAggregationFactory()"},
                "com.acme.AlternateNode": {"com.acme.Factories.alternateFactory()"},
            },
            symbol_table={
                "com.acme.GraphRegistry": "src/graphs.java",
                "com.acme.GraphRegistry.register()": "src/graphs.java",
                "com.acme.Factories": "src/factories.java",
                "com.acme.Factories.sampleAggregationFactory()": "src/factories.java",
                "com.acme.Factories.alternateFactory()": "src/factories.java",
                "com.acme.SampleAggregationNode": "src/node.java",
            },
        )
        funcs = create_project_query_functions(index)

        result = funcs["get_call_chain"](
            "com.acme.GraphRegistry",
            "com.acme.SampleAggregationNode",
        )

        assert "chain" in result
        names = [step["name"] for step in result["chain"]]
        assert names == [
            "com.acme.GraphRegistry",
            "com.acme.GraphRegistry.register()",
            "com.acme.Factories.sampleAggregationFactory()",
            "com.acme.SampleAggregationNode",
        ]

    def test_graph_candidate_names_do_not_treat_framework_sources_as_symbol_aliases(self):
        index = ProjectIndex(
            root_path="/project",
            files={},
            global_dependency_graph={
                "__framework__.spring.boot:application:com.acme.SampleGraphApplication": {
                    "com.acme.ReportService"
                },
                "com.acme.SampleGraphApplication.main(String[])": set(),
            },
            reverse_dependency_graph={},
            symbol_table={},
        )
        engine = ProjectQueryEngine(index)

        candidates = engine._resolve_graph_candidate_names("com.acme.SampleGraphApplication")

        assert "__framework__.spring.boot:application:com.acme.SampleGraphApplication" not in candidates


# ---------------------------------------------------------------------------
# System prompt instructions
# ---------------------------------------------------------------------------


class TestStructuralQueryInstructions:
    """Verify the system prompt constant is well-formed."""

    def test_instructions_is_nonempty_string(self):
        assert isinstance(STRUCTURAL_QUERY_INSTRUCTIONS, str)
        assert len(STRUCTURAL_QUERY_INSTRUCTIONS) > 100

    def test_instructions_mentions_key_functions(self):
        assert "get_project_summary" in STRUCTURAL_QUERY_INSTRUCTIONS
        assert "get_function_source" in STRUCTURAL_QUERY_INSTRUCTIONS
        assert "search_codebase" in STRUCTURAL_QUERY_INSTRUCTIONS
        assert "get_change_impact" in STRUCTURAL_QUERY_INSTRUCTIONS
        assert "find_symbol" in STRUCTURAL_QUERY_INSTRUCTIONS


# ---------------------------------------------------------------------------
# compress_symbol_output coverage for get_call_chain shape
# ---------------------------------------------------------------------------


class TestCompressCallChain:
    """Verify compress_symbol_output handles {'chain': [...]} payload."""

    def test_chain_dict_gets_compressed_per_hop(self):
        from token_savior.server_runtime import compress_symbol_output

        payload = {
            "chain": [
                {"name": "A.run", "file": "a.py", "line": 10, "type": "method"},
                {"name": "B.step", "file": "b.py", "line": 22, "type": "method"},
                {"name": "helper", "file": "u.py", "line": 3, "type": "function"},
            ]
        }
        out = compress_symbol_output("get_call_chain", payload)
        # Each hop becomes one line with @F/@S/@T/@L tokens.
        lines = out.splitlines()
        assert len(lines) == 3
        assert "@F:a.py" in lines[0] and "@S:A.run" in lines[0] and "@L:10" in lines[0]
        assert "@F:u.py" in lines[2] and "@S:helper" in lines[2]

    def test_chain_error_is_passed_through(self):
        from token_savior.server_runtime import compress_symbol_output

        out = compress_symbol_output("get_call_chain", {"error": "no path"})
        assert "no path" in out


class TestCompressChangeImpact:
    """Verify compress_symbol_output handles {'direct': [...], 'transitive': [...]}."""

    def test_change_impact_tags_bucket_and_depth(self):
        from token_savior.server_runtime import compress_symbol_output

        payload = {
            "direct": [
                {"name": "A.run", "file": "a.py", "line": 10, "type": "method",
                 "confidence": 1.0, "depth": 1},
            ],
            "transitive": [
                {"name": "B.step", "file": "b.py", "line": 22, "type": "method",
                 "confidence": 0.6, "depth": 2},
                {"name": "helper", "file": "u.py", "line": 3, "type": "function",
                 "confidence": 0.36, "depth": 3},
            ],
        }
        out = compress_symbol_output("get_change_impact", payload)
        lines = out.splitlines()
        assert "## direct" in lines[0] and "depth=1" in lines[0]
        assert "@S:A.run" in out and "@L:10" in out
        assert "## transitive" in out
        assert "@S:B.step" in out and "@S:helper" in out


def test_get_full_context_intent_trims_and_keeps_pointer():
    """intent ranks deps by relevance, trims to _INTENT_KEEP + a recovery
    pointer -- lossless (the rest stays reachable via mode='full')."""
    from token_savior.server_handlers.code_nav import _INTENT_KEEP, _compact_full_context
    deps = [{"name": n} for n in
            ([f"noise_{i}" for i in range(20)] + ["validate_auth_token", "auth_middleware"])]
    res = {"name": "X", "dependents": deps}
    out = _compact_full_context(res, intent="how is the auth token validated")
    kept = out["dependents"]
    assert len(kept) == _INTENT_KEEP + 1          # trimmed + one pointer line
    assert any("ranked out" in str(x) for x in kept)
    assert any("auth_token" in str(x) for x in kept)   # relevant name surfaced
    # no intent -> unchanged behaviour: all names, no pointer
    plain = _compact_full_context(res)["dependents"]
    assert len(plain) == len(deps)
    assert not any("ranked out" in str(x) for x in plain)


def test_rank_by_intent_is_deterministic_and_stable():
    from token_savior.server_handlers.code_nav import _rank_by_intent
    names = ["parse", "auth_check", "log", "auth_token", "render"]
    a, dropped = _rank_by_intent(names, "auth token", keep=2)
    b, _ = _rank_by_intent(names, "auth token", keep=2)
    assert a == b                       # deterministic, no model
    assert "auth_token" in a and dropped == 3


def test_hints_off_respects_profile_and_explicit_override(monkeypatch):
    """optimized profile disables per-result hints by default (measured overhead);
    an explicit TS_NO_HINTS wins on any profile."""
    from token_savior.server_handlers.code_nav import _hints_off
    monkeypatch.delenv("TS_NO_HINTS", raising=False)
    monkeypatch.setenv("TOKEN_SAVIOR_PROFILE", "optimized")
    assert _hints_off() is True
    monkeypatch.setenv("TOKEN_SAVIOR_PROFILE", "full")
    assert _hints_off() is False
    # explicit override wins both ways
    monkeypatch.setenv("TS_NO_HINTS", "0")
    monkeypatch.setenv("TOKEN_SAVIOR_PROFILE", "optimized")
    assert _hints_off() is False
    monkeypatch.setenv("TS_NO_HINTS", "1")
    monkeypatch.setenv("TOKEN_SAVIOR_PROFILE", "full")
    assert _hints_off() is True
