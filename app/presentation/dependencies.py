import hmac
import logging

from fastapi import Depends, Header, HTTPException, status

from app.application.use_cases.extraer_transferencia import ExtraerTransferencia
from app.application.use_cases.health_check import HealthCheck
from app.config import Settings, get_settings
from app.infrastructure import lector_ods, lector_pdf, ocr

logger = logging.getLogger(__name__)


def get_health_check() -> HealthCheck:
    return HealthCheck()


def get_extraer_transferencia(
    settings: Settings = Depends(get_settings),
) -> ExtraerTransferencia:
    return ExtraerTransferencia(
        contar_paginas=lector_pdf.contar_paginas,
        leer_palabras=lector_pdf.leer_palabras,
        ocr=lambda contenido, paginas: ocr.ocr_paginas(
            contenido, paginas, dpi=settings.ocr_dpi, idioma=settings.ocr_idioma
        ),
        es_ods=lector_ods.es_ods,
        leer_hojas=lector_ods.leer_hojas,
        max_paginas=settings.max_paginas,
    )


def verificar_token(
    x_internal_token: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    """Solo el backend puede pedir extracciones: comparte el secreto EXTRACTOR_TOKEN."""
    if not settings.token:
        logger.error("EXTRACTOR_TOKEN no esta configurado: se rechazan las extracciones")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El extractor no está configurado",
        )
    if not x_internal_token or not hmac.compare_digest(
        x_internal_token.encode(), settings.token.encode()
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token inválido")
