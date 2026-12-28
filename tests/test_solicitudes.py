"""Solicitudes de archivo y desarchivo. Los archivos imitan la estructura de los reales,
con datos inventados: los reales no se agregan al repositorio."""

import io
import zipfile
from xml.sax.saxutils import escape

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from app.application.parsers.formulario import parsear_formulario
from app.domain.planilla import FilaPlanilla
from app.infrastructure.lector_odt import MIME_ODT
from app.infrastructure.ocr import ocr_disponible
from tests.conftest import TOKEN, fila_xml, generar_relacionado

requiere_ocr = pytest.mark.skipif(not ocr_disponible(), reason="Tesseract no está instalado")


def enviar(client, *contenidos: bytes, token: str | None = TOKEN):
    return client.post(
        "/extracciones/solicitud",
        files=[("archivos", ("archivo", c, "application/octet-stream")) for c in contenidos] or None,
        headers={"X-Internal-Token": token} if token else {},
    )


def valores(expediente: dict) -> tuple:
    return tuple(
        expediente[campo]["valor"]
        for campo in ("iue", "ficha", "nro_archivo", "juzgado", "observaciones")
    )


# ---------------------------------------------------------------------------
# ODT
# ---------------------------------------------------------------------------


def generar_odt(*bloques: str | list[list[str]], mimetype: bytes = MIME_ODT, prologo: str = "") -> bytes:
    """Un parrafo por texto (\\n: salto de linea) y una tabla por lista de filas."""
    cuerpo = "".join(
        "<text:p>" + escape(b).replace("\n", "<text:line-break/>") + "</text:p>"
        if isinstance(b, str)
        else "<table:table>" + "".join(fila_xml(fila) for fila in b) + "</table:table>"
        for b in bloques
    )
    xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>{prologo}<office:document-content'
        ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
        ' xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
        ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        f"<office:body><office:text>{cuerpo}</office:text></office:body></office:document-content>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archivo:
        archivo.writestr("mimetype", mimetype)
        archivo.writestr("content.xml", xml)
    return buffer.getvalue()


def test_oficio_con_numero_de_archivo_y_anio_en_dos_columnas(client):
    respuesta = enviar(
        client,
        generar_odt(
            "OFJ-0052-000999/2025\nJdo.Ldo. Familia 6 T\nMontevideo, 9 de abril de 2025",
            "Departamento de Archivo Central.",
            "Solicitudes de Desarchivo",
            [
                ["Nº archivo", "Año", "I.U.E.", "Carátula", "Fojas", "Observaciones"],
                ["199", "2005", "2-1234/2005", "PEREZ - SUC", "", "FLIA 6"],
                ["277", "2007", "2-5678/2006", "GOMEZ C/ DIAZ", "", ""],
                ["", "", "", "", "", ""],
            ],
            "09/04/25 14:30 creado por ana (Ana PEREZ).",
        ),
    )
    assert respuesta.status_code == 200
    datos = respuesta.json()
    assert (datos["metodo"], datos["documento"]) == ("odt", "desarchivo")
    assert datos["juzgado"] == {"valor": "Jdo.Ldo. Familia 6 T", "confianza": 1.0}
    assert datos["fecha"]["valor"] == "2025-04-09"
    assert datos["observaciones"]["valor"] == "Oficio OFJ-0052-000999/2025"
    assert [valores(e) for e in datos["expedientes"]] == [
        ("2-1234/2005", None, "199/2005", None, "FLIA 6"),
        ("2-5678/2006", None, "277/2007", None, None),
    ]


def test_formulario_con_iue_en_la_columna_ficha_y_etiquetas_vacias(client):
    datos = enviar(
        client,
        generar_odt(
            "OFJ-0260-000999/2025\nJdo.Ldo. Florida 2 T",
            "Formulario de Desarchivo de Expedientes",
            "URGENTE",
            [
                ["Juzgado Solicitante:", "", "", "", ""],
                ["Nº de Ficha", "Carátula", "Nº archivo", "Secuencial", "Observaciones"],
                ["260-214/2007", "PEREZ C/ DIAZ", "720/2007", "", ""],
                ["S-23/1992", "GOMEZ", "81/1995", "", ""],
            ],
        ),
    ).json()
    assert datos["juzgado"]["valor"] == "Jdo.Ldo. Florida 2 T"
    assert datos["observaciones"]["valor"] == "Oficio OFJ-0260-000999/2025 - URGENTE"
    assert [valores(e)[:3] for e in datos["expedientes"]] == [
        ("260-214/2007", None, "720/2007"),
        (None, "S-23/1992", "81/1995"),
    ]


