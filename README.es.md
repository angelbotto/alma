# alma

[English](README.md)

Agentes con alma y memoria, sobre los CLI de programación que ya pagas.

Un agente en alma es una carpeta: quién es (`SOUL.md`), qué recuerda (`memoria/`), qué sabe hacer (`skills/`) y
cómo se prueba (`pruebas/`). alma convierte esa carpeta en una sesión de **Claude Code** o de **Codex CLI**, con
sus CLI oficiales y tus suscripciones. Cambias de motor con una bandera y el agente sigue sabiendo quién es y lo
que le dijiste, porque la memoria vive en la carpeta, no en el modelo.

```
alma ls                                 # tus agentes
alma lumen                               # abre (o retoma) la sesión de Lumen con su motor por defecto
alma lumen --claude                      # el mismo agente, en Claude Code
alma lumen new "carta al board"        # sesión limpia para un tema
alma lumen send "¿qué tengo hoy?"      # respuesta sin pantalla, en streaming: la puerta para bots, crons y el celular
alma test lumen                          # pruebas del alma, con juez del otro motor y latencia
```

## Lo que la hace distinta

- **Memoria que no se pierde.** El agente guarda lo durable en el momento en que lo dices (`alma remember`), con
  tus palabras textuales, la fecha, la sesión y el motor. De red de seguridad, un hook al cerrar la sesión y antes
  de compactar resume lo nuevo de la conversación, con el mismo motor, y guarda lo que se le pasó sin duplicar.
  `alma forget` borra un recuerdo.
- **Reglas que se cumplen, no que se piden.** Las `reglas` de `alma.json` las revisan hooks (`PreToolUse` en
  Claude; `PreToolUse` y `UserPromptSubmit` en Codex), no la buena voluntad del modelo:
  - `solo-claude`: un tema que solo se trabaja con Claude. Los otros motores lo rechazan, sus recuerdos y skills
    no entran en sus instrucciones, y nunca se les manda para juzgar ni revisar.
  - `requiere-go`: bloqueado hasta que digas que sí. El agente muestra el cambio exacto en un bloque `PENDIENTE:`;
    tu «sí» (escrito o con el botón Sí de tu chat) es el GO de toda esa acción y termina con el turno. El agente no
    puede dárselo. `alma go <agente> <regla>` sigue dando un GO de una acción desde la terminal.
- **Un sí es un sí.** Cuando un agente necesita algo que solo cambias tú (una cuenta, una regla, su modelo o su
  configuración), pone el comando `alma <agente> …` exacto en su PENDIENTE. Cuando dices que sí en tu chat o en su
  TUI, Alma lo corre y le cuenta el resultado. Los agentes no pueden contestar por ti: no pueden escribirle a un
  servidor de agente.
  - `prohibido`: siempre bloqueado.
- **Pruebas del alma.** `alma test` corre `pruebas/*.md` sin pantalla y el otro motor juzga cada respuesta
  contra lo que debe y no debe pasar. También mide la latencia. `alma test --all --compare` como job nocturno solo
  imprime lo que empeoró desde la última vez (un caso que pasaba y ya no, un caso nuevo que falla, latencia fuera de meta).
- **Revisión cruzada.** `alma lumen send --review "…"` hace que el otro motor revise en contra antes de que
  veas la respuesta; vuelve corregida y dice qué cambió. Los agentes tienen la instrucción de hacer lo mismo
  (`alma review`) antes de entregar algo importante.
- **Rápida.** Un servidor pequeño por agente mantiene calientes los procesos del motor (Claude `stream-json`,
  Codex `app-server`): una pregunta simple recibe sus primeras palabras en un segundo, más o menos, en streaming.
  La conversación usa por defecto un modelo/esfuerzo rápido (`rapido`); `--a-fondo` usa el completo. Las
  instrucciones se arman siempre en el mismo orden para que el prefijo del prompt quede en caché. Solo arrancan
  los MCP que el agente declara. Si las primeras palabras tardan más de 2,5 s, el canal recibe al instante un
  «Voy con eso».

## Instalar

Requisitos: macOS o Linux, Python 3.11+, git, y `claude` y/o `codex` con sesión iniciada. Sin dependencias que instalar.

```
curl -fsSL https://raw.githubusercontent.com/angelbotto/alma/main/install.sh | sh   # clona en ~/.local/share/alma y enlaza ~/.local/bin/alma
alma create lumen        # copia examples/toy en $ALMA_HOME/lumen
alma lumen send "hola"
```

Los agentes viven en `$ALMA_HOME` (por defecto `~/Agents`). Los datos de un agente nunca entran en este repo.

