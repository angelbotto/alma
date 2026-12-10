import base64
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# 1×1 PNG
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def pdf_con_texto(texto: str) -> bytes:
    contenido = f"BT /F1 12 Tf 72 720 Td ({texto}) Tj ET".encode()
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(contenido)).encode() + b" >>\nstream\n" + contenido + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, pos = b"%PDF-1.4\n", []
    for i, o in enumerate(objetos, 1):
        pos.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{p:010d} 00000 n \n".encode() for p in pos)
    out += f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


def xlsx(ruta: Path):
    m = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    r = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    with zipfile.ZipFile(ruta, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {m} {r}><sheets><sheet name="Gastos" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst {m}><si><t>Mes</t></si><si><t>Octubre</t></si></sst>')
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {m}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>120000</v></c></row>'
                   '<row r="2"><c r="A2" t="s"><v>1</v></c></row></sheetData></worksheet>')


class Adjuntos(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        os.environ["ALMA_HOME"] = str(self.tmp)
        shutil.copytree(REPO / "examples" / "toy", self.tmp / "lumen")
        (self.tmp / "_comun").mkdir()
        (self.tmp / "_comun" / "config.json").write_text(json.dumps({"usuario": "Sam"}))
        from alma.config import cargar

        self.ag = cargar("lumen")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def preparar(self, *adjuntos):
        from alma import attachments as adj

        return adj.preparar(self.ag, list(adjuntos))

    def b64(self, nombre, datos: bytes):
        return {"nombre": nombre, "b64": base64.b64encode(datos).decode()}

    def test_imagen_va_como_imagen_y_se_guarda_en_el_agente(self):
        texto, imgs = self.preparar(self.b64("foto.png", PNG))
        self.assertEqual(len(imgs), 1)
        self.assertTrue(imgs[0].startswith(str(self.ag.estado / "adjuntos")))
        self.assertIn("va como imagen", texto)

    @unittest.skipUnless(shutil.which("pdftotext"), "sin pdftotext")
    def test_pdf_con_texto(self):
        texto, imgs = self.preparar(self.b64("acta.pdf", pdf_con_texto("Firmamos el contrato de Initech el viernes")))
        self.assertIn("Firmamos el contrato de Initech", texto)
        self.assertEqual(imgs, [])

    def test_excel_csv_y_texto(self):
        x = self.tmp / "gastos.xlsx"
        xlsx(x)
        c = self.tmp / "datos.csv"
        c.write_text("mes,valor\noct,120000\n")
        texto, _ = self.preparar({"ruta": str(x)}, {"ruta": str(c)})
        self.assertIn("Hoja «Gastos»", texto)
        self.assertIn("A1=Mes, B1=120000", texto)
        self.assertIn("A2=Octubre", texto)
        self.assertIn("oct,120000", texto)

    @unittest.skipUnless(shutil.which("textutil"), "sin textutil")
    def test_word(self):
        t = self.tmp / "nota.txt"
        t.write_text("Propuesta para BEU")
        subprocess.run(["textutil", "-convert", "docx", str(t), "-output", str(self.tmp / "nota.docx")], check=True)
        texto, _ = self.preparar({"ruta": str(self.tmp / "nota.docx")})
        self.assertIn("Propuesta para BEU", texto)

    @unittest.skipUnless(shutil.which("ffmpeg"), "sin ffmpeg")
    def test_video_da_fotogramas_y_audio_se_transcribe_o_lo_dice(self):
        v = self.tmp / "clip.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=10", "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=2", "-shortest", str(v)], capture_output=True, check=True)
        texto, imgs = self.preparar({"ruta": str(v)})
        self.assertGreaterEqual(len(imgs), 1)
        self.assertIn("fotogramas clave", texto)
        self.assertIn("transcripción local", texto)

    def test_limites(self):
        from alma import attachments as adj

        with self.assertRaises(adj.Rechazo):
            self.preparar(*[self.b64(f"{i}.png", PNG) for i in range(adj.MAX_ARCHIVOS + 1)])
        with self.assertRaises(adj.Rechazo):
            self.preparar({"nombre": "x.png", "b64": "no es base64!!"})
        with self.assertRaises(adj.Rechazo):
            self.preparar({"ruta": str(self.tmp / "no-existe.pdf")})
        grande = self.tmp / "grande.bin"
        with open(grande, "wb") as f:
            f.truncate(adj.MAX_MB * 1048576 + 1)
        with self.assertRaises(adj.Rechazo):
            self.preparar({"ruta": str(grande)})
        # Nothing is left behind from a rejected batch.
        self.assertEqual(list((self.ag.estado / "adjuntos").glob("*/*")), [])

    def test_nombre_no_escapa_de_la_carpeta(self):
        texto, imgs = self.preparar(self.b64("../../../fuera.png", PNG))
        self.assertTrue(Path(imgs[0]).resolve().is_relative_to((self.ag.estado / "adjuntos").resolve()))
