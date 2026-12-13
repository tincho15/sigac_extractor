import pytest

from app.domain.errors import OdsNoProcesableError
from app.infrastructure import lector_ods
from app.infrastructure.lector_ods import es_ods, leer_hojas
from tests.conftest import generar_ods


def celdas(xml: str) -> list[list[str]]:
    return [fila.celdas for fila in leer_hojas(generar_ods(xml))[0]]


def test_es_ods():
    assert es_ods(generar_ods([["a"]]))
    assert not es_ods(b"%PDF-1.7")
    assert not es_ods(b"")
    xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert not es_ods(generar_ods([["a"]], mimetype=xlsx))


def test_lee_cada_hoja_con_el_numero_de_fila_de_la_planilla():
    hojas = leer_hojas(generar_ods([["a"], [], ["b", "", "c"]], [["d"]]))

    assert [[(f.numero, f.celdas) for f in hoja] for hoja in hojas] == [
        [(1, ["a"]), (3, ["b", "", "c"])],
        [(1, ["d"])],
    ]


def test_las_celdas_repetidas_y_combinadas_no_corren_las_columnas():
    assert celdas(
        "<table:table-row>"
        "<table:table-cell><text:p>a</text:p></table:table-cell>"
        "<table:covered-table-cell><text:p>tapada</text:p></table:covered-table-cell>"
        '<table:table-cell table:number-columns-repeated="2"/>'
        '<table:table-cell table:number-columns-repeated="2"><text:p>b</text:p></table:table-cell>'
        "</table:table-row>"
    ) == [["a", "", "", "", "b", "b"]]


def test_las_filas_vacias_repetidas_solo_cuentan_para_la_numeracion():
    vacias = (
        '<table:table-row table:number-rows-repeated="{}">'
        '<table:table-cell table:number-columns-repeated="16384"/></table:table-row>'
    )
    dato = "<table:table-row><table:table-cell><text:p>a</text:p></table:table-cell></table:table-row>"

    filas = leer_hojas(generar_ods(vacias.format(9) + dato + vacias.format(1048566)))[0]

    assert [fila.numero for fila in filas] == [10]


def test_texto_de_una_celda_con_espacios_renglones_y_comentario():
    assert celdas(
        "<table:table-row><table:table-cell>"
        "<office:annotation><text:p>un comentario</text:p></office:annotation>"
        '<text:p>S<text:s text:c="3"/><text:span>61</text:span>/1989<text:line-break/>bis</text:p>'
        "<text:p>otro</text:p>"
        "</table:table-cell></table:table-row>"
    ) == [["S 61/1989 bis otro"]]


def test_rechaza_dtd():
    prologo = '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">]>'

    with pytest.raises(OdsNoProcesableError, match="dañada"):
        leer_hojas(generar_ods([["a"]], prologo=prologo))


def test_limita_el_tamano_descomprimido(monkeypatch):
    monkeypatch.setattr(lector_ods, "MAX_BYTES_CONTENIDO", 1000)

    with pytest.raises(OdsNoProcesableError, match="demasiado grande"):
        leer_hojas(generar_ods([["a" * 5000]]))


def test_limita_las_filas_con_datos():
    with pytest.raises(OdsNoProcesableError, match="filas"):
        leer_hojas(
            generar_ods(
                '<table:table-row table:number-rows-repeated="1000000">'
                "<table:table-cell><text:p>a</text:p></table:table-cell></table:table-row>"
            )
        )


def test_zip_danado():
    contenido = generar_ods([["a"]])

    with pytest.raises(OdsNoProcesableError, match="dañada"):
        leer_hojas(contenido[: len(contenido) // 2])
