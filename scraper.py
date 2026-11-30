import json
import os
import re
from datetime import datetime, timedelta, timezone
from bs4 import BeautifulSoup
import requests
from playwright.sync_api import sync_playwright

URL = "https://sedacaj.com.pe/visa/validate.php"
JSON_PATH = "data/consumos.json"
INSCRIPCION = os.environ.get("SEDACAJ_INSCRIPCION", "").strip()
APPS_SCRIPT_URL = os.environ.get("APPS_SCRIPT_URL", "").strip()

if not INSCRIPCION:
    raise ValueError("Falta la variable de entorno SEDACAJ_INSCRIPCION")


def consultar_sedacaj(codigo: str) -> dict:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            locale="es-PE",
        )
        page = context.new_page()
        page.goto(URL, wait_until="domcontentloaded", timeout=45000)

        page.locator('input[name="numeroInsc"]').fill(codigo)

        boton = page.locator(
            'button[name="recibo"], input[name="recibo"], button[type="submit"], input[type="submit"]'
        ).first
        boton.click()

        try:
            page.wait_for_load_state("networkidle", timeout=20000)
        except Exception:
            pass

        page.wait_for_timeout(2000)
        html = page.content()
        browser.close()

    texto = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)

    m_periodo = re.search(r"periodo:\s*([A-Za-z]{3}-\d{2})", texto, re.IGNORECASE)
    periodo = m_periodo.group(1) if m_periodo else datetime.now().strftime("%b-%y")

    m_recibo = re.search(r"Recibo\s*N[°º]?:\s*([A-Z0-9-]+)", texto, re.IGNORECASE)
    recibo = m_recibo.group(1) if m_recibo else "N/D"

    m_monto = re.search(r"Monto\s+facturado:\s*S/\s*([\d,]+\.\d{2})", texto, re.IGNORECASE)
    if not m_monto:
        m_monto = re.search(r"S/\s*([\d,]+\.\d{2})", texto)

    if not m_monto:
        raise RuntimeError(f"No se pudo encontrar el monto en la vista cargada. Texto: {texto[:450]}")

    monto = round(float(m_monto.group(1).replace(",", "")), 2)

    m_consumo = re.search(r"(\d+)\s*m\s*3", texto, re.IGNORECASE)
    consumo = int(m_consumo.group(1)) if m_consumo else None

    m_estado = re.search(
        r"su\s+recibo\s+se\s+encuentra:\s*([A-ZÁÉÍÓÚÑ\s]+?)(?:Si\s+canceló|$)",
        texto,
        re.IGNORECASE,
    )
    estado_web = m_estado.group(1).strip().upper() if m_estado else "PENDIENTE PAGO"
    estado = "PAGADO" if "PAGADO" in estado_web and "PENDIENTE" not in estado_web else "PENDIENTE PAGO"

    peru_tz = timezone(timedelta(hours=-5))
    fecha_consulta = datetime.now(peru_tz).strftime("%Y-%m-%d %H:%M")

    return {
        "periodo": periodo,
        "fecha_consulta": fecha_consulta,
        "inscripcion": codigo,
        "recibo": recibo,
        "monto": f"{monto:.2f}",
        "consumo": consumo,
        "estado": estado,
    }


def sincronizar_y_guardar(item: dict):
    os.makedirs(os.path.dirname(JSON_PATH), exist_ok=True)
    items = []

    if os.path.exists(JSON_PATH):
        with open(JSON_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
            if isinstance(raw, list):
                items = raw
            elif isinstance(raw, dict) and isinstance(raw.get("items"), list):
                items = raw["items"]

    if APPS_SCRIPT_URL:
        resp = requests.post(
            APPS_SCRIPT_URL,
            json={"action": "upsert_consumo", "item": item},
            timeout=30,
        )
        resp.raise_for_status()
        data_resp = resp.json()
        if data_resp.get("ok") and data_resp.get("estado"):
            item["estado"] = data_resp["estado"]

    reemplazado = False
    for idx, existing in enumerate(items):
        if str(existing.get("periodo", "")).strip().lower() == item["periodo"].lower():
            if str(existing.get("estado", "")).upper() == "PAGADO":
                item["estado"] = "PAGADO"
            items[idx] = item
            reemplazado = True
            break

    if not reemplazado:
        items.append(item)

    with open(JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)

    print("JSON actualizado:", item)


if __name__ == "__main__":
    resultado = consultar_sedacaj(INSCRIPCION)
    sincronizar_y_guardar(resultado)