@pytest.mark.parametrize(
    "contenido",
    [
        b"hola",
        generar_odt("Sin tabla"),
        generar_odt("x", mimetype=b"application/otro"),
        generar_odt("x", prologo='<!DOCTYPE a [<!ENTITY b "c">]>'),
        generar_odt("x")[:60],
        b"\xff\xd8\xff no es una foto",
        generar_relacionado(con_tabla=False)[:200],
    ],
)
def test_archivo_no_procesable(client, contenido):
    respuesta = enviar(client, contenido)
    assert respuesta.status_code == 422
    assert isinstance(respuesta.json()["detail"], str)


# ---------------------------------------------------------------------------
# Reporte Pedido a Sala
# ---------------------------------------------------------------------------


def generar_pedido_sala(paginas: list[list[dict]], total: int) -> bytes:
    """Mismas posiciones que el reporte real, donde las columnas casi se tocan."""
    buffer = io.BytesIO()
    ancho, alto = landscape(A4)
    pdf = canvas.Canvas(buffer, pagesize=(ancho, alto))
    for numero, filas in enumerate(paginas, start=1):
        pdf.setFont("Helvetica", 9)
        pdf.drawString(381, alto - 35, "Reporte Pedido a Sala")
        pdf.drawString(34, alto - 80, "Filtros IUE: 0 - 0 / 0 Nro. Archivo: 0 / 0 Ficha: Nro Pedido: 0")
        y = alto - 165
        for x, titulo in ((65, "Nro"), (366, "Sede Archivo"), (530, "Sec."), (562, "Autos"), (711.2, "Observaciones"), (252, "Ficha")):
            pdf.drawString(x, y, titulo)
        pdf.drawRightString(160, y, "IUE")
        pdf.drawRightString(249, y, "Nro. Archivo")
        for fila in filas:
            y -= 15
            pdf.drawString(58, y, fila.get("nro", ""))
            pdf.drawRightString(161, y, fila.get("iue", ""))
            pdf.drawRightString(248, y, fila.get("archivo", ""))
            pdf.drawString(252, y, fila.get("ficha", ""))
            pdf.drawString(366, y, fila.get("sede", ""))
            pdf.drawRightString(557, y, fila.get("sec", ""))
            pdf.drawString(562, y, fila.get("autos", ""))
            pdf.drawString(711.2, y, fila.get("obs", ""))
        if numero == len(paginas):
            pdf.drawString(646, y - 25, f"Total de Pedidos a Sala: {total}")
        pdf.drawString(777, 10, f"Pagina: {numero}")
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


# Llega justo hasta la columna Observaciones, sin tocarla
AUTOS_LARGO = "PEREZ"
while stringWidth(AUTOS_LARGO + "X", "Helvetica", 9) < 147:
    AUTOS_LARGO += "X"

PAGINAS_SALA = [
    [
        {"nro": "24892", "iue": "2-2642/2017", "archivo": "125/2018", "sede": "Jdo.Paz Dptal. Cap. 24 T", "sec": "0"},
        {"nro": "24862", "archivo": "1466/1995", "ficha": "S/516/1994", "sede": "Jdo.Ldo. Familia 24 T", "sec": "111663", "autos": "GOMEZ, Ana"},
        {"autos": "Sucesión 12/1990"},
        {"nro": "24861", "iue": "317-223/1997", "archivo": "98/1999", "sede": "Jdo.Ldo. Fray Bentos 2 T", "sec": "0", "autos": AUTOS_LARGO, "obs": "El número de"},
    ],
    [
        {"autos": "EJECUTIVO", "obs": "archivo es 98/1999"},
        {"nro": "24860", "iue": "2-1/2020", "archivo": "1/2021", "sede": "Jdo.Ldo. Civil 1 T", "sec": "0", "autos": "PEREZ, Juan Carlos c/ RODRIGUEZ, Maria Ana"},
    ],
]


