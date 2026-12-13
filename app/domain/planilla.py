from dataclasses import dataclass


@dataclass(frozen=True)
class FilaPlanilla:
    """Una fila con datos de una planilla."""

    # Numero de fila tal como se ve en la planilla (desde 1)
    numero: int
    # Texto de cada celda, en el orden de las columnas ("" si esta vacia)
    celdas: list[str]
