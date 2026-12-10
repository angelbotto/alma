"""Calling a channel plugin: one JSON request on stdin, one JSON answer (its last line) on stdout.

Actions a channel may implement:
  open     {"action": "open", "agent", "title", "folder", "argv"}  → {"ok", "tab", "resumed"}   a screen session
  deliver  {"action": "deliver", "agent", "id", "text", "kind", …}  → {"ok", "duplicate"}       a message from a job
A channel answers {"ok": false, "error": "unknown action"} to the ones it doesn't do."""
import json
import subprocess
import sys

from . import plugins
from .config import global_conf


def call(nombre: str, pedido: dict, timeout: int = 90) -> dict:
    try:
        ejecutable = plugins.ruta("channels", nombre)
    except SystemExit as e:
        return {"ok": False, "error": str(e.code).removeprefix("alma: ")}
    with open(ejecutable, "rb") as f:
        python = b"python" in f.readline()
    argv = [sys.executable, str(ejecutable)] if python else [str(ejecutable)]
    try:
        r = subprocess.run(argv, input=json.dumps(pedido, ensure_ascii=False), capture_output=True, text=True, timeout=timeout)
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"ok": False, "error": (r.stderr or r.stdout).strip()[-300:] or f"salida {r.returncode}"}
    except (subprocess.TimeoutExpired, OSError) as e:
        return {"ok": False, "error": str(e)[-300:]}


def por_defecto() -> str:
    """Where jobs deliver when they don't say: `jobs.deliver`, else the session channel (`channel`), else nowhere."""
    g = global_conf()
    c = (g.get("jobs") or {}).get("deliver") or g.get("canal") or ""
    return "" if c in ("aqui", "here", "none") else c
