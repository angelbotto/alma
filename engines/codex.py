"""Codex CLI adapter. Warm sessions speak JSON-RPC to `codex app-server` over stdio.

Accounts follow ~/.config/codex-cuentas/<id>/auth.json (CODEX_HOME). As with Claude accounts,
alma links the rest of ~/.codex into that folder so the account keeps the user's config, skills and history.

Hooks go in as `-c hooks.<Event>=[…]` session flags. Codex runs a hook only once its hash is trusted, so alma
records that trust in the user's config.toml through the app-server (`config/batchWrite`), the same entry the
TUI writes when the person approves a hook."""
import json
import os
import shlex
import subprocess
import tempfile
import threading
import time
try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib
from pathlib import Path

from alma import accounts, generate, vault
from alma.config import BIN, Agente, Opciones, home

from .base import Motor, Sesion, comando_hook, correr, entorno, lineas_json

CODEX = Path("~/.codex").expanduser()
CUENTAS = Path("~/.config/codex-cuentas").expanduser()
PROPIO = {"auth.json", "auth.lock", "app-server-control", "app-server-daemon", "log", "tmp", "cache"}


def codex_home(op: Opciones):
    if not op.cuenta or op.cuenta == "normal":
        return None
    d = CUENTAS / op.cuenta
    if not (d / "auth.json").exists():
        raise SystemExit(f"alma: no existe la cuenta de Codex «{op.cuenta}» ({d}/auth.json)")
    for nombre in os.listdir(CODEX):
        destino = d / nombre
        if nombre not in PROPIO and not os.path.lexists(destino):
            os.symlink(CODEX / nombre, destino)
    return str(d)


def toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def mcp_configurados(home) -> list:
    try:
        with open(Path(home or CODEX) / "config.toml", "rb") as f:
            return list((tomllib.load(f).get("mcp_servers") or {}).keys())
    except (OSError, tomllib.TOMLDecodeError):
        return []


