# Engines

An engine adapter is a Python module here (or in `$ALMA_HOME/_comun/plugins/engines/`) that exposes `MOTOR`, an
instance of `base.Motor`. Dropping the file in is enough: `alma plugins` lists it. It is the only place that knows how
a CLI is launched.

| Method | What it must do |
|---|---|
| `archivo` | Name of the instructions file the CLI reads from its working directory (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`…). The generator writes one per distinct name. |
| `interactivo(ag, op, estado, tema)` | Return `(argv, env)` for the full-screen CLI in `ag.dir`. Resume the previous session when `estado` says there is one; store what you need in `estado` (it is persisted). |
| `sesion(ag, op, estado, clave)` | Return a `Sesion`: one long-lived process that answers many messages. `enviar(texto, al_trozo, esfuerzo)` calls `al_trozo(chunk)` as text streams and returns the final text. Expose `id` and `transcript` (a file path). |
| `una_vez(prompt, op)` | One headless answer with no tools and no agent context (used by the judge, the reviewer and the memory summarizer). |
| `leer_transcript(path)` | `[(role, text)]` of the human-visible conversation, for the memory summarizer. |
| `cuenta_ok(op)` | Whether the account in `op.cuenta` exists on this machine. |

Set `esfuerzo_por_mensaje = True` / `modelo_por_mensaje = True` if the engine can change reasoning effort / model per
message (then one warm session, one conversation, serves both speeds).

Every launch must:

- run in `ag.dir` with the environment from `base.entorno()` (`ALMA_AGENTE`, `ALMA_MOTOR`, `ALMA_SESION`,
  `ALMA_EFIMERA` for test sessions);
- install alma's hooks: `alma hook rules --engine <name>` before each tool call (exit code 2 + stderr = blocked) and
  on user prompts if the CLI supports it; `alma hook memory --engine <name>` at session end and before compaction
  (stdin carries `transcript_path` and `session_id`). If the CLI has no hooks, say so in the module docstring:
  the warm server still runs the summarizer when it closes a session;
- start only the MCP servers in `op.mcp`.
