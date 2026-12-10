"""Safety net for memory: when a session ends or compacts, read what is new in its transcript and save the
durable things the user said that the agent did not save itself. Runs headless, with the session's own engine
(so a Claude-only topic never reaches another provider), and never duplicates: it sees the current index and
reuses a memory's name to update it."""
import json
import re

from . import memory
from .config import Agente, global_conf, leer_json, escribir

PROMPT = """Eres el archivista de memoria del agente «{agente}». Abajo está su índice de memoria actual y un tramo
nuevo de conversación con {usuario}. Extrae SOLO lo durable que dijo {usuario}: preferencias, datos sobre su vida o
trabajo, decisiones y correcciones que sirvan en sesiones futuras. Nada de lo que solo importa a esta conversación,
nada que ya esté en el índice con el mismo sentido, nada de secretos ni credenciales.

Responde SOLO con JSON, sin texto alrededor:
{{"recuerdos": [{{"nombre": "slug-kebab (si actualiza uno existente, su mismo nombre)", "descripcion": "una línea",
"tipo": "usuario|preferencia|dato|decision|correccion", "cita": "palabras textuales de {usuario}",
"cuerpo": "el recuerdo, breve; con **Por qué:** si aplica"}}]}}
Si no hay nada nuevo: {{"recuerdos": []}}

## Índice actual
{indice}

## Conversación nueva
{conversacion}
"""

MINIMO = 40  # characters the user must have written in the new stretch to bother


def extraer_json(texto: str) -> dict:
    m = re.search(r"\{.*\}", texto, re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


def resumir(ag: Agente, motor_nombre: str, transcript: str, sesion: str = "") -> list:
    from engines import motor as cargar_motor

    from .config import opciones

    if not transcript:
        return []
    m = cargar_motor(motor_nombre)
    estado_f = ag.estado / "resumidos.json"
    hechos = leer_json(estado_f)
    turnos = m.leer_transcript(transcript)
    desde = hechos.get(transcript, 0)
    nuevos = turnos[desde:]
    if sum(len(t) for r, t in nuevos if r == "user") < MINIMO:
        hechos[transcript] = len(turnos)
        escribir(estado_f, json.dumps(hechos, indent=1))
        return []
    usuario = global_conf().get("usuario") or "the user"
    conversacion = "\n\n".join(f"[{'USUARIO' if r == 'user' else 'AGENTE'}] {t[:4000]}" for r, t in nuevos)[-60000:]
    prompt = PROMPT.format(agente=ag.nombre, usuario=usuario, indice=memory.indice(ag) or "(vacío)", conversacion=conversacion)
    op = opciones(ag, motor=motor_nombre, rapido=True)
    datos = extraer_json(m.una_vez(prompt, op, timeout=240))
    reglas = ag.conf.get("reglas") or {}
    guardados = []
    for r in datos.get("recuerdos") or []:
        if not r.get("nombre") or not r.get("cuerpo"):
            continue
        texto = " ".join(str(r.get(k, "")) for k in ("nombre", "descripcion", "cuerpo", "cita")).lower()
        contexto = next((k for k, modo in reglas.items() if modo == "solo-claude" and k.lower() in texto), "")
        memory.guardar(
            ag, r["nombre"], r.get("descripcion", ""), r["cuerpo"], tipo=r.get("tipo", "dato"), cita=r.get("cita", ""),
            sesion=sesion or transcript, motor=motor_nombre, contexto=contexto,
        )
        guardados.append(memory.slug(r["nombre"]))
    hechos[transcript] = len(turnos)
    escribir(estado_f, json.dumps(hechos, indent=1))
    if guardados:
        from .generate import generar

        generar(ag)
    return guardados
