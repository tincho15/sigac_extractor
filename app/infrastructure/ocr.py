import logging
import os
from concurrent.futures import ThreadPoolExecutor

import pypdfium2 as pdfium
import pytesseract

from app.domain.errors import OcrNoDisponibleError, PdfNoProcesableError
from app.domain.palabra import Palabra

logger = logging.getLogger(__name__)

# Las paginas se leen en paralelo, una por nucleo. Si ademas cada Tesseract abre
# sus propios hilos (OpenMP), compiten por los mismos nucleos y todo se vuelve
# mucho mas lento: cada proceso de Tesseract usa un solo hilo
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

# psm 6: la pagina es un bloque uniforme. Conserva las filas de una tabla; las
# columnas se reconstruyen despues con la posicion de cada palabra
_CONFIG_TESSERACT = "--psm 6"


def ocr_disponible() -> bool:
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def ocr_paginas(
    contenido: bytes, numeros: list[int], *, dpi: int, idioma: str
) -> dict[int, list[Palabra]]:
    """Lee con OCR las paginas indicadas (numeradas desde 1).

    Cada pagina se procesa en paralelo: Tesseract corre como un proceso aparte,
    asi que los hilos aprovechan todos los nucleos.
    """
    if not numeros:
        return {}
    if not ocr_disponible():
        raise OcrNoDisponibleError("Tesseract no está instalado")

    try:
        documento = pdfium.PdfDocument(contenido)
    except Exception as error:
        raise PdfNoProcesableError("No se pudo leer el PDF para aplicarle OCR") from error

    try:
        # pdfium no admite hilos: las paginas se renderizan aca y solo el OCR va en paralelo
        imagenes = {
            numero: documento[numero - 1].render(scale=dpi / 72, grayscale=True).to_pil()
            for numero in numeros
        }
    finally:
        documento.close()

    trabajadores = max(1, min(len(imagenes), os.cpu_count() or 1))
    with ThreadPoolExecutor(max_workers=trabajadores) as pool:
        resultados = pool.map(
            lambda item: (item[0], _ocr_imagen(item[1], item[0], idioma)),
            imagenes.items(),
        )
        return dict(resultados)


def renderizar_paginas(contenido: bytes, *, dpi: int):
    """Cada pagina del PDF como imagen, de a una para no tenerlas todas en memoria."""
    try:
        documento = pdfium.PdfDocument(contenido)
    except Exception as error:
        raise PdfNoProcesableError("No se pudo leer el PDF para aplicarle OCR") from error
    try:
        for pagina in documento:
            yield pagina.render(scale=dpi / 72, grayscale=True).to_pil()
    finally:
        documento.close()


def _ocr_imagen(imagen, numero: int, idioma: str) -> list[Palabra]:
    try:
        datos = pytesseract.image_to_data(
            imagen,
            lang=idioma,
            config=_CONFIG_TESSERACT,
            output_type=pytesseract.Output.DICT,
        )
    except pytesseract.TesseractError as error:
        logger.error("Tesseract fallo en la pagina %s: %s", numero, error.status)
        raise OcrNoDisponibleError("Falló el OCR del PDF") from error

    palabras = []
    for texto, conf, x, y, ancho, alto in zip(
        datos["text"], datos["conf"], datos["left"], datos["top"], datos["width"], datos["height"]
    ):
        confianza = float(conf)
        # conf -1: no es una palabra (bloques, lineas vacias)
        if confianza < 0 or not texto.strip():
            continue
        palabras.append(
            Palabra(
                texto=texto.strip(),
                x0=float(x),
                x1=float(x + ancho),
                top=float(y),
                bottom=float(y + alto),
                confianza=round(confianza / 100, 2),
                pagina=numero,
            )
        )
    return palabras
