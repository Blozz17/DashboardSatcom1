# Herramientas de calidad (solo desarrollo)

Ruff, Pyright, pytest y pre-commit revisan el código antes de cada commit. **No entran al .exe**:
`Construir exe.bat` no cambia, sigue usando `.venv_exe` y no lee estos archivos. No cambian la lógica
de ninguna herramienta ni reformatean nada.

| Archivo | Para qué |
|---|---|
| `pyproject.toml` | Reglas de Ruff, Pyright y pytest |
| `.pre-commit-config.yaml` | Qué se revisa en cada commit |
| `requirements-dev.txt` | Lo que se instala en `.venv_dev` (separado del `.venv_exe` del .exe) |

## 1. Instalar (una sola vez)

En una terminal (cmd) dentro de la carpeta `DashboardSatcom`:

```bat
ren pre-commit-config.yaml.txt .pre-commit-config.yaml
py -3.12 -m venv .venv_dev
.venv_dev\Scripts\python -m pip install -r requirements-dev.txt
.venv_dev\Scripts\pre-commit install
```

- El `ren` va solo la primera vez: el archivo llegó con otro nombre porque desde la nube no se puede crear `.pre-commit-config.yaml` directamente.
- Python 3.12 porque PySide6 6.6.3.1 (el del .exe) no tiene versión para 3.13.
- `.venv_dev` ya queda fuera de git (la regla `.venv*/` del `.gitignore`).
- `.ruff_cache/` ya está agregado al `.gitignore`.
- La primera vez que corre, Pyright baja Node.js solo (hace falta internet).

## 2. Usarlo cada día

Antes de cada sesión: `.venv_dev\Scripts\activate`

| Qué | Comando |
|---|---|
| Ruff (errores reales) | `ruff check .` |
| Ruff con arreglo automático seguro | `ruff check --fix .` (revisa el diff antes del commit) |
| Pyright (tipos, modo suave) | `pyright` |
| Pruebas con pytest | `python -m pytest` |
| Una sola prueba | `python -m pytest pruebas\test_brujula_20261202.py` |
| Pruebas como siempre | `Correr pruebas.bat` (sigue igual) |
| Todo lo del commit, en todos los archivos | `pre-commit run --all-files` |
| Todo + Pyright + pruebas | `pre-commit run --hook-stage manual --all-files` |

**En cada `git commit`**, pre-commit revisa solo los archivos que cambiaron: Ruff, que el Python
compile, JSON/TOML válidos, que no queden marcas de conflicto ni claves privadas, y ningún archivo de más de 1 MB.
Si algo falla, el commit no se hace: corrige y repite. Para saltarlo en una emergencia: `git commit --no-verify`.

## 3. Qué revisa y qué no

- **Ruff** solo busca errores reales: nombres sin definir, imports o variables que sobran, sintaxis,
  y trampas comunes (bugbear). El estilo queda apagado (líneas largas, `;`, lambdas, `%`).
- **No corras `ruff format`** sobre todo el proyecto: cambiaría 105 archivos.
- **Pyright** en modo `basic`, con 9 reglas apagadas que daban ~1.300 avisos falsos (dicts sin tipos).
  Se pueden prender de a una en `pyproject.toml`.
- **pytest** corre las mismas pruebas unittest de `pruebas\` sin tocarlas. `test_flip_rx.py` de la
  raíz queda fuera (necesita `datos\logs`): se sigue corriendo con `python test_flip_rx.py`.

## 4. Estado al instalarlo (05/12/2026)

- Ruff: 24 avisos en 13 archivos (19 imports sin usar, 2 variables sin usar, 1 f-string sin `{}`,
  1 `Counter` importado dos veces, 1 espacio invisible en un texto). Como el commit solo revisa lo
  que cambió, un archivo con avisos solo frena el commit cuando lo tocas. 8 están en pruebas viejas
  (que no se tocan): si hace falta commitear una, usa `--no-verify` o agrega `# noqa: F401` a esa línea.
- Pyright: 0 errores, 5 avisos (falta `pytds`, que es opcional, y 2 avisos falsos).
- Pruebas: pytest encuentra las mismas 591 que `correr_todas.py`.
