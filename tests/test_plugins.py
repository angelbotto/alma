"""Plugins by folder: what ships in the repo and what the user adds under _comun/plugins/<kind>/ (theirs win)."""
import json
import os
import stat
from pathlib import Path

from tests.test_cli import ConCLI


class Plugins(ConCLI):
    def plugin(self, kind, nombre, contenido, ejecutable=False):
        d = Path(self.tmp) / "_comun" / "plugins" / kind
        f = d / nombre
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(contenido)
        if ejecutable:
            f.chmod(f.stat().st_mode | stat.S_IXUSR)
        return f

    def test_lo_que_viene_y_lo_tuyo(self):
        from alma import plugins

        r = plugins.resumen()
        for kind, nombre in (("engines", "claude"), ("engines", "codex"), ("connectors", "google"), ("channels", "herdr"),
                             ("rules", "borrar"), ("tools", "lin")):
            self.assertIn(nombre, [p["name"] for p in r[kind]], kind)
        self.assertNotIn("base", plugins.listar("engines"))
        self.plugin("rules", "publicar.json", json.dumps({"description": "Publicar en redes", "text": [r"\bpostiz\s+post\b"]}))
        self.assertIn("publicar", plugins.listar("rules"))
        self.assertEqual(self.alma("lumen", "rules", "set", "publicar", "needs-go")[0], 0)
        from alma import rules
        from alma.config import cargar

        ag = cargar("lumen")
        self.assertTrue(rules.evaluar(ag, "claude", herramienta="Bash", texto="postiz post --text hola"))
        self.assertFalse(rules.evaluar(ag, "claude", herramienta="Bash", texto="postiz list"))

    def test_reglas_de_infra_y_la_mas_estricta_manda(self):
        from alma import rules
        from alma.config import cargar

        for clave, modo in (("cambios-infra", "needs-go"), ("borrado-destructivo", "forbidden")):
            self.assertEqual(self.alma("lumen", "rules", "set", clave, modo)[0], 0)
        ag = cargar("lumen")

        def motivo(cmd):
            return rules.evaluar(ag, "claude", herramienta="Bash", texto=json.dumps({"command": cmd}), consumir=False)

        self.assertIn("cambios-infra", motivo("ssh nas 'sudo -n /usr/local/bin/docker restart gatus'"))
        self.assertIn("cambios-infra", motivo("curl -X DELETE \"https://api.cloudflare.com/client/v4/zones/x\""))
        self.assertIn("borrado-destructivo", motivo("docker volume rm datos"))
        for lectura in ("docker ps -a", "docker logs gatus | grep stop", "last reboot", "systemctl status nginx", "tailscale status"):
            self.assertIsNone(motivo(lectura), lectura)

    def test_canal_tuyo_recibe_las_entregas(self):
        from alma import channel

        bandeja = Path(self.tmp) / "bandeja.jsonl"
        self.plugin("channels", "archivo/channel", f"""#!/bin/sh
cat >> {bandeja}
echo '{{"ok": true}}'
""", ejecutable=True)
        self.assertEqual(channel.call("archivo", {"action": "deliver", "agent": "lumen", "id": "x", "text": "hola"}), {"ok": True})
        self.assertIn('"text": "hola"', bandeja.read_text())
        self.assertFalse(channel.call("no-existe", {})["ok"])

    def test_herramienta_entra_en_las_instrucciones_y_el_path(self):
        from alma import generate
        from alma.config import cargar
        from engines.base import entorno

        self.plugin("tools", "clima/TOOL.md", "## Clima\nUsa `clima hoy`.")
        (Path(self.tmp) / "_comun" / "plugins" / "tools" / "clima" / "bin").mkdir()
        self.assertEqual(self.alma("lumen", "config", "set", "tools", "clima,lin")[0], 0)
        self.assertEqual(self.alma("lumen", "config", "set", "tools", "nada")[0], 1)
        ag = cargar("lumen")
        texto = generate.texto(ag, "claude")
        self.assertIn("Usa `clima hoy`.", texto)
        self.assertIn("lin mine --json", texto)
        self.assertIn(str(Path(self.tmp) / "_comun" / "plugins" / "tools" / "clima" / "bin"), entorno(ag, "claude")["PATH"].split(os.pathsep))

    def test_motor_tuyo(self):
        from engines import MOTORES, motor

        self.plugin("engines", "eco.py", "from engines.claude import MOTOR as _C\nclass Eco(type(_C)):\n    nombre = 'eco'\nMOTOR = Eco()\n")
        self.assertIn("eco", MOTORES)
        self.assertEqual(motor("eco").nombre, "eco")
        rc, out, _ = self.alma("--json", "plugins")
        self.assertIn("eco", [p["name"] for p in json.loads(out)["plugins"]["engines"]])
