"""3.5: the till screens were split out of gui/screens.py into gui/views/.
screens.py must keep re-exporting every screen, dialog and helper, so
nothing that uses `screens.X` breaks."""

import ast
from pathlib import Path

GUI = Path(__file__).resolve().parents[1] / "smartgrocer" / "gui"


def _top_names(path):
    out = set()
    for n in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.Assign):
            out |= {t.id for t in n.targets if isinstance(t, ast.Name)}
    return out


def test_facade_reexports_every_view_name():
    facade = ast.parse((GUI / "screens.py").read_text(encoding="utf-8"))
    exported = {a.asname or a.name for n in facade.body if isinstance(n, ast.ImportFrom) for a in n.names}
    defined = set()
    for f in (GUI / "views").glob("*.py"):
        defined |= _top_names(f)
    assert defined - exported == set()


def test_each_view_module_is_small_enough():
    for f in (GUI / "views").glob("*.py"):
        assert len(f.read_text(encoding="utf-8").splitlines()) < 2500, f.name


def test_views_use_package_relative_imports():
    # moved code must reach smartgrocer.* with '...' (it now sits one level deeper)
    for f in (GUI / "views").glob("*.py"):
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.ImportFrom) and n.level == 2 and n.module not in (None, "theme", "screens", "screens_ext",
                                                                                     "customer_display"):
                raise AssertionError(f"{f.name}: 'from ..{n.module}' should be 'from ...{n.module}'")
