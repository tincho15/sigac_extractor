"""Lectura de documentos ODT (LibreOffice / OpenOffice Writer).

Devuelve los parrafos y las filas de las tablas en el orden del documento: un parrafo
es una fila de una sola celda. Usa las mismas protecciones que lector_ods.
"""

import logging
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from app.domain.errors import OdtNoProcesableError
from app.domain.planilla import FilaPlanilla
from app.infrastructure.lector_ods import (
    ERRORES_DE_ZIP,
    MAX_BYTES_CONTENIDO,
    OFFICE,
    TABLE,
    TEXT,
    fragmentos,
    leer_celdas,
    leer_entrada,
)

logger = logging.getLogger(__name__)

MIME_ODT = b"application/vnd.oasis.opendocument.text"
_ZIP_MAGIC = b"PK\x03\x04"
_DANADO = "El documento ODT está dañado o protegido con contraseña"


def es_odt(contenido: bytes) -> bool:
    """El archivo es un documento ODT, segun su contenido (no su nombre)."""
    if not contenido.startswith(_ZIP_MAGIC):
        return False
    try:
        return leer_entrada(contenido, "mimetype", 200).strip() == MIME_ODT
    except ERRORES_DE_ZIP:
        return False


def leer_filas(contenido: bytes) -> list[FilaPlanilla]:
    try:
        xml = leer_entrada(contenido, "content.xml", MAX_BYTES_CONTENIDO + 1)
    except ERRORES_DE_ZIP as error:
        logger.info("ODT no legible: %s", type(error).__name__)
        raise OdtNoProcesableError(_DANADO) from error
    if len(xml) > MAX_BYTES_CONTENIDO:
        raise OdtNoProcesableError("El documento ODT es demasiado grande")

    try:
        raiz = fromstring(xml, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError) as error:
        logger.info("ODT con contenido no legible: %s", type(error).__name__)
        raise OdtNoProcesableError(_DANADO) from error

    cuerpo = raiz.find(f"{OFFICE}body/{OFFICE}text")
    if cuerpo is None:
        raise OdtNoProcesableError(_DANADO)
    return [
        FilaPlanilla(numero, celdas)
        for numero, celdas in enumerate(_recorrer(cuerpo), start=1)
    ]


def _recorrer(elemento: Element):
    for hijo in elemento:
        if hijo.tag in (f"{TEXT}p", f"{TEXT}h"):
            # Un salto de linea separa datos distintos (numero de oficio, juzgado)
            for renglon in "".join(fragmentos(hijo, salto="\n")).split("\n"):
                if texto := " ".join(renglon.split()):
                    yield [texto]
            # Un cuadro de texto o una tabla anclados al parrafo
            for marco in hijo.iter(f"{TABLE}table"):
                yield from _filas_de_tabla(marco)
        elif hijo.tag == f"{TABLE}table":
            yield from _filas_de_tabla(hijo)
        elif hijo.tag != f"{TEXT}tracked-changes":  # texto eliminado
            yield from _recorrer(hijo)


def _filas_de_tabla(tabla: Element):
    for fila in tabla.iter(f"{TABLE}table-row"):
        celdas = leer_celdas(fila)
        if any(celdas):
            yield celdas
