"""
Monitor de notas UTS (Hermesoft / Academusoft).

Inicia sesión, abre Académico Estudiante > Calificaciones > Consultar Notas
Actuales, elige el programa, lee el detalle de cada materia (cortes y
actividades), compara con notas.json y avisa por Telegram de los cambios.

Variables en .env: USUARIO, CLAVE, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID
Opcionales:        PROGRAMA (por defecto "INGENIERIA DE SISTEMAS")
                   HEADLESS (por defecto "1"; pon 0 para ver el navegador)
"""
import json
import logging
import msvcrt
import os
import sys
import traceback
from datetime import date, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

import requests
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

BASE = Path(__file__).resolve().parent
NOTAS_FILE = BASE / "notas.json"
ESTADO_FILE = BASE / "estado.json"
LOG_FILE = BASE / "monitor.log"
DEBUG_DIR = BASE / "debug"

LOGIN_URL = "https://estudiante.uts.edu.co/uts/hermesoft/vortal/iniciarSesion.jsp"
APP_ACADEMICO = "a[onclick*=\"abrirPopAplicacion('2'\"]"   # icono "Académico Estudiante"
NODO_CALIFICACIONES = "a:has(#join_37637)"                  # nodo "Calificaciones" del árbol
TAB_NOTAS = "Content:IfrFormTab08"                           # iframe donde carga la consulta
TIMEOUT = 45_000

load_dotenv(BASE / ".env", interpolate=False)
USUARIO = os.getenv("USUARIO", "")
CLAVE = os.getenv("CLAVE", "")
TG_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "")
PROGRAMA = os.getenv("PROGRAMA", "INGENIERIA DE SISTEMAS").upper()
HEADLESS = os.getenv("HEADLESS", "1") != "0"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

log = logging.getLogger("monitor")
log.setLevel(logging.INFO)
_h = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
_h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
log.addHandler(_h)
if sys.stdout:  # con pythonw.exe (Programador de tareas) no hay consola
    log.addHandler(logging.StreamHandler(sys.stdout))


# ----------------------------------------------------------------- Telegram
def telegram(texto: str) -> bool:
    ok = True
    for i in range(0, len(texto), 4000):  # límite de Telegram: 4096 caracteres
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                data={"chat_id": TG_CHAT, "text": texto[i:i + 4000]},
                timeout=20,
            )
            ok = ok and r.ok
            if not r.ok:
                log.error("Telegram respondió %s: %s", r.status_code, r.text[:200])
        except requests.RequestException as e:
            log.error("No se pudo enviar a Telegram: %s", e)
            ok = False
    return ok


# ------------------------------------------------------------------ Archivos
def leer_json(path: Path, defecto):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return defecto


def escribir_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


# ------------------------------------------------------------------ Scraping
def esperar_frame(page, parte_url: str, timeout: int = TIMEOUT):
    for _ in range(timeout // 500):
        f = next((f for f in page.frames if parte_url in f.url), None)
        if f:
            return f
        page.wait_for_timeout(500)
    raise RuntimeError(f"No cargó el frame '{parte_url}'")


def nota(txt: str):
    txt = (txt or "").strip()
    return None if txt in ("", "-") else txt


JS_LISTA_MATERIAS = """() => [...document.querySelectorAll('input[name=itGrupoMatriculado]')].map(r => {
    const c = [...r.closest('tr').querySelectorAll('td')].map(td => td.innerText.trim());
    return {valor: r.value, codigo: c[1], materia: c[2], nota_final: c[5],
            habilitacion: c[6], definitiva: c[7], fallas: c[8]};
})"""

JS_DETALLE = """() => {
    const out = [];
    for (const fila of document.querySelectorAll('tr.fondo_celda_4')) {
        const tds = fila.querySelectorAll(':scope > td');
        if (tds.length < 2) continue;
        const izq = [...tds[0].querySelectorAll('tr')].map(tr => tr.innerText.trim());
        if (izq.length < 2) continue;
        const corte = {corte: izq[0], nota: izq[1], actividades: []};
        const filas = [...tds[1].querySelectorAll('tr')];
        for (let i = 0; i + 1 < filas.length; i += 2) {
            const nombres = [...filas[i].querySelectorAll('td')].map(t => t.innerText.trim());
            const notas = [...filas[i + 1].querySelectorAll('td')].map(t => t.innerText.trim());
            nombres.forEach((n, k) => { if (n) corte.actividades.push({actividad: n, nota: notas[k] || ''}); });
        }
        out.push(corte);
    }
    return out;
}"""


def login(ctx):
    page = ctx.new_page()
    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=TIMEOUT)
    mf = esperar_frame(page, "logueo_new.jsp")
    mf.wait_for_selector("#loginUsuario", timeout=TIMEOUT)
    mf.fill("#loginUsuario", USUARIO)
    mf.fill("#password", CLAVE)
    mf.click("#btn-login")
    try:
        portal = esperar_frame(page, "miVortal/index.jsp", timeout=30_000)
    except RuntimeError:
        raise RuntimeError("Login fallido (usuario/clave incorrectos o portal caído)")
    portal.wait_for_selector(APP_ACADEMICO, timeout=TIMEOUT)
    log.info("Login correcto")
    return page, portal


