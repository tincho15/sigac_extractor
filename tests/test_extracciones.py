import time

import pytest

from app.infrastructure.ocr import ocr_disponible
from tests.conftest import (
    ENCABEZADO_ODS,
    FilaPrueba,
    enviar,
    escanear,
    generar_ods,
    generar_relacionado,
)

requiere_ocr = pytest.mark.skipif(not ocr_disponible(), reason="Tesseract no está instalado")


def test_extrae_relacionado_digital(client):
    response = enviar(client, generar_relacionado())

    assert response.status_code == 200
    body = response.json()
    assert body["metodo"] == "texto"
    assert body["juzgado"] == {"valor": "Trib.Apel. Civil 1 T", "confianza": 1.0}
    assert body["fecha"] == {"valor": "2026-11-30", "confianza": 1.0}
    assert body["usuario_receptor"]["valor"] == "Ana Pérez"
    assert body["observaciones"] == {"valor": None, "confianza": None}
    assert len(body["expedientes"]) == 4
    assert body["expedientes"][1] == {
        "iue": {"valor": "2-6789/2023", "confianza": 1.0},
        "ficha": {"valor": "F-100", "confianza": 1.0},
        "nro_archivo": {"valor": "2/2024", "confianza": 1.0},
        "observaciones": {"valor": "Dos tomos", "confianza": 1.0},
    }


def test_sin_token_responde_401(client):
    assert enviar(client, generar_relacionado(), token=None).status_code == 401
    assert enviar(client, generar_relacionado(), token="otro").status_code == 401


def test_sin_token_configurado_rechaza_todo_con_503(client, configurar):
    configurar(token="")

    assert enviar(client, generar_relacionado(), token="").status_code == 503


def test_sin_archivo_responde_400(client):
    assert enviar(client, None).status_code == 400


@pytest.mark.parametrize(
    "contenido",
    [
        b"hola, no soy un PDF",
        generar_ods([["a"]], mimetype="application/vnd.oasis.opendocument.text"),
        b"PK\x03\x04 zip sin estructura",
    ],
)
def test_archivo_que_no_es_pdf_ni_ods_responde_422(client, contenido):
    response = enviar(client, contenido)

    assert response.status_code == 422
    assert response.json() == {"detail": "El archivo no es un PDF ni una planilla ODS"}


def test_extrae_planilla_ods(client):
    # Se reconoce por su contenido: enviar() la manda con nombre y tipo de PDF
    response = enviar(
        client,
        generar_ods([
            ["Departamento:", "", "", "PRUEBA"],
            ["JUZGADO Remitente:", "", "", "Juzgado de Prueba 1 T"],
            ENCABEZADO_ODS,
            ["Civil", "1º", "1/2008", "456-6/2007", "PÉREZ C/ GARCÍA", "PÉREZ", "32", "1"],
            ["Civil", "1º", "2/2008", "76/1989", "LÓPEZ", "LÓPEZ", "4", "1", "Dos piezas"],
        ]),
    )

    vacio = {"valor": None, "confianza": None}
    assert response.status_code == 200
    assert response.json() == {
        "metodo": "ods",
        "juzgado": {"valor": "Juzgado de Prueba 1 T", "confianza": 1.0},
        "departamento": {"valor": "PRUEBA", "confianza": 1.0},
        "fecha": vacio,
        "usuario_receptor": vacio,
        "observaciones": vacio,
        "expedientes": [
            {
                "iue": {"valor": "456-6/2007", "confianza": 1.0},
                "ficha": vacio,
                "nro_archivo": {"valor": "1/2008", "confianza": 1.0},
                "observaciones": vacio,
            },
            {
                "iue": vacio,
                "ficha": {"valor": "76/1989", "confianza": 1.0},
                "nro_archivo": {"valor": "2/2008", "confianza": 1.0},
                "observaciones": {"valor": "Dos piezas", "confianza": 1.0},
            },
        ],
    }


def test_ods_sin_tabla_responde_422(client):
    response = enviar(client, generar_ods([["Una planilla", "cualquiera"]]))

    assert response.status_code == 422
    assert "No se encontró el listado de expedientes" in response.json()["detail"]


def test_ods_danado_responde_422(client):
    response = enviar(client, generar_ods([ENCABEZADO_ODS])[:150])

    assert response.status_code == 422
    assert "dañada o protegida" in response.json()["detail"]


def test_pdf_danado_responde_422(client):
    response = enviar(client, b"%PDF-1.7\nbasura sin estructura")

    assert response.status_code == 422
    assert "no es un PDF válido" in response.json()["detail"]


def test_pdf_sin_tabla_responde_422(client):
    response = enviar(client, generar_relacionado(con_tabla=False))

    assert response.status_code == 422
    assert "No se encontró el listado de expedientes" in response.json()["detail"]


def test_archivo_demasiado_grande_responde_413(client, configurar):
    configurar(max_bytes=1000)

    assert enviar(client, generar_relacionado()).status_code == 413


def test_demasiadas_paginas_responde_422(client, configurar):
    configurar(max_paginas=1)
    filas = [FilaPrueba(iue=f"3-{n}/2020", nro_archivo=f"{n}/2024") for n in range(1, 40)]

    response = enviar(client, generar_relacionado(filas, filas_por_pagina=25))

    assert response.status_code == 422
    assert "se admiten hasta 1" in response.json()["detail"]


def test_escaneado_sin_ocr_disponible_responde_503(client, monkeypatch):
    monkeypatch.setattr("app.infrastructure.ocr.ocr_disponible", lambda: False)

    response = enviar(client, escanear(generar_relacionado()))

    assert response.status_code == 503


@requiere_ocr
def test_extrae_relacionado_escaneado_con_ocr(client):
    response = enviar(client, escanear(generar_relacionado()))

    assert response.status_code == 200
    body = response.json()
    assert body["metodo"] == "ocr"
    assert body["fecha"]["valor"] == "2026-11-30"
    assert [e["iue"]["valor"] for e in body["expedientes"]] == [
        "2-12345/2024", "2-6789/2023", None, "2-55/2022",
    ]
    assert [e["nro_archivo"]["valor"] for e in body["expedientes"]] == [
        "1/2024", "2/2024", "3/2024", "12/2024 A",
    ]
    for expediente in body["expedientes"]:
        assert 0 < expediente["nro_archivo"]["confianza"] <= 1


@requiere_ocr
def test_tiempo_de_ocr_de_un_relacionado_tipico(client):
    """Un relacionado de 500 expedientes ocupa unas 20 paginas."""
    filas = [FilaPrueba(iue=f"3-{n}/2020", nro_archivo=f"{n}/2024") for n in range(1, 501)]
    contenido = escanear(generar_relacionado(filas, filas_por_pagina=25))

    inicio = time.perf_counter()
    response = enviar(client, contenido)
    segundos = time.perf_counter() - inicio

    assert response.status_code == 200
    leidos = sum(1 for e in response.json()["expedientes"] if e["iue"]["valor"])
    print(f"\nOCR de 20 paginas: {segundos:.1f} s, {leidos}/500 IUE leidos")
    assert leidos >= 490
