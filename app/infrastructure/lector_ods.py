"""Lectura de planillas ODS (LibreOffice / OpenOffice Calc).

Un ODS es un ZIP con el contenido de las hojas en content.xml. Se lee el texto de
cada celda tal como se ve en la planilla, sin interpretar formulas ni tipos.

El archivo lo sube un usuario: se limita cuanto se descomprime y cuantas filas y
columnas se expanden, y no se admiten DTD (entidades que se expanden sin limite).
"""

import io
import logging
import zipfile
import zlib
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from app.domain.errors import OdsNoProcesableError
from app.domain.planilla import FilaPlanilla

logger = logging.getLogger(__name__)

MIME_ODS = b"application/vnd.oasis.opendocument.spreadsheet"
_ZIP_MAGIC = b"PK\x03\x04"

# Un relacionado de 760 expedientes ocupa 1 MB descomprimido
MAX_BYTES_CONTENIDO = 30 * 1024 * 1024
MAX_FILAS = 20_000
# Las planillas suelen declarar cientos de columnas vacias a la derecha
MAX_COLUMNAS = 50

OFFICE = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"

ERRORES_DE_ZIP = (
    zipfile.BadZipFile,
    zlib.error,
    EOFError,
    KeyError,  # falta la entrada
    NotImplementedError,  # compresion no soportada
    RuntimeError,  # entrada cifrada
    OSError,
    ValueError,
)


def es_ods(contenido: bytes) -> bool:
    """El archivo es una planilla ODS, segun su contenido (no su nombre)."""
    if not contenido.startswith(_ZIP_MAGIC):
        return False
    # El estandar pide que la primera entrada sea "mimetype", sin comprimir: se
    # reconoce aunque el resto del ZIP este danado
    if b"mimetype" + MIME_ODS in contenido[:200]:
        return True
    try:
        return leer_entrada(contenido, "mimetype", 200).strip() == MIME_ODS
    except ERRORES_DE_ZIP:
        return False


def leer_hojas(contenido: bytes) -> list[list[FilaPlanilla]]:
    """Filas con datos de cada hoja de la planilla."""
    try:
        xml = leer_entrada(contenido, "content.xml", MAX_BYTES_CONTENIDO + 1)
    except ERRORES_DE_ZIP as error:
        logger.info("ODS no legible: %s", type(error).__name__)
        raise OdsNoProcesableError(
            "La planilla ODS está dañada o protegida con contraseña"
        ) from error
    if len(xml) > MAX_BYTES_CONTENIDO:
        raise OdsNoProcesableError("La planilla ODS es demasiado grande")

    try:
        raiz = fromstring(xml, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError) as error:
        # Con contraseña, content.xml esta cifrado y no es XML
        logger.info("ODS con contenido no legible: %s", type(error).__name__)
        raise OdsNoProcesableError(
            "La planilla ODS está dañada o protegida con contraseña"
        ) from error

    return [_filas(hoja) for hoja in raiz.iter(f"{TABLE}table")]


def leer_entrada(contenido: bytes, nombre: str, maximo: int) -> bytes:
    # Se corta al leer: el tamano que declara el ZIP puede ser falso
    with zipfile.ZipFile(io.BytesIO(contenido)) as archivo, archivo.open(nombre) as entrada:
        return entrada.read(maximo)


def _repeticiones(elemento: Element, atributo: str) -> int:
    try:
        return max(1, int(elemento.get(f"{TABLE}{atributo}", "1")))
    except ValueError:
        return 1


def _filas(hoja: Element) -> list[FilaPlanilla]:
    filas: list[FilaPlanilla] = []
    numero = 1
    for elemento in hoja.iter(f"{TABLE}table-row"):
        repeticiones = _repeticiones(elemento, "number-rows-repeated")
        celdas = leer_celdas(elemento)
        # Las filas vacias solo cuentan para la numeracion (suelen ser un millon)
        if any(celdas):
            if len(filas) + repeticiones > MAX_FILAS:
                raise OdsNoProcesableError(
                    f"La planilla ODS supera las {MAX_FILAS} filas con datos"
                )
            filas.extend(FilaPlanilla(numero + i, celdas) for i in range(repeticiones))
        numero += repeticiones
    return filas


def leer_celdas(fila: Element) -> list[str]:
    celdas: list[str] = []
    for elemento in fila:
        if elemento.tag == f"{TABLE}table-cell":
            texto = _texto_de_celda(elemento)
        elif elemento.tag == f"{TABLE}covered-table-cell":
            texto = ""  # tapada por una celda combinada: ocupa su columna, pero no se ve
        else:
            continue
        cantidad = _repeticiones(elemento, "number-columns-repeated")
        celdas.extend([texto] * min(cantidad, MAX_COLUMNAS - len(celdas)))
        if len(celdas) >= MAX_COLUMNAS:
            break
    return celdas


def _texto_de_celda(celda: Element) -> str:
    # Solo los parrafos de la celda: los de un comentario estan dentro de <annotation>
    parrafos = ["".join(fragmentos(p)) for p in celda if p.tag == f"{TEXT}p"]
    return " ".join(" ".join(parrafos).split())


def fragmentos(elemento: Element, salto: str = " "):
    """Textos del elemento, sin los comentarios. salto reemplaza cada salto de linea."""
    if elemento.tag == f"{OFFICE}annotation":
        return
    if elemento.tag in (f"{TEXT}s", f"{TEXT}tab"):
        yield " "
    elif elemento.tag == f"{TEXT}line-break":
        yield salto
    yield elemento.text or ""
    for hijo in elemento:
        yield from fragmentos(hijo, salto)
        yield hijo.tail or ""
