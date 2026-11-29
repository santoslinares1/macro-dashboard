"""Saca capturas de la app corriendo en local (headless). Uso:
    python scripts/screenshots.py [base_url]
    python scripts/screenshots.py [base_url] --solo 11- --solo 12-   (solo las capturas cuyo nombre empieza así)
Requiere `pip install playwright` y Chrome/Chromium (usa el del sistema si existe)."""

import shutil
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

args = sys.argv[1:]
ONLY = [args[i + 1] for i, a in enumerate(args) if a == "--solo" and i + 1 < len(args)]
positional = [a for i, a in enumerate(args) if a != "--solo" and (i == 0 or args[i - 1] != "--solo")]
BASE = positional[0] if positional else "http://127.0.0.1:8000"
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
    ("/paises?pais=BRA&indicador=cpi_yoy", "11-paises.png", True),
    ("/paises?pais=URY&indicador=policy_rate", "12-paises-tasas.png", True),
    ("/paises?pais=PER&indicador=fx_var_12m", "13-paises-tipo-de-cambio.png", True),
]

OUT.mkdir(parents=True, exist_ok=True)
chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"]) if chrome else p.chromium.launch()
    page = browser.new_page(viewport={"width": 1366, "height": 900}, device_scale_factor=1)
    for path, name, full in PAGES:
        if ONLY and not any(name.startswith(o) for o in ONLY):
            continue
        page.goto(BASE + path, wait_until="networkidle")
        page.wait_for_timeout(800)
        page.screenshot(path=str(OUT / name), full_page=full)
        print("ok", name)
    browser.close()
