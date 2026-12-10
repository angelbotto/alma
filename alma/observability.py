"""Errors to a Sentry-compatible tracker (GlitchTip, Sentry) and metrics as a Prometheus textfile. Both are off
unless `_comun/config.json` turns them on, and neither may ever break the thing it observes:

  "observability": {
    "errors":  {"dsn_command": ["secret", "ALMA_SENTRY_DSN"], "environment": "laptop"},
    "metrics": {"textfile": "/opt/homebrew/var/node_exporter/textfile/alma.prom"}
  }

`dsn_command` prints the DSN (so it is never written in a config file). The textfile goes in node_exporter's
`--collector.textfile.directory`; Prometheus scrapes it with the rest of the host.

Metrics (all labelled by agent):
  alma_requests_total{engine,ok}            answers served by the warm server
  alma_request_first_ms_sum/_count{engine}  time to first text; alma_request_ms_sum/_count total time
  alma_job_runs_total{job,ok}               job runs; alma_job_consecutive_failures{job}; alma_job_last_success_seconds{job}
  alma_job_pending_deliveries{job}          outputs the channel hasn't confirmed yet
  alma_eval_passed{engine,case}             1/0 per case of the last `alma test`; alma_eval_pass_ratio{engine}
  alma_errors_total{component}              errors reported (also sent to the tracker when on)
  alma_eval_warm_ms{engine}                 warm-session time to first text in the last `alma test`
  alma_quota_used_percent{engine,account}   subscription used (from `alma quota --check`)
  alma_quota_switches_total{from,to}        answers moved to the fallback because the account was full
  alma_backup_*                             last success, size and duration of `alma backup run`"""
import fcntl
import json
import os
import platform
import subprocess
import time
import traceback
import urllib.parse
import urllib.request
import uuid

from .config import comun_dir, global_conf

_DSN = None


def _conf(parte: str) -> dict:
    return ((global_conf().get("observability") or {}).get(parte)) or {}


# ── metrics ──

def _almacen():
    return comun_dir() / ".metricas.json"


def _clave(nombre: str, etiquetas: dict) -> str:
    return nombre + "{" + ",".join(f'{k}="{str(v)}"' for k, v in sorted(etiquetas.items())) + "}"


def _cambiar(fn):
    destino = _conf("metrics").get("textfile")
    if not destino:
        return
    try:
        f = _almacen()
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                datos = json.loads(f.read_text())
            except (OSError, ValueError):
                datos = {}
            fn(datos)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(datos, ensure_ascii=False))
            tmp.replace(f)
            _escribir_textfile(destino, datos)
    except Exception:  # noqa: BLE001 — metrics never break Alma
        pass


def _escribir_textfile(destino: str, datos: dict):
    lineas, tipos = [], set()
    for clave in sorted(datos):
        nombre = clave.split("{", 1)[0]
        if nombre not in tipos:
            tipos.add(nombre)
            lineas.append(f"# TYPE {nombre} {'counter' if nombre.endswith(('_total', '_sum', '_count')) else 'gauge'}")
        lineas.append(f"{clave} {datos[clave]}")
    d = os.path.dirname(destino)
    os.makedirs(d, exist_ok=True)
    tmp = destino + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(lineas) + "\n")
    os.replace(tmp, destino)


def sumar(nombre: str, valor: float = 1, **etiquetas):
    _cambiar(lambda d: d.__setitem__(_clave(nombre, etiquetas), d.get(_clave(nombre, etiquetas), 0) + valor))


def fijar(nombre: str, valor: float, **etiquetas):
    _cambiar(lambda d: d.__setitem__(_clave(nombre, etiquetas), valor))


