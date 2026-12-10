"""Claude Code adapter. Warm sessions use `claude -p --input-format stream-json --output-format stream-json`.

Accounts follow ~/.config/claude-cuentas/<alias> (CLAUDE_CONFIG_DIR), one config folder per logged-in account."""
import base64
import json
import os
import re
import shlex
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from alma import generate
from alma.config import BIN, Agente, Opciones, escribir, global_conf, leer_json

from .base import Motor, Sesion, comando_hook, correr, entorno, lineas_json

CUENTAS = Path("~/.config/claude-cuentas").expanduser()
ESFUERZOS = ("low", "medium", "high", "xhigh", "max")
MODELOS = [("opus", "Opus (último)"), ("sonnet", "Sonnet (último)"), ("haiku", "Haiku (último)"), ("fable", "Fable (último)"),
           ("claude-opus-5-5", "Claude Opus 5.5"), ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
           ("claude-haiku-5-5", "Claude Haiku 5.5"), ("claude-fable-5-2", "Claude Fable 5.2")]


def config_dir(op: Opciones):
    return str(CUENTAS / op.cuenta) if op.cuenta and op.cuenta != "normal" else None


def transcript_de(cwd: Path, sesion: str, op: Opciones) -> str:
    base = Path(config_dir(op) or Path.home() / ".claude")
    return str(base / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", str(cwd)) / f"{sesion}.jsonl")


SISTEMA = ("<command-", "<local-command", "<system-reminder", "<bash-", "<task-notification", "<user-prompt-submit-hook")


def limpiar(texto: str) -> str:
    """Drop system reminders and unwrap messages relayed by terminal multiplexers (<hc from=…>text</hc>)."""
    texto = re.sub(r"(?s)<system-reminder>.*?</system-reminder>", "", texto)
    return re.sub(r"</?hc\b[^>]*>", "", texto).strip()


class ClaudeSesion(Sesion):
    def __init__(self, argv, env, cwd, sesion, transcript):
        self.id, self.transcript = sesion, transcript
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1, env=env, cwd=cwd)

    def viva(self):
        return self.p.poll() is None

    def enviar(self, texto, al_trozo=None, esfuerzo="", modelo="", imagenes=()):
        contenido = [{"type": "text", "text": texto}]
        for i in imagenes:
            tipo = {".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}.get(Path(i).suffix.lower(), "image/jpeg")
            contenido.append({"type": "image", "source": {"type": "base64", "media_type": tipo, "data": base64.b64encode(Path(i).read_bytes()).decode()}})
        msg = {"type": "user", "message": {"role": "user", "content": contenido}}
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()
        partes = []
        for linea in self.p.stdout:
            try:
                e = json.loads(linea)
            except ValueError:
                continue
            if e.get("type") == "stream_event":
                ev = e.get("event") or {}
                if ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                    partes.append(ev["delta"]["text"])
                    if al_trozo:
                        al_trozo(ev["delta"]["text"])
                elif ev.get("type") == "message_start" and partes and al_trozo:
                    al_trozo("\n\n")
            elif e.get("type") == "result":
                if e.get("is_error"):
                    raise RuntimeError(f"claude: {(e.get('result') or e.get('subtype') or 'error')[:400]}")
                return e.get("result") or "".join(partes)
        raise RuntimeError("claude terminó sin responder")

    def cerrar(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            self.p.kill()


_TOKEN = {}


def token_desatendido() -> str:
    """Long-lived token (`claude setup-token`) for processes that can't reach the login keychain: ssh sessions,
    launchd. Read once per process from the secret named in `claude.token_secret` of _comun/config.json."""
    nombre = (global_conf().get("claude") or {}).get("token_secret")
    if not nombre:
        return ""
    if nombre not in _TOKEN:
        try:
            r = subprocess.run([str(Path.home() / ".local/bin/secret"), nombre], capture_output=True, text=True, timeout=30)
            _TOKEN[nombre] = r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            _TOKEN[nombre] = ""
    return _TOKEN[nombre]


class Claude(Motor):
    nombre = "claude"
    archivo = "CLAUDE.md"

    def ajustes(self, ag: Agente) -> str:
        hook = lambda accion: [{"hooks": [{"type": "command", "command": comando_hook(ag, "claude", accion), "timeout": 30}]}]
        settings = {
            "hooks": {
                "PreToolUse": [{"matcher": "*", "hooks": hook("reglas")[0]["hooks"]}],
                "UserPromptSubmit": hook("reglas"),
                "PreCompact": hook("memoria"),
                "SessionEnd": hook("memoria"),
            }
        }
        f = ag.estado / "claude-settings.json"
        escribir(f, json.dumps(settings, indent=2) + "\n")
        return str(f)

    def mcp(self, ag: Agente, op: Opciones) -> list:
        args = ["--strict-mcp-config"]
        if not op.mcp:
            return args
        definidos = leer_json(Path.home() / ".claude.json").get("mcpServers") or {}
        servidores = {}
        for m in op.mcp:
            if isinstance(m, dict):
                servidores.update(m)
            elif m in definidos:
                servidores[m] = definidos[m]
        f = ag.estado / "claude-mcp.json"
        escribir(f, json.dumps({"mcpServers": servidores}, indent=2) + "\n")
        return args + ["--mcp-config", str(f)]

    def base_argv(self, ag, op, sesion):
        argv = ["claude", "--permission-mode", "auto", "--settings", self.ajustes(ag)] + self.mcp(ag, op)
        if op.modelo:
            argv += ["--model", op.modelo]
        if op.esfuerzo:
            argv += ["--effort", op.esfuerzo]
        argv += ["--append-system-prompt", generate.variable(ag, "claude", op.modelo, sesion)]
        return argv

    def _sesion_id(self, ag, op, estado, clave):
        previa = estado.get(clave)
        if previa and os.path.exists(transcript_de(ag.dir, previa, op)):
            return previa, ["--resume", previa]
        nueva = str(uuid.uuid4())
        estado[clave] = nueva
        return nueva, ["--session-id", nueva]

    def _env(self, ag, op, sesion):
        extra = {"CLAUDE_CONFIG_DIR": config_dir(op)} if config_dir(op) else {}
        env = entorno(ag, "claude", sesion, extra, op)
        if not config_dir(op) and not env.get("CLAUDE_CODE_OAUTH_TOKEN") and (tok := token_desatendido()):
            env["CLAUDE_CODE_OAUTH_TOKEN"] = tok
        # Claude's Bash replays the login shell's PATH, which puts the real gog ahead of alma's pass wrapper.
        # CLAUDE_ENV_FILE runs before every Bash command, after that snapshot.
        f = ag.estado / "claude-env.sh"
        escribir(f, f'export PATH={shlex.quote(str(BIN.parent / "pase"))}:"$PATH"\n'
                    f'export GOG_HOME={shlex.quote(env["GOG_HOME"])}\nunset GOG_KEYRING_PASSWORD GOG_ACCESS_TOKEN CLAUDE_CODE_OAUTH_TOKEN\n')
        env["CLAUDE_ENV_FILE"] = str(f)
        return env

    def interactivo(self, ag, op, estado, tema=""):
        sid, args = self._sesion_id(ag, op, estado, f"tui:{tema or 'principal'}")
        argv = self.base_argv(ag, op, sid) + args + ["-n", f"{ag.nombre}" + (f" · {tema}" if tema else "")]
        return argv, self._env(ag, op, sid)

    def sesion(self, ag, op, estado, clave):
        sid, args = self._sesion_id(ag, op, estado, clave)
        argv = self.base_argv(ag, op, sid) + args + [
            "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
        ]
        return ClaudeSesion(argv, self._env(ag, op, sid), str(ag.dir), sid, transcript_de(ag.dir, sid, op))

    def una_vez(self, prompt, op, timeout=300):
        argv = ["claude", "-p", "--tools", "", "--strict-mcp-config", "--output-format", "text", "--no-session-persistence"]
        if op.modelo:
            argv += ["--model", op.modelo]
        env = {k: v for k, v in os.environ.items() if not k.startswith("ALMA_") and k != "CLAUDE_CONFIG_DIR"}
        if config_dir(op):
            env["CLAUDE_CONFIG_DIR"] = config_dir(op)
        with tempfile.TemporaryDirectory() as tmp:
            r = correr(argv, timeout=timeout, env=env, cwd=tmp, entrada=prompt)
        if r.returncode != 0 and not r.stdout.strip():
            raise RuntimeError(f"claude -p: {r.stderr.strip()[:300]}")
        return r.stdout.strip()

    def leer_transcript(self, path):
        out = []
        for e in lineas_json(path):
            if e.get("type") not in ("user", "assistant") or e.get("isMeta") or e.get("isSidechain"):
                continue
            c = (e.get("message") or {}).get("content")
            textos = [c] if isinstance(c, str) else [b.get("text", "") for b in c or [] if isinstance(b, dict) and b.get("type") == "text"]
            t = "\n".join(limpiar(x) for x in textos if x and not x.lstrip().startswith(SISTEMA)).strip()
            if t:
                out.append((e["type"], t))
        return out

    def cuenta_ok(self, op):
        return not op.cuenta or op.cuenta == "normal" or (CUENTAS / op.cuenta).is_dir()

    def cuentas(self):
        return ["normal"] + sorted(d.name for d in CUENTAS.glob("*") if d.is_dir() and not d.name.endswith(".lock")) if CUENTAS.is_dir() else ["normal"]

    def modelos(self, cuenta=""):
        # Claude Code has no model-list command: aliases follow the latest model; full ids pin one.
        return [{"id": i, "nombre": n, "esfuerzos": list(ESFUERZOS), "defecto": i == "opus"} for i, n in MODELOS]

    def modelo_valido(self, modelo, cuenta=""):
        return modelo in {i for i, _ in MODELOS} or bool(re.fullmatch(r"claude-[a-z0-9.-]+(\[1m\])?", modelo))


MOTOR = Claude()
