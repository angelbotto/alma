"""Google through gog (https://github.com/steipete/gogcli), one OAuth client per person.

Refresh tokens stay in the vault (gog file keyring under _cuentas/gog). A pass is a 1-hour access token minted
by alma outside the sandbox with the refresh token and the person's OAuth client, *downscoped* to the services the
agent may use: Google itself rejects anything else. Google only accepts scopes the account granted, so `agregar`
also asks for the read-only variants; when a read-only scope was not granted, the pass keeps the full scope and
read-only falls back to gog's command allowlist (`--enable-commands`)."""
import json
import re
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .. import vault

NOMBRE = "google"
G = "https://www.googleapis.com/auth/"
TOKEN_URL = "https://oauth2.googleapis.com/token"

# service -> (full scopes, read-only scopes, read-only gog commands)
SERVICIOS = {
    "gmail": (["gmail.modify"], ["gmail.readonly"],
              ["gmail.search", "gmail.messages", "gmail.get", "gmail.raw", "gmail.attachment", "gmail.url", "gmail.history", "gmail.thread", "gmail.labels"]),
    "calendar": (["calendar"], ["calendar.readonly"],
                 ["calendar.calendars", "calendar.events", "calendar.event", "calendar.raw", "calendar.freebusy", "calendar.colors",
                  "calendar.conflicts", "calendar.search", "calendar.time", "calendar.users", "calendar.team"]),
    "drive": (["drive"], ["drive.readonly"],
              ["drive.ls", "drive.search", "drive.tree", "drive.du", "drive.inventory", "drive.get", "drive.download", "drive.url",
               "drive.drives", "drive.changes", "drive.activity", "drive.raw", "ls", "search", "download"]),
    "docs": (["documents", "drive"], ["documents.readonly", "drive.readonly"],
             ["docs.export", "docs.info", "docs.cat", "docs.list-tabs", "docs.structure", "docs.raw"]),
    "sheets": (["spreadsheets", "drive"], ["spreadsheets.readonly", "drive.readonly"],
               ["sheets.get", "sheets.metadata", "sheets.raw", "sheets.export", "sheets.read-format"]),
    "slides": (["presentations", "drive"], ["presentations.readonly", "drive.readonly"],
               ["slides.export", "slides.info", "slides.list-slides", "slides.read-slide", "slides.thumbnail", "slides.raw"]),
    "contacts": (["contacts", "contacts.other.readonly", "directory.readonly"], ["contacts.readonly", "contacts.other.readonly", "directory.readonly"],
                 ["contacts.search", "contacts.list", "contacts.get", "contacts.export", "contacts.directory", "contacts.other", "contacts.raw"]),
    "tasks": (["tasks"], ["tasks.readonly"], ["tasks.lists", "tasks.list", "tasks.get", "tasks.raw"]),
}
DEFECTO = ["gmail", "calendar", "drive", "docs", "sheets", "contacts"]

# How gog's actions look, for rules like enviar-correo or borrar (alma/rules.py merges these in).
# gog verbs only count in command position (after the service and its flags), so a search query that says "send"
# or the wrapper's own --gmail-no-send never trips them. The text being checked is the tool input as JSON.
_F = r"""(?:-\S+(?:\s+[^-\s'"\\]\S*)?\s+)*"""
_Q = r"""(?:\\?['"])?"""
_FIN = r"(?![-\w])"


def _gog(servicio: str, verbos: str) -> str:
    return r"\bgog\b[^\n]*?\s" + servicio + r"\s+" + _F + _Q + "(?:" + verbos + ")" + _FIN


RULES = {
    "enviar-correo": {
        "herramientas": [r"(?i)(gmail|mail|email|outlook).*(send|reply|forward)", r"(?i)^(send_message|send_email|reply|forward)$"],
        "texto": [_gog("gmail", r"(?:drafts?\s+" + _F + r")?" + _Q + r"(?:send|forward|fwd|autoreply)"),
                  r"\bgog\s+" + _F + _Q + "send" + _FIN],
    },
    "compartir-drive": {
        "herramientas": [r"(?i)share_file", r"(?i)(drive|file).*permission.*(create|add|update)"],
        "texto": [_gog("drive", r"share|unshare|permissions?\s+(?:create|add|update|delete)")],
    },
    "borrar": {
        "herramientas": [r"(?i)(trash|delete|remove)_(file|message|thread|event)"],
        "texto": [_gog("gmail", r"(?:messages?\s+|threads?\s+|batch\s+)?(?:trash|delete|rm|del)"),
                  _gog("drive", r"delete|rm|del|trash|remove"),
                  _gog("sheets?", r"clear|delete|delete-tab|delete-rows|delete-columns")],
    },
    "agendar": {
        "herramientas": [r"(?i)(calendar|event).*(create|update|delete|insert|patch|move)", r"(?i)^(create|update|delete)_event$"],
        "texto": [_gog("(?:calendar|cal)", r"create|add|new|update|edit|set|move|transfer|delete|rm|del|remove|respond|rsvp|reply"
                       r"|propose-time|focus-time|focus|out-of-office|ooo|working-location|wl|subscribe|create-calendar|new-calendar")],
    },
}



