"""English CLI, Spanish names as hidden aliases; config files in English (either is read); the v2 JSON contract."""
import json
from pathlib import Path

from tests.test_cli import ConCLI


class Alias(ConCLI):
    def test_normaliza_comandos_y_flags_sin_tocar_el_texto(self):
        from alma import alias

        self.assertEqual(alias.normalizar(["--json", "lumen", "enviar", "--tema", "x", "--motor=claude", "el --motor no se toca"]),
                         ["--json", "lumen", "send", "--topic", "x", "--engine=claude", "el --motor no se toca"])
        self.assertEqual(alias.normalizar(["cuentas", "agregar", "google", "a@b.co", "--solo-leer"]),
                         ["accounts", "add", "google", "a@b.co", "--read-only"])
        self.assertEqual(alias.normalizar(["lumen", "reglas", "quitar", "x"]), ["lumen", "rules", "rm", "x"])
        self.assertEqual(alias.normalizar(["hook", "reglas", "--motor", "codex"]), ["hook", "rules", "--engine", "codex"])
        self.assertEqual(alias.normalizar(["lumen", "send", "puede"]), ["lumen", "send", "puede"])  # a message, not a command
        log = (Path(self.tmp) / "_comun" / "alias.log").read_text()
        self.assertIn("enviar -> send", log)
        rc, out, _ = self.alma("aliases")
        self.assertIn("enviar", out)

    def test_config_vieja_y_nueva(self):
        from alma.config import cargar

        f = Path(self.tmp) / "lumen" / "alma.json"
        f.write_text(json.dumps({"motor": "codex", "modelo": "gpt-6-luna", "reglas": {"acme": "solo-claude"},
                                 "claude": {"esfuerzo": "high", "rapido": {"esfuerzo": "low"}}}))
        self.assertEqual(self.alma("lumen", "effort", "medium", "--engine", "claude")[0], 0)
        disco = json.loads(f.read_text())
        self.assertEqual(disco["engine"], "codex")
        self.assertEqual(disco["rules"], {"acme": "claude-only"})
        self.assertEqual(disco["claude"], {"effort": "medium", "fast": {"effort": "low"}})
        c = cargar("lumen").conf
        self.assertEqual((c["motor"], c["reglas"]["acme"], c["claude"]["rapido"]["esfuerzo"]), ("codex", "solo-claude", "low"))
        rc, out, _ = self.alma("--json", "lumen", "config", "get", "claude.fast.effort")
        self.assertEqual(json.loads(out)["valor"], "low")
        rc, out, _ = self.alma("--json", "lumen", "config", "get")  # v1, as the Herdr chat reads it
        self.assertEqual(json.loads(out)["config"]["reglas"], {"acme": "solo-claude"})
        self.assertIn("modelo", json.loads(out)["efectivo"]["codex"])
        rc, out, _ = self.alma("--json", "--v2", "lumen", "config", "get")
        self.assertEqual(json.loads(out)["config"]["rules"], {"acme": "claude-only"})
        self.assertIn("model", json.loads(out)["effective"]["codex"])
        self.assertEqual(self.alma("lumen", "config", "set", "engines.claude.model", "opus")[0], 0)
        self.assertEqual(json.loads(f.read_text())["engines"]["claude"]["model"], "opus")

    def test_modos_de_regla_en_ingles(self):
        self.assertEqual(self.alma("lumen", "rules", "set", "agendar", "needs-go")[0], 0)
        rc, out, _ = self.alma("lumen", "rules")
        self.assertIn("needs-go", out)
        self.assertEqual(json.loads((Path(self.tmp) / "lumen" / "alma.json").read_text())["rules"]["agendar"], "needs-go")
        self.assertEqual(self.alma("lumen", "rules", "rm", "agendar")[0], 0)

    def test_v2(self):
        from alma import alias

        e = {"final": "hola", "sesion": "s1", "motor": "claude", "ms_primer": 3, "desvio": "acme",
             "pendiente": {"pregunta": "¿?", "opciones": [{"tipo": "si", "etiqueta": "Dale", "responder": "Sí · Dale"}]},
             "ui": {"root": "a", "elements": {"a": {"type": "Card", "props": {"title": "x"}}}}}
        v2 = alias.salida_v2(e)
        self.assertEqual((v2["session"], v2["engine"], v2["ms_first"], v2["rerouted"]), ("s1", "claude", 3, "acme"))
        self.assertEqual(v2["pending"]["options"][0], {"kind": "si", "label": "Dale", "reply": "Sí · Dale"})
        self.assertEqual(v2["ui"], e["ui"])  # the json-render spec is left alone
        self.assertEqual(alias.entrada_v1({"text": "x", "engine": "codex", "topic": "t", "attachments": []}),
                         {"texto": "x", "motor": "codex", "tema": "t", "adjuntos": []})
        rc, out, _ = self.alma("--json", "--v2", "ls")
        self.assertIn("agents", json.loads(out))

    def test_comandos_de_persona_en_ingles_y_jobs(self):
        from alma import rules

        ant = ("PENDIENTE: ¿Te preparo el informe cada mañana?\n  Sí · Programar → corro `alma jobs add lumen manana --cron \"0 8 * * *\" "
               "--prompt-file jobs/prompts/manana.md` y `alma lumen effort high --fast`\n  Espera → nada")
        self.assertEqual(rules.comandos_de_persona(self.ag, "Sí · Programar", ant),
                         ['alma jobs add lumen manana --cron "0 8 * * *" --prompt-file jobs/prompts/manana.md', "alma lumen effort high --fast"])
        self.assertEqual(rules.comandos_de_persona(self.ag, "sí", ant.replace("jobs add lumen", "jobs add otro")), ["alma lumen effort high --fast"])
        for cmd in ("alma lumen send hola", "alma jobs add lumen x --every 5m --command true", "alma lumen model opus", "alma accounts"):
            self.assertTrue(rules.evaluar(self.ag, "claude", herramienta="Bash", texto=cmd), cmd)
