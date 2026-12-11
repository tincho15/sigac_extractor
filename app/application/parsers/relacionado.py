"""Lectura de un relacionado de transferencia a partir de sus palabras.

Un relacionado es el listado de expedientes que un juzgado envia al Archivo. Tiene
una cabecera con datos generales (juzgado de origen, fecha de entrega...) y una
tabla con una fila por expediente (IUE, ficha, numero de archivo, observaciones y
otras columnas que no se usan, como caratula o fojas).

El parser no depende de un modelo fijo de documento:
- La tabla se reconoce por su fila de encabezados, y las columnas se arman con la
  posicion de cada encabezado. Si el encabezado se repite en cada pagina, se vuelve
  a tomar; si no, se reutilizan las columnas de la pagina anterior.
- La cabecera se lee por etiquetas ("Juzgado:", "Fecha de entrega:"...), esten
  antes o despues de la tabla.

Trabaja con palabras y posiciones, asi que sirve igual para la capa de texto del
PDF que para el resultado del OCR.
"""

import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from datetime import date

from app.domain.palabra import Palabra
from app.domain.transferencia import Campo, ExpedienteExtraido, TransferenciaExtraida

# iue_ficha es una unica columna para los dos datos ("Nº IUE / Nº FICHA"), como en
# los formularios del Poder Judicial: cada valor se clasifica con clasificar_iue_ficha
IDENTIFICADORES = ("iue", "ficha", "iue_ficha", "nro_archivo")
COLUMNAS_USADAS = (*IDENTIFICADORES, "observaciones")

# Un dato que no esta junto a su etiqueta (se encontro por descarte) se informa con
# esta fraccion de su confianza, para que el usuario lo revise
FACTOR_DATO_INFERIDO = 0.7

# Separacion entre palabras, en anchos de caracter, a partir de la cual se
# consideran parte de celdas (o campos) distintos
SEPARACION_ENTRE_CELDAS = 1.8

# Lineas que nunca son filas de la tabla (pies de pagina, totales, firmas)
INICIOS_NO_FILA = (
    "total", "cantidad", "firma", "pagina", "hoja", "recibido", "fecha",
    "remitente", "por archivo", "aclaracion",
)

_PATRON_IUE = re.compile(r"\d+\s*-\s*\d+\s*/\s*\d{2,4}")
_PATRON_NRO_ARCHIVO = re.compile(r"\d+\s*/\s*\d{2,4}")
# Valores completos de una celda, para reconocer una columna por lo que contiene
_VALOR_IUE = re.compile(r"\d+\s*-\s*\d+\s*/\s*\d{2,4}")
# Un IUE empieza con el numero de sede y un guion; una ficha no ("76/1989", "S-23/1992")
_INICIO_IUE = re.compile(r"\d+\s*-")
_VALOR_NRO_ARCHIVO = re.compile(r"\d+\s*/\s*\d{2,4}(?:\s*[A-Za-z]{1,4})?")
# Tesseract da poca confianza a los numeros con guiones y barras aunque los lea
# bien (mediana 47% en IUE correctos). Si el valor tiene exactamente el formato
# esperado, su confianza no baja de este piso, que supera el umbral de revision
# del backend (0.8). Una lectura con el formato correcto pero un digito cambiado
# no se detecta: la valida el backend contra la base
CONFIANZA_FORMATO_VALIDO = 0.85
# Filas que se miran, debajo del encabezado, para reconocer columnas por su contenido
MUESTRA_DE_FILAS = 10
# Signos que el OCR suele agregar en los bordes de un dato ("—3-227/2020")
_BORDES_SUELTOS = " \t—–-_.,;:|'\"`~*·"
_PATRON_FECHA_NUMERICA = re.compile(r"(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{2,4})")
_PATRON_FECHA_TEXTO = re.compile(r"(\d{1,2})\s+de\s+([a-z]+)\s+(?:de(?:l)?\s+)?(\d{4})")
_MESES = {
    nombre: numero
    for numero, nombre in enumerate(
        (
            "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
            "agosto", "setiembre", "octubre", "noviembre", "diciembre",
        ),
        start=1,
    )
}
_MESES["septiembre"] = 9

# Etiquetas de la cabecera, de la mas especifica a la mas general. Se comparan con
# el texto normalizado (sin tildes ni signos, en minusculas)
ETIQUETAS = {
    "juzgado": (
        "juzgado de origen", "sede de origen", "juzgado remitente", "sede remitente",
        "oficina remitente", "juzgado", "sede", "oficina",
    ),
    "departamento": ("departamento",),
    "fecha_entrega": (
        "fecha de entrega", "fecha de recepcion", "fecha de transferencia", "fecha de envio",
    ),
    "fecha": ("fecha",),
    "usuario_receptor": (
        "recibido por", "funcionario receptor", "funcionaria receptora", "receptor",
        "receptora", "recibe",
    ),
    "observaciones": ("observaciones generales", "observaciones", "obs"),
}


