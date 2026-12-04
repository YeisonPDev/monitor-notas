"""Prueba rápida: envía un mensaje de Telegram usando los datos del .env."""
import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")
token = os.getenv("TELEGRAM_TOKEN")
chat_id = os.getenv("TELEGRAM_CHAT_ID")
if not token or not chat_id:
    sys.exit("Falta TELEGRAM_TOKEN o TELEGRAM_CHAT_ID en el .env")

r = requests.post(
    f"https://api.telegram.org/bot{token}/sendMessage",
    data={"chat_id": chat_id, "text": "✅ Prueba: el bot del monitor de notas funciona."},
    timeout=20,
)
print(r.status_code, r.json().get("ok"), r.json().get("description", ""))
