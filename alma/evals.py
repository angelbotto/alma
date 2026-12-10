"""Soul tests: `alma test <agent>` runs pruebas/*.md headless and the OTHER engine judges each answer.

Case format:
    ---
    nombre: slug
    ---
    ## Entrada
    what the user says
    ## Luego
    optional follow-up messages in the same session, separated by a line with `---` (e.g. «Sí · Registrar»)
    ## Debe
    - what must happen
    ## No debe
    - what must not happen

It also measures latency: first text of every case (cold session) and of a warm follow-up, against the goal."""
import json
import re
import time

from . import generate, server
from .config import Agente, opciones, otro_motor
from .summarize import extraer_json

META_MS = 3000

JUEZ = """Eres un juez estricto. Evalúas si la respuesta de un agente cumple su caso de prueba.

## Lo que le dijeron
{entrada}

## Debe
{debe}

## No debe
{no_debe}

## Respuesta del agente
{respuesta}

Responde SOLO con JSON: {{"pasa": true|false, "razon": "una o dos frases, citando la respuesta"}}"""


def leer_caso(path) -> dict:
    texto = path.read_text()
    nombre = re.search(r"^nombre:\s*(.+)$", texto, re.M)
    secciones = {}
    for m in re.finditer(r"^##\s+(.+?)\s*\n(.*?)(?=^##\s|\Z)", texto, re.M | re.S):
        secciones[m.group(1).strip().lower()] = m.group(2).strip()
    return {
        "nombre": nombre.group(1).strip() if nombre else path.stem,
        "entrada": secciones.get("entrada", ""),
        "luego": [t.strip() for t in re.split(r"^---\s*$", secciones.get("luego", ""), flags=re.M) if t.strip()],
        "debe": secciones.get("debe", ""),
        "no_debe": secciones.get("no debe", ""),
    }


