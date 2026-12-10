"""Warm sessions. One small server per agent keeps engine processes alive so a message does not pay a cold start.

Socket: <agent>/.alma/alma.sock. Protocol, one JSON object per line:
  in : {"texto": "...", "motor": "", "modelo": "", "cuenta": "", "esfuerzo": "", "rapido": true,
        "tema": "principal", "nuevo": false, "efimera": false, "seguir": false, "formato": ""}
       formato "rico": the channel draws rich answers; the session gets channels/RICH-FORMAT.md once
       adjuntos: [{"nombre", "tipo", "b64" | "ruta"}]: files the engine really gets (see alma/adjuntos.py)
       efimera: a test session (no memory); it closes after the answer unless seguir (more turns follow)
  out: {"acuse": "..."}            the first text is slow to come: tell the person we are on it
       {"aprobado": "..."}         the text was the person's «sí» to a PENDIENTE: Alma granted the GO and ran the
                                   person-only commands it named (what ran and how it went)
       {"delta": "..."}            a chunk of the answer as it streams
       {"final": "...", "sesion": "...", "motor": "...", "ms_primer": 0, "ms_total": 0, "desvio": "acme",
        "ui": {...}, "pendiente": {...}, "avisos": [...]}
                                   desvio (optional): the solo-claude rule that moved a request with no engine to Claude
                                   ui, pendiente, avisos (optional): the answer's rich parts, see alma/canal.py
       {"error": "..."}
"""
import json
import os
import socket
import socketserver
import subprocess
import sys
import threading
import time

from . import accounts, attachments, generate, memory, rich, rules
from .config import BIN, Agente, cargar, escribir, leer_json, opciones

INACTIVA = 20 * 60  # close a warm session after this long without messages
APAGAR = 60 * 60  # stop the server after this long without messages
ACUSE = 2.5  # seconds without text before sending the acknowledgement
MAXIMO = 4  # warm sessions per agent


def socket_de(ag: Agente) -> str:
    return str(ag.estado / "alma.sock")



def resolver(ag, pedido: dict):
    """Engine options for a request, the block reason if any, and the solo-claude rule that moved it to Claude.
    A request that names no engine and touches a Claude-only topic goes to Claude instead of being refused."""
    texto = pedido.get("texto", "")
    op = opciones(ag, motor=pedido.get("motor"), modelo=pedido.get("modelo"), cuenta=pedido.get("cuenta"),
                  esfuerzo=pedido.get("esfuerzo"), rapido=pedido.get("rapido", True))
    op.efimera = bool(pedido.get("efimera"))
    bloqueo = rules.evaluar(ag, op.motor, texto=texto)
    tema = rules.solo_claude(ag, texto) if bloqueo and op.motor != "claude" and not pedido.get("motor") else None
    if tema and not rules.evaluar(ag, "claude", texto=texto):
        claude = opciones(ag, motor="claude", rapido=pedido.get("rapido", True))
        claude.efimera = bool(pedido.get("efimera"))
        return claude, None, tema
    return op, bloqueo, None

