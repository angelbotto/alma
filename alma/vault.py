"""The account vault: $ALMA_HOME/_cuentas (or $ALMA_CUENTAS), outside the repo and outside every agent folder.

Connectors keep their long-lived secrets here (Google: gog's encrypted file keyring under _cuentas/gog). The
keyring password is the vault key. It never sits in a plain file: alma reads it, outside any sandbox, from

  llavero         the macOS Keychain, item «alma-boveda» (default on macOS)
  secret:NAME     the `secret` helper (Infisical or similar), for ssh and headless machines
  env             $ALMA_BOVEDA_CLAVE (CI and tests)

chosen with `cuentas.clave` in _comun/config.json. Agents only ever see short-lived passes (see cuentas.py)."""
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from .config import escribir, global_conf, home, leer_json

SERVICIO = "alma-boveda"


class BovedaCerrada(Exception):
    pass


def herramienta(nombre: str) -> str:
    """Absolute path of a CLI, also where non-login shells (ssh, launchd) do not look."""
    extra = [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    return shutil.which(nombre) or shutil.which(nombre, path=os.pathsep.join(extra)) or nombre


def dir() -> Path:
    return Path(os.environ.get("ALMA_CUENTAS") or home() / "_cuentas").expanduser()


def privado(p: Path, carpeta=True) -> Path:
    if carpeta:
        p.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(p, 0o700)
    elif p.exists():
        os.chmod(p, 0o600)
    return p


def asegurar() -> Path:
    d = privado(dir())
    privado(d / "gog")
    privado(d / "pases")
    return d


def fuente() -> str:
    if os.environ.get("ALMA_BOVEDA_CLAVE"):
        return "env"
    return (global_conf().get("cuentas") or {}).get("clave") or ("llavero" if sys.platform == "darwin" else "env")


def _llavero(crear: bool) -> str:
    usuario = os.environ.get("USER") or "alma"
    r = subprocess.run(["security", "find-generic-password", "-s", SERVICIO, "-a", usuario, "-w"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    if r.returncode in (36, 51) or "interaction" in r.stderr.lower():
        raise BovedaCerrada("el Llavero de macOS no se abre en esta sesión (¿ssh o launchd fuera de la sesión gráfica?). "
                            "Corre esto desde la sesión con pantalla, o guarda la clave con `secret` y pon "
                            "\"cuentas\": {\"clave\": \"secret:ALMA_BOVEDA_CLAVE\"} en _comun/config.json")
    if not crear:
        raise BovedaCerrada("la bóveda aún no tiene clave: corre `alma instalar` o `alma cuentas agregar …`")
    nueva = secrets.token_urlsafe(32)
    # `security -i` reads the command from stdin, so the key never shows up in a process list.
    r = subprocess.run(["security", "-i"], input=f"add-generic-password -U -s {SERVICIO} -a {usuario} -l {SERVICIO} -w {nueva}\n",
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise BovedaCerrada(f"no pude guardar la clave en el Llavero: {r.stderr.strip()[:200]}")
    return nueva


def _secret(nombre: str) -> str:
    exe = herramienta("secret")
    if not os.path.isabs(exe):
        raise BovedaCerrada("cuentas.clave pide `secret`, pero el comando no existe en esta máquina")
    r = subprocess.run([exe, nombre], capture_output=True, text=True, timeout=30)
    if r.returncode != 0 or not r.stdout.strip():
        raise BovedaCerrada(f"`secret {nombre}` no devolvió la clave de la bóveda")
    return r.stdout.strip()


_cache = {}


def clave(crear: bool = False) -> str:
    f = fuente()
    if f in _cache:
        return _cache[f]
    if f == "env":
        v = os.environ.get("ALMA_BOVEDA_CLAVE", "")
        if not v:
            raise BovedaCerrada("falta ALMA_BOVEDA_CLAVE")
    elif f == "llavero":
        v = _llavero(crear)
    elif f.startswith("secret:"):
        v = _secret(f.split(":", 1)[1])
    else:
        raise BovedaCerrada(f"cuentas.clave desconocida: {f}")
    _cache[f] = v
    return v


def gog_home() -> Path:
    return dir() / "gog"


def gog_env(crear: bool = False) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GOG_")}
    env["GOG_HOME"] = str(gog_home())
    env["GOG_KEYRING_PASSWORD"] = clave(crear)
    return env


def gog(args: list, entrada: str = None, crear: bool = False, interactivo: bool = False, timeout: int = 60):
    """Run gog against the vault. Output is captured (never echoed) unless interactive."""
    asegurar()
    env = gog_env(crear)
    cfg = gog_home() / "config" / "config.json"
    if leer_json(cfg).get("keyring_backend") != "file":
        subprocess.run([herramienta("gog"), "auth", "keyring", "file"], env=env, capture_output=True, text=True)
    if interactivo:
        return subprocess.run([herramienta("gog")] + args, env=env)
    return subprocess.run([herramienta("gog"), "--no-input"] + args, env=env, input=entrada, capture_output=True, text=True, timeout=timeout)
