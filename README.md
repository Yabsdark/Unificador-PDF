# Unificador de PDFs - Version de prueba protegida

Esta rama incluye una version de prueba del ejecutable con control de acceso por contrasena y bloqueo persistente.

## Configuracion editable

La contrasena y la duracion se pueden modificar con el archivo `trial_config.json`.
Si el archivo no existe, la app usa valores internos por defecto y no crea el JSON automaticamente.

Campos principales:

- `password`: contrasena para entrar.
- `duration_minutes`: duracion total de la prueba.
- `max_attempts`: intentos fallidos permitidos antes de bloqueo.

## Reglas de la prueba

- El cronometro de prueba inicia en el primer acceso correcto.
- La prueba dura el tiempo definido en `duration_minutes` y solo se descuenta mientras la aplicacion esta abierta.
- Si cierras la app, el contador se pausa; al reabrir, continua desde el tiempo consumido.
- Al vencer el tiempo, la aplicacion queda bloqueada permanentemente en ese equipo/usuario.
- Si se ingresa mal la contrasena `max_attempts` veces, la aplicacion queda bloqueada permanentemente.

## Seguridad aplicada

- La contrasena se toma de `trial_config.json` y se valida internamente con derivacion PBKDF2-HMAC-SHA256.
- El estado de licencia/intentos se guarda cifrado de forma redundante y multiplataforma:
  - Windows:
    - `%LOCALAPPDATA%\UnificadorPDF\trial_state.dat`
    - `%APPDATA%\UnificadorPDF\trial_state.dat`
    - `HKCU\Software\UnificadorPDF\Trial` (valor `state_b64`)
  - macOS:
    - `~/Library/Application Support/UnificadorPDF/trial_state.dat`
    - `~/Library/Preferences/UnificadorPDF/trial_state.dat`
    - `~/Library/Caches/UnificadorPDF/trial_state.dat`
  - Linux:
    - `~/.local/share/UnificadorPDF/trial_state.dat`
    - `~/.config/UnificadorPDF/trial_state.dat`
    - `~/.cache/UnificadorPDF/trial_state.dat`
- Se aplica firma HMAC para detectar manipulacion del archivo de estado.
- En Windows, se usa DPAPI (`win32crypt`) para cifrado ligado al usuario/sistema.

## Nota

Esta implementacion es para pruebas internas de distribucion protegida. Para produccion real se recomienda un esquema de licenciamiento con servidor y firma asimetrica.

## Build del ejecutable

- Windows (PowerShell):
  - `./build_exe.ps1`
- Windows ofuscado con PyArmor:
  - `./build_exe.ps1 -Obfuscate`
- macOS (Terminal en Mac):
  - `chmod +x ./build_mac.sh`
  - `./build_mac.sh`

Nota: la opcion `-Obfuscator manglify` esta reservada pero aun no esta integrada en el script.
Nota: con licencia trial de PyArmor, la ofuscacion puede quedar limitada al entrypoint (`main.py`).
