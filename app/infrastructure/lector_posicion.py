"""Lectura de la foto de un listado por la posicion del texto, sin depender de las lineas.

Complementa a lector_imagen, que necesita ver los bordes de cada celda: hay listados con
filas separadas por lineas punteadas o muy tenues, sin bordes, o cruzados por un elastico.
Los datos que importan tienen un formato propio (IUE, numero de archivo, año), asi que se
buscan en toda la hoja y se ordenan en filas por su altura y en columnas por su encabezado.

Para eso los renglones tienen que quedar horizontales: la hoja se aplana antes de leerla.
"""

import re
import statistics
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

import cv2
import numpy as np

from app.application.parsers.relacionado import (
    BORDES_SUELTOS,
    Linea,
    agrupar_celdas,
    agrupar_lineas,
    normalizar,
    parece,
)
from app.domain.palabra import Palabra

# (gris, configuracion de Tesseract) -> palabras
Ocr = Callable[[np.ndarray, str], list[Palabra]]
Fila = tuple[list[str], list[float]]

ENCABEZADO = ["Nº archivo", "Nº IUE / Nº Ficha", "Sede", "Observaciones"]

_IUE = re.compile(r"\d{1,4}-\d{1,8}/(?:19|20)\d{2}")
_NRO = re.compile(r"\d{1,5}/(?:(?:19|20)\d{2}|\d{2})")
_ANIO = re.compile(r"(?:19|20)\d{2}")
_NUMERO = re.compile(r"\d{1,5}")
_BORDES = BORDES_SUELTOS + "¡!¿?[](){}/"

_ESCALA = 0.6
# Altura de las letras, en pixeles, en cada relectura de un dato
_ALTURAS_DE_RELECTURA = (34, 28, 23)
# Mas cortos serian trazos de letras, que en una foto borrosa se tocan entre si
_LARGO_LINEA = 300
_ALTO_LINEA = 120
_TEXTO_SUELTO = "--psm 11"
_NUMEROS = "--psm 7 -c tessedit_char_whitelist=0123456789-/"
_CONFIANZA_DUDOSA = 0.5
_MIN_CONFIANZA_TEXTO = 0.6

_TITULOS = {
    "iue": ("iue",),
    "nro": ("archivo", "arch"),
    "anio": ("ano",),
    "sede": ("sede",),
    "autos": ("autos", "caratula"),
    "fojas": ("fojas", "fjs"),
    "caja": ("caja",),
    "observaciones": ("observaciones",),
}
_INICIOS_SEDE = ("jdo", "juz", "trib")
# Primeras palabras del texto que sigue a la tabla
_PIES = ("control de", "remitente responsable", "firma", "datos de la", "fecha", "pagina")


@dataclass(frozen=True)
class _Columna:
    x0: float
    x1: float


# ---------------------------------------------------------------------------
# Aplanado
# ---------------------------------------------------------------------------


def aplanar(limpia: np.ndarray) -> np.ndarray:
    """Deja horizontales los renglones y verticales las lineas de una hoja inclinada o curvada."""
    for _ in range(2):  # la segunda pasada corrige lo que quedo de la primera
        limpia = _corregir(limpia, _renglones(limpia))
    girada = _corregir(np.rot90(limpia).copy(), _segmentos(np.rot90(limpia).copy()))
    return np.rot90(girada, -1).copy()


def _renglones(limpia: np.ndarray) -> np.ndarray:
    """Pendiente de cada renglon de texto y de cada linea: x, y, pendiente y largo."""
    tinta = (limpia < 150).astype(np.uint8)
    unida = cv2.morphologyEx(tinta, cv2.MORPH_CLOSE, np.ones((3, 45), np.uint8))
    cantidad, mascara, medidas, centros = cv2.connectedComponentsWithStats(unida, connectivity=8)
    encontrados = []
    for numero in range(1, cantidad):
        x, y, ancho, alto, _ = medidas[numero]
        if ancho < 150 or alto > ancho * 0.4 or alto > 160:
            continue
        ys, xs = np.nonzero(mascara[y : y + alto, x : x + ancho] == numero)
        pendiente = np.polyfit(xs, ys, 1)[0]
        encontrados.append((centros[numero][0], centros[numero][1], pendiente, ancho))
    return np.vstack([np.array(encontrados).reshape(-1, 4), _segmentos(limpia)])


