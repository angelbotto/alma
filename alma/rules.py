"""Rules that are enforced, not requested: alma.json `reglas` checked from PreToolUse / UserPromptSubmit hooks.

Modes:
  solo-claude   the topic may only be handled with the Claude engine (blocked elsewhere, prompt included)
  requiere-go   blocked until the user grants a GO: `alma go <agent> <rule>` (one action), or answers «sí» to the
                agent's PENDIENTE (the whole action that was asked, for 15 minutes)
  prohibido     always blocked

Each rule key maps to matchers: `herramientas` (regex on the tool name) and `texto` (regex on the tool input
or prompt). Defaults live here; `_comun/config.json` and the agent's alma.json can add their own under
`patrones`. A key with no matcher matches its own name in the text."""
import json
import os
import re
import shlex
import subprocess
import sys
import time

from .config import BIN, Agente, global_conf

def catalogo() -> dict:
    """Rule matchers: rules/<name>.json plugins plus what each connector declares for its own CLI (RULES)."""
    from . import plugins
    from .connectors import todos

    out = {}
    for nombre in plugins.listar("rules"):
        for k, v in plugins.regla(nombre).items():
            out.setdefault(nombre, {}).setdefault(k, []).extend(v)
    for c in todos():
        for nombre, m in (getattr(c, "RULES", None) or {}).items():
            for k, v in m.items():
                out.setdefault(nombre, {}).setdefault(k, []).extend(v)
    return out


# The agent never grants itself a GO.
AUTO_GO = re.compile(r"(?i)\balma\S*\s+go\b")

# Agents read their settings but never change them (nor create agents): that is the person's call.
AUTOCONFIG = re.compile(
    r"(?i)\balma\S*\s+[a-z][\w-]*\s+(config\s+(set|unset)\b|(reglas|rules)\s+(set|quitar|rm)\b"
    r"|(motor|modelo|cuenta|esfuerzo|engine|model|account|effort)\s+[^-\s])"
    r"|\balma\S*\s+(nuevo|new|create|crear)\s+[a-z]|\balma\S*\s+jobs\s+(add|enable|disable|pause|resume|rm|run|install|uninstall)\b")

# A yes reaches Alma only through the person's own channel (their chat or their TUI prompt). An agent that wrote to a
# server itself could answer its own PENDIENTE.
CANAL = re.compile(r"(?i)\balma\S*\s+[\w-]+\s+(enviar|send)\b|alma\.sock\b")

# What only the person changes. When the agent needs it, it puts the exact command in its PENDIENTE and Alma runs it
# after the person's yes.
DE_PERSONA = re.compile(r"^alma\s+(?:(?P<ag>[a-z][\w-]*)\s+(?:puede|no-puede|can|cannot|config\s+(?:set|unset)"
                        r"|(?:reglas|rules)\s+(?:set|quitar|rm)|modelo|motor|cuenta|esfuerzo|model|engine|account|effort)"
                        r"|jobs\s+(?:add|enable|disable|pause|resume|rm|run)\s+(?P<ag_job>[a-z][\w-]*))(?:\s|$)")

# Sandboxed engines get network for their passes; ssh/scp to any host (this one included) would step out of the sandbox.
SALIDA = re.compile(r"(?i)(^|[\s;&|(\"'`])(ssh|scp|sftp|mosh|autossh)\s")

# Always on: the account vault, its key, raw tokens, the real gog binary and account management are off limits
# to agents. Passes reach them only through bin/pase/gog.
BOVEDA = re.compile(
    r"(?i)(_cuentas|alma-boveda|find-generic-password|dump-keychain|gogcli|GOG_HOME|GOG_KEYRING|GOG_ACCESS_TOKEN|ALMA_PASES|ALMA_BOVEDA"
    r"|--access-token|oauth2\.googleapis\.com/token|tokens\s+export|/bin/gog\b"
    r"|\balma\S*\s+(cuentas|accounts)\b|\balma\S*\s+\S+\s+((no-)?puede|can|cannot)\b|\balma\S*\s+(instalar|install)\b)")


def patrones(ag: Agente, clave: str) -> dict:
    base = {k: list(v) for k, v in catalogo().get(clave, {}).items()}
    for fuente in (global_conf().get("patrones") or {}, ag.conf.get("patrones") or {}):
        for k, v in (fuente.get(clave) or {}).items():
            base.setdefault(k, []).extend(v)
    if not base.get("herramientas") and not base.get("texto"):
        base = {"herramientas": [], "texto": [r"(?i)" + re.escape(clave)]}
    return base


def coincide(ag: Agente, clave: str, herramienta: str, texto: str) -> bool:
    p = patrones(ag, clave)
    return any(re.search(r, herramienta or "") for r in p.get("herramientas", [])) or any(re.search(r, texto or "") for r in p.get("texto", []))


