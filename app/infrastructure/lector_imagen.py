"""Lectura de la foto (o el escaneo) de un formulario en papel.

Una foto puede estar girada, inclinada y con sombras. La tabla del formulario sirve de
referencia: sus bordes dicen como enderezar la hoja y sus lineas, donde esta cada
celda. Cada celda se lee por separado, asi los encabezados y los datos de varios
renglones no se mezclan con los de las columnas vecinas.
"""

import io
import logging
import os
import re
import statistics
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import cv2
import numpy as np
import pytesseract
from PIL import Image, ImageOps

from app.application.parsers.relacionado import agrupar_celdas, agrupar_lineas
from app.domain.errors import ImagenNoProcesableError, OcrNoDisponibleError
from app.domain.palabra import Palabra
from app.domain.planilla import FilaPlanilla
from app.infrastructure.lector_posicion import datos_leidos, leer_por_posicion
from app.infrastructure.ocr import ocr_disponible

logger = logging.getLogger(__name__)

_FORMATOS = ("JPEG", "PNG")
# Una foto de celular tiene entre 12 y 50 megapixeles
MAX_PIXELES = 60_000_000
# La hoja se lleva a este ancho: en las fotos comprimidas las letras miden 15 pixeles y
# Tesseract necesita el doble
_ANCHO = 3600
_MIN_COLUMNAS = 3
_MIN_CONFIANZA_TEXTO = 0.5
_CONFIANZA_DUDOSA = 0.5
_ESCALAS_DE_LECTURA = (0.75, 0.6)
_MIN_AREA_CELDA = _ANCHO * 0.015 * _ANCHO * 0.008

_CELDA = "--psm 6"
_NUMEROS = "--psm 7 -c tessedit_char_whitelist=0123456789-/"
_TEXTO_SUELTO = "--psm 11"


@dataclass(frozen=True)
class _Celda:
    x: int
    y: int
    ancho: int
    alto: int
    # Numero de la celda en la mascara de huecos; 0 si la celda no se detecto
    hueco: int = 0

    @property
    def centro_x(self) -> float:
        return self.x + self.ancho / 2

    @property
    def centro_y(self) -> float:
        return self.y + self.alto / 2


def es_imagen(contenido: bytes) -> bool:
    return contenido.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"))


def leer_foto(contenido: bytes, *, idioma: str) -> list[FilaPlanilla]:
    """Filas de una foto: las de la tabla, una celda por columna, y el texto de afuera."""
    try:
        with Image.open(io.BytesIO(contenido), formats=_FORMATOS) as imagen:
            if imagen.width * imagen.height > MAX_PIXELES:
                raise ImagenNoProcesableError("La foto tiene demasiada resolución")
            derecha = ImageOps.exif_transpose(imagen).convert("L")
    except ImagenNoProcesableError:
        raise
    except Exception as error:  # Pillow lanza distintas excepciones segun el defecto
        logger.info("Imagen no legible: %s", type(error).__name__)
        raise ImagenNoProcesableError("La foto está dañada o no es una imagen válida") from error
    return leer_hoja(derecha, idioma=idioma)


def leer_hoja(imagen: Image.Image, *, idioma: str) -> list[FilaPlanilla]:
    if not ocr_disponible():
        raise OcrNoDisponibleError("Tesseract no está instalado")
    try:
        return _leer(np.asarray(imagen.convert("L")), idioma)
    except pytesseract.TesseractError as error:
        logger.error("Tesseract fallo en una foto: %s", error.status)
        raise OcrNoDisponibleError("Falló el OCR de la foto") from error