def _segmentos(limpia: np.ndarray) -> np.ndarray:
    """Pendiente de las lineas casi horizontales del formulario."""
    escala = 0.5
    chica = cv2.resize(limpia, None, fx=escala, fy=escala, interpolation=cv2.INTER_AREA)
    tinta = ((chica < 215) * 255).astype(np.uint8)
    segmentos = cv2.HoughLinesP(tinta, 1, np.pi / 720, 120, minLineLength=130, maxLineGap=6)
    encontrados = []
    for x0, y0, x1, y1 in (segmentos.reshape(-1, 4) if segmentos is not None else ()):
        ancho = abs(int(x1) - int(x0))
        if ancho > 80 and abs(int(y1) - int(y0)) < ancho * 0.35:
            pendiente = (int(y1) - int(y0)) / (int(x1) - int(x0))
            encontrados.append(
                ((x0 + x1) / 2 / escala, (y0 + y1) / 2 / escala, pendiente, ancho / escala)
            )
    return np.array(encontrados).reshape(-1, 4)


def _corregir(gris: np.ndarray, segmentos: np.ndarray) -> np.ndarray:
    if len(segmentos) < 4:
        return gris
    alto, ancho = gris.shape

    def terminos(x, y):
        x, y = x / ancho - 0.5, y / alto - 0.5
        return np.stack([np.ones_like(x), x, y, x * y, x * x, y * y], axis=-1)

    x, y, pendiente, largo = segmentos.T
    matriz, base = terminos(x, y), np.minimum(largo, 600.0)
    # Se parte de la pendiente mas comun: un elastico o la mesa no la cambian
    orden = np.argsort(pendiente)
    acumulado = np.cumsum(base[orden])
    mediana = pendiente[orden][np.searchsorted(acumulado, acumulado[-1] / 2)]
    residuo = pendiente - mediana
    # Penaliza los terminos que varian: con poca evidencia, alcanza con girar la hoja
    freno = np.diag([0.0, 1.0, 1.0, 1.0, 1.0, 1.0]) * base.sum() * 0.002
    centro = np.array([mediana, 0.0, 0.0, 0.0, 0.0, 0.0])
    coeficientes = centro
    # Al principio admite pendientes muy distintas: la hoja puede estar curvada solo arriba
    for tolerancia in np.geomspace(0.1, 0.015, 15):
        peso = base / (1 + (residuo / tolerancia) ** 2) ** 2
        ponderada = matriz * peso[:, None]
        coeficientes = np.linalg.solve(
            ponderada.T @ matriz + freno + np.eye(6) * 1e-6,
            ponderada.T @ pendiente + freno @ centro,
        )
        residuo = pendiente - matriz @ coeficientes

    ajuste = _ajuste_local(x / ancho, y / alto, residuo, base)

    # Se recorre cada renglon desde el centro de la hoja siguiendo su pendiente
    paso = 25
    columnas = np.arange(0, ancho + paso, paso, dtype=np.float64)
    medio = len(columnas) // 2
    ajuste = cv2.resize(ajuste, (len(columnas), alto), interpolation=cv2.INTER_LINEAR)
    origen = np.zeros((alto, len(columnas)))
    origen[:, medio] = np.arange(alto)
    for sentido in (1, -1):
        indice = medio
        while 0 <= indice + sentido < len(columnas):
            posicion = np.full(alto, columnas[indice])
            inclinacion = terminos(posicion, origen[:, indice]) @ coeficientes
            inclinacion += ajuste[np.clip(origen[:, indice], 0, alto - 1).astype(int), indice]
            origen[:, indice + sentido] = (
                origen[:, indice] + sentido * paso * np.clip(inclinacion, -0.4, 0.4)
            )
            indice += sentido
    xs = np.arange(ancho, dtype=np.float32)
    izquierda = (xs // paso).astype(int)
    parte = (xs % paso) / paso
    mapa_y = origen[:, izquierda] * (1 - parte) + origen[:, izquierda + 1] * parte
    mapa_x = np.broadcast_to(xs, (alto, ancho)).astype(np.float32).copy()
    return cv2.remap(
        gris, mapa_x, mapa_y.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )


def _ajuste_local(
    x: np.ndarray, y: np.ndarray, residuo: np.ndarray, peso: np.ndarray
) -> np.ndarray:
    """Lo que le falta a la pendiente general en cada zona de la hoja, segun los renglones
    cercanos: un papel doblado puede estar curvado solo en una esquina. x, y: de 0 a 1."""
    filas, columnas = 24, 12
    ajuste = np.zeros((filas, columnas), dtype=np.float32)
    creibles = np.abs(residuo) < 0.2
    x, y, residuo, peso = x[creibles], y[creibles], residuo[creibles], peso[creibles]
    if not len(x):
        return ajuste
    orden = np.argsort(residuo)
    for fila in range(filas):
        for columna in range(columnas):
            dx = (x - (columna + 0.5) / columnas) / 0.1
            dy = (y - (fila + 0.5) / filas) / 0.04
            cercania = peso * np.exp(-(dx**2 + dy**2) / 2)
            acumulado = np.cumsum(cercania[orden])
            total = acumulado[-1]
            mediana = residuo[orden][min(np.searchsorted(acumulado, total / 2), len(x) - 1)]
            # Con pocos renglones cerca, vale la pendiente general
            ajuste[fila, columna] = mediana * total / (total + 300)
    return cv2.GaussianBlur(ajuste, (3, 3), 0)


def _borrar_lineas(plana: np.ndarray) -> np.ndarray:
    """La hoja sin las lineas de la tabla, que se leerian como parte de los numeros."""
    tinta = ((plana < 215) * 255).astype(np.uint8)
    horizontales = cv2.morphologyEx(tinta, cv2.MORPH_OPEN, np.ones((1, _LARGO_LINEA), np.uint8))
    verticales = cv2.morphologyEx(tinta, cv2.MORPH_OPEN, np.ones((_ALTO_LINEA, 1), np.uint8))
    lineas = cv2.dilate(cv2.bitwise_or(horizontales, verticales), np.ones((3, 3), np.uint8))
    return np.where(lineas > 0, 255, plana).astype(np.uint8)


# ---------------------------------------------------------------------------
# Lectura
# ---------------------------------------------------------------------------


def leer_por_posicion(limpia: np.ndarray, ocr: Ocr, hilos: int) -> list[Fila]:
    """Filas de la hoja: el texto de fuera de la tabla y, si se encuentra, la tabla con
    las columnas de ENCABEZADO. limpia es la hoja derecha y con el fondo blanco."""
    plana = _borrar_lineas(aplanar(limpia))
    chica = cv2.resize(plana, None, fx=_ESCALA, fy=_ESCALA, interpolation=cv2.INTER_AREA)
    palabras = [_ampliar(p, 1 / _ESCALA) for p in ocr(chica, _TEXTO_SUELTO)]

    titulos = _buscar_encabezado(palabras)
    if titulos is None:
        return _texto(palabras)
    # Cada palabra se compara con el titulo mas cercano: pueden no estar a la misma altura
    antes, debajo = [], []
    for p in palabras:
        titulo = min(titulos.values(), key=lambda t: abs(t.centro_x - p.centro_x))
        if _alto(p) > _alto(titulo) + titulo.alto * 0.8:
            debajo.append(p)
        elif p.bottom <= titulo.top + 5:
            antes.append(p)
    fin = _fin_de_la_tabla(debajo, plana.shape[0])
    cuerpo = [p for p in debajo if _alto(p) < fin]

    tabla = _leer_tabla(plana, cuerpo, titulos, ocr, hilos)
    if not tabla:
        return _texto(palabras)
    return [
        *_fuera_de_la_tabla(antes),
        (list(ENCABEZADO), [1.0] * len(ENCABEZADO)),
        *tabla,
        *_fuera_de_la_tabla([p for p in debajo if _alto(p) >= fin]),
    ]


def datos_leidos(filas: list[Fila]) -> int:
    """Cuantos IUE y numeros de archivo bien formados hay en la tabla: sirve para elegir
    entre dos lecturas de la misma hoja."""
    # Las filas de una tabla tienen todas la misma cantidad de celdas; el texto suelto, no
    datos: Counter[int] = Counter()
    for celdas, _ in filas:
        textos = [celda.strip(_BORDES) for celda in celdas]
        hay_numero = any(_NRO.fullmatch(t) for t in textos) or any(
            _NUMERO.fullmatch(a) and _ANIO.fullmatch(b) for a, b in zip(textos, textos[1:])
        )
        if len(celdas) >= 3:
            datos[len(celdas)] += hay_numero + any(_IUE.fullmatch(t) for t in textos)
    return max(datos.values(), default=0)


def _ampliar(p: Palabra, factor: float) -> Palabra:
    return replace(
        p, x0=p.x0 * factor, x1=p.x1 * factor, top=p.top * factor, bottom=p.bottom * factor
    )


def _alto(p: Palabra) -> float:
    return (p.top + p.bottom) / 2


def _dato(p: Palabra) -> str:
    return p.texto.strip(_BORDES)


def _texto(palabras: list[Palabra]) -> list[Fila]:
    return [
        (
            [" ".join(p.texto for p in celda) for celda in celdas],
            [round(statistics.fmean(p.confianza for p in celda), 2) for celda in celdas],
        )
        for linea in agrupar_lineas(palabras)
        if (celdas := agrupar_celdas(linea.palabras))
    ]


def _fuera_de_la_tabla(palabras: list[Palabra]) -> list[Fila]:
    """Con otra cantidad de celdas que la tabla, para que no parezca una fila suya."""
    return [
        ([*celdas, ""], [*confianzas, 0.0]) if len(celdas) == len(ENCABEZADO) else (celdas, confianzas)
        for celdas, confianzas in _texto(palabras)
    ]


def _buscar_encabezado(palabras: list[Palabra]) -> dict[str, Palabra] | None:
    """Los titulos de las columnas: la franja de la hoja donde hay mas de ellos."""
    titulos = []
    for p in palabras:
        # "archivo|Año": la linea entre dos columnas se leyo como una letra
        for parte in re.split(r"[|\[\]]", p.texto):
            for trozo in normalizar(parte).split():
                clave = next(
                    (c for c, nombres in _TITULOS.items() if any(parece(trozo, n) for n in nombres)),
                    None,
                )
                if clave:
                    titulos.append((clave, p))
    mejor: dict[str, Palabra] = {}
    for _, referencia in titulos:
        franja: dict[str, Palabra] = {}
        for clave, p in titulos:
            if 0 <= _alto(p) - _alto(referencia) < max(90, referencia.alto * 3):
                franja.setdefault(clave, p)
        if len(franja) > len(mejor):
            mejor = franja
    minimo = 2 if "autos" in mejor else 3
    if len(mejor) >= minimo and ("iue" in mejor or "nro" in mejor):
        return mejor
    return _encabezado_por_datos(palabras)


def _encabezado_por_datos(palabras: list[Palabra]) -> dict[str, Palabra] | None:
    """Con los titulos ilegibles, las columnas se ubican por la primera fila que tenga un
    IUE y un numero de archivo: se supone un titulo encima del primer dato de cada una."""
    numeros = [p for p in palabras if _NRO.fullmatch(_dato(p))]
    iues = sorted((p for p in palabras if _IUE.fullmatch(_dato(p))), key=_alto)
    for iue in iues:
        nro = next((p for p in numeros if abs(_alto(p) - _alto(iue)) < iue.alto), None)
        if nro is None:
            continue
        primero = min(
            [p for p in iues if abs(p.centro_x - iue.centro_x) < iue.alto * 3]
            + [p for p in numeros if abs(p.centro_x - nro.centro_x) < nro.alto * 3],
            key=_alto,
        )
        arriba, abajo = primero.top - 2 * primero.alto, primero.bottom - 2 * primero.alto
        return {c: replace(p, top=arriba, bottom=abajo) for c, p in (("iue", iue), ("nro", nro))}
    return None


def _fin_de_la_tabla(debajo: list[Palabra], alto: int) -> float:
    for linea in agrupar_lineas(debajo):
        for celda in agrupar_celdas(linea.palabras):
            if normalizar(" ".join(p.texto for p in celda)).startswith(_PIES):
                return linea.top - 5
    return alto


# ---------------------------------------------------------------------------
# Tabla
# ---------------------------------------------------------------------------


def _columna(cuerpo: list[Palabra], patron: re.Pattern, desde: float, hasta: float) -> list[Palabra]:
    """Palabras con ese formato que estan una debajo de la otra."""
    candidatas = [p for p in cuerpo if patron.fullmatch(_dato(p)) and desde <= p.centro_x <= hasta]
    if not candidatas:
        return []
    ancho = max(p.x1 - p.x0 for p in candidatas)
    # La que tiene mas compañeras alineadas define la columna
    eje = max(
        candidatas,
        key=lambda p: sum(abs(p.centro_x - otra.centro_x) < ancho for otra in candidatas),
    )
    return [p for p in candidatas if abs(p.centro_x - eje.centro_x) < ancho]


def _leer_tabla(
    plana: np.ndarray, cuerpo: list[Palabra], titulos: dict[str, Palabra], ocr: Ocr, hilos: int
) -> list[Fila]:
    limite = min(
        (titulos[c].x0 for c in ("autos", "fojas", "caja", "observaciones") if c in titulos),
        default=plana.shape[1],
    )
    # El texto de la caratula esta alineado a la izquierda o centrado bajo su titulo
    if iue := titulos.get("iue"):
        limite = max(limite, iue.x1 + 60)
    iues = _columna(cuerpo, _IUE, 0, limite)
    numeros = _columna(cuerpo, _NRO, 0, limite)
    # El numero y el año pueden estar en columnas separadas, aunque no se lea el titulo "Año"
    anios = _columna(cuerpo, _ANIO, 0, limite)
    sueltos: list[Palabra] = []
    if "anio" not in titulos and len(anios) <= len(numeros):
        anios = []
    if anios:
        numeros = []
        eje = min(p.x0 for p in anios)
        sueltos = _columna(cuerpo, _NUMERO, 0, eje)

    encontrados = [*iues, *numeros, *anios, *sueltos]
    if not encontrados:
        return []
    alto_letra = statistics.median(p.alto for p in encontrados)
    columnas = {
        nombre: _Columna(
            min(p.x0 for p in palabras) - alto_letra * 0.6,
            max(p.x1 for p in palabras) + alto_letra * 0.6,
        )
        for nombre, palabras in (
            ("iue", iues), ("nro", numeros), ("anio", anios), ("suelto", sueltos)
        )
        if palabras
    }
    # Un dato mal leido tambien indica que hay una fila: al releerlo se corrige o se descarta
    dudosos = [
        p
        for p in cuerpo
        if sum(c.isdigit() for c in p.texto) >= 3
        and any(columnas[c].x0 <= p.centro_x <= columnas[c].x1 for c in ("iue", "nro") if c in columnas)
    ]
    if "nro" in columnas:
        borde = columnas["nro"].x1
        dudosos += [
            p
            for p in cuerpo
            if normalizar(p.texto).startswith(_INICIOS_SEDE) and abs(p.x0 - borde) < alto_letra * 3
        ]
    filas = _agrupar_por_altura([*iues, *numeros, *anios, *dudosos], alto_letra)

    patrones = {"iue": _IUE, "nro": _NRO, "anio": _ANIO, "suelto": _NUMERO}
    with ThreadPoolExecutor(max_workers=hilos) as pool:
        leidas = [
            {
                nombre: pool.submit(
                    _leer_dato, plana, cuerpo, columna, y, alto_letra, patrones[nombre], ocr
                )
                for nombre, columna in columnas.items()
            }
            for y in filas
        ]
        datos = [{nombre: futuro.result() for nombre, futuro in fila.items()} for fila in leidas]

    filas, datos = _unir_filas(filas, datos, alto_letra)
    sedes = _leer_sedes(cuerpo, filas, columnas, titulos, alto_letra)
    notas = _leer_observaciones(cuerpo, filas, titulos)
    vacio = ("", 0.0)
    tabla = []
    for indice, dato in enumerate(datos):
        numero = dato.get("nro", vacio)
        if "anio" in columnas:
            suelto, anio = dato.get("suelto", vacio), dato["anio"]
            if suelto[0]:
                texto = f"{suelto[0]}/{anio[0]}" if anio[0] else suelto[0]
                confianza = min(suelto[1], anio[1]) if anio[0] else _CONFIANZA_DUDOSA
                numero = (texto, confianza)
        celdas = [numero, dato.get("iue", vacio), sedes[indice], notas[indice]]
        if celdas[0][0] or celdas[1][0]:
            tabla.append(([texto for texto, _ in celdas], [c for _, c in celdas]))
    return tabla


def _agrupar_por_altura(palabras: list[Palabra], alto_letra: float) -> list[float]:
    """Altura de cada fila de la tabla."""
    grupos: list[list[float]] = []
    for y in sorted(_alto(p) for p in palabras):
        if grupos and y - statistics.fmean(grupos[-1]) < alto_letra * 0.9:
            grupos[-1].append(y)
        else:
            grupos.append([y])
    return [statistics.fmean(grupo) for grupo in grupos]


def _unir_filas(
    filas: list[float], datos: list[dict[str, tuple[str, float]]], alto_letra: float
) -> tuple[list[float], list[dict[str, tuple[str, float]]]]:
    """Une las filas muy cercanas que se completan entre si: en una celda alta, el numero
    puede estar arriba y el IUE al medio."""
    if len(filas) < 2:
        return filas, datos
    separacion = statistics.median(b - a for a, b in zip(filas, filas[1:]))
    cerca = min(alto_letra * 2.5, separacion * 0.6)
    unidas, resultado = [filas[0]], [datos[0]]
    for y, dato in zip(filas[1:], datos[1:]):
        repetidos = any(
            texto and resultado[-1][nombre][0] not in ("", texto) for nombre, (texto, _) in dato.items()
        )
        if y - unidas[-1] < cerca and not repetidos:
            resultado[-1] = {
                nombre: max(resultado[-1][nombre], leido, key=lambda d: (bool(d[0]), d[1]))
                for nombre, leido in dato.items()
            }
        else:
            unidas.append(y)
            resultado.append(dato)
    return unidas, resultado


def _leer_dato(
    plana: np.ndarray,
    cuerpo: list[Palabra],
    columna: _Columna,
    y: float,
    alto_letra: float,
    patron: re.Pattern,
    ocr: Ocr,
) -> tuple[str, float]:
    """El dato de una fila y columna, leido varias veces: un digito equivocado puede tener
    mucha confianza, pero rara vez se repite al leerlo en otro tamaño."""
    # La celda puede estar centrada en la fila o arriba de ella
    propias = [
        p
        for p in cuerpo
        if columna.x0 <= p.centro_x <= columna.x1 and abs(_alto(p) - y) < alto_letra * 1.1
    ]
    propia = min(propias, key=lambda p: abs(_alto(p) - y), default=None)
    centro = _alto(propia) if propia else y
    margen = alto_letra * (0.95 if propia else 1.2)
    x0, x1 = columna.x0, columna.x1
    if propia and patron.fullmatch(_dato(propia)):
        x0, x1 = propia.x0 - alto_letra * 0.5, propia.x1 + alto_letra * 0.5
    recorte = _sin_bordes(
        plana[max(0, int(centro - margen)) : int(centro + margen), max(0, int(x0)) : int(x1)],
        alto_letra,
    )
    lecturas = [(_dato(propia), propia.confianza)] if propia else []
    if recorte.size and np.count_nonzero(recorte < 140) >= 40:
        for altura in _ALTURAS_DE_RELECTURA:
            escala = altura / alto_letra
            metodo = cv2.INTER_AREA if escala < 1 else cv2.INTER_CUBIC
            chica = cv2.resize(recorte, None, fx=escala, fy=escala, interpolation=metodo)
            chica = cv2.copyMakeBorder(chica, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
            if leidas := ocr(chica, _NUMEROS):
                lecturas.append(
                    (
                        "".join(p.texto for p in leidas).strip(_BORDES),
                        statistics.fmean(p.confianza for p in leidas),
                    )
                )
    validas = [(texto, c) for texto, c in lecturas if patron.fullmatch(texto)]
    if not validas:
        return "", 0.0
    texto, votos = Counter(texto for texto, _ in validas).most_common(1)[0]
    confianza = max(c for t, c in validas if t == texto)
    # Hace falta que coincida la mayoria de las lecturas; si no, lo tiene que mirar el usuario
    if votos < 2 or votos * 2 <= len(validas):
        confianza = min(confianza, _CONFIANZA_DUDOSA)
    return texto, round(confianza, 2)


def _sin_bordes(recorte: np.ndarray, alto_letra: float) -> np.ndarray:
    """Quita el borde de la celda que haya quedado en el recorte: se leeria como un 1."""
    if not recorte.size:
        return recorte
    tinta = (recorte < 200).astype(np.uint8)
    cantidad, mascara, medidas, _ = cv2.connectedComponentsWithStats(tinta, connectivity=8)
    limpio = recorte.copy()
    for numero in range(1, cantidad):
        _, _, ancho, alto, _ = medidas[numero]
        if alto >= recorte.shape[0] * 0.85 and ancho < alto_letra * 0.6:
            limpio[mascara == numero] = 255
    return limpio


def _leer_sedes(
    cuerpo: list[Palabra],
    filas: list[float],
    columnas: dict[str, _Columna],
    titulos: dict[str, Palabra],
    alto_letra: float,
) -> list[tuple[str, float]]:
    """El juzgado de cada fila, en los listados que lo tienen a la derecha del numero."""
    if "nro" not in columnas:
        return [("", 0.0)] * len(filas)
    desde = columnas["nro"].x1 - alto_letra * 0.8
    hasta = titulos["autos"].x0 - alto_letra * 0.5 if "autos" in titulos else float("inf")
    sedes = []
    for y in filas:
        propias: list[Palabra] = []
        for p in sorted(cuerpo, key=lambda p: p.x0):
            if not desde <= p.x0 < hasta or abs(_alto(p) - y) >= alto_letra * 0.8:
                continue
            if not normalizar(p.texto).startswith(_INICIOS_SEDE) and not propias:
                break
            if propias and p.x0 - propias[-1].x1 > alto_letra * 1.5:
                break  # empieza la columna siguiente
            propias.append(p)
        confianza = statistics.fmean(p.confianza for p in propias) if propias else 0.0
        sedes.append((" ".join(p.texto for p in propias), round(confianza, 2)))
    return sedes


def _leer_observaciones(
    cuerpo: list[Palabra], filas: list[float], titulos: dict[str, Palabra]
) -> list[tuple[str, float]]:
    vacias = [("", 0.0)] * len(filas)
    if (titulo := titulos.get("observaciones")) is None:
        return vacias
    por_fila: list[list[Palabra]] = [[] for _ in filas]
    for p in cuerpo:
        if p.x0 >= titulo.x0 - titulo.alto and p.confianza >= _MIN_CONFIANZA_TEXTO:
            cercana = min(range(len(filas)), key=lambda i: abs(filas[i] - _alto(p)))
            if abs(filas[cercana] - _alto(p)) < p.alto * 4:
                por_fila[cercana].append(p)
    notas = []
    for palabras in por_fila:
        lineas: list[Linea] = agrupar_lineas(palabras)
        texto = " ".join(linea.texto for linea in lineas)
        # Los sellos y las anotaciones a mano se leen como letras sueltas
        if not re.search(r"[^\W\d_]{3,}|\d{2,}", texto):
            notas.append(("", 0.0))
            continue
        notas.append((texto, round(statistics.fmean(p.confianza for p in palabras), 2)))
    return notas