# ---------------------------------------------------------------------------
# Texto
# ---------------------------------------------------------------------------


def normalizar(texto: str) -> str:
    """Minusculas, sin tildes ni signos y con un solo espacio entre palabras.

    "Nº de Archivo:" -> "no de archivo"; "I.U.E." -> "iue"
    """
    sin_tildes = unicodedata.normalize("NFKD", texto)
    sin_tildes = "".join(c for c in sin_tildes if not unicodedata.combining(c)).lower()
    # Los puntos y guiones dentro de una palabra se quitan ("i.u.e" -> "iue");
    # el resto de los signos separa palabras
    sin_tildes = re.sub(r"(?<=\w)[.\-](?=\w)", "", sin_tildes)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sin_tildes).split())


def _texto(palabras: list[Palabra]) -> str:
    return " ".join(palabra.texto for palabra in palabras).strip()


def _confianza(palabras: list[Palabra]) -> float | None:
    if not palabras:
        return None
    return round(statistics.fmean(palabra.confianza for palabra in palabras), 2)


def _campo(
    palabras: list[Palabra],
    factor: float = 1.0,
    *,
    limpiar: bool = False,
    formato: re.Pattern | None = None,
) -> Campo:
    texto = _texto(palabras)
    if limpiar:
        texto = texto.strip(_BORDES_SUELTOS)
    if not texto:
        return Campo.vacio()
    confianza = _confianza(palabras)
    if formato is not None and confianza is not None and formato.fullmatch(texto):
        confianza = max(confianza, CONFIANZA_FORMATO_VALIDO)
    return Campo(texto, round(confianza * factor, 2) if confianza is not None else None)


# ---------------------------------------------------------------------------
# Lineas y celdas
# ---------------------------------------------------------------------------


@dataclass
class Linea:
    palabras: list[Palabra]

    @property
    def texto(self) -> str:
        return _texto(self.palabras)

    @property
    def pagina(self) -> int:
        return self.palabras[0].pagina

    @property
    def top(self) -> float:
        return min(palabra.top for palabra in self.palabras)

    @property
    def bottom(self) -> float:
        return max(palabra.bottom for palabra in self.palabras)


def agrupar_lineas(palabras: list[Palabra]) -> list[Linea]:
    """Agrupa las palabras de una pagina en lineas, de arriba hacia abajo."""
    if not palabras:
        return []

    tolerancia = (statistics.median(p.alto for p in palabras) or 1) * 0.5
    centro = lambda p: (p.top + p.bottom) / 2  # noqa: E731

    lineas: list[Linea] = []
    actual: list[Palabra] = []
    centro_actual = 0.0
    for palabra in sorted(palabras, key=lambda p: (centro(p), p.x0)):
        if actual and abs(centro(palabra) - centro_actual) > tolerancia:
            lineas.append(Linea(sorted(actual, key=lambda p: p.x0)))
            actual = []
        actual.append(palabra)
        centro_actual = statistics.fmean(centro(p) for p in actual)
    lineas.append(Linea(sorted(actual, key=lambda p: p.x0)))
    return lineas


def _ancho_caracter(palabras: list[Palabra]) -> float:
    caracteres = sum(len(p.texto) for p in palabras)
    return sum(p.x1 - p.x0 for p in palabras) / max(1, caracteres)


def agrupar_celdas(palabras: list[Palabra]) -> list[list[Palabra]]:
    """Separa las palabras de una linea en celdas, segun los espacios grandes."""
    if not palabras:
        return []
    umbral = _ancho_caracter(palabras) * SEPARACION_ENTRE_CELDAS
    celdas = [[palabras[0]]]
    for anterior, palabra in zip(palabras, palabras[1:]):
        if palabra.x0 - anterior.x1 > umbral:
            celdas.append([palabra])
        else:
            celdas[-1].append(palabra)
    return celdas


# ---------------------------------------------------------------------------
# Tabla
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Columna:
    tipo: str  # uno de IDENTIFICADORES | "observaciones" | "otra"
    x0: float
    x1: float


# Caracteres que el OCR confunde entre si: se comparan como si fueran el mismo
_CONFUSIONES_OCR = str.maketrans({"l": "i", "1": "i", "j": "i", "0": "o", "5": "s"})


