# Activar licencia

Guia rapida para activar el programa con licencia local.

## 1. El cliente abre la app

Ejecuta:

```text
dist\UnificadorPDF.exe
```

Si no hay licencia activa, la app muestra la pantalla **Activar licencia**.

## 2. El cliente copia el ID del equipo

En esa pantalla aparece el campo:

```text
ID del equipo
```

El cliente debe copiar ese ID y mandartelo.

Ejemplo:

```text
AD71-F994-F6EB-8A1C-4751
```

## 3. Tu generas la licencia

Desde la carpeta del proyecto, usa:

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Nombre Cliente" --days 30 --machine "ID-DEL-EQUIPO"
```

Ejemplo real:

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente Demo" --days 30 --machine "AD71-F994-F6EB-8A1C-4751"
```

El comando imprime un texto largo de licencia. Ese texto empieza con:

```text
UPDF1.
```

Ese texto completo es lo que le mandas al cliente.

## 4. Guardar la licencia en archivo

Si prefieres guardar la licencia en un archivo `.license`:

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente Demo" --days 30 --machine "AD71-F994-F6EB-8A1C-4751" --out ".\.secrets\cliente-demo.license"
```

Luego abres ese archivo y copias todo el contenido.

## 5. El cliente activa

El cliente pega la licencia completa en el campo:

```text
Licencia
```

Despues presiona:

```text
Activar y abrir
```

Si la licencia es valida, la app abre normalmente y ya no la pide en cada inicio.

## 6. Donde queda guardada la activacion

En Windows, la licencia activada queda guardada en:

```text
%APPDATA%\UnificadorPDF\activation.dat
```

Ese archivo es local de esa maquina.

## 7. Borrar o cambiar licencia

En la pantalla de activacion existe el boton:

```text
Borrar licencia local
```

Eso elimina la activacion guardada en esa computadora y permite pegar otra licencia.

## 8. Licencia para la maquina actual

Si estas generando licencia para tu misma computadora de pruebas:

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente Demo" --days 30 --machine CURRENT
```

`CURRENT` usa automaticamente el ID del equipo donde estas ejecutando el comando.

## 9. Licencia para cualquier maquina

Si necesitas una licencia que no este ligada a un equipo especifico:

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente General" --days 30 --machine ANY
```

Usala con cuidado: una licencia `ANY` puede funcionar en cualquier computadora.

## 10. Errores comunes

### "Esta licencia fue emitida para otro equipo"

La licencia se genero con un `ID del equipo` distinto.

Solucion: pide de nuevo el `ID del equipo` que muestra la app y genera otra licencia con ese ID.

### "Tu licencia vencio"

La fecha de expiracion ya paso.

Solucion: genera una licencia nueva con mas dias o con fecha exacta:

```powershell
& ".\.venv\Scripts\python.exe" ".\generate_license.py" --licensee "Cliente Demo" --expires 2026-12-31 --machine "ID-DEL-EQUIPO"
```

### "La firma digital de la licencia no es valida"

La licencia fue modificada, copiada incompleta o se regeneraron las llaves.

Solucion: vuelve a generar y copiar la licencia completa.

## 11. Archivo importante

No pierdas este archivo:

```text
.secrets\license_ed25519_private.pem
```

Ese archivo es la llave privada. Sirve para generar licencias validas.

Si lo pierdes, ya no podras generar nuevas licencias compatibles con la llave publica actual de la app.
