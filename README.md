# alma

[Español](README.es.md)

Agents with a soul and a memory, running on the coding CLIs you already pay for.

An agent in alma is a folder: who it is (`SOUL.md`), what it remembers (`memoria/`), what it knows how to do
(`skills/`) and how it is tested (`pruebas/`). alma turns that folder into a session of **Claude Code** or
**Codex CLI**, through their official CLIs and your own subscriptions. Change the engine with one flag; the agent
still knows who it is and what you told it, because the memory lives in the folder, not in the model.

```
alma ls                              # your agents
alma lumen                            # open (or resume) Lumen's session, default engine
alma lumen --claude                   # same agent, Claude Code
alma lumen new "board letter"          # a clean session for one topic
alma lumen send "what's on today?"  # headless answer, streamed; the door for bots, crons, phones
alma test lumen                       # soul tests, judged by the other engine, with latency
```

## What makes it different

- **Memory that is not lost.** The agent saves durable things the moment you say them (`alma remember`), with
  your exact words, date, session and engine. As a safety net, a hook at session end and before compaction
  summarizes the new part of the conversation, with the same engine, and saves what was missed without
  duplicating. `alma forget` removes a memory.
- **Rules that are enforced, not requested.** `reglas` in `alma.json` are checked by hooks (Claude
  `PreToolUse`; Codex `PreToolUse` and `UserPromptSubmit`), not by asking the model nicely:
  - `solo-claude`: a topic that may only be handled by Claude. Other engines refuse it, its memories and skills
    are left out of their instructions, and it is never sent to them to judge or review.
  - `requiere-go`: blocked until you say yes. The agent shows the exact change in a `PENDIENTE:` block; your «sí»
    (typed, or the Sí button of your chat) is the GO for that whole action, and it ends with the turn. The agent
    cannot grant it. `alma go <agent> <rule>` still grants one action from the terminal.
- **A yes is a yes.** When an agent needs something only you can change (an account, a rule, its model or config),
  it puts the exact `alma <agent> …` command in its PENDIENTE. When you say yes in your chat or its TUI, Alma runs
  it and tells the agent the result. Agents cannot answer for you: they may not write to an agent server.
  - `prohibido`: always blocked.
- **Soul tests.** `alma test` runs `pruebas/*.md` headless and the other engine judges each answer against what
  must and must not happen. It also reports latency. `alma test --all --compare` as a nightly job prints only what
  got worse since the last run (a case that passed and now fails, a new failing case, warm latency off its goal).
- **Cross review.** `alma lumen send --review "..."` makes the other engine review the answer adversarially
  before you see it; the answer comes back corrected, saying what changed. Agents are told to do the same
  (`alma review`) before delivering anything important.
- **Fast.** One small server per agent keeps engine processes warm (Claude `stream-json`, Codex
  `app-server`), so a simple question gets its first words in about a second, streamed. Conversation runs on a
  fast model/effort by default (`rapido`), `--a-fondo` uses the full one. Instructions are assembled in a fixed
  order so the prompt prefix stays cached. Only the MCP servers the agent lists are started. If the first words
  take more than 2.5 s, the channel gets an immediate "on it" acknowledgement.

## Install

Requirements: macOS or Linux, Python 3.11+, git, and `claude` and/or `codex` logged in. No dependencies to install.

```
curl -fsSL https://raw.githubusercontent.com/angelbotto/alma/main/install.sh | sh   # clones into ~/.local/share/alma, links ~/.local/bin/alma
alma create lumen        # copies examples/toy into $ALMA_HOME/lumen
alma lumen send "hi"
```

Agents live in `$ALMA_HOME` (default `~/Agents`). Agent data never goes in this repository.

## An agent's folder

