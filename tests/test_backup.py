"""Encrypted backup with restic: credentials in plain text stay out, the snapshot reads back."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from tests.test_cli import ConCLI


@unittest.skipUnless(shutil.which("restic"), "restic no está instalado")
class Respaldo(ConCLI):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.tmp).parent / (Path(self.tmp).name + "-repo")
        c = Path(self.tmp) / "_comun" / "config.json"
        conf = json.loads(c.read_text()) if c.exists() else {}
        conf["backup"] = {"repo": str(self.repo), "password_command": ["echo", "clave-de-prueba"], "exclude": ["lumen/grande"]}
        c.write_text(json.dumps(conf))
        base = Path(self.tmp)
        (base / "_cuentas" / "pases" / "lumen-claude").mkdir(parents=True)
        (base / "_cuentas" / "pases" / "lumen-claude" / "google-x.json").write_text('{"token": "en-claro"}')
        (base / "lumen" / ".env").write_text("API_KEY=en-claro")
        (base / "lumen" / "grande").mkdir()
        (base / "lumen" / "grande" / "x.bin").write_text("x")

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)
        super().tearDown()

    def test_respalda_sin_credenciales_y_restaura(self):
        from alma import backup

        r = backup.correr()
        self.assertTrue(r["ok"])
        self.assertTrue(r["repo_nuevo"])
        self.assertGreaterEqual(r["restaurados"], 2)
        ls = subprocess.run(["restic", "ls", "latest"], env=backup._env(backup.conf()), capture_output=True, text=True).stdout
        self.assertIn("SOUL.md", ls)
        for fuera in ("pases", ".env", "grande"):
            self.assertNotIn(fuera, ls)
        self.assertEqual(len(backup.estado()), 1)
        self.assertFalse(backup.correr()["repo_nuevo"])

    def test_clave_equivocada_falla_con_motivo(self):
        from alma import backup

        backup.correr()
        c = json.loads((Path(self.tmp) / "_comun" / "config.json").read_text())
        c["backup"]["password_command"] = ["echo", "otra"]
        (Path(self.tmp) / "_comun" / "config.json").write_text(json.dumps(c))
        rc, out, _ = self.alma("backup", "run")
        self.assertEqual(rc, 1)
        self.assertIn("Respaldo de Alma falló", out)
