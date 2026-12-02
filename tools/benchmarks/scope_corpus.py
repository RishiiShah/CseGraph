"""Frozen independent scope fixtures from the 2026-11-26 CLI audit."""

from __future__ import annotations

from typing import Any

SPECS: list[dict[str, Any]] = []


def spec(name, sources, seed, dependencies=(), callers=(), tests=(), cascade=()):
    # Each tuple is (symbol, role, path), declared before running CseGraph.
    target = ("focus", "target", seed)
    expected = {
        "definition": [target],
        "dependencies": [target, *dependencies],
        "callers": [target, *callers],
        "tests": [target, *tests],
        "cascade": [target, *callers, *cascade],
    }
    SPECS.append(dict(name=name, sources=sources, seed=seed, expected=expected))


noise = "\n".join(f"def noise_{i}():\n    return 'DISCONNECTED_NOISE_{i}'\n" for i in range(12))
spec(
    "isolated",
    {"core.py": "def focus(value):\n    return value + 1\n", "noise.py": noise},
    "core.py",
)
for count in (2, 8):
    sources = {
        "core.py": "from shared import clean\n\ndef focus(value):\n    return clean(value)\n",
        "shared.py": "def clean(value):\n    return value.strip()\n",
        "shared_client.py": "from shared import clean\n\ndef preview(value):\n    return clean(value)\n",
        "gateway.py": "from caller_0 import run_0\n\ndef entry(value):\n    return run_0(value)\n",
        "tests/test_core.py": "from core import focus\n\ndef test_focus():\n    assert focus(' a ') == 'a'\n",
        "noise.py": noise,
    }
    for i in range(count):
        sources[f"caller_{i}.py"] = (
            f"from core import focus\n\ndef run_{i}(value):\n    return focus(value)\n"
        )
    spec(
        f"python_fanout_{count}",
        sources,
        "core.py",
        dependencies=[("clean", "dependency", "shared.py")],
        callers=[(f"run_{i}", "caller", f"caller_{i}.py") for i in range(count)],
        tests=[("test_focus", "test", "tests/test_core.py")],
        cascade=[("entry", "caller", "gateway.py")],
    )

spec(
    "monolith",
    {
        "core.py": "def focus(value):\n    return value + 1\n\n"
        + "\n".join(
            f"def unrelated_{i}():\n    return 'SAME_FILE_UNRELATED_{i}'\n" for i in range(20)
        ),
        "observer.py": "from core import unrelated_0\n\ndef observe():\n    return unrelated_0()\n",
        "noise.py": noise,
    },
    "core.py",
)

spec(
    "typescript_shared",
    {
        "core.ts": "import { clean } from './shared';\n\nexport function focus(value: string) {\n  return clean(value);\n}\n",
        "shared.ts": "export function clean(value: string) {\n  return value.trim();\n}\n",
        "client.ts": "import { focus } from './core';\n\nexport function run(value: string) {\n  return focus(value);\n}\n",
        "gateway.ts": "import { run } from './client';\n\nexport function entry(value: string) {\n  return run(value);\n}\n",
        "sharedClient.ts": "import { clean } from './shared';\n\nexport function preview(value: string) {\n  return clean(value);\n}\n",
        "core.test.ts": "import { focus } from './core';\n\nexport function testFocus() {\n  if (focus(' a ') !== 'a') throw new Error('clean');\n}\n",
        "noise.ts": "export function noise() { return 'DISCONNECTED_NOISE'; }\n",
    },
    "core.ts",
    dependencies=[("clean", "dependency", "shared.ts")],
    callers=[("run", "caller", "client.ts")],
    tests=[("testFocus", "test", "core.test.ts")],
    cascade=[("entry", "caller", "gateway.ts")],
)

TASKS = {
    "definition": "Show only the definition of focus",
    "dependencies": "Inspect only immediate dependencies of focus",
    "callers": "Inspect only immediate callers of focus",
    "tests": "Inspect only immediate tests of focus",
    "cascade": "Inspect only cascading callers of focus",
}

# Additional case prompted by the span metric's micrograd finding. The original
# five SPECS above remain byte-for-byte equivalent to the frozen audit data.
_class_sources = {
    "core.py": "from boxes import Box\n\ndef focus(value):\n    return Box(value)\n",
    "boxes.py": "class Box:\n    def __init__(self, value):\n        self.value = value\n\n"
    + "\n".join(
        f"    def unrelated_{i}(self):\n        return 'CLASS_UNRELATED_{i}'\n" for i in range(15)
    ),
}
_focus = ("focus", "target", "core.py")
ADDITIONAL_SPECS: list[dict[str, Any]] = [
    {
        "name": "class_constructor",
        "seed": "core.py",
        "sources": _class_sources,
        "ranges": {"boxes.py::Box": [1, 1], "boxes.py::Box.__init__": [2, 3]},
        "expected": {
            "definition": [_focus],
            "dependencies": [
                _focus,
                ("Box", "dependency", "boxes.py"),
                ("Box.__init__", "dependency", "boxes.py"),
            ],
            "callers": [_focus],
            "tests": [_focus],
            "cascade": [_focus],
        },
    }
]