def go_archivo(ag: Agente, clave: str):
    d = ag.estado / "go"
    d.mkdir(exist_ok=True)
    return d / clave


def dar_go(ag: Agente, clave: str, minutos: int = 15, varias: bool = False):
    """A GO from `alma go` covers one action; one from a «sí» covers the whole thing that was asked (several calls)."""
    go_archivo(ag, clave).write_text(f"{time.time() + minutos * 60}{' varias' if varias else ''}")


def usar_go(ag: Agente, clave: str) -> bool:
    f = go_archivo(ag, clave)
    try:
        hasta, *resto = f.read_text().split()
        vigente = float(hasta) > time.time()
        if not vigente or "varias" not in resto:
            f.unlink()
        return vigente
    except (OSError, ValueError):
        return False


# «Sí», «Sí · Registrar», «dale», «hazlo»… An unaccented «si» only counts on its own («si quieres…» is not a yes).
SI = re.compile(r"(?i)^\s*(?:sí|si(?=\s*(?:[.,!·:;—-]|$))|dale|hazlo|h[áa]gale|adelante|procede|confirmo|de una|aprobado|go\b|ok\b|okay\b|vale\b)")
NO = re.compile(r"(?i)^\s*(?:no\b|espera)|\bespera\b|\bcancela|\bno\s+(?:lo|la|los|las|le|les|hagas|env[ií]es|registres|borres|publiques|despliegues)\b|\ba[úu]n no\b|\btodav[íi]a no\b")
VENTANA = 30 * 60


def _pendientes_archivo(ag: Agente):
    return go_archivo(ag, ".pendientes.json")


def anotar_bloqueo(ag: Agente, clave: str):
    f = _pendientes_archivo(ag)
    try:
        d = json.loads(f.read_text())
    except (OSError, ValueError):
        d = {}
    d[clave] = time.time()
    f.write_text(json.dumps(d))


def es_si(texto: str) -> bool:
    return bool(SI.search(texto or "")) and not NO.search(texto or "")


def si_es_si(ag: Agente, texto: str, anterior: str) -> list:
    """A yes to a pending request IS the GO: grant the rules it covers and return them.
    It only counts right after the agent asked (a PENDIENTE in its last answer or a recent block). It covers the rules
    that blocked lately and those the request names; if neither says which, every rule that needs a GO."""
    if not es_si(texto):
        return []
    f = _pendientes_archivo(ag)
    try:
        bloqueos = {k for k, t in json.loads(f.read_text()).items() if time.time() - t < VENTANA}
    except (OSError, ValueError):
        bloqueos = set()
    pidio = "PENDIENTE" in (anterior or "")
    if not pidio and not bloqueos:
        return []
    con_go = [k for k, m in (ag.conf.get("reglas") or {}).items() if m == "requiere-go"]
    claves = {k for k in con_go if k in bloqueos or (anterior and (k in anterior or coincide(ag, k, "", anterior)))}
    if not claves and pidio:
        claves = set(con_go)
    for k in claves:
        dar_go(ag, k, varias=True)
    f.unlink(missing_ok=True)
    return sorted(claves)


def evaluar(ag: Agente, motor: str, herramienta: str = "", texto: str = "", consumir: bool = True):
    """Return None to allow, or the reason it is blocked."""
    usuario = global_conf().get("usuario") or "the user"
    if herramienta and AUTO_GO.search(texto or ""):
        return f"El GO lo da {usuario}, no el agente."
    if herramienta and CANAL.search(texto or ""):
        return f"Las respuestas de {usuario} llegan por su canal; no le escribes a ningún agente con `alma … send`."
    if herramienta and AUTOCONFIG.search(texto or ""):
        return (f"Tu configuración (motor, modelo, reglas, config) y los agentes nuevos los decide {usuario}: pon el comando exacto entre "
                "comillas invertidas en la opción Sí de tu `PENDIENTE:` y Alma lo corre cuando diga sí.")
    if herramienta and motor != "claude" and SALIDA.search(texto or ""):
        return "Desde el sandbox no se sale por ssh: usa las herramientas directo en esta máquina."
    if herramienta and BOVEDA.search(texto or ""):
        return (f"Las cuentas y sus credenciales las maneja {usuario}; usa `gog` normal y alma pone tu pase. Si te falta una cuenta, "
                f"pon `alma {ag.nombre} can google:<correo> <servicios>` en la opción Sí de tu `PENDIENTE:` y Alma lo corre cuando diga sí.")
    severidad = {"prohibido": 0, "solo-claude": 1, "requiere-go": 2}
    for clave, modo in sorted((ag.conf.get("reglas") or {}).items(), key=lambda r: severidad.get(r[1], 3)):
        if not coincide(ag, clave, herramienta, texto):
            continue
        if modo == "solo-claude" and motor != "claude":
            return f"Regla «{clave}: solo-claude»: esto no se trabaja con {motor}. Ábrelo con `alma {ag.nombre} --claude`"
        if modo == "prohibido":
            return f"Regla «{clave}: prohibido»."
        if modo == "requiere-go" and herramienta and not (consumir and usar_go(ag, clave)):
            if consumir:
                anotar_bloqueo(ag, clave)
            return (f"Regla «{clave}: requiere-go»: muestra el cambio exacto y pide el GO con un bloque `PENDIENTE:`. "
                    f"El sí de {usuario} a ese PENDIENTE es el GO y Alma lo aplica sola: no le pidas `alma go` ni que lo haga él.")
    return None


