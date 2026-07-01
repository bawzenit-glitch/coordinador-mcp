# Conector MCP — Coordinador Eléctrico Nacional (Planificación y Desarrollo)

Conector remoto (MCP over HTTP) que hace para el sitio del **Coordinador
Eléctrico Nacional** lo que el conector del SEIA hace para el SEIA: navegar,
buscar y **leer** los documentos de la sección *Planificación y Desarrollo*
(`https://www.coordinador.cl/desarrollo/documentos/`) directamente desde Claude.

Se despliega en **Railway** desde un repo de **GitHub** y se agrega en Claude
como un conector (una URL), igual que el del SEIA.

## Herramientas expuestas

| Herramienta | Qué hace |
|---|---|
| `listar_secciones()` | Lista las categorías de Planificación y Desarrollo con su URL. |
| `explorar(url)` | Muestra las tarjetas de una página: subcarpetas y documentos (título, fecha, PDF). |
| `arbol(url, profundidad)` | Árbol anidado de una sección hasta la profundidad indicada. |
| `buscar_documentos(consulta, seccion, anio, limite)` | Busca documentos por título en todo el árbol (índice cacheado ~24 h). |
| `leer_documento(url_pdf, paginas)` | Descarga un PDF y devuelve su texto. |

---

## Parte A — Subir a GitHub

Necesitas una cuenta de GitHub. Opción con línea de comandos:

```bash
cd coordinador-mcp
git init
git add .
git commit -m "Conector MCP Coordinador"
# crea un repo vacío en github.com (p. ej. coordinador-mcp) y luego:
git remote add origin https://github.com/TU_USUARIO/coordinador-mcp.git
git branch -M main
git push -u origin main
```

Si prefieres sin terminal: en github.com → **New repository** → nómbralo
`coordinador-mcp` → **uploading an existing file** → arrastra todos estos
archivos → **Commit**.

## Parte B — Desplegar en Railway

1. Entra a [railway.app](https://railway.app) e inicia sesión con GitHub.
2. **New Project** → **Deploy from GitHub repo** → elige `coordinador-mcp`.
3. Railway detecta el `Dockerfile` y construye automáticamente. No necesitas
   configurar variables (el `PORT` lo inyecta Railway solo).
4. Cuando el deploy quede en verde, ve a la pestaña **Settings → Networking** →
   **Generate Domain**. Obtendrás una URL pública, por ejemplo:
   `https://coordinador-mcp-production.up.railway.app`
5. El endpoint del conector MCP es esa URL **+ `/mcp`**:
   `https://coordinador-mcp-production.up.railway.app/mcp`

Verifica que responde (debería dar un error MCP de "método no permitido" a un
GET normal, lo cual confirma que está vivo):

```bash
curl -i https://TU-DOMINIO.up.railway.app/mcp
```

## Parte C — Agregar el conector en Claude

1. En Claude (web o escritorio) ve a **Configuración → Conectores** →
   **Agregar conector personalizado**.
2. Pega la URL del endpoint: `https://TU-DOMINIO.up.railway.app/mcp`
3. Guarda. El conector **coordinador** quedará disponible con sus 5
   herramientas, igual que el del SEIA.

---

## Ejemplos de uso (en Claude)

- "Lista las secciones de Planificación y Desarrollo del Coordinador."
- "Explora la Propuesta de Expansión de Transmisión del SEN 2025."
- "Busca el Informe Final PET2025 y léeme el resumen ejecutivo."
- "Busca en Licitaciones los documentos de 2024."
- "Muéstrame el árbol de Acceso Abierto con profundidad 2."

## Uso local (opcional, sin Railway)

También sirve como conector local por stdio (como el ejemplo en
`claude_desktop_config.example.json`):

```bash
pip install -r requirements.txt
MCP_TRANSPORT=stdio python server.py
```

## Variables de entorno (opcionales)

| Variable | Efecto | Default |
|---|---|---|
| `MCP_TRANSPORT` | `streamable-http` (remoto) o `stdio` (local) | `streamable-http` |
| `PORT` | Puerto HTTP (lo fija Railway) | `8000` |
| `COORDINADOR_CACHE_DIR` | Carpeta de la caché del índice | `/tmp/coordinador_mcp` |
| `COORDINADOR_INDEX_TTL` | Segundos de validez del índice | `86400` (24 h) |
| `COORDINADOR_MAX_PAGES` | Máximo de páginas por crawl | `4000` |

## Notas

- Solo lee información pública; no envía datos ni hace acciones de escritura.
- El endpoint queda **abierto** (sin auth). Como sirve datos públicos del
  Coordinador no es crítico, pero si quieres restringirlo se puede añadir un
  token; avísame y lo agrego.
- La primera búsqueda en una sección grande construye el índice (puede tardar);
  las siguientes son inmediatas hasta que expira la caché.
- El sitio del Coordinador es HTML estático, por eso el servidor no necesita un
  navegador. Si en el futuro alguna página cargara con JavaScript, se le puede
  añadir navegador (Playwright).
