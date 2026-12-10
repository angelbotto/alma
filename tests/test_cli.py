"""The CLI: settings with validation, config get/set/unset, rules, new agents, --json everywhere, the command
registry and the agents' manual. Codex's model list is faked (no app-server, no network)."""
import contextlib
import io
import json
from pathlib import Path
import unittest
from unittest import mock

from tests.test_alma import Base

MODELOS_CODEX = [
    {"id": "gpt-6-astra", "nombre": "GPT-6-Astra", "esfuerzos": ["low", "medium", "high", "xhigh", "max", "ultra"], "defecto": True},
    {"id": "gpt-6-luna", "nombre": "GPT-6-Luna", "esfuerzos": ["low", "medium", "high", "xhigh", "max"], "defecto": False},
]


class ConCLI(Base):
    """Helpers only: no tests of its own, so other modules can reuse them."""
    def setUp(self):
        super().setUp()
        from engines.claude import Claude
        from engines.codex import Codex

        self.parches = [mock.patch.object(Codex, "modelos", return_value=MODELOS_CODEX),
                        mock.patch.object(Codex, "cuentas", return_value=["normal", "abc123"]),
                        mock.patch.object(Claude, "cuentas", return_value=["normal", "trabajo"])]
        for p in self.parches:
            p.start()

    def tearDown(self):
        for p in self.parches:
            p.stop()
        super().tearDown()

    def alma(self, *args):
        from alma import cli

        cli.JSON = cli.V2 = False
        salida, errores = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(errores):
            rc = cli.main(list(args))
        return rc, salida.getvalue(), errores.getvalue()


