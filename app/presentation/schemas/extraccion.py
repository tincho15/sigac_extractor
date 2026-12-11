from pydantic import BaseModel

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
