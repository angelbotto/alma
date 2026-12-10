"""Builds CLAUDE.md and AGENTS.md for an agent. Idempotent: same sources, same bytes.

Order is fixed so the prompt prefix stays cacheable: SOUL, shared files, rules, memory rules, memory index,
skills. Anything that changes per session (engine, session id) goes after, through the engine's own flag."""
import os
from pathlib import Path

from . import accounts, memory, plugins
from .config import Agente, comun_dir, escribir, global_conf
from .templates import textos

def archivos_comunes() -> list:
    conf = global_conf()
    d = comun_dir()
    if not d.is_dir():
        return []
    if conf.get("comun"):
        return [d / n for n in conf["comun"] if (d / n).exists()]
    return [f for f in sorted(d.glob("*.md")) if f.name not in ("NOTAS.md", "README.md")]


def restringidos(ag: Agente, motor: str) -> set:
    """Topics under a `solo-claude` rule: memories and skills tagged `contexto: <topic>` stay out of other engines."""
    if motor == "claude":
        return set()
    return {k.lower() for k, modo in (ag.conf.get("reglas") or {}).items() if modo == "solo-claude"}


def skills(ag: Agente, motor: str = "claude") -> list:
    fuera, out = restringidos(ag, motor), []
    for f in sorted((ag.dir / "skills").glob("*/SKILL.md")):
        fm = memory.leer_frontmatter(f.read_text())
        if fm.get("contexto", "").lower() in fuera:
            continue
        out.append((fm.get("name") or f.parent.name, fm.get("description", ""), f.relative_to(ag.dir)))
    return out


def indice_para(ag: Agente, motor: str) -> str:
    fuera = restringidos(ag, motor)
    ocultos = {m["archivo"] for m in memory.listar(ag) if m.get("contexto", "").lower() in fuera}
    lineas = [l for l in memory.indice(ag).strip().splitlines() if not l.startswith("# ")]
    return "\n".join(l for l in lineas if not any(f"]({o})" in l for o in ocultos)).strip()


def contexto(ag: Agente) -> dict:
    conf = global_conf()
    return {"agente": ag.nombre, "usuario": conf.get("usuario") or "the user", "comun": "_comun"}


def texto(ag: Agente, motor: str = "claude") -> str:
    conf = global_conf()
    t = textos(ag.conf.get("idioma") or conf.get("idioma") or "es")
    ctx = contexto(ag)
    partes = [t["cabecera"].format(**ctx), ""]
    soul = ag.dir / "SOUL.md"
    partes.append(soul.read_text().strip() if soul.exists() else f"# {ag.titulo}")

    comunes = archivos_comunes()
    if comunes:
        partes += ["", "---", f"# {t['comun']}"]
        for f in comunes:
            partes += ["", f.read_text().strip()]

    for nombre in ag.conf.get("herramientas") or []:
        try:
            partes += ["", "---", "", (plugins.ruta("tools", nombre) / "TOOL.md").read_text().strip()]
        except SystemExit:
            partes += ["", f"(La herramienta «{nombre}» no está instalada.)"]

    reglas = ag.conf.get("reglas") or {}
    if reglas:
        partes += ["", "---", f"# {t['reglas']}", "", t["reglas_intro"], ""]
        for clave, modo in reglas.items():
            plantilla = t["regla"].get(modo)
            if plantilla:
                partes.append("- " + plantilla.format(clave=clave, **ctx))

    if ag.conf.get("cuentas"):
        partes += ["", f"## {t['cuentas']}", "", t["cuentas_intro"].format(**ctx), ""]
        visibles = accounts.permisos(ag, motor)
        for clave, perm in visibles.items():
            modo = "leer" if perm.get("solo_leer") else ("enviar" if perm.get("enviar") else "escribir")
            partes.append(f"- `{clave.split(':', 1)[1]}` ({clave.split(':', 1)[0]}): {', '.join(perm.get('servicios') or [])} · {t['cuentas_fila'][modo]}")
        if not visibles:
            partes.append(t["cuentas_ninguna"])

    if ag.conf.get("revisar", "importante") != "nunca":
        partes += ["", f"## {t['revisar']}", "", t["revisar_txt"].format(**ctx)]

    partes += ["", "---", f"# {t['memoria']}", "", t["memoria_reglas"].format(**ctx), "", f"## {t['indice']}", ""]
    partes.append(indice_para(ag, motor) or "—")

    sk = skills(ag, motor)
    if sk:
        partes += ["", f"## {t['skills']}", "", t["skills_intro"], ""]
        partes += [f"- **{n}** — {d} (`{p}`)" for n, d, p in sk]
    return "\n".join(partes).rstrip() + "\n"


def enlazar_skills(ag: Agente):
    """Claude reads .claude/skills (all of them). Other engines get a folder with one link per skill they may see."""
    origen = ag.dir / "skills"
    if not origen.is_dir():
        return
    claude = ag.dir / ".claude" / "skills"
    claude.parent.mkdir(exist_ok=True)
    if not os.path.lexists(claude):
        os.symlink(Path("..") / "skills", claude)
    for rel, motor in ((".agents/skills", "codex"), (".codex/skills", "codex")):
        d = ag.dir / rel
        if d.is_symlink():
            d.unlink()
        d.mkdir(parents=True, exist_ok=True)
        visibles = {Path(p).parent.name for _, _, p in skills(ag, motor)}
        for link in d.iterdir():
            if link.is_symlink() and link.name not in visibles:
                link.unlink()
        for nombre in visibles:
            if not os.path.lexists(d / nombre):
                os.symlink(Path("../../skills") / nombre, d / nombre)


def generar(ag: Agente) -> list:
    from engines import MOTORES, motor as cargar_motor

    archivos = {}
    for nombre in MOTORES:
        archivos.setdefault(cargar_motor(nombre).archivo, nombre)
    cambiados = [a for a, m in archivos.items() if escribir(ag.dir / a, texto(ag, m))]
    enlazar_skills(ag)
    if aislar_hermes(ag):
        cambiados.append(".hermes.md")
    return cambiados


HERMES_MD = """# Carpeta compartida con Alma

Esta carpeta también la usa Alma. Sus AGENTS.md y CLAUDE.md son para los motores de Alma, no para ti:
tu identidad, tus reglas y tu memoria vienen de tu perfil de Hermes. No uses el comando `alma`.
"""


def aislar_hermes(ag: Agente) -> bool:
    """Hermes loads the AGENTS.md it finds in its cwd unless a .hermes.md exists there first. When this folder is also
    a Hermes profile's workspace, a neutral .hermes.md keeps Alma's prompt and memory commands out of Hermes."""
    hermes = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")
    archivo = ag.dir / ".hermes.md"
    if not (hermes / "profiles" / ag.nombre).is_dir() or archivo.exists():
        return False
    archivo.write_text(HERMES_MD)
    return True


def variable(ag: Agente, motor: str, modelo: str, sesion: str) -> str:
    t = textos(ag.conf.get("idioma") or global_conf().get("idioma") or "es")
    return t["variable"].format(motor=motor, modelo=f" ({modelo})" if modelo else "", agente=ag.nombre, sesion=sesion or "-")