def test_pedido_a_sala(client):
    datos = enviar(client, generar_pedido_sala(PAGINAS_SALA, total=4)).json()
    assert (datos["metodo"], datos["documento"]) == ("texto", "pedido_sala")
    assert datos["advertencias"] == []
    assert [valores(e) for e in datos["expedientes"]] == [
        ("2-2642/2017", None, "125/2018", "Jdo.Paz Dptal. Cap. 24 T", None),
        (None, "S/516/1994", "1466/1995", "Jdo.Ldo. Familia 24 T", None),
        ("317-223/1997", None, "98/1999", "Jdo.Ldo. Fray Bentos 2 T", "El número de archivo es 98/1999"),
        ("2-1/2020", None, "1/2021", "Jdo.Ldo. Civil 1 T", None),
    ]


def test_pedido_a_sala_avisa_si_el_total_no_coincide(client):
    datos = enviar(client, generar_pedido_sala(PAGINAS_SALA, total=5)).json()
    assert len(datos["advertencias"]) == 1
    assert "5 pedidos y se leyeron 4" in datos["advertencias"][0]


def test_pdf_digital_que_no_es_de_sala(client):
    datos = enviar(client, generar_relacionado()).json()
    assert (datos["metodo"], datos["documento"]) == ("texto", "transferencia")
    assert len(datos["expedientes"]) == 4


# ---------------------------------------------------------------------------
# Formulario leido con OCR (sin Tesseract: filas ya leidas)
# ---------------------------------------------------------------------------


def hoja(*filas: list[str], confianza: float = 0.9) -> list[FilaPlanilla]:
    return [FilaPlanilla(n, f, [confianza] * len(f)) for n, f in enumerate(filas, start=1)]


def test_encabezados_ilegibles_se_reconocen_por_sus_datos():
    resultado = parsear_formulario(
        [
            hoja(
                ["Formulario de Transferencia de Archivalias"],
                ["JUZGADO Remitente:", "OFICINA CENTRAL"],
                ["MATERIA", "===", "N* WE/N? XX", "Observaciones"],
                ["PAZ", "o 699/2004", "2-16119/2004", ""],
                ["PAZ", "81/2008", "2-32038/2007", "DOS PIEZAS"],
                ["PAZ", "83/2018", "76/1989", ""],
            )
        ],
        "ocr",
    )
    assert resultado.documento == "transferencia"
    assert resultado.juzgado.valor == "OFICINA CENTRAL"
    assert [(e.iue.valor, e.ficha.valor, e.nro_archivo.valor) for e in resultado.expedientes] == [
        ("2-16119/2004", None, "699/2004"),
        ("2-32038/2007", None, "81/2008"),
        (None, "76/1989", "83/2018"),
    ]
    # Que tenga el formato correcto no asegura que los digitos sean los del papel
    assert resultado.expedientes[0].iue.confianza == 0.9


def test_avisa_de_hojas_sin_listado_y_de_juzgados_distintos():
    tabla = (["Nº ARCHIVO", "IUE", "Fjs"], ["1/2004", "2-1/2004", "3"])
    resultado = parsear_formulario(
        [
            hoja(["Juzgado Remitente:", "DOLORES"], *tabla),
            hoja(["Juzgado Remitente:", "FLORIDA"], ["1/2004", "2-9/2004", "3"]),
        ],
        "ocr",
    )
    assert len(resultado.expedientes) == 1
    assert resultado.juzgado.valor == "DOLORES"
    assert resultado.advertencias[0].startswith("hoja 2: no se encontró")
    assert "juzgados distintos" in resultado.advertencias[1]


# ---------------------------------------------------------------------------
# Fotos
# ---------------------------------------------------------------------------

COLUMNAS_FOTO = [("MATERIA", 170), ("Nº ARCHIVO", 220), ("Nº IUE / Nº\nFICHA", 270), ("CARATULA", 500), ("Fjs", 90), ("Observaciones", 270)]
FILAS_FOTO = [
    ["CIVIL", "110/2003", "382-118/2002", "PEREZ C/ GOMEZ.\nJUICIO EJECUTIVO", "52", ""],
    ["CIVIL", "724/2003", "382-299/2002", "DIAZ C/ LOPEZ", "346", "DOS PIEZAS"],
    ["PAZ", "83/2018", "2-110666/2011", "SOSA C/ SILVA", "31", ""],
]