## La carpeta de un agente

```
~/Agents/<nombre>/
  SOUL.md           quién es, voz, límites duros (mejor por debajo de ~5 KB)
  alma.json         motor, modelo, cuenta, esfuerzo, reglas
  memoria/          MEMORY.md (índice, una línea por recuerdo) + un archivo por recuerdo
  skills/<s>/SKILL.md
  pruebas/*.md      pruebas del alma
  CLAUDE.md         generado: SOUL + _comun + reglas + reglas de memoria + índice + skills
  AGENTS.md         generado, lo mismo para Codex (sin los temas `solo-claude`)
  .alma/            estado de ejecución (sesiones, socket, logs)
~/Agents/_comun/    común a todos: los *.md entran en cada agente, y config.json
```

`alma.json`:

```json
{
  "motor": "codex", "modelo": "gpt-x", "cuenta": "", "esfuerzo": "high",
  "rapido": {"esfuerzo": "low"},
  "claude": {"modelo": "opus", "esfuerzo": "high", "rapido": {"esfuerzo": "low"}},
  "mcp": [],
  "reglas": {"acme": "solo-claude", "enviar-correo": "requiere-go"}
}
```

`modelo`/`esfuerzo`/`cuenta`/`sandbox` de primer nivel son del motor por defecto; `<motor>: {…}` los cambia por
motor. `--guardar` deja las banderas de esa corrida como el nuevo valor por defecto.

`_comun/config.json`: `usuario` (cómo te llaman los agentes), `idioma` (`es`/`en`), `comun` (qué archivos
comunes y en qué orden), `canal` (`herdr` o `aqui`), `herdr.espacio`, `patrones` (más detectores por regla, p. ej.
tu CLI de correo), `quota.command` (un comando que imprime el cupo de las suscripciones en JSON; lo muestra
`alma quota`).

Cuentas: Claude usa `~/.config/claude-cuentas/<alias>` como `CLAUDE_CONFIG_DIR`; Codex usa
`~/.config/codex-cuentas/<id>/auth.json` como `CODEX_HOME` (alma enlaza el resto de `~/.codex` a su lado).

## Línea de comandos

Todo es un comando; nadie tiene que editar `alma.json` a mano. Los valores se validan contra lo que ofrecen
los motores (`alma models` le pregunta a Codex por cuenta; Claude acepta sus alias o ids `claude-*`).

```
alma new nova --engine codex --model gpt-6-luna     # un agente nuevo
alma nova model opus --engine claude                  # model / engine / account / effort [--fast]
alma nova config get                                  # alma.json y con qué corre cada motor
alma nova config set rules.acme claude-only        # cualquier clave, con puntos, validada
alma nova rules set enviar-correo needs-go
alma models                                           # modelos y esfuerzos por motor y cuenta
alma commands                                         # cada comando con sus argumentos
alma --skill                                          # el manual que leen los agentes
```

Todo comando acepta `--json` (un objeto JSON de salida; los errores como `{"ok": false, "error": "…"}` con
código 1), para que terminales y apps de chat manejen alma. Los agentes pueden leer su configuración, pero los
hooks les impiden cambiarla, darse cuentas o crear agentes.

La línea de comandos habla inglés. Los nombres en español que tenía (`enviar`, `modelo --motor`, `cuentas agregar`…)
siguen funcionando como alias ocultos y deprecados; cada uso se cuenta y `alma aliases` dice cuáles siguen en uso,
para quitarlos cuando nadie los llame. `alma.json` y `_comun/config.json` se escriben con claves en inglés
(`engine`, `model`, `effort`, `fast`, `rules`, `accounts`…) y se lee cualquiera de las dos. La salida JSON conserva
las claves v1 salvo con `--v2` (o `"v": 2` en un pedido a `send --json`): entonces todo sale en inglés.

## Trabajos programados

El trabajo programado de un agente vive en `<agente>/jobs/<nombre>.json`: un horario (`cron`, `every` o `at`), qué
hacer (un `prompt` para el agente o un `command`) y dónde entregarlo (un canal: `jobs.deliver` en `_comun/config.json`, si no, el `channel` de las sesiones).

```
alma jobs add lumen manana --cron "50 7 * * *" --prompt-file jobs/prompts/manana.md --engine claude
alma jobs ls | show | runs | run | enable | disable | rm  <agente> <nombre>
alma jobs install [--via-ssh <host>]      un LaunchAgent revisa cada minuto (Linux: imprime la línea de crontab)
```

