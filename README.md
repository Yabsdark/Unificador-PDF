# Unificador de PDFs

Aplicacion de escritorio en Python/Flet para:

- unir PDFs
- convertir y unir archivos `PDF`, `Word`, `Excel` y `XML`
- trabajar en modo **Manual**, **Ingresos** (carpetas por cliente) y **Anexos** (Excel + PDFs)

## Conversiones y herramientas PDF

| Operación | Cómo | Requisitos |
|-----------|------|------------|
| Word / Excel / XML → PDF (al unir) | Modo Manual | Microsoft Word/Excel en Windows |
| PDF → Excel | Botón en barra superior | Excel o pdfplumber |
| PDF → Word | Botón en barra superior | Word COM o `pdf2docx` |
| OCR (PDF escaneado) | Menú herramientas en fila PDF | [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki) en PATH |
| Dividir, comprimir, rotar, marcas de agua, etc. | Menú herramientas PDF | Ver [ROADMAP](ROADMAP_IMPLEMENTACION_IA.md) |

Para OCR en Windows: `winget install UB-Mannheim.TesseractOCR` y reiniciar la app.

## Publicar actualizaciones

La app comprueba un manifiesto JSON al iniciar si defines `UPDATE_MANIFEST_URL` en `Src/config/app_version.py`.

1. Copia [version.json.example](version.json.example) como `version.json` en tu release de GitHub.
2. Ajusta `version`, `download_url` y `notes`.
3. Sube el JSON como asset del release (o en una URL raw estable).
4. Pon la URL en `UPDATE_MANIFEST_URL`, por ejemplo:

```text
https://github.com/TU_USUARIO/Unificador-PDF/releases/download/v2026.3/version.json
```

5. Recompila el instalador para que los clientes reciban el aviso.

## Como correr la app

### Desde Python

```powershell
& ".\.venv\Scripts\python.exe" ".\main.py"
```

### Ejecutable portable

```text
dist\UnificadorPDF.exe
```

### Instalador de Windows

Generar (una vez compilado, el archivo queda en la carpeta `release` del proyecto):

```text
release\UnificadorPDF-Setup.exe
```

Ese instalador registra el programa en Windows y crea el desinstalador (`unins000.exe` + entrada en Configuración → Aplicaciones).

Guia de compilacion, desinstalacion, SmartScreen y firma de codigo: [INSTALADOR_WINDOWS.md](INSTALADOR_WINDOWS.md)

**Si Windows bloquea el instalador:** [INSTALAR_SI_WINDOWS_BLOQUEA.md](INSTALAR_SI_WINDOWS_BLOQUEA.md)

## Desarrollo futuro

Guia paso a paso para herramientas PDF y mejoras de UX. Muchas ya están implementadas; el documento sigue siendo la referencia para IA:

[ROADMAP_IMPLEMENTACION_IA.md](ROADMAP_IMPLEMENTACION_IA.md)

## Sistema de licencias

La app usa una licencia local, offline y firmada digitalmente.

Eso significa:

- no necesita internet para validar
- la licencia puede expirar
- la licencia puede ir ligada a una maquina especifica
- la app verifica la firma digital antes de abrir

## Como funciona

Hay dos llaves:

1. `llave privada`
   Sirve para generar licencias validas. Solo el dueño del programa debe tenerla.

2. `llave publica`
   Va embebida dentro de la app y sirve para verificar que la licencia sea autentica.

En este proyecto:

- la validacion principal vive en `Src/Model/license_guard.py`
- la llave publica vive en `Src/config/license_public.py`
- la llave privada se guarda en `.secrets/license_ed25519_private.pem`

## Flujo real de uso

### Para el dueño del sistema

1. Conserva la llave privada.
2. Genera una licencia para un cliente.
3. Le comparte al cliente el texto de la licencia.

### Para el cliente

1. Abre la app.
2. Ve la pantalla de activacion.
3. Copia el `ID del equipo` que aparece en pantalla.
4. Te lo manda.
5. Recibe su licencia.
6. La pega en el campo `Licencia`.
7. Presiona `Activar y abrir`.

Cuando la licencia es valida, la app la guarda localmente y ya no la vuelve a pedir en cada arranque.

## Donde se guarda la licencia activada

En Windows se guarda en:

```text
%APPDATA%\UnificadorPDF\activation.dat
```

El boton `Borrar licencia local` solo elimina esa activacion local para que la app vuelva a pedir licencia.

## Inicializar llaves

Si es la primera vez que usaras el sistema de licencias, genera el par de llaves con:

```powershell
& ".\.venv\Scripts\python.exe" ".\init_license_keys.py"
```

Eso crea:

- `.secrets/license_ed25519_private.pem`
- `Src/config/license_public.py`

### Regenerar llaves

```powershell
& ".\.venv\Scripts\python.exe" ".\init_license_keys.py" --force
```

