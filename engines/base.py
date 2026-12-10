"""Engine adapter contract. An engine is a module in engines/ exposing `MOTOR`, an instance of a Motor subclass.

To add one (Gemini CLI, OpenCode…), copy claude.py, implement the five methods and register it in
engines/__init__.py. alma never talks to an engine any other way."""
import json
import os
import shlex
import subprocess
from pathlib import Path

from alma import accounts
from alma.config import BIN, Agente, Opciones, home


class Sesion:
    """A warm conversation: one long-lived process that answers many messages."""

    id = ""
    transcript = ""

    def enviar(self, texto: str, al_trozo=None, esfuerzo: str = "", modelo: str = "") -> str:
        raise NotImplementedError

    def cerrar(self):
        pass

    def viva(self) -> bool:
        return True


class Motor:
    nombre = ""
    archivo = ""  # instructions file the CLI reads from the working directory

    def interactivo(self, ag: Agente, op: Opciones, estado: dict, tema: str = "") -> tuple:
        """argv and env for the full-screen CLI in the agent's folder. `estado` persists session ids."""
        raise NotImplementedError

    def sesion(self, ag: Agente, op: Opciones, estado: dict, clave: str) -> Sesion:
        """Open (or resume, using estado[clave]) a warm headless session."""
        raise NotImplementedError

    def una_vez(self, prompt: str, op: Opciones, timeout: int = 300) -> str:
        """One headless answer with no tools and no agent context: judge, reviewer, memory summarizer."""
        raise NotImplementedError

    def leer_transcript(self, path: str) -> list:
        """[(role, text)] of the human-visible conversation in a session transcript."""
        raise NotImplementedError

    def cuenta_ok(self, op: Opciones) -> bool:
        return True

    def cuentas(self) -> list:
        """Engine accounts on this machine ("normal" is the CLI's own login)."""
        return ["normal"]

    def modelos(self, cuenta: str = "") -> list:
        """[{"id", "nombre", "esfuerzos": [...], "defecto": bool}] the account can use."""
        return []


def entorno(ag: Agente, motor: str, sesion: str = "", extra: dict = None, op: Opciones = None) -> dict:
    """The engine's environment. Accounts arrive only as passes: the person's own gog keyring and tokens are
    stripped, gog points at an empty per-agent home, and bin/pase/gog comes first in PATH."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT") and not k.startswith("GOG_")}
    env.update({"ALMA_HOME": str(home()), "ALMA_AGENTE": ag.nombre, "ALMA_MOTOR": motor, "ALMA_SESION": sesion})
    from alma import plugins

    herramientas = [str(plugins.listar("tools")[t] / "bin") for t in ag.conf.get("herramientas") or [] if t in plugins.listar("tools")]
    env["PATH"] = os.pathsep.join([str(BIN.parent / "pase"), *herramientas, str(BIN.parent), env.get("PATH", ""), str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"])
    gog_home = ag.estado / "gog"
    gog_home.mkdir(exist_ok=True)
    env.update({"ALMA_PASES": str(accounts.carpeta(ag, motor)), "ALMA_GOG_HOME": str(gog_home), "GOG_HOME": str(gog_home)})
    accounts.preparar(ag, motor)
    if op and op.efimera:
        env["ALMA_EFIMERA"] = "1"
    env.update(extra or {})
    return env


def comando_hook(ag: Agente, motor: str, accion: str) -> str:
    # The agent comes from ALMA_AGENTE, so the command (and Codex's trust hash) is the same for every agent.
    accion = {"reglas": "rules", "memoria": "memory"}.get(accion, accion)
    return " ".join(shlex.quote(p) for p in [str(BIN), "hook", accion, "--engine", motor])


def correr(argv, timeout=300, env=None, cwd=None, entrada=None) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd, input=entrada)


def lineas_json(path: str):
    try:
        with open(path) as f:
            for linea in f:
                try:
                    yield json.loads(linea)
                except ValueError:
                    continue
    except OSError:
        return