def _distancia(a: str, b: str) -> int:
    """Cantidad minima de letras a cambiar, agregar o quitar para pasar de a a b."""
    anterior = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        actual = [i]
        for j, cb in enumerate(b, 1):
            actual.append(min(anterior[j] + 1, actual[j - 1] + 1, anterior[j - 1] + (ca != cb)))
        anterior = actual
    return anterior[-1]


def _parece(palabra: str, clave: str) -> bool:
    """La palabra es la clave, salvo errores tipicos del OCR.

    Ademas de las confusiones de caracteres (lUE -> IUE), en palabras largas se
    tolera una letra distinta (Archivq, Observaciomes). En las cortas no: "fecha"
    esta a una letra de "ficha".
    """
    palabra, clave = palabra.translate(_CONFUSIONES_OCR), clave.translate(_CONFUSIONES_OCR)
    if palabra == clave:
        return True
    return len(clave) >= 6 and _distancia(palabra, clave) <= 1


def tipo_de_encabezado(texto: str) -> str:
    palabras = normalizar(texto).split()
    nombra_iue = any(_parece(p, "iue") for p in palabras)
    nombra_ficha = any(_parece(p, "ficha") for p in palabras)
    if nombra_iue and nombra_ficha:
        return "iue_ficha"
    if nombra_iue:
        return "iue"
    if nombra_ficha:
        return "ficha"
    if any(_parece(p, "archivo") for p in palabras):
        return "nro_archivo"
    if any(_parece(p, "observaciones") or _parece(p, "obs") for p in palabras):
        return "observaciones"
    return "otra"


def clasificar_iue_ficha(texto: str) -> str:
    """"iue" o "ficha", para un valor de la columna que comparten los dos datos.

    Un IUE mal escrito ("456-4252008") sigue siendo un IUE: se informa como tal para
    que el usuario lo corrija, en vez de pasar inadvertido como ficha.
    """
    return "iue" if _INICIO_IUE.match(texto.strip(_BORDES_SUELTOS)) else "ficha"


def detectar_columnas(linea: Linea, siguientes: list[Linea] = ()) -> list[Columna] | None:
    """Columnas de la tabla si la linea es su fila de encabezados; si no, None.

    siguientes son las lineas de debajo: si un encabezado no se pudo leer (el OCR
    suele leer "IUE" como "lUE" o "IlUE"), la columna se reconoce por su contenido.
    """
    # Los datos de una fila tienen numeros con barra (IUE, numero de archivo):
    # un encabezado no
    if _PATRON_NRO_ARCHIVO.search(linea.texto):
        return None

    columnas = [
        Columna(tipo_de_encabezado(_texto(celda)), celda[0].x0, celda[-1].x1)
        for celda in agrupar_celdas(linea.palabras)
    ]
    tipos = [columna.tipo for columna in columnas if columna.tipo != "otra"]
    if len(tipos) != len(set(tipos)):
        return None
    # Candidata: algun encabezado conocido y otras columnas que podrian serlo
    if not tipos or len(columnas) < 2:
        return None

    columnas = _reconocer_por_contenido(columnas, siguientes)
    tipos = [columna.tipo for columna in columnas if columna.tipo != "otra"]
    # Al menos un identificador y otra columna conocida (un relacionado tiene IUE o
    # ficha y numero de archivo): con menos, un titulo como "Relacionado para
    # archivo" pasaria por encabezado
    if not any(tipo in IDENTIFICADORES for tipo in tipos) or len(tipos) < 2:
        return None
    return columnas


def _reconocer_por_contenido(columnas: list[Columna], siguientes: list[Linea]) -> list[Columna]:
    """Da tipo a las columnas sin encabezado reconocido cuyos valores son IUE o
    numeros de archivo en la mayoria de las filas de debajo."""
    resultado = list(columnas)
    for tipo, patron in (("iue", _VALOR_IUE), ("nro_archivo", _VALOR_NRO_ARCHIVO)):
        if any(columna.tipo == tipo for columna in resultado):
            continue
        if tipo == "iue" and any(columna.tipo == "iue_ficha" for columna in resultado):
            continue
        for indice, columna in enumerate(resultado):
            if columna.tipo != "otra":
                continue
            valores = [
                texto
                for linea in siguientes[:MUESTRA_DE_FILAS]
                if (texto := _texto(_palabras_por_columna(linea, resultado)[indice]).strip(_BORDES_SUELTOS))
            ]
            coinciden = sum(1 for valor in valores if patron.fullmatch(valor))
            if len(valores) >= 3 and coinciden >= len(valores) * 0.6:
                resultado[indice] = Columna(tipo, columna.x0, columna.x1)
                break
    return resultado