def extraer_notas(ctx, portal) -> tuple[dict, object]:
    portal.click(APP_ACADEMICO)
    # La plataforma puede abrir, además de la aplicación, una ventana de aviso
    # ("Su sesión ha sido finalizada en otro equipo"): se elige la ventana por URL.
    app = None
    for _ in range(TIMEOUT // 500):
        for pg in ctx.pages:
            if "hms_alert.jsp" in pg.url:
                pg.close()
            elif "academusoft/academicoEstudiante" in pg.url:
                app = pg
        if app:
            break
        portal.page.wait_for_timeout(500)
    if not app:
        raise RuntimeError("No abrió la ventana de Académico Estudiante")

    arbol = esperar_frame(app, "sistemaEstudiante/tree.jsp")
    arbol.wait_for_selector(NODO_CALIFICACIONES, timeout=TIMEOUT)
    arbol.click(NODO_CALIFICACIONES)
    arbol.locator("a", has_text="Consultar Notas Actuales").first.click()

    tab = esperar_frame(app, "est_bus_dpe_lis_pro.jsp")
    tab.wait_for_selector("input[name=programa]", timeout=TIMEOUT)
    elegido = tab.evaluate("""prog => {
        for (const r of document.querySelectorAll('input[type=radio][name=programa]')) {
            if (r.closest('tr').innerText.toUpperCase().includes(prog)) { r.click(); return true; }
        }
        return false; }""", PROGRAMA)
    if not elegido:
        raise RuntimeError(f"No se encontró el programa '{PROGRAMA}'")
    tab.click("#btEnv")

    tab = app.frame(name=TAB_NOTAS)
    tab.wait_for_url("**/cal_cna_mat.jsp*", timeout=TIMEOUT)
    tab.wait_for_selector("input[name=itGrupoMatriculado]", timeout=TIMEOUT)
    materias = tab.evaluate(JS_LISTA_MATERIAS)
    if not materias:
        raise RuntimeError("La tabla de materias está vacía")

    notas = {}
    for m in materias:
        nombre = m["materia"]
        notas[f"{nombre}|Definitiva"] = {"materia": nombre, "item": "Definitiva", "nota": nota(m["definitiva"])}
        notas[f"{nombre}|Habilitación"] = {"materia": nombre, "item": "Habilitación", "nota": nota(m["habilitacion"])}

        tab.check(f"input[name=itGrupoMatriculado][value='{m['valor']}']")
        tab.click("#btEnv")
        tab.wait_for_url("**/cal_cna_cnt.jsp*", timeout=TIMEOUT)
        tab.wait_for_selector("tr.fondo_celda_4", timeout=TIMEOUT)
        for c in tab.evaluate(JS_DETALLE):
            corte = " ".join(c["corte"].split())
            notas[f"{nombre}|{corte}"] = {"materia": nombre, "item": corte, "nota": nota(c["nota"])}
            for a in c["actividades"]:
                item = f"{corte} - {' '.join(a['actividad'].split())}"
                notas[f"{nombre}|{item}"] = {"materia": nombre, "item": item, "nota": nota(a["nota"])}

        # el botón "Volver" está en el frame principal y recarga la pestaña de notas
        esperar_frame(app, "sistemaEstudiante/ctr.jsp").click("a[href*='cal_cna_ctr.jsp']")
        tab.wait_for_url("**/cal_cna_mat.jsp*", timeout=TIMEOUT)
        tab.wait_for_selector("input[name=itGrupoMatriculado]", timeout=TIMEOUT)

    log.info("Extraídas %d materias, %d registros", len(materias), len(notas))
    return notas, app


def cerrar_sesion(page, portal, app) -> None:
    try:
        if app and not app.is_closed():
            ctr = next((f for f in app.frames if "sistemaEstudiante/ctr.jsp" in f.url), None)
            if ctr:
                ctr.evaluate("setSubmit('../fuera.jsp')")
                app.wait_for_timeout(1500)
        if portal and not page.is_closed():
            portal.evaluate("cerrarVortal(document.forms['formMV'],'fuera.jsp')")
            page.wait_for_timeout(1500)
        log.info("Sesión cerrada")
    except Exception as e:  # la sesión igual expira sola
        log.warning("No se pudo cerrar sesión limpiamente: %s", e)


# --------------------------------------------------------------- Comparación
SIGLAS = {"I", "II", "III", "IV", "V", "VI", "TI", "TIC"}


def bonito(txt: str) -> str:
    """'INGLES III - SEGUNDO CORTE 33%' -> 'Ingles III - Segundo Corte 33%'"""
    return " ".join(w if w in SIGLAS else w.capitalize() for w in txt.split())


def comparar(viejas: dict, nuevas: dict) -> list[str]:
    cambios = []
    for k, n in nuevas.items():
        antes = viejas.get(k, {}).get("nota")
        ahora = n["nota"]
        if antes == ahora or (k not in viejas and ahora is None):
            continue
        materia = bonito(n["materia"])
        n = {**n, "item": bonito(n["item"])}
        if ahora is None:
            cambios.append(f"🗑️ Nota retirada: {materia} - {n['item']} (antes: {antes})")
        elif antes is None:
            cambios.append(f"📢 Nueva nota: {materia} - {n['item']}: {ahora} (antes: sin nota)")
        else:
            cambios.append(f"✏️ Nota cambiada: {materia} - {n['item']}: {ahora} (antes: {antes})")
    return cambios


# ---------------------------------------------------------------------- Main
def avisar_error(msg: str) -> None:
    estado = leer_json(ESTADO_FILE, {})
    hoy = date.today().isoformat()
    if estado.get("ultimo_aviso_error") == hoy:
        log.info("Aviso de error ya enviado hoy; no se repite")
        return
    if telegram(f"⚠️ Monitor de notas UTS: {msg}"):
        estado["ultimo_aviso_error"] = hoy
        escribir_json(ESTADO_FILE, estado)


def main() -> int:
    if not all([USUARIO, CLAVE, TG_TOKEN, TG_CHAT]):
        log.error("Faltan variables en .env")
        return 2

    # evita dos consultas simultáneas (la plataforma solo permite una sesión)
    global _lock
    _lock = open(BASE / ".monitor.lock", "w")
    try:
        msvcrt.locking(_lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        log.info("Ya hay otra consulta en curso; se omite esta")
        return 0

    page = portal = app = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=HEADLESS)
            ctx = browser.new_context()
            ctx.set_default_timeout(TIMEOUT)
            ctx.on("dialog", lambda d: d.accept())
            try:
                page, portal = login(ctx)
                notas, app = extraer_notas(ctx, portal)
            except Exception:
                try:
                    DEBUG_DIR.mkdir(exist_ok=True)
                    for i, pg in enumerate(ctx.pages):
                        pg.screenshot(path=str(DEBUG_DIR / f"error_{i}.png"), full_page=True)
                except Exception:
                    pass
                raise
            finally:
                cerrar_sesion(page, portal, app)
                browser.close()
    except Exception as e:
        log.error("ERROR: %s", str(e).splitlines()[0][:300])
        DEBUG_DIR.mkdir(exist_ok=True)
        (DEBUG_DIR / "error_traceback.txt").write_text(traceback.format_exc(), encoding="utf-8")
        avisar_error(f"no pude revisar las notas ({str(e).splitlines()[0][:200]}). "
                     "No volveré a avisar de errores hasta mañana.")
        return 1

    primera_vez = not NOTAS_FILE.exists()
    viejas = leer_json(NOTAS_FILE, {}).get("notas", {})
    escribir_json(NOTAS_FILE, {"actualizado": datetime.now().isoformat(timespec="seconds"), "notas": notas})

    if primera_vez:
        log.info("OK primera ejecución: %d registros guardados, sin notificar", len(notas))
        return 0

    cambios = comparar(viejas, notas)
    if cambios:
        enviado = telegram("\n".join(cambios))
        log.info("OK %d cambio(s), Telegram %s: %s", len(cambios),
                 "enviado" if enviado else "FALLÓ", " | ".join(cambios))
        if not enviado:  # conservar las notas viejas para reintentar el aviso
            escribir_json(NOTAS_FILE, {"actualizado": "reintentar", "notas": viejas})
    else:
        log.info("OK sin cambios (%d registros)", len(notas))
    return 0


if __name__ == "__main__":
    sys.exit(main())
