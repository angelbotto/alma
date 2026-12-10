"""Attachments for `enviar`: images, documents, spreadsheets, audio and video, so the engine really gets them.

  in : "adjuntos": [{"nombre": "acta.pdf", "tipo": "application/pdf", "b64": "…"} | {"nombre": …, "ruta": "/abs/path"}]
       b64 for channels on another machine, ruta for files on this one.

Each file is saved in <agent>/.alma/adjuntos/<stamp>/ (the agent's folder, never the repo) and turned into:
  images      native images for the engine (HEIC/TIFF/BMP → JPEG, at most 2000 px)
  PDF         its text (pdftotext); a scanned PDF without text goes as images of its first pages
  documents   text: Word/RTF/ODT/HTML via textutil, Excel as CSV per sheet, PowerPoint per slide, CSV/JSON/code as is
  audio       a local transcript (whisper.cpp: audio may be from a solo-claude topic and never leaves the machine)
  video       its transcript plus a few key frames as images
Limits: MAX_ARCHIVOS files, MAX_MB each, MAX_TOTAL_MB in all. Folders older than GUARDAR_DIAS are removed."""
import base64
import binascii
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from .config import Agente

MAX_ARCHIVOS = 8
MAX_MB = 25
MAX_TOTAL_MB = 60
MAX_TEXTO = 120_000
MAX_PAGINAS_IMAGEN = 4
MAX_FOTOGRAMAS = 6
GUARDAR_DIAS = 30
MODELO_WHISPER = os.environ.get("ALMA_WHISPER_MODELO") or os.path.expanduser("~/.cache/whisper/ggml-large-v3-turbo-q5_0.bin")

IMAGEN = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
IMAGEN_CONVERTIR = {".heic", ".heif", ".tif", ".tiff", ".bmp"}
TEXTO = re.compile(r"\.(txt|md|markdown|csv|tsv|json|jsonl|ya?ml|toml|ini|log|xml|css|scss|js|mjs|cjs|jsx|ts|tsx|py|rb|go|rs"
                   r"|java|kt|swift|c|h|cpp|hpp|cs|php|sql|sh|zsh|bash|lua|ex|exs|vue|svelte|graphql|proto|tf|conf|ics|vcf|eml)$", re.I)
TEXTUTIL = {".doc", ".docx", ".rtf", ".rtfd", ".odt", ".html", ".htm", ".webarchive", ".wordml"}
AUDIO = {".mp3", ".m4a", ".wav", ".ogg", ".oga", ".opus", ".aac", ".flac", ".amr", ".caf", ".aiff", ".aif"}
VIDEO = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".3gp"}


class Rechazo(ValueError):
    pass


def _correr(argv, timeout=300, **kw):
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, **kw)


def _recortar(t: str) -> str:
    t = t.strip()
    return t if len(t) <= MAX_TEXTO else t[:MAX_TEXTO] + f"\n[… recortado: seguían {len(t) - MAX_TEXTO} caracteres]"