class CLI(ConCLI):

    def conf(self, nombre="lumen"):
        from alma.config import cargar

        return cargar(nombre).conf

    def test_ls_json(self):
        rc, out, _ = self.alma("ls", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["agentes"][0]["agente"], "lumen")

    def test_modelo_valida_y_escribe_donde_toma_efecto(self):
        rc, _, err = self.alma("lumen", "modelo", "gpt-9")
        self.assertEqual(rc, 1)
        self.assertIn("Opciones: opus", err)
        self.assertEqual(self.alma("lumen", "modelo", "opus")[0], 0)
        self.assertEqual(self.conf()["modelo"], "opus")
        self.assertEqual(self.alma("lumen", "modelo", "gpt-6-luna", "--motor", "codex")[0], 0)
        self.assertEqual(self.conf()["codex"]["modelo"], "gpt-6-luna")  # legacy section kept
        rc, out, _ = self.alma("--json", "lumen", "modelo")
        self.assertEqual(json.loads(out)["efectivo"]["codex"]["modelo"], "gpt-6-luna")

    def test_esfuerzo_segun_el_modelo(self):
        self.alma("lumen", "modelo", "gpt-6-luna", "--motor", "codex")
        rc, _, err = self.alma("lumen", "esfuerzo", "ultra", "--motor", "codex")
        self.assertEqual(rc, 1)
        self.assertIn("gpt-6-luna", err)
        self.assertEqual(self.alma("lumen", "esfuerzo", "max", "--motor", "codex", "--rapido")[0], 0)
        self.assertEqual(self.conf()["codex"]["rapido"]["esfuerzo"], "max")

    def test_cuenta_y_motor_validos(self):
        self.assertEqual(self.alma("lumen", "cuenta", "nadie")[0], 1)
        self.assertEqual(self.alma("lumen", "cuenta", "trabajo")[0], 0)
        self.assertEqual(self.alma("lumen", "motor", "gemini")[0], 1)

    def test_cambiar_motor_mueve_los_ajustes_del_anterior(self):
        self.assertEqual(self.alma("lumen", "motor", "codex")[0], 0)
        c = self.conf()
        self.assertEqual(c["motor"], "codex")
        self.assertNotIn("modelo", c)  # sonnet belonged to claude
        self.assertEqual(c["motores"]["claude"]["modelo"], "sonnet")
        from alma.config import cargar, opciones

        self.assertEqual(opciones(cargar("lumen"), motor="claude").modelo, "sonnet")
        self.assertEqual(opciones(cargar("lumen")).modelo, "")

    def test_config_get_set_unset_y_errores(self):
        self.assertEqual(self.alma("lumen", "config", "set", "reglas.acme", "solo-claude")[0], 0)
        self.assertEqual(self.conf()["reglas"]["acme"], "solo-claude")
        rc, out, _ = self.alma("--json", "lumen", "config", "get", "reglas.acme")
        self.assertEqual(json.loads(out)["valor"], "solo-claude")
        self.assertEqual(self.alma("lumen", "config", "set", "mcp", "pencil,mobile")[0], 0)
        self.assertEqual(self.conf()["mcp"], ["pencil", "mobile"])
        for args in (("idioma", "fr"), ("sandbox", "danger-full-access"), ("inventada", "1"), ("reglas.x", "quizas"),
                     ("patrones.x.texto", '["(sin cerrar"]'), ("cuentas.google:a@b.c", "{}")):
            rc, out, _ = self.alma("--json", "lumen", "config", "set", *args)
            self.assertEqual(rc, 1, args)
            self.assertFalse(json.loads(out)["ok"])
        self.assertEqual(self.alma("lumen", "config", "set", "sandbox", "danger-full-access", "--sin-sandbox")[0], 0)
        self.assertEqual(self.alma("lumen", "config", "unset", "reglas.acme")[0], 0)
        self.assertNotIn("acme", self.conf()["reglas"])
        self.assertEqual(self.alma("lumen", "config", "unset", "reglas.acme")[0], 1)

    def test_reglas(self):
        self.assertEqual(self.alma("lumen", "reglas", "set", "agendar", "requiere-go")[0], 0)
        self.assertEqual(self.alma("lumen", "reglas", "set", "agendar", "a-veces")[0], 1)
        rc, out, _ = self.alma("--json", "lumen", "reglas")
        self.assertIn({"clave": "agendar", "modo": "requiere-go"}, [{k: f[k] for k in ("clave", "modo")} for f in json.loads(out)["reglas"]])
        self.assertEqual(self.alma("lumen", "reglas", "quitar", "agendar")[0], 0)
        self.assertEqual(self.alma("lumen", "reglas", "quitar", "agendar")[0], 1)

    def test_nuevo_agente(self):
        self.assertEqual(self.alma("nuevo", "ls")[0], 1)
        self.assertEqual(self.alma("nuevo", "Mal_Nombre")[0], 1)
        self.assertEqual(self.alma("nuevo", "nova", "--motor", "codex", "--modelo", "gpt-9")[0], 1)
        rc, out, _ = self.alma("--json", "nuevo", "nova", "--motor", "codex", "--modelo", "gpt-6-luna", "--nombre", "Nova")  # old names
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["config"]["model"], "gpt-6-luna")
        c = self.conf("nova")  # the code reads its own names…
        self.assertEqual((c["motor"], c["nombre"]), ("codex", "Nova"))
        disco = json.loads((Path(self.tmp) / "nova" / "alma.json").read_text())  # …the file is in English
        self.assertEqual((disco["engine"], disco["name"], disco["model"]), ("codex", "Nova", "gpt-6-luna"))
        self.assertEqual(self.alma("new", "nova")[0], 1)  # already exists
        self.assertEqual(self.alma("new", "orion", "--engine", "codex", "--model", "gpt-6-luna")[0], 0)

    def test_errores_en_json_y_texto(self):
        rc, out, _ = self.alma("--json", "nadie", "modelo")
        self.assertEqual(rc, 1)
        self.assertFalse(json.loads(out)["ok"])
        rc, _, err = self.alma("lumen", "config", "set", "reglas.x")
        self.assertEqual(rc, 1)
        self.assertIn("falta el valor", err)
        self.assertEqual(self.alma("--desconocida")[0], 1)

    def test_comandos_y_skill(self):
        from alma import cli, registry

        rc, out, _ = self.alma("commands", "--json")
        usos = " ".join(c["uso"] for c in json.loads(out)["comandos"])
        for nombre in ("ls", "new", "models", "commands", "accounts", "install", "remember", "go", "review", "jobs"):
            self.assertIn(f"alma {nombre}", usos)
        for sub in ("engine", "model", "account", "effort", "config get", "config set", "rules", "can", "pass", "send"):
            self.assertIn(f"alma <agent> {sub}", usos)
        self.assertEqual(self.alma("comandos", "--json")[1], out)  # the old name still works
        rc, out, _ = self.alma("--skill")
        self.assertTrue(out.startswith("---\nname: alma"))
        self.assertIn("solo la persona", out)
        self.assertTrue(all(c["quien"] in ("todos", "persona", "interno") for c in registry.COMANDOS))
        self.assertTrue({"models", "commands", "new", "jobs"} <= cli.COMANDOS)

    def test_el_agente_no_cambia_su_config(self):
        from alma import rules
        from alma.config import cargar

        ag = cargar("lumen")
        for cmd in ("alma lumen modelo opus", "alma lumen config set reglas.x prohibido", "alma lumen reglas quitar enviar-correo",
                    "alma lumen esfuerzo max --rapido", "alma nuevo espia", "alma lumen motor codex"):
            self.assertIsNotNone(rules.evaluar(ag, "claude", "Bash", json.dumps({"command": cmd})), cmd)
        for cmd in ("alma lumen modelo", "alma lumen config get", "alma lumen reglas", "alma modelos", "alma comandos", "alma --skill"):
            self.assertIsNone(rules.evaluar(ag, "claude", "Bash", json.dumps({"command": cmd})), cmd)


if __name__ == "__main__":
    unittest.main()
