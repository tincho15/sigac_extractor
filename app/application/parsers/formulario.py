"""Lectura de un formulario u oficio que pide archivar o desarchivar expedientes.

Recibe las filas ya armadas, sea de un ODT (lector_odt) o de la foto de un formulario
en papel (lector_imagen): las de la tabla tienen una celda por columna y el texto de
fuera de ella, una sola celda o unas pocas. Reconoce los mismos encabezados y
etiquetas que los relacionados de transferencia.
"""

import re

from app.application.parsers.planilla import Columna, detectar_columnas, es_pie
from app.application.parsers.relacionado import (
    BORDES_SUELTOS,
    ETIQUETAS,
    FACTOR_DATO_INFERIDO,
    IDENTIFICADORES,
    VALOR_IUE,
    VALOR_NRO_ARCHIVO,
    clasificar_iue_ficha,
    fecha_iso,
    normalizar,
    parece,
    tipo_de_encabezado,
)
from app.domain.planilla import FilaPlanilla
from app.domain.solicitud import (
    DESARCHIVO,
    REINTEGRO,
    TRANSFERENCIA,
    ExpedienteSolicitado,
    SolicitudExtraida,
)
from app.domain.transferencia import Campo

# Palabra del titulo que identifica cada documento. "Archivo" no sirve: "Archivo
# Central" figura en todos
_TITULOS = (
    ("reintegros", REINTEGRO),
    ("reintegro", REINTEGRO),
    ("desarchivo", DESARCHIVO),
    ("desarchivos", DESARCHIVO),
    ("transferencia", TRANSFERENCIA),
    ("archivalias", TRANSFERENCIA),
    # "Paquete Archivo": lo que Sala devuelve al archivo. Es el unico con destinatario
    ("paquete", REINTEGRO),
    ("destinatario", REINTEGRO),
)
_ETIQUETAS = {
    "juzgado": (*ETIQUETAS["juzgado"], "juzgado solicitante", "sede solicitante"),
    "departamento": ETIQUETAS["departamento"],
    "fecha": (*ETIQUETAS["fecha_entrega"], "fecha de solicitud", *ETIQUETAS["fecha"]),
}
_NUMERO_OFICIO = re.compile(r"\bU?OFJ\s*-\s*\d+\s*-\s*\d+\s*/\s*\d{4}", re.IGNORECASE)
_FECHA_SOLA = re.compile(r"\d{1,2}/\d{1,2}/\d{4}")
_INICIOS_JUZGADO = ("juzgado", "jdo", "juz ", "tribunal", "trib")
# Restos de las lineas de la tabla
_BORDES = BORDES_SUELTOS + "¡!¿?[](){}"
_BORDE_INICIAL = re.compile(r"^[\W_]+")
_FORMATOS = {"iue": VALOR_IUE, "nro_archivo": VALOR_NRO_ARCHIVO}


def parsear_formulario(hojas: list[list[FilaPlanilla]], metodo: str) -> SolicitudExtraida:
    """Lee la cabecera y los expedientes de un formulario de una o varias hojas."""
    expedientes: list[ExpedienteSolicitado] = []
    resto: list[FilaPlanilla] = []
    advertencias = []
    juzgados: set[str] = set()
    for numero, filas in enumerate(hojas, start=1):
        # Cada hoja tiene su encabezado: no se adivinan las columnas con las de otra
        fuera_de_la_tabla: list[FilaPlanilla] = []
        encontrados = _leer_hoja(filas, fuera_de_la_tabla)
        if not encontrados:
            advertencias.append(
                f"hoja {numero}: no se encontró el listado de expedientes; verifique que sea legible"
            )
        if juzgado := _buscar_etiquetas(fuera_de_la_tabla).get("juzgado"):
            juzgados.add(normalizar(juzgado.valor))
        resto.extend(fuera_de_la_tabla)
        expedientes.extend(encontrados)

    if len(juzgados) > 1:
        advertencias.append(
            "las hojas nombran juzgados distintos y se usó el de la primera; verifique que "
            "sean de la misma solicitud"
        )

    cabecera = _buscar_etiquetas(resto)
    fecha = cabecera.get("fecha", Campo.vacio())
    return SolicitudExtraida(
        metodo=metodo,
        documento=tipo_de_documento(resto),
        expedientes=expedientes,
        juzgado=cabecera.get("juzgado") or _juzgado_sin_etiqueta(resto),
        departamento=cabecera.get("departamento", Campo.vacio()),
        fecha=fecha if fecha.valor else _fecha_del_oficio(resto),
        observaciones=_observaciones(resto),
        advertencias=advertencias,
    )


