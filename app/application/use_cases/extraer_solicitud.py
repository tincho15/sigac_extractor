import logging
from collections.abc import Callable

from app.application.parsers.formulario import parsear_formulario, tipo_de_documento
from app.application.parsers.pedido_sala import es_pedido_sala, parsear_pedido_sala
from app.application.parsers.relacionado import agrupar_lineas, parsear_relacionado
from app.application.use_cases.extraer_transferencia import MIN_CARACTERES_TEXTO, PDF_MAGIC
from app.domain.errors import ArchivoNoProcesableError, PdfNoProcesableError
from app.domain.palabra import Palabra
from app.domain.planilla import FilaPlanilla
from app.domain.solicitud import ExpedienteSolicitado, SolicitudExtraida

logger = logging.getLogger(__name__)

SIN_LISTADO = (
    "No se encontró el listado de expedientes. Verifique que sea una solicitud de archivo "
    "o desarchivo legible"
)
# Las columnas del Reporte Pedido a Sala estan casi pegadas: con la separacion habitual
# (3 puntos) se unirian palabras de columnas distintas
SEPARACION_PEDIDO_SALA = 1


class ExtraerSolicitud:
    """Extrae los datos de una solicitud de archivo o desarchivo.

    Puede ser un oficio ODT, un PDF (el Reporte Pedido a Sala o un formulario) o las
    fotos de un formulario en papel, una por hoja. El formato se reconoce por el
    contenido de los archivos.
    """

    def __init__(
        self,
        *,
        contar_paginas: Callable[[bytes], int],
        leer_palabras: Callable[..., list[list[Palabra]]],
        leer_paginas_escaneadas: Callable[[bytes], list[list[FilaPlanilla]]],
        es_odt: Callable[[bytes], bool],
        leer_odt: Callable[[bytes], list[FilaPlanilla]],
        es_imagen: Callable[[bytes], bool],
        leer_foto: Callable[[bytes], list[FilaPlanilla]],
        max_paginas: int,
        max_fotos: int,
    ) -> None:
        self._contar_paginas = contar_paginas
        self._leer_palabras = leer_palabras
        self._leer_paginas_escaneadas = leer_paginas_escaneadas
        self._es_odt = es_odt
        self._leer_odt = leer_odt
        self._es_imagen = es_imagen
        self._leer_foto = leer_foto
        self._max_paginas = max_paginas
        self._max_fotos = max_fotos

    def execute(self, contenidos: list[bytes]) -> SolicitudExtraida:
        resultado = self._extraer(contenidos)
        if not resultado.expedientes:
            raise ArchivoNoProcesableError(SIN_LISTADO)
        return resultado

    def _extraer(self, contenidos: list[bytes]) -> SolicitudExtraida:
        if all(self._es_imagen(contenido) for contenido in contenidos):
            return parsear_formulario([self._leer_foto(c) for c in contenidos], "ocr")
        if len(contenidos) > 1:
            raise ArchivoNoProcesableError("Solo se admiten varios archivos si todos son fotos")

        contenido = contenidos[0]
        if contenido.startswith(PDF_MAGIC):
            return self._desde_pdf(contenido)
        if self._es_odt(contenido):
            return parsear_formulario([self._leer_odt(contenido)], "odt")
        raise ArchivoNoProcesableError("El archivo no es un PDF, un documento ODT ni una foto")

    def _desde_pdf(self, contenido: bytes) -> SolicitudExtraida:
        cantidad = self._contar_paginas(contenido)
        if cantidad == 0:
            raise PdfNoProcesableError("El PDF no tiene páginas")
        if cantidad > self._max_paginas:
            raise PdfNoProcesableError(
                f"El PDF tiene {cantidad} páginas; se admiten hasta {self._max_paginas}"
            )

        paginas = self._leer_palabras(contenido)
        if es_pedido_sala(paginas):
            return parsear_pedido_sala(self._leer_palabras(contenido, SEPARACION_PEDIDO_SALA))

        digital = all(
            sum(len(palabra.texto) for palabra in palabras) >= MIN_CARACTERES_TEXTO
            for palabras in paginas
        )
        if digital and (resultado := _desde_texto(paginas)).expedientes:
            return resultado

        # Escaneado, o con una tabla que no se entiende sin ver sus lineas
        if cantidad > self._max_fotos:
            raise PdfNoProcesableError(
                f"El PDF escaneado tiene {cantidad} páginas; se admiten hasta {self._max_fotos}"
            )
        logger.info("OCR en %s paginas", cantidad)
        return parsear_formulario(self._leer_paginas_escaneadas(contenido), "ocr")


def _desde_texto(paginas: list[list[Palabra]]) -> SolicitudExtraida:
    leido = parsear_relacionado(paginas, "texto")
    lineas = [linea.texto for palabras in paginas for linea in agrupar_lineas(palabras)]
    return SolicitudExtraida(
        metodo="texto",
        documento=tipo_de_documento(
            [FilaPlanilla(numero, [texto]) for numero, texto in enumerate(lineas, start=1)]
        ),
        expedientes=[
            ExpedienteSolicitado(
                iue=e.iue, ficha=e.ficha, nro_archivo=e.nro_archivo, observaciones=e.observaciones
            )
            for e in leido.expedientes
        ],
        juzgado=leido.juzgado,
        departamento=leido.departamento,
        fecha=leido.fecha,
        observaciones=leido.observaciones,
    )
