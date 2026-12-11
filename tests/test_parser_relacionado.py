import pytest

from app.application.parsers.relacionado import (
    agrupar_lineas,
    clasificar_iue_ficha,
    detectar_columnas,
    fecha_iso,
    normalizar,
    parsear_relacionado,
)
from app.domain.palabra import Palabra
from app.infrastructure.lector_pdf import leer_palabras
from tests.conftest import FilaPrueba, generar_relacionado


def palabras(*items: tuple[str, float], top: float = 100, pagina: int = 1, conf: float = 1.0):
    """Palabras de una linea: (texto, x0). El ancho se estima con 5 pt por caracter."""
    return [
        Palabra(texto, x0, x0 + 5 * len(texto), top, top + 10, conf, pagina)
        for texto, x0 in items
    ]


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Nº de Archivo:", "no de archivo"),
        ("I.U.E.", "iue"),
        ("Carátula", "caratula"),
        ("  Fecha   de ENTREGA ", "fecha de entrega"),
    ],
)
def test_normalizar(texto, esperado):
    assert normalizar(texto) == esperado


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("30/11/2026", "2026-11-30"),
        ("1-2-2025", "2025-02-01"),
        ("05.03.26", "2026-03-05"),
        ("Montevideo, 30 de noviembre de 2026", "2026-11-30"),
        ("2 de setiembre del 2025", "2025-09-02"),
        ("31/02/2026", None),
        ("sin fecha", None),
    ],
)
def test_fecha_iso(texto, esperado):
    assert fecha_iso(texto) == esperado


def test_detecta_encabezado_de_tabla_con_columnas_conocidas():
    linea = agrupar_lineas(
        palabras(("Nº", 10), ("IUE", 60), ("Ficha", 150), ("Carátula", 220),
                 ("Nº", 400), ("Archivo", 412), ("Observaciones", 520))
    )[0]

    columnas = detectar_columnas(linea)

    assert [c.tipo for c in columnas] == [
        "otra", "iue", "ficha", "otra", "nro_archivo", "observaciones",
    ]


@pytest.mark.parametrize(
    "items",
    [
        # Una fila de datos: tiene numeros con barra
        [("1", 10), ("2-123/2024", 60), ("Archivo", 220), ("1/2024", 400)],
        # Un titulo que menciona "archivo"
        [("Relacionado", 10), ("para", 80), ("archivo", 110)],
        # Columnas repetidas
        [("IUE", 10), ("IUE", 200)],
    ],
)
def test_no_confunde_otras_lineas_con_el_encabezado(items):
    assert detectar_columnas(agrupar_lineas(palabras(*items))[0]) is None


def test_agrupa_palabras_en_lineas_aunque_no_esten_alineadas_exactamente():
    lineas = agrupar_lineas(
        palabras(("abajo", 10), top=130)
        + palabras(("izquierda", 10), top=100)
        + palabras(("derecha", 200), top=102)
    )
    assert [linea.texto for linea in lineas] == ["izquierda derecha", "abajo"]


def test_parsea_relacionado_digital():
    resultado = parsear_relacionado(leer_palabras(generar_relacionado()), "texto")

    assert resultado.juzgado.valor == "Trib.Apel. Civil 1 T"
    assert resultado.fecha.valor == "2026-11-30"
    assert resultado.usuario_receptor.valor == "Ana Pérez"
    assert resultado.observaciones.valor is None

    filas = [
        (e.iue.valor, e.ficha.valor, e.nro_archivo.valor, e.observaciones.valor)
        for e in resultado.expedientes
    ]
    assert filas == [
        ("2-12345/2024", None, "1/2024", None),
        ("2-6789/2023", "F-100", "2/2024", "Dos tomos"),
        (None, "455/98", "3/2024", "Sin IUE"),
        ("2-55/2022", None, "12/2024 A", "Faltan fojas 10 a 12, se deja constancia"),
    ]
    assert resultado.expedientes[0].iue.confianza == 1.0


def test_tabla_en_varias_paginas_con_y_sin_encabezado_repetido():
    filas = [FilaPrueba(iue=f"3-{n}/2020", nro_archivo=f"{n}/2024") for n in range(1, 61)]

    for repetir in (True, False):
        contenido = generar_relacionado(filas, filas_por_pagina=25, repetir_encabezado=repetir)
        resultado = parsear_relacionado(leer_palabras(contenido), "texto")

        assert [e.iue.valor for e in resultado.expedientes] == [f"3-{n}/2020" for n in range(1, 61)]


def test_juzgado_sin_etiqueta_se_toma_del_titulo_con_menor_confianza():
    lineas = (
        palabras(("Juzgado", 10), ("Letrado", 60), ("Civil", 110), ("3", 150), top=50)
        + palabras(("IUE", 10), ("Nº", 200), ("Archivo", 215), top=100)
        + palabras(("2-1/2024", 10), ("1/2024", 200), top=120)
    )

    resultado = parsear_relacionado([lineas], "texto")

    assert resultado.juzgado.valor == "Juzgado Letrado Civil 3"
    assert resultado.juzgado.confianza == 0.7


