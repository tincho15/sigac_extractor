from dataclasses import dataclass


@dataclass(frozen=True)
class Palabra:
    """Una palabra leida del PDF, con su posicion en la pagina.

    Las coordenadas estan en las unidades de la fuente (puntos si viene de la capa
    de texto, pixeles si viene del OCR): el parser solo las compara entre si.
    """

    texto: str
    x0: float
    x1: float
    top: float
    bottom: float
    # Entre 0 y 1. La capa de texto del PDF es exacta (1.0); el OCR informa la suya
    confianza: float
    pagina: int

    @property
    def centro_x(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def alto(self) -> float:
        return self.bottom - self.top