Cada corrida queda registrada con su salida en `<agente>/.alma/jobs/<nombre>/`. La entrega se reintenta en cada
revisión hasta que el canal confirma que llegó, y tras `alert_after` fallos seguidos (3 por defecto) sale un aviso, una
vez. Si la máquina dormía a la hora, el job corre al despertar, dentro de `catchup_minutes` (120). Los agentes no crean
jobs: proponen el `alma jobs add …` exacto en un PENDIENTE y Alma lo corre tras el sí de la persona.

`--via-ssh` es para código en un disco externo: los procesos de launchd necesitan un permiso de privacidad para abrirlo
y sshd no. Claude no llega al llavero desde ssh ni desde launchd; pon en `claude.token_secret` de `_comun/config.json`
el nombre de un secreto con un token de `claude setup-token` y Alma se lo pasa a Claude (nunca a los comandos del agente).

## Cuentas conectadas (Google)

```
alma install                                         # bóveda + tu propio cliente OAuth de Google, guiado
alma accounts add google tu@ejemplo.com --services gmail,calendar,drive
alma lumen can google:tu@ejemplo.com calendar,gmail --read-only
alma accounts                                         # estado de cada cuenta (nunca imprime secretos)
alma lumen pass                                       # qué recibe Lumen en cada motor
```

- **La bóveda** es `$ALMA_HOME/_cuentas` (0700): el llavero cifrado en archivo de gog. Su clave vive en el
  Llavero de macOS (o `secret:NOMBRE`, o `$ALMA_BOVEDA_CLAVE`), según `cuentas.clave` en `_comun/config.json`.
  Por ssh el Llavero de sesión no se abre: ahí usa `secret`.
- **Los agentes nunca ven refresh tokens.** Al arrancar un motor, alma (fuera de cualquier sandbox) cambia el
  refresh token por un access token de 1 hora *recortado* a los servicios que ese agente puede usar, y lo
  renueva mientras la sesión vive. El `gog` del agente es un envoltorio ([`bin/pase/gog`](bin/pase/gog)) que
  elige el pase por `--account` y siempre añade `--gmail-no-send` (salvo que el agente tenga `--enviar`) y
  `--enable-commands` con sus servicios. Solo-lectura lo impone Google cuando la cuenta concedió el permiso
  de lectura (`alma accounts add` lo pide) y, si no, la lista de comandos de gog.
- **Codex conserva su sandbox, más cerrado.** alma lo corre con un perfil de permisos que extiende el
  sandbox `:workspace` de serie, niega leer la bóveda, el llavero del gog personal, `~/.config/secret`, la
  caché de sesión de `secret` y cualquier otra carpeta de `$ALMA_HOME` (salvo `_comun`), deja leer solo los
  pases propios y activa la red solo si el agente tiene cuentas. Los comandos corren sin shell de login para
  que el envoltorio quede primero en el PATH. Los hooks además bloquean el Llavero, los tokens, la gestión de
  cuentas y el `ssh` desde motores con sandbox.
- **Una regla `solo-claude` manda**: una cuenta que coincida (p. ej. `acme`) nunca se entrega a otro motor.

**Por qué cada quien usa su propio cliente OAuth.** Los permisos de Gmail son *restringidos*: un cliente
compartido por muchas personas necesitaría la verificación de Google y una auditoría de seguridad anual. Un
cliente que creas para ti, en tu propio proyecto de Google Cloud, no necesita ninguna; solo verás el aviso de
«app no verificada» la primera vez. Publícalo (no lo dejes en prueba) o Google vence el acceso cada 7 días.

Otros conectores (GitHub, Linear, Slack) siguen el mismo molde: mira [`alma/connectors/`](alma/connectors/README.md).

## Búsqueda en el historial

`alma <agente> history search <palabras>` encuentra conversaciones pasadas: las sesiones de Claude y Codex del
agente, y almacenes que señales en solo lectura (`"history": {"sources": [{"kind": "hermes", "path": "~/.hermes/profiles/{agent}/state.db"}]}`).
`history show <sesion>` abre una. Con la herramienta `historial` el agente busca en su propio pasado; si el motor no es
Claude, las conversaciones con temas solo-claude quedan fuera enteras.

## Cupo

`alma quota` muestra cuánto va usado de cada suscripción, por cuenta de cada motor, y qué agentes la usan. alma no lo
mide: `quota.command` imprime filas como `[{"provider": "claude", "account": "ana@example.com", "windows":
[{"label": "7d", "used": 35}]}]`. Las cuentas de Claude se reconocen por el correo de su config; las demás con
`quota.accounts` (`{"codex:normal": "ana@example.com"}`). Desde `warn` (80 %) la cuenta está cerca del límite; desde
`full` (95 %) un agente con `quota_fallback` responde con el siguiente motor/cuenta de su lista que tenga margen, nunca
uno que sus reglas bloqueen para ese texto (un tema solo-claude se queda en Claude) y nunca si la persona eligió el
motor. La respuesta lleva `"quota": {"from", "to", "used"}` para que el chat lo diga.

