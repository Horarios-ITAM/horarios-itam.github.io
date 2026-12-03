# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "beautifulsoup4",
#     "requests",
# ]
# ///
import base64
import re
import unicodedata
import requests
from bs4 import BeautifulSoup
from pathlib import Path
from urllib.parse import urljoin, urlparse, unquote
import time
import utils

CAL_DIR = Path("assets/calendarios")
DOCS_DIR = Path("assets/docs")
SALIDA = Path("calendarios.html")

# Pagina original de calendarios. Desde nov 2026 (ciberataque) escolar.itam.mx no responde.
URL_ESCOLAR = "https://escolar.itam.mx/servicios_escolares/servicios_calendarios.php"
# Nueva pagina de Direccion Escolar (Google Sites, enlazada desde servicios.itam.mx).
# Los calendarios vienen como imagenes base64 dentro de un "custom embed".
URL_GSITES = "https://sites.google.com/view/direccionescolaritam/servicios-escolares"


def agregaLinksDoc(conseguidos):
    sHTML = ""
    for text, ligas in conseguidos.items():
        sURL = requests.utils.requote_uri(str(ligas["local"]))
        sHTML += (
            f'<a href="{sURL}" class="linkCalendario" target="_blank">{text}</a><br>\n'
        )

    with open(CAL_DIR / "calendariosTemplate.html", "r") as f:
        template = f.read()

    return template.replace("<!--Lista de links-->", sHTML)


def agregarActualizado(html):
    return html.replace("//Actualizado", str(time.time() * 1000))


def destino_local(url_doc: str) -> Path:
    """
    Regresa el directorio en el que se debe cachear el archivo.
    - URLs con "/calendarios/" en su ruta -> assets/calendarios
    - Todo lo demás -> assets/docs
    """
    parsed = urlparse(url_doc)
    if "/calendarios/" in parsed.path.lower():
        return CAL_DIR
    return DOCS_DIR


def nombre_archivo(url: str) -> str:
    """
    Obtiene un nombre de archivo seguro a partir de la URL.
    """
    parsed = urlparse(url)
    name = Path(parsed.path).name
    return name or "documento.pdf"


def scrapEscolar():
    """
    Scrapea la pagina original de calendarios (escolar.itam.mx) y descarga los PDFs.
    Regresa {texto: {"local": Path, "urlITAM": str}}.
    """
    r = requests.get(URL_ESCOLAR, timeout=utils.TIMEOUT)
    r.raise_for_status()
    b = BeautifulSoup(r.text, "html.parser")

    conseguidos = {}
    for hit in b.find_all("a", {"class": "enlace"}):
        # Saltamos links raros
        if hit.string is None or hit.get("href") is None:
            print("Saltando", hit)
            continue

        # Descargamos el archivo
        urlDoc = urljoin(URL_ESCOLAR, hit["href"])
        base_dir = destino_local(urlDoc)
        base_dir.mkdir(parents=True, exist_ok=True)
        local_path = base_dir / nombre_archivo(urlDoc)

        utils.descargaArchivo(str(local_path), urlDoc)
        conseguidos[hit.string] = {"local": local_path, "urlITAM": urlDoc}

        print(f"Descargado {hit.string} de {urlDoc}")
    return conseguidos


def slug(texto: str) -> str:
    """'Calendario escolar 2026' -> 'calendario-escolar-2026'"""
    texto = unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", texto).strip("-") or "calendario"


def scrapGoogleSites():
    """
    Scrapea la pagina de Direccion Escolar en Google Sites. Cada calendario es un
    <article class="cal"> con un <h3> (titulo) y un <img src="data:image/...;base64,...">.
    Guarda las imagenes en CAL_DIR. Regresa {titulo: {"local": Path, "urlITAM": str}}.
    """
    html = utils.getHTML(URL_GSITES)
    pagina = BeautifulSoup(html, "html.parser")

    conseguidos = {}
    # El contenido real esta (escapado) en el atributo data-code de los embeds.
    for embed in pagina.find_all(attrs={"data-code": True}):
        e = BeautifulSoup(embed["data-code"], "html.parser")
        for cal in e.find_all("article", class_="cal"):
            h3 = cal.find("h3")
            img = cal.find("img", src=re.compile(r"^data:image/"))
            if h3 is None or img is None:
                continue
            titulo = h3.get_text(" ", strip=True)
            m = re.match(r"data:image/([\w+.-]+);base64,(.*)", img["src"], re.S)
            if not m:
                print("Saltando imagen sin base64:", titulo)
                continue
            ext = {"jpeg": "jpg", "svg+xml": "svg"}.get(m.group(1), m.group(1))
            datos = base64.b64decode(m.group(2))
            CAL_DIR.mkdir(parents=True, exist_ok=True)
            local_path = CAL_DIR / f"{slug(titulo)}.{ext}"
            # Solo escribimos si cambio, para no generar commits vacios
            if not local_path.exists() or local_path.read_bytes() != datos:
                local_path.write_bytes(datos)
            conseguidos[titulo] = {"local": local_path, "urlITAM": URL_GSITES}
            print(f"Guardado {titulo} en {local_path} ({len(datos)} bytes)")

        # Por si en el futuro ponen links a PDFs
        for a in e.find_all("a", href=True):
            texto = a.get_text(" ", strip=True)
            if not texto or not urlparse(a["href"]).path.lower().endswith(".pdf"):
                continue
            urlDoc = urljoin(URL_GSITES, a["href"])
            local_path = destino_local(urlDoc) / nombre_archivo(urlDoc)
            utils.descargaArchivo(str(local_path), urlDoc)
            conseguidos[texto] = {"local": local_path, "urlITAM": urlDoc}
            print(f"Descargado {texto} de {urlDoc}")
    return conseguidos


def linksPrevios():
    """
    Links ya cacheados en calendarios.html cuyos archivos siguen existiendo.
    Sirve para no perder calendarios (p.ej. de pagos) que la nueva pagina ya no publica.
    """
    if not SALIDA.exists():
        return {}
    b = BeautifulSoup(SALIDA.read_text(encoding="utf-8"), "html.parser")
    previos = {}
    for a in b.find_all("a", class_="linkCalendario"):
        local = Path(unquote(a.get("href", "")))
        if a.string and local.exists():
            previos[a.string.strip()] = {"local": local, "urlITAM": None}
    return previos


if __name__ == "__main__":
    try:
        conseguidos = scrapEscolar()
    except requests.RequestException as e:
        print(f"No se pudo scrapear {URL_ESCOLAR} ({e!r}). Usando {URL_GSITES}.")
        conseguidos = {}

    if not conseguidos:
        nuevos = scrapGoogleSites()
        if not nuevos:
            raise Exception(f"No se encontraron calendarios en {URL_GSITES}")
        # Nuevos primero, luego los que ya teniamos cacheados
        conseguidos = {**nuevos, **{k: v for k, v in linksPrevios().items() if k not in nuevos}}

    # Escribimos
    conLinks = agregaLinksDoc(conseguidos)
    conActualizado = agregarActualizado(conLinks)
    with open(SALIDA, "w+") as f:
        f.write(conActualizado)
