# SIGAC Extractor

Scaffolding inicial de una API en Python con FastAPI, organizada siguiendo una arquitectura limpia.

## Requisitos

- Python 3.10 o superior
- `pip`

## Ejecutar localmente

Desde la carpeta raíz del proyecto, crea y activa un entorno virtual:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

En macOS o Linux, activa el entorno con:

```bash
source .venv/bin/activate
```

Instala las dependencias de desarrollo y ejecuta la aplicación:

```bash
python -m pip install -r requirements-dev.txt
python -m uvicorn app.main:app --reload --env-file .env
```

`--env-file .env` es necesario: sin esa opción no se lee el archivo `.env` (ver
[Configuración](#configuración)) y el extractor rechaza las extracciones con `503`.

La API estará disponible en <http://127.0.0.1:8000>. La documentación interactiva se encuentra en <http://127.0.0.1:8000/docs>.

## Ejecutar con Docker

Con Docker Engine y Docker Compose instalados, desde la raíz del proyecto ejecuta:

```bash
docker compose up --build
```

La API estará disponible en <http://localhost:8000> y su documentación en <http://localhost:8000/docs>. Para detenerla, pulsa `Ctrl+C`; también puedes ejecutar `docker compose down` en otra terminal.

## Configuración

Las variables de entorno están documentadas en `.env.example`. La única obligatoria es
`EXTRACTOR_TOKEN`: el secreto que comparte con el backend (mismo nombre y valor en
`sigac_gateway`). Sin ella, el extractor rechaza las extracciones.

Para leer PDFs escaneados hace falta [Tesseract](https://github.com/tesseract-ocr/tesseract)
con el idioma español. La imagen de Docker ya lo incluye; para ejecutar localmente hay que
instalarlo aparte (en Windows, con el instalador de UB Mannheim, marcando el idioma
"Spanish"). Sin Tesseract, los PDF digitales se procesan igual y los escaneados
responden `503`.

## Extracción de un relacionado de transferencia

```text
POST /extracciones/transferencia
Header: X-Internal-Token: <EXTRACTOR_TOKEN>
Body: multipart/form-data, campo "archivo" con el PDF o la planilla ODS
```

Lee la cabecera (juzgado de origen, departamento, fecha de entrega, quién lo recibió, observaciones)
y la tabla de expedientes (IUE, ficha, número de archivo y observaciones).

El formato se reconoce por el contenido del archivo, no por su nombre:

- **ODS** (recomendado si el juzgado puede enviarlo): se leen las celdas de la planilla,
  sin OCR ni errores de lectura.
- **PDF**: se usa la capa de texto y se aplica OCR solo a las páginas escaneadas.

Respuesta (`200 OK`), con el formato que espera el backend:

```json
{
  "metodo": "texto",
  "juzgado": { "valor": "Trib.Apel. Civil 1 T", "confianza": 1.0 },
  "departamento": { "valor": null, "confianza": null },
  "fecha": { "valor": "2026-11-30", "confianza": 1.0 },
  "usuario_receptor": { "valor": "Ana Pérez", "confianza": 1.0 },
  "observaciones": { "valor": null, "confianza": null },
  "expedientes": [
    {
      "iue": { "valor": "2-12345/2024", "confianza": 1.0 },
      "ficha": { "valor": null, "confianza": null },
      "nro_archivo": { "valor": "1/2024", "confianza": 1.0 },
      "observaciones": { "valor": null, "confianza": null }
    }
  ]
}
```

- `metodo` es `ods` para una planilla; para un PDF, `ocr` si alguna página se leyó con
  OCR y `texto` si no.
- `confianza` va de 0 a 1. La planilla y la capa de texto son exactas (1.0); con OCR es el promedio de
  la confianza de Tesseract en cada palabra. El juzgado tomado del título del documento
  (sin la etiqueta "Juzgado:") se informa con el 70% de su confianza, para que se revise.
- Los datos se devuelven tal como se leyeron (la fecha, convertida a `YYYY-MM-DD` si se
  entiende). Normalizarlos y validarlos contra la base es tarea del backend.

Errores:

| Caso | HTTP |
|---|---|
| Sin el campo `archivo` | 400 |
| Token ausente o incorrecto | 401 |
| Supera `EXTRACTOR_MAX_MB` | 413 |
| No es un PDF ni un ODS, está dañado o protegido, supera `EXTRACTOR_MAX_PAGINAS` (PDF) o 20.000 filas (ODS), o no tiene un listado de expedientes reconocible | 422, con `{"detail": "motivo"}` |
| `EXTRACTOR_TOKEN` sin configurar, o hace falta OCR y Tesseract no está | 503 |

### Cómo se reconoce el relacionado

No depende de un modelo fijo de documento:

- La tabla se reconoce por su fila de encabezados (columnas IUE, Ficha, Nº de archivo,
  Observaciones; las demás, como Carátula o Fojas, se ignoran), y cada dato se asigna a
  la columna según su posición. Si un encabezado no se puede leer, la columna IUE o la
  de número de archivo se reconoce por su contenido.
- Si IUE y ficha comparten columna ("Nº IUE / Nº FICHA", como en los formularios del
  Poder Judicial), lo que empieza con un número y un guion es un IUE, aunque esté mal
  escrito (`456-4252008`); el resto es una ficha (`76/1989`, `S-23/1992`).
- En una planilla, las filas sin IUE, ficha ni número de archivo que están entre los
  expedientes ("ARCHIVO Nº 22/1997 AL 25/1997 NO ESTAN") se agregan a las observaciones
  generales, con su número de fila.
- Si el encabezado se repite en cada página se vuelve a tomar; si no, se usan las
  columnas de la página anterior.
- La cabecera se lee por etiquetas con dos puntos (`Juzgado de origen:`,
  `Fecha de entrega:`, `Recibido por:`...), antes o después de la tabla.

Los tests usan archivos generados con datos inventados. Las planillas ODS copian la
estructura de formularios reales; los PDF siguen lo descrito en el anteproyecto y falta
validarlos con un PDF real. No agregar relacionados reales al repositorio: tienen nombres
de personas.

## Extracción de una solicitud de archivo o desarchivo

```text
POST /extracciones/solicitud
Header: X-Internal-Token: <EXTRACTOR_TOKEN>
Body: multipart/form-data, campo "archivos" con un PDF, un ODT o hasta 10 fotos JPG o PNG
```

Respuesta (`200 OK`); cada `{...}` es `{ "valor", "confianza" }`, como en transferencias:

```json
{
  "metodo": "odt",
  "documento": "desarchivo",
  "juzgado": {...}, "departamento": {...}, "fecha": {...}, "observaciones": {...},
  "expedientes": [
    { "iue": {...}, "ficha": {...}, "nro_archivo": {...}, "juzgado": {...}, "observaciones": {...} }
  ],
  "advertencias": []
}
```

- `metodo`: `odt`, `texto` (capa de texto de un PDF) u `ocr` (fotos y PDF escaneados).
- `documento`: `reintegro`, `transferencia`, `desarchivo`, `pedido_sala` o `null`, según el
  título. El "Paquete Archivo", con el que Sala devuelve expedientes, es un `reintegro`.
- `juzgado` de cada expediente: solo en el Reporte Pedido a Sala y en el Paquete Archivo,
  que lo indican por fila (columna "Sede").
- Los errores son los mismos que en transferencias. También es `422` enviar varios archivos
  que no son todos fotos, o más de `EXTRACTOR_MAX_FOTOS` fotos o páginas escaneadas.

Cómo se lee cada formato:

- **ODT** (`lector_odt.py`, `formulario.py`): párrafos y celdas, sin OCR. Admite el número y
  el año de archivo en columnas separadas, y un IUE escrito en la columna "Nº de Ficha".
- **Reporte Pedido a Sala** (`pedido_sala.py`): las columnas casi se tocan, así que se separan
  por la posición exacta de sus encabezados. Si las filas no coinciden con el "Total de
  Pedidos a Sala", se avisa.
- **Fotos**: se prueban los cuatro giros y la hoja se lee de dos maneras a la vez. Se usa la
  que encuentra más IUE y números de archivo:
  - Por celdas (`lector_imagen.py`): la tabla sirve para corregir la perspectiva y la
    inclinación, y cada celda se lee por separado. Necesita que se vean sus líneas.
  - Por posición (`lector_posicion.py`): aplana la hoja siguiendo sus renglones y ubica los
    datos por su formato, su altura y su columna. Sirve para tablas sin bordes o con líneas
    punteadas, y para hojas curvadas o cruzadas por un elástico.

  Los números se leen en varios tamaños: si no coinciden, se informan con confianza baja. Lo
  manuscrito y los sellos no se leen de forma confiable.

Una foto tarda unos 10 segundos en una PC de escritorio.

## Health check

```text
GET /health
```

Respuesta esperada (`200 OK`):

```json
{"status":"ok"}
```

Ejecuta las pruebas con:

```bash
python -m pytest
```
