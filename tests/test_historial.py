"""History search across the agent's Claude and Codex sessions and a migrated store (Hermes), never handing a
claude-only conversation to another engine."""
import json
import os
import re
import sqlite3
from pathlib import Path
from unittest import mock

from tests.test_cli import ConCLI


class Historial(ConCLI):
    def setUp(self):
        super().setUp()
        from alma import history
        from alma.config import cargar

        self.assertEqual(self.alma("lumen", "rules", "set", "acme", "claude-only")[0], 0)
        self.ag = cargar("lumen")
        casa = Path(self.tmp) / "casa"
        slug = re.sub(r"[^a-zA-Z0-9]", "-", str(self.ag.dir))
        d = casa / ".claude" / "projects" / slug
        d.mkdir(parents=True)
        (d / "s-claude.jsonl").write_text("\n".join(json.dumps(e) for e in [
            {"type": "user", "message": {"content": "¿Cómo quedó la reunión con Globex de Acme?"}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "La reunión con Globex quedó para el jueves."}]}}]) + "\n")
        r = casa / ".codex" / "sessions" / "2026" / "12" / "01"
        r.mkdir(parents=True)
        (r / "rollout-1.jsonl").write_text("\n".join(json.dumps(e) for e in [
            {"type": "session_meta", "payload": {"cwd": str(self.ag.dir), "id": "s-codex"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Arma la reunion de presupuesto"}]}}]) + "\n")
        (r / "rollout-2.jsonl").write_text(json.dumps({"type": "session_meta", "payload": {"cwd": "/otro", "id": "ajena"}}) + "\n"
                                           + json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "reunión ajena"}]}}) + "\n")
        db = Path(self.tmp) / "hermes-lumen.db"
        c = sqlite3.connect(db)
        c.executescript("create table sessions (id text, started_at real, title text);"
                        "create table messages (id integer primary key, session_id text, role text, content text);"
                        "insert into sessions values ('s-hermes', 1790000000, 'Viejo');"
                        "insert into messages (session_id, role, content) values ('s-hermes', 'user', 'La REUNIÓN del NAS caído');"
                        "insert into messages (session_id, role, content) values ('s-hermes', 'tool', 'reunión en una herramienta');")
        c.commit()
        c.close()
        f = Path(self.tmp) / "_comun" / "config.json"
        f.write_text(json.dumps({"history": {"sources": [{"kind": "hermes", "path": str(Path(self.tmp) / "hermes-{agent}.db")}]}}))
        self.parches += [mock.patch("pathlib.Path.home", return_value=casa),
                         mock.patch("engines.claude.CUENTAS", casa / "nada"), mock.patch("engines.codex.CUENTAS", casa / "nada"),
                         mock.patch("engines.codex.CODEX", casa / ".codex"), mock.patch.object(history, "CACHE", casa / "cache.json")]
        for p in self.parches[-5:]:
            p.start()

    def test_busca_en_los_tres_sin_tildes_ni_mayusculas(self):
        from alma import history

        r = history.buscar(self.ag, "reunion")
        self.assertEqual({x["engine"]: x["session"] for x in r["results"]}, {"claude": "s-claude", "codex": "s-codex", "hermes": "s-hermes"})
        self.assertEqual(next(x for x in r["results"] if x["engine"] == "claude")["matches"], 2)
        self.assertEqual(next(x for x in r["results"] if x["engine"] == "hermes")["matches"], 1)
        self.assertEqual(history.buscar(self.ag, "reunión nas")["total"], 1)
        self.assertEqual(history.buscar(self.ag, "reunion", excluir="s-codex")["total"], 2)

    def test_codex_no_ve_lo_solo_claude(self):
        from alma import history

        r = history.buscar(self.ag, "reunion", motor="codex", excluir="en-curso")
        self.assertEqual(({x["session"] for x in r["results"]}, r["hidden_claude_only"]), ({"s-codex", "s-hermes"}, 1))
        with self.assertRaises(SystemExit):
            history.mostrar(self.ag, "s-claude", motor="codex")
        self.assertEqual(history.mostrar(self.ag, "s-claude")["count"], 2)

    def test_desde_la_sesion_del_agente_el_motor_no_se_elige(self):
        with mock.patch.dict(os.environ, {"ALMA_AGENTE": "lumen", "ALMA_MOTOR": "codex", "ALMA_SESION": "x"}):
            rc, out, _ = self.alma("--json", "history", "search", "globex")
        d = json.loads(out)
        self.assertEqual((rc, d["total"], d["hidden_claude_only"]), (0, 0, 1))
        rc, out, _ = self.alma("--json", "lumen", "history", "search", "globex")
        self.assertEqual(json.loads(out)["total"], 1)

    def test_sin_permiso_para_la_cache_igual_busca(self):
        from alma import history

        with mock.patch.object(Path, "write_text", side_effect=PermissionError("sandbox")):
            self.assertEqual(history.buscar(self.ag, "presupuesto")["total"], 1)

    def test_desde_codex_la_conversacion_en_curso_no_cuenta(self):
        from alma import history

        self.assertEqual(history.buscar(self.ag, "presupuesto", motor="codex")["total"], 0)
        self.assertEqual(history.buscar(self.ag, "presupuesto", motor="codex", excluir="otra")["total"], 1)
        self.assertEqual(history.buscar(self.ag, "presupuesto")["total"], 1)
