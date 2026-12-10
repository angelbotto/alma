"""Errors to a Sentry-compatible tracker and metrics as a Prometheus textfile; both off unless configured."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from tests.test_cli import ConCLI


class Observabilidad(ConCLI):
    def configurar(self, **obs):
        f = Path(self.tmp) / "_comun" / "config.json"
        c = json.loads(f.read_text()) if f.exists() else {}
        c["observability"] = obs
        f.write_text(json.dumps(c))
        from alma import observability
        observability._DSN = None

    def test_apagada_no_escribe_nada(self):
        from alma import observability

        self.configurar()
        observability.sumar("alma_errors_total", component="x")
        self.assertFalse(observability.error("x", mensaje="hola"))
        self.assertFalse((Path(self.tmp) / "_comun" / ".metricas.json").exists())

    def test_metricas_en_textfile(self):
        from alma import observability

        destino = Path(self.tmp) / "textfile" / "alma.prom"
        self.configurar(metrics={"textfile": str(destino)})
        observability.job("lumen", "eco", True, 0, 0)
        observability.job("lumen", "eco", False, 1, 1)
        observability.pedido("lumen", "claude", True, 800, 2000)
        observability.prueba("lumen", "codex", [{"nombre": "a", "pasa": True}, {"nombre": "b", "pasa": False}])
        t = destino.read_text()
        self.assertIn('alma_job_runs_total{agent="lumen",job="eco",ok="true"} 1', t)
        self.assertIn('alma_job_consecutive_failures{agent="lumen",job="eco"} 1', t)
        self.assertIn('alma_request_first_ms_sum{agent="lumen",engine="claude"} 800', t)
        self.assertIn('alma_eval_pass_ratio{agent="lumen",engine="codex"} 0.5', t)
        self.assertIn("# TYPE alma_job_runs_total counter", t)

    def test_error_llega_al_tracker(self):
        from alma import observability

        recibidos = []

        class Tracker(BaseHTTPRequestHandler):
            def do_POST(self):
                recibidos.append((self.path, self.headers.get("X-Sentry-Auth"), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Tracker)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            self.configurar(errors={"dsn_command": ["echo", f"http://clavepub@127.0.0.1:{srv.server_port}/7"]})
            try:
                raise RuntimeError("se rompió")
            except RuntimeError as e:
                self.assertTrue(observability.error("server", e, agent="lumen"))
        finally:
            srv.shutdown()
        ruta, auth, evento = recibidos[0]
        self.assertEqual(ruta, "/api/7/store/")
        self.assertIn("sentry_key=clavepub", auth)
        self.assertEqual(evento["exception"]["values"][0]["value"], "se rompió")
        self.assertEqual(evento["tags"]["agent"], "lumen")