def _palabras_por_columna(linea: Linea, columnas: list[Columna]) -> list[list[Palabra]]:
    """Palabras de la linea en cada columna, segun en que rango cae su centro.

    Los limites entre columnas son el punto medio del espacio entre encabezados:
    sirve tanto si los datos estan alineados a la izquierda como centrados.
    """
    limites = [(a.x1 + b.x0) / 2 for a, b in zip(columnas, columnas[1:])]
    por_columna: list[list[Palabra]] = [[] for _ in columnas]
    for palabra in linea.palabras:
        por_columna[sum(1 for limite in limites if palabra.centro_x >= limite)].append(palabra)
    return por_columna


def _celdas_por_columna(linea: Linea, columnas: list[Columna]) -> dict[str, list[Palabra]]:
    """Palabras de la linea en cada columna usada (IUE, ficha, archivo, observaciones)."""
    celdas: dict[str, list[Palabra]] = {}
    for columna, palabras in zip(columnas, _palabras_por_columna(linea, columnas)):
        if columna.tipo == "otra" or not palabras:
            continue
        tipo = columna.tipo
        if tipo == "iue_ficha":
            tipo = clasificar_iue_ficha(_texto(palabras))
        celdas[tipo] = palabras
    return celdas


def _es_identificador(tipo: str, texto: str) -> bool:
    if tipo == "iue":
        return bool(_PATRON_IUE.search(texto))
    if tipo == "nro_archivo":
        return bool(_PATRON_NRO_ARCHIVO.search(texto))
    return any(caracter.isdigit() for caracter in texto)  # ficha: formato libre


def _empieza_como_no_fila(linea: Linea) -> bool:
    return normalizar(linea.texto).startswith(INICIOS_NO_FILA)


@dataclass
class _Fila:
    celdas: dict[str, list[Palabra]]
    ultima_linea: Linea
    continuacion_observaciones: list[Palabra] = field(default_factory=list)

    def expediente(self) -> ExpedienteExtraido:
        return ExpedienteExtraido(
            iue=_campo(self.celdas.get("iue", []), limpiar=True, formato=_VALOR_IUE),
            ficha=_campo(self.celdas.get("ficha", []), limpiar=True),
            nro_archivo=_campo(
                self.celdas.get("nro_archivo", []), limpiar=True, formato=_VALOR_NRO_ARCHIVO
            ),
            observaciones=_campo(
                self.celdas.get("observaciones", []) + self.continuacion_observaciones
            ),
        )


def _es_continuacion(linea: Linea, fila: _Fila | None) -> bool:
    if fila is None or linea.pagina != fila.ultima_linea.pagina:
        return False
    alto = fila.ultima_linea.bottom - fila.ultima_linea.top
    return linea.top - fila.ultima_linea.bottom < alto * 1.5


# ---------------------------------------------------------------------------
# Cabecera
# ---------------------------------------------------------------------------


def _buscar_etiquetas(lineas: list[Linea]) -> dict[str, Campo]:
    """Datos de la cabecera: el texto que sigue a cada etiqueta ("Juzgado: ...").

    Una linea puede tener varios campos separados por espacios grandes. El valor
    puede estar en la misma celda que la etiqueta o en la celda siguiente.
    """
    encontrados: dict[str, Campo] = {}
    for linea in lineas:
        celdas = agrupar_celdas(linea.palabras)
        for indice, celda in enumerate(celdas):
            for clave, etiquetas in ETIQUETAS.items():
                if clave in encontrados:
                    continue
                valor = _valor_de_etiqueta(celda, etiquetas)
                if valor is None:
                    continue
                if not valor and indice + 1 < len(celdas):
                    valor = celdas[indice + 1]
                if valor:
                    encontrados[clave] = _campo(valor)
                    break
    return encontrados


def _valor_de_etiqueta(celda: list[Palabra], etiquetas: tuple[str, ...]) -> list[Palabra] | None:
    """Palabras que siguen a la etiqueta si la celda empieza con ella y dos puntos.

    Devuelve [] si la celda es solo la etiqueta, o None si no empieza con ninguna.
    Sin los dos puntos no se acepta: "Juzgado Letrado..." no es una etiqueta.
    """
    for etiqueta in etiquetas:
        cantidad = len(etiqueta.split())
        if len(celda) < cantidad:
            continue
        inicio = celda[:cantidad]
        if normalizar(_texto(inicio)) != etiqueta:
            continue
        ultima = inicio[-1].texto
        resto = celda[cantidad:]
        if ultima.endswith(":"):
            return resto
        if resto and resto[0].texto.startswith(":"):
            sin_dos_puntos = resto[0].texto[1:].strip()
            if sin_dos_puntos:
                primera = resto[0]
                return [
                    Palabra(sin_dos_puntos, primera.x0, primera.x1, primera.top,
                            primera.bottom, primera.confianza, primera.pagina),
                    *resto[1:],
                ]
            return resto[1:]
    return None


