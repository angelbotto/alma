import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent


class Cron(unittest.TestCase):
    def test_horarios(self):
        from alma.cron import Cron

        c = Cron("50 7 * * *")
        self.assertEqual(c.anterior(datetime(2026, 12, 9, 9, 0)), datetime(2026, 12, 9, 7, 50))
        self.assertEqual(c.siguiente(datetime(2026, 12, 9, 7, 50)), datetime(2026, 12, 10, 7, 50))
        viernes = Cron("45 17 * * 5")
        self.assertEqual(viernes.siguiente(datetime(2026, 12, 9, 12, 0)), datetime(2026, 12, 11, 17, 45))
        self.assertTrue(Cron("*/15 8-18 * * 1-5").coincide(datetime(2026, 12, 9, 8, 45)))
        self.assertFalse(Cron("*/15 8-18 * * 1-5").coincide(datetime(2026, 12, 12, 8, 45)))  # sábado
        domingo = Cron("0 10 * * 7")
        self.assertTrue(domingo.coincide(datetime(2026, 12, 13, 10, 0)))
        uno_o_lunes = Cron("0 9 1 * 1")  # cron: día 1 O lunes
        self.assertTrue(uno_o_lunes.coincide(datetime(2026, 12, 14, 9, 0)))
        self.assertTrue(uno_o_lunes.coincide(datetime(2027, 1, 1, 9, 0)))
        for malo in ("61 * * * *", "* * *", "5-1 * * * *"):
            with self.assertRaises(ValueError):
                Cron(malo)


