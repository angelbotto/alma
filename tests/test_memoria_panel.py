"""«What it remembers»: list, show, correct and forget an agent's memories from the chat, with their source."""
import json
from pathlib import Path

from tests.test_cli import ConCLI


class Memoria(ConCLI):
    def j(self, *args):
        rc, out, _ = self.alma("--json", "lumen", "memory", *args)
        return rc, json.loads(out.strip().splitlines()[-1])

    def test_ver_corregir_y_olvidar(self):
        from alma import memory
        from alma.config import cargar

        ag = cargar("lumen")
        memory.guardar(ag, "cafe", "Toma café sin azúcar", "Sam toma el café negro, sin azúcar.", tipo="preferencia",
                       cita="sin azúcar, por favor", sesion="s-1", motor="claude", titulo="Café")
        rc, d = self.j("ls")
        m = next(x for x in d["memories"] if x["name"] == "cafe")
        self.assertEqual((m["title"], m["type"], m["source"]), ("Café", "preferencia", {"quote": "sin azúcar, por favor", "session": "s-1", "engine": "claude"}))
        self.assertNotIn("body", m)
        self.assertIn("café negro", self.j("show", "cafe")[1]["memory"]["body"])

        rc, d = self.j("edit", "cafe", "--description", "Toma café con un poco de miel", "--body", "Sam toma el café con miel.")
        m = d["memory"]
        self.assertEqual((rc, m["description"], m["body"], m["source"]["quote"], m["title"]),
                         (0, "Toma café con un poco de miel", "Sam toma el café con miel.", "sin azúcar, por favor", "Café"))
        self.assertTrue(m["edited"].endswith("(persona)"))
        indice = (Path(self.tmp) / "lumen" / "memoria" / "MEMORY.md").read_text()
        self.assertIn("— Toma café con un poco de miel", indice)
        self.assertEqual(indice.count("(cafe.md)"), 1)

        rc, d = self.j("forget", "cafe")
        self.assertEqual((rc, d["ok"]), (0, True))
        self.assertNotIn("(cafe.md)", (Path(self.tmp) / "lumen" / "memoria" / "MEMORY.md").read_text())
        rc, out, _ = self.alma("--json", "lumen", "memory", "show", "cafe")
        self.assertEqual(rc, 1)
