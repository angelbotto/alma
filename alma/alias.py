"""English is the CLI's language. The Spanish names it used before stay as hidden, deprecated aliases so callers that
still send them (the Herdr chat, hooks and settings generated earlier) keep working. Each use is counted in
_comun/alias.log; `alma aliases` says which ones are still in use and can't go yet.

Also here: the alma.json / config.json keys (files are written in English, either is read) and the v2 JSON
contract (English keys out when asked for with `--v2` or `"v": 2`)."""
import json
import os
from datetime import datetime

from .config import home

COMMANDS = {"nuevo": "new", "revisar": "review", "recordar": "remember", "olvidar": "forget", "memoria": "memory",
            "generar": "generate", "crear": "create", "estado": "status", "parar": "stop", "servir": "serve",
            "resumir": "summarize", "cuentas": "accounts", "instalar": "install", "modelos": "models",
            "comandos": "commands", "cupo": "quota"}
AGENT = {"historial": "history", "memoria": "memory", "puede": "can", "no-puede": "cannot", "pase": "pass", "motor": "engine", "modelo": "model", "cuenta": "account",
         "esfuerzo": "effort", "reglas": "rules", "nuevo": "new", "enviar": "send"}
SUB = {"accounts": {"agregar": "add", "quitar": "rm", "probar": "test", "migrar": "migrate", "renovar": "renew"},
       "hook": {"reglas": "rules", "memoria": "memory"}, "rules": {"quitar": "rm"}}
FLAGS = {"--motor": "--engine", "--modelo": "--model", "--cuenta": "--account", "--esfuerzo": "--effort",
         "--guardar": "--save", "--aqui": "--here", "--tema": "--topic", "--nuevo": "--new", "--a-fondo": "--deep",
         "--revisar": "--review", "--adjunto": "--attach", "--verboso": "--verbose", "--solo-leer": "--read-only",
         "--sin-enviar": "--no-send", "--enviar": "--send", "--servicios": "--services", "--desde": "--from",
         "--mientras": "--while", "--agente": "--agent", "--sesion": "--session", "--nombre": "--name",
         "--descripcion": "--description", "--tipo": "--type", "--cita": "--quote", "--contexto": "--context",
         "--titulo": "--title", "--minutos": "--minutes", "--caso": "--case", "--pedido": "--request",
         "--motor-autor": "--author-engine", "--rapido": "--fast", "--sin-sandbox": "--no-sandbox",
         "--idioma": "--language", "--refrescar": "--refresh"}
GLOBAL = {"history", "ls", "new", "test", "review", "remember", "forget", "memory", "go", "generate", "create", "status", "stop",
          "serve", "hook", "summarize", "accounts", "install", "models", "commands", "quota", "jobs", "aliases", "plugins", "backup",
          "help", "--help", "-h", "--skill"}


def _anotar(viejo: str, nuevo: str):
    if os.environ.get("ALMA_SIN_ALIAS_LOG"):
        return
    try:
        with open(home() / "_comun" / "alias.log", "a") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M} {viejo} -> {nuevo}\n")
    except OSError:
        pass


def normalizar(argv: list) -> list:
    """Spanish command names and flags → English. Free text (a message, a value) is never touched."""
    argv = list(argv)
    pos = [i for i, x in enumerate(argv) if x not in ("--json", "--v2")]  # global flags may come first

    def en(n):
        return argv[pos[n]] if n < len(pos) else None

    def cambiar(n, tabla):
        if en(n) in tabla:
            _anotar(en(n), tabla[en(n)])
            argv[pos[n]] = tabla[en(n)]

    cambiar(0, COMMANDS)
    if en(0) and en(0) not in GLOBAL and not en(0).startswith("-"):
        cambiar(1, AGENT)
        if en(1) == "rules":
            cambiar(2, SUB["rules"])
    elif en(0) in SUB:
        cambiar(1, SUB[en(0)])
    for i, x in enumerate(argv):
        if not x.startswith("--"):
            continue
        flag, igual, valor = x.partition("=")
        if flag in FLAGS:
            _anotar(flag, FLAGS[flag])
            argv[i] = FLAGS[flag] + igual + valor
    return argv


def usados() -> dict:
    """Alias → (uses, last use), from _comun/alias.log."""
    out = {}
    try:
        lineas = (home() / "_comun" / "alias.log").read_text().splitlines()
    except OSError:
        return out
    for l in lineas:
        partes = l.split(" ")
        if len(partes) >= 5:
            n, _ = out.get(partes[2], (0, ""))
            out[partes[2]] = (n + 1, f"{partes[0]} {partes[1]}")
    return out