def generar_foto(giro: int = 0) -> bytes:
    """Formulario de papel sobre una mesa: en perspectiva, con sombra y girado."""
    hoja_papel = Image.new("L", (1700, 1100), 235)
    dibujo = ImageDraw.Draw(hoja_papel)
    letra = ImageFont.load_default(26)
    dibujo.text((500, 60), "FORMULARIO DE REINTEGROS DEL INTERIOR", 20, ImageFont.load_default(32))
    for y, etiqueta, valor in ((150, "Departamento:", "SORIANO"), (190, "JUZGADO Remitente:", "JUZGADO LETRADO DE DOLORES")):
        dibujo.rectangle((90, y, 500, y + 40), outline=30, width=2)
        dibujo.rectangle((500, y, 1400, y + 40), outline=30, width=2)
        dibujo.text((98, y + 5), etiqueta, 20, letra)
        dibujo.text((600, y + 5), valor, 20, letra)
    y = 280
    for fila in [[titulo for titulo, _ in COLUMNAS_FOTO], *FILAS_FOTO]:
        x = 90
        for texto, (_, ancho) in zip(fila, COLUMNAS_FOTO):
            dibujo.rectangle((x, y, x + ancho, y + 80), outline=30, width=3)
            dibujo.multiline_text((x + 12, y + 10), texto, 20, letra)
            x += ancho
        y += 80
    mesa = cv2.warpPerspective(
        np.asarray(hoja_papel),
        cv2.getPerspectiveTransform(
            np.float32([[0, 0], [1700, 0], [1700, 1100], [0, 1100]]),
            np.float32([[90, 130], [1790, 60], [1830, 1210], [60, 1180]]),
        ),
        (1900, 1300),
        borderValue=150,
    )
    sombra = np.linspace(1.0, 0.6, mesa.shape[1])
    foto = np.rot90((mesa * sombra).astype(np.uint8), giro)
    buffer = io.BytesIO()
    Image.fromarray(foto.copy()).convert("RGB").save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


@requiere_ocr
@pytest.mark.parametrize("giro", [0, 1, 2, 3])
def test_foto_girada_e_inclinada(client, giro):
    datos = enviar(client, generar_foto(giro)).json()
    assert (datos["metodo"], datos["documento"]) == ("ocr", "reintegro")
    assert datos["juzgado"]["valor"] == "JUZGADO LETRADO DE DOLORES"
    assert datos["departamento"]["valor"] == "SORIANO"
    assert [valores(e) for e in datos["expedientes"]] == [
        ("382-118/2002", None, "110/2003", None, None),
        ("382-299/2002", None, "724/2003", None, "DOS PIEZAS"),
        ("2-110666/2011", None, "83/2018", None, None),
    ]


def fotografiar(papel: Image.Image, curvar=None) -> bytes:
    """El papel sobre una mesa. curvar(x, y): cuanto baja cada punto, en pixeles."""
    mesa = cv2.copyMakeBorder(np.asarray(papel), 90, 90, 90, 90, cv2.BORDER_CONSTANT, value=150)
    if curvar is not None:
        ys, xs = np.mgrid[0 : mesa.shape[0], 0 : mesa.shape[1]].astype(np.float32)
        mesa = cv2.remap(mesa, xs, (ys - curvar(xs, ys)).astype(np.float32), cv2.INTER_LINEAR, borderValue=150)
    buffer = io.BytesIO()
    Image.fromarray(mesa).convert("RGB").save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


@requiere_ocr
def test_foto_de_listado_sin_bordes_con_sede_por_expediente(client):
    papel = Image.new("L", (1240, 1000), 235)
    dibujo = ImageDraw.Draw(papel)
    letra = ImageFont.load_default(21)
    dibujo.text((540, 50), "Paquete Archivo", 20, letra)
    dibujo.text((980, 110), "22/12/2026", 20, letra)
    dibujo.text((100, 160), "Remitente:   Tribunales", 20, letra)
    dibujo.text((640, 160), "Destinatario:   Maroñas", 20, letra)
    for y, fila in (
        (220, ("IUE", "Nº Arch", "Sede", "Autos")),
        (270, ("2-30125/2023", "118/2023", "Jdo.Ldo. Civil 16 T", "PEREZ, Ana c/ GOMEZ, Luis")),
        (305, ("", "", "", "EJECUCION DE HIPOTECA")),
        (345, ("", "307/1992", "Jdo.Ldo. Familia 16 T", "DIAZ, Juan. Sucesion.")),
        (385, ("317-415/2012", "1106/2015", "Jdo.Ldo. Fray Bentos 2 T", "SOSA, Eva. Sucesion.")),
    ):
        for x, texto in zip((100, 270, 390, 700), fila):
            dibujo.text((x, y), texto, 20, letra)

    datos = enviar(client, fotografiar(papel)).json()
    assert (datos["documento"], datos["fecha"]["valor"]) == ("reintegro", "2026-12-22")
    assert [valores(e) for e in datos["expedientes"]] == [
        ("2-30125/2023", None, "118/2023", "Jdo.Ldo. Civil 16 T", None),
        (None, None, "307/1992", "Jdo.Ldo. Familia 16 T", None),
        ("317-415/2012", None, "1106/2015", "Jdo.Ldo. Fray Bentos 2 T", None),
    ]


