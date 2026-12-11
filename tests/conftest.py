"""Archivos de prueba que imitan un relacionado de transferencia, con datos inventados.

No hay relacionados reales en el repositorio: tienen nombres de personas.
- Los PDF siguen lo descrito en el anteproyecto (cabecera con juzgado de origen y
  fecha de entrega; una fila por expediente con IUE o ficha, actores, caratula, numero
  de archivo, fojas y observaciones). Falta contrastarlos con un PDF real.
- Las planillas ODS copian la estructura de los formularios reales del Poder Judicial.
"""

import io
import zipfile
from dataclasses import dataclass
from xml.sax.saxutils import escape

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas

from app.config import Settings, get_settings
from app.main import app

TOKEN = "token-de-prueba"


@dataclass
class FilaPrueba:
    iue: str = ""
    ficha: str = ""
    actores: str = "Pérez, Juan c/ García, Ana"
    caratula: str = "Cobro de pesos"
    nro_archivo: str = ""
    fojas: str = "120"
    observaciones: str = ""
    # Segundo renglon de las observaciones (texto que no entro en la celda)
    observaciones_2: str = ""


FILAS_BASE = [
    FilaPrueba(iue="2-12345/2024", nro_archivo="1/2024"),
    FilaPrueba(iue="2-6789/2023", ficha="F-100", nro_archivo="2/2024", observaciones="Dos tomos"),
    FilaPrueba(ficha="455/98", nro_archivo="3/2024", observaciones="Sin IUE"),
    FilaPrueba(
        iue="2-55/2022",
        nro_archivo="12/2024 A",
        observaciones="Faltan fojas 10 a 12,",
        observaciones_2="se deja constancia",
    ),
]

# Posicion horizontal de cada columna (puntos, A4 apaisada)
COLUMNAS = [
    ("Nº", 30),
    ("IUE", 60),
    ("Ficha", 150),
    ("Actores", 215),
    ("Carátula", 400),
    ("Nº Archivo", 530),
    ("Fs.", 610),
    ("Observaciones", 650),
]


