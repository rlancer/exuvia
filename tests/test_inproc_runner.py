"""tests/inproc_runner.py: a node run inside pytest leaves none of its project behind for the next one."""

from __future__ import annotations

import asyncio
import importlib
import sys
from pathlib import Path

import pytest

from exuvia.workspace import Workspace

NODE = """
import exuvia

@exuvia.node
def said():
    import pandas as pd
    from lib import helper
    return pd.DataFrame({"word": [helper.WORD]})
"""


def said(root: Path, word: str) -> str:
    (root / "nodes").mkdir(parents=True)
    (root / "lib").mkdir()
    (root / "nodes" / "said.py").write_text(NODE, encoding="utf-8")
    (root / "lib" / "helper.py").write_text(f"WORD = {word!r}\n", encoding="utf-8")

    async def go():
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            [done] = (await ws.run(["said"])).values()
            assert done["status"] == "success", done["error"]
            return ws.query("select word from said")["rows"][0][0]
        finally:
            ws.store.close()

    return asyncio.run(go())


@pytest.mark.parametrize("imported", [False, True], ids=["on-the-path", "imported"])
def test_two_projects_with_a_lib_keep_their_own_helpers(tmp_path, monkeypatch, imported):
    # Another folder's `lib` that a test put on the path, as test_run_identity.py does.
    (tmp_path / "other" / "lib").mkdir(parents=True)
    monkeypatch.syspath_prepend(tmp_path / "other")
    for name in [n for n in sys.modules if n == "lib" or n.startswith("lib.")]:
        monkeypatch.delitem(sys.modules, name)
    if imported:
        importlib.import_module("lib")
    assert said(tmp_path / "one", "first") == "first"
    assert said(tmp_path / "two", "second") == "second"
    sys.modules.pop("lib", None)
