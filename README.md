<div align="center">

# 📚 Monitor de Notas UTS

**Recibe un mensaje en Telegram en cuanto publiquen o cambien una de tus notas.**

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-Chromium-2EAD33?logo=playwright&logoColor=white)
![Telegram](https://img.shields.io/badge/Avisos-Telegram-26A5E4?logo=telegram&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white)

</div>

---

## ✨ ¿Qué es?

Una pequeña herramienta personal que revisa periódicamente el portal académico del
estudiante (Academusoft) y te avisa por **Telegram** cuando aparece una nota nueva o
cambia una existente, para que no tengas que entrar a revisar a cada rato.

```text
📢 Nueva nota: Estadistica  - Segundo Corte 33%: 4.2 (antes: sin nota)
✏️ Nota cambiada: Ingles III - Primer Corte 33% - Autoevaluación (10): 5.0 (antes: 4.5)
```

### Características

| | |
|---|---|
| 🔔 **Avisos por Telegram** | Notas nuevas, cambiadas o retiradas, por corte y por actividad. |
| 🖥️ **Panel de escritorio** | Ventana con estado, notas, configuración y registro. |
| 🟢 **Icono en la bandeja** | Muestra de un vistazo si está activo, pausado, consultando o con error. |
| ⏱️ **Frecuencia ajustable** | De 10 minutos a 24 horas. |
| ⏸️ **Control total** | Consultar ahora, pausar, reanudar, detener o resetear el historial. |
| 🤫 **Sin spam** | La primera vez solo guarda; los avisos de error llegan máximo uno por día. |
| 🔒 **Datos locales** | Credenciales y notas se quedan en tu equipo. |

---

## ⚙️ ¿Cómo funciona?

```mermaid
flowchart LR
    A[⏰ Programador de tareas<br/>de Windows] -->|cada N minutos| B[monitor.py]
    B -->|navegador sin ventana| C[(Portal académico)]
    C --> B
    B -->|compara| D[notas.json<br/>última consulta]
    B -->|si hay cambios| E[📱 Telegram]
    F[🖥️ Panel app.py] -.controla.-> A
    F -.lee.-> D
```

1. **El Programador de tareas de Windows** ejecuta el monitor cada cierto tiempo
   (aunque el panel esté cerrado).
2. **El monitor** abre un navegador invisible, inicia sesión con tus datos, consulta
   tus notas actuales y **cierra la sesión** al terminar.
3. **Compara** con la consulta anterior. Si algo cambió, te envía **un solo mensaje**
   con todos los cambios.
4. **El panel** te permite ver y controlar todo sin tocar la terminal.

---

## 📋 Requisitos

- Windows 10 u 11
- [Python 3.10 o superior](https://www.python.org/downloads/)
- Una cuenta activa en el portal estudiantil
- Una cuenta de Telegram

---

## 🚀 Instalación

### 1. Descarga el proyecto

```powershell
git clone https://github.com/<tu-usuario>/monitor-notas.git
cd monitor-notas
```

### 2. Crea el entorno virtual e instala dependencias

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
```

### 3. Crea tu bot de Telegram

1. En Telegram abre **[@BotFather](https://t.me/BotFather)** y envía `/newbot`.
2. Ponle un nombre; BotFather te entregará un **token** (`123456789:ABC...`).
3. Abre tu bot nuevo y envíale **`/start`** (sin esto no puede escribirte).
4. Para conocer tu **chat ID**, abre en el navegador
   `https://api.telegram.org/bot<TU_TOKEN>/getUpdates` y busca `"chat":{"id": ...}`.

### 4. Configura tus datos

```powershell
copy .env.example .env
```

Abre `.env` y complétalo:

```ini
USUARIO=tu_usuario
CLAVE=tu_contraseña
TELEGRAM_TOKEN=123456789:ABCdef...
TELEGRAM_CHAT_ID=123456789
```

> 💡 Más adelante puedes cambiar todo esto desde el panel, en la pestaña **Configuración**.

### 5. Comprueba que todo funcione

```powershell
python test_telegram.py   # debe llegarte un mensaje de prueba
python monitor.py         # primera consulta: guarda tus notas sin notificar
```

### 6. Instala el panel de escritorio

```powershell
python app.py --instalar
```

Esto crea un acceso directo **Monitor Notas UTS** en el escritorio y hace que el icono
aparezca en la bandeja al iniciar Windows. Abre el panel y pulsa **▶ Reanudar** para
crear la tarea programada (cada 30 minutos por defecto).

---

## 🖥️ Uso del panel

| Pestaña | Para qué sirve |
|---|---|
| **Estado** | Última y próxima consulta, botones de control y frecuencia. |
| **Notas** | Tus materias con la definitiva; doble clic para ver cortes y actividades. |
| **Configuración** | Usuario, contraseña, datos de Telegram e inicio con Windows. |
| **Registro** | Historial de ejecuciones. |

**Botones**

- **⟳ Consultar ahora**: revisa en este momento.
- **⏸ Pausar / ▶ Reanudar**: detiene o retoma las consultas automáticas.
- **⏹ Detener**: pausa y además cancela una consulta en curso.
- **↺ Resetear historial**: olvida las notas guardadas; la próxima consulta las guarda
  de nuevo sin avisar (útil al iniciar semestre).

**Icono de la bandeja**

| Color | Significado |
|---|---|
| 🟢 Verde | Activo |
| ⚪ Gris | Pausado |
| 🟡 Ámbar | Consultando |
| 🔴 Rojo | El último intento falló (o la tarea no está creada) |

> Cerrar la ventana solo la oculta en la bandeja. Cerrar el panel **no** detiene el
> monitoreo: para eso usa **Pausar** o **Detener**.

---

## 🛠️ Sin el panel (desde la terminal)

```powershell
Disable-ScheduledTask    -TaskName MonitorNotasUTS                  # pausar
Enable-ScheduledTask     -TaskName MonitorNotasUTS                  # reanudar
Start-ScheduledTask      -TaskName MonitorNotasUTS                  # consultar ya
Unregister-ScheduledTask -TaskName MonitorNotasUTS -Confirm:$false  # eliminar
```

Para ver el navegador mientras trabaja (útil si algo falla):

```powershell
$env:HEADLESS="0"; python monitor.py
```

---

## 📁 Estructura

```text
monitor-notas/
├── monitor.py         # Consulta las notas, compara y avisa
├── app.py             # Panel de escritorio + icono de bandeja
├── test_telegram.py   # Prueba de envío a Telegram
├── requirements.txt   # Dependencias
├── .env.example       # Plantilla de configuración
└── app.ico            # Icono de la aplicación
```

Archivos que se generan al usarlo (**no se suben a git**):

| Archivo | Contenido |
|---|---|
| `.env` | Tus credenciales |
| `notas.json` | Tus notas de la última consulta |
| `monitor.log` | Registro de ejecuciones |
| `estado.json` | Control del aviso de error diario |
| `debug/` | Capturas y trazas cuando algo falla |

---

## 🔒 Privacidad y seguridad

- Tus credenciales viven **solo** en el archivo `.env` de tu equipo y nunca se envían a
  ningún sitio distinto del propio portal.
- El `.gitignore` excluye `.env`, notas, registros y capturas: **nada personal se sube
  al repositorio**.
- A Telegram solo viaja el texto del aviso (materia, evaluación y nota).
- Si alguna vez subiste tu `.env` por error, **cambia tu contraseña** y genera un
  token nuevo en @BotFather (`/revoke`).

---

## ⚖️ Uso responsable

- Proyecto **personal y no oficial**, sin relación con la institución.
- Solo consulta **tu propia** información, con **tus** credenciales, igual que lo harías
  desde el navegador.
- Hace las mínimas peticiones necesarias y cierra sesión al terminar. Mantén una
  frecuencia razonable (30 minutos o más es suficiente) para no cargar el portal.
- La plataforma permite una sola sesión a la vez: si estás navegando en el portal justo
  cuando el monitor consulta, es posible que tengas que volver a iniciar sesión.

---

## ❓ Problemas frecuentes

<details>
<summary><b>No me llega el mensaje de prueba</b></summary>

- Verifica que le enviaste `/start` a **tu** bot.
- `401 Unauthorized`: el token está incompleto o mal copiado.
- `chat not found`: el chat ID no corresponde; vuelve a consultarlo con `getUpdates`.
</details>

<details>
<summary><b>El icono está rojo / recibí un aviso de error</b></summary>

- Revisa la pestaña **Registro** del panel.
- Si cambiaste tu contraseña en el portal, actualízala en **Configuración**.
- Puede ser una caída temporal del portal: el siguiente intento suele funcionar.
- En `debug/` quedan capturas del momento del fallo.
</details>

<details>
<summary><b>Dejó de funcionar de un día para otro</b></summary>

El portal pudo cambiar su diseño. Ejecuta con `HEADLESS=0` para ver en qué paso se
detiene y ajusta `monitor.py`.
</details>

---

<div align="center">
Hecho para dejar de entrar al portal cada cinco minutos 😉
</div>

