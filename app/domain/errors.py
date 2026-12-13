class ArchivoNoProcesableError(Exception):
    """El archivo no se puede leer o no tiene el formato de un relacionado de transferencia."""


class PdfNoProcesableError(ArchivoNoProcesableError):
    """El PDF no se puede leer o no tiene un listado de expedientes."""


class OdsNoProcesableError(ArchivoNoProcesableError):
    """La planilla ODS no se puede leer o no tiene un listado de expedientes."""


class OcrNoDisponibleError(Exception):
    """Hace falta OCR y Tesseract no esta instalado o fallo."""
