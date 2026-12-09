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
python -m uvicorn app.main:app --reload
```

La API estará disponible en <http://127.0.0.1:8000>. La documentación interactiva se encuentra en <http://127.0.0.1:8000/docs>.

## Ejecutar con Docker

Con Docker Engine y Docker Compose instalados, desde la raíz del proyecto ejecuta:

```bash
docker compose up --build
```

La API estará disponible en <http://localhost:8000> y su documentación en <http://localhost:8000/docs>. Para detenerla, pulsa `Ctrl+C`; también puedes ejecutar `docker compose down` en otra terminal.

## Configuración

Las variables de entorno están documentadas en `.env.example`. La única obligatoria es
`EXTRACTOR_TOKEN`: el secreto que comparte con el backend (`PDF_EXTRACTOR_TOKEN` en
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
Body: multipart/form-data, campo "archivo" con el PDF
```

Lee la cabecera (juzgado de origen, fecha de entrega, quién lo recibió, observaciones)
y la tabla de expedientes (IUE, ficha, número de archivo y observaciones). Usa la capa
de texto del PDF y aplica OCR solo a las páginas escaneadas.

Respuesta (`200 OK`), con el formato que espera el backend:

```json
{
  "metodo": "texto",
  "juzgado": { "valor": "Trib.Apel. Civil 1 T", "confianza": 1.0 },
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

- `metodo` es `ocr` si alguna página se leyó con OCR.
- `confianza` va de 0 a 1. La capa de texto es exacta (1.0); con OCR es el promedio de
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
| No es un PDF, está dañado o protegido, supera `EXTRACTOR_MAX_PAGINAS` o no tiene un listado de expedientes reconocible | 422, con `{"detail": "motivo"}` |
| `EXTRACTOR_TOKEN` sin configurar, o hace falta OCR y Tesseract no está | 503 |

### Cómo se reconoce el relacionado

No depende de un modelo fijo de documento:

- La tabla se reconoce por su fila de encabezados (columnas IUE, Ficha, Nº de archivo,
  Observaciones; las demás, como Carátula o Fojas, se ignoran), y cada dato se asigna a
  la columna según su posición. Si un encabezado no se puede leer, la columna IUE o la
  de número de archivo se reconoce por su contenido.
- Si el encabezado se repite en cada página se vuelve a tomar; si no, se usan las
  columnas de la página anterior.
- La cabecera se lee por etiquetas con dos puntos (`Juzgado de origen:`,
  `Fecha de entrega:`, `Recibido por:`...), antes o después de la tabla.

Los tests usan relacionados generados según lo descrito en el anteproyecto: hay que
validarlo con relacionados reales.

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
