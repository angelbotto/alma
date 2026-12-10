"""The JSON contract the chat's jobs panel uses: ls, pause, resume, run (now, detached), log."""
import json
import time
from pathlib import Path

from tests.test_cli import ConCLI


class Panel(ConCLI):
    def j(self, *args):
        rc, out, err = self.alma("--json", "jobs", *args)
        return rc, json.loads(out.strip().splitlines()[-1]) if out.strip() else {}

    def test_contrato(self):
        (Path(self.tmp) / "_comun" / "config.json").write_text(json.dumps({"usuario": "Sam"}))
        self.assertEqual(self.alma("jobs", "add", "lumen", "eco", "--every", "1h", "--command", "echo hola", "--deliver", "none")[0], 0)

        rc, d = self.j("pause", "lumen", "eco")
        self.assertEqual((rc, d["v"], d["enabled"]), (0, 2, False))
        rc, d = self.j("ls", "lumen")
        fila = d["jobs"][0]
        self.assertEqual((fila["name"], fila["enabled"], fila["kind"], fila["schedule_text"], fila["running"]), ("eco", False, "command", "cada 1h", False))
        self.assertEqual(self.j("resume", "lumen", "eco")[1]["enabled"], True)

        rc, d = self.j("run", "lumen", "eco")
        self.assertEqual(rc, 0)
        rc, d = self.j("log", "lumen", "eco")
        corrida = d["runs"][0]
        self.assertEqual((corrida["ok"], corrida["output_preview"]), (True, "hola"))
        rc, d = self.j("log", "lumen", "eco", "--run", corrida["id"])
        self.assertEqual(d["run"]["text"].strip(), "hola")
        self.assertEqual(self.j("ls", "lumen")[1]["jobs"][0]["last_output_preview"], "hola")

        rc, d = self.j("run", "lumen", "eco", "--detach")
        self.assertEqual((rc, d["started"]), (0, True))
        for _ in range(100):
            if len(self.j("log", "lumen", "eco")[1]["runs"]) == 2:
                break
            time.sleep(0.1)
        self.assertEqual(len(self.j("log", "lumen", "eco")[1]["runs"]), 2)

    def test_el_agente_no_pausa_sus_jobs(self):
        from alma import rules
        from alma.config import cargar

        motivo = rules.evaluar(cargar("lumen"), "claude", herramienta="Bash", texto='{"command": "alma jobs pause lumen eco"}', consumir=False)
        self.assertIn("decide", motivo)
