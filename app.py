"""
Panel de control del Monitor de Notas UTS.

- Icono en la bandeja del sistema (verde = activo, gris = pausado,
  ámbar = consultando, rojo = el último intento falló).
- Ventana con estado, notas guardadas, configuración y registro.
- El trabajo periódico lo hace el Programador de tareas de Windows
  (tarea "MonitorNotasUTS"), así que sigue funcionando aunque cierres el panel.

Uso:  pythonw app.py            abre el panel
      pythonw app.py --bandeja  arranca solo en la bandeja (inicio de Windows)
      python  app.py --instalar crea accesos directos (escritorio e inicio)
"""
import ctypes
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

import pystray
import requests
from dotenv import dotenv_values
from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).resolve().parent
ENV_FILE = BASE / ".env"
NOTAS_FILE = BASE / "notas.json"
ESTADO_FILE = BASE / "estado.json"
LOG_FILE = BASE / "monitor.log"
ICON_FILE = BASE / "app.ico"
MONITOR = BASE / "monitor.py"
PYTHONW = BASE / ".venv" / "Scripts" / "pythonw.exe"
TAREA = "MonitorNotasUTS"
PUERTO = 47651                 # para que solo exista una ventana del panel
MIN_MIN, MAX_MIN = 10, 24 * 60
STARTUP_LNK = Path(os.environ["APPDATA"]) / r"Microsoft\Windows\Start Menu\Programs\Startup\Monitor Notas UTS.lnk"
CAMPOS = [("USUARIO", "Usuario", False), ("CLAVE", "Contraseña", True),
          ("TELEGRAM_TOKEN", "Token del bot", True), ("TELEGRAM_CHAT_ID", "Chat ID", False),
          ("PROGRAMA", "Programa", False)]

COLORES = {"activo": "#2E9E4F", "pausado": "#8A8F98", "consultando": "#E0A100",
           "error": "#D64541", "sin_tarea": "#D64541"}
TEXTOS = {"activo": "Activo", "pausado": "Pausado", "consultando": "Consultando…",
          "error": "Activo (último intento con error)", "sin_tarea": "No instalado"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ------------------------------------------------------------- PowerShell
def ps(script: str, timeout: int = 60) -> str:
    r = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=NO_WINDOW)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[0] if (r.stderr or r.stdout).strip() else "error de PowerShell")
    return r.stdout.strip()


def q(s) -> str:  # comilla simple para PowerShell
    return "'" + str(s).replace("'", "''") + "'"


def estado_tarea() -> dict:
    script = r"""
$t = Get-ScheduledTask -TaskName __T__ -ErrorAction SilentlyContinue
if (-not $t) { '{"existe":false}'; exit }
$i = $t | Get-ScheduledTaskInfo
function F($d) { if ($d -and $d.Year -gt 2000) { $d.ToString('yyyy-MM-dd HH:mm') } else { '' } }
[pscustomobject]@{ existe=$true; estado="$($t.State)"; proxima=(F $i.NextRunTime);
  ultima=(F $i.LastRunTime); intervalo="$($t.Triggers[0].Repetition.Interval)" } | ConvertTo-Json -Compress
""".replace("__T__", q(TAREA))
    return json.loads(ps(script))


def iso_a_minutos(iso: str) -> int:
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?)?", iso or "")
    if not m:
        return 30
    d, h, mi = (int(x or 0) for x in m.groups())
    return d * 1440 + h * 60 + mi or 30


def crear_tarea(minutos: int, habilitada: bool = True) -> None:
    script = f"""
$a = New-ScheduledTaskAction -Execute {q(PYTHONW)} -Argument {q('"' + str(MONITOR) + '"')} -WorkingDirectory {q(BASE)}
$tr = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes {int(minutos)})
$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName {q(TAREA)} -Action $a -Trigger $tr -Settings $s -Description 'Revisa notas UTS y avisa por Telegram' -Force | Out-Null
"""
    if not habilitada:
        script += f"Disable-ScheduledTask -TaskName {q(TAREA)} | Out-Null\n"
    ps(script)