Importante:

- si regeneras llaves, las licencias anteriores dejan de servir
- despues debes volver a construir el ejecutable

## Generar licencias

La licencia ya se puede emitir usando el mismo `ID del equipo` que la app le muestra al cliente.

### Licencia para la maquina actual

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente Demo" --days 30 --machine CURRENT
```
veo que anotar 3 puntos es arriesgado pero es mejor anotar de dos en dos
`CURRENT` usa automaticamente el `ID del equipo` de la maquina donde ejecutas el comando.

### Licencia para un cliente remoto usando su ID

Si el cliente te manda un ID como este:

```text
AD71-F994-F6EB-8A1C-4751
```

entonces generas la licencia asi:

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente Demo" --days 30 --machine "AD71-F994-F6EB-8A1C-4751"
```

### Guardar licencia en archivo

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente Demo" --days 30 --machine CURRENT --out ".\cliente-demo.license"
```

### Licencia abierta para cualquier maquina

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente General" --days 30 --machine ANY
```

### Licencia con fecha exacta

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente Demo" --expires 2026-12-31 --machine CURRENT
```

## Que valida la app

Cuando pegas una licencia, la app revisa:

- que el formato sea correcto
- que la firma digital sea valida
- que la licencia pertenezca al producto correcto
- que no este vencida
- que la licencia corresponda a la maquina correcta, si no es `ANY`

Si todo pasa, la activacion se guarda localmente.

## Seguridad

Este esquema es mucho mejor que un PIN fijo, porque usa firma digital real.

Pero hay que tener claro que:

- sigue siendo una app local
- no existe proteccion perfecta del lado cliente
- la licencia sirve para control comercial y operativo, no para blindaje absoluto

## Archivo mas importante

No pierdas este archivo:

```text
.secrets/license_ed25519_private.pem
```

Si lo pierdes:

- ya no podras generar nuevas licencias con esa llave

Si alguien mas lo obtiene:

- podria emitir licencias validas para tu aplicacion

## Impresion y si no sale papel

La app envia el PDF unido a la **cola de impresion de Windows** (motor SumatraPDF embebido). Eso **no garantiza** que la impresora fisica ya haya soltado la hoja: la cola puede estar pausada, con error, o el driver puede tardar (sobre todo con muchos trabajos o duplex).

El merge con **XML** primero convierte el XML a PDF con el navegador; el resultado final es un **solo archivo** `unificado.pdf`. La ruta de impresion es la misma que para PDFs solo; si algo falla, suele ser **tamaño/paginas del PDF** o **impresora/cola**, no un "modo XML" distinto en la impresion.

### Pasos de diagnostico

| Paso | Que probar |
|------|------------|
| A | Abre el mismo `unificado.pdf` en **Edge** y mandalo a imprimir a la misma impresora. Si ahi tampoco imprime, el problema es **archivo o impresora**, no solo la app. |
| B | Une **solo PDFs** (sin XML) e imprime desde la app. Si eso si funciona, compara **tamano y paginas** del PDF y vacia la cola entre pruebas. |
| C | Revisa en Windows la cola de la impresora (trabajos en error o duplicados) y las preferencias del driver (duplex, bandeja). |

En el **registro de actividad** veras lineas `Listo para enviar a cola` con paginas y MB antes de cada envio; sirven para correlacionar con fallos del driver.

## Build de release

### Solo ejecutable

```powershell
& powershell -ExecutionPolicy Bypass -File ".\build_exe.ps1"
```

### Ejecutable + instalador

```powershell
& powershell -ExecutionPolicy Bypass -File ".\build_release.ps1"
```

Salida esperada:

- `dist\UnificadorPDF.exe`
- `release\UnificadorPDF-Setup.exe`

## Notas de plataforma

La fase actual esta orientada a Windows.

Partes del sistema dependen de:

- `pywin32`
- Microsoft Excel / Word via COM
- Chrome o Edge para `XML -> PDF`

Por eso el comportamiento de produccion esta pensado primero para Windows.

Qué trae una licencia
La licencia contiene datos como:

nombre del cliente
fecha de expiración
producto (UnificadorPDF)
equipo permitido
serial interno
features
Eso se arma y valida en Src/Model/license_guard.py.

Tambien algo nuevo es que puede imprimir en volumen todavia no le eh calado al 100 

entonce la cosa es esa tu persona del futuro puedes lograrlo no le heches ganas la verdad solo disfruta la vida
se que quieres esos millones pero esos millones aqui no los consigues 

a veces existen como que errores en los pdf que todavia no eh manejado 


entonces

entonces como p

PDF unificador 


imprimir con stack overflow mira lo que puedo es hacer lo siguiente quitar esa parte o solo quedarme con draftea la verdad es que estoy decepcionado totalmente de playdoit la verdad osea de verdad que no tengo nada que hacer con esa parte 


endonde