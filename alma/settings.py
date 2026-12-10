"""Reading and changing alma.json from the CLI, with validation. Nobody should need to edit the JSON by hand.

Keys are dot paths (`engines.claude.modelo`, `reglas.acme`, `rapido.esfuerzo`). Engine settings resolve like
config.opciones(): top-level keys belong to the default engine, `motores.<m>` (or the legacy `<m>`) override
per engine, and `rapido` holds the fast variant used for conversation."""
import json
import re

from .config import CLAVES, Agente, opciones

MODOS_REGLA = ("solo-claude", "requiere-go", "prohibido")
SANDBOX = ("read-only", "workspace-write")  # danger-full-access only with an explicit flag
IDIOMAS = ("es", "en")
REVISAR = ("importante", "nunca")
NOMBRE_AGENTE = re.compile(r"[a-z][a-z0-9-]{1,30}")


class Invalido(ValueError):
    pass


def motores() -> list:
    from engines import MOTORES

    return list(MOTORES)


def defecto(ag: Agente) -> str:
    return ag.conf.get("motor") or "claude"


def seccion(conf: dict, motor: str, crear: bool = True) -> dict:
    """Where a non-default engine's settings live: `motores.<m>`, or the legacy top-level `<m>` if present."""
    if isinstance((conf.get("motores") or {}).get(motor), dict):
        return conf["motores"][motor]
    if isinstance(conf.get(motor), dict):
        return conf[motor]
    if not crear:
        return {}
    return conf.setdefault("motores", {}).setdefault(motor, {})


def destino(ag: Agente, motor: str, rapido: bool) -> dict:
    """The dict an engine setting is written to. The default engine writes top-level unless its section
    already overrides that key (otherwise the new value would be shadowed)."""
    c = ag.conf
    if motor == defecto(ag):
        base = c
    else:
        base = seccion(c, motor)
    if rapido:
        base = base.setdefault("rapido", {})
    return base


# Validation ------------------------------------------------------------------------------------------------

def validar_motor(m: str) -> str:
    if m not in motores():
        raise Invalido(f"motor «{m}» no existe. Opciones: {', '.join(motores())}")
    return m


def validar_cuenta(motor: str, cuenta: str) -> str:
    from engines import motor as M

    if cuenta in ("", "normal"):
        return cuenta
    opciones_ = M(motor).cuentas()
    if cuenta not in opciones_:
        raise Invalido(f"la cuenta «{cuenta}» de {motor} no existe en esta máquina. Opciones: {', '.join(opciones_)}")
    return cuenta


def validar_modelo(motor: str, modelo: str, cuenta: str = "") -> str:
    from engines import motor as M

    if not modelo:
        return modelo
    m = M(motor)
    if not m.modelo_valido(modelo, cuenta):
        ids = [x["id"] for x in m.modelos(cuenta)]
        raise Invalido(f"el modelo «{modelo}» no está disponible en {motor}" + (f" (cuenta {cuenta})" if cuenta else "")
                       + f". Opciones: {', '.join(ids)}  ·  `alma models --engine {motor}`")
    return modelo


def validar_esfuerzo(motor: str, esfuerzo: str, modelo: str = "", cuenta: str = "") -> str:
    from engines import motor as M

    if not esfuerzo:
        return esfuerzo
    lista = M(motor).modelos(cuenta)
    elegido = next((x for x in lista if x["id"] == modelo), None) or next((x for x in lista if x.get("defecto")), None)
    validos = (elegido or {}).get("esfuerzos") or sorted({e for x in lista for e in x.get("esfuerzos", [])})
    if validos and esfuerzo not in validos:
        raise Invalido(f"el esfuerzo «{esfuerzo}» no vale para {motor}" + (f" con {modelo}" if modelo else "")
                       + f". Opciones: {', '.join(validos)}")
    return esfuerzo