def solo_claude(ag: Agente, texto: str):
    """The solo-claude rule this text touches, if any."""
    for clave, modo in (ag.conf.get("reglas") or {}).items():
        if modo == "solo-claude" and coincide(ag, clave, "", texto):
            return clave
    return None


def comandos_de_persona(ag: Agente, respuesta: str, anterior: str) -> list:
    """The person-only `alma` commands of the option the person chose in the agent's last PENDIENTE (at most 3)."""
    i = (anterior or "").rfind("PENDIENTE")
    if i < 0 or not es_si(respuesta):
        return []
    lineas = anterior[i:].splitlines()
    etiqueta = respuesta.split("·", 1)[1].strip().lower() if "·" in respuesta else ""
    opcion = re.compile(r"(?i)^\s*(?:[-*]\s*)?(?:\*\*)?(espera|no|ver)\b")
    elegidas = ([l for l in lineas if etiqueta and etiqueta in l.lower()]
                or [l for l in lineas if re.match(r"(?i)^\s*(?:[-*]\s*)?(?:\*\*)?s[ií]\b", l)]
                or [l for l in lineas if not opcion.match(l)])
    cmds = []
    for l in elegidas:
        for c in re.findall(r"`(alma\s[^`\n]+)`", l):
            c = c.strip()
            m = DE_PERSONA.match(c)
            if m and ag.nombre in (m.group("ag"), m.group("ag_job")) and c not in cmds:
                cmds.append(c)
    return cmds[:3]


def ejecutar_de_persona(ag: Agente, cmds: list) -> str:
    """Run the commands the person approved and return a note for the agent with what happened."""
    if not cmds:
        return ""
    notas = []
    for c in cmds:
        try:
            r = subprocess.run([sys.executable, str(BIN), *shlex.split(c)[1:]], capture_output=True, text=True, timeout=120)
            salida = (r.stdout + r.stderr).strip()[-600:]
            notas.append(f"- `{c}` → {'listo' if r.returncode == 0 else f'falló ({r.returncode})'}{': ' + salida if salida else ''}")
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            notas.append(f"- `{c}` → falló: {e}")
    with open(ag.estado / "go" / "ejecutados.log", "a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + json.dumps(notas, ensure_ascii=False) + "\n")
    usuario = global_conf().get("usuario") or "the user"
    return (f"[Alma, con el sí de {usuario}, ya corrió esto. Empieza tu respuesta diciéndole qué comando se corrió y qué "
            f"devolvió, y sigue con lo que necesitabas. No se lo vuelvas a pedir; si no logró lo que querías, dile por qué y "
            f"propón el comando correcto]\n") + "\n".join(notas)


def ante_respuesta(ag: Agente, respuesta: str, anterior: str):
    """Everything a person's yes unlocks: GOs for the pending rules and the person-only commands.
    Returns the note for the agent (empty if nothing ran) and the rules granted."""
    claves = si_es_si(ag, respuesta, anterior)
    return ejecutar_de_persona(ag, comandos_de_persona(ag, respuesta, anterior)), claves


def cerrar_go(ag: Agente, claves):
    """The turn the yes was for is over: what it allowed ends with it."""
    for k in claves:
        go_archivo(ag, k).unlink(missing_ok=True)


def ultima_respuesta(motor: str, transcript: str) -> str:
    from engines import motor as cargar_motor

    try:
        turnos = cargar_motor(motor).leer_transcript(transcript)
    except Exception:
        return ""
    return next((t for r, t in reversed(turnos) if r == "assistant"), "")


def desde_hook(ag: Agente, motor: str, datos: dict):
    if "prompt" in datos and datos.get("transcript_path") and not os.environ.get("ALMA_SESION", "").startswith("enviar:"):
        # The TUI prompt is typed by the person; requests through Alma's server are handled in servidor.atender.
        nota, _ = ante_respuesta(ag, datos["prompt"], ultima_respuesta(motor, datos["transcript_path"]))
        if nota:
            print(nota)
        if motor == "claude":
            return None
    herramienta = datos.get("tool_name") or ""
    entrada = datos.get("tool_input")
    texto = datos.get("prompt") or (json.dumps(entrada, ensure_ascii=False) if entrada is not None else "")
    return evaluar(ag, motor, herramienta, texto)
