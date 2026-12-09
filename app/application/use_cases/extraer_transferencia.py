import logging
from collections.abc import Callable

from app.application.parsers.relacionado import parsear_relacionado
from app.domain.errors import PdfNoProcesableError
from app.domain.palabra import Palabra
from app.domain.transferencia import TransferenciaExtraida

logger = logging.getLogger(__name__)

# Una pagina con menos caracteres que estos en su capa de texto se considera
# escaneada (a veces trae solo un numero de pagina o un sello) y se lee con OCR
MIN_CARACTERES_TEXTO = 30

LeerPalabras = Callable[[bytes], list[list[Palabra]]]
ContarPaginas = Callable[[bytes], int]
Ocr = Callable[[bytes, list[int]], dict[int, list[Palabra]]]


class ExtraerTransferencia:
    """Extrae los datos de un relacionado de transferencia en PDF.

    Usa la capa de texto del PDF cuando existe y OCR solo en las paginas que no
    la tienen (un relacionado puede mezclar paginas digitales y escaneadas).
    """

    def __init__(
        self,
        *,
        contar_paginas: ContarPaginas,
        leer_palabras: LeerPalabras,
        ocr: Ocr,
        max_paginas: int,
    ) -> None:
        self._contar_paginas = contar_paginas
        self._leer_palabras = leer_palabras
        self._ocr = ocr
        self._max_paginas = max_paginas

    def execute(self, contenido: bytes) -> TransferenciaExtraida:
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
            raise PdfNoProcesableError(
                "No se encontró el listado de expedientes. Verifique que sea un "
                "relacionado de transferencia legible"
            )
        return resultado