def validar_sandbox(valor: str, sin_sandbox: bool = False) -> str:
    if valor == "danger-full-access" and sin_sandbox:
        return valor
    if valor not in SANDBOX + ("",):
        extra = " (danger-full-access solo con --sin-sandbox, y quita las protecciones de alma)" if valor == "danger-full-access" else ""
        raise Invalido(f"sandbox «{valor}» no vale. Opciones: {', '.join(SANDBOX)}{extra}")
    return valor


def _enum(valor, opciones_, que):
    if valor not in opciones_:
        raise Invalido(f"{que} «{valor}» no vale. Opciones: {', '.join(opciones_)}")
    return valor


def _texto(valor, que):
    if not isinstance(valor, str):
        raise Invalido(f"{que} debe ser texto")
    return valor


def _lista_textos(valor, que):
    if isinstance(valor, str):
        valor = [v.strip() for v in valor.split(",") if v.strip()]
    if not isinstance(valor, list) or not all(isinstance(v, str) for v in valor):
        raise Invalido(f"{que} debe ser una lista de textos (JSON o separada por comas)")
    return valor


def _regex(valor, que):
    valor = _lista_textos(valor, que)
    for r in valor:
        try:
            re.compile(r)
        except re.error as e:
            raise Invalido(f"{que}: expresión inválida «{r}»: {e}")
    return valor


def esquema(ag: Agente, clave: str, valor, sin_sandbox: bool = False):
    """Validate `valor` for dot-path `clave`; return the value to store."""
    partes = clave.split(".")
    m = defecto(ag)
    # engine section: motores.<m>.X / <m>.X
    if partes[0] == "motores" and len(partes) >= 3:
        m, partes = validar_motor(partes[1]), partes[2:]
    elif partes[0] in motores() and len(partes) >= 2:
        m, partes = partes[0], partes[1:]
    elif partes[0] in motores() and len(partes) == 1:
        raise Invalido(f"«{clave}» es una sección; usa {clave}.modelo, {clave}.esfuerzo, {clave}.cuenta…")
    if partes[0] == "rapido" and len(partes) == 2:
        partes = partes[1:]
    if len(partes) == 1 and partes[0] in CLAVES:
        k = partes[0]
        cuenta = opciones(ag, motor=m).cuenta
        if k == "modelo":
            return validar_modelo(m, _texto(valor, clave), cuenta)
        if k == "esfuerzo":
            return validar_esfuerzo(m, _texto(valor, clave), opciones(ag, motor=m).modelo, cuenta)
        if k == "cuenta":
            return validar_cuenta(m, _texto(valor, clave))
        return validar_sandbox(_texto(valor, clave), sin_sandbox)
    if clave == "motor":
        return validar_motor(_texto(valor, clave))
    if clave == "nombre":
        return _texto(valor, clave)
    if clave == "idioma":
        return _enum(valor, IDIOMAS, clave)
    if clave == "revisar":
        return _enum(valor, REVISAR, clave)
    if clave == "mcp":
        return _lista_textos(valor, clave)
    if partes[0] == "reglas" and len(partes) == 2:
        from .alias import modo_interno

        return _enum(modo_interno(valor) if isinstance(valor, str) else valor, MODOS_REGLA, f"modo de la regla {partes[1]}")
    if clave == "quota_fallback":
        if not isinstance(valor, list) or not all(isinstance(x, dict) for x in valor):
            raise Invalido('quota_fallback es una lista: [{"engine": "codex"}, {"engine": "claude", "account": "otra"}]')
        out = []
        for x in valor:
            m = validar_motor(x.get("engine") or x.get("motor") or "")
            c = x.get("account") or x.get("cuenta")
            if c:
                validar_cuenta(m, c)
            out.append({"engine": m, **({"account": c} if c else {})})
        return out
    if clave == "herramientas":
        from . import plugins

        lista = _lista_textos(valor, clave)
        faltan = [t for t in lista if t not in plugins.listar("tools")]
        if faltan:
            raise Invalido(f"no hay herramienta {', '.join(faltan)} (hay: {', '.join(plugins.listar('tools')) or 'ninguna'})")
        return lista
    if partes[0] == "patrones" and len(partes) == 3 and partes[2] in ("herramientas", "texto"):
        return _regex(valor, clave)
    if partes[0] == "cuentas":
        raise Invalido("los permisos de cuentas se cambian con `alma <agent> can|cannot <connector:id>`")
    raise Invalido(f"clave desconocida «{clave}». Mira `alma commands` o `alma <agent> config get`")


