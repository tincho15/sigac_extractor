from dataclasses import dataclass, field


@dataclass(frozen=True)
class Campo:
    """Un dato leido del archivo y la confianza de esa lectura (entre 0 y 1)."""

    valor: str | None = None
    confianza: float | None = None

    @staticmethod
    def vacio() -> "Campo":
        return Campo()


@dataclass(frozen=True)
class ExpedienteExtraido:
    iue: Campo = field(default_factory=Campo.vacio)
    ficha: Campo = field(default_factory=Campo.vacio)
    nro_archivo: Campo = field(default_factory=Campo.vacio)
    observaciones: Campo = field(default_factory=Campo.vacio)


@dataclass(frozen=True)
class TransferenciaExtraida:
    """Lo que se leyo de un relacionado de transferencia, tal cual.

    Normalizar los datos y validarlos contra la base es tarea del backend.
    """

    # "texto" si todo salio de la capa de texto del PDF, "ocr" si alguna pagina se
    # escaneo, "ods" si se leyo de una planilla
    metodo: str
    juzgado: Campo
    fecha: Campo
    usuario_receptor: Campo
    observaciones: Campo
    expedientes: list[ExpedienteExtraido]
    # Ayuda a identificar el juzgado cuando su nombre no dice la ciudad ("1er TURNO")
    departamento: Campo = field(default_factory=Campo.vacio)
