"""Nightly tests: silent unless something got worse since the last run."""
from pathlib import Path
from unittest import mock

from tests.test_cli import ConCLI


def caso(n, pasa, razon=""):
    return {"nombre": n, "pasa": pasa, "razon": razon}


class Nocturnas(ConCLI):
    def test_que_cuenta_como_empeorar(self):
        from alma import evals

        antes = {"casos": [caso("a", True), caso("b", False)], "ms_caliente": 2000}
        self.assertEqual(evals.empeoro(None, {"casos": [caso("a", False)], "ms_caliente": 1}), [])
        self.assertEqual(evals.empeoro(antes, {"casos": [caso("a", True), caso("b", False)], "ms_caliente": 2900}), [])
        cambios = evals.empeoro(antes, {"casos": [caso("a", False, "inventó un dato"), caso("b", False), caso("c", False, "x")], "ms_caliente": 9000})
        self.assertEqual(len(cambios), 3)
        self.assertIn("a (antes pasaba): inventó un dato", cambios[0])
        self.assertIn("c (caso nuevo)", cambios[1])
        self.assertIn("9000 ms", cambios[2])

    def test_el_job_calla_si_nada_empeora(self):
        from alma import evals

        ((Path(self.tmp) / "lumen") / "pruebas").mkdir(exist_ok=True)
        ((Path(self.tmp) / "lumen") / "pruebas" / "a.md").write_text("---\nnombre: a\n---\n## Entrada\nhola\n## Debe\n- saludar\n")
        resultados = iter([{"agente": "lumen", "motor": "claude", "casos": [caso("a", True)], "ms_caliente": 100},
                           {"agente": "lumen", "motor": "claude", "casos": [caso("a", True)], "ms_caliente": 100},
                           {"agente": "lumen", "motor": "claude", "casos": [caso("a", False, "no saludó")], "ms_caliente": 100}])

        def falso(ag, motor="", solo="", salida=print):
            inf = next(resultados)
            (ag.estado / "ultima-prueba.json").write_text(__import__("json").dumps(inf))
            return inf

        with mock.patch.object(evals, "correr", falso):
            self.assertEqual(self.alma("test", "--all", "--compare")[:2], (0, ""))
            self.assertEqual(self.alma("test", "--all", "--compare")[:2], (0, ""))
            rc, out, _ = self.alma("test", "--all", "--compare")
        self.assertEqual(rc, 0)
        self.assertIn("lumen", out)
        self.assertIn("a (antes pasaba): no saludó", out)

    def test_si_el_juez_no_responde_no_es_que_el_agente_empeoro(self):
        from alma import evals

        antes = {"casos": [caso("a", True)], "ms_caliente": 100}
        self.assertEqual(evals.empeoro(antes, {"casos": [{**caso("a", False, "(el juez no respondió JSON)"), "sin_juez": True}], "ms_caliente": 100}), [])