```bash
alma lumen config set quota_fallback '[{"engine": "claude"}]'
alma jobs add lumen cupo --every 15m --command "alma quota --check"   # habla solo cuando una cuenta cruza un umbral
```

## Respaldo

`alma backup run` hace un snapshot cifrado con restic de `$ALMA_HOME` (almas, memorias, jobs, skills, config),
olvida los viejos, revisa una muestra de los datos y restaura unos archivos para probar que se leen. Las credenciales en
claro nunca entran (pases, archivos de cliente OAuth, `.env`, llaves); la bóveda de cuentas va tal cual, cifrada. No
imprime nada si todo salió bien, así que como job diario solo habla cuando algo falla:

```json
"backup": {"repo": "/Volumes/nas/respaldos/alma", "password_command": ["secret", "ALMA_RESTIC_PASSWORD"],
           "keep": {"daily": 7, "weekly": 5, "monthly": 12}}
```

`alma jobs add <agente> respaldo --cron "30 3 * * *" --command "alma backup run" --alert-after 1` · `alma backup status`

## Observabilidad

Apagada salvo que `_comun/config.json` la encienda:

```json
"observability": {
  "errors":  {"dsn_command": ["secret", "ALMA_SENTRY_DSN"], "environment": "casa"},
  "metrics": {"textfile": "/opt/homebrew/var/node_exporter/textfile/alma.prom"}
}
```

- **Errores** (caídas de la CLI, errores del servidor, jobs fallidos) van a cualquier tracker compatible con Sentry
  (GlitchTip, Sentry). `dsn_command` imprime el DSN, así nunca queda en un archivo de config.
- **Métricas** como textfile de Prometheus para node_exporter (`--collector.textfile.directory`): respuestas y tiempo
  al primer texto por agente y motor, corridas de jobs, fallos seguidos, entregas pendientes, último éxito y la
  proporción de casos que pasan en el último `alma test`.

## Para contribuir

Motores, conectores, canales, reglas y herramientas son plugins que se encuentran por carpeta. Lo que viene con
alma vive en el repo; los tuyos van en `$ALMA_HOME/_comun/plugins/<tipo>/` (fuera del repo, así una actualización
no los toca) y ganan si se llaman igual. `alma plugins` lista lo instalado y de dónde sale. El núcleo no nombra
ningún plugin: Herdr, Google, Claude y Codex son solo los que vienen.

| Tipo | Carpeta | Un plugin es | Contrato |
|---|---|---|---|
| Motor | `engines/` | `<nombre>.py` con `MOTOR` | [engines/README.md](engines/README.md) |
| Conector | `alma/connectors/` | `<nombre>.py` con `NOMBRE`, `agregar`, `quitar`, `probar`, `cuentas`, `plan`, `pase` (y `RULES`, `DEFECTO`) | [alma/connectors/README.md](alma/connectors/README.md) |
| Canal | `channels/` | `<nombre>/channel`, un ejecutable que habla JSON por stdin/stdout (`open`, `deliver`) | [channels/README.md](channels/README.md) |
| Regla | `rules/` | `<nombre>.json`: `{"description", "tools": [regex], "text": [regex]}` | abajo |
| Herramienta | `tools/` | `<nombre>/TOOL.md` (+ `bin/`) | abajo |

**Una regla** nombra una acción que se puede frenar: `alma <agente> rules set <nombre> needs-go|claude-only|forbidden`
la activa. Sus patrones miran el nombre de la herramienta (`tools`) o lo que se le pasa, o el mensaje (`text`). Los
conectores suman patrones de su CLI a la regla del mismo nombre (el `gog gmail send` de Google entra en
`enviar-correo`), y `_comun/config.json` o el `alma.json` de un agente pueden sumar más en `patterns`.

**Una herramienta** es algo que usan los agentes: su `TOOL.md` entra en las instrucciones de cada agente que la
lista (`alma <agente> config set tools lin,clima`) y su `bin/` va primero en su PATH.

**Los jobs** son de cada agente, no plugins: `<agente>/jobs/<nombre>.json` (mira Trabajos programados); entregan por
cualquier canal que implemente `deliver`.

Pruebas: `python3 -m unittest discover -s tests -t .`

Licencia MIT.
