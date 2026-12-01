"""Regex-based C# annotator (best-effort).

Handles common C# patterns: class/interface/struct/enum/record declarations,
method and constructor detection, using directives, [Attributes], and
/// XML doc comments.
"""

import re

from token_savior.brace_matcher import find_brace_end_csharp as _find_brace_end
from token_savior.models import (
    ClassInfo,
    FunctionInfo,
    ImportInfo,
    LineRange,
    StructuralMetadata,
    build_line_char_offsets,
)

# ---------------------------------------------------------------------------
# Using directive detection
# ---------------------------------------------------------------------------

_USING_ALIAS_RE = re.compile(r"^\s*(?:global\s+)?using\s+(\w+)\s*=\s*([^;]+);")
_USING_STATIC_RE = re.compile(r"^\s*(?:global\s+)?using\s+static\s+([^;]+);")
_USING_RE = re.compile(r"^\s*(?:global\s+)?using\s+([^;=]+);")


def _parse_using_directives(lines: list[str]) -> list[ImportInfo]:
    imports: list[ImportInfo] = []
    for i, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        if not (stripped.startswith(("using ", "global using "))):
            continue

        # Alias: using Alias = Namespace.Type;
        m = _USING_ALIAS_RE.match(stripped)
        if m:
            alias = m.group(1).strip()
            module = m.group(2).strip()
            imports.append(
                ImportInfo(
                    module=module,
                    names=[],
                    alias=alias,
                    line_number=i + 1,
                    is_from_import=False,
                )
            )
            continue

        # Static: using static System.Math;
        m = _USING_STATIC_RE.match(stripped)
        if m:
            module = m.group(1).strip()
            imports.append(
                ImportInfo(
                    module=module,
                    names=["*"],
                    alias=None,
                    line_number=i + 1,
                    is_from_import=True,
                )
            )
            continue

        # Simple: using System.Collections.Generic;
        m = _USING_RE.match(stripped)
        if m:
            module = m.group(1).strip()
            # Skip if it accidentally matches a using statement (block)
            if module.startswith(("(", "var ")):
                continue
            imports.append(
                ImportInfo(
                    module=module,
                    names=[],
                    alias=None,
                    line_number=i + 1,
                    is_from_import=False,
                )
            )

    return imports


# ---------------------------------------------------------------------------
# Attribute / XML doc-comment collection
# ---------------------------------------------------------------------------


def _collect_attrs_and_docs(lines: list[str], decl_line_0: int) -> tuple[list[str], str | None]:
    """Collect [Attribute] and /// XML doc comments above a declaration."""
    attrs: list[str] = []
    doc_lines: list[str] = []
    j = decl_line_0 - 1
    while j >= 0:
        stripped = lines[j].strip()
        if stripped.startswith("///"):
            # Strip the /// prefix and any XML tags for a clean docstring
            content = stripped[3:].strip()
            doc_lines.insert(0, content)
            j -= 1
        elif stripped.startswith("[") and "]" in stripped:
            # Extract attribute name from [Name] or [Name(...)]
            attr_match = re.match(r"\[(\w+)", stripped)
            if attr_match:
                attrs.insert(0, attr_match.group(1))
            j -= 1
        else:
            break
    docstring = "\n".join(doc_lines) if doc_lines else None
    return attrs, docstring


# ---------------------------------------------------------------------------
# Parameter extraction
# ---------------------------------------------------------------------------


def _extract_params(raw: str) -> list[str]:
    """Extract parameter names from a C# parameter list string.
    Handles generic depth <T,U>, ref/out/in/params modifiers."""
    params: list[str] = []
    if not raw.strip():
        return params

    # Split on commas, respecting generic angle brackets
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for ch in raw:
        if ch in ("<", "("):
            depth += 1
            current.append(ch)
        elif ch in (">", ")"):
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    remainder = "".join(current).strip()
    if remainder:
        parts.append(remainder)

    for part in parts:
        part = part.strip()
        if not part:
            continue
        # Remove modifiers: ref, out, in, params, this (extension methods)
        for mod in ("ref ", "out ", "in ", "params ", "this "):
            if part.startswith(mod):
                part = part[len(mod) :].strip()
        # Remove default value: "int x = 5" -> "int x"
        eq_idx = part.find("=")
        if eq_idx > 0:
            part = part[:eq_idx].strip()
        # Last token is the parameter name: "int x" -> "x", "List<int> items" -> "items"
        tokens = part.split()
        if tokens:
            name = tokens[-1]
            # Strip any trailing array brackets
            name = name.rstrip("[]")
            if name and name.isidentifier():
                params.append(name)

    return params


