import logging
from contextlib import contextmanager

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.application.use_cases.extraer_solicitud import ExtraerSolicitud
from app.application.use_cases.extraer_transferencia import ExtraerTransferencia
from app.config import Settings, get_settings
from app.domain.errors import ArchivoNoProcesableError, OcrNoDisponibleError
from app.presentation.dependencies import (
    get_extraer_solicitud,
    get_extraer_transferencia,
    verificar_token,
)
from app.presentation.schemas.extraccion import SolicitudResponse, TransferenciaResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/extracciones", dependencies=[Depends(verificar_token)])


# Funcion sincronica: FastAPI la corre en un hilo aparte, asi la lectura y el OCR
# (que llevan segundos) no bloquean al resto de los pedidos
@router.post("/transferencia", response_model=TransferenciaResponse)
def extraer_transferencia(
    archivo: UploadFile | None = File(default=None),
    settings: Settings = Depends(get_settings),
    use_case: ExtraerTransferencia = Depends(get_extraer_transferencia),
) -> TransferenciaResponse:
    if archivo is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Debe enviarse el PDF o la planilla ODS en el campo "archivo"',
        )

    contenido = _leer(archivo, settings)
    with _errores_http():
        resultado = use_case.execute(contenido)

    # Nunca se loguea el contenido: solo cuanto se encontro
    logger.info(
        "Relacionado procesado: metodo=%s expedientes=%s",
        resultado.metodo,
        len(resultado.expedientes),
    )
    return TransferenciaResponse.desde(resultado)


@router.post("/solicitud", response_model=SolicitudResponse)
def extraer_solicitud(
    archivos: list[UploadFile] | None = File(default=None),
    settings: Settings = Depends(get_settings),
    use_case: ExtraerSolicitud = Depends(get_extraer_solicitud),
) -> SolicitudResponse:
    if not archivos:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='Debe enviarse un PDF, un ODT o las fotos del formulario en el campo "archivos"',
        )
    if len(archivos) > settings.max_fotos:
        raise HTTPException(
            status_code=422, detail=f"Se admiten hasta {settings.max_fotos} archivos"
        )

    contenidos = [_leer(archivo, settings) for archivo in archivos]
    with _errores_http():
        resultado = use_case.execute(contenidos)

    logger.info(
        "Solicitud procesada: metodo=%s documento=%s expedientes=%s",
        resultado.metodo,
        resultado.documento,
        len(resultado.expedientes),
    )
    return SolicitudResponse.desde(resultado)


def _leer(archivo: UploadFile, settings: Settings) -> bytes:
    contenido = archivo.file.read(settings.max_bytes + 1)
    if len(contenido) > settings.max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"El archivo supera los {settings.max_bytes // (1024 * 1024)} MB",
        )
    return contenido


@contextmanager
def _errores_http():
    try:
        yield
    except ArchivoNoProcesableError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except OcrNoDisponibleError as error:
        logger.error("OCR no disponible: %s", error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El OCR no está disponible en el extractor",
        ) from error
