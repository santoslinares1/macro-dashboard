"""Avisos de la última corrida: resumen en Markdown, Telegram y mail.

Uso (lo llama el workflow diario después de la ingesta):

    python -m macro.notify --out alerts-summary.md

Qué hace:
  * Toma las novedades de la última corrida de ingesta (si no detectó nada, no avisa). Por defecto deja afuera las
    series diarias (cotizaciones, reservas), que cambian todos los días y harían ruido;
    con --include-daily se incluyen.
  * Escribe el resumen en el archivo de --out (el workflow lo usa para el issue) y en
    $GITHUB_STEP_SUMMARY si existe.
  * Telegram: si están TELEGRAM_BOT_TOKEN y TELEGRAM_CHAT_ID.
  * Mail: si están SMTP_HOST y ALERT_EMAIL_TO (opcionales SMTP_PORT, SMTP_USER,
    SMTP_PASSWORD, ALERT_EMAIL_FROM).
  * Si no hay novedades o faltan las variables, ese canal no hace nada. Un canal que falla
    se registra y no corta a los demás.
"""

from __future__ import annotations

import argparse
import logging
import os
import smtplib
import sys
from email.message import EmailMessage

import httpx

from . import alerts, db

log = logging.getLogger("macro.notify")

TELEGRAM_LIMIT = 4000


def select(conn, run_id: int | None = None, include_daily: bool = False) -> tuple[int | None, list[dict]]:
    run_id = run_id or alerts.latest_run(conn)
    if run_id is None:
        return None, []
    freqs = None if include_daily else ["M", "Q", "A"]
    items = alerts.list_alerts(conn, limit=500, run_id=run_id, frequencies=freqs)
    # Orden de lectura: primero datos nuevos, después revisiones, por país y nombre.
    items.sort(key=lambda a: (a["kind"] != "new", a["country"] != "ARG", a["name"]))
    return run_id, items


def render_markdown(items: list[dict], base_url: str = "") -> str:
    if not items:
        return ""
    base = base_url.rstrip("/")
    lines = ["## Novedades de datos", ""]
    for kind, label in (("new", "Datos nuevos"), ("revision", "Revisiones")):
        group = [a for a in items if a["kind"] == kind]
        if not group:
            continue
        lines += [f"### {label}", ""]
        for a in group:
            link = f"[{a['title']}]({base}{a['link']})" if base else a["title"]
            ch = f" ({a['change_text']} contra el anterior)" if a["change_text"] else ""
            lines.append(f"- {link}{ch}. {a['detail']} Fuente: {a['source_short']}.")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def send_telegram(text: str, client: httpx.Client | None = None) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    if len(text) > TELEGRAM_LIMIT:
        text = text[:TELEGRAM_LIMIT].rsplit("\n", 1)[0] + "\n…"
    own = client is None
    client = client or httpx.Client(timeout=20)
    try:
        r = client.post(f"https://api.telegram.org/bot{token}/sendMessage",
                        json={"chat_id": chat, "text": text, "disable_web_page_preview": True})
        r.raise_for_status()
        return True
    finally:
        if own:
            client.close()


def send_email(subject: str, text: str) -> bool:
    host, to = os.environ.get("SMTP_HOST"), os.environ.get("ALERT_EMAIL_TO")
    if not host or not to:
        return False
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASSWORD")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ.get("ALERT_EMAIL_FROM") or user or to
    msg["To"] = to
    msg.set_content(text)
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=30) as smtp:
        smtp.starttls()
        if user and password:
            smtp.login(user, password)
        smtp.send_message(msg)
    return True


def notify(conn, run_id: int | None = None, include_daily: bool = False, out: str | None = None,
           base_url: str | None = None, telegram_client: httpx.Client | None = None) -> dict:
    run_id, items = select(conn, run_id, include_daily)
    result = {"run_id": run_id, "alerts": len(items), "channels": []}
    if not items:
        log.info("sin novedades para avisar")
        return result
    base_url = base_url if base_url is not None else os.environ.get("DASHBOARD_URL", "")
    md = render_markdown(items, base_url)

    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(md)
        result["channels"].append("archivo")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(md)
        result["channels"].append("job-summary")

    plain = md.replace("### ", "").replace("## ", "")
    n = len(items)
    for name, fn in (
        ("telegram", lambda: send_telegram(plain, telegram_client)),
        ("email", lambda: send_email(f"Macro Dashboard: {n} novedad{'es' if n != 1 else ''} de datos", plain)),
    ):
        try:
            if fn():
                result["channels"].append(name)
        except Exception as exc:  # noqa: BLE001
            log.error("falló el aviso por %s: %s", name, exc)
    return result


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Avisos de novedades de datos")
    p.add_argument("--run-id", type=int, help="corrida a avisar (por defecto, la última)")
    p.add_argument("--include-daily", action="store_true", help="incluir series diarias")
    p.add_argument("--out", help="escribir el resumen Markdown en este archivo")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    conn = db.connect()
    db.init_db(conn)
    res = notify(conn, args.run_id, args.include_daily, args.out)
    print(f"Corrida {res['run_id']}: {res['alerts']} novedades; canales: {', '.join(res['channels']) or 'ninguno'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
