"""Background jobs: an agent's scheduled work, run headless and delivered to the person's channel.

A job is <agent>/jobs/<name>.json (English keys):
  {"title": "Morning brief", "schedule": {"cron": "50 7 * * *"} | {"every": "30m"} | {"at": "2026-12-10T08:00"},
   "prompt": "…" | "prompt_file": "jobs/prompts/x.md" | "command": ["./script.sh"],
   "engine": "claude", "deep": true, "context_from": ["morning"], "deliver": "default", "deliver_when": "always",
   "enabled": true, "alert_after": 3, "timeout": 1800, "catchup_minutes": 120}

`prompt` jobs ask the agent (an ephemeral session: no memory written); `command` jobs run a program in the agent's
folder and deliver its output (deliver_when "output" by default: only when it printed something).
State lives in <agent>/.alma/jobs/<name>/: state.json, runs.jsonl (one line per run) and out/<run>.md.

A single LaunchAgent runs `alma jobs tick` every minute. Each due job runs in its own process (`alma jobs run`),
so a slow one never holds the others. Delivery goes through the channel's `deliver` action and is retried on every
tick until the channel confirms it arrived; after `alert_after` failures in a row (running or delivering) an alert
goes out once. Creating, enabling and removing jobs is the person's call: an agent proposes the exact
`alma jobs add <agent> …` in a PENDIENTE and Alma runs it after the yes."""
import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from .config import BIN, REPO, Agente, cargar, escribir, global_conf, home, leer_json, listar
from .cron import Cron

PLIST = "com.github.angelbotto.alma.jobs"
DEFECTOS = {"deliver": "default", "enabled": True, "alert_after": 3, "timeout": 1800, "catchup_minutes": 120, "deep": True}
NOMBRE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


def _ahora():
    return datetime.now().replace(second=0, microsecond=0)


def carpeta(ag: Agente) -> Path:
    return ag.dir / "jobs"


def estado_dir(ag: Agente, nombre: str) -> Path:
    d = ag.estado / "jobs" / nombre
    (d / "out").mkdir(parents=True, exist_ok=True)
    return d


def leer(ag: Agente, nombre: str) -> dict:
    f = carpeta(ag) / f"{nombre}.json"
    if not f.exists():
        raise SystemExit(f"alma: {ag.nombre} no tiene el job «{nombre}»")
    return {**DEFECTOS, **json.loads(f.read_text()), "name": nombre}


def todos(ag: Agente) -> list:
    d = carpeta(ag)
    return [leer(ag, f.stem) for f in sorted(d.glob("*.json"))] if d.is_dir() else []


def guardar(ag: Agente, job: dict):
    carpeta(ag).mkdir(exist_ok=True)
    datos = {k: v for k, v in job.items() if k != "name" and DEFECTOS.get(k, object()) != v}
    escribir(carpeta(ag) / f"{job['name']}.json", json.dumps(datos, indent=2, ensure_ascii=False) + "\n")


def estado(ag: Agente, nombre: str) -> dict:
    return leer_json(estado_dir(ag, nombre) / "state.json")


def guardar_estado(ag: Agente, nombre: str, est: dict):
    escribir(estado_dir(ag, nombre) / "state.json", json.dumps(est, indent=1, ensure_ascii=False))


def intervalo(txt: str) -> timedelta:
    m = re.fullmatch(r"(\d+)\s*(m|min|h|d)", str(txt).strip())
    if not m:
        raise SystemExit(f"alma: intervalo «{txt}» no válido (ej. 30m, 2h, 1d)")
    n = int(m.group(1))
    return {"m": timedelta(minutes=n), "min": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n)}[m.group(2)]


def validar(job: dict):
    s = job.get("schedule") or {}
    if len([k for k in ("cron", "every", "at") if s.get(k)]) != 1:
        raise SystemExit("alma: el job necesita un solo horario: --cron, --every o --at")
    if s.get("cron"):
        Cron(s["cron"])
    if s.get("every"):
        intervalo(s["every"])
    if s.get("at"):
        datetime.fromisoformat(s["at"])
    if len([k for k in ("prompt", "prompt_file", "command") if job.get(k)]) != 1:
        raise SystemExit("alma: el job necesita una sola cosa que hacer: --prompt, --prompt-file o --command")


