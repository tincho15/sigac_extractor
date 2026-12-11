import logging
from collections.abc import Callable

from app.application.parsers.planilla import parsear_planilla
from app.application.parsers.relacionado import parsear_relacionado
from app.domain.errors import (
    ArchivoNoProcesableError,
    OdsNoProcesableError,
    PdfNoProcesableError,
)
from app.domain.palabra import Palabra
from app.domain.planilla import FilaPlanilla
from app.domain.transferencia import TransferenciaExtraida

logger = logging.getLogger(__name__)

# Una pagina con menos caracteres que estos en su capa de texto se considera
# escaneada (a veces trae solo un numero de pagina o un sello) y se lee con OCR
MIN_CARACTERES_TEXTO = 30

PDF_MAGIC = b"%PDF-"

SIN_LISTADO = (
    "No se encontró el listado de expedientes. Verifique que sea un "
    "relacionado de transferencia legible"
)

LeerPalabras = Callable[[bytes], list[list[Palabra]]]
ContarPaginas = Callable[[bytes], int]
Ocr = Callable[[bytes, list[int]], dict[int, list[Palabra]]]
EsOds = Callable[[bytes], bool]
LeerHojas = Callable[[bytes], list[list[FilaPlanilla]]]


class ExtraerTransferencia:
    """Extrae los datos de un relacionado de transferencia en PDF o en ODS.

    El formato se reconoce por el contenido del archivo. Una planilla ODS se lee
    directamente de sus celdas. De un PDF se usa la capa de texto cuando existe, y OCR
    solo en las paginas que no la tienen (un relacionado puede mezclar paginas
    digitales y escaneadas).
    """

    def __init__(
        self,
        *,
        contar_paginas: ContarPaginas,
        leer_palabras: LeerPalabras,
        ocr: Ocr,
        es_ods: EsOds,
        leer_hojas: LeerHojas,
        max_paginas: int,
    ) -> None:
        self._contar_paginas = contar_paginas
        self._leer_palabras = leer_palabras
        self._ocr = ocr
        self._es_ods = es_ods
        self._leer_hojas = leer_hojas
        self._max_paginas = max_paginas

    def execute(self, contenido: bytes) -> TransferenciaExtraida:
        if contenido.startswith(PDF_MAGIC):
            return self._desde_pdf(contenido)
        if self._es_ods(contenido):
            return self._desde_ods(contenido)
        raise ArchivoNoProcesableError("El archivo no es un PDF ni una planilla ODS")

    def _desde_ods(self, contenido: bytes) -> TransferenciaExtraida:
        resultado = parsear_planilla(self._leer_hojas(contenido))
        if not resultado.expedientes:
            raise OdsNoProcesableError(SIN_LISTADO)
        return resultado

    def _desde_pdf(self, contenido: bytes) -> TransferenciaExtraida:
        cantidad = self._contar_paginas(contenido)
        if cantidad == 0:
            raise PdfNoProcesableError("El PDF no tiene páginas")
        if cantidad > self._max_paginas:
            raise PdfNoProcesableError(
                f"El PDF tiene {cantidad} páginas; se admiten hasta {self._max_paginas}"
            )

        paginas = self._leer_palabras(contenido)
        escaneadas = [
            numero
            for numero, palabras in enumerate(paginas, start=1)
            if sum(len(palabra.texto) for palabra in palabras) < MIN_CARACTERES_TEXTO
        ]
        if escaneadas:
            logger.info("OCR en %s de %s paginas", len(escaneadas), cantidad)
            for numero, palabras in self._ocr(contenido, escaneadas).items():
                paginas[numero - 1] = palabras

        resultado = parsear_relacionado(paginas, "ocr" if escaneadas else "texto")
        if not resultado.expedientes:
            raise PdfNoProcesableError(SIN_LISTADO)
        return resultado
