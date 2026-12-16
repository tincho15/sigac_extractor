from pydantic import BaseModel

from app.domain.solicitud import ExpedienteSolicitado, SolicitudExtraida
from app.domain.transferencia import Campo, ExpedienteExtraido, TransferenciaExtraida


class CampoResponse(BaseModel):
    valor: str | None
    confianza: float | None

    @classmethod
    def desde(cls, campo: Campo) -> "CampoResponse":
        return cls(valor=campo.valor, confianza=campo.confianza)


class ExpedienteResponse(BaseModel):
    iue: CampoResponse
    ficha: CampoResponse
    nro_archivo: CampoResponse
    observaciones: CampoResponse

    @classmethod
    def desde(cls, expediente: ExpedienteExtraido) -> "ExpedienteResponse":
        return cls(
            iue=CampoResponse.desde(expediente.iue),
            ficha=CampoResponse.desde(expediente.ficha),
            nro_archivo=CampoResponse.desde(expediente.nro_archivo),
            observaciones=CampoResponse.desde(expediente.observaciones),
        )


class TransferenciaResponse(BaseModel):
    """Contrato con el backend (sigac_gateway, src/services/pdf-extractor.client.js)."""

    metodo: str
    juzgado: CampoResponse
    departamento: CampoResponse
    fecha: CampoResponse
    usuario_receptor: CampoResponse
    observaciones: CampoResponse
    expedientes: list[ExpedienteResponse]

    @classmethod
    def desde(cls, transferencia: TransferenciaExtraida) -> "TransferenciaResponse":
        return cls(
            metodo=transferencia.metodo,
            juzgado=CampoResponse.desde(transferencia.juzgado),
            departamento=CampoResponse.desde(transferencia.departamento),
            fecha=CampoResponse.desde(transferencia.fecha),
            usuario_receptor=CampoResponse.desde(transferencia.usuario_receptor),
            observaciones=CampoResponse.desde(transferencia.observaciones),
            expedientes=[ExpedienteResponse.desde(e) for e in transferencia.expedientes],
        )


class ExpedienteSolicitadoResponse(BaseModel):
    iue: CampoResponse
    ficha: CampoResponse
    nro_archivo: CampoResponse
    juzgado: CampoResponse
    observaciones: CampoResponse

    @classmethod
    def desde(cls, expediente: ExpedienteSolicitado) -> "ExpedienteSolicitadoResponse":
        return cls(
            iue=CampoResponse.desde(expediente.iue),
            ficha=CampoResponse.desde(expediente.ficha),
            nro_archivo=CampoResponse.desde(expediente.nro_archivo),
            juzgado=CampoResponse.desde(expediente.juzgado),
            observaciones=CampoResponse.desde(expediente.observaciones),
        )


class SolicitudResponse(BaseModel):
    """Contrato con el backend (sigac_gateway, src/services/pdf-extractor.client.js)."""

    metodo: str
    documento: str | None
    juzgado: CampoResponse
    departamento: CampoResponse
    fecha: CampoResponse
    observaciones: CampoResponse
    expedientes: list[ExpedienteSolicitadoResponse]
    advertencias: list[str]

    @classmethod
    def desde(cls, solicitud: SolicitudExtraida) -> "SolicitudResponse":
        return cls(
            metodo=solicitud.metodo,
            documento=solicitud.documento,
            juzgado=CampoResponse.desde(solicitud.juzgado),
            departamento=CampoResponse.desde(solicitud.departamento),
            fecha=CampoResponse.desde(solicitud.fecha),
            observaciones=CampoResponse.desde(solicitud.observaciones),
            expedientes=[ExpedienteSolicitadoResponse.desde(e) for e in solicitud.expedientes],
            advertencias=solicitud.advertencias,
        )
