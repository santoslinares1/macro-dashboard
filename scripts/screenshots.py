"""Saca capturas de la app corriendo en local (headless). Uso:
    python scripts/screenshots.py [base_url]
Requiere `pip install playwright` y Chrome/Chromium (usa el del sistema si existe)."""

import shutil
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
PAGES = [
    ("/", "01-inicio.png", True),
    ("/serie/arg-inflacion-mensual", "02-serie-pronostico.png", True),
    ("/serie/arg-tc-mayorista", "03-serie-tipo-de-cambio.png", False),
    ("/comparar/inflation_avg", "04-comparar-paises.png", False),
    ("/indicadores?q=inflacion", "05-buscador.png", False),
    ("/estado", "06-estado-de-datos.png", False),
    ("/docs", "07-api-docs.png", False),
    ("/serie/arg-brecha-blue", "08-brecha-cambiaria.png", True),
    ("/novedades", "09-novedades.png", True),
    ("/calendario?series=1", "10-calendario.png", True),
]

OUT.mkdir(parents=True, exist_ok=True)
chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"]) if chrome else p.chromium.launch()
    page = browser.new_page(viewport={"width": 1366, "height": 900}, device_scale_factor=1)
    for path, name, full in PAGES:
        page.goto(BASE + path, wait_until="networkidle")
        page.wait_for_timeout(800)
        page.screenshot(path=str(OUT / name), full_page=full)
        print("ok", name)
    browser.close()