def pedido(agente: str, motor: str, ok: bool, ms_primer, ms_total):
    def fn(d):
        for n, v, e in (("alma_requests_total", 1, {"agent": agente, "engine": motor, "ok": str(ok).lower()}),
                        ("alma_request_first_ms_sum", ms_primer or 0, {"agent": agente, "engine": motor}),
                        ("alma_request_first_ms_count", 1, {"agent": agente, "engine": motor}),
                        ("alma_request_ms_sum", ms_total or 0, {"agent": agente, "engine": motor}),
                        ("alma_request_ms_count", 1, {"agent": agente, "engine": motor})):
            d[_clave(n, e)] = d.get(_clave(n, e), 0) + v
    _cambiar(fn)


def job(agente: str, nombre: str, ok: bool, fallas: int, pendientes: int):
    def fn(d):
        e = {"agent": agente, "job": nombre}
        k = _clave("alma_job_runs_total", {**e, "ok": str(ok).lower()})
        d[k] = d.get(k, 0) + 1
        d[_clave("alma_job_consecutive_failures", e)] = fallas
        d[_clave("alma_job_pending_deliveries", e)] = pendientes
        if ok:
            d[_clave("alma_job_last_success_seconds", e)] = int(time.time())
    _cambiar(fn)


def prueba(agente: str, motor: str, casos: list):
    def fn(d):
        for c in casos:
            d[_clave("alma_eval_passed", {"agent": agente, "engine": motor, "case": c["nombre"]})] = 1 if c["pasa"] else 0
        if casos:
            d[_clave("alma_eval_pass_ratio", {"agent": agente, "engine": motor})] = round(sum(c["pasa"] for c in casos) / len(casos), 3)
    _cambiar(fn)


# ── errors ──

def _dsn():
    global _DSN
    if _DSN is None:
        cmd = _conf("errors").get("dsn_command")
        _DSN = ""
        if cmd:
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
                _DSN = r.stdout.strip() if r.returncode == 0 else ""
            except (OSError, subprocess.TimeoutExpired):
                _DSN = ""
    return _DSN


def _cuadros(tb) -> list:
    return [{"filename": os.path.relpath(f.filename) if f.filename.startswith(os.getcwd()) else f.filename,
             "function": f.name, "lineno": f.lineno, "in_app": "/alma/" in f.filename or "/engines/" in f.filename}
            for f in traceback.extract_tb(tb)][-30:]


def error(componente: str, exc: BaseException = None, mensaje: str = "", nivel: str = "error", **etiquetas) -> bool:
    """Send one event. Returns whether the tracker accepted it. Never raises."""
    try:
        sumar("alma_errors_total", component=componente, agent=etiquetas.get("agent", ""))
        dsn = _dsn()
        if not dsn:
            return False
        u = urllib.parse.urlsplit(dsn)
        proyecto = u.path.strip("/").split("/")[-1]
        evento = {"event_id": uuid.uuid4().hex, "timestamp": time.time(), "level": nivel, "platform": "python",
                  "logger": f"alma.{componente}", "server_name": platform.node(),
                  "environment": _conf("errors").get("environment") or platform.node(),
                  "tags": {"component": componente, **{k: str(v) for k, v in etiquetas.items() if v}}}
        if exc is not None:
            evento["exception"] = {"values": [{"type": type(exc).__name__, "value": str(exc)[:500],
                                               "stacktrace": {"frames": _cuadros(exc.__traceback__)}}]}
        else:
            evento["message"] = {"formatted": mensaje[:1000]}
        req = urllib.request.Request(f"{u.scheme}://{u.hostname}{':' + str(u.port) if u.port else ''}/api/{proyecto}/store/",
                                     data=json.dumps(evento).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "alma/1",
                                              "X-Sentry-Auth": f"Sentry sentry_version=7, sentry_client=alma/1, sentry_key={u.username}"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return 200 <= r.status < 300
    except Exception:  # noqa: BLE001
        return False


def fallo_cli(exc: BaseException, argv: list):
    """Report an unexpected crash of a CLI command (the caller re-raises)."""
    palabras = [a for a in argv if not a.startswith("-")]
    error("cli", exc, command=" ".join(palabras[:2]), agent=os.environ.get("ALMA_AGENTE", ""))
