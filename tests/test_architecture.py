"""The layer rule (smartgrocer/layers.py): core never imports intelligence or
management; intelligence never imports management. Checked by reading every
module's import statements, so a future change that breaks the rule fails CI."""

import ast
from pathlib import Path

import pytest

from smartgrocer import layers

PKG = Path(__file__).resolve().parent.parent / "smartgrocer"


def _file(mod: str) -> Path:
    p = PKG.joinpath(*mod.split("."))
    return p / "__init__.py" if p.is_dir() else p.with_suffix(".py")


def _imports(path: Path) -> set[str]:
    """Modules imported from inside the smartgrocer package, relative or absolute."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    here = path.relative_to(PKG).with_suffix("").parts[:-1]
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = list(here[: len(here) - (node.level - 1)]) if node.level > 1 else list(here)
                mod = ".".join(base + ([node.module] if node.module else []))
                names = [mod + ("." if mod else "") + a.name for a in node.names] + ([mod] if mod else [])
            elif (node.module or "").startswith("smartgrocer"):
                mod = node.module[len("smartgrocer."):] if node.module != "smartgrocer" else ""
                names = [mod + ("." if mod else "") + a.name for a in node.names] + ([mod] if mod else [])
            else:
                continue
            found.update(n for n in names if n)
        elif isinstance(node, ast.Import):
            found.update(a.name[len("smartgrocer."):] for a in node.names if a.name.startswith("smartgrocer."))
    return found


def _in(layer_mods, name: str) -> bool:
    return any(name == m or name.startswith(m + ".") for m in layer_mods)


def test_every_listed_module_exists():
    for mod in layers.CORE + layers.INTELLIGENCE + layers.MANAGEMENT:
        assert _file(mod).exists(), mod


@pytest.mark.parametrize("mod", layers.CORE)
def test_core_never_imports_the_other_layers(mod):
    bad = {n for n in _imports(_file(mod)) if _in(layers.INTELLIGENCE, n) or _in(layers.MANAGEMENT, n)
           or n.startswith("intelligence") or n.startswith("management")}
    assert not bad, f"core module {mod} imports {sorted(bad)}"


@pytest.mark.parametrize("mod", layers.INTELLIGENCE)
def test_intelligence_never_imports_management(mod):
    bad = {n for n in _imports(_file(mod)) if _in(layers.MANAGEMENT, n) or n.startswith("management")}
    assert not bad, f"intelligence module {mod} imports {sorted(bad)}"


def test_layer_packages_load_modules_on_demand():
    from smartgrocer import core, intelligence, management
    assert core.pos.create_invoice and intelligence.segments.segment_customers
    assert management.exports.export
