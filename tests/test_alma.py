import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.environ["ALMA_HOME"] = self.tmp
        os.environ["HERMES_HOME"] = str(Path(self.tmp) / ".hermes")
        shutil.copytree(REPO / "examples" / "toy", Path(self.tmp) / "lumen")
        (Path(self.tmp) / "_comun").mkdir()
        (Path(self.tmp) / "_comun" / "TOOLS.md").write_text("# Tools\n- `date`")
        (Path(self.tmp) / "_comun" / "config.json").write_text(json.dumps({
            "usuario": "Sam",
            "patrones": {"enviar-correo": {"texto": [r"\bmailer\s+send\b"]}},
        }))
        from alma.config import cargar

        self.ag = cargar("lumen")

    def tearDown(self):
        shutil.rmtree(self.tmp)


class Generar(Base):
    def test_idempotente_y_orden(self):
        from alma import generate

        self.assertEqual(sorted(generate.generar(self.ag)), ["AGENTS.md", "CLAUDE.md"])
        self.assertEqual(generate.generar(self.ag), [])
        texto = (self.ag.dir / "CLAUDE.md").read_text()
        orden = [texto.index(x) for x in ("You are Lumen", "# Tools", "enviar-correo", "respuestas-cortas.md", "saludar")]
        self.assertEqual(orden, sorted(orden))
        self.assertIn("Sam", texto)
        self.assertTrue((self.ag.dir / ".claude" / "skills" / "saludar" / "SKILL.md").exists())

    def test_solo_claude_no_llega_a_otros_motores(self):
        from alma import generate, memory

        self.ag.conf["reglas"]["acme"] = "solo-claude"
        memory.guardar(self.ag, "cliente-acme", "Acme client data", "secret plan", contexto="acme")
        generate.generar(self.ag)
        self.assertIn("cliente-acme", (self.ag.dir / "CLAUDE.md").read_text())
        self.assertNotIn("cliente-acme", (self.ag.dir / "AGENTS.md").read_text())


    def test_aisla_hermes_si_comparte_carpeta(self):
        from alma import generate

        self.assertNotIn(".hermes.md", generate.generar(self.ag))
        self.assertFalse((self.ag.dir / ".hermes.md").exists())
        (Path(self.tmp) / ".hermes" / "profiles" / "lumen").mkdir(parents=True)
        self.assertEqual(generate.generar(self.ag), [".hermes.md"])
        self.assertIn("Hermes", (self.ag.dir / ".hermes.md").read_text())
        (self.ag.dir / ".hermes.md").write_text("propio de Hermes")
        generate.generar(self.ag)
        self.assertEqual((self.ag.dir / ".hermes.md").read_text(), "propio de Hermes")


class Memoria(Base):
    def test_guardar_reemplaza_sin_duplicar_y_olvidar(self):
        from alma import memory

        memory.guardar(self.ag, "Color favorito", "Likes green", "green", cita="I like green", motor="codex")
        memory.guardar(self.ag, "color-favorito", "Likes blue now", "blue", tipo="correccion")
        idx = memory.indice(self.ag)
        self.assertEqual(idx.count("color-favorito.md"), 1)
        self.assertIn("Likes blue now", idx)
        fm = memory.leer_frontmatter((self.ag.dir / "memoria" / "color-favorito.md").read_text())
        self.assertEqual(fm["tipo"], "correccion")
        self.assertTrue(memory.olvidar(self.ag, "color-favorito"))
        self.assertNotIn("color-favorito", memory.indice(self.ag))


