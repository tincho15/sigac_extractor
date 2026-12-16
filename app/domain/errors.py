class ArchivoNoProcesableError(Exception):
    """El archivo no se puede leer o no tiene el formato esperado."""


class PdfNoProcesableError(ArchivoNoProcesableError):
    """El PDF no se puede leer o no tiene un listado de expedientes."""


class OdsNoProcesableError(ArchivoNoProcesableError):
    """La planilla ODS no se puede leer o no tiene un listado de expedientes."""


class OdtNoProcesableError(ArchivoNoProcesableError):
    """El documento ODT no se puede leer o no tiene un listado de expedientes."""


class ImagenNoProcesableError(ArchivoNoProcesableError):
    """La foto no se puede leer."""


class OcrNoDisponibleError(Exception):
    """Hace falta OCR y Tesseract no esta instalado o fallo."""
