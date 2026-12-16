from dataclasses import dataclass, field

from app.domain.transferencia import Campo

# Que documento es, segun su titulo. El backend decide el tipo de solicitud
REINTEGRO = "reintegro"
TRANSFERENCIA = "transferencia"
DESARCHIVO = "desarchivo"
PEDIDO_SALA = "pedido_sala"


@dataclass(frozen=True)
class ExpedienteSolicitado:
    iue: Campo = field(default_factory=Campo.vacio)
    ficha: Campo = field(default_factory=Campo.vacio)
    nro_archivo: Campo = field(default_factory=Campo.vacio)
    # Solo si el documento lo indica en cada fila (Reporte Pedido a Sala)
    juzgado: Campo = field(default_factory=Campo.vacio)
    observaciones: Campo = field(default_factory=Campo.vacio)


@dataclass(frozen=True)
class SolicitudExtraida:
    """Lo que se leyo de una solicitud de archivo o desarchivo, tal cual.

    Normalizar los datos y validarlos contra la base es tarea del backend.
    """

    # "odt", "texto" (capa de texto de un PDF) u "ocr" (fotos y paginas escaneadas)
    metodo: str
    # REINTEGRO, TRANSFERENCIA, DESARCHIVO, PEDIDO_SALA o None si no se reconocio
    documento: str | None
    expedientes: list[ExpedienteSolicitado]
    juzgado: Campo = field(default_factory=Campo.vacio)
    departamento: Campo = field(default_factory=Campo.vacio)
    fecha: Campo = field(default_factory=Campo.vacio)
    observaciones: Campo = field(default_factory=Campo.vacio)
    advertencias: list[str] = field(default_factory=list)