# ---------------------------------------------------------------------------
# Regex patterns
# ---------------------------------------------------------------------------

# Namespace: namespace Foo.Bar { OR namespace Foo.Bar;
_NAMESPACE_RE = re.compile(r"^\s*namespace\s+([\w.]+)")

# Type declaration: [modifiers] [partial] (class|interface|struct|enum|record [class|struct]) Name<T> [: Base, IFace]
#
# The regex is matched against the *joined header* (see ``_match_type_header``):
# every line of the declaration up to and including the one holding the opening
# brace or the terminating semicolon, joined with single spaces. That makes
# Allman braces, base lists / ``where`` clauses on following lines and positional
# records with multi-line parameter lists all look like a single line here.
_TYPE_RE = re.compile(
    r"^\s*"
    r"(?:(?:public|private|protected|internal|static|abstract|sealed|partial|new|readonly|unsafe|file|ref)\s+)*"
    r"(?:(?:record)\s+)?"  # record class / record struct
    r"(class|interface|struct|enum|record)\s+"
    r"(\w+)"  # name
    r"(?:\s*<[^>]*>)?"  # optional generic params
    r"(?:\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\))?"  # optional positional record / primary ctor params
    r"(?:\s*:\s*([^{;]+?))?"  # optional base list
    r"\s*(?:\{|;|where\s)"  # opening brace, semicolon, or where clause
)

# Cheap pre-filter on the first line of a declaration: type keyword + name.
_TYPE_START_RE = re.compile(
    r"^\s*"
    r"(?:(?:public|private|protected|internal|static|abstract|sealed|partial|new|readonly|unsafe|file|ref)\s+)*"
    r"(?:record\s+)?(?:class|interface|struct|enum|record)\s+\w+"
)

_LEADING_ATTRS_RE = re.compile(r"^\s*(?:\[[^\]]*\]\s*)+")

# A declaration header never spans more lines than this.
_MAX_HEADER_LINES = 40


def _strip_line_comment(line: str) -> str:
    """Drop a trailing // comment (best effort, ignores // inside string literals)."""
    idx = line.find("//")
    if idx < 0:
        return line
    if line.count('"', 0, idx) % 2:
        return line
    return line[:idx]


def _match_type_header(
    lines: list[str], i: int
) -> tuple[re.Match, int, str] | None:
    """Match a type declaration starting at line ``i``.

    Returns ``(match, header_end, terminator)`` where ``header_end`` is the
    0-based index of the line that holds the opening ``{`` or terminating ``;``
    and ``terminator`` is that character; or ``None`` when line ``i`` does not
    start a type declaration.
    """
    first = _LEADING_ATTRS_RE.sub("", lines[i], count=1)
    if not _TYPE_START_RE.match(first):
        return None

    parts: list[str] = []
    paren = 0
    last = min(len(lines), i + _MAX_HEADER_LINES)
    for k in range(i, last):
        text = _strip_line_comment(first if k == i else lines[k])
        end_col: int | None = None
        term = ""
        for col, ch in enumerate(text):
            if ch == "(":
                paren += 1
            elif ch == ")":
                paren -= 1
            elif paren <= 0 and ch in "{;":
                end_col, term = col, ch
                break
        if end_col is not None:
            parts.append(text[: end_col + 1])
            m = _TYPE_RE.match(" ".join(p.strip() for p in parts))
            if m is None:
                return None
            return m, k, term
        parts.append(text)
    return None


# Method/constructor: [modifiers] ReturnType Name<T>(params) { or => or ;
# We match: [modifiers] <identifier> <identifier>(<...>) to distinguish from control flow
_METHOD_RE = re.compile(
    r"^\s*"
    r"(?:(?:public|private|protected|internal|static|abstract|virtual|override|sealed|async|extern|new|partial|unsafe|readonly)\s+)*"
    r"(?:[\w<>\[\]?,.\s]+?\s+)?"  # return type (optional for constructors)
    r"(\w+)"  # method/constructor name
    r"\s*(?:<[^>]*>)?\s*"  # optional generic params
    r"\("  # opening paren
)