def interpretar(texto: str):
    """CLI value → JSON value: valid JSON is used as is (lists, true/false, numbers), anything else is text."""
    try:
        return json.loads(texto)
    except ValueError:
        return texto


# Dot-path access -------------------------------------------------------------------------------------------

def obtener(conf: dict, clave: str):
    v = conf
    for p in clave.split("."):
        if not isinstance(v, dict) or p not in v:
            raise KeyError(clave)
        v = v[p]
    return v


def poner(conf: dict, clave: str, valor):
    partes = clave.split(".")
    v = conf
    for p in partes[:-1]:
        v = v.setdefault(p, {})
        if not isinstance(v, dict):
            raise Invalido(f"«{p}» no es una sección")
    v[partes[-1]] = valor


def quitar(conf: dict, clave: str) -> bool:
    partes = clave.split(".")
    v = conf
    for p in partes[:-1]:
        v = v.get(p) if isinstance(v, dict) else None
        if v is None:
            return False
    if isinstance(v, dict) and partes[-1] in v:
        del v[partes[-1]]
        return True
    return False


def set_clave(ag: Agente, clave: str, texto: str, sin_sandbox: bool = False):
    if clave == "motor":
        return set_ajuste(ag, "motor", texto)
    valor = esquema(ag, clave, interpretar(texto) if clave in ("mcp", "quota_fallback") or clave.startswith("patrones.") else texto, sin_sandbox)
    poner(ag.conf, clave, valor)
    ag.guardar_conf()
    return valor


# Engine settings by name: alma <agent> motor|modelo|cuenta|esfuerzo [value] --------------------------------

def efectivos(ag: Agente) -> dict:
    """What each engine would run with, normal and fast."""
    out = {}
    for m in motores():
        n, r = opciones(ag, motor=m), opciones(ag, motor=m, rapido=True)
        out[m] = {"modelo": n.modelo, "esfuerzo": n.esfuerzo, "cuenta": n.cuenta or "normal", "sandbox": n.sandbox,
                  "rapido": {"modelo": r.modelo, "esfuerzo": r.esfuerzo}, "defecto": m == defecto(ag)}
    return out


def set_ajuste(ag: Agente, que: str, valor: str, motor: str = "", rapido: bool = False):
    c = ag.conf
    if que == "motor":
        nuevo, viejo = validar_motor(valor), defecto(ag)
        if nuevo != viejo:
            # Top-level settings belonged to the old default engine: move them into its section.
            sec = seccion(c, viejo)
            for k in CLAVES + ("rapido",):
                if k in c:
                    v = c.pop(k)
                    if k not in sec and v not in ("", {}, None):
                        sec[k] = v
            c["motor"] = nuevo
        ag.guardar_conf()
        return nuevo
    m = validar_motor(motor) if motor else defecto(ag)
    actual = opciones(ag, motor=m, rapido=rapido)
    if que == "modelo":
        validar_modelo(m, valor, actual.cuenta)
    elif que == "esfuerzo":
        validar_esfuerzo(m, valor, actual.modelo, actual.cuenta)
    elif que == "cuenta":
        validar_cuenta(m, valor)
        if rapido:
            raise Invalido("la cuenta es la misma en las dos velocidades; quita --rapido")
    else:
        raise Invalido(f"ajuste desconocido «{que}»")
    d = destino(ag, m, rapido)
    sec = seccion(c, m, crear=False)
    if m == defecto(ag) and not rapido and que in sec:
        d = sec  # the section overrides top-level for this engine: write where it takes effect
    if m == defecto(ag) and rapido and que in (sec.get("rapido") or {}):
        d = sec["rapido"]
    d[que] = valor
    ag.guardar_conf()
    return valor