# ── config keys ──

KEYS = {"motor": "engine", "modelo": "model", "esfuerzo": "effort", "cuenta": "account", "rapido": "fast",
        "motores": "engines", "reglas": "rules", "cuentas": "accounts", "revisar": "review", "nombre": "name",
        "usuario": "user", "idioma": "language", "patrones": "patterns", "comun": "common", "canal": "channel",
        "cupo": "quota", "espacio": "space", "servicios": "services", "solo_leer": "read_only", "enviar": "send",
        "texto": "text", "herramientas": "tools", "titulo": "title", "carpeta": "folder"}
MODES = {"solo-claude": "claude-only", "requiere-go": "needs-go", "prohibido": "forbidden"}
_KEYS_ES = {v: k for k, v in KEYS.items()}
_MODES_ES = {v: k for k, v in MODES.items()}
# Under these keys the keys are names (rules, accounts, patterns), not config words: their values still translate.
_NOMBRES = {"reglas", "rules", "cuentas", "accounts", "patrones", "patterns", "engines", "motores"}


def _claves(d, tabla, modos, nombres=False):
    if isinstance(d, list):
        return [_claves(x, tabla, modos) for x in d]
    if not isinstance(d, dict):
        return d
    out = {}
    for k, v in d.items():
        nk = k if nombres else tabla.get(k, k)
        if nk in ("reglas", "rules") and isinstance(v, dict):
            v = {r: modos.get(m, m) if isinstance(m, str) else m for r, m in v.items()}
        out[nk] = _claves(v, tabla, modos, nombres=nk in _NOMBRES)
    return out


def a_interno(conf: dict) -> dict:
    """A config as read from disk (English or Spanish keys) → the names the code uses."""
    return _claves(conf, _KEYS_ES, _MODES_ES)


def a_disco(conf: dict) -> dict:
    """The code's names → English, for writing."""
    return _claves(conf, KEYS, MODES)


def clave_interna(clave: str) -> str:
    """A dotted config key as typed (`engines.claude.model`, `rules.acme`) → the code's names."""
    if not clave:
        return clave
    out, nombre = [], False
    for parte in clave.split("."):
        out.append(parte if nombre else _KEYS_ES.get(parte, parte))
        nombre = out[-1] in _NOMBRES
    return ".".join(out)


def clave_en(clave: str) -> str:
    out, nombre = [], False
    for parte in clave.split("."):
        out.append(parte if nombre else KEYS.get(parte, parte))
        nombre = parte in _NOMBRES
    return ".".join(out)


def modo_en(modo: str) -> str:
    return MODES.get(modo, modo)


def modo_interno(modo: str) -> str:
    return _MODES_ES.get(modo, modo)


# ── v2 JSON contract ──

V2 = {"texto": "text", "motor": "engine", "modelo": "model", "cuenta": "account", "esfuerzo": "effort", "rapido": "fast",
      "tema": "topic", "nuevo": "new", "efimera": "ephemeral", "seguir": "follow", "formato": "format",
      "adjuntos": "attachments", "accion": "action", "sesion": "session", "ms_primer": "ms_first", "desvio": "rerouted", "cupo": "quota",
      "bloqueado": "blocked", "acuse": "ack", "aprobado": "approved", "pendiente": "pending", "avisos": "notices",
      "agente": "agent", "agentes": "agents", "nombre": "name", "memoria": "memory", "servidor": "server",
      "cuentas": "accounts", "comandos": "commands", "modelos": "models", "motores": "engines", "carpeta": "folder",
      "pregunta": "question", "que_paso": "what_happened", "por_que": "why", "opciones": "options", "tipo": "kind",
      "etiqueta": "label", "efecto": "effect", "responder": "reply", "sesiones": "sessions", "inactiva_s": "idle_s",
      "uso": "usage", "desc": "description", "quien": "who", "defecto": "default", "nombre_corto": "short_name"}
_V1 = {v: k for k, v in V2.items()}


def _v(d, tabla):
    if isinstance(d, list):
        return [_v(x, tabla) for x in d]
    if not isinstance(d, dict):
        return d
    return {tabla.get(k, k): (v if k == "ui" else _v(v, tabla)) for k, v in d.items()}


def salida_v2(d):
    return _v(d, V2)


def entrada_v1(d):
    """A request in either contract → the v1 keys the server reads."""
    return _v(d, _V1)


def cargar_json(texto: str) -> dict:
    return entrada_v1(json.loads(texto))