def habilitar(si: bool) -> None:
    ps(f"{'Enable' if si else 'Disable'}-ScheduledTask -TaskName {q(TAREA)} | Out-Null")


def detener_tarea() -> None:
    ps(f"Stop-ScheduledTask -TaskName {q(TAREA)} -ErrorAction SilentlyContinue; "
       f"Disable-ScheduledTask -TaskName {q(TAREA)} | Out-Null")


def crear_acceso(lnk: Path | str, args: str) -> None:
    ps(f"""$w = New-Object -ComObject WScript.Shell; $s = $w.CreateShortcut({q(lnk)})
$s.TargetPath = {q(PYTHONW)}; $s.Arguments = {q(args)}; $s.WorkingDirectory = {q(BASE)}
$s.IconLocation = {q(ICON_FILE)}; $s.Description = 'Monitor de notas UTS'; $s.Save()""")


def ruta_escritorio() -> Path:
    return Path(ps("[Environment]::GetFolderPath('Desktop')"))


# ------------------------------------------------------------------ .env
def leer_env() -> dict:
    v = dotenv_values(ENV_FILE, interpolate=False) if ENV_FILE.exists() else {}
    return {k: (v.get(k) or "") for k, _, _ in CAMPOS}


def guardar_env(valores: dict) -> None:
    def fmt(v: str) -> str:
        if "'" not in v:
            return f"'{v}'"           # comillas simples: sin escapes ni ${...}
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    lineas = [f"{k}={fmt(valores.get(k, '').strip())}" for k, _, _ in CAMPOS if valores.get(k, "").strip()]
    tmp = ENV_FILE.with_suffix(".tmp")
    tmp.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    tmp.replace(ENV_FILE)


# ----------------------------------------------------------------- Iconos
def dibujar_icono(badge: str | None = None, size: int = 256) -> Image.Image:
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, 248, 248), radius=52, fill="#173A63")
    d.rounded_rectangle((8, 196, 248, 248), radius=52, fill="#B5CC18")
    d.rectangle((8, 196, 248, 214), fill="#B5CC18")
    try:
        font = ImageFont.truetype("segoeuib.ttf", 150)
    except OSError:
        font = ImageFont.load_default()
    d.text((128, 112), "N", font=font, fill="white", anchor="mm")
    if badge:
        d.ellipse((140, 140, 252, 252), fill=COLORES[badge], outline="white", width=12)
    return img.resize((size, size), Image.LANCZOS)


def asegurar_ico() -> None:
    if not ICON_FILE.exists():
        dibujar_icono().save(ICON_FILE, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])


# ------------------------------------------------------------------ Datos
def ultimo_resultado() -> tuple[str, str]:
    """(fecha, texto) de la última ejecución registrada en monitor.log"""
    try:
        lineas = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return "", "Aún no se ha ejecutado"
    for ln in reversed(lineas):
        m = re.match(r"(\S+ \S+) (INFO|ERROR) (OK.*|ERROR: .*)", ln)
        if m:
            return m.group(1)[:16], m.group(3)
    return "", "Aún no se ha ejecutado"


