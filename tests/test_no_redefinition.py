"""A module defines each top-level name once. A merge once left a second, identical copy of four
proxy functions (ADR-0062's unknown outcomes), which hid nothing only by luck."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_module_defines_a_top_level_function_or_class_twice():
    twice = []
    for p in sorted([*(ROOT / "src").rglob("*.py"), *(ROOT / "tools").rglob("*.py")]):
        seen: dict[str, int] = {}
        for n in ast.parse(p.read_text()).body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if n.name in seen:
                    twice.append(f"{p.relative_to(ROOT)}:{n.lineno}: {n.name} (first at line {seen[n.name]})")
                seen.setdefault(n.name, n.lineno)
    assert not twice, "defined twice; keep one (a merge may have joined two copies):\n" + "\n".join(twice)