class Reconectar(Exception):
    """The refresh token no longer works: the person has to connect the account again."""


def uri(s: str) -> str:
    return s if "://" in s or s in ("openid", "email", "profile") else G + s


def corto(s: str) -> str:
    return s.replace(G, "")


def servicios_validos(lista) -> list:
    malos = [s for s in lista if s not in SERVICIOS]
    if malos:
        raise SystemExit(f"alma: servicios de Google desconocidos: {', '.join(malos)} (válidos: {', '.join(SERVICIOS)})")
    return list(lista)


# Vault access ---------------------------------------------------------------------------------------------

def _exportar(correo: str) -> dict:
    r = vault.gog(["auth", "tokens", "export", correo, "--out", "/dev/stdout", "--overwrite"])
    if r.returncode != 0:
        raise Reconectar(f"{correo} no está en la bóveda")
    try:
        return json.JSONDecoder().raw_decode(r.stdout.lstrip())[0]
    except ValueError:
        raise Reconectar(f"no pude leer el token de {correo} de la bóveda")


def archivo_cliente(cliente: str = "default"):
    d = vault.gog_home() / "config"
    return d / ("credentials.json" if cliente in ("", "default") else f"credentials-{cliente}.json")


def _cliente(cliente: str = "default") -> dict:
    try:
        c = json.loads(archivo_cliente(cliente).read_text())
    except (OSError, ValueError):
        raise SystemExit("alma: la bóveda no tiene cliente OAuth de Google. Corre `alma instalar`.")
    c = c.get("installed") or c.get("web") or c
    return {"client_id": c["client_id"], "client_secret": c["client_secret"]}


def _intercambiar(tok: dict, scopes: list) -> dict:
    datos = {**_cliente(tok.get("client") or "default"), "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"}
    if scopes:
        datos["scope"] = " ".join(uri(s) for s in scopes)
    try:
        with urllib.request.urlopen(urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(datos).encode()), timeout=20) as r:
            j = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e).get("error", "")
        except ValueError:
            err = str(e.code)
        if err == "invalid_grant":
            raise Reconectar(f"{tok.get('email')}: Google revocó o venció el acceso; reconéctala con `alma cuentas agregar google {tok.get('email')}`")
        raise RuntimeError(f"Google rechazó el pase ({err})")
    return {"access_token": j["access_token"], "expira": int(time.time()) + int(j.get("expires_in", 3600)),
            "scopes": sorted(corto(s) for s in (j.get("scope") or "").split())}


# Connector interface ----------------------------------------------------------------------------------------

def plan(permiso: dict, concedidos: list) -> dict:
    """What a pass for this permission holds, given the scopes the account granted."""
    concedidos = {corto(s) for s in concedidos}
    solo_leer = bool(permiso.get("solo_leer"))
    scopes, comandos, avisos, por_google = [], [], [], True
    for s in permiso.get("servicios") or DEFECTO:
        if s not in SERVICIOS:
            avisos.append(f"servicio desconocido: {s}")
            continue
        rw, ro, ro_cmds = SERVICIOS[s]
        if solo_leer and all(x in concedidos for x in ro):
            scopes += ro
            comandos += ro_cmds  # Google enforces it; gog's allowlist is the second lock
            continue
        if not all(x in concedidos for x in rw):
            avisos.append(f"la cuenta no concedió {s}; reconéctala con --servicios {s}")
            continue
        scopes += rw
        if solo_leer:
            por_google = False
            comandos += ro_cmds
        else:
            comandos.append(s)
    return {"scopes": sorted(set(scopes)), "comandos": comandos, "solo_leer": solo_leer, "por_google": solo_leer and por_google,
            "enviar": bool(permiso.get("enviar")) and not solo_leer, "avisos": avisos}


def pase(correo: str, permiso: dict, fuera=()) -> dict:
    tok = _exportar(correo)
    p = plan(permiso, tok.get("scopes") or [])
    if not p["scopes"]:
        raise RuntimeError(f"{correo}: ningún servicio permitido está concedido ({'; '.join(p['avisos'])})")
    t = _intercambiar(tok, p["scopes"])
    out = {"conector": NOMBRE, "cuenta": correo, **t, "comandos": p["comandos"], "enviar": p["enviar"],
           "solo_leer": p["solo_leer"], "por_google": p["por_google"], "avisos": p["avisos"]}
    if fuera:
        out["fuera"] = [m.lower() for m in fuera]
    if fuera and any(c.split(".")[0] == "calendar" for c in p["comandos"]):
        out.update(separar_calendarios(_calendarios(t["access_token"]), fuera))
    return out


