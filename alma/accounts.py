"""Per-agent account permissions and the short-lived passes that carry them.

alma.json:
  "cuentas": {
    "google:ana@example.com": {"servicios": ["calendar", "gmail"], "solo_leer": true, "enviar": false}
  }

Before an engine starts (and again before a pass expires), alma mints one pass per permitted account into
_cuentas/pases/<agent>-<engine>/ — outside the agent's folder, so a sandboxed engine can read it but not rewrite
it. The agent's `gog` is a wrapper (bin/pase/gog) that picks the pass by --account and adds alma's limits.
An agent with no permission gets no pass. A solo-claude rule (e.g. acme) keeps matching accounts away from
other engines even when the agent has permission."""
import json
import os
import tempfile
import time
from pathlib import Path

from . import vault
from .config import Agente

MARGEN = 10 * 60  # renew a pass this long before it expires


def clave_de(conector: str, ident: str) -> str:
    return f"{conector}:{ident}"


def separar(clave: str) -> tuple:
    if ":" not in clave:
        raise SystemExit(f"alma: la cuenta va como conector:id (por ejemplo google:ana@example.com), no «{clave}»")
    c, i = clave.split(":", 1)
    return c, i


def excluida(ag: Agente, motor: str, clave: str, permiso: dict):
    """The solo-claude rule that keeps this account off `motor`, if any."""
    if motor == "claude":
        return None
    marcas = (clave + " " + " ".join(permiso.get("etiquetas") or [])).lower()
    for regla, modo in (ag.conf.get("reglas") or {}).items():
        if modo == "solo-claude" and regla.lower() in marcas:
            return regla
    return None


def permisos(ag: Agente, motor: str) -> dict:
    out = {}
    for clave, permiso in (ag.conf.get("cuentas") or {}).items():
        if isinstance(permiso, dict) and not excluida(ag, motor, clave, permiso):
            out[clave] = permiso
    return out


def carpeta(ag: Agente, motor: str) -> Path:
    return vault.dir() / "pases" / f"{ag.nombre}-{motor}"


def archivo(ag: Agente, motor: str, clave: str) -> Path:
    c, i = separar(clave)
    return carpeta(ag, motor) / f"{c}-{i}.json"


def _escribir_privado(path: Path, datos: dict):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".pase-")
    with os.fdopen(fd, "w") as f:
        json.dump(datos, f)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _firma(permiso: dict, fuera=()) -> str:
    return json.dumps({**permiso, "_fuera": list(fuera)}, sort_keys=True)


def registrar(ag: Agente, texto: str):
    try:
        with open(ag.estado / "cuentas.log", "a") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + texto + "\n")
    except OSError:
        pass


def preparar(ag: Agente, motor: str, forzar: bool = False) -> dict:
    """Make sure every permitted account has a fresh pass and no other pass remains. Returns {clave: estado}."""
    from .connectors import conector

    d = carpeta(ag, motor)
    if not (ag.conf.get("cuentas") or d.exists()):
        return {}
    vault.asegurar()
    vault.privado(d)
    quiero = permisos(ag, motor)
    fuera = sorted(r for r, m in (ag.conf.get("reglas") or {}).items() if m == "solo-claude") if motor != "claude" else []
    validos = {archivo(ag, motor, k).name for k in quiero}
    for f in d.glob("*.json"):
        if f.name not in validos:
            f.unlink()
    estados = {}
    for clave, permiso in quiero.items():
        f = archivo(ag, motor, clave)
        try:
            actual = json.loads(f.read_text())
        except (OSError, ValueError):
            actual = {}
        if not forzar and actual.get("firma") == _firma(permiso, fuera) and actual.get("expira", 0) - time.time() > MARGEN:
            estados[clave] = "vigente"
            continue
        c, ident = separar(clave)
        try:
            p = conector(c).pase(ident, permiso, fuera)
        except SystemExit as e:
            estados[clave] = f"error: {e}"
        except Exception as e:  # noqa: BLE001 — a broken account must not stop the agent from starting
            estados[clave] = f"error: {e}"
        else:
            p["firma"] = _firma(permiso, fuera)
            _escribir_privado(f, p)
            estados[clave] = "nuevo"
            continue
        if f.exists() and actual.get("expira", 0) <= time.time():
            f.unlink()
        registrar(ag, f"{motor} {clave} {estados[clave]}")
    return estados


def resumen(ag: Agente, motor: str) -> list:
    """What the agent can use on this engine, without secrets (for `alma <agent> pass` and the instructions)."""
    filas = []
    for clave, permiso in (ag.conf.get("cuentas") or {}).items():
        regla = excluida(ag, motor, clave, permiso)
        try:
            p = json.loads(archivo(ag, motor, clave).read_text())
        except (OSError, ValueError):
            p = {}
        filas.append({
            "cuenta": clave, "servicios": permiso.get("servicios") or [], "solo_leer": bool(permiso.get("solo_leer")),
            "enviar": bool(permiso.get("enviar")) and not permiso.get("solo_leer"),
            "excluida": regla, "pase": "sí" if p else "no",
            "vence_en_min": max(0, int((p.get("expira", 0) - time.time()) / 60)) if p else 0,
            "scopes": p.get("scopes") or [], "solo_leer_lo_aplica": ("Google" if p.get("por_google") else "gog") if p.get("solo_leer") else "",
            "avisos": p.get("avisos") or [],
        })
    return filas


def vigilar(ag: Agente, motor: str, pid: int, cada: int = 60):
    """Keep passes fresh while a full-screen session (process `pid`) lives."""
    while True:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        preparar(ag, motor)
        time.sleep(cada)


def dar(ag: Agente, clave: str, servicios: list, solo_leer: bool, enviar: bool):
    c, _ = separar(clave)
    from .connectors import conector

    validar = getattr(conector(c), "servicios_validos", None)
    if validar:
        servicios = validar(servicios)
    p = {"servicios": servicios, "solo_leer": solo_leer, "enviar": enviar and not solo_leer}
    ag.conf.setdefault("cuentas", {})[clave] = p
    ag.guardar_conf()
    return p


def quitar_permiso(ag: Agente, clave: str) -> bool:
    c = ag.conf.get("cuentas") or {}
    if clave not in c:
        return False
    del c[clave]
    ag.guardar_conf()
    for motor_dir in (vault.dir() / "pases").glob(f"{ag.nombre}-*"):
        f = motor_dir / f"{clave.replace(':', '-', 1)}.json"
        if f.exists():
            f.unlink()
    return True