# ---------------------------------------------------------------------------
# Tabla
# ---------------------------------------------------------------------------


def _leer_hoja(filas: list[FilaPlanilla], resto: list[FilaPlanilla]) -> list[ExpedienteSolicitado]:
    columnas: list[Columna] | None = None
    expedientes = []
    for indice, fila in enumerate(filas):
        if (detectadas := _detectar_columnas(fila, filas[indice + 1 :])) is not None:
            columnas = detectadas
        # Una fila de la tabla tiene tantas celdas como el encabezado: lo demas es texto
        elif columnas is None or len(fila.celdas) != len(columnas) or es_pie(fila):
            resto.append(fila)
        elif (expediente := _leer_expediente(fila, columnas)) is not None:
            expedientes.append(expediente)
    return expedientes


def _detectar_columnas(fila: FilaPlanilla, siguientes: list[FilaPlanilla]) -> list[Columna] | None:
    """Columnas de la tabla si la fila es la de encabezados; si no, None.

    Con OCR puede haber encabezados ilegibles: esas columnas se reconocen por sus datos.
    """
    if (columnas := detectar_columnas(fila.celdas)) is not None and fila.confianzas is None:
        return columnas
    if fila.confianzas is None or len(fila.celdas) < 3:
        return None
    if any(VALOR_NRO_ARCHIVO.search(celda) for celda in fila.celdas):
        return None  # es una fila de datos

    columnas = [Columna(tipo_de_encabezado(celda), celda) for celda in fila.celdas]
    de_la_tabla = [f for f in siguientes if len(f.celdas) == len(columnas)]
    for tipo, patron in _FORMATOS.items():
        equivalentes = ("iue", "iue_ficha") if tipo == "iue" else (tipo,)
        if any(columna.tipo in equivalentes for columna in columnas):
            continue
        for indice, columna in enumerate(columnas):
            valores = [f.celdas[indice].strip(_BORDES) for f in de_la_tabla if f.celdas[indice]]
            if valores and sum(bool(patron.fullmatch(v)) for v in valores) >= len(valores) * 0.6:
                # La columna de los IUE tambien puede tener fichas
                nuevo = "iue_ficha" if tipo == "iue" else tipo
                columnas[indice] = Columna(nuevo, columna.titulo)
                break
    tipos = [columna.tipo for columna in columnas if columna.tipo != "otra"]
    if len(tipos) < 2 or len(tipos) != len(set(tipos)):
        return None
    return columnas if any(tipo in IDENTIFICADORES for tipo in tipos) else None


def _leer_expediente(fila: FilaPlanilla, columnas: list[Columna]) -> ExpedienteSolicitado | None:
    hay_columna_iue = any(columna.tipo in ("iue", "iue_ficha") for columna in columnas)
    datos: dict[str, Campo] = {}
    anio: Campo | None = None
    for indice, columna in enumerate(columnas):
        campo = _celda(fila, indice)
        if campo.valor is None:
            continue
        tipo = columna.tipo
        if tipo == "otra":
            titulo = normalizar(columna.titulo)
            if titulo == "ano":
                anio = campo
            elif titulo == "sede":
                datos["juzgado"] = campo
            continue
        # En algunos formularios el IUE se escribe en la columna "Nº de Ficha"
        if tipo == "iue_ficha" or (tipo == "ficha" and not hay_columna_iue):
            tipo = clasificar_iue_ficha(campo.valor)
        datos[tipo] = campo

    # "Nº archivo" y "Año" en columnas separadas
    numero = datos.get("nro_archivo")
    if numero and anio and "/" not in numero.valor:
        datos["nro_archivo"] = Campo(
            f"{numero.valor}/{anio.valor}", min(numero.confianza, anio.confianza)
        )

    for tipo in IDENTIFICADORES:
        if tipo in datos:
            datos[tipo] = _limpiar(datos[tipo], _FORMATOS.get(tipo))
    if not any(
        any(c.isdigit() for c in datos[tipo].valor or "") for tipo in IDENTIFICADORES if tipo in datos
    ):
        return None
    return ExpedienteSolicitado(**datos)


def _celda(fila: FilaPlanilla, indice: int) -> Campo:
    texto = fila.celdas[indice]
    if not texto:
        return Campo.vacio()
    return Campo(texto, 1.0 if fila.confianzas is None else fila.confianzas[indice])


