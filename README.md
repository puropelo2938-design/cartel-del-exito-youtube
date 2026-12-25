# El Cartel del Éxito — Automatización Google Drive → YouTube

Sistema gratuito 24/7 con **GitHub Actions** que revisa tu carpeta de **Google Drive** cada 15 minutos, genera o lee el **título, descripción y hashtags**, sube cada video nuevo a tu canal de **YouTube** y lo mueve a la carpeta de **Publicados** para no repetirlo.

## Cómo funciona en el día a día

1. Creas tu video en **Gemini** en el celular y lo guardas en la carpeta **`Pendientes`** de Google Drive.
2. **Opcional:** si también quieres controlar el texto exacto, sube un archivo `.json` con el **mismo nombre** que el video (mira `ejemplo_video.json`). Si **no** subes `.json`, el script usa la **API de Gemini** para analizar el video y crear automáticamente el título, la descripción y los hashtags.
3. Cada ~15 minutos (o al pulsar **Run workflow** en GitHub), el sistema:
   - Descarga el video nuevo desde Drive.
   - Obtiene/genera título, descripción, hashtags y tags.
   - Lo sube a YouTube (**El Cartel del Éxito**).
   - Mueve el video (y su `.json`) a la carpeta **`Publicados`**.

---

## Configuración (se hace una sola vez)

### 1. Crear 2 carpetas en Google Drive
Crea estas carpetas en tu Google Drive:
- `El Cartel del Exito - Pendientes`
- `El Cartel del Exito - Publicados`

Abre cada carpeta y copia el **ID** que aparece al final de la URL:
`https://drive.google.com/drive/folders/ESTE_ES_EL_ID`

### 2. Configurar Google Cloud (YouTube API + Drive API)
1. Ve a [Google Cloud Console](https://console.cloud.google.com/) y crea un proyecto nuevo (ej. `cartel-exito-uploader`).
2. En **APIs y servicios → Biblioteca**, habilita:
   - **Google Drive API**
   - **YouTube Data API v3**
3. En **APIs y servicios → Pantalla de consentimiento de OAuth**:
   - Tipo de usuario: **Externo**.
   - Agrega tu correo de Gmail en **Usuarios de prueba**.
   - Agrega los permisos (*scopes*): `.../auth/drive` y `.../auth/youtube.upload`.
4. En **APIs y servicios → Credenciales → Crear credenciales → ID de cliente de OAuth**:
   - Tipo de aplicación: **App de escritorio** (*Desktop app*).
   - Descarga el archivo JSON y guárdalo en la raíz de este proyecto como `client_secret.json`.

> **Importante:** Nunca subas `client_secret.json` ni `.env` a GitHub (ya están protegidos en `.gitignore`).

### 3. Obtener tu `GOOGLE_REFRESH_TOKEN` (en tu PC)
En la carpeta del proyecto ejecuta:

```powershell
python -m pip install -r requirements.txt
python scripts/get_refresh_token.py
```

Se abrirá el navegador. Inicia sesión con la cuenta dueña del canal **El Cartel del Éxito** y acepta los permisos. La consola imprimirá:
- `GOOGLE_CLIENT_ID`
- `GOOGLE_CLIENT_SECRET`
- `GOOGLE_REFRESH_TOKEN`

### 4. (Opcional pero recomendado) API Key gratuita de Gemini
Para que el script genere automáticamente el título, la descripción y los hashtags cuando no subas `.json`:
1. Ve a [Google AI Studio](https://aistudio.google.com/apikey).
2. Crea una API Key gratuita y guárdala como `GEMINI_API_KEY`.

### 5. Subir este proyecto a GitHub y agregar los Secrets
1. Crea un repositorio **privado** en GitHub y sube todos estos archivos.
2. En tu repositorio, ve a **Settings → Secrets and variables → Actions → New repository secret** y agrega:
   - `GOOGLE_CLIENT_ID`
   - `GOOGLE_CLIENT_SECRET`
   - `GOOGLE_REFRESH_TOKEN`
   - `DRIVE_PENDING_FOLDER_ID`
   - `DRIVE_PUBLISHED_FOLDER_ID`
   - `GEMINI_API_KEY` *(opcional)*

### 6. Probar antes de publicar de verdad
1. Sube un video de prueba a la carpeta `Pendientes` en Google Drive.
2. En GitHub ve a la pestaña **Actions → Drive a YouTube - El Cartel del Exito → Run workflow**.
3. Marca la casilla **`dry_run`** para probar todo sin subir ni mover el video.
4. Cuando veas en el log que el título, descripción y tags salen bien, vuelve a ejecutarlo con `dry_run` desmarcado.

---

## Notas importantes
- **Privacidad inicial:** Por defecto `DEFAULT_PRIVACY_STATUS` está en `private` (privado) para que revises los primeros videos antes de hacerlos públicos. Ten en cuenta que en proyectos nuevos de Google Cloud sin auditoría, YouTube API mantiene las subidas en **privado** hasta completar la verificación de la app.
- **Límite de cuota de YouTube:** La cuota gratuita diaria permite subir aproximadamente ~6 videos por día. El límite `MAX_VIDEOS_PER_RUN` está en `3` por ejecución para ir seguro.
- **¿Quieres que corra más seguido?** En `.github/workflows/drive-to-youtube.yml`, puedes cambiar `'*/15 * * * *'` a `'*/5 * * * *'` (mínimo permitido por GitHub Actions).
- **Si el `refresh_token` caduca a los 7 días:** Ocurre cuando la pantalla de consentimiento de OAuth en Google Cloud está en modo *Testing*. Puedes volver a generar el token o pasar la app a *In production* en Google Cloud Console (si solo la usas con tu propia cuenta).
