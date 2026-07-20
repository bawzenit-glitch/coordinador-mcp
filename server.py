#!/usr/bin/env python3
"""
Servidor MCP para la sección "Planificación y Desarrollo" del
Coordinador Eléctrico Nacional (coordinador.cl).

Expone herramientas equivalentes al conector del SEIA, pero para navegar,
buscar y leer los documentos publicados por el Coordinador en:
https://www.coordinador.cl/desarrollo/documentos/

Modelo del sitio
----------------
Cada página muestra "tarjetas". Una tarjeta es:
  - una CARPETA  -> título + enlace "Ver documentos" a otra página del árbol
  - un DOCUMENTO -> título + "Fecha de publicación: DD/MM/YYYY" + "Descargar PDF" (.pdf)

El árbol se recorre siguiendo los enlaces "Ver documentos". Las hojas
contienen los PDFs. El menú lateral usa el nombre de la sección como texto
del enlace, por lo que se distingue limpiamente del contenido (que usa
"Ver documentos" / "Descargar PDF").

Herramientas
------------
  listar_secciones()                      -> categorías de Planificación y Desarrollo
  explorar(url)                           -> subcarpetas y documentos de una página
  arbol(url, profundidad)                 -> árbol anidado hasta cierta profundidad
  buscar_documentos(consulta, ...)        -> busca documentos por título en todo el árbol
  leer_documento(url_pdf, paginas)        -> descarga un PDF y devuelve su texto
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

# Herramientas de solo lectura: permite ejecucion automatica y desatendida.
RO = ToolAnnotations(readOnlyHint=True, openWorldHint=True)

# --------------------------------------------------------------------------- #
# Configuración
# --------------------------------------------------------------------------- #

BASE = "https://www.coordinador.cl"
ROOT = f"{BASE}/desarrollo/documentos/desarrollo-de-la-transmision"
SECCION_RAIZ = f"{BASE}/desarrollo/documentos/"

USER_AGENT = (
    "Mozilla/5.0 (compatible; CoordinadorMCP/1.0; +https://www.coordinador.cl)"
)
REQUEST_TIMEOUT = 40.0
POLITE_DELAY = 0.25  # segundos entre requests durante un crawl

# Caché en disco para el índice de búsqueda (usa /tmp por defecto: funciona
# tanto en local como en contenedores efímeros como Railway).
CACHE_DIR = Path(
    os.environ.get("COORDINADOR_CACHE_DIR", Path(tempfile.gettempdir()) / "coordinador_mcp")
)
CACHE_DIR.mkdir(parents=True, exist_ok=True)
INDEX_TTL = int(os.environ.get("COORDINADOR_INDEX_TTL", 24 * 3600))  # 24 h
CRAWL_MAX_PAGES = int(os.environ.get("COORDINADOR_MAX_PAGES", 4000))

# Categorías de "Planificación y Desarrollo" (menú lateral). Se usan como punto
# de partida por defecto; listar_secciones() las refresca desde el sitio.
SECCIONES_DEFAULT = [
    ("Prospección del SEN", f"{BASE}/desarrollo/documentos/prospeccion-del-sen"),
    ("Acceso Abierto", f"{BASE}/desarrollo/documentos/acceso-abierto"),
    ("Interconexión de Proyectos", f"{BASE}/desarrollo/documentos/interconexion-de-proyectos"),
    ("Licitaciones", f"{BASE}/desarrollo/documentos/licitaciones"),
    ("Conexión de Proyectos", f"{BASE}/desarrollo/documentos/gestion-de-proyectos"),
    ("Ingeniería y Diseño", f"{BASE}/desarrollo/documentos/ingenieria-y-diseno"),
    ("Desarrollo de la Transmisión", f"{BASE}/desarrollo/documentos/desarrollo-de-la-transmision"),
    ("Investigación, Desarrollo e Innovación (I2D)", f"{BASE}/desarrollo/documentos/investigacion-desarrollo-e-innovacion"),
    ("Sistema de Información Pública", f"{BASE}/desarrollo/documentos/sistema-de-informacion-publica"),
    ("Integridad de Instalaciones del Sistema de Transmisión", f"{BASE}/desarrollo/documentos/integridad-de-instalaciones-del-sistema-de-transmision"),
    ("Grandes Proyectos", f"{BASE}/desarrollo/documentos/grandes-proyectos"),
    ("Estudios de Planificación", f"{BASE}/desarrollo/documentos/estudios-de-planificacion"),
]

mcp = FastMCP(
    "coordinador",
    host="0.0.0.0",
    port=int(os.environ.get("PORT", "8000")),
)

_client = httpx.Client(
    headers={"User-Agent": USER_AGENT},
    timeout=REQUEST_TIMEOUT,
    follow_redirects=True,
)

# --------------------------------------------------------------------------- #
# Utilidades de red y parsing
# --------------------------------------------------------------------------- #

FECHA_RE = re.compile(r"Fecha de publicaci[oó]n:\s*([0-3]?\d/[0-1]?\d/\d{4})", re.I)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _fetch_html(url: str) -> str:
    r = _client.get(url)
    r.raise_for_status()
    return r.text


def _is_documentos_page(href: str) -> bool:
    """True si el href apunta a una página del repositorio de documentos."""
    p = urlparse(href)
    return "/desarrollo/documentos/" in p.path


@dataclass
class Item:
    tipo: str            # "carpeta" | "documento"
    titulo: str
    url: str             # página hija (carpeta) o URL del PDF (documento)
    fecha: Optional[str] = None  # solo documentos


def _card_title(anchor) -> str:
    """
    Obtiene el título de la tarjeta que contiene el enlace. La tarjeta tiene
    forma:  <encabezado>Título</encabezado> [Fecha ...] <a>Ver documentos/Descargar PDF</a>
    Se sube por los ancestros buscando un encabezado; si no hay, se limpia el
    texto del contenedor quitando el boilerplate.
    """
    node = anchor
    for _ in range(5):
        node = node.parent
        if node is None:
            break
        h = node.find(["h1", "h2", "h3", "h4", "h5", "h6"])
        if h:
            t = _norm(h.get_text(" "))
            if t and "planificación y desarrollo" not in t.lower():
                return t
    # Fallback: texto del contenedor menos boilerplate
    node = anchor.parent
    txt = _norm(node.get_text(" ")) if node else ""
    txt = FECHA_RE.sub("", txt)
    for boiler in ("Ver documentos", "Descargar PDF", "Fecha de publicación:"):
        txt = txt.replace(boiler, " ")
    return _norm(txt) or "(sin título)"


def _parse_items(html: str, page_url: str) -> list[Item]:
    """Extrae carpetas y documentos del contenido de una página."""
    soup = BeautifulSoup(html, "html.parser")
    items: list[Item] = []
    seen: set[tuple[str, str]] = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = _norm(a.get_text(" ")).lower()
        abs_url = urljoin(page_url, href)

        # DOCUMENTO: enlace "Descargar PDF" o href que termina en .pdf
        if text == "descargar pdf" or urlparse(abs_url).path.lower().endswith(".pdf"):
            key = ("documento", abs_url)
            if key in seen:
                continue
            seen.add(key)
            titulo = _card_title(a)
            fecha = None
            container = a.parent
            for _ in range(5):
                if container is None:
                    break
                m = FECHA_RE.search(container.get_text(" "))
                if m:
                    fecha = m.group(1)
                    break
                container = container.parent
            items.append(Item("documento", titulo, abs_url, fecha))
            continue

        # CARPETA: enlace "Ver documentos" hacia otra página de documentos
        if text == "ver documentos" and _is_documentos_page(abs_url):
            key = ("carpeta", abs_url)
            if key in seen:
                continue
            seen.add(key)
            items.append(Item("carpeta", _card_title(a), abs_url))

    return items


# --------------------------------------------------------------------------- #
# Índice de búsqueda (crawl con caché)
# --------------------------------------------------------------------------- #

def _index_path(root: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "_", root.lower()).strip("_")
    return CACHE_DIR / f"index_{slug}.json"


def _crawl(root: str, max_pages: int = CRAWL_MAX_PAGES) -> list[dict]:
    """Recorre el árbol desde `root` y devuelve la lista de documentos."""
    docs: list[dict] = []
    visitados: set[str] = set()
    cola: list[tuple[str, list[str]]] = [(root, [])]
    n = 0
    while cola and n < max_pages:
        url, ruta = cola.pop(0)
        url = url.split("#")[0].rstrip("/")
        if url in visitados:
            continue
        visitados.add(url)
        n += 1
        try:
            html = _fetch_html(url)
        except Exception:
            continue
        for it in _parse_items(html, url):
            if it.tipo == "carpeta":
                cola.append((it.url, ruta + [it.titulo]))
            else:
                docs.append(
                    {
                        "titulo": it.titulo,
                        "url": it.url,
                        "fecha": it.fecha,
                        "seccion": " / ".join(ruta) if ruta else "",
                        "pagina": url,
                    }
                )
        time.sleep(POLITE_DELAY)
    return docs


def _get_index(root: str, refrescar: bool = False) -> list[dict]:
    path = _index_path(root)
    if not refrescar and path.exists():
        age = time.time() - path.stat().st_mtime
        if age < INDEX_TTL:
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                pass
    docs = _crawl(root)
    path.write_text(json.dumps(docs, ensure_ascii=False), encoding="utf-8")
    return docs


# --------------------------------------------------------------------------- #
# Herramientas MCP
# --------------------------------------------------------------------------- #

@mcp.tool(annotations=RO)
def listar_secciones() -> str:
    """
    Lista las categorías de "Planificación y Desarrollo" del Coordinador
    (Prospección del SEN, Acceso Abierto, Licitaciones, Desarrollo de la
    Transmisión, etc.), con el nombre y la URL de cada una. Es el punto de
    partida para explorar o buscar.
    """
    secciones = []
    try:
        html = _fetch_html(ROOT)
        soup = BeautifulSoup(html, "html.parser")
        vistos = set()
        for a in soup.find_all("a", href=True):
            href = urljoin(ROOT, a["href"])
            texto = _norm(a.get_text(" "))
            p = urlparse(href).path.rstrip("/")
            # Categorías: /desarrollo/documentos/<slug> (un solo nivel)
            if (
                p.startswith("/desarrollo/documentos/")
                and p.count("/") == 3
                and texto
                and texto.lower() not in ("ver documentos", "ver informes")
                and href not in vistos
            ):
                vistos.add(href)
                secciones.append({"nombre": texto, "url": href})
    except Exception:
        pass
    if not secciones:
        secciones = [{"nombre": n, "url": u} for n, u in SECCIONES_DEFAULT]
    return json.dumps({"secciones": secciones, "total": len(secciones)}, ensure_ascii=False, indent=2)


@mcp.tool(annotations=RO)
def explorar(url: str) -> str:
    """
    Explora UNA página del repositorio de documentos y devuelve sus tarjetas:
    subcarpetas (con su URL para seguir explorando) y documentos (con título,
    fecha de publicación y enlace directo al PDF).

    Args:
        url: URL de una página de coordinador.cl bajo /desarrollo/documentos/.
             Puede ser una categoría (de listar_secciones) o una subcarpeta
             devuelta por una llamada anterior.
    """
    url = url.strip()
    if not url.startswith("http"):
        url = urljoin(BASE, url)
    try:
        html = _fetch_html(url)
    except Exception as e:
        return json.dumps({"error": f"No se pudo cargar la página: {e}", "url": url}, ensure_ascii=False)

    items = _parse_items(html, url)
    carpetas = [asdict(i) for i in items if i.tipo == "carpeta"]
    documentos = [asdict(i) for i in items if i.tipo == "documento"]
    for c in carpetas:
        c.pop("fecha", None)
    return json.dumps(
        {
            "url": url,
            "subcarpetas": carpetas,
            "documentos": documentos,
            "n_subcarpetas": len(carpetas),
            "n_documentos": len(documentos),
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool(annotations=RO)
def arbol(url: str, profundidad: int = 2) -> str:
    """
    Devuelve el árbol anidado de carpetas y documentos a partir de una página,
    hasta la profundidad indicada. Útil para ver la estructura de una sección
    completa sin leer los PDFs.

    Args:
        url: URL de la página raíz a expandir.
        profundidad: niveles de anidamiento a expandir (1-4). Por defecto 2.
    """
    url = url.strip()
    if not url.startswith("http"):
        url = urljoin(BASE, url)
    profundidad = max(1, min(int(profundidad), 4))
    visitados: set[str] = set()

    def expandir(u: str, prof: int) -> dict:
        u = u.split("#")[0].rstrip("/")
        nodo = {"url": u, "documentos": [], "subcarpetas": []}
        if u in visitados:
            return nodo
        visitados.add(u)
        try:
            items = _parse_items(_fetch_html(u), u)
        except Exception:
            return nodo
        for it in items:
            if it.tipo == "documento":
                nodo["documentos"].append({"titulo": it.titulo, "url": it.url, "fecha": it.fecha})
            elif prof > 1:
                sub = expandir(it.url, prof - 1)
                sub["titulo"] = it.titulo
                nodo["subcarpetas"].append(sub)
            else:
                nodo["subcarpetas"].append({"titulo": it.titulo, "url": it.url})
        time.sleep(POLITE_DELAY)
        return nodo

    return json.dumps(expandir(url, profundidad), ensure_ascii=False, indent=2)


@mcp.tool(annotations=RO)
def buscar_documentos(
    consulta: str,
    seccion: Optional[str] = None,
    anio: Optional[int] = None,
    limite: int = 30,
    refrescar_indice: bool = False,
) -> str:
    """
    Busca documentos por título en todo el árbol de una sección. La primera
    llamada construye un índice recorriendo el sitio (puede tardar); las
    siguientes usan la caché (válida ~24 h).

    Args:
        consulta: términos a buscar en el título o la ruta del documento
                  (p. ej. "informe final", "anexo", "diagnóstico").
        seccion: URL de la sección donde buscar. Por defecto "Desarrollo de la
                 Transmisión". Usa una URL de listar_secciones para acotar.
        anio: filtra por año de publicación (según la fecha del documento).
        limite: máximo de resultados (por defecto 30).
        refrescar_indice: fuerza reconstruir el índice ignorando la caché.
    """
    root = (seccion or ROOT).strip()
    if not root.startswith("http"):
        root = urljoin(BASE, root)

    try:
        docs = _get_index(root, refrescar=refrescar_indice)
    except Exception as e:
        return json.dumps({"error": f"No se pudo construir el índice: {e}"}, ensure_ascii=False)

    terminos = [t for t in re.split(r"\s+", consulta.lower().strip()) if t]

    def coincide(d: dict) -> bool:
        blob = f"{d.get('titulo','')} {d.get('seccion','')}".lower()
        if not all(t in blob for t in terminos):
            return False
        if anio is not None:
            f = d.get("fecha") or ""
            if not f.endswith(str(anio)):
                return False
        return True

    resultados = [d for d in docs if coincide(d)]

    def clave(d):
        f = d.get("fecha") or ""
        m = re.match(r"(\d{2})/(\d{2})/(\d{4})", f)
        return (m.group(3), m.group(2), m.group(1)) if m else ("0000", "00", "00")

    resultados.sort(key=clave, reverse=True)
    return json.dumps(
        {
            "consulta": consulta,
            "seccion": root,
            "total_indexado": len(docs),
            "coincidencias": len(resultados),
            "resultados": resultados[: max(1, int(limite))],
        },
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool(annotations=RO)
def leer_documento(url_pdf: str, paginas: Optional[str] = None, max_chars: int = 60000) -> str:
    """
    Descarga un PDF publicado por el Coordinador y devuelve su texto extraído.

    Args:
        url_pdf: URL directa del PDF (campo "url" de un documento).
        paginas: rango opcional, p. ej. "1-5" o "3". Si se omite, todo el PDF.
        max_chars: tope de caracteres devueltos (evita respuestas enormes).
    """
    from pypdf import PdfReader
    import io

    url_pdf = url_pdf.strip()
    if not url_pdf.lower().endswith(".pdf"):
        return json.dumps({"error": "La URL no parece un PDF (.pdf)."}, ensure_ascii=False)
    try:
        r = _client.get(url_pdf)
        r.raise_for_status()
    except Exception as e:
        return json.dumps({"error": f"No se pudo descargar el PDF: {e}"}, ensure_ascii=False)

    try:
        reader = PdfReader(io.BytesIO(r.content))
    except Exception as e:
        return json.dumps({"error": f"No se pudo abrir el PDF: {e}"}, ensure_ascii=False)

    n = len(reader.pages)
    indices = range(n)
    if paginas:
        m = re.match(r"\s*(\d+)\s*(?:-\s*(\d+))?\s*$", paginas)
        if m:
            a = int(m.group(1))
            b = int(m.group(2)) if m.group(2) else a
            indices = range(max(0, a - 1), min(n, b))

    partes = []
    total = 0
    for i in indices:
        try:
            t = reader.pages[i].extract_text() or ""
        except Exception:
            t = ""
        partes.append(f"\n--- Página {i + 1} ---\n{t}")
        total += len(t)
        if total >= max_chars:
            partes.append("\n[...texto truncado...]")
            break

    return json.dumps(
        {"url": url_pdf, "n_paginas": n, "texto": "".join(partes)[:max_chars]},
        ensure_ascii=False,
    )


if __name__ == "__main__":
    # Transporte:
    #   - "streamable-http" (por defecto): conector remoto por HTTP -> se
    #     despliega en Railway y se agrega en Claude como conector. El endpoint
    #     MCP queda en  https://<tu-dominio>/mcp
    #   - "stdio": para uso local con claude_desktop_config.json
    transport = os.environ.get("MCP_TRANSPORT", "streamable-http")
    if transport == "stdio":
        mcp.run()
    else:
        mcp.run(transport="streamable-http")