# Keywords that look like method calls but aren't
_NOT_METHOD_NAMES = frozenset(
    {
        "if",
        "else",
        "for",
        "foreach",
        "while",
        "switch",
        "return",
        "new",
        "throw",
        "using",
        "lock",
        "catch",
        "typeof",
        "sizeof",
        "nameof",
        "default",
        "when",
        "where",
        "yield",
        "await",
        "checked",
        "unchecked",
        "fixed",
        "stackalloc",
        "base",
        "this",
        "var",
        "get",
        "set",
        "add",
        "remove",
        "value",
        "from",
        "select",
        "group",
        "into",
        "orderby",
        "join",
        "let",
        "on",
        "equals",
        "by",
        "ascending",
        "descending",
    }
)


def _find_method_params(lines: list[str], start_line_0: int) -> tuple[str, int]:
    """Extract the parameter string from a method declaration.
    Returns (param_string, line_index_after_params)."""
    depth = 0
    collecting = False
    param_chars: list[str] = []
    for line_idx in range(start_line_0, len(lines)):
        line = lines[line_idx]
        for ch in line:
            if ch == "(":
                if collecting:
                    param_chars.append(ch)
                depth += 1
                if depth == 1:
                    collecting = True
            elif ch == ")":
                depth -= 1
                if depth == 0 and collecting:
                    return "".join(param_chars), line_idx
                if collecting:
                    param_chars.append(ch)
            elif collecting:
                param_chars.append(ch)
    return "".join(param_chars), start_line_0


def _is_method_line(stripped: str, class_name: str | None) -> re.Match | None:
    """Check if a line looks like a method or constructor declaration.
    Returns the match object if it is, None otherwise."""
    # Quick reject: must contain '('
    if "(" not in stripped:
        return None

    m = _METHOD_RE.match(stripped)
    if not m:
        return None

    name = m.group(1)

    # Reject C# keywords
    if name in _NOT_METHOD_NAMES:
        return None

    return m


# ---------------------------------------------------------------------------
# Handler: namespace (skip, not emitted)
# ---------------------------------------------------------------------------


def _handle_csharp_namespace(lines: list[str], i: int, total_lines: int) -> int | None:
    """Handle a namespace declaration. Returns next line index or None if not a match."""
    stripped = lines[i].strip()
    ns_m = _NAMESPACE_RE.match(stripped)
    if not ns_m:
        return None
    if stripped.rstrip().endswith(";"):
        return i + 1
    if "{" in stripped:
        return i + 1
    if i + 1 < total_lines and "{" in lines[i + 1].strip():
        return i + 2
    return i + 1


# ---------------------------------------------------------------------------
# Handler: find method end
# ---------------------------------------------------------------------------


_METHOD_TERMINATOR_RE = re.compile(r"\{|=>|;")


def _find_method_end(lines: list[str], j: int, boundary: int) -> int:
    """Find the end line of a method starting at j, bounded by boundary.

    The parameter list may span several lines; the body kind is decided by the
    first ``{``, ``=>`` or ``;`` found after the closing parenthesis (so a
    bodiless ``void A();`` is not glued to the next method's body).
    """
    _, params_end = _find_method_params(lines, j)

    # Text after the closing paren of the parameter list.
    depth = 0
    seen_open = False
    tail = ""
    for idx in range(j, params_end + 1):
        line = lines[idx]
        for col, ch in enumerate(line):
            if ch == "(":
                depth += 1
                seen_open = True
            elif ch == ")":
                depth -= 1
                if seen_open and depth == 0 and idx == params_end:
                    tail = line[col + 1 :]
                    break
        if tail or (idx == params_end):
            break
    scan_end = min(params_end + 3, boundary)
    tail_lines = [tail] + [lines[k] for k in range(params_end + 1, scan_end + 1)]

    for offset, text in enumerate(tail_lines):
        m = _METHOD_TERMINATOR_RE.search(_strip_line_comment(text))
        if not m:
            continue
        line_idx = params_end + offset
        if m.group(0) == "{":
            return _find_brace_end(lines, line_idx)
        if m.group(0) == "=>":
            end = line_idx
            while end < boundary and ";" not in lines[end]:
                end += 1
            return end
        return line_idx  # ';'

    # Nothing found nearby: fall back to the next semicolon.
    end = params_end
    while end < boundary and ";" not in lines[end]:
        end += 1
    return end