# -------------------------------------------------------------------- App
class App:
    def __init__(self, srv: socket.socket, oculto: bool):
        self.q: queue.Queue = queue.Queue()
        self.info: dict = {}
        self.estado = "pausado"
        self.proc: subprocess.Popen | None = None
        self.consultando_estado = False
        self.notas_mtime = None
        self.log_mtime = None

        self.root = tk.Tk()
        self.root.title("Monitor de Notas UTS")
        self.root.geometry("820x600")
        self.root.minsize(700, 520)
        self.root.iconbitmap(str(ICON_FILE))
        self.root.protocol("WM_DELETE_WINDOW", self.ocultar)
        self._estilos()
        self._construir()

        self.iconos = {k: dibujar_icono(k, 64) for k in COLORES}
        self.tray = pystray.Icon(TAREA, self.iconos["pausado"], "Monitor de Notas UTS", menu=pystray.Menu(
            pystray.MenuItem("Abrir panel", lambda: self.q.put(("mostrar",)), default=True),
            pystray.MenuItem("Consultar notas ahora", lambda: self.q.put(("ahora",))),
            pystray.MenuItem(lambda _: "Reanudar monitoreo" if self.estado == "pausado" else "Pausar monitoreo",
                             lambda: self.q.put(("alternar",))),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Cerrar panel (el monitoreo sigue)", lambda: self.q.put(("salir",))),
        ))
        self.tray.run_detached()

        threading.Thread(target=self._servidor, args=(srv,), daemon=True).start()
        self.root.after(150, self._cola)
        self.refrescar()
        if oculto:
            self.root.withdraw()

    # ---------- UI
    def _estilos(self):
        st = ttk.Style()
        st.theme_use("vista" if "vista" in st.theme_names() else "clam")
        st.configure("Titulo.TLabel", font=("Segoe UI Semibold", 16))
        st.configure("Estado.TLabel", font=("Segoe UI Semibold", 13))
        st.configure("Dato.TLabel", font=("Segoe UI", 10))
        st.configure("Sub.TLabel", font=("Segoe UI", 9), foreground="#666")
        st.configure("Treeview", rowheight=24, font=("Segoe UI", 10))

    def _construir(self):
        cab = ttk.Frame(self.root, padding=(16, 12, 16, 4))
        cab.pack(fill="x")
        ttk.Label(cab, text="Monitor de Notas UTS", style="Titulo.TLabel").pack(side="left")
        self.lbl_estado = tk.Label(cab, text="●  …", font=("Segoe UI Semibold", 12), fg="#888")
        self.lbl_estado.pack(side="right")

        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=12, pady=(4, 12))
        self.nb = nb
        nb.add(self._tab_estado(nb), text="  Estado  ")
        nb.add(self._tab_notas(nb), text="  Notas  ")
        nb.add(self._tab_config(nb), text="  Configuración  ")
        nb.add(self._tab_log(nb), text="  Registro  ")

    def _tab_estado(self, nb):
        f = ttk.Frame(nb, padding=16)
        datos = ttk.Frame(f)
        datos.pack(fill="x")
        self.vars = {k: tk.StringVar(value="…") for k in ("ultima", "resultado", "proxima", "cada")}
        for i, (k, t) in enumerate([("ultima", "Última consulta"), ("resultado", "Resultado"),
                                    ("proxima", "Próxima consulta"), ("cada", "Frecuencia")]):
            ttk.Label(datos, text=t + ":", style="Sub.TLabel").grid(row=i, column=0, sticky="w", pady=3)
            ttk.Label(datos, textvariable=self.vars[k], style="Dato.TLabel", wraplength=560).grid(
                row=i, column=1, sticky="w", padx=12, pady=3)

        acc = ttk.LabelFrame(f, text=" Acciones ", padding=12)
        acc.pack(fill="x", pady=(18, 0))
        self.btn_ahora = ttk.Button(acc, text="⟳  Consultar ahora", command=self.consultar_ahora)
        self.btn_alternar = ttk.Button(acc, text="⏸  Pausar", command=self.alternar)
        self.btn_detener = ttk.Button(acc, text="⏹  Detener", command=self.detener)
        self.btn_reset = ttk.Button(acc, text="↺  Resetear historial", command=self.resetear)
        for b in (self.btn_ahora, self.btn_alternar, self.btn_detener, self.btn_reset):
            b.pack(side="left", padx=(0, 8), ipadx=6, ipady=3)
        ttk.Label(f, style="Sub.TLabel", wraplength=740, justify="left", text=(
            "Pausar: deja de consultar hasta que lo reanudes.   Detener: además corta una consulta en curso.\n"
            "Resetear historial: borra las notas guardadas; la próxima consulta las vuelve a guardar sin "
            "enviarte avisos (útil al empezar semestre).")).pack(fill="x", pady=(8, 0))

        frec = ttk.LabelFrame(f, text=" Frecuencia de consulta ", padding=12)
        frec.pack(fill="x", pady=(18, 0))
        ttk.Label(frec, text="Consultar cada").pack(side="left")
        self.var_n = tk.StringVar(value="30")
        ttk.Spinbox(frec, from_=1, to=1440, width=6, textvariable=self.var_n).pack(side="left", padx=8)
        self.var_u = tk.StringVar(value="minutos")
        ttk.Combobox(frec, values=["minutos", "horas"], width=9, state="readonly",
                     textvariable=self.var_u).pack(side="left")
        self.btn_frec = ttk.Button(frec, text="Aplicar", command=self.aplicar_frecuencia)
        self.btn_frec.pack(side="left", padx=10)
        ttk.Label(frec, text="mínimo 10 minutos · máximo 24 horas", style="Sub.TLabel").pack(side="left")
        return f

    def _tab_notas(self, nb):
        f = ttk.Frame(nb, padding=12)
        self.lbl_notas = ttk.Label(f, text="", style="Sub.TLabel")
        self.lbl_notas.pack(anchor="w", pady=(0, 6))
        cont = ttk.Frame(f)
        cont.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(cont, columns=("nota",), show="tree headings")
        self.tree.heading("#0", text="Materia / evaluación")
        self.tree.heading("nota", text="Nota")
        self.tree.column("#0", width=600)
        self.tree.column("nota", width=90, anchor="center")
        sb = ttk.Scrollbar(cont, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("baja", foreground="#C0392B")
        self.tree.tag_configure("materia", font=("Segoe UI Semibold", 10))
        return f

    def _tab_config(self, nb):
        f = ttk.Frame(nb, padding=16)
        self.ent = {}
        self.var_ver = tk.BooleanVar(value=False)
        for i, (k, t, secreto) in enumerate(CAMPOS):
            ttk.Label(f, text=t).grid(row=i, column=0, sticky="w", pady=5)
            e = ttk.Entry(f, width=48, show="•" if secreto else "")
            e.grid(row=i, column=1, sticky="w", padx=12, pady=5)
            self.ent[k] = (e, secreto)
        ttk.Checkbutton(f, text="Mostrar contraseña y token", variable=self.var_ver,
                        command=self._ver_secretos).grid(row=len(CAMPOS), column=1, sticky="w", padx=12)
        self.var_inicio = tk.BooleanVar(value=STARTUP_LNK.exists())
        ttk.Checkbutton(f, text="Abrir con Windows (icono en la bandeja)", variable=self.var_inicio,
                        command=self.cambiar_inicio).grid(row=len(CAMPOS) + 1, column=1, sticky="w", padx=12, pady=(10, 0))
        bts = ttk.Frame(f)
        bts.grid(row=len(CAMPOS) + 2, column=1, sticky="w", padx=12, pady=(18, 0))
        ttk.Button(bts, text="💾  Guardar", command=self.guardar_config).pack(side="left", ipadx=6, ipady=3)
        ttk.Button(bts, text="✈  Probar Telegram", command=self.probar_telegram).pack(side="left", padx=8, ipadx=6, ipady=3)
        ttk.Label(f, style="Sub.TLabel", wraplength=600, justify="left", text=(
            "Los datos se guardan solo en el archivo .env de este equipo. "
            "Programa: texto de la carrera tal como aparece en la plataforma (por defecto INGENIERIA DE SISTEMAS).")
        ).grid(row=len(CAMPOS) + 3, column=0, columnspan=2, sticky="w", pady=(18, 0))
        self._cargar_config()
        return f

    def _tab_log(self, nb):
        f = ttk.Frame(nb, padding=12)
        self.txt = tk.Text(f, wrap="none", font=("Consolas", 9), state="disabled", relief="flat", bg="#FAFAFA")
        sb = ttk.Scrollbar(f, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        ttk.Button(f, text="Abrir monitor.log", command=lambda: os.startfile(LOG_FILE) if LOG_FILE.exists() else None
                   ).pack(anchor="e", pady=(0, 6))
        self.txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return f

    # ---------- infraestructura
    def _servidor(self, srv):
        while True:
            try:
                c, _ = srv.accept()
                c.close()
                self.q.put(("mostrar",))
            except OSError:
                return

    def _cola(self):
        try:
            while True:
                msg = self.q.get_nowait()
                tipo = msg[0]
                if tipo == "mostrar":
                    self.mostrar()
                elif tipo == "ahora":
                    self.consultar_ahora()
                elif tipo == "alternar":
                    self.alternar()
                elif tipo == "salir":
                    self.salir()
                elif tipo == "fin":
                    _, cb, res, err = msg
                    if cb:
                        cb(res, err)
        except queue.Empty:
            pass
        self.root.after(150, self._cola)

    def bg(self, fn, cb=None):
        def run():
            try:
                self.q.put(("fin", cb, fn(), None))
            except Exception as e:
                self.q.put(("fin", cb, None, e))
        threading.Thread(target=run, daemon=True).start()

    def mostrar(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(300, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()
        self.refrescar()

    def ocultar(self):
        self.root.withdraw()

    def salir(self):
        self.tray.stop()
        self.root.destroy()

    def error(self, titulo, err):
        messagebox.showerror(titulo, str(err), parent=self.root)

    # ---------- estado
    def refrescar(self, *_):
        if not self.consultando_estado:
            self.consultando_estado = True
            self.bg(estado_tarea, self._aplicar_estado)
        self._cargar_notas()
        self._cargar_log()

    def _aplicar_estado(self, info, err):
        self.consultando_estado = False
        if err:
            info = {"existe": False}
        self.info = info
        propio = self.proc is not None and self.proc.poll() is None
        fecha, texto = ultimo_resultado()
        if not info.get("existe"):
            est = "sin_tarea"
        elif info["estado"] == "Running" or propio:
            est = "consultando"
        elif info["estado"] == "Disabled":
            est = "pausado"
        elif texto.startswith("ERROR"):
            est = "error"
        else:
            est = "activo"
        self.estado = est

        self.lbl_estado.config(text="●  " + TEXTOS[est], fg=COLORES[est])
        self.vars["ultima"].set(fecha or "—")
        self.vars["resultado"].set(texto)
        self.vars["proxima"].set("— (pausado)" if est == "pausado" else (info.get("proxima") or "—"))
        mins = iso_a_minutos(info.get("intervalo", ""))
        self.vars["cada"].set(self._fmt_min(mins) if info.get("existe") else "—")
        if not getattr(self, "_frec_cargada", False):
            if mins % 60 == 0:
                self.var_n.set(str(mins // 60)); self.var_u.set("horas")
            else:
                self.var_n.set(str(mins)); self.var_u.set("minutos")
            self._frec_cargada = info.get("existe", False)
        self.btn_alternar.config(text="▶  Reanudar" if est in ("pausado", "sin_tarea") else "⏸  Pausar")

        self.tray.icon = self.iconos[est]
        prox = f" · próxima {info['proxima'][11:]}" if info.get("proxima") and est != "pausado" else ""
        self.tray.title = f"Notas UTS: {TEXTOS[est]}{prox}"[:127]
        self.tray.update_menu()
        if getattr(self, "_timer", None):
            self.root.after_cancel(self._timer)
        self._timer = self.root.after(15000 if est != "consultando" else 4000, self.refrescar)

    @staticmethod
    def _fmt_min(m):
        if m % 60 == 0:
            h = m // 60
            return f"cada {h} hora{'s' if h != 1 else ''}"
        return f"cada {m} minutos"

    def _cargar_notas(self):
        try:
            mt = NOTAS_FILE.stat().st_mtime
        except FileNotFoundError:
            self.tree.delete(*self.tree.get_children())
            self.lbl_notas.config(text="Sin notas guardadas todavía (se guardan en la próxima consulta).")
            self.notas_mtime = None
            return
        if mt == self.notas_mtime:
            return
        self.notas_mtime = mt
        try:
            data = json.loads(NOTAS_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        abiertos = {self.tree.item(i, "text") for i in self.tree.get_children() if self.tree.item(i, "open")}
        self.tree.delete(*self.tree.get_children())
        padres = {}
        for v in data.get("notas", {}).values():
            m = v["materia"]
            if m not in padres:
                padres[m] = self.tree.insert("", "end", text=m, open=m in abiertos, tags=("materia",))
            nota = v["nota"] or "—"
            tags = ()
            try:
                tags = ("baja",) if float(nota) < 3.0 else ()
            except ValueError:
                pass
            if v["item"] == "Definitiva":
                self.tree.item(padres[m], values=(nota,), tags=("materia",) + tags)
            else:
                self.tree.insert(padres[m], "end", text=v["item"], values=(nota,), tags=tags)
        self.lbl_notas.config(text=f"Actualizado: {str(data.get('actualizado', '')).replace('T', ' ')}"
                                   "   ·   doble clic en una materia para ver sus cortes   ·   rojo = menor a 3.0")

    def _cargar_log(self):
        try:
            mt = LOG_FILE.stat().st_mtime
        except FileNotFoundError:
            return
        if mt == self.log_mtime:
            return
        self.log_mtime = mt
        lineas = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-300:]
        self.txt.config(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("end", "\n".join(lineas))
        self.txt.see("end")
        self.txt.config(state="disabled")

    # ---------- acciones
    def consultar_ahora(self):
        if self.estado == "consultando":
            messagebox.showinfo("Monitor", "Ya hay una consulta en curso.", parent=self.root)
            return
        self.proc = subprocess.Popen([str(PYTHONW), str(MONITOR)], cwd=str(BASE), creationflags=NO_WINDOW)
        self.estado = "consultando"
        self.lbl_estado.config(text="●  " + TEXTOS["consultando"], fg=COLORES["consultando"])
        self.tray.icon = self.iconos["consultando"]
        self.root.after(2000, self.refrescar)

    def alternar(self):
        if self.estado == "sin_tarea":
            mins = self._leer_frecuencia(silencioso=True) or 30
            self.bg(lambda: crear_tarea(mins), self._tras_accion("No se pudo crear la tarea"))
        elif self.estado == "pausado":
            self.bg(lambda: habilitar(True), self._tras_accion("No se pudo reanudar"))
        else:
            self.bg(lambda: habilitar(False), self._tras_accion("No se pudo pausar"))

    def detener(self):
        if not messagebox.askyesno("Detener", "¿Detener el monitoreo?\n\nSe cancela la consulta en curso (si hay) "
                                   "y no se volverá a consultar hasta que pulses Reanudar.", parent=self.root):
            return
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        self.bg(detener_tarea, self._tras_accion("No se pudo detener"))

    def resetear(self):
        if not messagebox.askyesno("Resetear historial", "Se borrarán las notas guardadas.\n\nLa próxima consulta "
                                   "las guardará de nuevo SIN enviarte avisos. ¿Continuar?", parent=self.root):
            return
        for p in (NOTAS_FILE, ESTADO_FILE):
            p.unlink(missing_ok=True)
        self.refrescar()
        if messagebox.askyesno("Resetear historial", "Historial borrado. ¿Consultar ahora para guardar las notas actuales?",
                               parent=self.root):
            self.consultar_ahora()

    def _leer_frecuencia(self, silencioso=False):
        try:
            n = int(self.var_n.get().strip())
        except ValueError:
            n = -1
        mins = n * 60 if self.var_u.get() == "horas" else n
        if not MIN_MIN <= mins <= MAX_MIN:
            if not silencioso:
                messagebox.showwarning("Frecuencia", "La frecuencia debe estar entre 10 minutos y 24 horas.",
                                       parent=self.root)
            return None
        return mins

    def aplicar_frecuencia(self):
        mins = self._leer_frecuencia()
        if mins is None:
            return
        pausada = self.estado == "pausado"
        self.btn_frec.config(state="disabled")

        def hecho(_, err):
            self.btn_frec.config(state="normal")
            if err:
                self.error("No se pudo cambiar la frecuencia", err)
            else:
                messagebox.showinfo("Frecuencia", f"Listo: consultará {self._fmt_min(mins)}"
                                    + (" (sigue pausado)." if pausada else "."), parent=self.root)
            self.refrescar()
        self.bg(lambda: crear_tarea(mins, habilitada=not pausada), hecho)

    def _tras_accion(self, titulo):
        def cb(_, err):
            if err:
                self.error(titulo, err)
            self.refrescar()
        return cb

    # ---------- configuración
    def _cargar_config(self):
        vals = leer_env()
        vals["PROGRAMA"] = vals.get("PROGRAMA") or "INGENIERIA DE SISTEMAS"
        for k, (e, _) in self.ent.items():
            e.delete(0, "end")
            e.insert(0, vals.get(k, ""))

    def _ver_secretos(self):
        for e, secreto in self.ent.values():
            if secreto:
                e.config(show="" if self.var_ver.get() else "•")

    def _valores(self):
        return {k: e.get().strip() for k, (e, _) in self.ent.items()}

    def guardar_config(self):
        v = self._valores()
        falta = [t for k, t, _ in CAMPOS if k != "PROGRAMA" and not v[k]]
        if falta:
            messagebox.showwarning("Configuración", "Faltan: " + ", ".join(falta), parent=self.root)
            return
        if not re.fullmatch(r"-?\d+", v["TELEGRAM_CHAT_ID"]):
            messagebox.showwarning("Configuración", "El Chat ID debe ser un número.", parent=self.root)
            return
        guardar_env(v)
        ESTADO_FILE.unlink(missing_ok=True)  # permitir un nuevo aviso de error con los datos nuevos
        if messagebox.askyesno("Configuración", "Datos guardados.\n\n¿Hacer una consulta ahora para comprobar "
                               "que el usuario y la contraseña funcionan?", parent=self.root):
            self.consultar_ahora()
            self.nb.select(0)

    def probar_telegram(self):
        v = self._valores()

        def enviar():
            r = requests.post(f"https://api.telegram.org/bot{v['TELEGRAM_TOKEN']}/sendMessage",
                              data={"chat_id": v["TELEGRAM_CHAT_ID"],
                                    "text": "✅ Prueba desde el panel del Monitor de Notas UTS."}, timeout=20)
            if not r.ok:
                raise RuntimeError(r.json().get("description", r.text))

        def hecho(_, err):
            if err:
                self.error("Telegram", f"No se pudo enviar: {err}")
            else:
                messagebox.showinfo("Telegram", "Mensaje de prueba enviado. Revisa tu Telegram.", parent=self.root)
        self.bg(enviar, hecho)

    def cambiar_inicio(self):
        def hacer():
            if self.var_inicio.get():
                crear_acceso(STARTUP_LNK, f'"{Path(__file__).resolve()}" --bandeja')
            else:
                STARTUP_LNK.unlink(missing_ok=True)
        self.bg(hacer, self._tras_accion("No se pudo cambiar el inicio con Windows"))

    def run(self):
        self.root.mainloop()


# ------------------------------------------------------------------- main
def instalar():
    asegurar_ico()
    app = f'"{Path(__file__).resolve()}"'
    crear_acceso(ruta_escritorio() / "Monitor Notas UTS.lnk", app)
    crear_acceso(STARTUP_LNK, app + " --bandeja")
    print("Accesos directos creados: escritorio e inicio de Windows.")


def main():
    if "--instalar" in sys.argv:
        instalar()
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("UTS.MonitorNotas")
    except Exception:
        pass
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind(("127.0.0.1", PUERTO))
        srv.listen(5)
    except OSError:  # ya hay un panel abierto: pedirle que se muestre
        if "--bandeja" not in sys.argv:
            try:
                socket.create_connection(("127.0.0.1", PUERTO), timeout=3).close()
            except OSError:
                pass
        return
    asegurar_ico()
    App(srv, oculto="--bandeja" in sys.argv).run()


if __name__ == "__main__":
    main()