class Jobs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.chat = Path(self.tmp) / "chat"
        os.environ.update({"ALMA_HOME": self.tmp, "ALMA_HERDR_CHAT_HOST": "local", "ALMA_HERDR_CHAT_DIR": str(self.chat)})
        shutil.copytree(REPO / "examples" / "toy", Path(self.tmp) / "lumen")
        (Path(self.tmp) / "_comun").mkdir()
        (Path(self.tmp) / "_comun" / "config.json").write_text(json.dumps({"usuario": "Sam", "channel": "herdr"}))
        from alma.config import cargar

        self.ag = cargar("lumen")

    def tearDown(self):
        for k in ("ALMA_HERDR_CHAT_HOST", "ALMA_HERDR_CHAT_DIR"):
            os.environ.pop(k, None)
        shutil.rmtree(self.tmp)

    def nuevo(self, nombre, **kw):
        from alma import jobs

        a = dict(cron=None, every=None, at=None, title=None, prompt=None, prompt_file=None, command=None, engine=None,
                 deliver=None, deliver_when=None, context_from=None, fast=False, disabled=False, replace=False,
                 alert_after=None, timeout=None, catchup_minutes=None)
        a.update(kw)
        return jobs.nuevo(self.ag, nombre, SimpleNamespace(**a))

    def test_vence_una_vez_por_horario(self):
        from alma import jobs

        j = self.nuevo("manana", cron="50 7 * * *", prompt="hola")
        self.assertIsNone(jobs.vence(j, {}, datetime(2026, 12, 9, 7, 49)))
        slot = jobs.vence(j, {}, datetime(2026, 12, 9, 8, 30))  # se recupera si el equipo estaba dormido
        self.assertEqual(slot, datetime(2026, 12, 9, 7, 50))
        self.assertIsNone(jobs.vence(j, {"slot": slot.isoformat()}, datetime(2026, 12, 9, 8, 31)))
        self.assertIsNone(jobs.vence(j, {}, datetime(2026, 12, 9, 11, 0)))  # pasó la ventana de recuperación
        cada = self.nuevo("cada", every="30m", command=["true"])
        self.assertTrue(jobs.vence(cada, {}, datetime(2026, 12, 9, 8, 0)))
        self.assertIsNone(jobs.vence(cada, {"slot": "2026-12-09T08:00"}, datetime(2026, 12, 9, 8, 29)))
        self.assertTrue(jobs.vence(cada, {"slot": "2026-12-09T08:00"}, datetime(2026, 12, 9, 8, 30)))
        una = self.nuevo("una", at="2026-12-10T08:00", command=["true"])
        self.assertIsNone(jobs.vence(una, {}, datetime(2026, 12, 10, 7, 59)))
        self.assertTrue(jobs.vence(una, {}, datetime(2026, 12, 10, 9, 0)))
        self.assertIsNone(jobs.vence(una, {"slot": "2026-12-10T08:00"}, datetime(2026, 12, 11, 9, 0)))
        apagado = self.nuevo("apagado", cron="* * * * *", prompt="x", disabled=True)
        self.assertIsNone(jobs.vence(apagado, {}, datetime(2026, 12, 9, 8, 0)))

    def test_valida_al_crear(self):
        with self.assertRaises(SystemExit):
            self.nuevo("sin-horario", prompt="x")
        with self.assertRaises(SystemExit):
            self.nuevo("dos-cosas", cron="0 8 * * *", prompt="x", command=["true"])
        with self.assertRaises(SystemExit):
            self.nuevo("Mal Nombre", cron="0 8 * * *", prompt="x")
        self.nuevo("bien", cron="0 8 * * *", prompt="x")
        with self.assertRaises(SystemExit):
            self.nuevo("bien", cron="0 9 * * *", prompt="x")
        self.assertEqual(self.nuevo("bien", cron="0 9 * * *", prompt="x", replace=True)["schedule"], {"cron": "0 9 * * *"})

    def test_corre_registra_y_entrega_una_sola_vez(self):
        from alma import jobs

        self.nuevo("eco", every="1h", command=["echo", "Baloto: sin sorteo nuevo"])
        r = jobs.correr(self.ag, "eco", slot=datetime(2026, 12, 9, 8, 0))
        self.assertTrue(r["ok"])
        lineas = [json.loads(l) for l in (self.chat / "lumen.jsonl").read_text().splitlines()]
        self.assertEqual(len(lineas), 1)
        self.assertEqual((lineas[0]["rol"], lineas[0]["texto"], lineas[0]["origen"]["job"]), ("agente", "Baloto: sin sorteo nuevo", "eco"))
        est = jobs.estado(self.ag, "eco")
        self.assertEqual((est["pending"], est["fails"], est["slot"]), ([], 0, "2026-12-09T08:00:00"))
        # Un reintento tras una respuesta perdida no duplica el mensaje.
        est["pending"] = [r["id"]]
        jobs.guardar_estado(self.ag, "eco", est)
        jobs.entregar_pendientes(self.ag, jobs.leer(self.ag, "eco"))
        self.assertEqual(len((self.chat / "lumen.jsonl").read_text().splitlines()), 1)

    def test_salida_vacia_no_molesta(self):
        from alma import jobs

        self.nuevo("callado", every="5m", command=["true"])
        jobs.correr(self.ag, "callado")
        self.assertFalse((self.chat / "lumen.jsonl").exists())
        self.assertEqual(len((jobs.estado_dir(self.ag, "callado") / "runs.jsonl").read_text().splitlines()), 1)
        self.assertEqual(list((jobs.estado_dir(self.ag, "callado") / "out").iterdir()), [])

    def test_guarda_las_ultimas_salidas(self):
        from unittest import mock

        from alma import jobs

        self.nuevo("charla", every="5m", command=["echo", "hola"], deliver="none")
        with mock.patch.object(jobs, "GUARDAR_SALIDAS", 3):
            for _ in range(5):
                jobs.correr(self.ag, "charla")
        d = jobs.estado_dir(self.ag, "charla")
        self.assertEqual(len(list((d / "out").iterdir())), 3)
        self.assertEqual(len((d / "runs.jsonl").read_text().splitlines()), 5)
        self.assertTrue(Path(jobs.estado(self.ag, "charla")["last_output"]).exists())

    def test_reintenta_hasta_que_llega_y_avisa_al_tercer_fallo(self):
        from alma import jobs

        self.nuevo("roto", every="5m", command=["sh", "-c", "echo se cayó; exit 3"], alert_after=2)
        os.environ["ALMA_HERDR_CHAT_DIR"] = "/dev/null/no-se-puede"
        jobs.correr(self.ag, "roto")
        est = jobs.estado(self.ag, "roto")
        self.assertEqual((est["fails"], len(est["pending"]), est["delivery_fails"]), (1, 1, 1))
        jobs.correr(self.ag, "roto")
        alertas = (Path(self.tmp) / "_comun" / "jobs-alertas.log").read_text()
        self.assertIn("lumen/roto: 2 corridas fallidas seguidas", alertas)
        self.assertFalse(jobs.estado(self.ag, "roto")["alerted"])  # el aviso tampoco llegó: se reintenta
        os.environ["ALMA_HERDR_CHAT_DIR"] = str(self.chat)
        jobs.entregar_pendientes(self.ag, jobs.leer(self.ag, "roto"))
        jobs.alertar_si_hace_falta(self.ag, jobs.leer(self.ag, "roto"))
        lineas = [json.loads(l) for l in (self.chat / "lumen.jsonl").read_text().splitlines()]
        self.assertEqual(len([l for l in lineas if l["origen"]["kind"] == "job"]), 2)
        self.assertTrue(all("falló" in l["texto"] for l in lineas if l["origen"]["kind"] == "job"))
        self.assertEqual(len([l for l in lineas if l["origen"]["kind"] == "alert"]), 1)
        self.assertEqual(jobs.estado(self.ag, "roto")["pending"], [])


if __name__ == "__main__":
    unittest.main()
