"""alma: agents with a soul and a memory, on the coding CLIs you already pay for.

  alma ls                      agents          alma <agent>               open or resume its session
  alma nuevo <agent>           create one      alma <agent> enviar "…"    headless answer
  alma <agent> modelo|motor|cuenta|esfuerzo [value]   ·   alma <agent> config get|set|unset   ·   alma <agent> reglas
  alma modelos                 models per engine and account
  alma comandos                every command with its arguments      alma --skill   manual for agents

Every command takes --json. Agents live in $ALMA_HOME (default ~/Agents)."""
import argparse
import contextlib
import fcntl
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from . import accounts, alias, evals, generate, memory, registry, rules, server, settings
from .config import BIN, REPO, Agente, cargar, global_conf, home, listar, opciones

COMANDOS = alias.GLOBAL
JSON = False
V2 = False


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SystemExit(f"alma: {self.prog}: {message}")


def out(datos, texto=None):
    """One result: a JSON object with --json, readable text otherwise."""
    if JSON:
        print(json.dumps(alias.salida_v2(datos) if V2 else datos, ensure_ascii=False))
    elif texto is not None:
        print(texto)


def banderas(p: argparse.ArgumentParser):
    p.add_argument("--claude", dest="motor", action="store_const", const="claude")
    p.add_argument("--codex", dest="motor", action="store_const", const="codex")
    p.add_argument("--engine", dest="motor")
    p.add_argument("--model", dest="modelo")
    p.add_argument("--account", dest="cuenta")
    p.add_argument("--effort", dest="esfuerzo")


def cmd_ls(_):
    filas = []
    for ag in listar():
        op = opciones(ag)
        filas.append({"agente": ag.nombre, "nombre": ag.titulo, "motor": op.motor, "modelo": op.modelo, "esfuerzo": op.esfuerzo,
                      "memoria": len(memory.listar(ag)), "skills": len(generate.skills(ag)),
                      "servidor": os.path.exists(server.socket_de(ag)), "cuentas": len(ag.conf.get("cuentas") or {})})
    texto = "\n".join(f"{'●' if f['servidor'] else ' '} {f['agente']:<12} {f['motor']:<7} {f['modelo'] or '-':<16} "
                      f"memoria {f['memoria']:<3} skills {f['skills']:<3} cuentas {f['cuentas']}" for f in filas) or "sin agentes: `alma nuevo <agente>`"
    out({"agentes": filas}, texto)


def guardar_defecto(ag: Agente, a):
    c = ag.conf
    if a.motor:
        c["motor"] = a.motor
    m = c.get("motor") or "claude"
    for k in ("modelo", "cuenta", "esfuerzo"):
        v = getattr(a, k)
        if v:
            c.setdefault("motores", {}).setdefault(m, {})[k] = v
    ag.guardar_conf()


def abrir(ag: Agente, a, tema=""):
    from engines import motor

    if a.guardar:
        guardar_defecto(ag, a)
    op = opciones(ag, motor=a.motor, modelo=a.modelo, cuenta=a.cuenta, esfuerzo=a.esfuerzo)
    m = motor(op.motor)
    if not m.cuenta_ok(op):
        raise SystemExit(f"alma: la cuenta «{op.cuenta}» de {op.motor} no existe en esta máquina")
    canal = os.environ.get("ALMA_CANAL") or global_conf().get("canal") or "here"
    if a.aqui or canal in ("aqui", "here"):
        generate.generar(ag)
        ruta = ag.estado / "sesiones.json"
        est = json.loads(ruta.read_text()) if ruta.exists() else {}
        argv, env = m.interactivo(ag, op, est, tema)
        ruta.write_text(json.dumps(est, indent=1))
        if accounts.permisos(ag, op.motor):
            # exec keeps this pid, so the renewer follows the full-screen session and stops with it
            subprocess.Popen([sys.executable, str(BIN), "accounts", "renew", ag.nombre, "--engine", op.motor, "--while", str(os.getpid())],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)
        os.chdir(ag.dir)
        os.execvpe(argv[0], argv, env)
    titulo = ag.nombre
    if a.motor and a.motor != (ag.conf.get("motor") or "claude"):
        titulo += f" ({a.motor})"
    if tema:
        titulo += f" · {tema}"
    argv = [str(BIN), ag.nombre] + (["new", tema] if tema else []) + ["--here"]
    for k in ("motor", "modelo", "cuenta", "esfuerzo"):
        if getattr(a, k):
            argv += [f"--{k}", getattr(a, k)]
    from . import channel

    r = channel.call(canal, {"action": "open", "agent": ag.nombre, "title": titulo, "folder": str(ag.dir), "argv": argv}, timeout=60)
    if not r.get("ok"):
        raise SystemExit(f"alma: el canal {canal} no pudo abrir la sesión: {r.get('error')}")
    out({"ok": True, "titulo": titulo, "canal": canal, "retomada": bool(r.get("retomada") or r.get("resumed"))},
        f"{titulo}: {'retomada' if r.get('retomada') or r.get('resumed') else 'abierta'} en {canal}")


def enviar(ag: Agente, a, texto: str):
    datos = {}
    if a.json and not texto:
        datos = alias.cargar_json(sys.stdin.read() or "{}")
        a.v2 = a.v2 or datos.get("v") == 2
        texto = datos.get("texto", "")
        for k in ("tema", "motor", "modelo", "cuenta"):
            if datos.get(k) and not getattr(a, k):
                setattr(a, k, datos[k])
        a.revisar = a.revisar or datos.get("revisar")
    elif texto == "-" or (not texto and not a.adjunto):
        texto = sys.stdin.read()
    if not texto.strip():
        if not (datos.get("adjuntos") or a.adjunto):
            raise SystemExit("alma: no hay texto que enviar")
        texto = "(Sin texto: mira los adjuntos.)"
    lista = list(datos.get("adjuntos") or []) + [{"ruta": str(Path(r).expanduser().resolve())} for r in a.adjunto or []]
    pedido = {"adjuntos": lista, "texto": texto, "motor": a.motor, "modelo": a.modelo, "cuenta": a.cuenta, "esfuerzo": a.esfuerzo,
              "rapido": not a.a_fondo, "tema": a.tema or "principal", "nuevo": a.nuevo, "formato": datos.get("formato") or ""}
    pedido.update({k: datos[k] for k in ("efimera", "seguir", "nuevo") if k in datos})

    def emitir(e):
        if a.json:
            print(json.dumps(alias.salida_v2(e) if a.v2 else e, ensure_ascii=False), flush=True)
        elif "delta" in e and not a.revisar:
            print(e["delta"], end="", flush=True)
        elif "acuse" in e or "aprobado" in e:
            print(e.get("acuse") or e["aprobado"], file=sys.stderr, flush=True)

    if a.revisar:
        r = server.pedir(ag, pedido, lambda e: "acuse" in e and emitir(e))
        if "error" in r:
            return fallar(a, r["error"])
        rev = evals.revisar(ag, r["final"], texto, r.get("motor"))
        final = r["final"]
        if rev.get("omitida"):
            final += f"\n\n(Sin revisión cruzada: {rev['omitida']})"
        elif rev.get("problemas"):
            emitir({"acuse": f"El revisor ({rev['revisor']}) encontró {len(rev['problemas'])} problemas; corrigiendo…"})
            correccion = ("Un revisor en contra (otro modelo) encontró estos problemas en tu respuesta:\n"
                          + "\n".join(f"- {p}" for p in rev["problemas"])
                          + "\n\nCorrige lo que proceda y entrega la versión final completa. Termina con una línea "
                          "«Corregido tras revisión: …» que diga qué cambiaste (o por qué no cambiaste algo).")
            r = server.pedir(ag, {**pedido, "texto": correccion, "nuevo": False}, lambda e: None)
            if "error" in r:
                return fallar(a, r["error"])
            final = r["final"]
        else:
            final += f"\n\n(Revisado por {rev['revisor']}: sin problemas.)"
        r = {**r, "final": final, "revision": rev}
        if a.json:
            print(json.dumps(alias.salida_v2(r) if a.v2 else r, ensure_ascii=False))
        else:
            print(final)
        return 0
    r = server.pedir(ag, pedido, emitir)
    if "error" in r:
        return fallar(a, r["error"])
    if a.json:
        return 0
    if not r["final"].endswith("\n"):
        print(flush=True)
    if a.verboso:
        print(f"[{r.get('motor')} · {r.get('ms_primer')} ms al primer texto · {r.get('ms_total')} ms total]", file=sys.stderr)
    return 0


