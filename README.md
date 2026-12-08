# THEMOY Telegram Bot Controller v3 (Instalación)

Archivos incluidos para instalar:
- `vercel.json`: redirige rutas hacia `index.html` en Vercel.
- `index.html`: interfaz web para conectar/corregir datos del servidor, ver métricas, subir archivos o `.zip`, detectar y guardar el token en `.env`, y controlar **Actualizar**, **Parar**, **Iniciar** y **Reiniciar**.
- `main.py` y `requirements.txt`: backend en Python (`FastAPI` + `Paramiko` + `psutil`).
- `install.sh`: script para instalar dependencias y arrancar `uvicorn main:app --host 0.0.0.0 --port 8000` en un servidor Linux/VPS.
