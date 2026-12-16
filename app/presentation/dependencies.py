import hmac
import logging

from fastapi import Depends, Header, HTTPException, status

from app.application.use_cases.extraer_transferencia import ExtraerTransferencia
from app.application.use_cases.extraer_solicitud import ExtraerSolicitud
from app.application.use_cases.health_check import HealthCheck
from app.config import Settings, get_settings
from app.infrastructure import lector_imagen, lector_ods, lector_odt, lector_pdf, ocr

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


def get_extraer_solicitud(settings: Settings = Depends(get_settings)) -> ExtraerSolicitud:
    return ExtraerSolicitud(
        contar_paginas=lector_pdf.contar_paginas,
        leer_palabras=lector_pdf.leer_palabras,
        leer_paginas_escaneadas=lambda contenido: [
            lector_imagen.leer_hoja(imagen, idioma=settings.ocr_idioma)
            for imagen in ocr.renderizar_paginas(contenido, dpi=settings.ocr_dpi)
        ],
        es_odt=lector_odt.es_odt,
        leer_odt=lector_odt.leer_filas,
        es_imagen=lector_imagen.es_imagen,
        leer_foto=lambda contenido: lector_imagen.leer_foto(contenido, idioma=settings.ocr_idioma),
        max_paginas=settings.max_paginas,
        max_fotos=settings.max_fotos,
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
