class PdfNoProcesableError(Exception):
    """El PDF no se puede leer o no tiene el formato de un relacionado de transferencia."""


class OcrNoDisponibleError(Exception):
    """Hace falta OCR y Tesseract no esta instalado o fallo."""
