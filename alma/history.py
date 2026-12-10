"""Search an agent's past conversations: its Claude and Codex sessions, plus history kept elsewhere that the
person points to in _comun/config.json (read only), e.g. what the agent said before it moved to alma:

  "history": {"sources": [{"kind": "hermes", "path": "~/.hermes/profiles/{agent}/state.db"}]}

Words match without case or accents, all of them in the same message. When the one searching is not Claude, a
session that touches a claude-only topic is left out whole: its text must not reach another engine."""
import json
import os
import re
import sqlite3
import time
import unicodedata
from datetime import datetime
from pathlib import Path

from .config import Agente, global_conf

CACHE = Path("~/.cache/alma").expanduser() / "codex-cwd.json"
ANCHO = 160
EN_CURSO_S = 120


def normal(t: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")


def _fecha(ts) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="minutes") if ts else ""


def _claude(ag: Agente):
    from engines.claude import CUENTAS, MOTOR

    slug = re.sub(r"[^a-zA-Z0-9]", "-", str(ag.dir))
    bases = [Path.home() / ".claude"] + (sorted(d for d in CUENTAS.iterdir() if d.is_dir()) if CUENTAS.is_dir() else [])
    for base in bases:
        for f in (base / "projects" / slug).glob("*.jsonl"):
            yield {"engine": "claude", "session": f.stem, "date": _fecha(f.stat().st_mtime), "mtime": f.stat().st_mtime, "title": "",
                   "messages": lambda f=f: MOTOR.leer_transcript(str(f))}


def _codex(ag: Agente):
    from engines.codex import CODEX, CUENTAS, MOTOR

    try:
        cache = json.loads(CACHE.read_text())
    except (OSError, ValueError):
        cache = {}
    vistos, nuevo = set(), {}
    carpetas = [Path(CODEX) / "sessions"] + ([d / "sessions" for d in CUENTAS.iterdir() if d.is_dir()] if CUENTAS.is_dir() else [])
    for carpeta in carpetas:
        for f in carpeta.glob("*/*/*/rollout-*.jsonl"):
            real = os.path.realpath(f)
            if real in vistos:
                continue
            vistos.add(real)
            mtime = f.stat().st_mtime
            meta = cache.get(real)
            if not meta or meta[0] != mtime:
                try:
                    with open(f) as h:
                        p = json.loads(h.readline()).get("payload") or {}
                except (OSError, ValueError):
                    p = {}
                meta = [mtime, p.get("cwd") or "", p.get("id") or f.stem]
            nuevo[real] = meta
            if meta[1] == str(ag.dir):
                yield {"engine": "codex", "session": meta[2], "date": _fecha(mtime), "mtime": mtime, "title": "",
                       "messages": lambda f=f: MOTOR.leer_transcript(str(f))}
    if nuevo != cache:
        try:  # only a cache: a sandboxed engine may not write here, and the search still works without it
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(nuevo))
        except OSError:
            pass


def _hermes(ag: Agente, ruta: str):
    db = Path(ruta.format(agent=ag.nombre, agente=ag.nombre)).expanduser()
    if not db.exists():
        return
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        c.execute("select 1 from sessions limit 1")
    except sqlite3.Error:  # a sandbox that can't touch the -shm file still reads the db as it is on disk
        c = sqlite3.connect(f"file:{db}?immutable=1", uri=True)
    try:
        sesiones = {sid: (ts, titulo) for sid, ts, titulo in c.execute("select id, started_at, title from sessions")}
        por_sesion = {}
        for sid, rol, texto in c.execute("select session_id, role, content from messages "
                                         "where role in ('user', 'assistant') and content is not null and content != '' order by id"):
            por_sesion.setdefault(sid, []).append((rol, texto))
    finally:
        c.close()
    for sid, msgs in por_sesion.items():
        ts, titulo = sesiones.get(sid, (None, ""))
        yield {"engine": "hermes", "session": sid, "date": _fecha(ts), "title": titulo or "", "messages": lambda m=msgs: m}


LECTORES = {"hermes": _hermes}


def _seguro(gen):
    try:
        yield from gen
    except (OSError, sqlite3.Error, ValueError):  # one unreadable source does not stop the others
        return


def sesiones(ag: Agente):
    yield from _seguro(_claude(ag))
    yield from _seguro(_codex(ag))
    for s in (global_conf().get("history") or global_conf().get("historial") or {}).get("sources") or []:
        leer = LECTORES.get(s.get("kind"))
        if leer and s.get("path"):
            yield from _seguro(leer(ag, s["path"]))


def _recorte(texto: str, palabra: str) -> str:
    plano = re.sub(r"\s+", " ", texto).strip()
    i = normal(plano).find(palabra)
    a, b = max(0, i - ANCHO), min(len(plano), i + len(palabra) + ANCHO)
    return ("…" if a else "") + plano[a:b] + ("…" if b < len(plano) else "")


def _vetada(ag: Agente, motor: str, msgs) -> bool:
    if not motor or motor == "claude":
        return False
    from . import rules

    return any(rules.solo_claude(ag, t) for _, t in msgs)


def buscar(ag: Agente, consulta: str, motor: str = "", limite: int = 8, desde: str = "", excluir: str = "") -> dict:
    palabras = [normal(p) for p in consulta.split() if p.strip()]
    if not palabras:
        raise SystemExit("alma: ¿qué busco? (alma <agente> history search <palabras>)")
    t0, out, ocultas = time.time(), [], 0
    for s in sesiones(ag):
        if (desde and s["date"] and s["date"] < desde) or (excluir and s["session"] == excluir):
            continue
        if motor and not excluir and s["engine"] == motor and time.time() - s.get("mtime", 0) < EN_CURSO_S:
            continue  # called from a session whose id alma doesn't know (Codex threads): the live one is not history
        try:
            msgs = s["messages"]()
        except Exception:  # noqa: BLE001 — one unreadable session does not stop the search
            continue
        hits = [(rol, t) for rol, t in msgs if all(p in normal(t) for p in palabras)]
        if not hits:
            continue
        if _vetada(ag, motor, msgs):
            ocultas += 1
            continue
        out.append({"engine": s["engine"], "session": s["session"], "date": s["date"], "title": s["title"], "matches": len(hits),
                    "hits": [{"role": rol, "snippet": _recorte(t, palabras[0])} for rol, t in hits[:3]]})
    out.sort(key=lambda r: r["date"], reverse=True)
    return {"query": consulta, "results": out[:limite], "total": len(out), "hidden_claude_only": ocultas,
            "ms": int((time.time() - t0) * 1000)}


def mostrar(ag: Agente, sesion: str, motor: str = "", limite: int = 60) -> dict:
    for s in sesiones(ag):
        if s["session"] != sesion:
            continue
        msgs = s["messages"]()
        if _vetada(ag, motor, msgs):
            raise SystemExit("alma: esa conversación toca un tema solo-claude; ábrela desde Claude")
        return {"engine": s["engine"], "session": sesion, "date": s["date"], "title": s["title"], "count": len(msgs),
                "messages": [{"role": r, "text": t} for r, t in msgs[-limite:]]}
    raise SystemExit(f"alma: {ag.nombre} no tiene la sesión {sesion}")
