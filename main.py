import os
import re
import time
import shutil
import tempfile
import zipfile
from typing import Optional, List
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import paramiko
import psutil

app = FastAPI(title="THEMOY Telegram Bot Controller API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

TOKEN_REGEX = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{25,}\b")


class ServerConfig(BaseModel):
    host: str
    port: int = 22
    username: str
    password: Optional[str] = None
    private_key: Optional[str] = None
    bot_dir: str = "/root/telegram_bot"
    entry_file: str = "bot.py"
    bot_token: Optional[str] = None


class ActionRequest(BaseModel):
    config: ServerConfig
    action: str


def open_ssh(cfg: ServerConfig) -> paramiko.SSHClient:
    if not cfg.host or not cfg.host.strip() or not cfg.username or not cfg.username.strip():
        raise HTTPException(
            status_code=400,
            detail="Faltan Host/IP o Usuario del servidor. Corrige los datos de conexión.",
        )
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    connect_kwargs = {
        "hostname": cfg.host.strip(),
        "port": int(cfg.port or 22),
        "username": cfg.username.strip(),
        "timeout": 10,
        "banner_timeout": 10,
        "auth_timeout": 10,
    }
    if cfg.private_key and cfg.private_key.strip():
        key_io = tempfile.NamedTemporaryFile("w+", delete=False)
        try:
            key_io.write(cfg.private_key.strip() + "\n")
            key_io.flush()
            key_io.close()
            pkey = None
            for loader in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey):
                try:
                    pkey = loader.from_private_key_file(key_io.name)
                    break
                except Exception:
                    continue
            if not pkey:
                raise HTTPException(
                    status_code=400,
                    detail="Clave privada SSH no válida. Revisa o corrige los datos de acceso.",
                )
            connect_kwargs["pkey"] = pkey
        finally:
            if os.path.exists(key_io.name):
                os.remove(key_io.name)
    elif cfg.password is not None:
        connect_kwargs["password"] = cfg.password
    else:
        raise HTTPException(
            status_code=400,
            detail="Debes indicar contraseña o clave privada SSH para conectar al servidor.",
        )

    try:
        client.connect(**connect_kwargs)
        return client
    except paramiko.AuthenticationException:
        raise HTTPException(
            status_code=401,
            detail="Autenticación fallida: revisa el usuario, contraseña o clave SSH del servidor.",
        )
    except paramiko.SSHException as e:
        raise HTTPException(
            status_code=502,
            detail=f"Error de conexión SSH (revisa Host/IP o Puerto): {str(e)}",
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"No se pudo conectar al servidor (revisa Host/IP, Puerto y red): {str(e)}",
        )


def run_cmd(ssh: paramiko.SSHClient, cmd: str, timeout: int = 25):
    stdin, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    code = stdout.channel.recv_exit_status()
    return code, out, err


def inspect_token_in_remote(ssh: paramiko.SSHClient, bot_dir: str, entry_file: str):
    safe_dir = (bot_dir or "/root/telegram_bot").rstrip("/")
    entry_name = os.path.basename(entry_file or "bot.py")
    cmd = (
        f"mkdir -p '{safe_dir}' && "
        f"for f in '{safe_dir}/.env' '{safe_dir}/config.py' '{safe_dir}/settings.py' '{safe_dir}/{entry_name}'; do "
        f"  if [ -f \"$f\" ]; then echo \"=== $f ===\"; head -c 16384 \"$f\"; echo \"\"; fi; "
        f"done"
    )
    _, out, _ = run_cmd(ssh, cmd)
    matches = TOKEN_REGEX.findall(out)
    env_has_key = False
    marker = f"=== {safe_dir}/.env ==="
    if marker in out:
        env_section = out.split(marker, 1)[1].split("=== ", 1)[0]
        if re.search(r"(BOT_TOKEN|TELEGRAM_TOKEN|TOKEN)\s*=\s*\S+", env_section):
            env_has_key = True
    found = bool(matches or env_has_key)
    masked = None
    if matches:
        t = matches[0]
        masked = t[:8] + "..." + t[-5:] if len(t) > 14 else "***"
    elif env_has_key:
        masked = "Definido en .env"
    return found, masked


