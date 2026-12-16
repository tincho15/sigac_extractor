import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    # Secreto compartido con el backend (header X-Internal-Token). Sin el, el
    # endpoint de extraccion no atiende pedidos.
    token: str
    max_bytes: int
    max_paginas: int
    ocr_idioma: str
    ocr_dpi: int
    # Fotos (o paginas escaneadas) de una misma solicitud: cada una lleva unos segundos
    max_fotos: int = 10


def _entero(nombre: str, por_defecto: int) -> int:
    valor = os.environ.get(nombre, "").strip()
    return int(valor) if valor else por_defecto


@lru_cache
def get_settings() -> Settings:
    return Settings(
        token=os.environ.get("EXTRACTOR_TOKEN", "").strip(),
        max_bytes=_entero("EXTRACTOR_MAX_MB", 15) * 1024 * 1024,
        max_paginas=_entero("EXTRACTOR_MAX_PAGINAS", 100),
        ocr_idioma=os.environ.get("EXTRACTOR_OCR_IDIOMA", "spa").strip() or "spa",
        ocr_dpi=_entero("EXTRACTOR_OCR_DPI", 300),
        max_fotos=_entero("EXTRACTOR_MAX_FOTOS", 10),
    )
