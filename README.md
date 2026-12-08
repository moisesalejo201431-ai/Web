# THEMOY Telegram Bot Controller (Instalación)

Este paquete contiene:
- `frontend/index.html`: interfaz web para ingresar datos del servidor (y corregirlos si fallan), subir archivos del bot, ver métricas (CPU, RAM, Disco, Uptime/PID), detectar si falta el token de Telegram y ejecutar **Actualizar**, **Parar**, **Iniciar** y **Reiniciar**.
- `backend/main.py` y `backend/requirements.txt`: servidor API en Python (FastAPI + Paramiko) que ejecuta las conexiones SSH/SFTP, sube archivos, guarda el token en `.env` si falta y controla el proceso del bot de Telegram.

## Instalación rápida del Backend (en un VPS o servidor con Python 3.10+)

```bash
cd backend
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

## Subir y publicar el Frontend

1. Sube la carpeta `frontend` (o `index.html`) a **Vercel** (o a tu hosting estático).
2. Abre la web en tu navegador, pon la URL de tu backend en **URL del Backend (API)** (por ejemplo `http://TU_IP_BACKEND:8000` o tu dominio HTTPS), ingresa los datos del servidor y prueba **Conectar y verificar**.