def ultima_tui(home, cwd: Path):
    """Id of the last full-screen Codex session in this folder (`resume --last` would also pick alma's headless threads)."""
    carpeta = Path(home or CODEX) / "sessions"
    rollouts = sorted(carpeta.glob("*/*/*/rollout-*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)[:300]
    for f in rollouts:
        try:
            with open(f) as h:
                meta = (json.loads(h.readline()).get("payload") or {})
        except (OSError, ValueError):
            continue
        if meta.get("cwd") == str(cwd) and meta.get("originator") == "codex-tui":
            return meta.get("id")
    return None


def secretos_locales() -> list:
    """Places a sandboxed engine must not read: the vault, the person's own gog keyring, the `secret` helper's
    identity and session cache. Missing paths are skipped."""
    tmp = Path(os.environ.get("TMPDIR") or "/tmp")
    uid = os.getuid()
    rutas = [vault.dir(), Path("~/Library/Application Support/gogcli").expanduser(), Path("~/.config/gogcli").expanduser(),
             Path("~/.config/secret").expanduser(), tmp / f".secret-cache-{uid}", Path("/tmp") / f".secret-cache-{uid}"]
    return [r for r in rutas if r.exists()]


def perfil(ag: Agente, red: bool, base: str = ":workspace") -> dict:
    """A Codex permission profile: the stock sandbox (`base`) minus secrets and other agents' folders, plus
    read access to this agent's own passes and, when it has accounts, the network."""
    fs = {str(r): "deny" for r in secretos_locales()}
    # Every other folder under ALMA_HOME (alma agents or not: old workspaces hold data too), except _comun.
    fs.update({str(d): "deny" for d in sorted(home().iterdir())
               if d.is_dir() and d != ag.dir and not d.name.startswith(".") and d.name != "_comun"})
    pases = accounts.carpeta(ag, "codex")
    if pases.exists():
        fs[str(pases)] = "read"
    tabla = "{" + ",".join(f"{toml_str(k)}={toml_str(v)}" for k, v in fs.items()) + "}"
    c = {"default_permissions": toml_str("alma"), "permissions.alma.extends": toml_str(base), "permissions.alma.filesystem": tabla}
    if red:
        c["permissions.alma.network.enabled"] = "true"
    return c


class RPC:
    def __init__(self, argv, env, cwd):
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1, env=env, cwd=cwd)
        self.n = 0
        self.lock = threading.Lock()

    def enviar(self, obj):
        self.p.stdin.write(json.dumps(obj) + "\n")
        self.p.stdin.flush()

    def pedir(self, metodo, params, al_evento=None):
        self.n += 1
        mid = self.n
        self.enviar({"jsonrpc": "2.0", "id": mid, "method": metodo, "params": params})
        for e in self.eventos():
            if e.get("id") == mid and "method" not in e:
                if "error" in e:
                    raise RuntimeError(f"codex {metodo}: {e['error'].get('message')}")
                return e.get("result") or {}
            if al_evento:
                al_evento(e)
        raise RuntimeError("codex app-server terminó")

    def eventos(self):
        for linea in self.p.stdout:
            try:
                e = json.loads(linea)
            except ValueError:
                continue
            if "method" in e and "id" in e:
                # A request from the server (approval, user input). alma runs with approvalPolicy=never, so decline.
                self.enviar({"jsonrpc": "2.0", "id": e["id"], "result": {"decision": "decline"}})
                continue
            yield e

    def cerrar(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.p.kill()


class CodexSesion(Sesion):
    def __init__(self, rpc: RPC, thread: dict, esfuerzo: str):
        self.rpc, self.id, self.transcript, self.esfuerzo = rpc, thread["id"], thread.get("path") or "", esfuerzo

    def viva(self):
        return self.rpc.p.poll() is None

    def enviar(self, texto, al_trozo=None, esfuerzo="", modelo="", imagenes=()):
        params = {"threadId": self.id, "input": [{"type": "text", "text": texto}] + [{"type": "localImage", "path": str(i)} for i in imagenes]}
        if modelo:
            params["model"] = modelo
        if esfuerzo or self.esfuerzo:
            params["effort"] = esfuerzo or self.esfuerzo
        self.rpc.pedir("turn/start", params)
        mensajes, partes, error = [], [], None
        for e in self.rpc.eventos():
            m, p = e.get("method", ""), e.get("params") or {}
            if m == "item/agentMessage/delta":
                if not partes and mensajes and al_trozo:
                    al_trozo("\n\n")
                partes.append(p.get("delta", ""))
                if al_trozo:
                    al_trozo(p.get("delta", ""))
            elif m == "item/completed" and (p.get("item") or {}).get("type") == "agentMessage":
                mensajes.append((p["item"].get("text") or "".join(partes)))
                partes = []
            elif m == "error":
                error = (p.get("error") or {}).get("message") or str(p)
            elif m == "turn/completed":
                turn = p.get("turn") or {}
                if turn.get("status") == "failed" and not mensajes:
                    raise RuntimeError(f"codex: {(turn.get('error') or {}).get('message') or error or 'turno fallido'}")
                return "\n\n".join(x for x in mensajes if x) or "".join(partes)
        raise RuntimeError("codex app-server terminó sin responder")

    def cerrar(self):
        self.rpc.cerrar()


class Codex(Motor):
    nombre = "codex"
    archivo = "AGENTS.md"
    esfuerzo_por_mensaje = True
    modelo_por_mensaje = True

    def banderas(self, ag: Agente, op: Opciones, home) -> list:
        def hook(accion):
            h = {"type": "command", "command": comando_hook(ag, "codex", accion), "timeout": 3 if accion == "memoria" else 15}
            return "[{hooks=[{" + ",".join(f"{k}={toml_str(v) if isinstance(v, str) else v}" for k, v in h.items()) + "}]}]"

        c = {
            "check_for_update_on_startup": "false",
            # A login shell re-runs ~/.zprofile, which puts the real gog ahead of alma's pass wrapper.
            "allow_login_shell": "false",
            "hooks.PreToolUse": hook("reglas"),
            "hooks.UserPromptSubmit": hook("reglas"),
            "hooks.PreCompact": hook("memoria"),
            "hooks.SessionEnd": hook("memoria"),
        }
        if op.esfuerzo:
            c["model_reasoning_effort"] = toml_str(op.esfuerzo)
        if not op.sandbox:
            c.update(perfil(ag, red=bool(accounts.permisos(ag, "codex"))))
        for nombre in mcp_configurados(home):
            if nombre not in op.mcp:
                c[f"mcp_servers.{nombre}.enabled"] = "false"
        out = []
        for k, v in c.items():
            out += ["-c", f"{k}={v}"]
        return out

    def _env(self, ag, op, sesion=""):
        home = codex_home(op)
        return home, entorno(ag, "codex", sesion, {"CODEX_HOME": home} if home else {}, op)

    def _rpc(self, ag, op):
        home, env = self._env(ag, op)
        rpc = RPC(["codex", "app-server"] + self.banderas(ag, op, home), env, str(ag.dir))
        rpc.pedir("initialize", {"clientInfo": {"name": "alma", "version": "0.1"}})
        rpc.enviar({"jsonrpc": "2.0", "method": "initialized"})
        self.confiar(ag, rpc)
        return rpc

    def confiar(self, ag: Agente, rpc: RPC):
        """Trust alma's own session-flag hooks (by hash) so Codex runs them."""
        datos = rpc.pedir("hooks/list", {"cwds": [str(ag.dir)]}).get("data") or []
        edits = [
            {"keyPath": f"hooks.state.{toml_str(h['key'])}", "mergeStrategy": "upsert", "value": {"trusted_hash": h["currentHash"]}}
            for entrada in datos for h in entrada.get("hooks", [])
            if h.get("source") == "sessionFlags" and h.get("trustStatus") != "trusted" and h.get("command", "").startswith(shlex.quote(str(BIN)) + " hook ")
        ]
        if edits:
            rpc.pedir("config/batchWrite", {"edits": edits, "reloadUserConfig": True})

    def interactivo(self, ag, op, estado, tema=""):
        rpc = self._rpc(ag, op)  # records hook trust before the TUI starts
        rpc.cerrar()
        clave = f"tui:{tema or 'principal'}"
        home, env = self._env(ag, op, clave)
        argv = ["codex"]
        previa = None if tema else ultima_tui(home, ag.dir)
        if previa:
            argv += ["resume", previa]
        argv += self.banderas(ag, op, home) + ["-c", f"developer_instructions={toml_str(generate.variable(ag, 'codex', op.modelo, clave))}"]
        if op.modelo:
            argv += ["-m", op.modelo]
        if op.sandbox:
            argv += ["-s", op.sandbox]
        return argv, env

    def sesion(self, ag, op, estado, clave):
        rpc = self._rpc(ag, op)
        params = {
            "cwd": str(ag.dir), "approvalPolicy": "never",
            "developerInstructions": generate.variable(ag, "codex", op.modelo, clave),
        }
        if op.modelo:
            params["model"] = op.modelo
        if op.sandbox:  # otherwise the `alma` permission profile from banderas() applies
            params["sandbox"] = op.sandbox
        thread = None
        if estado.get(clave):
            try:
                thread = rpc.pedir("thread/resume", {**params, "threadId": estado[clave], "excludeTurns": True})["thread"]
            except (RuntimeError, KeyError):
                thread = None
        if not thread:
            thread = rpc.pedir("thread/start", params)["thread"]
        estado[clave] = thread["id"]
        return CodexSesion(rpc, thread, op.esfuerzo)

    def una_vez(self, prompt, op, timeout=300):
        home = codex_home(op)
        with tempfile.TemporaryDirectory() as tmp:
            salida = Path(tmp) / "respuesta.txt"
            argv = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "-C", tmp, "-o", str(salida)]
            # Judge, reviewer and summarizer: read-only and blind to local secrets.
            tabla = "{" + ",".join(f"{toml_str(str(r))}=\"deny\"" for r in secretos_locales()) + "}"
            argv += ["-c", 'default_permissions="alma-lectura"', "-c", 'permissions.alma-lectura.extends=":read-only"',
                     "-c", f"permissions.alma-lectura.filesystem={tabla}"]
            for nombre in mcp_configurados(home):
                argv += ["-c", f"mcp_servers.{nombre}.enabled=false"]
            argv += ["-c", f"model_reasoning_effort={toml_str(op.esfuerzo or 'low')}"]
            if op.modelo:
                argv += ["-m", op.modelo]
            env = {k: v for k, v in os.environ.items() if not k.startswith("ALMA_") and k != "CODEX_HOME"}
            if home:
                env["CODEX_HOME"] = home
            r = correr(argv + ["-"], timeout=timeout, env=env, entrada=prompt)
            texto = salida.read_text().strip() if salida.exists() else ""
        if not texto:
            raise RuntimeError(f"codex exec: {r.stderr.strip()[-300:]}")
        return texto

    def leer_transcript(self, path):
        out = []
        for e in lineas_json(path):
            p = e.get("payload") or {}
            if e.get("type") != "response_item" or p.get("type") != "message" or p.get("role") not in ("user", "assistant"):
                continue
            t = "\n".join(c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict)).strip()
            if t and not t.startswith(("<", "# AGENTS.md")):
                out.append((p["role"], t))
        return out

    def cuentas(self):
        return ["normal"] + (sorted(d.name for d in CUENTAS.iterdir() if (d / "auth.json").exists()) if CUENTAS.is_dir() else [])

    def modelos(self, cuenta=""):
        """`model/list` from the app-server, per account (plans differ), cached for 6 hours."""
        cache = Path("~/.cache/alma").expanduser() / f"modelos-codex-{cuenta or 'normal'}.json"
        try:
            if time.time() - cache.stat().st_mtime < 6 * 3600:
                return json.loads(cache.read_text())
        except (OSError, ValueError):
            pass
        home = codex_home(Opciones(motor="codex", cuenta=cuenta))
        env = {k: v for k, v in os.environ.items() if not k.startswith("ALMA_") and k != "CODEX_HOME"}
        if home:
            env["CODEX_HOME"] = home
        with tempfile.TemporaryDirectory() as tmp:
            rpc = RPC(["codex", "app-server"], env, tmp)
            try:
                rpc.pedir("initialize", {"clientInfo": {"name": "alma", "version": "0.1"}})
                rpc.enviar({"jsonrpc": "2.0", "method": "initialized"})
                datos = rpc.pedir("model/list", {}).get("data") or []
            finally:
                rpc.p.kill()
        out = [{"id": m.get("model") or m.get("id"), "nombre": m.get("displayName") or m.get("id"),
                "esfuerzos": [e.get("reasoningEffort") for e in m.get("supportedReasoningEfforts") or []],
                "defecto": bool(m.get("isDefault"))} for m in datos if not m.get("hidden")]
        if out:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(out))
        return out

    def modelo_valido(self, modelo, cuenta=""):
        return modelo in {m["id"] for m in self.modelos(cuenta)}

    def cuenta_ok(self, op):
        return not op.cuenta or op.cuenta == "normal" or (CUENTAS / op.cuenta / "auth.json").exists()


MOTOR = Codex()
