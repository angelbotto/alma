"""Where agents live and how their alma.json resolves into options for one run."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BIN = REPO / "bin" / "alma"


def home() -> Path:
    return Path(os.environ.get("ALMA_HOME") or "~/Agents").expanduser()


def comun_dir() -> Path:
    return home() / "_comun"


def leer_json(path: Path, defecto=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {} if defecto is None else defecto


def escribir(path: Path, texto: str) -> bool:
    """Write only when the content changed (keeps mtimes, and prompt caches, stable)."""
    path = Path(path)
    try:
        if path.read_text() == texto:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(texto)
    os.replace(tmp, path)
    return True


def global_conf() -> dict:
    """$ALMA_HOME/_comun/config.json: user name, language, channel, extra rule patterns."""
    from .alias import a_interno

    return a_interno(leer_json(comun_dir() / "config.json"))


@dataclass
class Agente:
    nombre: str
    dir: Path
    conf: dict = field(default_factory=dict)

    @property
    def titulo(self) -> str:
        return self.conf.get("nombre") or self.nombre.capitalize()

    @property
    def estado(self) -> Path:
        d = self.dir / ".alma"
        d.mkdir(exist_ok=True)
        return d

    def guardar_conf(self):
        from .alias import a_disco

        escribir(self.dir / "alma.json", json.dumps(a_disco(self.conf), ensure_ascii=False, indent=2) + "\n")


def es_agente(d: Path) -> bool:
    return d.is_dir() and not d.name.startswith(("_", ".")) and ((d / "alma.json").exists() or (d / "SOUL.md").exists())


def listar() -> list:
    h = home()
    if not h.is_dir():
        return []
    return [cargar(d.name) for d in sorted(h.iterdir()) if es_agente(d)]


def cargar(nombre: str) -> Agente:
    d = home() / nombre
    if not es_agente(d):
        raise SystemExit(f"alma: no existe el agente «{nombre}» en {home()} (falta SOUL.md o alma.json)")
    from .alias import a_interno

    return Agente(nombre, d, a_interno(leer_json(d / "alma.json")))


@dataclass
class Opciones:
    motor: str
    modelo: str = ""
    esfuerzo: str = ""
    cuenta: str = ""
    sandbox: str = ""
    mcp: list = field(default_factory=list)
    efimera: bool = False  # tests and probes: hooks must not save memory from them


CLAVES = ("modelo", "esfuerzo", "cuenta", "sandbox")


def opciones(ag: Agente, motor=None, modelo=None, cuenta=None, esfuerzo=None, rapido=False) -> Opciones:
    """alma.json top-level keys belong to the default engine; `motores.<m>` (or `<m>`) override per engine;
    `rapido` holds the fast variant used for conversation."""
    c = ag.conf
    defecto = c.get("motor") or "claude"
    m = motor or defecto
    val = {}
    if m == defecto:
        val.update({k: c[k] for k in CLAVES if c.get(k)})
    sub = (c.get("motores") or {}).get(m) or (c.get(m) if isinstance(c.get(m), dict) else {}) or {}
    val.update({k: sub[k] for k in CLAVES if sub.get(k)})
    if rapido:
        rap = sub.get("rapido") or (c.get("rapido") if m == defecto else None) or {}
        val.update({k: v for k, v in rap.items() if k in CLAVES and v})
    for k, v in (("modelo", modelo), ("cuenta", cuenta), ("esfuerzo", esfuerzo)):
        if v:
            val[k] = v
    return Opciones(motor=m, mcp=list(c.get("mcp") or []), **val)


def otro_motor(m: str) -> str:
    return "codex" if m == "claude" else "claude"
