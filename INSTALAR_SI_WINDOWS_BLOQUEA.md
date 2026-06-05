# Windows bloqueó el instalador — qué hacer

Si al abrir `UnificadorPDF-Setup.exe` ves **"Windows protegió tu PC"**, el antivirus lo puso en cuarentena o el archivo no arranca, **no significa que el programa esté infectado**. Es muy habitual en software empaquetado con Python (PyInstaller) **sin certificado de firma de código** comprado.

Sigue los pasos **en orden**. En la mayoría de casos basta con el 1 y el 2.

---

## 1. SmartScreen (pantalla azul)

Mensaje típico: *"Se detectó un archivo desconocido"* / *"Windows protegió tu PC"*.

1. **No** cierres la ventana todavía.
2. Clic en **Más información** (a veces está abajo, en letra pequeña).
3. Aparece el botón **Ejecutar de todas formas** → clic ahí.
4. Continúa el asistente de instalación normal.

Si no ves "Más información", el bloqueo puede ser del antivirus (paso 3) o política de empresa (paso 5).

---

## 2. Archivo descargado de internet (bloqueo "Oculto")

Windows marca archivos de Chrome, Edge, WhatsApp, correo, etc. con una zona de seguridad extra.

1. Clic derecho en `UnificadorPDF-Setup.exe` → **Propiedades**.
2. Abajo, si aparece: **"Este archivo proviene de otro equipo..."** → marca **Desbloquear** → **Aceptar**.
3. Vuelve a ejecutar el instalador.

En PowerShell (desde la carpeta del proyecto):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\unblock_setup.ps1
```

---

## 3. Microsoft Defender (cuarentena)

1. **Configuración** → **Privacidad y seguridad** → **Seguridad de Windows** → **Protección contra virus y amenazas**.
2. **Historial de protección** → busca `UnificadorPDF-Setup.exe` o `UnificadorPDF.exe`.
3. **Acciones** → **Permitir** / **Restaurar**.
4. Vuelve a ejecutar el instalador (y el paso 1 si SmartScreen vuelve a salir).

**Exclusión temporal (solo en tu PC de desarrollo):**

- En la misma sección: **Administrar configuración** → **Exclusiones** → agregar la carpeta `release\` del proyecto (no recomendado en PCs de clientes finales).

---

## 4. Instalar sin el Setup (alternativa)

Si el instalador sigue bloqueado pero confías en el archivo que **tú mismo compilaste**:

1. Usa el portable: `dist\UnificadorPDF.exe` (misma app, sin asistente de instalación).
2. Cópialo a una carpeta fija, por ejemplo:  
   `C:\Users\TU_USUARIO\AppData\Local\Programs\UnificadorPDF\`
3. Crea un acceso directo manual al escritorio si lo necesitas.

No aparecerá en "Aplicaciones instaladas" ni habrá desinstalador automático; para quitarlo, borra la carpeta.

---

## 5. PC de empresa o escuela

Si **no** aparece "Ejecutar de todas formas" o IT bloquea `.exe` desconocidos:

- Pide a sistemas que **permitan** `UnificadorPDF-Setup.exe` o que instalen el portable firmado internamente.
- La solución definitiva para clientes es **firmar el instalador** con certificado Code Signing (ver [INSTALADOR_WINDOWS.md](INSTALADOR_WINDOWS.md)).

---

## 6. Solución definitiva para distribuir a clientes

| Medida | Efecto |
|--------|--------|
| Certificado **Code Signing** (OV/EV) + `build_sign.ps1` | Reduce mucho SmartScreen y aumenta confianza |
| Mismo enlace / mismo nombre de archivo siempre | Ayuda a reputación limitada sin firma |
| Reportar falso positivo en [VirusTotal](https://www.virustotal.com) | Identificar qué antivirus alertan |

Sin certificado, **cada cliente** puede ver el aviso la primera vez; es esperado, no un error de tu build.

---

## Verificar que el archivo es el tuyo

Tras `build_release.ps1`, compara la huella SHA256 que imprime la consola con la del archivo que instalas:

```powershell
Get-FileHash ".\release\UnificadorPDF-Setup.exe" -Algorithm SHA256
```

Si los hashes coinciden con el build que generaste, el bloqueo es de política de Windows, no de un archivo distinto o corrupto.
