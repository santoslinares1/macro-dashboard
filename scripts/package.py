"""Arma ../macro-dashboard.zip con el repo (incluye .git y la base sembrada, excluye el venv)."""

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT.parent / f"{ROOT.name}.zip"
EXCLUDE_DIRS = {".venv", "venv", "__pycache__", ".pytest_cache", "node_modules"}

with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if any(part in EXCLUDE_DIRS for part in rel.parts) or p.is_dir():
            continue
        z.write(p, Path(ROOT.name) / rel)
print(f"{OUT} ({OUT.stat().st_size / 1e6:.1f} MB)")
