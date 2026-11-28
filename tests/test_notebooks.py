"""Los notebooks se entregan ejecutados: sin errores, con salidas y con gráficos."""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
NOTEBOOKS = sorted((ROOT / "notebooks").glob("*.ipynb"))


def test_there_are_notebooks_and_exports():
    assert len(NOTEBOOKS) >= 2
    for nb in NOTEBOOKS:
        assert (ROOT / "docs" / "analisis" / f"{nb.stem}.md").exists()
        assert (ROOT / "docs" / "analisis" / f"{nb.stem}.html").exists()


@pytest.mark.parametrize("path", NOTEBOOKS, ids=lambda p: p.stem)
def test_notebook_is_executed_and_clean(path):
    nb = json.loads(path.read_text(encoding="utf-8"))
    code = [c for c in nb["cells"] if c["cell_type"] == "code"]
    assert code and all(c["execution_count"] for c in code), "hay celdas sin ejecutar"
    outputs = [o for c in code for o in c["outputs"]]
    assert not [o for o in outputs if o["output_type"] == "error"]
    assert any("image/png" in o.get("data", {}) for o in outputs), "no hay gráficos guardados"
    text = "".join(c["source"] if isinstance(c["source"], str) else "".join(c["source"])
                   for c in nb["cells"] if c["cell_type"] == "markdown")
    assert "—" not in text  # sin rayas largas en el texto
    # El notebook lee la base del proyecto, no archivos externos ni datos escritos a mano.
    src = "".join("".join(c["source"]) for c in code)
    assert "macro.db" in src and "http" not in src
