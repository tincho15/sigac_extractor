import io
import logging
from collections.abc import Callable
from typing import TypeVar

import pdfplumber

from app.domain.errors import PdfNoProcesableError
from app.domain.palabra import Palabra

logger = logging.getLogger(__name__)

T = TypeVar("T")


def contar_paginas(contenido: bytes) -> int:
    return _con_pdf(contenido, lambda pdf: len(pdf.pages))


def leer_palabras(contenido: bytes, separacion: float = 3) -> list[list[Palabra]]:
    """Palabras de la capa de texto de cada pagina (vacia si la pagina es una imagen).

    separacion: espacio (en puntos) a partir del cual dos letras son de palabras distintas.
    """
    return _con_pdf(
        contenido,
        lambda pdf: [_palabras_de(pagina, numero, separacion) for numero, pagina in enumerate(pdf.pages, 1)],
    )


def _palabras_de(pagina, numero: int, separacion: float) -> list[Palabra]:
    return [
        Palabra(
            texto=palabra["text"],
            x0=float(palabra["x0"]),
            x1=float(palabra["x1"]),
            top=float(palabra["top"]),
            bottom=float(palabra["bottom"]),
            confianza=1.0,
            pagina=numero,
        )
        for palabra in pagina.extract_words(
            x_tolerance=separacion, keep_blank_chars=False, use_text_flow=False
        )
        if palabra["text"].strip()
    ]


# pdfplumber lee el archivo a medida que se usa: un PDF danado puede fallar al
# abrirlo o recien al recorrer sus paginas. Cualquiera de esos errores es del PDF
def _con_pdf(contenido: bytes, operacion: Callable[[pdfplumber.PDF], T]) -> T:
    try:
        with pdfplumber.open(io.BytesIO(contenido)) as pdf:
            return operacion(pdf)
    except Exception as error:  # pdfminer lanza distintas excepciones segun el defecto
        logger.info("PDF no legible: %s", type(error).__name__)
        raise PdfNoProcesableError(
            "El archivo no es un PDF válido o está protegido con contraseña"
        ) from error