# ---------------------------------------------------------------------------
# Handler: extract methods from type body
# ---------------------------------------------------------------------------


def _extract_type_methods(
    lines: list[str],
    type_name: str,
    body_start: int,
    type_end: int,
    total_lines: int,
    consumed: set[int],
    functions: list[FunctionInfo],
) -> list[FunctionInfo]:
    """Extract method declarations from inside a type body. Returns list of methods found."""
    type_methods: list[FunctionInfo] = []
    j = body_start
    while j < type_end:
        if j in consumed:
            j += 1
            continue

        mline = lines[j].strip()

        # Skip nested types
        nested = _match_type_header(lines, j)
        if nested:
            _, nested_hdr, nested_term = nested
            nested_end = _find_brace_end(lines, nested_hdr) if nested_term == "{" else nested_hdr
            for k in range(j, nested_end + 1):
                consumed.add(k)
            j = nested_end + 1
            continue

        # Skip empty, comments, attributes, doc comments
        if (
            not mline or mline.startswith(("//", "/*", "[", "///"))
        ):
            j += 1
            continue

        method_m = _is_method_line(mline, type_name)
        if method_m:
            method_name = method_m.group(1)
            method_attrs, method_doc = _collect_attrs_and_docs(lines, j)
            param_str, _ = _find_method_params(lines, j)
            params = _extract_params(param_str)
            method_end = _find_method_end(lines, j, type_end)

            func_info = FunctionInfo(
                name=method_name,
                qualified_name=f"{type_name}.{method_name}",
                line_range=LineRange(start=j + 1, end=method_end + 1),
                parameters=params,
                decorators=method_attrs,
                docstring=method_doc,
                is_method=True,
                parent_class=type_name,
            )
            functions.append(func_info)
            type_methods.append(func_info)

            for k in range(j, method_end + 1):
                consumed.add(k)
            j = method_end + 1
            continue

        j += 1

    return type_methods


# ---------------------------------------------------------------------------
# Handler: type declaration (class, interface, struct, enum, record)
# ---------------------------------------------------------------------------


def _handle_csharp_type(
    lines: list[str],
    i: int,
    total_lines: int,
    consumed: set[int],
    functions: list[FunctionInfo],
    classes: list[ClassInfo],
) -> int | None:
    """Handle a type declaration at line i. Returns next line index or None if not a match."""
    header = _match_type_header(lines, i)
    if header is None:
        return None
    type_m, hdr_end, terminator = header

    type_kind = type_m.group(1)
    type_name = type_m.group(2)
    base_str = type_m.group(3)

    attrs, docstring = _collect_attrs_and_docs(lines, i)
    base_classes = _parse_base_classes(base_str)

    if terminator == ";":
        # Bodiless: ``record Foo(int X);`` / ``class Foo;``
        for k in range(i, hdr_end + 1):
            consumed.add(k)
        classes.append(
            ClassInfo(
                name=type_name,
                line_range=LineRange(start=i + 1, end=hdr_end + 1),
                base_classes=base_classes,
                methods=[],
                decorators=attrs,
                docstring=docstring,
            )
        )
        return hdr_end + 1

    type_end = _find_brace_end(lines, hdr_end)

    # Extract methods within the type body (skip enums)
    type_methods: list[FunctionInfo] = []
    if type_kind != "enum":
        type_methods = _extract_type_methods(
            lines, type_name, hdr_end + 1, type_end, total_lines, consumed, functions
        )

    classes.append(
        ClassInfo(
            name=type_name,
            line_range=LineRange(start=i + 1, end=type_end + 1),
            base_classes=base_classes,
            methods=type_methods,
            decorators=attrs,
            docstring=docstring,
        )
    )

    for k in range(i, type_end + 1):
        consumed.add(k)
    return type_end + 1