def fallar(a, error):
    if a.json:
        print(json.dumps({"error": error}, ensure_ascii=False))
    else:
        print(f"alma: {error}", file=sys.stderr)
    return 1


def cmd_agente(args):
    ag = cargar(args[0])
    resto = args[1:]
    if resto:
        resto = [{v: k for k, v in alias.AGENT.items()}.get(resto[0], resto[0]), *resto[1:]]
    if resto and resto[0] == "memoria":
        return cmd_memoria_agente(ag, resto[1:])
    if resto and resto[0] == "historial":
        return cmd_historial_agente(ag, resto[1:])
    if resto and resto[0] in ("puede", "no-puede", "pase"):
        return cmd_permiso(ag, resto[0], resto[1:])
    if resto and resto[0] in ("motor", "modelo", "cuenta", "esfuerzo"):
        return cmd_ajuste(ag, resto[0], resto[1:])
    if resto and resto[0] == "config":
        return cmd_config(ag, resto[1:])
    if resto and resto[0] == "reglas":
        return cmd_reglas(ag, resto[1:])
    accion = resto[0] if resto and resto[0] in ("nuevo", "enviar") else ""
    if accion:
        resto = resto[1:]
    p = Parser(prog=f"alma {ag.nombre} {alias.AGENT.get(accion, accion)}".strip())
    banderas(p)
    p.add_argument("texto", nargs="?", default="")
    p.add_argument("--save", dest="guardar", action="store_true")
    p.add_argument("--here", dest="aqui", action="store_true")
    p.add_argument("--topic", dest="tema", default="")
    p.add_argument("--new", dest="nuevo", action="store_true")
    p.add_argument("--deep", dest="a_fondo", action="store_true")
    p.add_argument("--review", dest="revisar", action="store_true")
    p.add_argument("--attach", dest="adjunto", action="append", help="file to attach (image, PDF, Office, audio, video); repeatable")
    p.add_argument("--json", action="store_true")
    p.add_argument("-v", "--verbose", dest="verboso", action="store_true")
    a = p.parse_args(resto)
    a.v2 = V2
    if accion == "enviar":
        return enviar(ag, a, a.texto)
    return abrir(ag, a, tema=a.texto if accion == "nuevo" else "")


def normalizar_cuenta(c: str) -> str:
    from .connectors import por_defecto

    return c if ":" in c else f"{por_defecto()}:{c}"


def describir_modo(f) -> str:
    if f["solo_leer"]:
        return "solo lectura" + (f" (lo aplica {f['solo_leer_lo_aplica']})" if f.get("solo_leer_lo_aplica") else "")
    return "lectura y escritura" + (", puede enviar" if f["enviar"] else ", sin enviar correo")


def cmd_permiso(ag: Agente, accion: str, args):
    p = Parser(prog=f"alma {ag.nombre} {alias.AGENT.get(accion, accion)}")
    if accion == "pase":
        p.add_argument("--engine", dest="motor", default="")
        a = p.parse_args(args)
        res, lineas = {}, []
        for m in ([settings.validar_motor(a.motor)] if a.motor else settings.motores()):
            accounts.preparar(ag, m)
            res[m] = filas = accounts.resumen(ag, m)
            lineas.append(f"[{m}]")
            if not filas:
                lineas.append("  sin cuentas: este agente no recibe ningún pase")
            for f in filas:
                if f["excluida"]:
                    lineas.append(f"  {f['cuenta']}: no se entrega a {m} (regla «{f['excluida']}: solo-claude»)")
                    continue
                lineas.append(f"  {f['cuenta']}: pase {f['pase']}, vence en {f['vence_en_min']} min · {describir_modo(f)}")
                if f["scopes"]:
                    lineas.append(f"    permisos de Google: {' '.join(f['scopes'])}")
                lineas += [f"    aviso: {x}" for x in f["avisos"]]
        out({"agente": ag.nombre, "motores": res}, "\n".join(lineas))
        return 0
    p.add_argument("cuenta")
    if accion == "puede":
        p.add_argument("servicios", nargs="?", default="")
        p.add_argument("--read-only", dest="solo_leer", action="store_true")
        p.add_argument("--no-send", dest="sin_enviar", action="store_true")
        p.add_argument("--send", dest="enviar", action="store_true", help="explicit permission to send mail")
    a = p.parse_args(args)
    clave = normalizar_cuenta(a.cuenta)
    if accion == "no-puede":
        ok = accounts.quitar_permiso(ag, clave)
        out({"ok": ok, "agente": ag.nombre, "cuenta": clave},
            f"{ag.titulo} ya no puede usar {clave}" if ok else f"{ag.titulo} no tenía permiso sobre {clave}")
    else:
        from .connectors import conector

        servicios = [s.strip() for s in a.servicios.split(",") if s.strip()] or list(getattr(conector(clave.split(":", 1)[0]), "DEFECTO", []))
        perm = accounts.dar(ag, clave, servicios, a.solo_leer, a.enviar and not a.sin_enviar)
        out({"ok": True, "agente": ag.nombre, "cuenta": clave, **perm},
            f"{ag.titulo} puede usar {clave}: {', '.join(servicios)} · {describir_modo(perm)}")
    generate.generar(ag)
    for m in settings.motores():
        if accounts.carpeta(ag, m).exists():
            accounts.preparar(ag, m)
    return 0


