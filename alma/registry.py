"""Every command alma has, in one place: `alma commands`, `alma commands --json` and `alma --skill` read it.
`quien`: "todos" (agents may run it), "persona" (only the person: hooks block agents), "interno"."""

COMANDOS = [
    # agents
    {"uso": "alma ls", "args": [], "desc": "Agentes con su motor, modelo, memoria y skills", "quien": "todos"},
    {"uso": "alma new <agent>", "args": ["--engine E", "--model X", "--name 'Título'", "--language es|en"],
     "desc": "Crea un agente: carpeta con SOUL.md, alma.json, memoria/ y skills/", "quien": "persona"},
    {"uso": "alma <agent>", "args": ["--claude|--codex", "--model X", "--account C", "--effort E", "--save"],
     "desc": "Abre o retoma su sesión de pantalla por el canal (Herdr)", "quien": "persona"},
    {"uso": "alma <agent> new <topic>", "args": ["flags de arriba"], "desc": "Sesión limpia para un tema", "quien": "persona"},
    {"uso": "alma <agent> send <text>", "args": ["--topic T", "--new", "--deep", "--review", "--attach F", "--json", "--v2", "-v", "flags de motor"],
     "desc": "Respuesta sin pantalla por una sesión caliente; --json usa el contrato de channels/ (stdin y líneas JSON)", "quien": "persona"},
    # settings
    {"uso": "alma <agent> engine [value]", "args": [], "desc": "Ver o cambiar el motor por defecto (claude, codex)", "quien": "persona"},
    {"uso": "alma <agent> model [value]", "args": ["--engine E", "--fast"], "desc": "Ver o cambiar el modelo (validado contra `alma models`)", "quien": "persona"},
    {"uso": "alma <agent> effort [value]", "args": ["--engine E", "--fast"], "desc": "Ver o cambiar el esfuerzo de razonamiento", "quien": "persona"},
    {"uso": "alma <agent> account [value]", "args": ["--engine E"], "desc": "Ver o cambiar la cuenta del motor (normal o un alias de claude-cuentas/codex-cuentas)", "quien": "persona"},
    {"uso": "alma <agent> config get [key]", "args": [], "desc": "Leer alma.json (o una clave con puntos: engines.claude.model) y lo que corre en cada motor", "quien": "todos"},
    {"uso": "alma <agent> config set <key> <value>", "args": ["--no-sandbox"], "desc": "Cambiar una clave, validada (listas en JSON o con comas)", "quien": "persona"},
    {"uso": "alma <agent> config unset <key>", "args": [], "desc": "Quitar una clave", "quien": "persona"},
    {"uso": "alma <agent> rules", "args": [], "desc": "Reglas que alma hace cumplir y su modo", "quien": "todos"},
    {"uso": "alma <agent> rules set <rule> <mode>", "args": [], "desc": "Poner una regla: claude-only, needs-go o forbidden", "quien": "persona"},
    {"uso": "alma <agent> rules rm <rule>", "args": [], "desc": "Quitar una regla", "quien": "persona"},
    {"uso": "alma models", "args": ["--engine E", "--account C", "--refresh"], "desc": "Modelos y esfuerzos disponibles por motor y cuenta", "quien": "todos"},
    # memory, rules, quality
    {"uso": "alma remember <agent>", "args": ["--name N", "--description D", "--type T", "--quote C", "--context X", "(cuerpo por stdin)"],
     "desc": "Guardar un recuerdo (reemplaza si el nombre ya existe)", "quien": "todos"},
    {"uso": "alma forget <agent> <name>", "args": [], "desc": "Borrar un recuerdo", "quien": "todos"},
    {"uso": "alma memory <agent>", "args": [], "desc": "Índice de la memoria", "quien": "todos"},
    {"uso": "alma <agent> memory ls|show|edit|forget [name]", "args": ["--description D", "--body -"], "desc": "Qué recuerda, con la fuente de cada recuerdo", "quien": "persona"},
    {"uso": "alma history search <palabras>", "args": ["--limit 8", "--since AAAA-MM-DD"], "desc": "Buscar en tus conversaciones pasadas (Claude, Codex y el historial anterior)", "quien": "todos"},
    {"uso": "alma history show <sesion>", "args": ["--limit 60"], "desc": "Leer una conversación pasada", "quien": "todos"},
    {"uso": "alma go <agent> <rule>", "args": ["--minutes 15"], "desc": "GO de un uso para una regla needs-go (lo normal es el sí al PENDIENTE)", "quien": "persona"},
    {"uso": "alma review <agent> [file]", "args": ["--request P"], "desc": "Revisión en contra de un borrador por el otro motor", "quien": "todos"},
    {"uso": "alma test <agent> | --all [--compare]", "args": ["--engine E", "--case slug"], "desc": "Pruebas del alma, juzgadas por el otro motor", "quien": "persona"},
    # jobs
    {"uso": "alma jobs ls [agent]", "args": [], "desc": "Trabajos programados: horario, próxima corrida, última y entregas pendientes", "quien": "todos"},
    {"uso": "alma jobs show|runs <agent> <name>", "args": ["-n 10"], "desc": "Un job y su estado, o sus últimas corridas", "quien": "todos"},
    {"uso": "alma jobs add <agent> <name>", "args": ["--cron '50 7 * * *'|--every 30m|--at 2026-12-10T08:00", "--prompt P|--prompt-file F|--command 'prog args'",
                                                   "--engine E", "--fast", "--context-from J", "--deliver herdr", "--deliver-when always|output|failure",
                                                   "--alert-after 3", "--timeout 1800", "--disabled", "--replace"],
     "desc": "Crear un job (el agente lo propone en un PENDIENTE; Alma lo crea tras el sí)", "quien": "persona"},
    {"uso": "alma jobs enable|disable|rm <agent> <name>", "args": [], "desc": "Activar, pausar o quitar un job (el historial se queda)", "quien": "persona"},
    {"uso": "alma jobs run <agent> <name>", "args": [], "desc": "Correrlo ya, a mano, con entrega", "quien": "persona"},
    {"uso": "alma jobs install|uninstall|status", "args": ["--via-ssh host"], "desc": "El LaunchAgent que revisa los jobs cada minuto", "quien": "persona"},
    # accounts
    {"uso": "alma install", "args": [], "desc": "Primer uso: carpeta de agentes, bóveda y Google con tu cliente OAuth (interactivo)", "quien": "persona"},
    {"uso": "alma accounts", "args": [], "desc": "Cuentas conectadas y su estado (sin secretos)", "quien": "persona"},
    {"uso": "alma accounts add google <email>", "args": ["--services gmail,calendar,…", "--read-only", "--remote"],
     "desc": "Conectar una cuenta de Google", "quien": "persona"},
    {"uso": "alma accounts rm|test <email>", "args": [], "desc": "Quitar o probar una cuenta", "quien": "persona"},
    {"uso": "alma accounts migrate", "args": ["--from GOG_HOME"], "desc": "Copiar las cuentas de un gog existente a la bóveda", "quien": "persona"},
    {"uso": "alma <agent> can <connector:id> [services]", "args": ["--read-only", "--no-send|--send"],
     "desc": "Dar a un agente una cuenta (google:correo)", "quien": "persona"},
    {"uso": "alma <agent> cannot <connector:id>", "args": [], "desc": "Quitarle una cuenta", "quien": "persona"},
    {"uso": "alma <agent> pass", "args": ["--engine E"], "desc": "Qué cuentas y permisos recibe en cada motor (sin tokens)", "quien": "todos"},
    # server and the rest
    {"uso": "alma status <agent>", "args": [], "desc": "Sesiones calientes del servidor", "quien": "todos"},
    {"uso": "alma stop <agent>", "args": [], "desc": "Parar su servidor caliente", "quien": "persona"},
    {"uso": "alma generate <agent>|--all", "args": [], "desc": "Regenerar CLAUDE.md y AGENTS.md", "quien": "todos"},
    {"uso": "alma create <agent>", "args": [], "desc": "Copiar el agente de juguete (examples/toy)", "quien": "persona"},
    {"uso": "alma quota [--check]", "args": [], "desc": "Cupo por cuenta y motor; --check avisa solo al cruzar el umbral", "quien": "todos"},
    {"uso": "alma commands", "args": [], "desc": "Esta lista", "quien": "todos"},
    {"uso": "alma backup run|status", "args": [], "desc": "Respaldo cifrado de $ALMA_HOME con restic (sin credenciales en claro) y prueba de restauración", "quien": "persona"},
    {"uso": "alma plugins", "args": [], "desc": "Motores, conectores, canales, reglas y herramientas instalados, y de dónde salen", "quien": "todos"},
    {"uso": "alma aliases", "args": [], "desc": "Nombres viejos en español que aún se usan (y cuáles se pueden quitar)", "quien": "persona"},
    {"uso": "alma --skill", "args": [], "desc": "Manual de alma para agentes", "quien": "todos"},
    {"uso": "alma hook|serve|summarize …", "args": [], "desc": "Uso interno (hooks de los motores y servidor)", "quien": "interno"},
]