def _calendarios(access_token: str) -> list:
    url = "https://www.googleapis.com/calendar/v3/users/me/calendarList?maxResults=250&fields=items(id,summary,summaryOverride)"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        items = json.load(r).get("items") or []
    return [{"id": c["id"], "nombre": c.get("summaryOverride") or c.get("summary") or c["id"]} for c in items if c.get("id")]


def separar_calendarios(calendarios: list, fuera) -> dict:
    """Calendars shared into this account that belong to a solo-claude topic (their id or name says so) stay out of
    the pass: the wrapper turns --all into the allowed list and refuses the others."""
    marcas = [m.lower() for m in fuera]
    malo = [c for c in calendarios if any(m in (c["id"] + " " + c["nombre"]).lower() for m in marcas)]
    return {"calendarios": [c for c in calendarios if c not in malo], "calendarios_fuera": malo}


def probar(correo: str) -> str:
    tok = _exportar(correo)
    _intercambiar(tok, ["openid", "email"] if "openid" in (tok.get("scopes") or []) else [])
    return "vigente"


def cuentas() -> list:
    r = vault.gog(["auth", "list", "--json"])
    try:
        datos = json.loads(r.stdout or "{}")
    except ValueError:
        return []
    filas = datos.get("accounts") if isinstance(datos, dict) else datos
    return [{"id": f.get("email"), "servicios": f.get("services") or []} for f in filas or [] if f.get("email")]


def agregar(correo: str, servicios: list, solo_leer: bool, remoto: bool) -> int:
    if not archivo_cliente().exists():
        raise SystemExit("alma: falta el cliente OAuth de Google en la bóveda. Corre `alma instalar`.")
    servicios = servicios_validos(servicios or DEFECTO)
    # Ask for the read-only variants too, so passes can be downscoped by Google later.
    extra = sorted({uri(x) for s in servicios for x in SERVICIOS[s][1]})
    args = ["auth", "add", correo, "--services", ",".join(servicios), "--extra-scopes", ",".join(extra)]
    if solo_leer:
        args.append("--readonly")
    if remoto:
        args.append("--manual")
    return vault.gog(args, crear=True, interactivo=True).returncode


def quitar(correo: str) -> bool:
    return vault.gog(["--force", "auth", "remove", correo]).returncode == 0


def poner_cliente(ruta: str) -> bool:
    """Store the person's OAuth client (the JSON downloaded from Google Cloud) in the vault."""
    r = vault.gog(["auth", "credentials", "set", os.path.expanduser(ruta)], crear=True)
    if r.returncode != 0 or not archivo_cliente().exists():
        # Older gog: `gog auth credentials <file>`.
        r = vault.gog(["auth", "credentials", os.path.expanduser(ruta)], crear=True)
    ok = archivo_cliente().exists()
    if ok:
        vault.privado(archivo_cliente(), carpeta=False)
    return ok


def migrar(env_origen: dict) -> list:
    """Copy every account of an existing gog install into the vault. Tokens travel through pipes only."""
    import subprocess

    def origen(args, **kw):
        return subprocess.run([vault.herramienta("gog"), "--no-input"] + args, env=env_origen, capture_output=True, text=True, timeout=60, **kw)

    if not archivo_cliente().exists():
        if env_origen.get("GOG_HOME"):
            cfg = os.path.join(env_origen["GOG_HOME"], "config")
        else:
            cfg = os.path.expanduser("~/Library/Application Support/gogcli" if os.uname().sysname == "Darwin" else "~/.config/gogcli")
        fuente = os.path.join(cfg, archivo_cliente().name)
        if os.path.exists(fuente):
            vault.asegurar()
            archivo_cliente().parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(archivo_cliente(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(fuente, "rb") as src, os.fdopen(fd, "wb") as dst:
                dst.write(src.read())
    r = origen(["auth", "list", "--json"])
    datos = json.loads(r.stdout or "{}")
    filas = datos.get("accounts") if isinstance(datos, dict) else datos
    hechas = []
    for f in filas or []:
        correo = f.get("email")
        if not correo:
            continue
        e = origen(["auth", "tokens", "export", correo, "--out", "/dev/stdout", "--overwrite"])
        if e.returncode != 0:
            hechas.append((correo, "no se pudo exportar"))
            continue
        try:
            tok = json.JSONDecoder().raw_decode(e.stdout.lstrip())[0]
        except ValueError:
            hechas.append((correo, "exportación ilegible"))
            continue
        i = vault.gog(["auth", "tokens", "import", "/dev/stdin"], entrada=json.dumps(tok), crear=True)
        hechas.append((correo, "copiada" if i.returncode == 0 else "falló la importación"))
        del tok
    return hechas
