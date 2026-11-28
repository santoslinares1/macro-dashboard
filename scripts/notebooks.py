"""Ejecuta los notebooks de notebooks/ contra data/macro.db y exporta HTML y Markdown a docs/analisis/.

    python scripts/notebooks.py            # ejecuta y exporta todo
    python scripts/notebooks.py --no-run   # solo exporta lo que ya está ejecutado

Requiere las dependencias de desarrollo (jupyter, matplotlib): pip install -r requirements-dev.txt
"""

from __future__ import annotations

import argparse
from pathlib import Path

import nbformat
from nbconvert import HTMLExporter, MarkdownExporter
from nbconvert.preprocessors import ExecutePreprocessor

ROOT = Path(__file__).resolve().parent.parent
NOTEBOOKS = ROOT / "notebooks"
OUT = ROOT / "docs" / "analisis"


def run(path: Path) -> nbformat.NotebookNode:
    nb = nbformat.read(path, as_version=4)
    # Se ejecuta con el kernel "python3" del entorno que corre este script.
    ExecutePreprocessor(timeout=300, kernel_name="python3").preprocess(nb, {"metadata": {"path": str(NOTEBOOKS)}})
    nb.metadata["kernelspec"] = {"display_name": "Python 3", "language": "python", "name": "python3"}
    nbformat.write(nb, path)
    return nb


def export(nb: nbformat.NotebookNode, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    html, _ = HTMLExporter().from_notebook_node(nb, resources={"metadata": {"name": name}})
    (OUT / f"{name}.html").write_text(html, encoding="utf-8")
    md, res = MarkdownExporter().from_notebook_node(nb, resources={"output_files_dir": f"{name}_files"})
    (OUT / f"{name}.md").write_text(md, encoding="utf-8")
    for fname, data in (res.get("outputs") or {}).items():
        target = OUT / fname
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--no-run", action="store_true", help="no ejecutar, solo exportar")
    args = p.parse_args()
    for path in sorted(NOTEBOOKS.glob("*.ipynb")):
        print("->", path.name)
        nb = nbformat.read(path, as_version=4) if args.no_run else run(path)
        export(nb, path.stem)


if __name__ == "__main__":
    main()
