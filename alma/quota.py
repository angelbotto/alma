"""Subscription headroom per engine account, and switching an agent to a fallback when its account is nearly out.

alma does not measure quotas itself: `quota.command` in _comun/config.json prints JSON rows like
  [{"provider": "claude", "account": "ana@example.com", "active": true, "windows": [{"label": "7d", "used": 35, "resets": 1797177600}]}]
(any quota tool you have). Each alma account is matched to a row by e-mail: Claude reads it from the account's config
(`.claude.json`); anything else from `quota.accounts` ({"codex:normal": "ana@example.com"}), and an engine's
`normal` account falls back to the row marked `active`.

  "quota": {"command": ["my-quota-tool", "--json"], "warn": 80, "full": 95, "accounts": {…}}

Per agent, `quota_fallback` lists where to go when its account is full, in order:
  "quota_fallback": [{"engine": "claude", "account": "otra"}, {"engine": "codex"}]
A fallback is skipped when the agent's rules block that engine for this text (a claude-only topic never moves to
Codex) or when the person named the engine in the request."""
import json
import subprocess
import threading
import time
from pathlib import Path

from .config import Agente, comun_dir, global_conf, opciones

_CACHE = {"t": 0, "filas": None}
_LOCK = threading.Lock()
CACHE_S = 120


def conf() -> dict:
    return global_conf().get("cupo") or global_conf().get("quota") or {}


def filas(esperar: bool = True) -> list:
    """Rows, cached for CACHE_S. With esperar=False (a chat answer) never waits: stale rows now, refresh behind."""
    if not esperar:
        if _CACHE["filas"] is None or time.time() - _CACHE["t"] >= CACHE_S:
            if _LOCK.acquire(blocking=False):
                _LOCK.release()
                threading.Thread(target=filas, daemon=True).start()
        return _CACHE["filas"] or []
    with _LOCK:
        if _CACHE["filas"] is not None and time.time() - _CACHE["t"] < CACHE_S:
            return _CACHE["filas"]
        cmd = conf().get("comando") or conf().get("command")
        datos = []
        if cmd:
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                datos = json.loads(r.stdout)
            except (OSError, subprocess.SubprocessError, ValueError):
                datos = []
        _CACHE.update(t=time.time(), filas=datos if isinstance(datos, list) else [])
        return _CACHE["filas"]


def consultar():
    """Raw rows (kept for `alma quota` without the per-account view)."""
    return filas() or None


def correo(motor: str, cuenta: str) -> str:
    cuenta = cuenta or "normal"
    fijo = (conf().get("cuentas") or conf().get("accounts") or {}).get(f"{motor}:{cuenta}")
    if fijo:
        return fijo
    if motor == "claude":
        from engines.claude import CUENTAS

        f = Path("~/.claude.json").expanduser() if cuenta == "normal" else CUENTAS / cuenta / ".claude.json"
        try:
            return (json.loads(f.read_text()).get("oauthAccount") or {}).get("emailAddress") or ""
        except (OSError, ValueError):
            return ""
    return ""


def fila(motor: str, cuenta: str, esperar: bool = True):
    email = correo(motor, cuenta)
    for f in filas(esperar):
        if f.get("provider") != motor:
            continue
        if (email and f.get("account") == email) or (not email and (cuenta or "normal") == "normal" and f.get("active")):
            return f
    return None


def nivel(usado) -> str:
    if usado is None:
        return "unknown"
    c = conf()
    return "full" if usado >= c.get("full", 95) else "warn" if usado >= c.get("warn", 80) else "ok"


def uso(motor: str, cuenta: str, esperar: bool = True) -> dict:
    f = fila(motor, cuenta, esperar)
    ventanas = [{"label": w.get("label"), "used": w.get("used"), "resets": w.get("resets")} for w in (f or {}).get("windows") or []
                if w.get("used") is not None]
    usado = max((w["used"] for w in ventanas), default=None)
    return {"engine": motor, "account": cuenta or "normal", "email": (f or {}).get("account") or correo(motor, cuenta),
            "used": usado, "level": nivel(usado), "windows": ventanas, "status": (f or {}).get("status") or ("unknown" if not f else "")}


def resumen() -> list:
    from engines import MOTORES, motor

    from .config import listar

    quien = {}
    for ag in listar():
        for m in MOTORES:
            try:
                op = opciones(ag, motor=m)
            except SystemExit:
                continue
            if m == (ag.conf.get("motor") or "claude") or ag.conf.get(m) or (ag.conf.get("motores") or {}).get(m):
                quien.setdefault((m, op.cuenta or "normal"), []).append(ag.nombre)
    out = []
    for m in MOTORES:
        for c in motor(m).cuentas():
            out.append({**uso(m, c), "agents": quien.get((m, c), [])})
    return out


def desviar(ag: Agente, op, pedido: dict, esperar: bool = True):
    """(options, notice): the agent's fallback when its account is full; (op, None) when nothing changes."""
    actual = uso(op.motor, op.cuenta, esperar)
    if actual["level"] != "full":
        return op, None
    from . import rules

    texto = pedido.get("texto", "")
    for fb in ag.conf.get("quota_fallback") or []:
        m, c = fb.get("engine") or fb.get("motor") or op.motor, fb.get("account") or fb.get("cuenta") or ""
        if pedido.get("motor") and m != pedido["motor"]:
            continue
        if (m, c or "normal") == (op.motor, op.cuenta or "normal") or rules.evaluar(ag, m, texto=texto):
            continue
        destino = uso(m, c, esperar)
        if destino["level"] == "full":
            continue
        nuevo = opciones(ag, motor=m, cuenta=c or None, rapido=pedido.get("rapido", True))
        nuevo.efimera = op.efimera
        return nuevo, {"from": f"{op.motor}:{op.cuenta or 'normal'}", "to": f"{m}:{c or 'normal'}", "used": actual["used"],
                       "email": actual["email"]}
    return op, None


def revisar() -> list:
    """Messages for accounts that crossed into warn/full or came back (for a watch job); quiet otherwise."""
    f = comun_dir() / ".cupo-estado.json"
    try:
        antes = json.loads(f.read_text())
    except (OSError, ValueError):
        antes = {}
    msgs, ahora = [], {}
    orden = {"ok": 0, "warn": 1, "full": 2, "unknown": -1}
    from . import observability

    for u in resumen():
        k = f"{u['engine']}:{u['account']}"
        if u["used"] is not None:
            observability.fijar("alma_quota_used_percent", u["used"], engine=u["engine"], account=u["account"])
        ahora[k] = u["level"]
        previo = antes.get(k, "ok")
        if u["level"] == "unknown" or orden[u["level"]] == orden.get(previo, 0):
            if u["level"] == "unknown":
                ahora[k] = previo
            continue
        quien = f" (la usan: {', '.join(u['agents'])})" if u["agents"] else ""
        if orden[u["level"]] > orden.get(previo, 0):
            icono, que = ("🔴", "casi sin cupo") if u["level"] == "full" else ("🟠", "acercándose al límite")
            msgs.append(f"{icono} **Cupo {u['engine']} {u['email'] or u['account']}: {que}** — {u['used']}% usado{quien}.")
        else:
            msgs.append(f"🟢 **Cupo {u['engine']} {u['email'] or u['account']}: con margen otra vez** — {u['used']}% usado.")
    f.write_text(json.dumps(ahora))
    return msgs