def _parse_base_classes(base_str: str | None) -> list[str]:
    """Parse base classes/interfaces from a type declaration's base list string."""
    base_classes: list[str] = []
    if not base_str:
        return base_classes
    for base in base_str.split(","):
        base = base.strip()
        base = re.sub(r"<.*>", "", base).strip()
        base = re.sub(r"\(.*$", "", base).strip()
        if base.startswith("where ") or not base:
            continue
        if base and base[0].isupper():
            base_classes.append(base)
    return base_classes


# ---------------------------------------------------------------------------
# Handler: top-level function (C# 9+)
# ---------------------------------------------------------------------------


def _handle_csharp_toplevel_fn(
    lines: list[str],
    i: int,
    total_lines: int,
    consumed: set[int],
    functions: list[FunctionInfo],
) -> int | None:
    """Handle a top-level function at line i. Returns next line index or None if not a match."""
    stripped = lines[i].strip()
    method_m = _is_method_line(stripped, None)
    if not method_m:
        return None

    name = method_m.group(1)
    attrs, docstring = _collect_attrs_and_docs(lines, i)
    param_str, _ = _find_method_params(lines, i)
    params = _extract_params(param_str)

    end_0 = _find_method_end(lines, i, total_lines - 1)

    functions.append(
        FunctionInfo(
            name=name,
            qualified_name=name,
            line_range=LineRange(start=i + 1, end=end_0 + 1),
            parameters=params,
            decorators=attrs,
            docstring=docstring,
            is_method=False,
            parent_class=None,
        )
    )

    for k in range(i, end_0 + 1):
        consumed.add(k)
    return end_0 + 1


# ---------------------------------------------------------------------------
# Skip predicates
# ---------------------------------------------------------------------------


def _should_skip_pass1(stripped: str) -> bool:
    """Return True if line should be skipped in pass 1."""
    if not stripped:
        return True
    if stripped.startswith(("//", "/*")):
        return True
    if stripped.startswith(("using ", "global using ")):
        return True
    return stripped.startswith(("[", "///"))


def _should_skip_pass2(stripped: str) -> bool:
    """Return True if line should be skipped in pass 2."""
    if not stripped:
        return True
    for prefix in ("//", "/*", "[", "///", "using ", "global using ", "namespace "):
        if stripped.startswith(prefix):
            return True
    return False


# ---------------------------------------------------------------------------
# Main annotator
# ---------------------------------------------------------------------------


def annotate_csharp(source: str, source_name: str = "<source>") -> StructuralMetadata:
    """Parse C# source and extract structural metadata using regex.

    Detects:
      - using directives (simple, static, alias, global)
      - namespace declarations (block and file-scoped)
      - type declarations: class, interface, struct, enum, record
      - method and constructor declarations within types
      - [Attribute] decorators and /// XML doc comments
    """
    lines = source.split("\n")
    total_lines = len(lines)
    total_chars = len(source)
    line_offsets = build_line_char_offsets(lines)

    imports = _parse_using_directives(lines)

    functions: list[FunctionInfo] = []
    classes: list[ClassInfo] = []

    consumed: set[int] = set()

    # Pass 1: Detect type declarations and extract methods within them
    i = 0
    while i < total_lines:
        if i in consumed:
            i += 1
            continue

        stripped = lines[i].strip()

        if _should_skip_pass1(stripped) and not (
            stripped.startswith("[") and _match_type_header(lines, i)
        ):
            i += 1
            continue

        # Skip namespace declarations
        next_i = _handle_csharp_namespace(lines, i, total_lines)
        if next_i is not None:
            i = next_i
            continue

        # Type declaration
        next_i = _handle_csharp_type(lines, i, total_lines, consumed, functions, classes)
        if next_i is not None:
            i = next_i
            continue

        i += 1

    # Pass 2: Detect top-level functions (C# 9+ top-level statements)
    i = 0
    while i < total_lines:
        if i in consumed:
            i += 1
            continue

        stripped = lines[i].strip()
        if _should_skip_pass2(stripped):
            i += 1
            continue

        next_i = _handle_csharp_toplevel_fn(lines, i, total_lines, consumed, functions)
        if next_i is not None:
            i = next_i
            continue

        i += 1

    return StructuralMetadata(
        source_name=source_name,
        total_lines=total_lines,
        total_chars=total_chars,
        lines=lines,
        line_char_offsets=line_offsets,
        functions=functions,
        classes=classes,
        imports=imports,
    )