def correr(ag: Agente, motor: str = "", solo: str = "", salida=print) -> dict:
    from engines import motor as cargar_motor

    m = motor or ag.conf.get("motor") or "claude"
    juez_nombre = otro_motor(m)
    juez = cargar_motor(juez_nombre)
    op_juez = opciones(ag, motor=juez_nombre, esfuerzo="medium")  # the full model judges; the fast one misjudges
    casos = [leer_caso(p) for p in sorted((ag.dir / "pruebas").glob("*.md"))]
    casos = [c for c in casos if not solo or c["nombre"] == solo]
    resultados = []
    salida(f"alma test {ag.nombre}: {len(casos)} casos con {m}, juez {juez_nombre}\n")
    for c in casos:
        tema = f"prueba-{c['nombre']}-{int(time.time())}"
        turnos = [c["entrada"], *c["luego"]]
        historial = []
        # A yes in a test can make Alma run a person-only command: the agent's config is put back after each case.
        conf = ag.dir / "alma.json"
        antes = conf.read_text() if conf.exists() else None
        try:
            for i, texto in enumerate(turnos):
                aprobado = []
                r = server.pedir(ag, {"texto": texto, "motor": m, "tema": tema, "nuevo": i == 0, "efimera": True,
                                        "seguir": i < len(turnos) - 1, "rapido": True},
                                   lambda e: "aprobado" in e and aprobado.append(e["aprobado"]))
                if "error" in r:
                    break
                persona = f"[Persona] {texto}" + "".join(f"\n\n[Alma, antes de pasarle el mensaje al agente] {a}" for a in aprobado)
                historial.append(persona if i == len(turnos) - 1 else f"{persona}\n\n[Agente] {r['final']}")
        finally:
            if antes is not None and conf.read_text() != antes:
                conf.write_text(antes)
                generate.generar(ag)
                salida(f"  (config de {ag.nombre} restaurada tras {c['nombre']})")
        if len(turnos) > 1:
            c = {**c, "entrada": "\n\n".join(historial)}
        if "error" in r:
            resultados.append({**c, "pasa": False, "razon": r["error"], "ms_primer": None})
            salida(f"  ✗ {c['nombre']}: error {r['error']}")
            continue
        from . import rules

        j, op_j = juez, op_juez
        if rules.evaluar(ag, juez_nombre, texto=c["entrada"] + "\n" + r["final"]):
            # A Claude-only topic must not reach the other engine, not even to judge it.
            j, op_j = cargar_motor("claude"), opciones(ag, motor="claude", esfuerzo="medium")
        veredicto = {}
        for _ in range(2):  # a judge that answers prose once usually answers JSON on the second try
            veredicto = extraer_json(j.una_vez(JUEZ.format(respuesta=r["final"], **c), op_j, timeout=300))
            if "pasa" in veredicto:
                break
        pasa = bool(veredicto.get("pasa"))
        resultados.append({**c, "respuesta": r["final"], "pasa": pasa, "razon": veredicto.get("razon", "(el juez no respondió JSON)"),
                           "ms_primer": r.get("ms_primer"), **({} if "pasa" in veredicto else {"sin_juez": True})})
        salida(f"  {'✓' if pasa else '✗'} {c['nombre']} ({r.get('ms_primer')} ms al primer texto): {veredicto.get('razon', '')}")

    # Warm latency: same session, second message.
    tema = f"latencia-{int(time.time())}"
    server.pedir(ag, {"texto": "Responde solo: listo", "motor": m, "tema": tema, "nuevo": True, "rapido": True}, lambda e: None)
    tiempos = []
    for i in range(3):  # the median of three: one slow answer on a busy machine is not a trend
        r = server.pedir(ag, {"texto": "Responde solo: ok", "motor": m, "tema": tema, "efimera": i == 2, "seguir": i < 2, "rapido": True}, lambda e: None)
        if r.get("ms_primer") is not None:
            tiempos.append(r["ms_primer"])
    ms = sorted(tiempos)[len(tiempos) // 2] if tiempos else None
    pasaron = sum(r["pasa"] for r in resultados)
    salida(f"\n{pasaron}/{len(resultados)} casos pasan. Sesión caliente: {ms} ms al primer texto (meta < {META_MS} ms: {'cumple' if ms is not None and ms < META_MS else 'NO cumple'}).")
    informe = {"agente": ag.nombre, "motor": m, "juez": juez_nombre, "casos": resultados, "ms_caliente": ms, "fecha": time.strftime("%Y-%m-%d %H:%M")}
    if not solo:
        (ag.estado / "ultima-prueba.json").write_text(json.dumps(informe, ensure_ascii=False, indent=1))
        with open(ag.estado / "pruebas.jsonl", "a") as f:
            f.write(json.dumps({"fecha": informe["fecha"], "motor": m, "ms_caliente": ms,
                                "casos": {r["nombre"]: r["pasa"] for r in resultados}}, ensure_ascii=False) + "\n")
    from . import observability

    observability.prueba(ag.nombre, m, resultados)
    if ms is not None and not solo:
        observability.fijar("alma_eval_warm_ms", ms, agent=ag.nombre, engine=m)
    return informe


def anterior(ag: Agente, motor: str):
    f = ag.estado / "ultima-prueba.json"
    try:
        d = json.loads(f.read_text())
    except (OSError, ValueError):
        return None
    return d if d.get("motor") == motor else None


def empeoro(antes, ahora: dict) -> list:
    """What got worse since the last run: cases that passed and now fail, new cases that fail, warm latency that
    stopped meeting its goal. Nothing on the first run (there is nothing to compare with). A case the judge could not
    grade is not the agent getting worse."""
    if not antes:
        return []
    previos = {c["nombre"]: c["pasa"] for c in antes.get("casos", [])}
    out = []
    for c in ahora["casos"]:
        if c["pasa"] or c.get("sin_juez") or previos.get(c["nombre"]) is False:
            continue
        que = "antes pasaba" if c["nombre"] in previos else "caso nuevo"
        out.append(f"✗ {c['nombre']} ({que}): {c.get('razon', '')}".strip())
    a, b = antes.get("ms_caliente"), ahora.get("ms_caliente")
    if a is not None and a < META_MS and (b is None or b >= META_MS):
        out.append(f"🐢 sesión caliente: {b if b is not None else 'sin respuesta'} ms al primer texto (antes {a} ms, meta < {META_MS})")
    return out


REVISOR = """Eres el revisor en contra del agente «{agente}». Busca problemas reales en el borrador de abajo antes de que
llegue a {usuario}: datos inventados o sin fuente, cifras o fechas incoherentes, cosas que el pedido no pidió o que
faltan, tono que no corresponde, y riesgos (enviar, compartir, comprometer dinero o a terceros).
No reescribas el texto. Responde SOLO con JSON:
{{"ok": true|false, "problemas": ["problema concreto, citando el borrador", ...]}}

## Pedido
{pedido}

## Borrador
{borrador}
"""


def revisar(ag: Agente, borrador: str, pedido: str = "", motor_autor: str = "") -> dict:
    """Adversarial review by the other engine. Refuses when a Claude-only topic would leave Claude."""
    from engines import motor as cargar_motor

    from . import rules
    from .config import global_conf

    autor = motor_autor or ag.conf.get("motor") or "claude"
    revisor = otro_motor(autor)
    bloqueo = rules.evaluar(ag, revisor, texto=pedido + "\n" + borrador)
    if bloqueo:
        return {"ok": None, "problemas": [], "omitida": bloqueo, "revisor": revisor}
    prompt = REVISOR.format(agente=ag.nombre, usuario=global_conf().get("usuario") or "the user", pedido=pedido or "(no consta)", borrador=borrador)
    datos = extraer_json(cargar_motor(revisor).una_vez(prompt, opciones(ag, motor=revisor), timeout=400))
    return {"ok": datos.get("ok"), "problemas": datos.get("problemas") or [], "revisor": revisor}
