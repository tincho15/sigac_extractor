from app.application.parsers.planilla import parsear_planilla
from app.domain.planilla import FilaPlanilla
from tests.conftest import ENCABEZADO_ODS

MEMBRETE = [
    ["", "", "", "PODER JUDICIAL"],
    ["", "", "", "REPUBLICA ORIENTAL DEL URUGUAY"],
    ["", "", "", "FORMULARIO DE TRANSFERENCIA DE ARCHIVALIAS"],
    ["Departamento:", "", "", "PRUEBA"],
    ["JUZGADO Remitente:", "", "", "LTDO. DE 2º TURNO"],
]
PIE = [
    ["Remitente Responsable Control de Recepción: Fecha:"],
    ["Fecha: Por ARCHIVO : Cantidad de Expedientes______"],
    ["Por Archivo:"],
    ["Firma:"],
    ["", "", "Juan Pérez"],
    ["Aclaración de firma Aclaración de Firma:"],
]


def expediente(nro: str, iue_ficha: str = "", observaciones: str = "") -> list[str]:
    return ["Penal", "2º", nro, iue_ficha, "PÉREZ, Juan. HURTO", "PÉREZ", "10", "1", observaciones]


def parsear(*hojas: list[list[str]]):
    return parsear_planilla(
        [[FilaPlanilla(n, fila) for n, fila in enumerate(hoja, 1) if any(fila)] for hoja in hojas]
    )


def test_formulario_completo():
    resultado = parsear(
        MEMBRETE
        + [ENCABEZADO_ODS, expediente("1/1997", "S-23/1992", "Acordonado"), expediente("2/1997", "2-5/1996")]
        + PIE
    )

    assert resultado.metodo == "ods"
    assert resultado.juzgado.valor == "LTDO. DE 2º TURNO"
    assert [
        (e.iue.valor, e.ficha.valor, e.nro_archivo.valor, e.observaciones.valor)
        for e in resultado.expedientes
    ] == [(None, "S-23/1992", "1/1997", "Acordonado"), ("2-5/1996", None, "2/1997", None)]
    # El pie es para completar a mano: no tiene fecha, receptor ni notas
    assert resultado.fecha.valor is None
    assert resultado.usuario_receptor.valor is None
    assert resultado.observaciones.valor is None


def test_juzgado_vacio_no_toma_otro_texto():
    resultado = parsear(
        [["Departamento:"], ["JUZGADO Remitente:"], ENCABEZADO_ODS, expediente("1/1990", "76/1989")]
    )

    assert resultado.juzgado.valor is None


def test_juzgado_sin_etiqueta_tiene_menor_confianza():
    resultado = parsear([["Juzgado Letrado 3 T"], ENCABEZADO_ODS, expediente("1/1990")])

    assert (resultado.juzgado.valor, resultado.juzgado.confianza) == ("Juzgado Letrado 3 T", 0.7)


def test_lee_fecha_y_receptor_si_estan_completos():
    resultado = parsear(
        [ENCABEZADO_ODS, expediente("1/1990"), ["Fecha: 30/11/2026"], ["Recibido por:", "", "Ana Pérez"]]
    )

    assert resultado.fecha.valor == "2026-11-30"
    assert resultado.usuario_receptor.valor == "Ana Pérez"


def test_sin_columna_observaciones():
    resultado = parsear([ENCABEZADO_ODS[:8], expediente("1/2001", "S 61/1989")[:8]])

    assert resultado.expedientes[0].ficha.valor == "S 61/1989"
    assert resultado.expedientes[0].observaciones.valor is None


def test_columnas_iue_y_ficha_separadas():
    resultado = parsear([["IUE", "Ficha", "Nº Archivo"], ["2-1/2020", "76/1989", "1/2020"]])

    assert resultado.expedientes[0].iue.valor == "2-1/2020"
    assert resultado.expedientes[0].ficha.valor == "76/1989"


def test_filas_que_no_son_expedientes_van_a_las_observaciones():
    resultado = parsear(
        [
            ENCABEZADO_ODS,
            expediente("1/1997", "S-1/1992"),
            ["Penal", "2º", "", "", "ARCHIVO Nº 2/1997 AL 4/1997 NO ESTAN"],
            ["Penal", "2º", "", "", "PIEZAS DEL EXP. S-1/1992", "", "", "13"],
            ["Penal", "2º"],
            expediente("5/1997", "S-5/1992"),
        ]
    )

    assert len(resultado.expedientes) == 2
    assert resultado.observaciones.valor == (
        "Fila 3: ARCHIVO Nº 2/1997 AL 4/1997 NO ESTAN\n"
        "Fila 4: PIEZAS DEL EXP. S-1/1992, Caja Nº: 13"
    )


def test_numeros_irregulares_y_repetidos_se_devuelven_como_estan():
    nros = ["16/1990", "16/1990 BIS", "114BIS/1997", "260-2008", "11/2010", "11/2010"]

    resultado = parsear([ENCABEZADO_ODS] + [expediente(nro) for nro in nros])

    assert [e.nro_archivo.valor for e in resultado.expedientes] == nros


def test_varias_hojas():
    hoja = [ENCABEZADO_ODS, expediente("1/1990")]

    assert len(parsear(hoja, [["otra cosa"]], hoja).expedientes) == 2
