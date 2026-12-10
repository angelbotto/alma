"""Quota per engine account, warnings when it runs low, and switching to the agent's fallback (never across a
claude-only rule)."""
import json
from pathlib import Path
from unittest import mock

from tests.test_cli import ConCLI


class Cupo(ConCLI):
    def cupo(self, claude, codex):
        filas = [{"provider": "claude", "account": "ana@x.com", "active": True, "windows": [{"label": "7d", "used": claude}]},
                 {"provider": "codex", "account": "ana@y.com", "active": True, "windows": [{"label": "7d", "used": codex}]}]
        f = Path(self.tmp) / "_comun" / "config.json"
        c = json.loads(f.read_text()) if f.exists() else {}
        c["quota"] = {"command": ["echo", json.dumps(filas)], "accounts": {"claude:normal": "ana@x.com"}}
        f.write_text(json.dumps(c))
        from alma import quota
        quota._CACHE.update(t=0, filas=None)

    def test_ver_cupo_por_cuenta(self):
        self.cupo(50, 96)
        rc, out, _ = self.alma("--json", "quota")
        d = json.loads(out)
        nivel = {(a["engine"], a["account"]): (a["used"], a["level"]) for a in d["accounts"]}
        self.assertEqual(nivel[("claude", "normal")], (50, "ok"))
        self.assertEqual(nivel[("codex", "normal")], (96, "full"))

    def test_cambia_al_respaldo_pero_no_saca_acme_de_claude(self):
        from alma import quota
        from alma.config import cargar, opciones

        self.assertEqual(self.alma("lumen", "rules", "set", "acme", "claude-only")[0], 0)
        self.assertEqual(self.alma("lumen", "config", "set", "quota_fallback", '[{"engine": "codex"}]')[0], 0)
        self.assertEqual(self.alma("lumen", "config", "set", "quota_fallback", '[{"engine": "nada"}]')[0], 1)
        ag = cargar("lumen")
        op = opciones(ag, motor="claude")
        self.cupo(97, 20)
        nuevo, aviso = quota.desviar(ag, op, {"texto": "resume mi agenda"})
        self.assertEqual((nuevo.motor, aviso["from"], aviso["to"], aviso["used"]), ("codex", "claude:normal", "codex:normal", 97))
        nuevo, aviso = quota.desviar(ag, op, {"texto": "revisa el board de Acme"})
        self.assertEqual((nuevo.motor, aviso), ("claude", None))
        nuevo, aviso = quota.desviar(ag, op, {"texto": "hola", "motor": "claude"})
        self.assertEqual((nuevo.motor, aviso), ("claude", None))
        self.cupo(60, 20)
        self.assertEqual(quota.desviar(ag, op, {"texto": "hola"})[1], None)

    def test_avisa_al_cruzar_umbral_y_al_volver(self):
        from alma import quota

        self.cupo(50, 20)
        self.assertEqual(quota.revisar(), [])
        self.cupo(85, 20)
        m = quota.revisar()
        self.assertEqual(len(m), 1)
        self.assertIn("acercándose al límite", m[0])
        self.assertEqual(quota.revisar(), [])
        self.cupo(96, 20)
        self.assertIn("casi sin cupo", quota.revisar()[0])
        self.cupo(10, 20)
        self.assertIn("con margen otra vez", quota.revisar()[0])

    def test_el_servidor_cambia_de_motor_y_lo_cuenta(self):
        from alma import observability, server
        from alma.config import cargar

        self.assertEqual(self.alma("lumen", "config", "set", "quota_fallback", '[{"engine": "codex"}]')[0], 0)
        self.cupo(97, 20)
        from alma import quota
        quota.filas()
        visto = {}

        class Sesion:
            id, transcript = "s", None

            def enviar(self, texto, trozo, **kw):
                trozo("hola")
                return "hola"

        srv = server.Servidor(cargar("lumen"))
        with mock.patch.object(server.Servidor, "obtener", lambda self, op, p: (visto.setdefault("motor", op.motor) and "k",
                                                                                 {"sesion": Sesion(), "lock": __import__("threading").Lock(), "indice": set()})), \
                mock.patch.object(observability, "sumar") as sumar, mock.patch.object(observability, "pedido"):
            eventos = []
            srv.atender({"texto": "hola"}, eventos.append)
        fin = eventos[-1]
        self.assertEqual((visto["motor"], fin["cupo"]["to"]), ("codex", "codex:normal"))
        sumar.assert_any_call("alma_quota_switches_total", agent="lumen", **{"from": "claude:normal", "to": "codex:normal"})