def collect_remote_metrics(ssh: paramiko.SSHClient, bot_dir: str, entry_file: str):
    safe_dir = (bot_dir or "/root/telegram_bot").rstrip("/")
    entry_base = os.path.basename(entry_file or "bot.py")
    py_snippet = (
        "import os, shutil, json; "
        "load1, _, _ = os.getloadavg(); "
        "ncpu = os.cpu_count() or 1; "
        "cpu_pct = round(min(100.0, (load1 / ncpu) * 100.0), 1); "
        "f = open('/proc/meminfo').read() if os.path.exists('/proc/meminfo') else ''; "
        "lines = dict(line.split(':', 1) for line in f.splitlines() if ':' in line); "
        "tot_kb = int(lines.get('MemTotal', '0 kb').strip().split()[0] or 0); "
        "avail_kb = int(lines.get('MemAvailable', lines.get('MemFree', '0 kb')).strip().split()[0] or 0); "
        "used_mb = round((tot_kb - avail_kb) / 1024, 1); "
        "tot_mb = round(tot_kb / 1024, 1); "
        "ram_pct = round(((tot_kb - avail_kb) / tot_kb) * 100, 1) if tot_kb else 0.0; "
        "du = shutil.disk_usage('/'); "
        "disk_used_gb = round((du.total - du.free) / (1024**3), 2); "
        "disk_tot_gb = round(du.total / (1024**3), 2); "
        "disk_pct = round(((du.total - du.free) / du.total) * 100, 1) if du.total else 0.0; "
        "up_s = float(open('/proc/uptime').read().split()[0]) if os.path.exists('/proc/uptime') else 0.0; "
        "print(json.dumps({'cpu_pct': cpu_pct, 'cores': ncpu, 'ram_used_mb': used_mb, 'ram_total_mb': tot_mb, 'ram_pct': ram_pct, 'disk_used_gb': disk_used_gb, 'disk_total_gb': disk_tot_gb, 'disk_pct': disk_pct, 'uptime_sec': int(up_s)}))"
    )
    cmd = f"python3 -c \"{py_snippet}\" 2>/dev/null || echo '{{}}'"
    _, out, _ = run_cmd(ssh, cmd)
    metrics = {}
    try:
        metrics = json.loads(out.splitlines()[-1]) if out.strip() else {}
    except Exception:
        metrics = {}

    _, ps_out, _ = run_cmd(ssh, f"pgrep -f '{entry_base}' | head -n 5")
    running = bool(ps_out.strip())
    pid = ps_out.splitlines()[0].strip() if running else None
    metrics["bot_running"] = running
    metrics["bot_pid"] = pid
    metrics["entry_file"] = entry_base
    metrics["bot_dir"] = safe_dir
    return metrics


@app.get("/health")
def health():
    return {
        "ok": True,
        "service": "THEMOY Telegram Bot Controller API",
        "local_cpu": psutil.cpu_percent(interval=0.1),
    }


@app.post("/api/connect")
def api_connect(cfg: ServerConfig):
    ssh = open_ssh(cfg)
    try:
        token_found, token_preview = inspect_token_in_remote(ssh, cfg.bot_dir, cfg.entry_file)
        metrics = collect_remote_metrics(ssh, cfg.bot_dir, cfg.entry_file)
        return {
            "ok": True,
            "message": f"Conectado a {cfg.username}@{cfg.host}:{cfg.port}",
            "token_found": token_found,
            "token_preview": token_preview,
            "metrics": metrics,
        }
    finally:
        ssh.close()


@app.post("/api/save-token")
def api_save_token(cfg: ServerConfig):
    if not cfg.bot_token or not TOKEN_REGEX.match(cfg.bot_token.strip()):
        raise HTTPException(
            status_code=400,
            detail="El formato del token de Telegram no es válido (ejemplo: 123456789:AAH...).",
        )
    ssh = open_ssh(cfg)
    try:
        safe_dir = (cfg.bot_dir or "/root/telegram_bot").rstrip("/")
        clean_token = cfg.bot_token.strip()
        py_env_cmd = (
            f"import os, re; p='{safe_dir}/.env'; "
            f"txt=open(p).read() if os.path.exists(p) else ''; "
            f"line='BOT_TOKEN={clean_token}\\n'; "
            f"txt2, n = re.subn(r'(?m)^BOT_TOKEN=.*$', line.strip(), txt); "
            f"if n == 0: txt2 = (txt + ('\\n' if txt and not txt.endswith('\\n') else '') + line); "
            f"open(p,'w').write(txt2)"
        )
        cmd = f"mkdir -p '{safe_dir}' && touch '{safe_dir}/.env' && python3 -c \"{py_env_cmd}\""
        code, _, err = run_cmd(ssh, cmd)
        if code != 0:
            raise HTTPException(status_code=500, detail=f"No se pudo guardar el token en .env: {err}")
        token_found, token_preview = inspect_token_in_remote(ssh, cfg.bot_dir, cfg.entry_file)
        return {
            "ok": True,
            "message": "Token de Telegram guardado en .env correctamente.",
            "token_found": token_found,
            "token_preview": token_preview,
        }
    finally:
        ssh.close()