```
~/Agents/<name>/
  SOUL.md           who it is, voice, hard limits (keep it under ~5 KB)
  alma.json         engine, model, account, effort, rules
  memoria/          MEMORY.md (index, one line per memory) + one file per memory
  skills/<s>/SKILL.md
  pruebas/*.md      soul tests
  CLAUDE.md         generated: SOUL + _comun + rules + memory rules + memory index + skills
  AGENTS.md         generated, the same for Codex (minus `solo-claude` topics)
  .alma/            runtime state (sessions, socket, logs)
~/Agents/_comun/    shared by every agent: *.md included in every agent, config.json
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

Top-level `modelo`/`esfuerzo`/`cuenta`/`sandbox` apply to the default engine; `<engine>: {…}` overrides per engine.
`--guardar` stores the flags of a run as the new default.

`_comun/config.json`: `usuario` (how agents call you), `idioma` (`es`/`en`), `comun` (which shared files, in
order), `canal` (`herdr` or `aqui`), `herdr.espacio`, `patrones` (extra matchers per rule, e.g. your mail CLI),
`quota.command` (a command that prints subscription headroom as JSON; shown by `alma quota`).

Accounts: Claude uses `~/.config/claude-cuentas/<alias>` as `CLAUDE_CONFIG_DIR`; Codex uses
`~/.config/codex-cuentas/<id>/auth.json` as `CODEX_HOME` (alma links the rest of `~/.codex` next to it).

## Command line

Everything is a command; nobody needs to edit `alma.json` by hand. Values are validated against what the
engines actually offer (`alma models` asks Codex per account; Claude takes its aliases or `claude-*` ids).

```
alma new nova --engine codex --model gpt-6-luna     # a new agent
alma nova model opus --engine claude                  # model / engine / account / effort [--fast]
alma nova config get                                  # alma.json plus what each engine runs with
alma nova config set rules.acme claude-only        # any key, dot paths, validated
alma nova rules set enviar-correo needs-go
alma models                                           # models and efforts per engine and account
alma commands                                         # every command with its arguments
alma --skill                                          # the manual agents read
```

Every command takes `--json` (one JSON object out; errors as `{"ok": false, "error": "…"}` with exit 1), so
terminals and chat apps can drive alma. Agents may read their settings but hooks stop them from changing
them, granting accounts or creating agents.

The CLI speaks English. The Spanish names it had (`enviar`, `modelo --motor`, `cuentas agregar`…) still work as
hidden, deprecated aliases; each use is counted, and `alma aliases` lists the ones still in use, so they can be
dropped once nothing calls them. `alma.json` and `_comun/config.json` are written with English keys (`engine`,
`model`, `effort`, `fast`, `rules`, `accounts`…) and either spelling is read. JSON output keeps its v1 keys unless
you pass `--v2` (or `"v": 2` in a `send --json` request): then every key is English too.

## Background jobs

An agent's scheduled work lives in `<agent>/jobs/<name>.json`: a schedule (`cron`, `every` or `at`), what to do (a
`prompt` for the agent or a `command`) and where to deliver it (a channel: `jobs.deliver` in `_comun/config.json`, else the session `channel`).

```
alma jobs add lumen morning --cron "50 7 * * *" --prompt-file jobs/prompts/morning.md --engine claude
alma jobs ls | show | runs | run | enable | disable | rm  <agent> <name>
alma jobs install [--via-ssh <host>]      one LaunchAgent ticks every minute (Linux: it prints the crontab line)
```

Every run is logged with its output in `<agent>/.alma/jobs/<name>/`. Delivery is retried on each tick until the
channel confirms it, and after `alert_after` failures in a row (3 by default) an alert goes out once. A job that
missed its time while the machine slept runs when it wakes, within `catchup_minutes` (120). Agents don't create
jobs: they propose the exact `alma jobs add …` in a PENDIENTE and Alma runs it after the person's yes.

`--via-ssh` is for code on an external volume: launchd processes need a privacy prompt to open it and sshd doesn't.
Claude can't reach the login keychain from ssh or launchd; set `claude.token_secret` in `_comun/config.json` to the
name of a secret holding a `claude setup-token` token and Alma passes it to Claude (never to the agent's commands).

## Connected accounts (Google)

```
alma install                                         # vault + your own Google OAuth client, guided
alma accounts add google you@example.com --services gmail,calendar,drive
alma lumen can google:you@example.com calendar,gmail --read-only
alma accounts                                         # state of every account (never prints secrets)
alma lumen pass                                       # what Lumen gets on each engine
```

- **The vault** is `$ALMA_HOME/_cuentas` (0700): gog's encrypted file keyring. Its key lives in the macOS
  Keychain (or `secret:NAME`, or `$ALMA_BOVEDA_CLAVE`), set with `cuentas.clave` in `_comun/config.json`.
  Over ssh the login Keychain does not open: use `secret` there.
- **Agents never see refresh tokens.** When an engine starts, alma (outside any sandbox) trades the refresh
  token for a 1-hour access token *downscoped* to the services that agent may use, and renews it while the
  session lives. The agent's `gog` is a wrapper ([`bin/pase/gog`](bin/pase/gog)) that picks the pass by
  `--account` and always adds `--gmail-no-send` (unless the agent was given `--enviar`) and
  `--enable-commands` for its services. Read-only is enforced by Google when the account granted the
  read-only scope (`alma accounts add` asks for it), and by gog's command allowlist otherwise.
- **Codex keeps its sandbox, tighter.** alma runs it under a permission profile that extends the stock
  `:workspace` sandbox, denies reads of the vault, the person's own gog keyring, `~/.config/secret`, the
  `secret` session cache and every other folder in `$ALMA_HOME` (except `_comun`), lets the agent read only
  its own passes, and turns the network on only when the agent has accounts. Commands run without a login
  shell so the wrapper stays first in PATH. Hooks also block the Keychain, raw tokens, account management
  and `ssh` from sandboxed engines.
- **A `solo-claude` rule wins**: an account matching it (e.g. `acme`) is never handed to another engine.

**Why everyone uses their own OAuth client.** Gmail scopes are *restricted*: a client shared by many people
would need Google's verification plus a yearly security assessment. A client you create for yourself, in
your own Google Cloud project, needs neither; you only see an “unverified app” notice the first time.
Publish it (don't leave it in testing) or Google expires the access every 7 days.

Other connectors (GitHub, Linear, Slack) follow the same mold: see [`alma/connectors/`](alma/connectors/README.md).

## History search

`alma <agent> history search <words>` finds past conversations: the agent's Claude and Codex sessions, plus stores
you point to read-only (`"history": {"sources": [{"kind": "hermes", "path": "~/.hermes/profiles/{agent}/state.db"}]}`).
`history show <session>` reads one. With the `historial` tool an agent searches its own past; when the engine is not
Claude, conversations that touch a claude-only topic are left out whole.

## Quota

`alma quota` shows how much of each subscription is used, per engine account, and which agents use it. alma does not
measure it: `quota.command` prints rows like `[{"provider": "claude", "account": "ana@example.com", "windows":
[{"label": "7d", "used": 35}]}]`. Claude accounts are matched by the e-mail in their config, others through
`quota.accounts` (`{"codex:normal": "ana@example.com"}`). From `warn` (80 %) an account is near its limit; from `full`
(95 %) an agent with `quota_fallback` answers with the next engine/account on its list that has room, never one its
rules block for that text (a claude-only topic stays on Claude) and never when the person named the engine. The
answer carries `"quota": {"from", "to", "used"}` so the chat can say so.

```bash
alma lumen config set quota_fallback '[{"engine": "claude"}]'
alma jobs add lumen quota --every 15m --command "alma quota --check"   # speaks only when an account crosses a threshold
```

## Backup

`alma backup run` makes an encrypted restic snapshot of `$ALMA_HOME` (souls, memories, jobs, skills, config),
forgets old ones, checks a sample of the data and restores a few files to prove they read back. Credentials in plain
text never go in (passes, OAuth client files, `.env`, keys); the account vault goes as it is, encrypted. It prints
nothing when all is well, so as a daily job it only speaks when something fails:

```json
"backup": {"repo": "/Volumes/nas/backups/alma", "password_command": ["secret", "ALMA_RESTIC_PASSWORD"],
           "keep": {"daily": 7, "weekly": 5, "monthly": 12}}