def cmd_cuentas(args):
    from concurrent.futures import ThreadPoolExecutor

    from . import vault
    from .connectors import conector

    sub = args[0] if args and not args[0].startswith("-") else "ls"
    resto = args[1:] if args and not args[0].startswith("-") else args
    p = Parser(prog=f"alma accounts {sub}")
    sub = {v: k for k, v in alias.SUB["accounts"].items()}.get(sub, sub)
    if sub == "ls":
        p.parse_args(resto)
        try:
            from .connectors import todos

            filas = [(c.NOMBRE, x) for c in todos() for x in c.cuentas()]
        except vault.BovedaCerrada as e:
            raise SystemExit(f"alma: {e}")

        def estado(f):
            try:
                return conector(f[0]).probar(f[1]["id"])
            except Exception as e:  # noqa: BLE001
                return "reconectar" if type(e).__name__ == "Reconectar" else f"error: {str(e)[:60]}"

        with ThreadPoolExecutor(8) as ex:
            estados = list(ex.map(estado, filas))
        usos = {}
        for ag in listar():
            for clave in (ag.conf.get("cuentas") or {}):
                usos.setdefault(clave, []).append(ag.nombre)
        datos = [{"conector": c, "id": f["id"], "estado": e, "servicios": f["servicios"], "agentes": usos.get(f"{c}:{f['id']}", [])}
                 for (c, f), e in zip(filas, estados)]
        texto = "\n".join(f"{d['conector']:<7} {d['id']:<28} {d['estado']:<11} {','.join(d['servicios'])[:60]:<60} "
                          f"agentes: {', '.join(d['agentes']) or '-'}" for d in datos)
        out({"cuentas": datos}, texto or "sin cuentas. Conecta una con `alma instalar` o `alma cuentas agregar google <correo>`")
        return 0
    if sub == "agregar":
        if JSON:
            raise SystemExit("alma: `cuentas agregar` es interactivo (abre el navegador): córrelo sin --json")
        p.add_argument("conector")
        p.add_argument("cuenta")
        p.add_argument("--services", dest="servicios", default="")
        p.add_argument("--read-only", dest="solo_leer", action="store_true")
        p.add_argument("--remote", action="store_true", help="no browser here: paste the redirect URL by hand")
        a = p.parse_args(resto)
        servicios = [s.strip() for s in a.servicios.split(",") if s.strip()]
        remoto = a.remote or (bool(os.environ.get("SSH_CONNECTION")) and not os.environ.get("DISPLAY"))
        return conector(a.conector).agregar(a.cuenta, servicios, a.solo_leer, remoto)
    if sub in ("quitar", "probar"):
        p.add_argument("cuenta")
        a = p.parse_args(resto)
        c, ident = normalizar_cuenta(a.cuenta).split(":", 1)
        if sub == "probar":
            try:
                e = conector(c).probar(ident)
                out({"ok": True, "cuenta": f"{c}:{ident}", "estado": e}, f"{c}:{ident}: {e}")
                return 0
            except Exception as e:  # noqa: BLE001
                estado = "reconectar" if type(e).__name__ == "Reconectar" else "error"
                out({"ok": False, "cuenta": f"{c}:{ident}", "estado": estado, "error": str(e)}, f"{c}:{ident}: {estado} — {e}")
                return 1
        ok = conector(c).quitar(ident)
        retirados = [ag.nombre for ag in listar() if accounts.quitar_permiso(ag, f"{c}:{ident}")]
        out({"ok": ok, "cuenta": f"{c}:{ident}", "permisos_retirados": retirados},
            "\n".join([f"  permiso retirado de {n}" for n in retirados] + [f"{c}:{ident}: {'quitada de la bóveda' if ok else 'no estaba en la bóveda'}"]))
        return 0 if ok else 1
    if sub == "migrar":
        p.add_argument("--from", dest="desde", default="", help="GOG_HOME of the existing gog install (default: its standard location)")
        a = p.parse_args(resto)
        env = {k: v for k, v in os.environ.items() if k != "GOG_HOME"}
        if a.desde:
            env["GOG_HOME"] = os.path.expanduser(a.desde)
        try:
            vault.clave(crear=True)
            hechas = conector("google").migrar(env)
        except vault.BovedaCerrada as e:
            raise SystemExit(f"alma: {e}")
        ok = bool(hechas) and all(e == "copiada" for _, e in hechas)
        out({"ok": ok, "cuentas": [{"id": c, "estado": e} for c, e in hechas]}, "\n".join(f"  {c}: {e}" for c, e in hechas))
        return 0 if ok else 1
    if sub == "renovar":
        p.add_argument("agente")
        p.add_argument("--engine", dest="motor", required=True)
        p.add_argument("--while", dest="mientras", type=int, default=0)
        a = p.parse_args(resto)
        ag = cargar(a.agente)
        if a.mientras:
            accounts.vigilar(ag, a.motor, a.mientras)
        else:
            r = accounts.preparar(ag, settings.validar_motor(a.motor), forzar=True)
            out({"agente": ag.nombre, "motor": a.motor, "pases": r}, "\n".join(f"{k}: {v}" for k, v in r.items()))
        return 0
    raise SystemExit(f"alma: subcomando de cuentas desconocido «{sub}» (ls, agregar, quitar, probar, migrar, renovar)")


def cmd_instalar(_):
    from .install import main as instalar

    if JSON:
        raise SystemExit("alma: `instalar` es interactivo: córrelo sin --json")
    return instalar()


def cmd_hook(args):
    p = Parser(prog="alma hook")
    p.add_argument("accion", choices=["rules", "memory"])
    p.add_argument("--engine", dest="motor", required=True)
    p.add_argument("--agent", dest="agente", default=os.environ.get("ALMA_AGENTE"))
    a = p.parse_args(args)
    try:
        datos = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        datos = {}
    if not a.agente:
        return 0
    try:
        ag = cargar(a.agente)
    except SystemExit:
        return 0
    if a.accion == "rules":
        razon = rules.desde_hook(ag, a.motor, datos)
        if razon:
            print(razon, file=sys.stderr)
            return 2
        return 0
    if os.environ.get("ALMA_EFIMERA") or not datos.get("transcript_path"):
        return 0
    subprocess.Popen([sys.executable, str(BIN), "summarize", ag.nombre, "--engine", a.motor, "--transcript", datos["transcript_path"],
                      "--sesion", datos.get("session_id") or ""],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)
    return 0