@app.post("/api/upload")
async def api_upload(
    host: str = Form(...),
    port: int = Form(22),
    username: str = Form(...),
    password: Optional[str] = Form(None),
    private_key: Optional[str] = Form(None),
    bot_dir: str = Form("/root/telegram_bot"),
    entry_file: str = Form("bot.py"),
    bot_token: Optional[str] = Form(None),
    files: List[UploadFile] = File(...),
):
    cfg = ServerConfig(
        host=host,
        port=port,
        username=username,
        password=password,
        private_key=private_key,
        bot_dir=bot_dir,
        entry_file=entry_file,
        bot_token=bot_token,
    )
    ssh = open_ssh(cfg)
    sftp = None
    tmp_dir = tempfile.mkdtemp(prefix="themoy_upload_")
    try:
        sftp = ssh.open_sftp()
        safe_dir = (cfg.bot_dir or "/root/telegram_bot").rstrip("/")
        run_cmd(ssh, f"mkdir -p '{safe_dir}'")

        uploaded_names = []
        for f in files:
            rel_name = (f.filename or "file.bin").lstrip("/")
            if not rel_name:
                continue
            local_path = os.path.join(tmp_dir, os.path.basename(rel_name))
            with open(local_path, "wb") as out_f:
                shutil.copyfileobj(f.file, out_f)

            if rel_name.lower().endswith(".zip"):
                extract_dir = os.path.join(tmp_dir, "extracted")
                os.makedirs(extract_dir, exist_ok=True)
                with zipfile.ZipFile(local_path, "r") as zf:
                    zf.extractall(extract_dir)
                for root, _, zfiles in os.walk(extract_dir):
                    for zf_name in zfiles:
                        full_local = os.path.join(root, zf_name)
                        rel_inside = os.path.relpath(full_local, extract_dir).replace("\\", "/")
                        if rel_inside.startswith("__MACOSX"):
                            continue
                        remote_target = f"{safe_dir}/{rel_inside}"
                        remote_parent = os.path.dirname(remote_target)
                        run_cmd(ssh, f"mkdir -p '{remote_parent}'")
                        sftp.put(full_local, remote_target)
                        uploaded_names.append(rel_inside)
            else:
                remote_target = f"{safe_dir}/{os.path.basename(rel_name)}"
                sftp.put(local_path, remote_target)
                uploaded_names.append(os.path.basename(rel_name))

        if cfg.bot_token and TOKEN_REGEX.match(cfg.bot_token.strip()):
            clean_token = cfg.bot_token.strip()
            run_cmd(
                ssh,
                f"touch '{safe_dir}/.env' && grep -q '^BOT_TOKEN=' '{safe_dir}/.env' "
                f"&& sed -i 's|^BOT_TOKEN=.*|BOT_TOKEN={clean_token}|' '{safe_dir}/.env' "
                f"|| echo 'BOT_TOKEN={clean_token}' >> '{safe_dir}/.env'",
            )

        token_found, token_preview = inspect_token_in_remote(ssh, cfg.bot_dir, cfg.entry_file)
        metrics = collect_remote_metrics(ssh, cfg.bot_dir, cfg.entry_file)
        return {
            "ok": True,
            "uploaded": uploaded_names,
            "token_found": token_found,
            "token_preview": token_preview,
            "metrics": metrics,
            "message": f"Se subieron {len(uploaded_names)} archivo(s) a {safe_dir}.",
        }
    finally:
        if sftp:
            try:
                sftp.close()
            except Exception:
                pass
        ssh.close()
        shutil.rmtree(tmp_dir, ignore_errors=True)