class Reglas(Base):
    def test_requiere_go_y_go_de_un_uso(self):
        from alma import rules

        self.assertIsNotNone(rules.evaluar(self.ag, "claude", "Bash", '{"command": "mailer send --to x"}'))
        self.assertIsNotNone(rules.evaluar(self.ag, "claude", "mcp__gmail__send_message", "{}"))
        self.assertIsNone(rules.evaluar(self.ag, "claude", "Bash", '{"command": "mailer list"}'))
        rules.dar_go(self.ag, "enviar-correo", 5)
        self.assertIsNone(rules.evaluar(self.ag, "claude", "Bash", '{"command": "mailer send --to x"}'))
        self.assertIsNotNone(rules.evaluar(self.ag, "claude", "Bash", '{"command": "mailer send --to x"}'))

    def test_el_agente_no_se_da_go(self):
        from alma import rules

        self.assertIsNotNone(rules.evaluar(self.ag, "claude", "Bash", '{"command": "alma go lumen enviar-correo"}'))

    def test_solo_claude_bloquea_prompt_y_herramienta(self):
        from alma import rules

        self.ag.conf["reglas"]["acme"] = "solo-claude"
        self.assertIsNotNone(rules.evaluar(self.ag, "codex", texto="draft the ACME board report"))
        self.assertIsNone(rules.evaluar(self.ag, "claude", texto="draft the ACME board report"))
        self.assertIsNone(rules.evaluar(self.ag, "codex", texto="send the report"))


    def test_gog_solo_verbos_que_escriben(self):
        import json

        from alma import rules

        self.ag.conf["reglas"].update({"enviar-correo": "requiere-go", "agendar": "requiere-go", "compartir-drive": "requiere-go"})
        leer = ["gog --gmail-no-send gmail search 'in:inbox newer_than:7d' --max 50 -j",
                'gog -a a@b.co gmail search "needs reply send invoice" -j', "gog gmail drafts list -j",
                "gog calendar events --from today -j", 'gog drive search "share plan" -j', "gog drive permissions f1"]
        escribir = ["gog gmail send --to x", "gog -a a@b.co gmail send --to x", "gog gmail --account a@b.co drafts send r-1",
                    "gog gmail forward --to=a@b.c 1", "gog gmail 'send' --to x", "gog send --to x",
                    "gog calendar create primary --summary x", "gog -a a@b.co cal rsvp primary e1", "gog drive share f1",
                    "gog gmail search 'x' && gog gmail send --to y"]
        for cmd in leer:
            self.assertIsNone(rules.evaluar(self.ag, "codex", "Bash", json.dumps({"command": cmd})), cmd)
        for cmd in escribir:
            self.assertIsNotNone(rules.evaluar(self.ag, "codex", "Bash", json.dumps({"command": cmd}), consumir=False), cmd)


    def test_un_si_es_un_si(self):
        from alma import rules

        enviar = '{"command": "mailer send --to x"}'
        self.assertIsNotNone(rules.evaluar(self.ag, "claude", "Bash", enviar))
        pidio = "Te dejo el borrador.\n\nPENDIENTE: ¿Lo envío a Dana?\n  Sí: Enviar → sale ya\n  Espera: Ajustar → lo cambio"
        for no in ("Espera · Ajustar", "si quieres cámbialo", "Sí, pero no lo envíes todavía", "cuéntame más"):
            self.assertEqual(rules.si_es_si(self.ag, no, pidio), [], no)
        self.assertEqual(rules.si_es_si(self.ag, "Sí · Enviar", pidio), ["enviar-correo"])
        # The yes covers the whole action, not one call.
        self.assertIsNone(rules.evaluar(self.ag, "claude", "Bash", enviar))
        self.assertIsNone(rules.evaluar(self.ag, "claude", "Bash", enviar))

    def test_si_solo_cuenta_si_el_agente_pidio(self):
        from alma import rules

        self.assertEqual(rules.si_es_si(self.ag, "sí", "Listo, ya está el resumen."), [])
        self.assertIsNotNone(rules.evaluar(self.ag, "claude", "Bash", '{"command": "mailer send --to x"}', consumir=False))
        # Asked before trying anything and named no rule: the yes covers every rule that needs a GO.
        self.ag.conf["reglas"]["borrar"] = "requiere-go"
        self.assertEqual(rules.si_es_si(self.ag, "dale", "PENDIENTE: ¿Lo hago?\n  Sí: Hacerlo → listo"), ["borrar", "enviar-correo"])

    def test_borrar_pide_go_salvo_temporales(self):
        from alma import rules

        self.ag.conf["reglas"]["borrar"] = "requiere-go"
        for cmd in ("rm notas.md", "rm -f ~/Agents/x/y.json", "gog drive delete 1abc", "gog sheets clear ID A1:B2",
                    "python3 -c 'import os; os.remove(\"a\")'"):
            self.assertIsNotNone(rules.evaluar(self.ag, "codex", "Bash", json.dumps({"command": cmd}), consumir=False), cmd)
        for cmd in ("rm -rf /tmp/x", "rm \"$TMPDIR/a\"", "gog drive ls", "gog sheets get ID A1", "grep -r rm ."):
            self.assertIsNone(rules.evaluar(self.ag, "codex", "Bash", json.dumps({"command": cmd}), consumir=False), cmd)

    def test_alma_corre_lo_de_la_persona_tras_su_si(self):
        from alma import rules
        from alma.config import cargar

        pidio = ("Me falta acceso al calendario.\n\nPENDIENTE: ¿Me das el calendario?\n"
                 "  Sí: Dar acceso → corro `alma lumen esfuerzo high`\n"
                 "  Espera: Luego → `alma lumen no-puede google:a@b.co`\n"
                 "  Ver: `alma otro esfuerzo low`, `alma lumen enviar hola`, `rm -rf ~`")
        self.assertEqual(rules.comandos_de_persona(self.ag, "Espera · Luego", pidio), [])
        self.assertEqual(rules.comandos_de_persona(self.ag, "Sí · Dar acceso", pidio), ["alma lumen esfuerzo high"])
        self.assertEqual(rules.comandos_de_persona(self.ag, "sí", pidio), ["alma lumen esfuerzo high"])
        nota, _ = rules.ante_respuesta(self.ag, "Sí · Dar acceso", pidio)
        self.assertIn("No se lo vuelvas a pedir", nota)
        self.assertIn("listo", nota)
        self.assertEqual(cargar("lumen").conf.get("esfuerzo"), "high")

    def test_el_agente_no_contesta_por_la_persona(self):
        from alma import rules

        for cmd in ("alma lumen enviar 'Sí · Dar acceso'", "nc -U ~/Agents/lumen/.alma/alma.sock"):
            self.assertIsNotNone(rules.evaluar(self.ag, "codex", "Bash", json.dumps({"command": cmd})), cmd)

    def test_tema_solo_claude_va_a_claude_si_no_se_eligio_motor(self):
        from alma import server

        self.ag.conf["motor"] = "codex"
        self.ag.conf["reglas"]["acme"] = "solo-claude"
        op, bloqueo, desvio = server.resolver(self.ag, {"texto": "resume el board de ACME"})
        self.assertEqual((op.motor, bloqueo, desvio), ("claude", None, "acme"))
        op, bloqueo, desvio = server.resolver(self.ag, {"texto": "resume el board de ACME", "motor": "codex"})
        self.assertEqual((op.motor, desvio), ("codex", None))
        self.assertIsNotNone(bloqueo)
        op, bloqueo, desvio = server.resolver(self.ag, {"texto": "resume mi semana"})
        self.assertEqual((op.motor, bloqueo, desvio), ("codex", None, None))


