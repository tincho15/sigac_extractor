"""Lectura del "Reporte Pedido a Sala", el PDF que genera el sistema del Archivo.

Tiene siempre el mismo formato: una fila por pedido, con las columnas Nro, IUE,
Nro. Archivo, Ficha, Sede Archivo, Sec., Autos y Observaciones. Las columnas estan tan
juntas que los textos se tocan, asi que no se separan por espacios (como en
relacionado.py) sino por la posicion de cada encabezado.

Las observaciones pueden seguir en los renglones de debajo, incluso en otra pagina.
"""

import re
from dataclasses import dataclass, field

from app.application.parsers.relacionado import Linea, agrupar_lineas, normalizar
from app.domain.palabra import Palabra
from app.domain.solicitud import PEDIDO_SALA, ExpedienteSolicitado, SolicitudExtraida
from app.domain.transferencia import Campo

_TITULO = "reporte pedido a sala"
_ENCABEZADO = ["nro", "iue", "nro", "archivo", "ficha", "sede", "archivo", "sec", "autos", "observaciones"]
_TOTAL = re.compile(r"total de pedidos a sala (\d+)")
# Margen de las posiciones, en puntos
_MARGEN = 2.0
# Autos puede invadir la columna Observaciones: solo es una observacion el texto que
# empieza exactamente donde empieza el encabezado de la columna
_MARGEN_OBSERVACIONES = 0.05


@dataclass(frozen=True)
class _Columnas:
    pedido_hasta: float
    iue_hasta: float
    ficha_desde: float
    sede_desde: float
    secuencial_desde: float
    observaciones_desde: float


@dataclass
class _Fila:
    iue: list[str] = field(default_factory=list)
    nro_archivo: list[str] = field(default_factory=list)
    ficha: list[str] = field(default_factory=list)
    sede: list[str] = field(default_factory=list)
    observaciones: list[str] = field(default_factory=list)

    def expediente(self) -> ExpedienteSolicitado:
        return ExpedienteSolicitado(
            iue=_campo(self.iue),
            ficha=_campo(self.ficha),
            nro_archivo=_campo(self.nro_archivo),
            juzgado=_campo(self.sede),
            observaciones=_campo(self.observaciones),
        )


def _campo(partes: list[str]) -> Campo:
    # Es la capa de texto del PDF: el dato es exacto
    return Campo(" ".join(partes), 1.0) if partes else Campo.vacio()


def es_pedido_sala(paginas: list[list[Palabra]]) -> bool:
    return bool(paginas) and any(
        normalizar(linea.texto) == _TITULO for linea in agrupar_lineas(paginas[0])
    )


def parsear_pedido_sala(paginas: list[list[Palabra]]) -> SolicitudExtraida:
    filas: list[_Fila] = []
    total: int | None = None

    for palabras in paginas:
        columnas: _Columnas | None = None
        for linea in agrupar_lineas(palabras):
            texto = normalizar(linea.texto)
            if texto.split() == _ENCABEZADO:
                columnas = _leer_columnas(linea)
                continue
            # Encima del encabezado estan los filtros del reporte
            if columnas is None or texto.startswith("pagina "):
                continue
            if coincidencia := _TOTAL.match(texto):
                total = int(coincidencia.group(1))
                continue
            _leer_linea(linea, columnas, filas)

    advertencias = []
    if total is not None and total != len(filas):
        advertencias.append(
            f"el reporte indica {total} pedidos y se leyeron {len(filas)}; verifique que no falte ninguno"
        )

    return SolicitudExtraida(
        metodo="texto",
        documento=PEDIDO_SALA,
        expedientes=[fila.expediente() for fila in filas],
        advertencias=advertencias,
    )


def _leer_columnas(linea: Linea) -> _Columnas:
    nro, iue, _, _, ficha, sede, _, secuencial, _, observaciones = linea.palabras
    return _Columnas(
        pedido_hasta=nro.x1 + _MARGEN * 3,
        iue_hasta=iue.x1 + _MARGEN,
        ficha_desde=ficha.x0 - _MARGEN / 2,
        sede_desde=sede.x0 - _MARGEN,
        # El secuencial esta alineado a la derecha y puede empezar antes que su titulo
        secuencial_desde=secuencial.x0 - _MARGEN * 5,
        observaciones_desde=observaciones.x0,
    )


def _leer_linea(linea: Linea, columnas: _Columnas, filas: list[_Fila]) -> None:
    palabras = linea.palabras
    primera = palabras[0]
    if primera.texto.isdigit() and primera.x1 <= columnas.pedido_hasta:
        filas.append(_Fila())
        palabras = palabras[1:]
        es_fila = True
    else:
        es_fila = False
    if not filas:
        return
    fila = filas[-1]

    en_observaciones = False
    for palabra in palabras:
        if abs(palabra.x0 - columnas.observaciones_desde) <= _MARGEN_OBSERVACIONES:
            en_observaciones = True
        if en_observaciones:
            fila.observaciones.append(palabra.texto)
        elif not es_fila or palabra.x0 >= columnas.secuencial_desde:
            continue  # secuencial y autos: no se usan
        elif palabra.x0 >= columnas.sede_desde:
            fila.sede.append(palabra.texto)
        elif palabra.x0 >= columnas.ficha_desde:
            fila.ficha.append(palabra.texto)
        elif palabra.x1 <= columnas.iue_hasta:
            fila.iue.append(palabra.texto)
        else:
            fila.nro_archivo.append(palabra.texto)