@app.post("/api/action")
def api_action(req: ActionRequest):
    cfg = req.config
    action = (req.action or "").lower().strip()
    if action not in {"update", "stop", "start", "restart", "check_token", "metrics"}:
        raise HTTPException(status_code=400, detail=f"Acción no soportada: {action}")

    ssh = open_ssh(cfg)
    try:
        safe_dir = (cfg.bot_dir or "/root/telegram_bot").rstrip("/")
        entry_base = os.path.basename(cfg.entry_file or "bot.py")
        token_found, token_preview = inspect_token_in_remote(ssh, cfg.bot_dir, cfg.entry_file)

        if action == "check_token":
            metrics = collect_remote_metrics(ssh, cfg.bot_dir, cfg.entry_file)
            return {
                "ok": True,
                "token_found": token_found,
                "token_preview": token_preview,
                "metrics": metrics,
                "message": "Token de Telegram encontrado."
                if token_found
                else "No se encontró el token del bot de Telegram en los archivos.",
            }

        if action == "metrics":
            metrics = collect_remote_metrics(ssh, cfg.bot_dir, cfg.entry_file)
            return {
                "ok": True,
                "token_found": token_found,
                "token_preview": token_preview,
                "metrics": metrics,
            }

        if action in {"start", "restart"} and not token_found:
            metrics = collect_remote_metrics(ssh, cfg.bot_dir, cfg.entry_file)
            return {
                "ok": False,
                "missing_token": True,
                "token_found": False,
                "token_preview": None,
                "metrics": metrics,
                "message": "No se encontró el token del bot de Telegram en los archivos. Ingrésalo aquí para continuar.",
            }

        if action == "update":
            cmd = (
                f"mkdir -p '{safe_dir}' && cd '{safe_dir}' && "
                f"if [ -d .git ]; then git pull; fi && "
                f"if [ -f requirements.txt ]; then pip3 install --break-system-packages -r requirements.txt 2>&1 || pip install -r requirements.txt 2>&1; else echo 'Sin requirements.txt'; fi"
            )
            code, out, err = run_cmd(ssh, cmd, timeout=120)
            metrics = collect_remote_metrics(ssh, cfg.bot_dir, cfg.entry_file)
            return {
                "ok": code == 0,
                "token_found": token_found,
                "token_preview": token_preview,
                "metrics": metrics,
                "output": (out + "\n" + err).strip(),
                "message": "Actualización completada." if code == 0 else f"Error al actualizar: {err or out}",
            }

        if action == "stop":
            run_cmd(ssh, f"pkill -f '{entry_base}' || true")
            time.sleep(0.5)
            metrics = collect_remote_metrics(ssh, cfg.bot_dir, cfg.entry_file)
            return {
                "ok": not metrics.get("bot_running", False),
                "token_found": token_found,
                "token_preview": token_preview,
                "metrics": metrics,
                "message": f"Bot detenido ({entry_base}).",
            }

        if action == "start":
            start_cmd = (
                f"mkdir -p '{safe_dir}' && cd '{safe_dir}' && "
                f"set -a; [ -f .env ] && . ./.env; set +a; "
                f"nohup python3 '{entry_base}' > bot.log 2>&1 < /dev/null & "
                f"sleep 1 && pgrep -f '{entry_base}' | head -n 1"
            )
            _, out, err = run_cmd(ssh, start_cmd)
            time.sleep(0.6)
            metrics = collect_remote_metrics(ssh, cfg.bot_dir, cfg.entry_file)
            return {
                "ok": metrics.get("bot_running", False),
                "token_found": token_found,
                "token_preview": token_preview,
                "metrics": metrics,
                "output": (out + "\n" + err).strip(),
                "message": f"Bot iniciado ({entry_base})."
                if metrics.get("bot_running", False)
                else f"No arrancó el bot: {err or out}",
            }

        if action == "restart":
            restart_cmd = (
                f"pkill -f '{entry_base}' || true; sleep 0.6; "
                f"mkdir -p '{safe_dir}' && cd '{safe_dir}' && "
                f"set -a; [ -f .env ] && . ./.env; set +a; "
                f"nohup python3 '{entry_base}' > bot.log 2>&1 < /dev/null & "
                f"sleep 1 && pgrep -f '{entry_base}' | head -n 1"
            )
            _, out, err = run_cmd(ssh, restart_cmd)
            time.sleep(0.6)
            metrics = collect_remote_metrics(ssh, cfg.bot_dir, cfg.entry_file)
            return {
                "ok": metrics.get("bot_running", False),
                "token_found": token_found,
                "token_preview": token_preview,
                "metrics": metrics,
                "output": (out + "\n" + err).strip(),
                "message": f"Bot reiniciado ({entry_base})."
                if metrics.get("bot_running", False)
                else f"Error al reiniciar: {err or out}",
            }

    finally:
        ssh.close()