def _tam(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


def _nombre_seguro(n: str) -> str:
    n = Path(n or "adjunto").name
    return re.sub(r"[^\w.\- áéíóúñÁÉÍÓÚÑ]", "_", n)[:120] or "adjunto"


def _purgar(base: Path):
    limite = time.time() - GUARDAR_DIAS * 86400
    for d in base.glob("*"):
        try:
            if d.is_dir() and d.stat().st_mtime < limite:
                shutil.rmtree(d)
        except OSError:
            pass


def _imagen(p: Path, carpeta: Path) -> Path:
    """A JPEG/PNG/GIF/WebP the engines take, at most 2000 px on the long side."""
    ext = p.suffix.lower()
    if ext in IMAGEN_CONVERTIR:
        dest = carpeta / (p.stem + ".jpg")
        _correr(["sips", "-s", "format", "jpeg", str(p), "--out", str(dest)], timeout=60)
        p = dest if dest.exists() else p
    if shutil.which("sips") and p.suffix.lower() in (".jpg", ".jpeg", ".png"):
        _correr(["sips", "-Z", "2000", str(p)], timeout=60)
    return p


def _xlsx(p: Path) -> str:
    """Every sheet as CSV-ish lines, without third-party libraries."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    with zipfile.ZipFile(p) as z:
        comunes = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
                comunes.append("".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")))
        libro = ElementTree.fromstring(z.read("xl/workbook.xml"))
        rels = {r.get("Id"): r.get("Target") for r in ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
        out = []
        for h in libro.find("m:sheets", ns):
            destino = rels.get(h.get(f"{{{ns['r']}}}id"), "").lstrip("/")
            ruta = destino if destino.startswith("xl/") else "xl/" + destino
            if ruta not in z.namelist():
                continue
            out.append(f"## Hoja «{h.get('name')}»")
            for fila in ElementTree.fromstring(z.read(ruta)).iter(f"{{{ns['m']}}}row"):
                celdas = []
                for c in fila.findall("m:c", ns):
                    v = c.find("m:v", ns)
                    if c.get("t") == "s" and v is not None:
                        val = comunes[int(v.text)]
                    elif c.get("t") == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter(f"{{{ns['m']}}}t"))
                    else:
                        val = v.text if v is not None else ""
                    celdas.append(f"{c.get('r')}={val}" if val not in ("", None) else "")
                linea = ", ".join(x for x in celdas if x)
                if linea:
                    out.append(linea)
        return "\n".join(out)


def _pptx(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        laminas = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
        out = []
        for i, n in enumerate(laminas, 1):
            textos = [t.text for t in ElementTree.fromstring(z.read(n)).iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t") if t.text]
            out.append(f"## Lámina {i}\n" + "\n".join(textos))
        return "\n\n".join(out)


def transcribir(p: Path, carpeta: Path) -> str:
    """Local transcript with whisper.cpp. Empty string with the reason if it cannot."""
    cli = shutil.which("whisper-cli") or shutil.which("whisper-cpp")
    if not cli or not Path(MODELO_WHISPER).exists():
        return "(no hay whisper.cpp o su modelo en esta máquina: no pude transcribirlo)"
    wav = carpeta / (p.stem + ".16k.wav")
    r = _correr(["ffmpeg", "-nostdin", "-y", "-i", str(p), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)], timeout=600)
    if r.returncode != 0 or not wav.exists():
        return "(no tiene audio que pueda leer)"
    salida = carpeta / p.stem
    _correr([cli, "-m", MODELO_WHISPER, "-l", "auto", "-nt", "-otxt", "-of", str(salida), "-f", str(wav)], timeout=1800)
    wav.unlink(missing_ok=True)
    txt = salida.with_suffix(".txt")
    return txt.read_text(errors="replace").strip() if txt.exists() else "(whisper.cpp no devolvió texto)"


def _duracion(p: Path) -> float:
    r = _correr(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(p)], timeout=60)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def _fotogramas(p: Path, carpeta: Path) -> list:
    """Up to MAX_FOTOGRAMAS frames: scene changes first, evenly spaced if the video barely changes."""
    d = carpeta / (p.stem + "-fotogramas")
    d.mkdir(exist_ok=True)
    _correr(["ffmpeg", "-nostdin", "-y", "-i", str(p), "-vf", "select='gt(scene,0.35)',scale='min(1280,iw)':-2",
             "-vsync", "vfr", "-frames:v", str(MAX_FOTOGRAMAS), str(d / "escena-%02d.jpg")], timeout=600)
    fotos = sorted(d.glob("escena-*.jpg"))
    if len(fotos) < 2:
        dur = _duracion(p) or 1
        for i in range(min(4, MAX_FOTOGRAMAS)):
            t = dur * (i + 0.5) / 4
            dest = d / f"t{i:02d}.jpg"
            _correr(["ffmpeg", "-nostdin", "-y", "-ss", f"{t:.2f}", "-i", str(p), "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2", str(dest)], timeout=120)
        fotos = sorted(d.glob("t*.jpg"))
    return fotos[:MAX_FOTOGRAMAS]


def _guardar(a: dict, carpeta: Path) -> Path:
    nombre = _nombre_seguro(a.get("nombre") or Path(a.get("ruta") or "").name)
    dest = carpeta / nombre
    if a.get("b64"):
        try:
            dest.write_bytes(base64.b64decode(a["b64"], validate=True))
        except (binascii.Error, ValueError):
            raise Rechazo(f"«{nombre}» no llegó bien (base64 inválido)")
    elif a.get("ruta"):
        origen = Path(a["ruta"]).expanduser()
        if not origen.is_file():
            raise Rechazo(f"«{nombre}»: no existe {origen} en esta máquina")
        if origen.stat().st_size > MAX_MB * 1048576:
            raise Rechazo(f"«{nombre}» pesa {_tam(origen.stat().st_size)} (máximo {MAX_MB} MB por archivo)")
        shutil.copyfile(origen, dest)
    else:
        raise Rechazo(f"«{nombre}» no trae contenido (b64) ni ruta")
    if dest.stat().st_size > MAX_MB * 1048576:
        tam = dest.stat().st_size
        dest.unlink()
        raise Rechazo(f"«{nombre}» pesa {_tam(tam)} (máximo {MAX_MB} MB por archivo)")
    return dest


def convertir(p: Path, carpeta: Path):
    """(text for the message, images) for one saved file."""
    ext, tam = p.suffix.lower(), _tam(p.stat().st_size)
    cab = f"Adjunto «{p.name}» ({tam}, guardado en {p})"
    if ext in IMAGEN or ext in IMAGEN_CONVERTIR:
        return f"[{cab}: va como imagen]", [_imagen(p, carpeta)]
    if ext == ".pdf":
        r = _correr(["pdftotext", "-layout", str(p), "-"], timeout=120)
        texto = r.stdout if r.returncode == 0 else ""
        if len("".join(texto.split())) >= 20:
            return f"[{cab}, PDF, texto extraído]\n```\n{_recortar(texto)}\n```", []
        _correr(["pdftoppm", "-r", "110", "-jpeg", "-l", str(MAX_PAGINAS_IMAGEN), str(p), str(carpeta / (p.stem + "-pag"))], timeout=180)
        paginas = sorted(carpeta.glob(p.stem + "-pag*.jpg"))
        return f"[{cab}, PDF escaneado sin texto: van sus primeras {len(paginas)} páginas como imágenes]", paginas
    if ext in (".xlsx", ".xlsm"):
        try:
            return f"[{cab}, Excel, celdas por hoja]\n```\n{_recortar(_xlsx(p))}\n```", []
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, ValueError, IndexError) as e:
            return f"[{cab}, Excel que no pude leer: {e}]", []
    if ext == ".pptx":
        try:
            return f"[{cab}, PowerPoint, texto por lámina]\n```\n{_recortar(_pptx(p))}\n```", []
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as e:
            return f"[{cab}, PowerPoint que no pude leer: {e}]", []
    if ext in TEXTUTIL or ext == ".pages":
        r = _correr(["textutil", "-convert", "txt", "-stdout", str(p)], timeout=120) if shutil.which("textutil") else None
        if r and r.returncode == 0 and r.stdout.strip():
            return f"[{cab}, documento, texto]\n```\n{_recortar(r.stdout)}\n```", []
        return f"[{cab}: documento que no pude convertir a texto]", []
    if TEXTO.search(p.name):
        return f"[{cab}, texto]\n```\n{_recortar(p.read_text(errors='replace'))}\n```", []
    if ext in AUDIO:
        return f"[{cab}, audio, transcripción local]\n```\n{_recortar(transcribir(p, carpeta))}\n```", []
    if ext in VIDEO:
        fotos = _fotogramas(p, carpeta)
        dur = _duracion(p)
        return (f"[{cab}, video de {int(dur // 60)}:{int(dur % 60):02d}: transcripción local y {len(fotos)} fotogramas clave como imágenes]\n"
                f"```\n{_recortar(transcribir(p, carpeta))}\n```"), fotos
    return f"[{cab}: tipo que no sé convertir; puedes abrirlo desde esa ruta]", []


def preparar(ag: Agente, adjuntos: list, avisar=lambda t: None):
    """Save and convert the attachments. Returns (text to put before the message, image paths).
    Raises Rechazo when they go over the limits."""
    if not adjuntos:
        return "", []
    if len(adjuntos) > MAX_ARCHIVOS:
        raise Rechazo(f"son {len(adjuntos)} adjuntos (máximo {MAX_ARCHIVOS})")
    base = ag.estado / "adjuntos"
    base.mkdir(exist_ok=True)
    _purgar(base)
    carpeta = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=base))
    guardados, total = [], 0
    try:
        for a in adjuntos:
            p = _guardar(a, carpeta)
            total += p.stat().st_size
            if total > MAX_TOTAL_MB * 1048576:
                raise Rechazo(f"los adjuntos pasan de {MAX_TOTAL_MB} MB en total")
            guardados.append(p)
    except Rechazo:
        shutil.rmtree(carpeta, ignore_errors=True)
        raise
    textos, imagenes = [], []
    for p in guardados:
        if p.suffix.lower() in AUDIO | VIDEO:
            avisar(f"Transcribiendo «{p.name}»…")
        t, imgs = convertir(p, carpeta)
        textos.append(t)
        imagenes += imgs
    return "\n\n".join(textos), [str(i) for i in imagenes]
