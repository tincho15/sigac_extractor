import logging

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app.application.use_cases.extraer_transferencia import ExtraerTransferencia
from app.config import Settings, get_settings
from app.domain.errors import OcrNoDisponibleError, PdfNoProcesableError
from app.presentation.dependencies import get_extraer_transferencia, verificar_token
from app.presentation.schemas.extraccion import TransferenciaResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/extracciones", dependencies=[Depends(verificar_token)])

PDF_MAGIC = b"%PDF-"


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
            detail='Debe enviarse el PDF en el campo "archivo"',
        )

    contenido = archivo.file.read(settings.max_bytes + 1)
    if len(contenido) > settings.max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"El archivo supera los {settings.max_bytes // (1024 * 1024)} MB",
        )
    if not contenido.startswith(PDF_MAGIC):
        raise HTTPException(
            status_code=422,
            detail="El archivo no es un PDF",
        )

    try:
        resultado = use_case.execute(contenido)
    except PdfNoProcesableError as error:
        raise HTTPException(
            status_code=422, detail=str(error)
        ) from error
    except OcrNoDisponibleError as error:
        logger.error("OCR no disponible: %s", error)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El OCR no está disponible en el extractor",
        ) from error

    # Nunca se loguea el contenido: solo cuanto se encontro
    logger.info(
        "Relacionado procesado: metodo=%s expedientes=%s",
        resultado.metodo,
        len(resultado.expedientes),
    )
    return TransferenciaResponse.desde(resultado)