def _juzgado_sin_etiqueta(lineas: list[Linea]) -> Campo:
    """Si no hay "Juzgado:", la primera linea que nombra un juzgado o tribunal."""
    for linea in lineas:
        texto = normalizar(linea.texto)
        if texto.startswith(("juzgado", "tribunal", "trib ", "juz ")):
            return _campo(linea.palabras, FACTOR_DATO_INFERIDO)
    return Campo.vacio()


def fecha_iso(texto: str) -> str | None:
    """La fecha del texto como YYYY-MM-DD ("30/11/2026", "30 de noviembre de 2026")."""
    normalizado = normalizar(texto.replace("/", " / ").replace("-", " - ").replace(".", " . "))
    candidatos = []
    if coincidencia := _PATRON_FECHA_NUMERICA.search(texto):
        dia, mes, anio = (int(g) for g in coincidencia.groups())
        candidatos.append((dia, mes, anio))
    if coincidencia := _PATRON_FECHA_TEXTO.search(normalizado):
        dia, mes, anio = coincidencia.groups()
        if mes in _MESES:
            candidatos.append((int(dia), _MESES[mes], int(anio)))

    for dia, mes, anio in candidatos:
        if anio < 100:
            anio += 2000
        try:
            return date(anio, mes, dia).isoformat()
        except ValueError:
            continue
    return None


def _fecha(campo: Campo) -> Campo:
    if campo.valor is None:
        return campo
    iso = fecha_iso(campo.valor)
    # Si no se entiende, se devuelve lo leido: el usuario lo vera y lo corregira
    return Campo(iso or campo.valor, campo.confianza)


# ---------------------------------------------------------------------------
# Relacionado
# ---------------------------------------------------------------------------


def parsear_relacionado(paginas: list[list[Palabra]], metodo: str) -> TransferenciaExtraida:
    """Lee la cabecera y la tabla de expedientes de un relacionado de transferencia."""
    columnas: list[Columna] | None = None
    filas: list[_Fila] = []
    fila_actual: _Fila | None = None
    # Lineas que no son de la tabla: alli se buscan los datos de la cabecera
    resto: list[Linea] = []
    antes_de_la_tabla: list[Linea] = []

    for palabras in paginas:
        lineas = agrupar_lineas(palabras)
        for indice, linea in enumerate(lineas):
            if (detectadas := detectar_columnas(linea, lineas[indice + 1 :])) is not None:
                columnas = detectadas
                fila_actual = None
                continue

            if columnas is None or _empieza_como_no_fila(linea):
                resto.append(linea)
                if columnas is None:
                    antes_de_la_tabla.append(linea)
                fila_actual = None
                continue

            celdas = _celdas_por_columna(linea, columnas)
            if any(
                _es_identificador(tipo, _texto(celdas.get(tipo, [])))
                for tipo in IDENTIFICADORES
            ):
                fila_actual = _Fila(celdas, linea)
                filas.append(fila_actual)
            elif _es_continuacion(linea, fila_actual):
                # Texto que no entro en la linea de la fila (observaciones largas,
                # una caratula en dos renglones)
                fila_actual.continuacion_observaciones.extend(celdas.get("observaciones", []))
                fila_actual.ultima_linea = linea
            else:
                resto.append(linea)
                fila_actual = None

    cabecera = _buscar_etiquetas(resto)
    juzgado = cabecera.get("juzgado") or _juzgado_sin_etiqueta(antes_de_la_tabla)
    # La fecha de la transferencia es la de entrega al Archivo; si no figura, la del documento
    fecha = cabecera.get("fecha_entrega") or cabecera.get("fecha") or Campo.vacio()

    return TransferenciaExtraida(
        metodo=metodo,
        juzgado=juzgado,
        fecha=_fecha(fecha),
        usuario_receptor=cabecera.get("usuario_receptor", Campo.vacio()),
        observaciones=cabecera.get("observaciones", Campo.vacio()),
        expedientes=[fila.expediente() for fila in filas],
        departamento=cabecera.get("departamento", Campo.vacio()),
    )