def test_confianza_del_ocr_es_el_promedio_de_sus_palabras():
    lineas = (
        palabras(("IUE", 10), ("Nº", 200), ("Archivo", 215), top=100)
        + [
            Palabra("2-1/2024", 10, 50, 120, 130, 0.9, 1),
            Palabra("1/2024", 200, 230, 120, 130, 0.5, 1),
            Palabra("A", 235, 240, 120, 130, 0.7, 1),
            Palabra("Dos", 400, 420, 120, 130, 0.5, 1),
            Palabra("tomos", 425, 455, 120, 130, 0.6, 1),
        ]
    )
    lineas[2:2] = palabras(("Observaciones", 400), top=100)

    expediente = parsear_relacionado([lineas], "ocr").expedientes[0]

    assert (expediente.iue.valor, expediente.iue.confianza) == ("2-1/2024", 0.9)
    # Formato de numero de archivo valido: la confianza no baja del piso
    assert (expediente.nro_archivo.valor, expediente.nro_archivo.confianza) == ("1/2024 A", 0.85)
    assert (expediente.observaciones.valor, expediente.observaciones.confianza) == ("Dos tomos", 0.55)


def test_identificador_con_formato_invalido_conserva_la_confianza_del_ocr():
    lineas = (
        palabras(("IUE", 10), ("Nº", 200), ("Archivo", 215), top=100)
        + [
            Palabra("2-1/2O24", 10, 50, 120, 130, 0.4, 1),
            Palabra("1/2024", 200, 230, 120, 130, 0.4, 1),
        ]
    )

    expediente = parsear_relacionado([lineas], "ocr").expedientes[0]

    assert expediente.iue.confianza == 0.4
    assert expediente.nro_archivo.confianza == 0.85


@pytest.mark.parametrize(
    ("encabezados", "tipos"),
    [
        # Lecturas reales del OCR de Tesseract sobre un relacionado escaneado
        (("No", "lUE", "Ficha", "N?", "Archivo"), ["otra", "iue", "ficha", "nro_archivo"]),
        (("1UE", "Fícha", "Archivq", "0bservaciomes"), ["iue", "ficha", "nro_archivo", "observaciones"]),
        # "Fecha" no es "Ficha" aunque este a una letra
        (("IUE", "Fecha", "Archivo"), ["iue", "otra", "nro_archivo"]),
    ],
)
def test_reconoce_encabezados_con_errores_de_ocr(encabezados, tipos):
    x = 10.0
    items = []
    for texto in encabezados:
        items.append((texto, x))
        # "N?" y "Archivo" van juntos, como en el documento
        x += 5 * len(texto) + (3 if texto == "N?" else 60)

    columnas = detectar_columnas(agrupar_lineas(palabras(*items))[0])

    assert [c.tipo for c in columnas] == tipos


def test_reconoce_la_columna_iue_por_su_contenido_si_el_encabezado_es_ilegible():
    # "IUE" leido como "IlUE" por el OCR (caso real) y "Nº Archivo" correcto
    encabezado = palabras(("Nº", 10), ("IlUE", 60), ("Nº", 300), ("Archivo", 315), top=100)
    filas = []
    for n in range(1, 6):
        filas += palabras((str(n), 10), (f"3-{n}/2020", 60), (f"{n}/2024", 300), top=100 + 15 * n)
    # Un dato con un signo suelto del OCR
    filas += palabras(("6", 10), ("—3-6/2020", 60), ("6/2024", 300), top=190)

    resultado = parsear_relacionado([encabezado + filas], "ocr")

    assert [e.iue.valor for e in resultado.expedientes] == [f"3-{n}/2020" for n in range(1, 7)]


@pytest.mark.parametrize(
    ("valor", "tipo"),
    [
        ("456-6/2007", "iue"),
        ("456 - 6/2007", "iue"),
        # IUE mal escritos: el usuario los tiene que corregir
        ("456-4252008", "iue"),
        ("155-10107/00", "iue"),
        ("76/1989", "ficha"),
        ("S-23/1992", "ficha"),
        ("S 61/1989", "ficha"),
        ("12BIS/1989", "ficha"),
    ],
)
def test_clasifica_los_valores_de_la_columna_iue_ficha(valor, tipo):
    assert clasificar_iue_ficha(valor) == tipo


def test_separa_iue_de_ficha_si_comparten_columna():
    encabezado = palabras(
        ("Nº", 10), ("ARCHIVO", 25),
        ("Nº", 150), ("IUE", 165), ("/", 185), ("Nº", 195), ("FICHA", 210),
        ("Observaciones", 350),
        top=100,
    )
    filas = (
        palabras(("1/2008", 10), ("456-6/2007", 160), ("Dos", 350), ("piezas", 370), top=115)
        + palabras(("2/2008", 10), ("S-23/1992", 160), top=130)
        + palabras(("3/2008", 10), top=145)
    )

    resultado = parsear_relacionado([encabezado + filas], "texto")

    assert [(e.iue.valor, e.ficha.valor, e.nro_archivo.valor) for e in resultado.expedientes] == [
        ("456-6/2007", None, "1/2008"),
        (None, "S-23/1992", "2/2008"),
        (None, None, "3/2008"),
    ]


def test_un_titulo_seguido_de_texto_no_es_encabezado():
    lineas = agrupar_lineas(
        palabras(("Relacionado", 10), ("para", 80), ("archivo", 110), top=100)
        + palabras(("Juzgado:", 10), ("Civil", 60), ("3", 100), top=115)
        + palabras(("Fecha:", 10), ("30/11/2026", 60), top=130)
    )

    assert detectar_columnas(lineas[0], lineas[1:]) is None