class Servidor:
    def __init__(self, ag: Agente):
        self.ag = ag
        self.sesiones = {}  # clave -> dict(sesion, lock, usado, motor, indice)
        self.lock = threading.Lock()
        self.ultimo = time.time()

    def estado(self) -> dict:
        return leer_json(self.ag.estado / "sesiones.json")

    def guardar_estado(self, est):
        escribir(self.ag.estado / "sesiones.json", json.dumps(est, indent=1))

    def clave(self, op, pedido):
        from engines import motor

        m = motor(op.motor)
        partes = [op.motor, op.cuenta, pedido.get("tema") or "principal"]
        if not getattr(m, "modelo_por_mensaje", False):
            partes.insert(1, op.modelo)
        if not getattr(m, "esfuerzo_por_mensaje", False):
            partes.insert(1, op.esfuerzo)
        return "enviar:" + ":".join(p or "-" for p in partes)

    def obtener(self, op, pedido):
        from engines import motor

        clave = self.clave(op, pedido)
        with self.lock:
            s = self.sesiones.get(clave)
            if s and (pedido.get("nuevo") or not s["sesion"].viva()):
                self.cerrar(clave)
                s = None
            if not s:
                if len(self.sesiones) >= MAXIMO:
                    self.cerrar(min(self.sesiones, key=lambda k: self.sesiones[k]["usado"]))
                generate.generar(self.ag)
                est = self.estado()
                if pedido.get("nuevo"):
                    est.pop(clave, None)
                sesion = motor(op.motor).sesion(self.ag, op, est, clave)
                self.guardar_estado(est)
                s = {"sesion": sesion, "lock": threading.Lock(), "usado": time.time(), "motor": op.motor,
                     "indice": set(memory.indice(self.ag).splitlines()), "efimera": pedido.get("efimera")}
                self.sesiones[clave] = s
            s["usado"] = time.time()
            return clave, s

    def cerrar(self, clave):
        s = self.sesiones.pop(clave, None)
        if not s:
            return
        s["sesion"].cerrar()
        if s.get("efimera"):
            est = self.estado()
            if est.pop(clave, None) is not None:
                self.guardar_estado(est)
        elif s["sesion"].transcript:
            subprocess.Popen([sys.executable, str(BIN), "summarize", self.ag.nombre, "--engine", s["motor"], "--transcript", s["sesion"].transcript],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def atender(self, pedido, emitir):
        self.ultimo = time.time()
        imagenes = []
        if pedido.get("adjuntos"):
            # Converted first: what a document says can move the request to Claude (a solo-claude topic) or block it.
            emitir({"acuse": "Leyendo los adjuntos…"})
            try:
                extra, imagenes = attachments.preparar(self.ag, pedido["adjuntos"], lambda t: emitir({"acuse": t}))
            except attachments.Rechazo as e:
                emitir({"error": f"adjuntos: {e}"})
                return
            pedido = {**pedido, "texto": extra + "\n\n" + pedido.get("texto", "")}
        op, bloqueo, desvio = resolver(self.ag, pedido)
        if bloqueo:
            emitir({"final": bloqueo, "motor": op.motor, "bloqueado": True, "ms_primer": 0, "ms_total": 0})
            return
        from . import quota

        try:
            op, cupo = quota.desviar(self.ag, op, pedido, esperar=False)
        except Exception:  # noqa: BLE001 — a quota lookup never blocks an answer
            cupo = None
        t0 = time.time()
        primero = threading.Event()
        acuse = threading.Timer(ACUSE, lambda: primero.is_set() or emitir({"acuse": "Voy con eso…"}))
        acuse.daemon = True
        acuse.start()
        ms = {}

        def trozo(t):
            if not primero.is_set():
                primero.set()
                ms["primer"] = int((time.time() - t0) * 1000)
            emitir({"delta": t})

        clave, s = self.obtener(op, pedido)
        texto = pedido.get("texto", "")
        # The request came from the person's channel: their «sí» to a PENDIENTE is the GO.
        anterior = s.get("ultima")
        if anterior is None and s["sesion"].transcript:
            anterior = rules.ultima_respuesta(op.motor, s["sesion"].transcript)
        nota, concedidas = rules.ante_respuesta(self.ag, texto, anterior or "")
        if nota:
            texto = nota + "\n\n" + texto
            emitir({"aprobado": nota})
        if pedido.get("formato") == "rico" and not s.get("formato"):
            # Once per warm session: how this chat draws answers (rich blocks, PENDIENTE buttons).
            texto = rich.guia(self.ag) + "\n\n---\n\n" + texto
            s["formato"] = True
        nuevas = [l for l in memory.indice(self.ag).splitlines() if l.startswith("- ") and l not in s["indice"]]
        if nuevas:
            texto = "[Memoria guardada desde que empezó esta sesión]\n" + "\n".join(nuevas) + "\n\n" + texto
            s["indice"].update(nuevas)
        try:
            with s["lock"]:
                final = s["sesion"].enviar(texto, trozo, esfuerzo=op.esfuerzo, modelo=op.modelo, imagenes=imagenes)
        finally:
            primero.set()
            acuse.cancel()
            rules.cerrar_go(self.ag, concedidas)
        s["ultima"] = final
        fin = {"final": final, "sesion": s["sesion"].id, "motor": op.motor, "modelo": op.modelo,
               "ms_primer": ms.get("primer", int((time.time() - t0) * 1000)), "ms_total": int((time.time() - t0) * 1000)}
        if desvio:
            fin["desvio"] = desvio
        if cupo:
            fin["cupo"] = cupo
            from . import observability

            observability.sumar("alma_quota_switches_total", agent=self.ag.nombre, **{"from": cupo["from"], "to": cupo["to"]})
        rico = rich.partes(final)
        fin.update({k: rico[k] for k in ("ui", "pendiente", "avisos") if rico[k]})
        emitir(fin)
        from . import observability

        observability.pedido(self.ag.nombre, op.motor, True, fin["ms_primer"], fin["ms_total"])
        if pedido.get("efimera") and not pedido.get("seguir"):
            with self.lock:
                self.cerrar(clave)

    def vigilar(self, server):
        while True:
            time.sleep(30)
            ahora = time.time()
            with self.lock:
                for clave in [k for k, s in self.sesiones.items() if ahora - s["usado"] > INACTIVA and not s["lock"].locked()]:
                    self.cerrar(clave)
                motores = {s["motor"] for s in self.sesiones.values()}
            for m in motores:  # warm sessions keep their passes fresh
                accounts.preparar(self.ag, m)
                if not self.sesiones and ahora - self.ultimo > APAGAR:
                    threading.Thread(target=server.shutdown, daemon=True).start()
                    return


def servir(nombre: str):
    ag = cargar(nombre)
    srv = Servidor(ag)
    ruta = socket_de(ag)
    if os.path.exists(ruta):
        try:
            socket.socket(socket.AF_UNIX).connect(ruta)
            return  # already running
        except OSError:
            os.unlink(ruta)

    class Manejador(socketserver.StreamRequestHandler):
        def handle(self):
            lock = threading.Lock()

            def emitir(obj):
                with lock:
                    try:
                        self.wfile.write((json.dumps(obj, ensure_ascii=False) + "\n").encode())
                        self.wfile.flush()
                    except OSError:
                        pass

            linea = self.rfile.readline()
            if not linea.strip():  # a liveness probe: connect and close
                return
            try:
                pedido = json.loads(linea)
                if pedido.get("accion") == "estado":
                    emitir({"sesiones": {k: {"motor": s["motor"], "id": s["sesion"].id, "inactiva_s": int(time.time() - s["usado"])} for k, s in srv.sesiones.items()}})
                elif pedido.get("accion") == "apagar":
                    try:
                        os.unlink(ruta)  # new clients start a fresh server instead of reaching this one
                    except OSError:
                        pass
                    with srv.lock:
                        for k in list(srv.sesiones):
                            srv.cerrar(k)
                    emitir({"ok": True})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                else:
                    srv.atender(pedido, emitir)
            except Exception as e:  # report to the client instead of dying
                from . import observability

                observability.error("server", e, agent=srv.ag.nombre)
                observability.sumar("alma_requests_total", agent=srv.ag.nombre, engine="", ok="false")
                emitir({"error": f"{type(e).__name__}: {e}"})

    class Unix(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    with Unix(ruta, Manejador) as server:
        os.chmod(ruta, 0o600)
        propio = os.stat(ruta).st_ino
        threading.Thread(target=srv.vigilar, args=(server,), daemon=True).start()
        try:
            server.serve_forever()
        finally:
            with srv.lock:
                for k in list(srv.sesiones):
                    srv.cerrar(k)
            try:
                if os.stat(ruta).st_ino == propio:  # a newer server may already own the path
                    os.unlink(ruta)
            except OSError:
                pass


def conectar(ag: Agente, arrancar=True, espera=10.0):
    ruta = socket_de(ag)
    fin = time.time() + espera
    lanzado = False
    while True:
        s = socket.socket(socket.AF_UNIX)
        try:
            s.connect(ruta)
            return s
        except OSError:
            s.close()
            if not arrancar:
                return None
            if not lanzado:
                log = open(ag.estado / "servidor.log", "a")
                subprocess.Popen([sys.executable, str(BIN), "serve", ag.nombre], stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
                lanzado = True
            if time.time() > fin:
                raise SystemExit(f"alma: el servidor de {ag.nombre} no arrancó (mira {ag.estado / 'servidor.log'})")
            time.sleep(0.05)


def pedir(ag: Agente, pedido: dict, al_evento, intentos: int = 2):
    """Send one request and relay its events. If a server that was shutting down drops the connection before any
    text arrived, try once more against a fresh one."""
    for intento in range(intentos):
        hubo_texto = False
        s = conectar(ag)
        with s:
            s.sendall((json.dumps(pedido, ensure_ascii=False) + "\n").encode())
            for linea in s.makefile("r"):
                e = json.loads(linea)
                hubo_texto = hubo_texto or "delta" in e
                al_evento(e)
                if "final" in e or "error" in e or "ok" in e or "sesiones" in e:
                    return e
        if hubo_texto:
            break
        time.sleep(0.2)
    return {"error": "el servidor cerró la conexión"}
