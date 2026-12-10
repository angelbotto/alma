# Channels

A channel is how a person reaches an agent. There are two kinds.

## Channel plugins: `channels/<name>/channel`

An executable (any language) in `channels/<name>/` or `$ALMA_HOME/_comun/plugins/channels/<name>/`. alma calls it
with one JSON object on stdin and reads one JSON object (the last line) from stdout. It implements the actions it
can and answers `{"ok": false, "error": "…"}` to the rest.

### `open`: the agent's full-screen session

```
in : {"action": "open", "agent": "lumen", "title": "lumen (claude)", "folder": "/home/me/Agents/lumen",
      "argv": ["/path/to/alma", "lumen", "--here", "--engine", "claude"]}
out: {"ok": true, "tab": "<id>", "resumed": false}
     {"ok": false, "error": "why"}
```

`argv` runs the session in place; the channel decides where (a tab, a pane, a tmux window). If a session with the
same `title` is already open, show it again (`"resumed": true`) instead of opening another. Pick the channel with
`channel` in `_comun/config.json` or `ALMA_CANAL`; `here` runs in the current terminal.

Included: `herdr` (one tab per session in a Herdr space; set `herdr.space`). It still accepts the v1 request
(`accion: abrir`, `agente`, `titulo`, `carpeta`).

### `deliver`: a message from a job

`{"action": "deliver", "agent": "lumen", "id": "<unique>", "kind": "job"|"alert", "job": "<name>", "title": "…",
"ok": true, "text": "…", "ui": {…}, "pendiente": {…}, "engine": "claude", "model": "opus"}` →
`{"ok": true, "duplicate": false}`. Answer `ok` only once the message is stored where the person reads it; the id
makes a retry harmless. Alma retries every minute until `ok` and alerts after repeated failures. The Herdr channel
appends to the chat thread on `herdr.chat_host` (default: this machine). Jobs deliver to `jobs.deliver`, else to
`channel`, unless they name one.

## Message channels (chat bridges, crons, phones)

They do not live here as code that alma calls: they call alma. Send one JSON object on stdin to
`alma <agent> enviar --json` and read JSON lines from stdout:

```
in : {"texto": "what's on today?", "tema": "principal", "motor": "", "revisar": false, "formato": "rico",
      "adjuntos": [{"nombre": "acta.pdf", "b64": "…"}]}
out: {"acuse": "Voy con eso…"}      first words are slow: tell the person you are on it
     {"aprobado": "…"}              the message was the person's yes to a PENDIENTE: what Alma ran for them
     {"delta": "Today you have"}     chunks as they stream (send or edit your message with them)
     {"final": "…", "sesion": "…", "motor": "codex", "ms_primer": 900, "ms_total": 2100,
      "ui": {…}, "pendiente": {…}, "avisos": ["…"]}
     {"error": "…"}
```

Each `tema` is its own conversation and stays warm while it is used. A bridge for Telegram, Slack or a
webhook is a loop that maps an incoming message to that call and the events back to the chat.

### Attachments (`"adjuntos"`)

`"adjuntos": [{"nombre": "acta.pdf", "tipo": "application/pdf", "b64": "…"}]` (or `"ruta": "/abs/path"` for a file on
the same machine). The engine really gets them: images as native images (HEIC/TIFF/BMP become JPEG), PDF as text
(a scanned one as images of its first pages), Word/RTF/ODT/HTML, Excel (cells per sheet), PowerPoint and text files as
text, audio as a local whisper.cpp transcript and video as transcript plus key frames. Up to 8 files, 25 MB each and
60 MB in all; over that, `error`. Files are kept 30 days in `<agent>/.alma/adjuntos/`, never in the repo. What a
document says counts for the rules: a solo-claude topic inside a PDF moves the request to Claude like the text would.
While converting, `acuse` says so («Transcribiendo «nota.m4a»…»). From a terminal: `alma <agent> enviar --adjunto f`.

### Rich answers (`"formato": "rico"`)