def vence(job: dict, est: dict, ahora: datetime):
    """The slot (minute) this job is due for, or None."""
    if not job.get("enabled"):
        return None
    s = job["schedule"]
    ultimo = datetime.fromisoformat(est["slot"]) if est.get("slot") else None
    if s.get("cron"):
        slot = Cron(s["cron"]).anterior(ahora, horas=max(1, job["catchup_minutes"] // 60 + 1))
        if slot and (ultimo is None or slot > ultimo) and ahora - slot <= timedelta(minutes=job["catchup_minutes"]):
            return slot
        return None
    if s.get("every"):
        return ahora if ultimo is None or ahora - ultimo >= intervalo(s["every"]) else None
    at = datetime.fromisoformat(s["at"])
    return at if ultimo is None and ahora >= at else None


def siguiente(job: dict, est: dict, ahora: datetime):
    s = job["schedule"]
    if not job.get("enabled"):
        return None
    if s.get("cron"):
        return Cron(s["cron"]).siguiente(ahora)
    if s.get("every"):
        ultimo = datetime.fromisoformat(est["slot"]) if est.get("slot") else ahora
        return max(ahora, ultimo + intervalo(s["every"]))
    return None if est.get("slot") else datetime.fromisoformat(s["at"])


# ── running ──

def _prompt(ag: Agente, job: dict) -> str:
    texto = job.get("prompt") or (ag.dir / job["prompt_file"]).read_text()
    previos = []
    for otro in job.get("context_from") or []:
        e = estado(ag, otro)
        if e.get("last_output") and Path(e["last_output"]).exists():
            previos.append(f"[Última salida de «{otro}» ({e.get('last_run', '?')}), solo como hipótesis: verifica contra las fuentes]\n"
                           + Path(e["last_output"]).read_text()[:12000])
    cab = (f"[Job programado «{job.get('title') or job['name']}», {datetime.now():%A %d %b %Y %H:%M}. Corre sin nadie mirando: "
           "no preguntes, no pidas GO; si algo necesita una decisión, déjalo como PENDIENTE al final.]")
    return "\n\n".join([cab, *previos, texto])


def _ejecutar(ag: Agente, job: dict) -> dict:
    """Run once. Returns {"ok", "text", "engine", "model"}."""
    if job.get("command"):
        r = subprocess.run(job["command"], cwd=ag.dir, capture_output=True, text=True, timeout=job["timeout"],
                           env={**os.environ, "ALMA_AGENTE": ag.nombre, "ALMA_JOB": job["name"]})
        return {"ok": r.returncode == 0, "text": (r.stdout.strip() + ("\n\n" + r.stderr.strip() if r.returncode and r.stderr.strip() else "")).strip(),
                "engine": "command"}
    from . import server

    pedido = {"texto": _prompt(ag, job), "tema": f"job-{job['name']}", "nuevo": True, "efimera": True,
              "rapido": not job.get("deep"), "motor": job.get("engine") or "", "formato": "rico"}
    r = server.pedir(ag, pedido, lambda e: None)
    if "error" in r:
        return {"ok": False, "text": r["error"], "engine": job.get("engine") or ""}
    return {"ok": not r.get("bloqueado"), "text": r.get("final", ""), "engine": r.get("motor"), "model": r.get("modelo")}


def correr(ag: Agente, nombre: str, slot: datetime = None, a_mano: bool = False) -> dict:
    job = leer(ag, nombre)
    d = estado_dir(ag, nombre)
    with open(d / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"ok": False, "skipped": "ya está corriendo"}
        est = estado(ag, nombre)
        if slot and not a_mano:
            est["slot"] = slot.isoformat()
            guardar_estado(ag, nombre, est)
        t = datetime.now()
        rid = f"{t:%Y%m%d-%H%M%S}-{t.microsecond // 1000:03d}"
        t0 = time.time()

        def vencido(*_):
            raise TimeoutError(f"pasó de {job['timeout']} s")

        signal.signal(signal.SIGALRM, vencido)
        signal.alarm(int(job["timeout"]) + 30)
        try:
            r = _ejecutar(ag, job)
        except (TimeoutError, subprocess.TimeoutExpired, OSError, RuntimeError) as e:
            r = {"ok": False, "text": f"falló: {e}"}
        finally:
            signal.alarm(0)
        salida = d / "out" / f"{rid}.md"
        hay = bool((r.get("text") or "").strip()) or not r["ok"]
        if hay:  # a frequent watchdog that has nothing to say leaves no file
            salida.write_text(r.get("text") or "")
        run = {"id": rid, "slot": slot.isoformat() if slot else None, "manual": a_mano, "ok": r["ok"], "engine": r.get("engine"),
               "model": r.get("model"), "seconds": round(time.time() - t0, 1), "output": str(salida) if hay else None, "delivered": None}
        cuando = job.get("deliver_when") or ("output" if job.get("command") else "always")
        quiere = job.get("deliver") not in (None, "", "none") and (
            cuando == "always" or (cuando == "output" and (r.get("text") or "").strip()) or (cuando == "failure" and not r["ok"]) or not r["ok"])
        est = estado(ag, nombre)
        est.update({"last_run": datetime.now().isoformat(timespec="seconds"), "last_ok": r["ok"]})
        if r["ok"] and hay:
            est["last_output"] = str(salida)
        est["fails"] = 0 if r["ok"] else est.get("fails", 0) + 1
        if quiere:
            est.setdefault("pending", []).append(rid)
            run["delivered"] = False
        guardar_estado(ag, nombre, est)
        from . import observability

        observability.job(ag.nombre, nombre, r["ok"], est["fails"], len(est.get("pending") or []))
        if not r["ok"]:
            observability.error("job", mensaje=f"{ag.nombre}/{nombre}: {(r.get('text') or '')[:600]}", nivel="warning",
                                agent=ag.nombre, job=nombre)
        with open(d / "runs.jsonl", "a") as f:
            f.write(json.dumps(run, ensure_ascii=False) + "\n")
        _podar(d, est)
    if quiere:
        entregar_pendientes(ag, job)
    alertar_si_hace_falta(ag, job)
    return {**run, "text": r.get("text", "")}


GUARDAR_SALIDAS = 300
GUARDAR_CORRIDAS = 5000


def _podar(d, est: dict):
    """Keep the last outputs and runs; never one still waiting for delivery or used as context."""
    vivas = {f"{x}.md" for x in est.get("pending") or []} | {os.path.basename(est.get("last_output") or "")}
    salidas = sorted((d / "out").glob("*.md"))
    for f in salidas[:-GUARDAR_SALIDAS] if len(salidas) > GUARDAR_SALIDAS else []:
        if f.name not in vivas:
            f.unlink()
    runs = d / "runs.jsonl"
    if runs.stat().st_size > GUARDAR_CORRIDAS * 400:
        lineas = runs.read_text().splitlines()
        if len(lineas) > GUARDAR_CORRIDAS:
            tmp = runs.with_suffix(".tmp")
            tmp.write_text("\n".join(lineas[-GUARDAR_CORRIDAS:]) + "\n")
            tmp.replace(runs)


# ── delivery ──

def canal_deliver(canal: str, pedido: dict) -> dict:
    from . import channel

    if canal == "default":
        canal = channel.por_defecto()
        if not canal:
            return {"ok": False, "error": "no hay canal de entrega: pon `jobs.deliver` o `channel` en _comun/config.json"}
    return channel.call(canal, pedido)


def entregar_pendientes(ag: Agente, job: dict):
    from . import rich as rico

    est = estado(ag, job["name"])
    pendientes = list(est.get("pending") or [])
    if not pendientes:
        return
    runs = {json.loads(l)["id"]: json.loads(l) for l in (estado_dir(ag, job["name"]) / "runs.jsonl").read_text().splitlines() if l.strip()}
    quedan = []
    for rid in pendientes:
        run = runs.get(rid)
        if not run:
            continue
        texto = Path(run["output"]).read_text() if Path(run["output"]).exists() else ""
        if not run["ok"]:
            texto = f"> [!WARNING] El job «{job.get('title') or job['name']}» falló\n> {texto[:1500]}"
        partes = rico.partes(texto)
        pedido = {"action": "deliver", "agent": ag.nombre, "id": f"{job['name']}-{rid}", "kind": "job", "job": job["name"],
                  "title": job.get("title") or job["name"], "ok": run["ok"], "text": texto, "ts": run["id"],
                  "engine": run.get("engine"), "model": run.get("model"),
                  **{k: partes[k] for k in ("ui", "pendiente") if partes[k]}}
        r = canal_deliver(job["deliver"], pedido)
        if r.get("ok"):
            _marcar_entrega(ag, job["name"], rid, True)
        else:
            quedan.append(rid)
            est.setdefault("delivery_errors", {})[rid] = r.get("error", "?")
    est = {**estado(ag, job["name"]), "pending": quedan, "delivery_errors": {k: v for k, v in est.get("delivery_errors", {}).items() if k in quedan}}
    est["delivery_fails"] = (est.get("delivery_fails", 0) + 1) if quedan else 0
    guardar_estado(ag, job["name"], est)


def _marcar_entrega(ag: Agente, nombre: str, rid: str, ok: bool):
    with open(estado_dir(ag, nombre) / "deliveries.jsonl", "a") as f:
        f.write(json.dumps({"run": rid, "delivered": ok, "at": datetime.now().isoformat(timespec="seconds")}) + "\n")


def alertar_si_hace_falta(ag: Agente, job: dict):
    est = estado(ag, job["name"])
    racha = max(est.get("fails", 0), est.get("delivery_fails", 0))
    if racha < job["alert_after"]:
        if est.get("alerted"):
            est["alerted"] = False
            guardar_estado(ag, job["name"], est)
        return
    if est.get("alerted"):
        return
    motivo = (f"{est.get('fails', 0)} corridas fallidas seguidas" if est.get("fails", 0) >= job["alert_after"]
              else f"{est.get('delivery_fails', 0)} intentos de entrega fallidos (último error: {list((est.get('delivery_errors') or {}).values())[-1:] or ['?']})")
    texto = f"> [!CAUTION] Job «{job.get('title') or job['name']}» de {ag.titulo}\n> {motivo}. Revisa con `alma jobs runs {ag.nombre} {job['name']}`."
    with open(home() / "_comun" / "jobs-alertas.log", "a") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M} {ag.nombre}/{job['name']}: {motivo}\n")
    canal = (global_conf().get("jobs") or {}).get("alert_channel") or job["deliver"]
    if canal not in (None, "", "none"):
        r = canal_deliver(canal, {"action": "deliver", "agent": ag.nombre, "id": f"alerta-{job['name']}-{datetime.now():%Y%m%d%H%M}",
                                  "kind": "alert", "job": job["name"], "title": "Alerta de job", "ok": False, "text": texto})
        est["alerted"] = bool(r.get("ok"))
    guardar_estado(ag, job["name"], est)


# ── scheduler ──

def corriendo(ag: Agente, nombre: str) -> bool:
    f = estado_dir(ag, nombre) / "lock"
    if not f.exists():
        return False
    with open(f, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(lock, fcntl.LOCK_UN)
    return False


def lanzar(ag: Agente, nombre: str):
    """Run a job now, detached (what the chat's «run now» button does)."""
    subprocess.Popen([sys.executable, str(BIN), "jobs", "run", ag.nombre, nombre], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)


def corridas(ag: Agente, nombre: str, n: int = 20) -> list:
    f = estado_dir(ag, nombre) / "runs.jsonl"
    runs = [json.loads(l) for l in f.read_text().splitlines()[-n:]] if f.exists() else []
    entregas = estado_dir(ag, nombre) / "deliveries.jsonl"
    llegaron = {json.loads(l)["run"] for l in entregas.read_text().splitlines()} if entregas.exists() else set()
    for r in runs:
        r["delivered"] = True if r["id"] in llegaron else r["delivered"]
    return runs


def vista(ag: Agente, j: dict, ahora: datetime) -> dict:
    """One job as the chat panel shows it."""
    est = estado(ag, j["name"])
    sig = siguiente(j, est, ahora)
    ultima = est.get("last_output")
    previa = ""
    if ultima and os.path.exists(ultima):
        previa = open(ultima, errors="replace").read(400).strip()
    s = j["schedule"]
    return {"agent": ag.nombre, "name": j["name"], "title": j.get("title") or j["name"], "schedule": s,
            "schedule_text": s.get("cron") or (f"cada {s['every']}" if s.get("every") else f"una vez: {s.get('at')}"),
            "enabled": j["enabled"], "kind": "command" if j.get("command") else "prompt",
            "engine": j.get("engine") or ("command" if j.get("command") else ""), "deliver": j.get("deliver"),
            "running": corriendo(ag, j["name"]), "next": sig.isoformat(timespec="minutes") if sig else None,
            "last_run": est.get("last_run"), "last_ok": est.get("last_ok"), "consecutive_failures": est.get("fails", 0),
            "pending": len(est.get("pending") or []), "last_output_preview": previa}


def tick() -> list:
    """Start every due job in its own process and retry pending deliveries. Called each minute by launchd."""
    ahora = _ahora()
    lanzados = []
    for ag in listar():
        for job in todos(ag):
            try:
                est = estado(ag, job["name"])
                slot = vence(job, est, ahora)
                if slot:
                    est["slot"] = slot.isoformat()
                    guardar_estado(ag, job["name"], est)
                    subprocess.Popen([sys.executable, str(BIN), "jobs", "run", ag.nombre, job["name"], "--slot", slot.isoformat()],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)
                    lanzados.append(f"{ag.nombre}/{job['name']}")
                elif est.get("pending"):
                    entregar_pendientes(ag, job)
                    alertar_si_hace_falta(ag, job)
            except (SystemExit, ValueError, OSError) as e:
                with open(home() / "_comun" / "jobs-alertas.log", "a") as f:
                    f.write(f"{datetime.now():%Y-%m-%d %H:%M} {ag.nombre}/{job.get('name')}: tick: {e}\n")
    return lanzados


def plist_ruta() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{PLIST}.plist"


def instalar(via_ssh: str = "") -> str:
    """Load the LaunchAgent. `via_ssh` runs each tick through `ssh <host>`: for when the code lives on an external
    volume that launchd processes can't open without a privacy prompt, while sshd already can."""
    log = home() / "_comun" / "jobs.log"
    if not shutil.which("launchctl"):
        raise SystemExit("alma: el programador usa launchd (macOS). En Linux, agrega a `crontab -e`:\n"
                         f"* * * * * ALMA_HOME={shlex.quote(str(home()))} {shlex.quote(sys.executable)} {shlex.quote(str(BIN))} jobs tick >> {shlex.quote(str(log))} 2>&1")
    path = os.pathsep.join([str(BIN.parent), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin", str(Path.home() / ".local/bin")])
    argv = [sys.executable, str(BIN), "jobs", "tick"]
    if via_ssh:
        remoto = " ".join(shlex.quote(x) for x in ["env", f"ALMA_HOME={home()}", f"PATH={path}", *argv])
        argv = ["/usr/bin/ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", via_ssh, remoto]
    from xml.sax.saxutils import escape

    programa = "".join(f"<string>{escape(x)}</string>" for x in argv)
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{PLIST}</string>
  <key>ProgramArguments</key><array>{programa}</array>
  <key>EnvironmentVariables</key><dict><key>ALMA_HOME</key><string>{home()}</string><key>PATH</key><string>{path}</string></dict>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict></plist>
"""
    f = plist_ruta()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(plist)
    dominio = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{dominio}/{PLIST}"], capture_output=True)
    r = subprocess.run(["launchctl", "bootstrap", dominio, str(f)], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"alma: launchctl no cargó {f}: {r.stderr.strip()}")
    return str(f)


def desinstalar():
    if shutil.which("launchctl"):
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{PLIST}"], capture_output=True)
    plist_ruta().unlink(missing_ok=True)


def instalado() -> bool:
    if not shutil.which("launchctl"):
        return False
    return subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{PLIST}"], capture_output=True).returncode == 0


def nuevo(ag: Agente, nombre: str, a) -> dict:
    if not NOMBRE.match(nombre):
        raise SystemExit("alma: el nombre del job va en minúsculas, números y guiones")
    if (carpeta(ag) / f"{nombre}.json").exists() and not a.replace:
        raise SystemExit(f"alma: {ag.nombre} ya tiene el job «{nombre}» (usa --replace)")
    job = {"name": nombre, "schedule": {k: v for k, v in (("cron", a.cron), ("every", a.every), ("at", a.at)) if v},
           **{k: v for k, v in (("title", a.title), ("prompt", a.prompt), ("prompt_file", a.prompt_file), ("engine", a.engine),
                                ("deliver", a.deliver), ("deliver_when", a.deliver_when)) if v}}
    if a.command:
        job["command"] = shlex.split(a.command) if isinstance(a.command, str) else list(a.command)
    if a.prompt_file and not (ag.dir / a.prompt_file).exists():
        raise SystemExit(f"alma: no existe {ag.dir / a.prompt_file}")
    if a.context_from:
        job["context_from"] = a.context_from
    if a.fast:
        job["deep"] = False
    if a.disabled:
        job["enabled"] = False
    for k in ("alert_after", "timeout", "catchup_minutes"):
        if getattr(a, k) is not None:
            job[k] = getattr(a, k)
    validar({**DEFECTOS, **job})
    guardar(ag, job)
    return leer(ag, nombre)
