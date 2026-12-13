"""Lectura de un relacionado de transferencia a partir de las celdas de una planilla.

Busca lo mismo que el parser de PDF (ver relacionado.py) y reconoce los mismos
encabezados y etiquetas, pero en una planilla las filas y columnas ya estan dadas:
no hay que deducirlas de la posicion de las palabras y los datos son exactos.
"""

import re
from dataclasses import dataclass, field

from app.application.parsers.relacionado import (
    ETIQUETAS,
    FACTOR_DATO_INFERIDO,
    IDENTIFICADORES,
    INICIOS_NO_FILA,
    clasificar_iue_ficha,
    fecha_iso,
    normalizar,
    tipo_de_encabezado,
)
from app.domain.planilla import FilaPlanilla
from app.domain.transferencia import Campo, ExpedienteExtraido, TransferenciaExtraida

# Un encabezado no tiene datos como "1/1990"
_PATRON_DATO = re.compile(r"\d+\s*/\s*\d{2,4}")
# Columnas iguales en casi todas las filas: no aportan al texto de una nota
_COLUMNAS_SIN_NOTA = ("materia", "turno")


@dataclass(frozen=True)
class _Columna:
    tipo: str
    titulo: str


@dataclass
class _Lectura:
    expedientes: list[ExpedienteExtraido] = field(default_factory=list)
    notas: list[str] = field(default_factory=list)
    # Filas que no son de la tabla: alli se buscan los datos de la cabecera
    resto: list[FilaPlanilla] = field(default_factory=list)


def parsear_planilla(hojas: list[list[FilaPlanilla]]) -> TransferenciaExtraida:
    """Lee la cabecera y la tabla de expedientes de un relacionado de transferencia."""
    lectura = _Lectura()
    for filas in hojas:
        _leer_hoja(filas, lectura)

    cabecera = _buscar_etiquetas(lectura.resto)
    juzgado = cabecera.get("juzgado")
    if juzgado is None:
        juzgado = _juzgado_sin_etiqueta(lectura.resto)
    fecha = _fecha(cabecera, "fecha_entrega") or _fecha(cabecera, "fecha")
    observaciones = [cabecera.get("observaciones", ""), *lectura.notas]

    return TransferenciaExtraida(
        metodo="ods",
        juzgado=juzgado if isinstance(juzgado, Campo) else _campo(juzgado),
        fecha=_campo(fecha),
        usuario_receptor=_campo(cabecera.get("usuario_receptor")),
        observaciones=_campo("\n".join(texto for texto in observaciones if texto)),
        expedientes=lectura.expedientes,
        departamento=_campo(cabecera.get("departamento")),
    )


def _campo(texto: str | None) -> Campo:
    return Campo(texto, 1.0) if texto else Campo.vacio()


# ---------------------------------------------------------------------------
# Tabla
# ---------------------------------------------------------------------------


def _leer_hoja(filas: list[FilaPlanilla], lectura: _Lectura) -> None:
    columnas: list[_Columna] | None = None
    en_pie = False
    for fila in filas:
        if (detectadas := _detectar_columnas(fila.celdas)) is not None:
            columnas = detectadas
            en_pie = False
            continue

        if columnas is None:
            lectura.resto.append(fila)
            continue

        if _es_pie(fila):
            lectura.resto.append(fila)
            en_pie = True
            continue

        datos = _datos_de_fila(fila.celdas, columnas)
        if any(any(c.isdigit() for c in datos.get(tipo, "")) for tipo in IDENTIFICADORES):
            lectura.expedientes.append(
                ExpedienteExtraido(**{campo: _campo(texto) for campo, texto in datos.items()})
            )
            en_pie = False
        elif en_pie:
            # Debajo del pie hay firmas y aclaraciones, no notas sobre los expedientes
            lectura.resto.append(fila)
        elif nota := _nota(fila, columnas):
            lectura.notas.append(nota)


