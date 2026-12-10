"""Encrypted backup of $ALMA_HOME with restic: souls, memories, jobs, skills and config. Plain-text credentials never
go in (passes, OAuth client files, .env, keys); the account vault goes as it is, encrypted.

  "backup": {
    "repo": "/Volumes/nas/respaldos/alma",              any restic repository (path, s3:, rest:, …)
    "password_command": ["secret", "ALMA_RESTIC_PASSWORD"],   prints the key; it is never stored by alma
    "keep": {"daily": 7, "weekly": 5, "monthly": 12},
    "exclude": ["k/workspace/reports/BOT-116"],         yours, on top of the built-in list
    "exclude_larger_than": "100M"
  }

`alma backup run` backs up, forgets by `keep`, checks a sample of the data and restores a few files to prove the
snapshot reads back. Prints nothing when all is well (a daily job only speaks when something fails) and exits 1
with the reason otherwise. `alma backup status` lists the snapshots."""
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .config import global_conf, home

# Plain-text secrets and things that are rebuilt, not restored.
EXCLUIR = [
    "_cuentas/pases", "_cuentas/gog/config/credentials.json",
    ".env", ".env.*", "*.env", ".credentials.json", "auth.json", "*.pem", "*.key", "*.p12", "id_rsa*", "id_ed25519*",
    "node_modules", ".venv*", "__pycache__", ".pytest-cache", ".pytest_cache", ".wrangler", ".next", ".cache",
    "*.bundle", "*.sock", "*.tmp", "*.lock",
]


class Fallo(Exception):
    pass


def conf() -> dict:
    return global_conf().get("backup") or {}


def _env(c: dict) -> dict:
    env = dict(os.environ)
    env.pop("RESTIC_PASSWORD", None)
    env["RESTIC_PASSWORD_COMMAND"] = shlex.join(c["password_command"])
    env["RESTIC_REPOSITORY"] = c["repo"]
    return env


def restic(c: dict, *args, timeout=3600, check=True) -> subprocess.CompletedProcess:
    if not shutil.which("restic"):
        raise Fallo("falta restic (brew install restic)")
    r = subprocess.run(["restic", *args], env=_env(c), capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise Fallo(f"restic {args[0]}: {(r.stderr or r.stdout).strip()[-600:]}")
    return r


def _validar(c: dict):
    falta = [k for k in ("repo", "password_command") if not c.get(k)]
    if falta:
        raise Fallo(f"falta backup.{' y backup.'.join(falta)} en _comun/config.json")


def _iniciar_si_hace_falta(c: dict):
    r = restic(c, "cat", "config", timeout=120, check=False)
    if r.returncode == 0:
        return False
    if "wrong password" in (r.stderr or "").lower() or "no key found" in (r.stderr or "").lower():
        raise Fallo("la clave no abre el repositorio")
    if c["repo"].startswith("/"):
        Path(c["repo"]).parent.mkdir(parents=True, exist_ok=True)
    restic(c, "init", timeout=300)
    return True


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def muestra(base: Path) -> list:
    """Files that must read back: config, and each agent's soul, settings and memory index."""
    out = [base / "_comun" / "config.json"]
    for d in sorted(base.iterdir()):
        if d.is_dir() and not d.name.startswith((".", "_")):
            out += [d / n for n in ("SOUL.md", "alma.json", "memoria/MEMORY.md")]
    return [p for p in out if p.is_file()]


def probar_restauracion(c: dict, base: Path, desde: float):
    """Restore the sample from the latest snapshot and compare with the files that haven't changed since."""
    archivos = muestra(base)
    with tempfile.TemporaryDirectory(prefix="alma-restauracion-") as tmp:
        args = ["restore", "latest", "--target", tmp]
        for p in archivos:
            args += ["--include", str(p)]
        restic(c, *args, timeout=900)
        malos = []
        for p in archivos:
            copia = Path(tmp) / str(p).lstrip("/")
            if not copia.is_file():
                malos.append(f"{p.relative_to(base)} no volvió")
            elif p.stat().st_mtime <= desde and _sha(copia) != _sha(p):
                malos.append(f"{p.relative_to(base)} volvió distinto")
        if malos:
            raise Fallo("la restauración de prueba falló: " + "; ".join(malos[:5]))
        return len(archivos)


def correr() -> dict:
    from . import observability

    c = conf()
    _validar(c)
    base = home()
    t0 = time.time()
    nuevo = _iniciar_si_hace_falta(c)
    with tempfile.NamedTemporaryFile("w", suffix=".excluir", delete=False) as f:
        f.write("\n".join(EXCLUIR + list(c.get("exclude") or [])) + "\n")
        excluir = f.name
    try:
        r = restic(c, "backup", str(base), "--exclude-file", excluir, "--exclude-caches", "--tag", "alma",
                   "--exclude-larger-than", c.get("exclude_larger_than") or "100M", "--json", "--quiet", timeout=6 * 3600)
    finally:
        os.unlink(excluir)
    resumen = {}
    for linea in r.stdout.splitlines():
        try:
            d = json.loads(linea)
        except ValueError:
            continue
        if d.get("message_type") == "summary":
            resumen = d
    keep = c.get("keep") or {"daily": 7, "weekly": 5, "monthly": 12}
    args = ["forget", "--tag", "alma", "--group-by", "host,tags"]
    for k, v in keep.items():
        args += [f"--keep-{k}", str(v)]
    if datetime.now().weekday() == 6 or nuevo:
        args.append("--prune")
    restic(c, *args, timeout=3 * 3600)
    restic(c, "check", "--read-data-subset", "5%", timeout=3 * 3600)
    n = probar_restauracion(c, base, t0)
    out = {"ok": True, "snapshot": resumen.get("snapshot_id", "")[:8], "archivos": resumen.get("total_files_processed"),
           "bytes": resumen.get("total_bytes_processed"), "nuevos_bytes": resumen.get("data_added"), "restaurados": n,
           "segundos": round(time.time() - t0, 1), "repo_nuevo": nuevo}
    observability.fijar("alma_backup_last_success_seconds", int(time.time()))
    observability.fijar("alma_backup_bytes", out["bytes"] or 0)
    observability.fijar("alma_backup_seconds", out["segundos"])
    return out


def estado() -> list:
    c = conf()
    _validar(c)
    r = restic(c, "snapshots", "--tag", "alma", "--json", timeout=300)
    return [{"id": s["short_id"], "time": s["time"][:19], "files": (s.get("summary") or {}).get("total_files_processed")}
            for s in json.loads(r.stdout or "[]")]