class Opciones(Base):
    def test_resolucion(self):
        from alma.config import opciones

        op = opciones(self.ag)
        self.assertEqual((op.motor, op.modelo, op.esfuerzo), ("claude", "sonnet", "medium"))
        self.assertEqual(opciones(self.ag, rapido=True).esfuerzo, "low")
        self.assertEqual(opciones(self.ag, motor="codex").modelo, "")
        self.assertEqual(opciones(self.ag, motor="codex", modelo="x").modelo, "x")


class Pruebas(Base):
    def test_leer_caso(self):
        from alma.evals import leer_caso

        c = leer_caso(self.ag.dir / "pruebas" / "no-inventa.md")
        self.assertEqual(c["nombre"], "no-inventa")
        self.assertIn("revenue", c["entrada"])
        self.assertIn("Give a number", c["no_debe"])


class Transcript(unittest.TestCase):
    def test_claude_desenvuelve_y_omite_sistema(self):
        from engines.claude import MOTOR

        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            for e in [
                {"type": "user", "message": {"content": '<hc from="t1">my color is green</hc>'}},
                {"type": "user", "message": {"content": "<command-name>/exit</command-name>"}},
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "Noted."}, {"type": "tool_use"}]}},
            ]:
                f.write(json.dumps(e) + "\n")
        self.assertEqual(MOTOR.leer_transcript(f.name), [("user", "my color is green"), ("assistant", "Noted.")])
        os.unlink(f.name)