@requiere_ocr
def test_foto_de_oficio_curvado_con_lineas_punteadas(client):
    papel = Image.new("L", (1240, 1500), 235)
    dibujo = ImageDraw.Draw(papel)
    letra = ImageFont.load_default(25)
    dibujo.text((100, 80), "Jdo.Ldo. Civil 13 T", 20, letra)
    dibujo.text((100, 130), "Montevideo, 16 de diciembre de 2026", 20, letra)
    dibujo.text((430, 200), "Solicitudes de Desarchivo", 20, ImageFont.load_default(32))
    columnas = (100, 240, 330, 540, 900, 1000)
    y = 270
    for fila in (
        ("Nº archivo", "Año", "I.U.E.", "Carátula", "Fojas", "Observaciones"),
        ("163", "2018", "2-41873/2016", "PEREZ C/ GOMEZ", "", ""),
        ("47", "2019", "2-6184/2017", "DIAZ C/ SOSA", "", ""),
        ("36", "2017", "2-15092/2016", "LOPEZ C/ SILVA", "", ""),
    ):
        for x, texto in zip(columnas, fila):
            dibujo.text((x + 8, y + 25), texto, 20, letra)
        for x in range(100, 1200, 12):
            dibujo.point((x, y), 120)
        y += 90
    dibujo.text((100, y + 40), "Control de entrega de expedientes", 20, letra)
    dibujo.text((100, y + 160), "16/12/26 10:15 creado por ana (Ana PEREZ).", 20, letra)

    # La parte de arriba a la izquierda esta levantada
    def curvar(x, y):
        return 70 * np.exp(-(((x - 1420) / 900) ** 2)) * np.clip(1.4 - y / 1000, 0, 1)

    datos = enviar(client, fotografiar(papel, curvar)).json()
    assert (datos["documento"], datos["fecha"]["valor"]) == ("desarchivo", "2026-12-16")
    assert datos["juzgado"]["valor"] == "Jdo.Ldo. Civil 13 T"
    assert [valores(e)[:3] for e in datos["expedientes"]] == [
        ("2-41873/2016", None, "163/2018"),
        ("2-6184/2017", None, "47/2019"),
        ("2-15092/2016", None, "36/2017"),
    ]


@requiere_ocr
def test_varias_fotos_y_pdf_escaneado(client):
    assert len(enviar(client, generar_foto(), generar_foto(1)).json()["expedientes"]) == 6

    buffer = io.BytesIO()
    Image.open(io.BytesIO(generar_foto())).save(buffer, "PDF", resolution=150)
    datos = enviar(client, buffer.getvalue()).json()
    assert datos["metodo"] == "ocr"
    assert len(datos["expedientes"]) == 3


def test_sin_tesseract_responde_503(client, monkeypatch):
    monkeypatch.setattr("app.infrastructure.lector_imagen.ocr_disponible", lambda: False)
    assert enviar(client, generar_foto()).status_code == 503


# ---------------------------------------------------------------------------
# Pedido
# ---------------------------------------------------------------------------


def test_validaciones_del_pedido(client, configurar):
    odt = generar_odt("x")
    assert enviar(client).status_code == 400
    assert enviar(client, odt, token=None).status_code == 401
    assert "varios archivos" in enviar(client, odt, generar_foto()).json()["detail"]
    configurar(max_fotos=1)
    assert enviar(client, odt, odt).status_code == 422
    configurar(max_bytes=10)
    assert enviar(client, odt).status_code == 413