def generar_relacionado(
    filas: list[FilaPrueba] = FILAS_BASE,
    *,
    filas_por_pagina: int = 25,
    repetir_encabezado: bool = True,
    juzgado: str | None = "Trib.Apel. Civil 1 T",
    con_tabla: bool = True,
) -> bytes:
    buffer = io.BytesIO()
    ancho, alto = landscape(A4)
    pdf = canvas.Canvas(buffer, pagesize=(ancho, alto))
    paginas = max(1, -(-len(filas) // filas_por_pagina))

    def encabezado_tabla(y: float) -> None:
        pdf.setFont("Helvetica-Bold", 9)
        for titulo, x in COLUMNAS:
            pdf.drawString(x, y, titulo)

    for pagina in range(paginas):
        y = alto - 40
        if pagina == 0:
            pdf.setFont("Helvetica-Bold", 12)
            pdf.drawString(30, y, "PODER JUDICIAL - RELACIONADO DE TRANSFERENCIA DE EXPEDIENTES")
            y -= 24
            pdf.setFont("Helvetica", 10)
            if juzgado:
                pdf.drawString(30, y, f"Juzgado de origen: {juzgado}")
            pdf.drawString(480, y, "Fecha de entrega: 30/11/2026")
            y -= 16
            pdf.drawString(30, y, f"Cantidad de expedientes: {len(filas)}")
            pdf.drawString(480, y, "Cantidad de cajas: 2")
            y -= 26
        if con_tabla and (pagina == 0 or repetir_encabezado):
            encabezado_tabla(y)
            y -= 16

        pdf.setFont("Helvetica", 9)
        if con_tabla:
            desde = pagina * filas_por_pagina
            for numero, fila in enumerate(filas[desde : desde + filas_por_pagina], desde + 1):
                valores = {
                    "Nº": str(numero),
                    "IUE": fila.iue,
                    "Ficha": fila.ficha,
                    "Actores": fila.actores,
                    "Carátula": fila.caratula,
                    "Nº Archivo": fila.nro_archivo,
                    "Fs.": fila.fojas,
                    "Observaciones": fila.observaciones,
                }
                for titulo, x in COLUMNAS:
                    if valores[titulo]:
                        pdf.drawString(x, y, valores[titulo])
                y -= 13
                if fila.observaciones_2:
                    pdf.drawString(650, y, fila.observaciones_2)
                    y -= 13
        else:
            pdf.drawString(30, y, "Por la presente se remiten los expedientes del año 2024.")

        if pagina == paginas - 1:
            y -= 20
            pdf.setFont("Helvetica", 10)
            pdf.drawString(30, y, "Recibido por: Ana Pérez")
            pdf.drawString(480, y, "Firma: ____________________")
        pdf.setFont("Helvetica", 8)
        pdf.drawString(ancho - 100, 20, f"Página {pagina + 1} de {paginas}")
        pdf.showPage()

    pdf.save()
    return buffer.getvalue()


def escanear(contenido: bytes, dpi: int = 200) -> bytes:
    """El mismo PDF como imagenes, sin capa de texto (como un relacionado escaneado)."""
    documento = pdfium.PdfDocument(contenido)
    imagenes = [pagina.render(scale=dpi / 72).to_pil().convert("RGB") for pagina in documento]
    documento.close()
    buffer = io.BytesIO()
    imagenes[0].save(
        buffer, "PDF", save_all=True, append_images=imagenes[1:], resolution=dpi
    )
    return buffer.getvalue()


MIME_ODS = "application/vnd.oasis.opendocument.spreadsheet"

ENCABEZADO_ODS = [
    "MATERIA", "TURNO / SEC. JUD.", "Nº ARCHIVO", "Nº IUE / Nº FICHA", "CARATULA",
    "Apellido ACTOR", "Fjs", "Caja Nº", "Observaciones",
]


def fila_xml(celdas: list[str]) -> str:
    return "<table:table-row>" + "".join(
        f"<table:table-cell><text:p>{escape(celda)}</text:p></table:table-cell>"
        if celda
        else "<table:table-cell/>"
        for celda in celdas
    ) + "</table:table-row>"


def generar_ods(
    *hojas: list[list[str]] | str,
    mimetype: str = MIME_ODS,
    prologo: str = "",
    compresion: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    """Planilla ODS con una hoja por argumento: sus filas, o directamente su XML."""
    contenido = "".join(
        '<table:table table:name="Hoja">'
        + (hoja if isinstance(hoja, str) else "".join(fila_xml(fila) for fila in hoja))
        + "</table:table>"
        for hoja in hojas
    )
    xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>{prologo}<office:document-content'
        ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
        ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        f"<office:body><office:spreadsheet>{contenido}</office:spreadsheet></office:body>"
        "</office:document-content>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compresion) as archivo:
        archivo.writestr("mimetype", mimetype, zipfile.ZIP_STORED)
        archivo.writestr("content.xml", xml)
    return buffer.getvalue()


def settings_de_prueba(**cambios) -> Settings:
    valores = {
        "token": TOKEN,
        "max_bytes": 15 * 1024 * 1024,
        "max_paginas": 100,
        "ocr_idioma": "spa",
        "ocr_dpi": 300,
    }
    valores.update(cambios)
    return Settings(**valores)


@pytest.fixture
def configurar():
    """Cambia la configuracion de la app durante un test."""

    def aplicar(**cambios) -> None:
        app.dependency_overrides[get_settings] = lambda: settings_de_prueba(**cambios)

    aplicar()
    yield aplicar
    app.dependency_overrides.clear()


@pytest.fixture
def client(configurar) -> TestClient:
    return TestClient(app)


def enviar(client: TestClient, contenido: bytes | None, *, token: str | None = TOKEN):
    headers = {"X-Internal-Token": token} if token is not None else {}
    files = {"archivo": ("relacionado.pdf", contenido, "application/pdf")} if contenido is not None else None
    return client.post("/extracciones/transferencia", files=files, headers=headers)