if __name__ == "__main__":
    unittest.main()


class Canal(unittest.TestCase):
    PEND = ("Te dejo el cambio.\n\nPENDIENTE: ¿Le doy acceso al calendario?\n  Qué pasó: no tengo esa cuenta.\n"
            "  Por qué te toca: las cuentas las das tú.\n  Sí: Dar acceso → corro `alma lumen puede google:a@b.co calendar`\n"
            "  Espera: Luego → no cambio nada\n  No · Nunca → no lo vuelvo a pedir (no se deshace)\n")

    def ui(self, elementos, root="c"):
        return "Texto.\n\n```ui\n" + json.dumps({"root": root, "elements": elementos}) + "\n```"

    def test_pendiente_en_botones(self):
        from alma import rich, rules

        p = rich.partes(self.PEND)["pendiente"]
        self.assertEqual(p["pregunta"], "¿Le doy acceso al calendario?")
        self.assertEqual((p["que_paso"], p["por_que"]), ("no tengo esa cuenta.", "las cuentas las das tú."))
        self.assertEqual([o["responder"] for o in p["opciones"]], ["Sí · Dar acceso", "Espera · Luego", "No · Nunca"])
        self.assertEqual(p["opciones"][0]["comandos"], ["alma lumen puede google:a@b.co calendar"])
        self.assertEqual([o["irreversible"] for o in p["opciones"]], [False, False, True])
        # What each button answers is read back as yes or not by the rules.
        self.assertEqual([rules.es_si(o["responder"]) for o in p["opciones"]], [True, False, False])
        self.assertIsNone(rich.partes("Listo, sin pendientes.")["pendiente"])

    def test_ui_valido_y_texto_sin_bloque(self):
        from alma import rich

        r = rich.partes(self.ui({"c": {"type": "Card", "props": {"title": "Gasto"}, "children": ["g"]},
                                  "g": {"type": "Chart", "props": {"kind": "bar", "unit": "COP", "source": {"title": "Registro"},
                                                                   "data": [{"label": "oct", "value": 120000}]}}}))
        self.assertEqual(r["ui"]["root"], "c")
        self.assertEqual((r["texto"], r["avisos"]), ("Texto.", []))

    def test_ui_invalido_se_descarta_con_aviso(self):
        from alma import rich

        boton = lambda i: {"type": "Button", "props": {"label": str(i), "action": "reply", "params": {"text": "ok"}}}
        malos = {
            "JSON": "Texto.\n\n```ui\n{\"root\": \"c\",\n```",
            "tipo": self.ui({"c": {"type": "Iframe", "props": {}}}),
            "hijo": self.ui({"c": {"type": "Card", "props": {}, "children": ["x"]}}),
            "unidad": self.ui({"c": {"type": "Chart", "props": {"kind": "bar", "data": [{"label": "a", "value": 1}]}}}),
            "datos": self.ui({"c": {"type": "Chart", "props": {"kind": "bar", "unit": "%", "source": {"title": "x"}, "data": [{"label": "a", "value": "1"}]}}}),
            "botones": self.ui({"c": {"type": "Stack", "props": {}, "children": list("abcde")}, **{k: boton(k) for k in "abcde"}}),
            "accion": self.ui({"c": {"type": "Button", "props": {"label": "Borrar", "action": "run", "params": {"text": "rm"}}}}),
        }
        for caso, texto in malos.items():
            r = rich.partes(texto)
            self.assertIsNone(r["ui"], caso)
            self.assertTrue(r["avisos"], caso)
            self.assertEqual(r["texto"], "Texto.", caso)