def _leer(gris: np.ndarray, idioma: str) -> list[FilaPlanilla]:
    """Lee la hoja de dos maneras a la vez y se queda con la que encuentra mas datos."""
    enderezada, original = _enderezar(gris), _escalar(gris)
    # Si las lineas no se ven bien, enderezar puede deformar la hoja: el giro se busca antes
    giro = _giro(original, idioma)
    with ThreadPoolExecutor(max_workers=2) as pool:
        celdas = pool.submit(_leer_por_celdas, np.rot90(enderezada, giro).copy(), idioma)
        posicion = pool.submit(
            lambda: leer_por_posicion(
                _normalizar_fondo(np.rot90(original, giro).copy()),
                lambda recorte, config: _ocr(recorte, idioma, config),
                os.cpu_count() or 1,
            )
        )
        por_celdas, por_posicion = celdas.result(), posicion.result()
    # Ante la misma cantidad de datos se prefiere la lectura por celdas, que separa mejor
    # el texto de varios renglones
    mejor = max(por_celdas, por_posicion, key=datos_leidos)
    return [
        FilaPlanilla(numero, celdas, confianzas)
        for numero, (celdas, confianzas) in enumerate(mejor, start=1)
        if any(celdas)
    ]


def _leer_por_celdas(gris: np.ndarray, idioma: str) -> list[tuple[list[str], list[float]]]:
    """gris: la hoja enderezada y derecha."""
    tabla, huecos = _celdas_de_la_tabla(gris)
    limpia = _normalizar_fondo(gris)
    cuadro, huecos_cuadro = [], huecos

    if tabla:
        arriba = min(c.y for fila in tabla for c in fila)
        abajo = max(c.y + c.alto for fila in tabla for c in fila)
        cuadro, huecos_cuadro = _cuadro_de_cabecera(gris[:arriba])
    else:
        arriba = abajo = gris.shape[0]

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 1) as pool:
        antes = pool.submit(_texto_suelto, _sin_lineas(limpia[:arriba], cuadro), idioma)
        despues = pool.submit(_texto_suelto, limpia[abajo:], idioma)
        leidas = [
            [pool.submit(_leer_celda, _recorte(limpia, celda, mascara), idioma) for celda in fila]
            for filas_de_celdas, mascara in ((cuadro, huecos_cuadro), (tabla, huecos))
            for fila in filas_de_celdas
        ]
        filas = antes.result()
        for fila in leidas:
            celdas = [celda.result() for celda in fila]
            filas.append(([texto for texto, _ in celdas], [confianza for _, confianza in celdas]))
        filas.extend(despues.result())
    return filas


# ---------------------------------------------------------------------------
# Enderezado
# ---------------------------------------------------------------------------


def _normalizar_fondo(gris: np.ndarray) -> np.ndarray:
    """Fondo blanco parejo: divide por la iluminacion de la hoja (sombras, flash)."""
    fondo = cv2.medianBlur(cv2.dilate(gris, np.ones((15, 15), np.uint8)), 51)
    return cv2.divide(gris, fondo, scale=255)