def _limpiar(campo: Campo, formato: re.Pattern | None) -> Campo:
    """Quita los signos y espacios que agrega el OCR."""
    texto = campo.valor.strip(_BORDES)
    if not texto:
        return Campo.vacio()
    if formato is not None and (coincidencia := formato.search(texto)):
        # "o 1095/2009": lo que sobra es una mancha. Si tiene numeros, se deja como esta
        sobra = texto[: coincidencia.start()] + texto[coincidencia.end() :]
        if campo.confianza < 1 and len(sobra.strip()) <= 2 and not any(c.isdigit() for c in sobra):
            texto = coincidencia.group()
        if formato.fullmatch(texto):
            texto = re.sub(r"\s*([-/])\s*", r"\1", texto)
    return Campo(texto, campo.confianza)


# ---------------------------------------------------------------------------
# Cabecera
# ---------------------------------------------------------------------------


def tipo_de_documento(filas: list[FilaPlanilla]) -> str | None:
    for fila in filas:
        for palabra in normalizar(" ".join(fila.celdas)).split():
            for titulo, documento in _TITULOS:
                if parece(palabra, titulo):
                    return documento
    return None


def _buscar_etiquetas(filas: list[FilaPlanilla]) -> dict[str, Campo]:
    """El valor que sigue a cada etiqueta, en su celda o en la siguiente con texto."""
    encontrados: dict[str, Campo] = {}
    for fila in filas:
        indices = [indice for indice, celda in enumerate(fila.celdas) if celda]
        for posicion, indice in enumerate(indices):
            etiqueta, dos_puntos, valor = fila.celdas[indice].partition(":")
            # El OCR puede no ver los dos puntos, si el valor esta en la celda siguiente
            if not dos_puntos and (fila.confianzas is None or posicion + 1 == len(indices)):
                continue
            clave = next((c for c, e in _ETIQUETAS.items() if normalizar(etiqueta) in e), None)
            if clave is None or clave in encontrados:
                continue
            campo = Campo(valor.strip(), _celda(fila, indice).confianza)
            if not campo.valor and posicion + 1 < len(indices):
                campo = _celda(fila, indices[posicion + 1])
            if clave == "juzgado" and campo.valor and fila.confianzas is not None:
                campo = Campo(_BORDE_INICIAL.sub("", campo.valor), campo.confianza)
            if clave == "fecha":
                # Se completa a mano: lo que no se entiende no es una fecha
                campo = Campo(fecha_iso(campo.valor or ""), campo.confianza)
            # Sin letras ni numeros es la linea para completar a mano
            if campo.valor and normalizar(campo.valor):
                encontrados[clave] = campo
    return encontrados


def _juzgado_sin_etiqueta(filas: list[FilaPlanilla]) -> Campo:
    """La primera linea que nombra un juzgado. En un oficio, la que sigue a su numero."""
    despues_del_numero = False
    for fila in filas:
        campo = _celda(fila, 0)
        texto = normalizar(campo.valor or "")
        # "Tribunales" es el edificio
        if texto.startswith(_INICIOS_JUZGADO) and texto != "tribunales" and ":" not in campo.valor:
            factor = 1.0 if despues_del_numero else FACTOR_DATO_INFERIDO
            return Campo(campo.valor, round(campo.confianza * factor, 2))
        despues_del_numero = bool(_NUMERO_OFICIO.search(campo.valor or ""))
    return Campo.vacio()


def _fecha_del_oficio(filas: list[FilaPlanilla]) -> Campo:
    """Fecha del encabezado, en general en letras: "Montevideo, 9 de abril de 2025"."""
    for fila in filas:
        campo = _celda(fila, 0)
        if campo.valor and " de " in campo.valor and (fecha := fecha_iso(campo.valor)):
            return Campo(fecha, campo.confianza)
    # "Paquete Archivo" la trae sola, en numeros
    for fila in filas:
        for indice, texto in enumerate(fila.celdas):
            if _FECHA_SOLA.fullmatch(texto) and (fecha := fecha_iso(texto)):
                return Campo(fecha, _celda(fila, indice).confianza)
    return Campo.vacio()


def _observaciones(filas: list[FilaPlanilla]) -> Campo:
    """Numero de oficio y pedido de urgencia, que no tienen un campo propio."""
    partes: list[str] = []
    confianzas: list[float] = []
    urgente = None
    for fila in filas:
        for indice, texto in enumerate(fila.celdas):
            if not partes and (coincidencia := _NUMERO_OFICIO.search(texto)):
                partes.append(f"Oficio {coincidencia.group()}")
                confianzas.append(_celda(fila, indice).confianza)
            elif urgente is None and normalizar(texto) == "urgente":
                urgente = _celda(fila, indice)
    if urgente is not None:
        partes.append("URGENTE")
        confianzas.append(urgente.confianza)
    return Campo(" - ".join(partes), min(confianzas)) if partes else Campo.vacio()
