"""Agent memory: one markdown file per memory plus a one-line-per-memory index (memoria/MEMORY.md).

Every memory carries its source (quote, date, session, engine) so it can be traced and forgotten."""
import datetime
import json
import re
from pathlib import Path

from .config import Agente, escribir

INDICE = "MEMORY.md"


def carpeta(ag: Agente) -> Path:
    d = ag.dir / "memoria"
    d.mkdir(exist_ok=True)
    return d


def slug(texto: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", texto.lower().translate(str.maketrans("áéíóúüñ", "aeiouun"))).strip("-")
    return s[:60] or "recuerdo"


def leer_frontmatter(texto: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n?", texto, re.S)
    if not m:
        return {}
    datos = {}
    for linea in m.group(1).splitlines():
        if re.match(r"^\w[\w-]*:", linea):
            k, _, v = linea.partition(":")
            datos[k.strip()] = v.strip().strip('"')
    return datos


def listar(ag: Agente) -> list:
    out = []
    for f in sorted(carpeta(ag).glob("*.md")):
        if f.name == INDICE:
            continue
        fm = leer_frontmatter(f.read_text())
        out.append({"archivo": f.name, "name": fm.get("name") or f.stem, "description": fm.get("description", ""), "contexto": fm.get("contexto", "")})
    return out


def indice(ag: Agente) -> str:
    f = carpeta(ag) / INDICE
    return f.read_text() if f.exists() else ""


def _q(v: str) -> str:
    return json.dumps(v or "", ensure_ascii=False)


def _fuente(texto: str) -> dict:
    m = re.search(r"^fuente:\n((?:  .*\n?)+)", texto, re.M)
    out = {}
    for linea in (m.group(1).splitlines() if m else []):
        k, _, v = linea.strip().partition(":")
        v = v.strip()
        try:
            v = json.loads(v) if v.startswith('"') else v
        except ValueError:
            pass
        out[k] = v
    return out


def _titulos(ag: Agente) -> dict:
    out = {}
    for l in indice(ag).splitlines():
        m = re.match(r"- \[(.+?)\]\((.+?\.md)\)", l)
        if m:
            out[m.group(2)] = m.group(1)
    return out


def detalle(ag: Agente, nombre: str, cuerpo: bool = True) -> dict:
    f = carpeta(ag) / f"{slug(nombre)}.md"
    if not f.exists():
        raise SystemExit(f"alma: {ag.nombre} no recuerda «{nombre}» (mira `alma {ag.nombre} memory ls`)")
    texto = f.read_text()
    fm = leer_frontmatter(texto)
    fuente = _fuente(texto)
    from .rules import solo_claude

    d = {"name": fm.get("name") or f.stem, "title": _titulos(ag).get(f.name) or fm.get("description", "")[:60],
         "description": fm.get("description", ""), "type": fm.get("tipo", ""), "date": fm.get("fecha", ""),
         "context": fm.get("contexto", ""), "file": str(f),
         "source": {"quote": fuente.get("cita", ""), "session": fuente.get("sesion", ""), "engine": fuente.get("motor", "")},
         "edited": fm.get("editado", ""), "claude_only": bool(fm.get("contexto") and solo_claude(ag, fm.get("contexto", "")))}
    if cuerpo:
        d["body"] = re.sub(r"\A---\n.*?\n---\n?", "", texto, flags=re.S).strip()
    return d


def todos(ag: Agente) -> list:
    return [detalle(ag, x["name"], cuerpo=False) for x in listar(ag)]


def editar(ag: Agente, nombre: str, descripcion=None, cuerpo=None, titulo=None, tipo=None, contexto=None) -> Path:
    """The person corrects a memory. Its source stays; `editado` records when."""
    d = detalle(ag, nombre)
    f = guardar(ag, d["name"], descripcion if descripcion is not None else d["description"], cuerpo if cuerpo is not None else d["body"],
                tipo=tipo or d["type"] or "dato", cita=d["source"]["quote"], sesion=d["source"]["session"], motor=d["source"]["engine"],
                titulo=titulo or d["title"], contexto=d["context"] if contexto is None else contexto, fecha=d["date"] or None)
    texto = f.read_text()
    escribir(f, texto.replace("\nfuente:\n", f"\neditado: {datetime.date.today().isoformat()} (persona)\nfuente:\n", 1))
    return f


def guardar(ag: Agente, nombre: str, descripcion: str, cuerpo: str, tipo="dato", cita="", sesion="", motor="", titulo="", contexto="", fecha=None) -> Path:
    """Create or replace a memory and keep the index in step (one line per memory, no duplicates)."""
    s = slug(nombre)
    f = carpeta(ag) / f"{s}.md"
    hoy = fecha or datetime.date.today().isoformat()
    texto = (
        f"---\nname: {s}\ndescription: {descripcion.strip()}\ntipo: {tipo}\nfecha: {hoy}\n"
        + (f"contexto: {contexto}\n" if contexto else "")
        + 
        f"fuente:\n  cita: {_q(cita.strip())}\n  sesion: {_q(sesion)}\n  motor: {motor or 'desconocido'}\n---\n\n"
        f"{cuerpo.strip()}\n"
    )
    escribir(f, texto)
    linea = f"- [{titulo or descripcion.strip()[:60]}]({f.name}) — {descripcion.strip()}"
    idx = carpeta(ag) / INDICE
    lineas = idx.read_text().splitlines() if idx.exists() else ["# Memoria", ""]
    lineas = [l for l in lineas if f"]({f.name})" not in l]
    lineas.append(linea)
    escribir(idx, "\n".join(lineas).rstrip() + "\n")
    return f


def olvidar(ag: Agente, nombre: str) -> bool:
    f = carpeta(ag) / f"{slug(nombre)}.md"
    idx = carpeta(ag) / INDICE
    existia = f.exists()
    if existia:
        f.unlink()
    if idx.exists():
        escribir(idx, "\n".join(l for l in idx.read_text().splitlines() if f"]({f.name})" not in l).rstrip() + "\n")
    return existia