def _lineas(gris: np.ndarray, alto_minimo: int = _ANCHO // 45) -> np.ndarray:
    """Mascara con las lineas largas, horizontales y verticales (algo inclinadas o no).

    alto_minimo: de las verticales. Mas corto que una fila, y mas largo que una letra.
    """
    tinta = cv2.adaptiveThreshold(
        gris, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 8
    )
    largo = _ANCHO // 45
    horizontales = cv2.morphologyEx(tinta, cv2.MORPH_OPEN, np.ones((1, largo), np.uint8))
    verticales = cv2.morphologyEx(tinta, cv2.MORPH_OPEN, np.ones((alto_minimo, 1), np.uint8))
    # Una linea inclinada queda cortada en tramos: se vuelven a unir
    horizontales = cv2.dilate(horizontales, np.ones((3, largo // 2), np.uint8))
    verticales = cv2.dilate(verticales, np.ones((alto_minimo // 2, 3), np.uint8))
    return cv2.bitwise_or(horizontales, verticales)


def _contorno_de_la_tabla(
    lineas: np.ndarray, min_celdas: int = _MIN_COLUMNAS * 2
) -> np.ndarray | None:
    """El contorno con mas celdas adentro: el mas grande puede ser el borde de la hoja."""
    contornos, jerarquia = cv2.findContours(lineas, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    celdas: dict[int, int] = {}
    for indice, contorno in enumerate(contornos):
        padre = int(jerarquia[0][indice][3])
        if padre >= 0 and cv2.contourArea(contorno) > _MIN_AREA_CELDA:
            celdas[padre] = celdas.get(padre, 0) + 1
    if not celdas:
        return None
    tabla = max(celdas, key=celdas.get)
    if celdas[tabla] < min_celdas:  # por defecto, el encabezado y una fila
        return None
    return cv2.convexHull(contornos[tabla])


def _esquinas(contorno: np.ndarray) -> np.ndarray:
    """Esquinas del cuadrilatero: arriba izquierda, arriba derecha, abajo der., abajo izq."""
    puntos = contorno.reshape(-1, 2).astype(np.float32)
    suma, resta = puntos.sum(axis=1), puntos[:, 0] - puntos[:, 1]
    return np.array(
        [puntos[suma.argmin()], puntos[resta.argmax()], puntos[suma.argmax()], puntos[resta.argmin()]]
    )


def _escalar(gris: np.ndarray) -> np.ndarray:
    factor = _ANCHO / max(gris.shape)
    interpolacion = cv2.INTER_CUBIC if factor > 1 else cv2.INTER_AREA
    return cv2.resize(gris, None, fx=factor, fy=factor, interpolation=interpolacion)


def _enderezar(gris: np.ndarray) -> np.ndarray:
    """Corrige la inclinacion y la perspectiva para que la tabla quede rectangular."""
    gris = _escalar(gris)
    contorno = _contorno_de_la_tabla(_lineas(gris))
    if contorno is None:
        return gris
    origen = _esquinas(contorno)
    izquierda, arriba = origen.min(axis=0)
    derecha, abajo = origen.max(axis=0)
    destino = np.array(
        [[izquierda, arriba], [derecha, arriba], [derecha, abajo], [izquierda, abajo]], np.float32
    )
    alto, ancho = gris.shape
    return cv2.warpPerspective(
        gris,
        cv2.getPerspectiveTransform(origen, destino),
        (ancho, alto),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _giro(gris: np.ndarray, idioma: str) -> int:
    """Cuantos giros de 90 grados (para np.rot90) dejan derecho el texto."""
    chica = cv2.resize(_normalizar_fondo(gris), None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA)
    with ThreadPoolExecutor(max_workers=4) as pool:
        puntajes = list(
            pool.map(lambda giro: _legibilidad(np.rot90(chica, giro).copy(), idioma), range(4))
        )
    return int(np.argmax(puntajes))


def _legibilidad(gris: np.ndarray, idioma: str) -> float:
    """Cuantas letras se leen con seguridad: con el texto girado, casi ninguna."""
    return sum(
        len(palabra.texto) * palabra.confianza
        for palabra in _ocr(gris, idioma, _TEXTO_SUELTO)
        if palabra.confianza > 0.6 and re.fullmatch(r"[^\W\d_]{4,}", palabra.texto)
    )


# ---------------------------------------------------------------------------
# Tabla
# ---------------------------------------------------------------------------


def _celdas_de_la_tabla(gris: np.ndarray) -> tuple[list[list[_Celda]], np.ndarray]:
    """Celdas de la tabla por fila, todas con una celda por cada columna del encabezado.

    Devuelve tambien la mascara con los pixeles de cada celda (ver _Celda.hueco).
    """
    lineas = _lineas(gris)
    contorno = _contorno_de_la_tabla(lineas)
    if contorno is None:
        return [], lineas
    celdas, mascara = _celdas_dentro_de(contorno, lineas)
    filas = _agrupar_en_filas(celdas)
    encabezado = next((fila for fila in filas if len(fila) >= _MIN_COLUMNAS), None)
    if encabezado is None:
        return [], mascara

    tabla = [encabezado]
    # Si la hoja esta curvada las columnas se corren de a poco: cada fila se compara con
    # la ultima posicion conocida de la columna y no con el encabezado
    columnas = list(encabezado)
    for fila in filas[filas.index(encabezado) + 1 :]:
        arriba = int(statistics.median(c.y for c in fila))
        alto = int(statistics.median(c.alto for c in fila))
        # La posicion de cada celda la da su columna; si una no se detecto (una firma o
        # un sello tapan la linea), se usa el ancho de la columna y el alto de la fila
        completa = []
        for indice, columna in enumerate(columnas):
            propia = next((c for c in fila if _misma_columna(c, columna)), None)
            if propia is not None:
                columnas[indice] = propia
            completa.append(propia or _Celda(columna.x, arriba, columna.ancho, alto))
        tabla.append(completa)
    return tabla, mascara


def _cuadro_de_cabecera(gris: np.ndarray) -> tuple[list[list[_Celda]], np.ndarray]:
    """Celdas del cuadro de encima de la tabla, con el departamento y el juzgado."""
    if gris.shape[0] < 100:
        return [], gris
    lineas = _lineas(gris, alto_minimo=_ANCHO // 70)  # tiene solo dos filas bajas
    contorno = _contorno_de_la_tabla(lineas, min_celdas=2)
    if contorno is None:
        return [], lineas
    celdas, mascara = _celdas_dentro_de(contorno, lineas)
    return _agrupar_en_filas(_separar_unidas(celdas)), mascara


def _separar_unidas(celdas: list[_Celda]) -> list[_Celda]:
    """Divide las celdas que quedaron unidas porque la linea entre ellas es muy tenue,
    a la altura de las celdas de al lado."""
    resultado = []
    for celda in celdas:
        vecinas = sorted(
            (
                c
                for c in celdas
                if c.alto < celda.alto * 0.7 and celda.y < c.centro_y < celda.y + celda.alto
                and (c.x >= celda.x + celda.ancho or c.x + c.ancho <= celda.x)
            ),
            key=lambda c: c.y,
        )
        columna = [c for c in vecinas if abs(c.x - vecinas[0].x) < _ANCHO * 0.02]
        if len(columna) < 2:
            resultado.append(celda)
            continue
        cortes = [celda.y, *(c.y for c in columna[1:]), celda.y + celda.alto]
        resultado.extend(
            _Celda(celda.x, desde, celda.ancho, hasta - desde, celda.hueco)
            for desde, hasta in zip(cortes, cortes[1:])
        )
    return resultado


def _sin_lineas(gris: np.ndarray, filas: list[list[_Celda]]) -> np.ndarray:
    """La imagen sin las celdas indicadas, que se leen aparte, ni las lineas."""
    if gris.shape[0] < 40:
        return gris
    resultado = np.where(_lineas(gris) > 0, 255, gris).astype(np.uint8)
    for fila in filas:
        for c in fila:
            resultado[max(0, c.y - 8) : c.y + c.alto + 8, max(0, c.x - 8) : c.x + c.ancho + 8] = 255
    return resultado


def _celdas_dentro_de(contorno: np.ndarray, lineas: np.ndarray) -> tuple[list[_Celda], np.ndarray]:
    interior = np.zeros_like(lineas)
    cv2.fillConvexPoly(interior, contorno, 255)
    huecos = cv2.bitwise_and(cv2.bitwise_not(lineas), interior)
    cantidad, mascara, medidas, _ = cv2.connectedComponentsWithStats(huecos, connectivity=4)

    celdas = [
        _Celda(int(x), int(y), int(ancho), int(alto), numero)
        for numero, (x, y, ancho, alto, area) in enumerate(medidas[1:cantidad], start=1)
        if ancho > _ANCHO * 0.015 and alto > _ANCHO * 0.008 and area > ancho * alto * 0.5
    ]
    return celdas, mascara


def _misma_columna(celda: _Celda, columna: _Celda) -> bool:
    comun = min(celda.x + celda.ancho, columna.x + columna.ancho) - max(celda.x, columna.x)
    return comun > max(celda.ancho, columna.ancho) * 0.7


def _agrupar_en_filas(celdas: list[_Celda]) -> list[list[_Celda]]:
    filas: list[list[_Celda]] = []
    for celda in sorted(celdas, key=lambda c: c.centro_y):
        if filas:
            ultima = filas[-1]
            centro = statistics.fmean(c.centro_y for c in ultima)
            alto = statistics.median(c.alto for c in ultima)
            if abs(celda.centro_y - centro) < min(alto, celda.alto) * 0.5:
                ultima.append(celda)
                continue
        filas.append([celda])
    return [sorted(fila, key=lambda c: c.x) for fila in filas]


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------


def _recorte(gris: np.ndarray, celda: _Celda, huecos: np.ndarray) -> np.ndarray:
    zona = np.s_[celda.y : celda.y + celda.alto, celda.x : celda.x + celda.ancho]
    if not celda.hueco:
        return gris[zona]
    # Solo los pixeles de la celda: los restos de las lineas se leerian como letras
    propia = cv2.erode(
        (huecos[zona] == celda.hueco).astype(np.uint8),
        np.ones((3, 3), np.uint8),
        borderType=cv2.BORDER_CONSTANT,
        borderValue=0,
    )
    return np.where(propia == 1, gris[zona], 255).astype(np.uint8)


def _leer_celda(recorte: np.ndarray, idioma: str) -> tuple[str, float]:
    # Una celda vacia no necesita OCR (y Tesseract inventaria texto)
    if np.count_nonzero(recorte < 140) < 40:
        return "", 0.0
    chica = _reducir(recorte, _ESCALAS_DE_LECTURA[0])
    # Si no reconoce un bloque de texto, se buscan palabras sueltas
    palabras = _ocr(chica, idioma, _CELDA) or _ocr(chica, idioma, _TEXTO_SUELTO)
    texto = " ".join(p.texto for p in palabras)
    digitos = sum(c.isdigit() for c in texto)
    dudoso = False
    # IUE y numeros de archivo: leyendo solo numeros no se confunde 1 con l ni 0 con O
    if digitos >= 3 and digitos >= sum(c.isalpha() for c in texto) * 2:
        lecturas = [
            _ocr(_reducir(recorte, escala), idioma, _NUMEROS) for escala in _ESCALAS_DE_LECTURA
        ]
        textos = ["".join(p.texto for p in lectura) for lectura in lecturas]
        # Un digito mal leido puede tener mucha confianza, pero rara vez se lee igual
        # en dos tamaños: si no coinciden, el usuario tiene que mirarlo
        dudoso = not textos[0] or textos[0] != textos[1]
        if textos[0]:
            palabras, texto = lecturas[0], textos[0]
    if not palabras:
        return "", 0.0
    confianza = round(statistics.fmean(p.confianza for p in palabras), 2)
    if dudoso:
        confianza = min(confianza, _CONFIANZA_DUDOSA)
    # Manchas y sellos que se transparentan: "letras" leidas casi al azar
    if confianza < _MIN_CONFIANZA_TEXTO and not any(c.isdigit() for c in texto):
        return "", 0.0
    return texto, confianza


def _reducir(recorte: np.ndarray, escala: float) -> np.ndarray:
    chica = cv2.resize(recorte, None, fx=escala, fy=escala, interpolation=cv2.INTER_AREA)
    return cv2.copyMakeBorder(chica, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)


def _texto_suelto(gris: np.ndarray, idioma: str) -> list[tuple[list[str], list[float]]]:
    """Renglones de fuera de la tabla, separados en celdas por los espacios grandes."""
    if gris.shape[0] < 40:
        return []
    filas = []
    for linea in agrupar_lineas(_ocr(gris, idioma, _TEXTO_SUELTO)):
        celdas = agrupar_celdas(linea.palabras)
        filas.append(
            (
                [" ".join(p.texto for p in celda) for celda in celdas],
                [round(statistics.fmean(p.confianza for p in celda), 2) for celda in celdas],
            )
        )
    return filas


def _ocr(gris: np.ndarray, idioma: str, config: str) -> list[Palabra]:
    datos = pytesseract.image_to_data(
        gris, lang=idioma, config=config, output_type=pytesseract.Output.DICT
    )
    return [
        Palabra(
            texto=texto.strip(),
            x0=float(x),
            x1=float(x + ancho),
            top=float(y),
            bottom=float(y + alto),
            confianza=round(float(conf) / 100, 2),
            pagina=1,
        )
        for texto, conf, x, y, ancho, alto in zip(
            datos["text"], datos["conf"], datos["left"], datos["top"], datos["width"], datos["height"]
        )
        if float(conf) >= 0 and texto.strip()
    ]
