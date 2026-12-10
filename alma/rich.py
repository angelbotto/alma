"""Rich answers for chat channels: what the `final` event carries besides the text.

An agent writes markdown and, when it helps, ends with one fenced ```ui block (a json-render spec) and/or a
`PENDIENTE:` block. Alma parses both so a channel can draw them without guessing:

  ui        {"root": id, "elements": {id: {"type", "props", "children"}}}, validated; None if there is none or it
            is not valid (then `avisos` says why and the text still reads on its own)
  pendiente {"pregunta", "que_paso", "por_que", "opciones": [{"etiqueta", "efecto", "tipo", "irreversible",
            "comandos", "responder"}]}: each option is a button whose `responder` text goes back as the person's
            answer («Sí · Registrar»); Alma takes that answer as the GO (see rules.ante_respuesta)
  texto     the answer without the ui block, for channels that draw `ui` themselves
"""
import json
import re

from .config import REPO, Agente, global_conf

FENCE = re.compile(r"```ui[ \t]*\n(.*?)\n?```", re.S)

# What the Herdr renderer (rico.js) draws. Others are dropped with a warning, not passed through.
TIPOS = {
    "Card", "Stack", "Columns", "Heading", "Text", "Quote", "Divider", "Details", "Metric", "Progress", "Checklist",
    "List", "Table", "Timeline", "Compare", "Alert", "Badge", "Kbd", "Code", "Link", "Image", "Button", "Chart",
    "Fields", "Tabs", "Form", "Sources", "Tasks",
}
CON_HIJOS = {"Card", "Stack", "Columns", "Quote", "Details", "Tabs", "Fields"}
MAX_ELEMENTOS = 30
MAX_BOTONES = 4

OPCION = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?(?P<tipo>s[ií]|espera|no|ver)(?:\*\*)?\s*(?:[:·]\s*(?:\*\*)?)?(?P<resto>.*)$", re.I)
CAMPO = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*)?(?P<k>qu[eé] pas[oó]|por qu[eé] te toca)(?:\*\*)?\s*:\s*(?P<v>.+)$", re.I)
IRREVERSIBLE = re.compile(r"(?i)no se deshace|irreversible|sin vuelta atr[aá]s|no tiene vuelta")


def _validar(spec):
    """Return (spec, aviso). The spec is kept only if every element is a known type and the tree closes."""
    if not isinstance(spec, dict) or not isinstance(spec.get("elements"), dict) or spec.get("root") not in spec["elements"]:
        return None, "el bloque ui no tiene root y elements válidos"
    els = spec["elements"]
    if len(els) > MAX_ELEMENTOS:
        return None, f"el bloque ui tiene {len(els)} elementos (máximo {MAX_ELEMENTOS})"
    botones = 0
    for i, e in els.items():
        if not isinstance(e, dict) or e.get("type") not in TIPOS:
            return None, f"tipo desconocido en el bloque ui: {e.get('type') if isinstance(e, dict) else e!r}"
        hijos = e.get("children") or []
        if hijos and e["type"] not in CON_HIJOS:
            return None, f"{e['type']} no lleva children"
        if any(h not in els for h in hijos):
            return None, f"{i} apunta a un hijo que no existe"
        p = e.get("props") or {}
        if e["type"] == "Button":
            botones += 1
            if p.get("action") != "reply" or not str((p.get("params") or {}).get("text") or "").strip():
                return None, "un Button solo responde texto (action reply con params.text)"
        if e["type"] == "Chart":
            datos = p.get("data") or [v for s in p.get("series") or [] for v in s.get("values") or []]
            valores = [d.get("value") if isinstance(d, dict) else d for d in datos]
            if not valores or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in valores):
                return None, "una gráfica sin datos numéricos"
            if not p.get("unit") or not (p.get("source") or p.get("note")):
                return None, "una gráfica necesita unidad (unit) y fuente (source)"
    if botones > MAX_BOTONES:
        return None, f"más de {MAX_BOTONES} botones"
    return spec, None


def pendiente(texto: str):
    """The last PENDIENTE block, as a question with options a channel can turn into buttons."""
    i = (texto or "").rfind("PENDIENTE:")
    if i < 0:
        return None
    lineas = texto[i + len("PENDIENTE:"):].splitlines()
    p = {"pregunta": lineas[0].strip().strip("*").strip(), "que_paso": "", "por_que": "", "opciones": []}
    for l in lineas[1:]:
        if not l.strip():
            if p["opciones"]:
                break
            continue
        c = CAMPO.match(l)
        if c:
            p["que_paso" if c["k"].lower().startswith("qu") else "por_que"] = c["v"].strip()
            continue
        o = OPCION.match(l)
        if not o:
            if p["opciones"]:
                break
            continue
        tipo = {"si": "si", "sí": "si"}.get(o["tipo"].lower(), o["tipo"].lower())
        resto = o["resto"].strip()
        etiqueta, _, efecto = resto.partition("→")
        etiqueta = etiqueta.strip().strip("*").strip()
        cap = o["tipo"].capitalize() if tipo != "si" else "Sí"
        p["opciones"].append({
            "tipo": tipo, "etiqueta": etiqueta or cap, "efecto": efecto.strip(),
            "irreversible": bool(IRREVERSIBLE.search(resto)),
            "comandos": [c.strip() for c in re.findall(r"`(alma\s[^`\n]+)`", resto)],
            "responder": f"{cap} · {etiqueta}" if etiqueta and etiqueta.lower() != cap.lower() else cap,
        })
    return p


def partes(texto: str) -> dict:
    """What a chat channel draws: the text without the ui block, the validated ui spec and the PENDIENTE."""
    out = {"texto": texto or "", "ui": None, "pendiente": pendiente(texto), "avisos": []}
    bloques = list(FENCE.finditer(texto or ""))
    if not bloques:
        return out
    m = bloques[-1]
    out["texto"] = (texto[:m.start()] + texto[m.end():]).strip()
    try:
        spec = json.loads(m.group(1))
    except ValueError as e:
        out["avisos"].append(f"el bloque ui no es JSON válido ({e.msg}, línea {e.lineno})")
        return out
    out["ui"], aviso = _validar(spec)
    if aviso:
        out["avisos"].append(aviso)
    if len(bloques) > 1:
        out["avisos"].append("había más de un bloque ui; quedó el último")
    return out


def guia(ag: Agente) -> str:
    """The format guide a rich chat channel gives the agent once per session."""
    usuario = global_conf().get("usuario") or "the user"
    return (REPO / "channels" / "RICH-FORMAT.md").read_text().strip().replace("{usuario}", usuario)