def _detectar_columnas(celdas: list[str]) -> list[_Columna] | None:
    """Columnas de la tabla si la fila es la de encabezados; si no, None."""
    if any(_PATRON_DATO.search(celda) for celda in celdas):
        return None
    columnas = [_Columna(tipo_de_encabezado(celda), celda) for celda in celdas]
    tipos = [columna.tipo for columna in columnas if columna.tipo != "otra"]
    # Mismo criterio que en el PDF: un identificador y otra columna conocida
    if (
        len(tipos) < 2
        or len(tipos) != len(set(tipos))
        or not any(tipo in IDENTIFICADORES for tipo in tipos)
    ):
        return None
    return columnas


def _datos_de_fila(celdas: list[str], columnas: list[_Columna]) -> dict[str, str]:
    """Texto de cada dato del expediente (iue, ficha, nro_archivo, observaciones)."""
    datos = {}
    for columna, texto in zip(columnas, celdas):
        if columna.tipo == "otra" or not texto:
            continue
        tipo = clasificar_iue_ficha(texto) if columna.tipo == "iue_ficha" else columna.tipo
        datos[tipo] = texto
    return datos


def _es_pie(fila: FilaPlanilla) -> bool:
    primera = next(celda for celda in fila.celdas if celda)
    return normalizar(primera).startswith(INICIOS_NO_FILA)


def _nota(fila: FilaPlanilla, columnas: list[_Columna]) -> str | None:
    """Texto de una fila que no es un expediente pero esta entre ellos, como
    "ARCHIVO Nº 22/1997 AL 25/1997 NO ESTAN": es informacion para quien controla."""
    partes = []
    for indice, texto in enumerate(fila.celdas):
        titulo = columnas[indice].titulo if indice < len(columnas) else ""
        if not texto or normalizar(titulo).startswith(_COLUMNAS_SIN_NOTA):
            continue
        # Un numero suelto (fojas, caja) no se entiende sin el nombre de su columna
        partes.append(f"{titulo}: {texto}" if titulo and texto.isdigit() else texto)
    return f"Fila {fila.numero}: {', '.join(partes)}" if partes else None


# ---------------------------------------------------------------------------
# Cabecera
# ---------------------------------------------------------------------------


def _buscar_etiquetas(filas: list[FilaPlanilla]) -> dict[str, str]:
    """Datos de la cabecera: el texto que sigue a cada etiqueta ("Juzgado: ..."), en
    la misma celda o en la siguiente con texto. "" si la etiqueta no tiene valor."""
    encontrados: dict[str, str] = {}
    for fila in filas:
        celdas = [celda for celda in fila.celdas if celda]
        for indice, celda in enumerate(celdas):
            etiqueta, dos_puntos, valor = celda.partition(":")
            if not dos_puntos:
                continue
            clave = next(
                (c for c, etiquetas in ETIQUETAS.items() if normalizar(etiqueta) in etiquetas), None
            )
            if clave is None or encontrados.get(clave):
                continue
            valor = valor.strip()
            if not valor and indice + 1 < len(celdas) and not celdas[indice + 1].endswith(":"):
                valor = celdas[indice + 1]
            encontrados[clave] = valor
    return encontrados


def _juzgado_sin_etiqueta(filas: list[FilaPlanilla]) -> Campo:
    """Si no hay "Juzgado:", la primera celda que nombra un juzgado o tribunal."""
    for fila in filas:
        for celda in fila.celdas:
            if normalizar(celda).startswith(("juzgado", "tribunal", "trib ", "juz ", "jdo ")):
                return Campo(celda, FACTOR_DATO_INFERIDO)
    return Campo.vacio()


def _fecha(cabecera: dict[str, str], clave: str) -> str | None:
    # El pie del formulario tiene "Fecha: Por ARCHIVO: ..." para completar a mano:
    # lo que no se entiende como fecha no es una fecha mal leida
    return fecha_iso(cabecera.get(clave, ""))
