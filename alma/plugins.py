"""Plugins are found by folder. Each kind has a folder in the repo (what ships) and one in
$ALMA_HOME/_comun/plugins/<kind>/ (yours, kept outside the repo). Yours win on a name clash. The core never names a
specific plugin: Herdr, Google, Claude and Codex are just the ones that ship.

  engines      engines/<name>.py                 a module with MOTOR, an instance of engines.base.Motor
  connectors   alma/connectors/<name>.py         a module with NOMBRE, agregar, quitar, probar, cuentas, plan, pase
                                                 (and optionally RULES: rule patterns its CLI needs; DEFECTO: services)
  channels     channels/<name>/channel           an executable speaking JSON on stdin/stdout (open, deliver)
  rules        rules/<name>.json                 {"description": "…", "tools": [regex…], "text": [regex…]}
  tools        tools/<name>/TOOL.md (+ bin/)     instructions for agents that enable it (alma.json "tools") and
                                                 programs put first in their PATH

`alma plugins` lists what is installed and from where."""
import importlib
import importlib.util
import json
import os
from pathlib import Path

from .config import REPO, comun_dir

KINDS = {
    "engines": REPO / "engines",
    "connectors": REPO / "alma" / "connectors",
    "channels": REPO / "channels",
    "rules": REPO / "rules",
    "tools": REPO / "tools",
}
_NO_PLUGIN = {"__init__", "base", "README"}


def carpetas(kind: str) -> list:
    """Built-in folder first, then the user's (later wins)."""
    return [KINDS[kind], comun_dir() / "plugins" / kind]


def _entrada(kind: str, p: Path):
    """(name, path) if p is a plugin of this kind, else None."""
    if kind in ("engines", "connectors"):
        return (p.stem, p) if p.suffix == ".py" and p.stem not in _NO_PLUGIN and not p.stem.startswith("_") else None
    if kind == "channels":
        f = p / "channel"
        return (p.name, f) if p.is_dir() and f.is_file() and os.access(f, os.X_OK) else None
    if kind == "rules":
        return (p.stem, p) if p.suffix == ".json" else None
    if kind == "tools":
        return (p.name, p) if p.is_dir() and (p / "TOOL.md").is_file() else None
    return None


def listar(kind: str) -> dict:
    """name -> path, the user's folder overriding the repo's."""
    out = {}
    for d in carpetas(kind):
        if d.is_dir():
            for p in sorted(d.iterdir()):
                e = _entrada(kind, p)
                if e:
                    out[e[0]] = e[1]
    return out


def ruta(kind: str, nombre: str) -> Path:
    todos = listar(kind)
    if nombre not in todos:
        raise SystemExit(f"alma: no hay {kind[:-1]} «{nombre}» (hay: {', '.join(todos) or 'ninguno'})")
    return todos[nombre]


def modulo(kind: str, nombre: str):
    """Import a Python plugin (engines, connectors): the repo's as a package module, the user's from its file."""
    p = ruta(kind, nombre)
    if p.parent == KINDS[kind]:
        paquete = "engines" if kind == "engines" else "alma.connectors"
        return importlib.import_module(f"{paquete}.{nombre}")
    nombre_mod = f"alma_plugin_{kind}_{nombre}"
    spec = importlib.util.spec_from_file_location(nombre_mod, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def regla(nombre: str) -> dict:
    """A rules/<name>.json plugin as {"herramientas": […], "texto": […]} (the matcher's own keys)."""
    try:
        d = json.loads(ruta("rules", nombre).read_text())
    except (SystemExit, ValueError, OSError):
        return {}
    return {"herramientas": list(d.get("tools") or []), "texto": list(d.get("text") or [])}


def resumen() -> dict:
    out = {}
    for kind in KINDS:
        out[kind] = [{"name": n, "path": str(p), "builtin": str(p).startswith(str(KINDS[kind]))} for n, p in listar(kind).items()]
    return out