A chat that can draw more than text sends `"formato": "rico"`. The agent's session then gets
[`RICH-FORMAT.md`](RICH-FORMAT.md) once: markdown, an optional ```ui block (a json-render spec) and the PENDIENTE
format. `final` keeps the whole text and adds, when present:

- `ui`: the spec, already validated (known types, children that exist, at most 4 buttons that only reply text,
  charts with numeric data, `unit` and `source`). If it is not valid it is left out and `avisos` says why; the text
  reads on its own.
- `pendiente`: the agent's last PENDIENTE as `{"pregunta", "que_paso", "por_que", "opciones": [{"tipo":
  "si"|"espera"|"no"|"ver", "etiqueta", "efecto", "irreversible", "comandos", "responder"}]}`. Draw each option as a
  button that sends `responder` («Sí · Dar acceso») as the person's next message. That yes IS the GO: the agent acts
  in that turn without asking again, and if the option names person-only `alma <agent> …` commands (`comandos`),
  Alma runs them first and reports them in `aprobado`. Mark `irreversible` options («no se deshace»).
- `avisos`: why a ui block was dropped.

Chart props: `kind` (`bar`, `line`, `area`, `hbar`, `pie`), `title`, `unit`, `source: {title, href?}`, `note?`,
and `data: [{label, value}]` or `categories` + `series: [{name, values}]`.

## Jobs panel (for chat UIs)

Commands a chat runs (over ssh, like `send`) to show and drive an agent's scheduled jobs. All answer one JSON
object with `"v": 2`; errors are `{"ok": false, "error": "…"}` with exit code 1. Pausing, resuming and running are
the person's actions: an agent that tries them from its own session is blocked.

| Command | Answer |
|---|---|
| `alma --json jobs ls [<agent>]` | `{"v": 2, "installed": bool, "jobs": [{"agent", "name", "title", "schedule": {"cron"\|"every"\|"at"}, "schedule_text", "enabled", "kind": "prompt"\|"command", "engine", "deliver", "running", "next", "last_run", "last_ok", "consecutive_failures", "pending", "last_output_preview"}]}` |
| `alma --json jobs pause\|resume <agent> <job>` | `{"v": 2, "ok": true, "agent", "name", "enabled"}` |
| `alma --json jobs run <agent> <job> --detach` | `{"v": 2, "ok": true, "started": true, …}` at once; `{"ok": false, "running": true}` if it is already running. The result arrives in the chat through `deliver` and in `log` |
| `alma --json jobs log <agent> <job> [--limit 20]` | `{"v": 2, "agent", "name", "runs": [{"id", "slot", "manual", "ok", "engine", "model", "seconds", "delivered": true\|false\|null, "output_preview"}]}`, newest first. `delivered: null` = nothing to deliver |
| `alma --json jobs log <agent> <job> --run <id>` | `{"v": 2, "run": {…, "text": "full output"}}` |

Times are local ISO 8601 (`2026-12-10T07:50`). `next` is `null` for a paused job.

## What an agent remembers (for chat UIs)

| Command | Answer |
|---|---|
| `alma --json <agent> memory ls` | `{"v": 2, "agent", "memories": [{"name", "title", "description", "type", "date", "context", "claude_only", "edited", "source": {"quote", "session", "engine"}, "file"}]}` |
| `alma --json <agent> memory show <name>` | `{"v": 2, "agent", "memory": {…, "body"}}` |
| `alma --json <agent> memory edit <name> [--description D] [--title T] [--type T] [--context C] [--body TEXT \| --body -]` | `{"v": 2, "ok": true, "memory": {…}}`; `--body -` reads the new text from stdin |
| `alma --json <agent> memory forget <name>` | `{"v": 2, "ok": true\|false, "name"}` |

`source` is where the memory came from: the person's own words (`quote`), the session and the engine that saved it
(`hermes` for memories migrated from Hermes). An edit keeps the source and adds `edited: "<date> (persona)"`.
`claude_only: true` marks memories under a claude-only rule (Acme): show them, but say they only reach Claude.
