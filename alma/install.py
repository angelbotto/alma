"""`alma instalar`: first-run setup. Creates the agents folder and the vault, and walks the person through
connecting Google with their own OAuth client."""
import json
import os
import shutil
import subprocess

from . import vault
from .config import comun_dir, escribir, home

APIS = ["gmail.googleapis.com", "calendar-json.googleapis.com", "drive.googleapis.com", "docs.googleapis.com",
        "sheets.googleapis.com", "people.googleapis.com", "tasks.googleapis.com"]

GUIA = """
Google pide que cada persona use su propio cliente OAuth: los permisos de Gmail son «restringidos» y un
cliente compartido necesitaría la verificación de Google (con auditoría de seguridad). Con tu propio cliente,
para tu uso, no hace falta. Son unos 5 minutos:

 1. Crea un proyecto:         https://console.cloud.google.com/projectcreate
 2. Activa las APIs (abre cada enlace con el proyecto elegido y pulsa «Habilitar»):
{apis}
 3. Pantalla de consentimiento: https://console.cloud.google.com/auth/branding
    · Tipo «Externo» (o «Interno» si es Google Workspace y solo lo usas tú).
    · Público: https://console.cloud.google.com/auth/audience → agrégate como usuario de prueba y luego
      «Publicar app». En modo prueba Google vence los accesos cada 7 días; publicada (sin verificar)
      solo verás un aviso de «app no verificada» al conectar, que puedes aceptar porque la app es tuya.
 4. Crea el cliente:           https://console.cloud.google.com/auth/clients/create
    · Tipo de aplicación: «App de escritorio». Descarga el JSON.
"""


def preguntar(texto: str, defecto: str = "") -> str:
    try:
        r = input(texto).strip()
    except EOFError:
        r = ""
    return r or defecto


def si(texto: str) -> bool:
    return preguntar(texto + " [s/N] ").lower() in ("s", "si", "sí", "y", "yes")


def gog_personal() -> list:
    """Accounts of an existing gog install (not the vault), if any."""
    env = {k: v for k, v in os.environ.items() if k != "GOG_HOME"}
    r = subprocess.run([vault.herramienta("gog"), "--no-input", "auth", "list", "--json"], capture_output=True, text=True, env=env, timeout=30)
    try:
        datos = json.loads(r.stdout or "{}")
    except ValueError:
        return []
    filas = datos.get("accounts") if isinstance(datos, dict) else datos
    return [f.get("email") for f in filas or [] if f.get("email")]


def main() -> int:
    from .connectors import google

    h = home()
    print(f"alma: tus agentes viven en {h}")
    comun_dir().mkdir(parents=True, exist_ok=True)
    cfg = comun_dir() / "config.json"
    if not cfg.exists():
        usuario = preguntar("¿Cómo te llamas? ", os.environ.get("USER", ""))
        escribir(cfg, json.dumps({"usuario": usuario, "idioma": "es", "canal": "aqui"}, ensure_ascii=False, indent=2) + "\n")
    vault.asegurar()
    print(f"bóveda de cuentas: {vault.dir()} (clave en: {vault.fuente()})")

    if not si("¿Conectar Google (Gmail, Calendar, Drive…) ahora?"):
        print("Listo. Cuando quieras: `alma instalar` o `alma cuentas agregar google <correo>`.")
        return 0
    if not shutil.which("gog"):
        print("Falta gog. Instálalo con `brew install steipete/tap/gogcli` (o desde https://github.com/steipete/gogcli) y vuelve a correr `alma instalar`.")
        return 1
    try:
        vault.clave(crear=True)
    except vault.BovedaCerrada as e:
        print(f"alma: {e}")
        return 1

    if not google.archivo_cliente().exists():
        previas = gog_personal()
        if previas and si(f"Ya tienes gog con {len(previas)} cuenta(s) ({', '.join(previas)}). ¿Copiarlas a la bóveda, con su cliente OAuth?"):
            for correo, estado in google.migrar({k: v for k, v in os.environ.items() if k != "GOG_HOME"}):
                print(f"  {correo}: {estado}")
        else:
            print(GUIA.format(apis="\n".join(f"      https://console.cloud.google.com/apis/library/{a}" for a in APIS)))
            ruta = preguntar("Ruta del JSON descargado: ")
            if not ruta or not google.poner_cliente(ruta):
                print("alma: no pude guardar el cliente OAuth. Revisa la ruta y vuelve a correr `alma instalar`.")
                return 1
            print("Cliente OAuth guardado en la bóveda. Ya puedes borrar el JSON descargado.")

    sin_pantalla = bool(os.environ.get("SSH_CONNECTION")) and not os.environ.get("DISPLAY")
    while True:
        correo = preguntar("Correo de Google a conectar (Enter para terminar): ")
        if not correo:
            break
        servicios = preguntar(f"Servicios [{','.join(google.DEFECTO)}]: ", ",".join(google.DEFECTO)).split(",")
        google.agregar(correo, [s.strip() for s in servicios if s.strip()], si("¿Solo lectura?"), sin_pantalla)
    agentes = [d.name for d in h.iterdir() if d.is_dir() and not d.name.startswith(("_", "."))] if h.is_dir() else []
    ejemplo = agentes[0] if agentes else "<agente>"
    print(f"\nListo. Los agentes no ven ninguna cuenta hasta que se la des:\n"
          f"  alma {ejemplo} puede google:<correo> calendar,gmail --solo-leer\n  alma cuentas   (estado)")
    return 0