NOTA_JSON = "Todo comando acepta --json: la salida es un objeto JSON; los errores salen como {\"ok\": false, \"error\": \"…\"} con código 1."

SKILL = """---
name: alma
description: Cómo usar el comando `alma` desde un agente: memoria, revisión cruzada, cuentas, reglas y consultar a otros agentes. Léela antes de correr `alma`.
---

# alma para agentes

Eres un agente de alma. `alma` es el comando que maneja tu alma (SOUL.md), tu memoria, tus reglas y tus
cuentas, en Claude o en Codex. Tu nombre de agente está en la variable ALMA_AGENTE y tu motor en ALMA_MOTOR.

## Lo que sí haces
- **Recordar al instante** lo durable que diga la persona (preferencias, datos, decisiones, correcciones):
  `alma remember $ALMA_AGENTE --name <slug> --description "<una línea>" --type <usuario|preferencia|dato|decision|correccion> --quote "<sus palabras>" <<'EOF'` + cuerpo + `EOF`.
  Mismo `--name` para actualizar. `alma forget $ALMA_AGENTE <slug>` si te lo piden.
- **Revisión cruzada** antes de entregar algo importante: `alma review $ALMA_AGENTE archivo.md` (o por stdin).
- **Consultar** tu configuración y límites: `alma $ALMA_AGENTE config get`, `alma $ALMA_AGENTE rules`,
  `alma $ALMA_AGENTE pass`, `alma models`, `alma memory $ALMA_AGENTE`, `alma jobs ls $ALMA_AGENTE`, `alma commands`.
- **Cuentas**: usa `gog` como siempre; alma ya puso tu pase. Elige la cuenta con `-a`.

## Lo que no haces (los hooks lo bloquean)
- Darte un GO (`alma go`), cambiar tu motor, modelo, cuenta, esfuerzo, config, reglas o jobs, dar o quitar cuentas,
  crear agentes, escribirle a otro agente (`alma <otro> send`) o tocar la bóveda (`_cuentas`), el Llavero o los tokens.
- Si necesitas uno de esos cambios, pídelo con un bloque `PENDIENTE:` y pon el comando exacto, entre comillas
  invertidas, en la opción Sí. Cuando la persona responde «sí», Alma lo corre y te dice qué devolvió.

## Referencia
{tabla}

""" + NOTA_JSON + "\n"


def tabla(solo=None) -> str:
    filas = []
    for c in COMANDOS:
        if solo and c["quien"] not in solo:
            continue
        args = " ".join(f"[{a}]" if not a.startswith("(") else a for a in c["args"])
        marca = " _(solo la persona)_" if c["quien"] == "persona" else ""
        filas.append(f"- `{c['uso']}`{(' ' + args) if args else ''} — {c['desc']}{marca}")
    return "\n".join(filas)


def skill() -> str:
    return SKILL.replace("{tabla}", tabla(solo=("todos", "persona")))