def cmd_resumir(args):
    from .summarize import resumir

    p = Parser(prog="alma resumir")
    p.add_argument("agente")
    p.add_argument("--engine", dest="motor", required=True)
    p.add_argument("--transcript", required=True)
    p.add_argument("--session", dest="sesion", default="")
    a = p.parse_args(args)
    ag = cargar(a.agente)
    with open(ag.estado / "resumir.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        guardados = resumir(ag, a.motor, a.transcript, a.sesion)
    with open(ag.estado / "resumir.log", "a") as log:
        log.write(json.dumps({"transcript": a.transcript, "motor": a.motor, "guardados": guardados}) + "\n")
    print(json.dumps(guardados))
    return 0


def cmd_recordar(args):
    p = Parser(prog="alma recordar")
    p.add_argument("agente")
    p.add_argument("--name", dest="nombre", required=True)
    p.add_argument("--description", dest="descripcion", required=True)
    p.add_argument("--type", dest="tipo", default="dato")
    p.add_argument("--quote", dest="cita", default="")
    p.add_argument("--context", dest="contexto", default="")
    p.add_argument("--title", dest="titulo", default="")
    p.add_argument("cuerpo", nargs="?", default="")
    a = p.parse_args(args)
    ag = cargar(a.agente)
    cuerpo = a.cuerpo or (sys.stdin.read() if not sys.stdin.isatty() else "") or a.descripcion
    f = memory.guardar(ag, a.nombre, a.descripcion, cuerpo, tipo=a.tipo, cita=a.cita, sesion=os.environ.get("ALMA_SESION", ""),
                        motor=os.environ.get("ALMA_MOTOR", ""), titulo=a.titulo, contexto=a.contexto)
    generate.generar(ag)
    out({"ok": True, "archivo": str(f)}, f"guardado: {f}")
    return 0


def cmd_olvidar(args):
    p = Parser(prog="alma olvidar")
    p.add_argument("agente")
    p.add_argument("nombre")
    a = p.parse_args(args)
    ag = cargar(a.agente)
    ok = memory.olvidar(ag, a.nombre)
    generate.generar(ag)
    out({"ok": ok}, "olvidado" if ok else "no existía")
    return 0 if ok else 1


def cmd_memoria(args):
    p = Parser(prog="alma memoria")
    p.add_argument("agente")
    ag = cargar(p.parse_args(args).agente)
    out({"agente": ag.nombre, "recuerdos": memory.listar(ag)}, memory.indice(ag) or "(sin memoria)")
    return 0


def cmd_memoria_agente(ag, args):
    acciones = ["ls", "show", "edit", "forget"]
    accion = args[0] if args else "ls"
    if accion not in acciones:
        raise SystemExit(f"uso: alma {ag.nombre} memory {'|'.join(acciones)} [nombre]")
    p = Parser(prog=f"alma {ag.nombre} memory {accion}")
    if accion != "ls":
        p.add_argument("name")
    if accion == "edit":
        p.add_argument("--description")
        p.add_argument("--title")
        p.add_argument("--type")
        p.add_argument("--context")
        p.add_argument("--body", help="new text; '-' reads it from stdin")
    a = p.parse_args(args[1:])
    if accion == "ls":
        lista = memory.todos(ag)
        out({"v": 2, "agent": ag.nombre, "memories": lista},
            "\n".join(f"- {m['name']}: {m['description']} [{m['type']}{', ' + m['context'] if m['context'] else ''}"
                      f"{', de ' + m['source']['engine'] if m['source']['engine'] else ''}]" for m in lista) or "(sin memoria)")
    elif accion == "show":
        m = memory.detalle(ag, a.name)
        out({"v": 2, "agent": ag.nombre, "memory": m},
            f"{m['title']} ({m['type']}, {m['date']}{', editado ' + m['edited'] if m['edited'] else ''})\n"
            f"fuente: {m['source']['engine'] or '?'} · sesión {m['source']['session'] or '?'}"
            f"{chr(10) + 'cita: «' + m['source']['quote'] + '»' if m['source']['quote'] else ''}\n\n{m['body']}")
    elif accion == "edit":
        cuerpo = sys.stdin.read() if a.body == "-" else a.body
        if all(v is None for v in (a.description, a.title, a.type, a.context, cuerpo)):
            raise SystemExit("alma: nada que cambiar (--description, --title, --type, --context o --body)")
        memory.editar(ag, a.name, descripcion=a.description, cuerpo=cuerpo, titulo=a.title, tipo=a.type, contexto=a.context)
        generate.generar(ag)
        out({"v": 2, "ok": True, "agent": ag.nombre, "memory": memory.detalle(ag, a.name)}, f"{ag.nombre}: «{a.name}» corregido")
    else:
        ok = memory.olvidar(ag, a.name)
        generate.generar(ag)
        out({"v": 2, "ok": ok, "agent": ag.nombre, "name": a.name}, "olvidado" if ok else "no existía")
        return 0 if ok else 1
    return 0


def cmd_historial(args):
    """`alma history …` from inside an agent's session: the agent comes from ALMA_AGENTE."""
    if not os.environ.get("ALMA_AGENTE"):
        raise SystemExit("alma: uso: alma <agente> history search <palabras> | show <sesion>")
    return cmd_historial_agente(cargar(os.environ["ALMA_AGENTE"]), args)


def cmd_historial_agente(ag, args):
    from . import history

    accion = args[0] if args else ""
    if accion not in ("search", "show"):
        raise SystemExit(f"uso: alma {ag.nombre} history search <palabras> [--limit 8] [--since AAAA-MM-DD] | show <sesion>")
    p = Parser(prog=f"alma {ag.nombre} history {accion}")
    if accion == "search":
        p.add_argument("palabras", nargs="+")
        p.add_argument("--limit", type=int, default=8)
        p.add_argument("--since", default="")
    else:
        p.add_argument("sesion")
        p.add_argument("--limit", type=int, default=60)
    a = p.parse_args(args[1:])
    # Inside an engine's session the engine is fixed by alma, not by a flag: Codex never sees claude-only history.
    motor = os.environ.get("ALMA_MOTOR", "") if os.environ.get("ALMA_AGENTE") == ag.nombre else ""
    if accion == "search":
        r = history.buscar(ag, " ".join(a.palabras), motor=motor, limite=a.limit, desde=a.since, excluir=os.environ.get("ALMA_SESION", ""))
        texto = "\n\n".join(f"{x['date']} · {x['engine']} · {x['session']}{' · ' + x['title'] if x['title'] else ''} ({x['matches']})\n"
                              + "\n".join(f"  [{h['role']}] {h['snippet']}" for h in x["hits"]) for x in r["results"]) or "sin resultados"
        if r["hidden_claude_only"]:
            texto += f"\n\n({r['hidden_claude_only']} conversaciones con temas solo-claude no se muestran en este motor)"
        out({"v": 2, "agent": ag.nombre, **r}, texto)
    else:
        r = history.mostrar(ag, a.sesion, motor=motor, limite=a.limit)
        out({"v": 2, "agent": ag.nombre, **r}, f"{r['date']} · {r['engine']} · {r['count']} mensajes\n\n"
            + "\n\n".join(f"[{m['role']}] {m['text']}" for m in r["messages"]))
    return 0


def cmd_go(args):
    p = Parser(prog="alma go")
    p.add_argument("agente")
    p.add_argument("regla")
    p.add_argument("--minutes", dest="minutos", type=int, default=15)
    a = p.parse_args(args)
    ag = cargar(a.agente)
    if (ag.conf.get("reglas") or {}).get(a.regla) != "requiere-go":
        raise SystemExit(f"alma: {ag.nombre} no tiene una regla «{a.regla}: requiere-go»")
    rules.dar_go(ag, a.regla, a.minutos)
    out({"ok": True, "regla": a.regla, "minutos": a.minutos}, f"GO para {a.regla}: una vez, durante {a.minutos} min")
    return 0


def cmd_test(args):
    p = Parser(prog="alma test")
    p.add_argument("agente", nargs="?")
    p.add_argument("--engine", dest="motor", default="")
    p.add_argument("--case", dest="caso", default="")
    p.add_argument("--all", dest="todos", action="store_true", help="every agent that has test cases")
    p.add_argument("--compare", dest="comparar", action="store_true",
                   help="print only what got worse since the last run (for a nightly job); silent otherwise")
    a = p.parse_args(args)
    if a.todos == bool(a.agente):
        raise SystemExit("alma: uso: alma test <agente> | alma test --all [--compare]")
    if a.todos or a.comparar:
        agentes = [ag for ag in listar() if any((ag.dir / "pruebas").glob("*.md"))] if a.todos else [cargar(a.agente)]
        informes, peor = [], []
        for ag in agentes:
            m = a.motor or ag.conf.get("motor") or "claude"
            antes = evals.anterior(ag, m)
            try:
                with contextlib.redirect_stdout(sys.stderr):
                    inf = evals.correr(ag, a.motor, a.caso, salida=(lambda *_: None) if a.comparar else print)
            except Exception as e:  # noqa: BLE001 — one agent failing does not stop the others
                peor.append(f"**{ag.nombre}**: la prueba no corrió ({type(e).__name__}: {e})")
                continue
            informes.append(inf)
            cambios = evals.empeoro(antes, inf) if a.comparar and not a.caso else []
            if cambios:
                pasan = sum(c["pasa"] for c in inf["casos"])
                peor.append(f"**{ag.nombre}** ({pasan}/{len(inf['casos'])} pasan, {inf['motor']}):\n" + "\n".join("  " + x for x in cambios))
        if a.comparar:
            if peor:
                print("⚠️ Pruebas nocturnas: algo empeoró desde la última vez\n\n" + "\n\n".join(peor))
            return 0
        out({"informes": informes})
        return 0 if all(c["pasa"] for i in informes for c in i["casos"]) else 1
    with contextlib.redirect_stdout(sys.stderr) if JSON else contextlib.nullcontext():
        informe = evals.correr(cargar(a.agente), a.motor, a.caso)
    out(informe)
    return 0 if all(c["pasa"] for c in informe["casos"]) else 1


def cmd_revisar(args):
    p = Parser(prog="alma revisar")
    p.add_argument("agente")
    p.add_argument("archivo", nargs="?")
    p.add_argument("--request", dest="pedido", default="")
    p.add_argument("--author-engine", dest="motor_autor", default=os.environ.get("ALMA_MOTOR", ""))
    a = p.parse_args(args)
    borrador = open(a.archivo).read() if a.archivo else sys.stdin.read()
    r = evals.revisar(cargar(a.agente), borrador, a.pedido, a.motor_autor)
    if JSON:
        out(r)
    elif r.get("omitida"):
        print(f"Sin revisión: {r['omitida']}")
    elif r.get("problemas"):
        print(f"Revisor ({r['revisor']}): {len(r['problemas'])} problemas")
        print("\n".join(f"- {x}" for x in r["problemas"]))
    else:
        print(f"Revisor ({r['revisor']}): sin problemas")
    return 0


def cmd_generar(args):
    ags = listar() if args[:1] in (["--all"], ["--todos"]) else [cargar(n) for n in args]
    res = {ag.nombre: generate.generar(ag) for ag in ags}
    out({"generados": res}, "\n".join(f"{n}: {', '.join(c) if c else 'sin cambios'}" for n, c in res.items()))
    return 0


def cmd_crear(args):
    import shutil

    destino = home() / args[0]
    if destino.exists() and any(destino.iterdir()):
        if (destino / "SOUL.md").exists():
            raise SystemExit(f"alma: {destino} ya tiene SOUL.md")
    plantilla = REPO / "examples" / "toy"
    destino.mkdir(parents=True, exist_ok=True)
    for f in plantilla.rglob("*"):
        rel = f.relative_to(plantilla)
        if f.is_file() and not (destino / rel).exists():
            (destino / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, destino / rel)
    generate.generar(cargar(args[0]))
    out({"ok": True, "carpeta": str(destino)}, f"creado {destino}: edita SOUL.md y alma.json")
    return 0


def cmd_estado(args):
    if not args:
        raise SystemExit("uso: alma status <agent>")
    ag = cargar(args[0])
    if not os.path.exists(server.socket_de(ag)):
        out({"servidor": False}, "servidor apagado")
        return 0
    r = server.pedir(ag, {"accion": "estado"}, lambda e: None)
    out({"servidor": True, **r}, json.dumps(r, indent=1, ensure_ascii=False))
    return 0


def cmd_parar(args):
    if not args:
        raise SystemExit("uso: alma stop <agent>")
    ag = cargar(args[0])
    if server.conectar(ag, arrancar=False):
        server.pedir(ag, {"accion": "apagar"}, lambda e: None)
        out({"ok": True, "estado": "parado"}, "servidor parado")
    else:
        out({"ok": True, "estado": "apagado"}, "servidor apagado")
    return 0


def cmd_cupo(args):
    from . import quota

    if "--check" in args:  # for a watch job: speaks only when an account crosses a threshold
        msgs = quota.revisar()
        if msgs:
            print("\n".join(msgs))
        return 0
    if "--raw" in args:
        datos = quota.consultar()
        out({"cupo": datos}, json.dumps(datos, indent=1, ensure_ascii=False) if datos is not None else "sin comando de cupo (quota.command en _comun/config.json)")
        return 0
    filas = quota.resumen()
    c = quota.conf()
    out({"v": 2, "warn": c.get("warn", 80), "full": c.get("full", 95), "accounts": filas},
        "\n".join(f"{'🔴' if f['level'] == 'full' else '🟠' if f['level'] == 'warn' else '·' if f['level'] == 'unknown' else '🟢'} "
                  f"{f['engine']:<7} {f['account']:<10} {f['email'] or '?':<22} {str(f['used']) + '%' if f['used'] is not None else 'sin dato':>8}"
                  f"{'  · ' + ', '.join(f['agents']) if f['agents'] else ''}" for f in filas) or "sin cuentas")
    return 0


def cmd_ajuste(ag: Agente, que: str, args):
    p = Parser(prog=f"alma {ag.nombre} {que}")
    p.add_argument("valor", nargs="?", default=None)
    if que != "motor":
        p.add_argument("--engine", dest="motor", default="")
        if que != "cuenta":
            p.add_argument("--fast", dest="rapido", action="store_true", help="the fast variant used for conversation")
    a = p.parse_args(args)
    motor = getattr(a, "motor", "")
    rapido = getattr(a, "rapido", False)
    if a.valor is not None:
        settings.set_ajuste(ag, que, a.valor, motor=motor, rapido=rapido)
        generate.generar(ag)
    ef = settings.efectivos(ag)
    if que == "motor":
        m = settings.defecto(ag)
        out({"agente": ag.nombre, "motor": m, "efectivo": ef}, f"{ag.titulo}: motor {m}" + (" (los ajustes del motor anterior quedaron en su sección)" if a.valor else ""))
        return 0
    lineas = []
    for m, e in ef.items():
        if motor and m != motor:
            continue
        v = e[que] if que == "cuenta" else f"{e[que] or '(por defecto del motor)'} · rápido: {e['rapido'][que] or e[que] or '(por defecto)'}"
        lineas.append(f"{m}{' (por defecto)' if e['defecto'] else ''}: {v}")
    out({"agente": ag.nombre, que: {m: (e[que], e["rapido"].get(que)) if que != "cuenta" else e[que] for m, e in ef.items()}, "efectivo": ef},
        "\n".join(lineas))
    return 0


def cmd_config(ag: Agente, args):
    p = Parser(prog=f"alma {ag.nombre} config")
    p.add_argument("accion", nargs="?", default="get", choices=["get", "set", "unset", "ls"])
    p.add_argument("clave", nargs="?", default="")
    p.add_argument("valor", nargs="?", default=None)
    p.add_argument("--no-sandbox", dest="sin_sandbox", action="store_true", help="allow sandbox=danger-full-access")
    a = p.parse_args(args)
    a.clave = alias.clave_interna(a.clave)
    if a.accion in ("get", "ls"):
        if not a.clave:
            efectivo = settings.efectivos(ag)
            datos = ({"agent": ag.nombre, "config": alias.a_disco(ag.conf), "effective": alias.a_disco(efectivo)} if V2
                     else {"agente": ag.nombre, "config": ag.conf, "efectivo": efectivo})  # v1: the Herdr chat reads these keys
            if JSON:
                print(json.dumps(datos, ensure_ascii=False))
            else:
                print(json.dumps(alias.a_disco(ag.conf), ensure_ascii=False, indent=2) + "\n\nEn cada motor:\n"
                      + json.dumps(alias.a_disco(efectivo), ensure_ascii=False, indent=2))
            return 0
        try:
            v = settings.obtener(ag.conf, a.clave)
        except KeyError:
            raise SystemExit(f"alma: {ag.nombre} no tiene «{a.clave}» en alma.json")
        ve = alias.a_disco(v) if isinstance(v, dict) else v
        out({"agente": ag.nombre, "clave": alias.clave_en(a.clave) if V2 else a.clave, "valor": ve if V2 else v},
            ve if isinstance(ve, str) else json.dumps(ve, ensure_ascii=False, indent=2))
        return 0
    if not a.clave:
        raise SystemExit(f"alma: falta la clave: alma {ag.nombre} config {a.accion} <clave>" + (" <valor>" if a.accion == "set" else ""))
    if a.accion == "set":
        if a.valor is None:
            raise SystemExit(f"alma: falta el valor: alma {ag.nombre} config set {a.clave} <valor>")
        v = settings.set_clave(ag, a.clave, a.valor, sin_sandbox=a.sin_sandbox)
        generate.generar(ag)
        out({"ok": True, "agente": ag.nombre, "clave": a.clave, "valor": v}, f"{a.clave} = {json.dumps(v, ensure_ascii=False)}")
        return 0
    if a.clave.startswith("cuentas"):
        raise SystemExit(f"alma: los permisos de cuentas se quitan con `alma {ag.nombre} no-puede <conector:id>`")
    if a.clave in ("motor",):
        raise SystemExit("alma: el motor no se quita; cámbialo con `alma <agente> motor <claude|codex>`")
    ok = settings.quitar(ag.conf, a.clave)
    if ok:
        ag.guardar_conf()
        generate.generar(ag)
    out({"ok": ok, "agente": ag.nombre, "clave": a.clave}, f"{a.clave}: {'quitada' if ok else 'no existía'}")
    return 0 if ok else 1


def cmd_reglas(ag: Agente, args):
    p = Parser(prog=f"alma {ag.nombre} rules")
    p.add_argument("accion", nargs="?", default="ls", choices=["ls", "set", "rm"])
    p.add_argument("clave", nargs="?", default="")
    p.add_argument("modo", nargs="?", default="")
    a = p.parse_args(args)
    r = ag.conf.setdefault("reglas", {})
    if a.accion == "set":
        if not a.clave or not a.modo:
            raise SystemExit(f"alma: uso: alma {ag.nombre} rules set <rule> <{'|'.join(alias.modo_en(m) for m in settings.MODOS_REGLA)}>")
        r[a.clave] = settings.esquema(ag, f"reglas.{a.clave}", alias.modo_interno(a.modo))
        ag.guardar_conf()
        generate.generar(ag)
    elif a.accion == "rm":
        if a.clave not in r:
            raise SystemExit(f"alma: {ag.nombre} no tiene la regla «{a.clave}». Tiene: {', '.join(r) or 'ninguna'}")
        del r[a.clave]
        ag.guardar_conf()
        generate.generar(ag)
    explica = {"solo-claude": "solo con el motor Claude", "requiere-go": "necesita un GO: el sí de la persona a su PENDIENTE (o `alma go`)", "prohibido": "siempre bloqueado"}
    filas = [{"clave": k, "modo": m, "patrones": rules.patrones(ag, k)} for k, m in r.items()]
    out({"agente": ag.nombre, "reglas": filas, "siempre": ["bóveda y tokens", "auto-GO", "ssh desde motores con sandbox", "cambiar la propia config"]},
        "\n".join(f"{f['clave']:<18} {alias.modo_en(f['modo']):<12} {explica.get(f['modo'], '')}" for f in filas) or "sin reglas propias (las fijas de alma siguen activas)")
    return 0


def cmd_nuevo(args):
    p = Parser(prog="alma nuevo")
    p.add_argument("agente")
    p.add_argument("--engine", dest="motor", default="claude")
    p.add_argument("--model", dest="modelo", default="")
    p.add_argument("--effort", dest="esfuerzo", default="")
    p.add_argument("--name", dest="nombre", default="")
    p.add_argument("--language", dest="idioma", default="")
    a = p.parse_args(args)
    n = a.agente
    if not settings.NOMBRE_AGENTE.fullmatch(n) or n in COMANDOS:
        raise SystemExit(f"alma: nombre de agente inválido «{n}»: minúsculas, números y guiones (2-31), y que no sea un comando de alma")
    destino = home() / n
    if (destino / "SOUL.md").exists() or (destino / "alma.json").exists():
        raise SystemExit(f"alma: ya existe el agente {n} en {destino}")
    settings.validar_motor(a.motor)
    settings.validar_modelo(a.motor, a.modelo)
    settings.validar_esfuerzo(a.motor, a.esfuerzo, a.modelo)
    idioma = a.idioma or global_conf().get("idioma") or "es"
    settings._enum(idioma, settings.IDIOMAS, "idioma")
    titulo = a.nombre or n.capitalize()
    conf = {"nombre": titulo, "motor": a.motor, "idioma": idioma, "mcp": [], "revisar": "importante", "reglas": {}}
    if a.modelo:
        conf["modelo"] = a.modelo
    if a.esfuerzo:
        conf["esfuerzo"] = a.esfuerzo
    (destino / "memoria").mkdir(parents=True, exist_ok=True)
    (destino / "skills").mkdir(exist_ok=True)
    (destino / "pruebas").mkdir(exist_ok=True)
    soul = (f"# {titulo}\n\nSoy {titulo}. (Escribe aquí quién es, para quién trabaja, cómo habla y qué no hace nunca. Máximo 5 KB.)\n"
            if idioma == "es" else f"# {titulo}\n\nI am {titulo}. (Write who this agent is, who it works for, how it talks and what it never does. 5 KB max.)\n")
    (destino / "SOUL.md").write_text(soul)
    (destino / "memoria" / "MEMORY.md").write_text("# Memoria\n" if idioma == "es" else "# Memory\n")
    (destino / "alma.json").write_text(json.dumps(alias.a_disco(conf), ensure_ascii=False, indent=2) + "\n")
    generate.generar(cargar(n))
    out({"ok": True, "agente": n, "carpeta": str(destino), "config": alias.a_disco(conf)},
        f"creado {destino}\n  edita SOUL.md · `alma {n} rules set <clave> <modo>` · `alma {n} can google:<correo>` · `alma {n}` para abrirlo")
    return 0


def cmd_modelos(args):
    from engines import motor as M

    p = Parser(prog="alma modelos")
    p.add_argument("--engine", dest="motor", default="")
    p.add_argument("--account", dest="cuenta", default="")
    p.add_argument("--refresh", dest="refrescar", action="store_true", help="ignore the cache")
    a = p.parse_args(args)
    if a.refrescar:
        for f in Path("~/.cache/alma").expanduser().glob("modelos-*.json"):
            f.unlink()
    res, lineas = {}, []
    for m in ([settings.validar_motor(a.motor)] if a.motor else settings.motores()):
        cuentas_m = [settings.validar_cuenta(m, a.cuenta) or "normal"] if a.cuenta else M(m).cuentas()
        res[m] = {}
        for c in cuentas_m:
            try:
                lista = M(m).modelos("" if c == "normal" else c)
            except Exception as e:  # noqa: BLE001 — one broken account must not hide the others
                res[m][c] = {"error": str(e)[:200]}
                lineas.append(f"{m} · {c}: error: {str(e)[:120]}")
                continue
            res[m][c] = lista
            lineas.append(f"{m} · cuenta {c}")
            lineas += [f"  {x['id']:<20} {x['nombre']:<22} esfuerzos: {', '.join(x['esfuerzos'])}{'  (por defecto)' if x.get('defecto') else ''}" for x in lista]
    out({"modelos": res}, "\n".join(lineas))
    return 0


def cmd_comandos(args):
    out({"comandos": registry.COMANDOS, "json": registry.NOTA_JSON}, registry.tabla() + "\n\n" + registry.NOTA_JSON)
    return 0


def cmd_jobs(args):
    from datetime import datetime

    from . import jobs

    acciones = ["ls", "show", "add", "enable", "disable", "pause", "resume", "rm", "run", "runs", "log", "tick", "install", "uninstall", "status"]
    if not args or args[0] not in acciones:
        raise SystemExit(f"alma: uso: alma jobs {'|'.join(acciones)} …")
    accion, resto = args[0], args[1:]
    if accion == "tick":
        lanzados = jobs.tick()
        out({"started": lanzados}, "\n".join(lanzados) if lanzados else None)
        return 0
    if accion in ("install", "uninstall", "status"):
        if accion == "install":
            via = resto[resto.index("--via-ssh") + 1] if "--via-ssh" in resto[:-1] else ""
            out({"ok": True, "plist": jobs.instalar(via)}, f"jobs: LaunchAgent {jobs.PLIST} cargado (cada minuto{', por ssh ' + via if via else ''})")
        elif accion == "uninstall":
            jobs.desinstalar()
            out({"ok": True}, f"jobs: LaunchAgent {jobs.PLIST} quitado")
        else:
            out({"installed": jobs.instalado()}, f"jobs: LaunchAgent {'activo' if jobs.instalado() else 'NO instalado (`alma jobs install`)'}")
        return 0
    p = Parser(prog=f"alma jobs {accion}")
    p.add_argument("agent", nargs="?" if accion == "ls" else None)
    if accion != "ls":
        p.add_argument("name")
    if accion == "add":
        p.add_argument("--cron")
        p.add_argument("--every")
        p.add_argument("--at")
        p.add_argument("--title")
        p.add_argument("--prompt")
        p.add_argument("--prompt-file")
        p.add_argument("--command", help="program and arguments, quoted as one string (split like a shell, never run by one)")
        from engines import MOTORES

        p.add_argument("--engine", choices=list(MOTORES))
        p.add_argument("--fast", action="store_true", help="fast variant instead of deep")
        p.add_argument("--context-from", nargs="+")
        p.add_argument("--deliver")
        p.add_argument("--deliver-when", choices=["always", "output", "failure"])
        p.add_argument("--alert-after", type=int)
        p.add_argument("--timeout", type=int)
        p.add_argument("--catchup-minutes", type=int)
        p.add_argument("--disabled", action="store_true")
        p.add_argument("--replace", action="store_true")
    if accion == "run":
        p.add_argument("--slot")
        p.add_argument("--detach", action="store_true", help="start it and return at once (the chat's «run now»)")
    if accion in ("runs", "log"):
        p.add_argument("-n", "--limit", dest="n", type=int, default=10 if accion == "runs" else 20)
        p.add_argument("--run", help="one run, with its full output")
    a = p.parse_args(resto)
    if accion == "ls":
        ahora = datetime.now()
        filas = [jobs.vista(ag, j, ahora) for ag in ([cargar(a.agent)] if a.agent else listar()) for j in jobs.todos(ag)]
        texto = "\n".join(f"{'●' if f['enabled'] else '○'} {f['agent']:<8} {f['name']:<20} {next(iter(f['schedule'].values())):<14} "
                          f"próx. {f['next'] or '-':<17} último {f['last_run'] or '-'} {'' if f['last_ok'] in (None, True) else '✗'}"
                          f"{' · ' + str(f['pending']) + ' sin entregar' if f['pending'] else ''}" for f in filas) or "sin jobs"
        out({"v": 2, "jobs": filas, "installed": jobs.instalado()}, texto + ("" if jobs.instalado() else "\n(el programador no está instalado: `alma jobs install`)"))
        return 0
    ag = cargar(a.agent)
    if accion == "add":
        j = jobs.nuevo(ag, a.name, a)
        out({"ok": True, "job": j}, f"{ag.nombre}/{a.name}: creado · {next(iter(j['schedule'].values()))}{'' if j['enabled'] else ' (desactivado)'}")
    elif accion == "show":
        out({"job": jobs.leer(ag, a.name), "state": jobs.estado(ag, a.name)}, json.dumps(jobs.leer(ag, a.name), indent=2, ensure_ascii=False))
    elif accion in ("enable", "disable", "pause", "resume"):
        j = jobs.leer(ag, a.name)
        j["enabled"] = accion in ("enable", "resume")
        jobs.guardar(ag, j)
        out({"v": 2, "ok": True, "agent": ag.nombre, "name": a.name, "enabled": j["enabled"]},
            f"{ag.nombre}/{a.name}: {'activo' if j['enabled'] else 'pausado'}")
    elif accion == "rm":
        f = jobs.carpeta(ag) / f"{a.name}.json"
        if not f.exists():
            raise SystemExit(f"alma: {ag.nombre} no tiene el job «{a.name}»")
        f.unlink()
        out({"ok": True}, f"{ag.nombre}/{a.name}: quitado (su historial sigue en .alma/jobs/{a.name})")
    elif accion == "run" and a.detach:
        jobs.leer(ag, a.name)
        if jobs.corriendo(ag, a.name):
            out({"v": 2, "ok": False, "error": "ya está corriendo", "running": True}, f"{ag.nombre}/{a.name}: ya está corriendo")
            return 1
        jobs.lanzar(ag, a.name)
        out({"v": 2, "ok": True, "started": True, "agent": ag.nombre, "name": a.name}, f"{ag.nombre}/{a.name}: corriendo")
    elif accion == "run":
        slot = datetime.fromisoformat(a.slot) if a.slot else None
        r = jobs.correr(ag, a.name, slot=slot, a_mano=not a.slot)
        out(r, r.get("skipped") or f"{'✓' if r['ok'] else '✗'} {a.name} en {r['seconds']} s · entregado: {r['delivered']}\n\n{r['text']}")
        return 0 if r.get("ok") else 1
    elif accion in ("runs", "log") and a.run:
        r = next((x for x in jobs.corridas(ag, a.name, 100000) if x["id"] == a.run), None)
        if not r:
            raise SystemExit(f"alma: {ag.nombre}/{a.name} no tiene la corrida {a.run}")
        texto = open(r["output"], errors="replace").read() if r.get("output") and os.path.exists(r["output"]) else ""
        out({"v": 2, "run": {**r, "text": texto}}, texto or "(sin salida)")
    elif accion in ("runs", "log"):
        runs = jobs.corridas(ag, a.name, a.n)
        for r in runs:
            r["output_preview"] = (open(r["output"], errors="replace").read(300).strip()
                                   if r.get("output") and os.path.exists(r["output"]) else "")
        out({"v": 2, "agent": ag.nombre, "name": a.name, "runs": list(reversed(runs))}, "\n".join(f"{'✓' if r['ok'] else '✗'} {r['id']} {r.get('engine') or ''} {r['seconds']} s"
                                      f" · entrega: {'sí' if r['delivered'] else 'pendiente' if r['delivered'] is False else 'no aplica'}" for r in runs) or "sin corridas")
    return 0


def cmd_backup(args):
    from . import backup

    accion = args[0] if args else "status"
    if accion not in ("run", "status"):
        raise SystemExit("uso: alma backup run|status")
    try:
        if accion == "run":
            r = backup.correr()
            if JSON:
                out(r, "")
            return 0  # quiet when all is well: a daily job only speaks on failure
        snaps = backup.estado()
        out({"snapshots": snaps}, "\n".join(f"{s['id']}  {s['time']}  {s['files']} archivos" for s in snaps) or "sin respaldos")
        return 0
    except backup.Fallo as e:
        if JSON:
            print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        else:
            print(f"⚠️ Respaldo de Alma falló: {e}")
        return 1


def cmd_plugins(_):
    from . import plugins

    r = plugins.resumen()
    out({"plugins": r}, "\n".join(f"{kind:<11} " + (", ".join(f"{p['name']}{'' if p['builtin'] else ' (tuyo)'}" for p in lista) or "—")
                                  for kind, lista in r.items()) + f"\n\nTuyos van en {plugins.carpetas('rules')[1].parent}/<tipo>/")
    return 0


def cmd_aliases(_):
    usados = alias.usados()
    filas = [{"alias": es, "now": en, "uses": usados.get(es, (0, ""))[0], "last": usados.get(es, (0, ""))[1]}
             for tabla in (alias.COMMANDS, alias.AGENT, alias.FLAGS, *alias.SUB.values()) for es, en in tabla.items()]
    filas = sorted({f["alias"]: f for f in filas}.values(), key=lambda f: (-f["uses"], f["alias"]))
    vivos = [f for f in filas if f["uses"]]
    out({"aliases": filas}, ("Alias en español aún en uso (no quitar todavía):\n" + "\n".join(
        f"  {f['alias']:<16} → {f['now']:<16} {f['uses']} usos, último {f['last']}" for f in vivos) if vivos else "Ningún alias en español se ha usado: se pueden quitar.")
        + f"\n({len(filas) - len(vivos)} alias sin uso desde que se cuentan)")
    return 0


def _main(argv) -> int:
    global JSON, V2
    argv = alias.normalizar(argv)
    if "--v2" in argv:
        V2 = True
        argv = [x for x in argv if x != "--v2"]
    if "--json" in argv:
        JSON = True
        es_enviar = len(argv) > 1 and argv[0] not in COMANDOS and argv[1] == "send"
        if not es_enviar:  # `send --json` keeps its own channel contract
            argv = [x for x in argv if x != "--json"]
    if not argv or argv[0] in ("help", "--help", "-h"):
        out({"comandos": registry.COMANDOS}, __doc__)
        return 0
    c = argv[0]
    if c == "--skill":
        out({"skill": registry.skill()}, registry.skill())
        return 0
    tabla = {"ls": cmd_ls, "hook": cmd_hook, "summarize": cmd_resumir, "remember": cmd_recordar, "forget": cmd_olvidar,
             "memory": cmd_memoria, "history": cmd_historial, "go": cmd_go, "test": cmd_test, "review": cmd_revisar, "generate": cmd_generar,
             "create": cmd_crear, "status": cmd_estado, "stop": cmd_parar, "quota": cmd_cupo, "accounts": cmd_cuentas,
             "install": cmd_instalar, "new": cmd_nuevo, "models": cmd_modelos, "commands": cmd_comandos, "jobs": cmd_jobs,
             "aliases": cmd_aliases, "plugins": cmd_plugins, "backup": cmd_backup}
    if c == "serve":
        server.servir(argv[1])
        return 0
    if c in tabla:
        return tabla[c](argv[1:]) or 0
    if c.startswith("-"):
        raise SystemExit(f"alma: opción desconocida «{c}». Mira `alma commands`")
    return cmd_agente(argv) or 0


def main(argv) -> int:
    try:
        return _main(argv)
    except settings.Invalido as e:
        error = str(e)
    except (KeyboardInterrupt, BrokenPipeError):
        raise
    except Exception as e:
        from . import observability

        observability.fallo_cli(e, argv)
        raise
    except SystemExit as e:
        if not isinstance(e.code, str):
            raise
        error = e.code.removeprefix("alma: ")
    if JSON:
        print(json.dumps({"ok": False, "error": error}, ensure_ascii=False))
    else:
        print(f"alma: {error}", file=sys.stderr)
    return 1
