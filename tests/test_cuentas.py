"""Accounts: pass planning, per-agent permissions, the solo-claude firewall, the gog wrapper and the vault guard.
No network and no real vault: the connector's mint step is replaced."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.test_alma import REPO, Base

G = "https://www.googleapis.com/auth/"
CONCEDIDOS_COMPLETO = [G + s for s in ("gmail.modify", "gmail.readonly", "calendar", "calendar.readonly", "drive", "documents")] + ["openid", "email"]


class Plan(unittest.TestCase):
    def test_solo_leer_lo_aplica_google_si_el_scope_de_lectura_esta_concedido(self):
        from alma.connectors.google import plan

        p = plan({"servicios": ["calendar", "gmail"], "solo_leer": True}, CONCEDIDOS_COMPLETO)
        self.assertEqual(p["scopes"], ["calendar.readonly", "gmail.readonly"])
        self.assertTrue(p["por_google"])
        self.assertIn("calendar.events", p["comandos"])
        self.assertNotIn("calendar", p["comandos"])  # whole-service prefix would allow `calendar create`
        self.assertFalse(p["enviar"])

    def test_solo_leer_sin_scope_de_lectura_cae_a_la_lista_de_gog(self):
        from alma.connectors.google import plan

        p = plan({"servicios": ["drive"], "solo_leer": True}, CONCEDIDOS_COMPLETO)
        self.assertEqual(p["scopes"], ["drive"])
        self.assertFalse(p["por_google"])
        self.assertIn("drive.ls", p["comandos"])
        self.assertNotIn("drive.mkdir", p["comandos"])

    def test_escritura_sin_enviar_y_servicio_no_concedido(self):
        from alma.connectors.google import plan

        p = plan({"servicios": ["gmail", "tasks"]}, CONCEDIDOS_COMPLETO)
        self.assertEqual(p["scopes"], ["gmail.modify"])
        self.assertEqual(p["comandos"], ["gmail"])
        self.assertFalse(p["enviar"])
        self.assertTrue(any("tasks" in a for a in p["avisos"]))
        self.assertTrue(plan({"servicios": ["gmail"], "enviar": True}, CONCEDIDOS_COMPLETO)["enviar"])
        self.assertFalse(plan({"servicios": ["gmail"], "enviar": True, "solo_leer": True}, CONCEDIDOS_COMPLETO)["enviar"])


class Permisos(Base):
    def setUp(self):
        super().setUp()
        os.environ["ALMA_CUENTAS"] = str(Path(self.tmp) / "_cuentas")
        self.ag.conf["reglas"] = {"acme": "solo-claude"}
        self.ag.conf["cuentas"] = {
            "google:ana@example.com": {"servicios": ["calendar"], "solo_leer": True},
            "google:ana@acme.example": {"servicios": ["calendar"], "solo_leer": True},
        }
        self.ag.guardar_conf()

    def tearDown(self):
        os.environ.pop("ALMA_CUENTAS", None)
        super().tearDown()

    def falso_pase(self, correo, permiso, fuera=()):
        return {"conector": "google", "cuenta": correo, "access_token": "falso-" + correo, "expira": int(time.time()) + 3600,
                "scopes": ["calendar.readonly"], "comandos": ["calendar.events"], "enviar": False, "solo_leer": True, "por_google": True}

    def test_acme_no_llega_a_codex_aunque_tenga_permiso(self):
        from alma import accounts

        self.assertEqual(set(accounts.permisos(self.ag, "claude")), {"google:ana@example.com", "google:ana@acme.example"})
        self.assertEqual(set(accounts.permisos(self.ag, "codex")), {"google:ana@example.com"})

    def test_preparar_escribe_pases_privados_reusa_y_revoca(self):
        from alma import accounts
        from alma.connectors import google

        with mock.patch.object(google, "pase", side_effect=self.falso_pase) as m:
            self.assertEqual(accounts.preparar(self.ag, "codex"), {"google:ana@example.com": "nuevo"})
            self.assertEqual(accounts.preparar(self.ag, "codex"), {"google:ana@example.com": "vigente"})
            self.assertEqual(m.call_count, 1)
        d = accounts.carpeta(self.ag, "codex")
        self.assertEqual([f.name for f in d.glob("*.json")], ["google-ana@example.com.json"])
        self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((d / "google-ana@example.com.json").stat().st_mode), 0o600)
        self.assertFalse(str(d).startswith(str(self.ag.dir)))  # outside the agent's (writable) folder
        accounts.quitar_permiso(self.ag, "google:ana@example.com")
        self.assertEqual(list(d.glob("*.json")), [])

    def test_agente_sin_permiso_no_recibe_pase(self):
        from alma import accounts
        from alma.connectors import google

        self.ag.conf["cuentas"] = {}
        with mock.patch.object(google, "pase", side_effect=self.falso_pase) as m:
            self.assertEqual(accounts.preparar(self.ag, "codex"), {})
            m.assert_not_called()

    def test_instrucciones_listan_solo_lo_permitido_en_ese_motor(self):
        from alma import generate

        generate.generar(self.ag)
        self.assertIn("ana@acme.example", (self.ag.dir / "CLAUDE.md").read_text())
        agents = (self.ag.dir / "AGENTS.md").read_text()
        self.assertIn("ana@example.com", agents)
        self.assertNotIn("ana@acme.example", agents)

    def test_regla_de_boveda_bloquea_al_agente(self):
        from alma import rules

        for cmd in ("security find-generic-password -s alma-boveda -w", "cat ~/Agents/_cuentas/pases/x.json",
                    "/opt/homebrew/bin/gog calendar events", "alma lumen puede google:x@y.z", "alma cuentas quitar x@y.z"):
            self.assertIsNotNone(rules.evaluar(self.ag, "claude", "Bash", json.dumps({"command": cmd})), cmd)
        self.assertIsNone(rules.evaluar(self.ag, "claude", "Bash", json.dumps({"command": "gog calendar events -a ana@example.com --today"})))


    def test_motor_con_sandbox_no_sale_por_ssh(self):
        from alma import rules

        cmd = json.dumps({"command": "ssh server 'gog calendar events'"})
        self.assertIsNotNone(rules.evaluar(self.ag, "codex", "Bash", cmd))
        self.assertIsNone(rules.evaluar(self.ag, "claude", "Bash", cmd))


    def test_perfil_codex_niega_secretos_y_otras_carpetas_y_deja_leer_su_pase(self):
        from alma import accounts
        from engines.codex import perfil

        otro = Path(self.tmp) / "otro"
        otro.mkdir()
        accounts.carpeta(self.ag, "codex").mkdir(parents=True)
        c = perfil(self.ag, red=True)
        fs = c["permissions.alma.filesystem"]
        self.assertEqual(c["default_permissions"], '"alma"')
        self.assertEqual(c["permissions.alma.extends"], '":workspace"')
        self.assertIn(f'"{otro}"="deny"', fs)
        self.assertIn(f'"{Path(self.tmp) / "_cuentas"}"="deny"', fs)
        self.assertIn(f'"{accounts.carpeta(self.ag, "codex")}"="read"', fs)
        self.assertNotIn(f'"{self.ag.dir}"', fs)
        self.assertNotIn("_comun", fs)
        self.assertEqual(c["permissions.alma.network.enabled"], "true")
        self.assertNotIn("permissions.alma.network.enabled", perfil(self.ag, red=False))


class Envoltorio(unittest.TestCase):
    """bin/pase/gog against a fake real gog that prints its argv and whether it got a token."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "bin").mkdir()
        falso = self.tmp / "bin" / "gog"
        falso.write_text("#!/bin/sh\n[ -n \"$FALSO_JSON\" ] && { cat \"$FALSO_JSON\"; exit 0; }\necho \"ARGS $*\"\n[ -n \"$GOG_ACCESS_TOKEN\" ] && echo TOKEN-$GOG_ACCESS_TOKEN\n[ -n \"$GOG_KEYRING_PASSWORD\" ] && echo FUGA\nexit 0\n")
        falso.chmod(0o755)
        self.pases = self.tmp / "pases"
        self.pases.mkdir()

    def pase(self, correo, enviar=False, expira=3600, **extra):
        (self.pases / f"google-{correo}.json").write_text(json.dumps({
            "cuenta": correo, "access_token": "t-" + correo.split("@")[0], "expira": int(time.time()) + expira,
            "comandos": ["calendar.events"], "enviar": enviar, **extra}))

    def correr(self, *args, **env_extra):
        env = {"PATH": f"{REPO / 'bin' / 'pase'}:{self.tmp / 'bin'}:/usr/bin:/bin", "ALMA_PASES": str(self.pases),
               "GOG_KEYRING_PASSWORD": "no-debe-pasar", **env_extra}
        return subprocess.run([sys.executable, str(REPO / "bin" / "pase" / "gog"), *args], env=env, capture_output=True, text=True)

    def test_una_cuenta_limites_y_sin_llavero(self):
        self.pase("ana@example.com")
        r = self.correr("calendar", "events", "--today")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--gmail-no-send", r.stdout)
        self.assertIn("--enable-commands=calendar.events", r.stdout)
        self.assertIn("--account ana@example.com", r.stdout)
        self.assertIn("TOKEN-t-ana", r.stdout)
        self.assertNotIn("FUGA", r.stdout)

    def test_varias_cuentas_elige_por_account_y_niega_las_ajenas(self):
        self.pase("ana@example.com")
        self.pase("bob@example.com", enviar=True)
        self.assertEqual(self.correr("calendar", "events").returncode, 3)
        r = self.correr("-a", "bob@example.com", "calendar", "events")
        self.assertIn("TOKEN-t-bob", r.stdout)
        self.assertNotIn("--gmail-no-send", r.stdout)
        r = self.correr("--account=eve@example.com", "calendar", "events")
        self.assertEqual(r.returncode, 3)
        self.assertNotIn("TOKEN", r.stdout)

    def test_no_deja_cambiar_limites_ni_manejar_cuentas(self):
        self.pase("ana@example.com")
        for args in (["--enable-commands=gmail", "send"], ["--access-token", "x", "calendar"], ["--home", "/x", "calendar"], ["auth", "list"]):
            r = self.correr(*args)
            self.assertEqual(r.returncode, 3, args)
            self.assertNotIn("TOKEN", r.stdout)

    def test_calendarios_de_tema_solo_claude_quedan_fuera(self):
        from alma.connectors.google import separar_calendarios

        cal = [{"id": "ana@example.com", "nombre": "Ana"}, {"id": "c_1@group.calendar.google.com", "nombre": "Acme Ops"},
               {"id": "alan@acme.example", "nombre": "alan@acme.example"}]
        sep = separar_calendarios(cal, ["acme"])
        self.assertEqual([c["id"] for c in sep["calendarios"]], ["ana@example.com"])
        self.pase("ana@example.com", fuera=["acme"], **sep)
        r = self.correr("calendar", "events", "--all", "--days", "14")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--cal=ana@example.com", r.stdout)
        self.assertNotIn("--all", r.stdout.replace("--all-pages", ""))
        self.assertNotIn("acme", r.stdout.lower())
        for args in (["calendar", "events", "alan@acme.example"], ["calendar", "events", "--cal=Acme Ops"],
                     ["cal", "events", "--calendars", "ana@example.com,c_1@group.calendar.google.com"],
                     ["calendar", "events", "--cal", "2"], ["calendar", "subscribe", "x"]):
            r = self.correr(*args)
            self.assertEqual(r.returncode, 3, args)
            self.assertNotIn("TOKEN", r.stdout)
        r = self.correr("calendar", "calendars")
        self.assertEqual(r.stdout.strip(), "ana@example.com\tAna")

    def test_eventos_de_tema_solo_claude_en_calendario_propio(self):
        self.pase("ana@example.com", calendarios=[{"id": "ana@example.com", "nombre": "Ana"}], calendarios_fuera=[], fuera=["acme"])
        eventos = self.tmp / "eventos.json"
        eventos.write_text(json.dumps({"events": [
            {"summary": "1:1", "organizer": {"email": "yudy@example.com"}},
            {"summary": "Board", "organizer": {"email": "alan@acme.example"}, "attendees": [{"email": "ana@example.com"}]}]}))
        r = self.correr("calendar", "events", "--days", "7", FALSO_JSON=str(eventos))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([e["summary"] for e in json.loads(r.stdout)["events"]], ["1:1"])
        self.assertIn("1 evento(s) ocultos", r.stderr)

    def test_busqueda_de_correo_excluye_tema_solo_claude(self):
        self.pase("ana@example.com", fuera=["acme"])
        r = self.correr("gmail", "search", "newer_than:7d is:unread", "--max", "50")
        self.assertIn("newer_than:7d is:unread -acme --max 50", r.stdout)
        r = self.correr("gmail", "search", "--max", "5")
        self.assertIn("-acme", r.stdout)
        r = self.correr("gmail", "messages", "search", "in:spam newer_than:7d", "--all")
        self.assertIn("in:spam newer_than:7d -acme --all", r.stdout)
        r = self.correr("gmail", "thread", "get", "x")
        self.assertNotIn("-acme", r.stdout)

    def test_ayuda_sin_pase(self):
        self.pase("ana@example.com")
        self.pase("bob@example.com")
        r = self.correr("calendar", "events", "--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("TOKEN", r.stdout)

    def test_pase_vencido_y_sin_pases(self):
        self.assertEqual(self.correr("calendar", "events").returncode, 3)
        self.pase("ana@example.com", expira=-10)
        r = self.correr("calendar", "events")
        self.assertEqual(r.returncode, 3)
        self.assertIn("venció", r.stderr)


if __name__ == "__main__":
    unittest.main()