```

`alma jobs add <agent> backup --cron "30 3 * * *" --command "alma backup run" --alert-after 1` · `alma backup status`

## Observability

Off unless `_comun/config.json` turns it on:

```json
"observability": {
  "errors":  {"dsn_command": ["secret", "ALMA_SENTRY_DSN"], "environment": "home"},
  "metrics": {"textfile": "/opt/homebrew/var/node_exporter/textfile/alma.prom"}
}
```

- **Errors** (CLI crashes, server errors, failed jobs) go to any Sentry-compatible tracker (GlitchTip, Sentry).
  `dsn_command` prints the DSN, so it never sits in a config file.
- **Metrics** are written as a Prometheus textfile for node_exporter (`--collector.textfile.directory`): answers
  and time to first text per agent and engine, job runs, consecutive failures, pending deliveries, last success,
  and the pass ratio of the last `alma test`.

## Extending

Engines, connectors, channels, rules and tools are plugins found by folder. What ships lives in the repo; yours go
in `$ALMA_HOME/_comun/plugins/<kind>/` (outside the repo, so updates never touch them) and win on a name clash.
`alma plugins` lists what is installed and from where. The core never names a specific plugin: Herdr, Google,
Claude and Codex are only the ones that ship.

| Kind | Folder | A plugin is | Contract |
|---|---|---|---|
| Engine | `engines/` | `<name>.py` exposing `MOTOR` | [engines/README.md](engines/README.md) |
| Connector | `alma/connectors/` | `<name>.py` with `NOMBRE`, `agregar`, `quitar`, `probar`, `cuentas`, `plan`, `pase` (and `RULES`, `DEFECTO`) | [alma/connectors/README.md](alma/connectors/README.md) |
| Channel | `channels/` | `<name>/channel`, an executable speaking JSON on stdin/stdout (`open`, `deliver`) | [channels/README.md](channels/README.md) |
| Rule | `rules/` | `<name>.json`: `{"description", "tools": [regex], "text": [regex]}` | below |
| Tool | `tools/` | `<name>/TOOL.md` (+ `bin/`) | below |

**A rule** names an action that can be gated: `alma <agent> rules set <name> needs-go|claude-only|forbidden`
turns it on. Its patterns match the tool name (`tools`) or the tool input or prompt (`text`). Connectors add
patterns for their own CLI to a rule of the same name (Google's `gog gmail send` joins `enviar-correo`), and
`_comun/config.json` or an agent's `alma.json` can add more under `patterns`.

**A tool** is something agents use: its `TOOL.md` goes into the instructions of every agent that lists it
(`alma <agent> config set tools lin,clima`) and its `bin/` goes first in their PATH.

**Jobs** are per agent, not plugins: `<agent>/jobs/<name>.json` (see Background jobs); they deliver through any
channel that implements `deliver`.

Tests: `python3 -m unittest discover -s tests -t .`

MIT license.
