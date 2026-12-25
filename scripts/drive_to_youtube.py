#!/usr/bin/env python3
"""
Automatizacion Google Drive -> YouTube ("El Cartel del Exito").

Flujo:
1. Busca videos nuevos en la carpeta DRIVE_PENDING_FOLDER_ID de Google Drive.
2. Si existe un archivo <nombre_del_video>.json en la misma carpeta, usa ese titulo,
   descripcion, hashtags y tags.
3. Si NO existe .json y esta configurado GEMINI_API_KEY, usa la API de Gemini
   para generar titulo, descripcion, hashtags y tags automaticamente.
4. Sube el video a YouTube usando YouTube Data API v3 (carga resumable con reintentos).
5. Mueve el video (y su .json si existe) a DRIVE_PUBLISHED_FOLDER_ID para no repetirlo.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/youtube.upload",
]

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
RETRIABLE_STATUS_CODES = {429, 500, 502, 503, 504}
DEFAULT_HASHTAGS = ["#ElCartelDelExito", "#Exito", "#Disciplina", "#Mentalidad", "#Shorts"]
ALLOWED_PRIVACY = {"public", "unlisted", "private"}


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "si", "y", "on"}


def require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Falta la variable de entorno obligatoria: {name}")
    return value


def build_credentials(refresh_token: str | None = None, scopes: list[str] | None = None) -> Credentials:
    creds = Credentials(
        token=None,
        refresh_token=refresh_token or require_env("GOOGLE_REFRESH_TOKEN"),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=require_env("GOOGLE_CLIENT_ID"),
        client_secret=require_env("GOOGLE_CLIENT_SECRET"),
        scopes=scopes or SCOPES,
    )
    creds.refresh(Request())
    return creds


def list_folder_files(drive_service: Any, folder_id: str) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    page_token: str | None = None
    query = f"'{folder_id}' in parents and trashed = false"

    while True:
        resp = (
            drive_service.files()
            .list(
                q=query,
                fields="nextPageToken, files(id, name, mimeType, size, createdTime)",
                orderBy="createdTime asc",
                pageSize=100,
                pageToken=page_token,
            )
            .execute()
        )
        files.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    return files


def download_drive_file(drive_service: Any, file_id: str, dest_path: Path) -> None:
    request = drive_service.files().get_media(fileId=file_id)
    with dest_path.open("wb") as fh:
        downloader = MediaIoBaseDownload(fh, request, chunksize=8 * 1024 * 1024)
        done = False
        while not done:
            _, done = downloader.next_chunk()


def download_drive_json(drive_service: Any, file_id: str) -> dict[str, Any]:
    request = drive_service.files().get_media(fileId=file_id)
    buffer = io.BytesIO()
    downloader = MediaIoBaseDownload(buffer, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    text = buffer.getvalue().decode("utf-8-sig")
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("El archivo JSON de metadatos debe ser un objeto JSON ({...}).")
    return data


def move_drive_file(
    drive_service: Any,
    file_id: str,
    from_folder_id: str,
    to_folder_id: str,
) -> None:
    drive_service.files().update(
        fileId=file_id,
        addParents=to_folder_id,
        removeParents=from_folder_id,
        fields="id, parents",
    ).execute()


def clean_filename_title(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"[_\-]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem[:100] if stem else "Nuevo video"


def normalize_hashtags(raw: Any) -> list[str]:
    if isinstance(raw, str):
        items = re.split(r"[\s,]+", raw.strip())
    elif isinstance(raw, list):
        items = [str(x).strip() for x in raw]
    else:
        return []

    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not item:
            continue
        tag = item if item.startswith("#") else f"#{item}"
        tag = re.sub(r"\s+", "", tag)
        key = tag.lower()
        if key not in seen:
            seen.add(key)
            result.append(tag)
    return result


def normalize_tags(raw: Any) -> list[str]:
    if isinstance(raw, str):
        items = [x.strip() for x in raw.split(",")]
    elif isinstance(raw, list):
        items = [str(x).strip() for x in raw]
    else:
        return []

    cleaned: list[str] = []
    total_len = 0
    seen: set[str] = set()
    for item in items:
        tag = item.lstrip("#").strip()
        if not tag:
            continue
        key = tag.lower()
        if key in seen:
            continue
        # YouTube limita la longitud total combinada de tags a 500 caracteres
        if total_len + len(tag) + (1 if cleaned else 0) > 480:
            break
        seen.add(key)
        cleaned.append(tag)
        total_len += len(tag) + (1 if len(cleaned) > 1 else 0)
    return cleaned


def extract_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_match = re.search(r"(\{.*\})", cleaned, flags=re.DOTALL)
        if brace_match:
            cleaned = brace_match.group(1)
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("La respuesta de Gemini no es un objeto JSON valido.")
    return data


def generate_metadata_with_gemini(
    video_path: Path,
    original_filename: str,
    channel_name: str,
) -> dict[str, Any] | None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    from google import genai  # type: ignore

    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
    analyze_video = env_bool("GEMINI_ANALYZE_VIDEO", True)

    client = genai.Client(api_key=api_key)
    prompt = (
        f"Eres el estratega de contenido del canal de YouTube '{channel_name}'. "
        f"Genera metadatos atractivos y naturales en espanol para este video "
        f"(nombre original del archivo: '{original_filename}').\n\n"
        "Responde UNICAMENTE con un objeto JSON valido con estas claves exactas:\n"
        '{\n'
        '  "title": "Titulo llamativo y claro (maximo 95 caracteres, sin emojis excesivos)",\n'
        '  "description": "Descripcion de 2 a 4 lineas que invite a ver y suscribirse",\n'
        '  "hashtags": ["#ElCartelDelExito", "#hashtag2", "#hashtag3", "#hashtag4", "#hashtag5"],\n'
        '  "tags": ["etiqueta 1", "etiqueta 2", "etiqueta 3", "etiqueta 4", "etiqueta 5"]\n'
        "}\n"
        "Si parece un video corto vertical (Short), incluye #Shorts en hashtags."
    )

    uploaded_file = None
    try:
        contents: list[Any] = [prompt]
        if analyze_video and video_path.stat().st_size <= 95 * 1024 * 1024:
            print(f"  [Gemini] Subiendo video temporalmente para analisis ({model})...")
            uploaded_file = client.files.upload(file=str(video_path))
            # Esperar a que Gemini procese el archivo de video
            for _ in range(36):
                status = client.files.get(name=uploaded_file.name)
                state = getattr(status.state, "name", str(status.state))
                if state == "ACTIVE":
                    break
                if state == "FAILED":
                    raise RuntimeError("Gemini fallo al procesar el video.")
                time.sleep(5)
            contents.insert(0, uploaded_file)
        else:
            print(f"  [Gemini] Generando metadatos desde el nombre del archivo ({model})...")

        response = client.models.generate_content(
            model=model,
            contents=contents,
        )
        return extract_json_object(response.text or "")
    except Exception as exc:
        print(f"  [Gemini] No se pudieron generar metadatos automaticamente: {exc}")
        return None
    finally:
        if uploaded_file is not None:
            try:
                client.files.delete(name=uploaded_file.name)
            except Exception:
                pass


def build_final_metadata(
    raw_meta: dict[str, Any] | None,
    original_filename: str,
    channel_name: str,
) -> dict[str, Any]:
    default_privacy = os.getenv("DEFAULT_PRIVACY_STATUS", "private").strip().lower()
    if default_privacy not in ALLOWED_PRIVACY:
        default_privacy = "private"

    default_category = os.getenv("DEFAULT_CATEGORY_ID", "22").strip() or "22"
    default_made_for_kids = env_bool("DEFAULT_MADE_FOR_KIDS", False)

    meta = raw_meta or {}
    title = str(meta.get("title") or "").strip() or clean_filename_title(original_filename)
    title = title[:100]

    description = str(meta.get("description") or "").strip()
    if not description:
        description = f"Nuevo video de {channel_name}. Suscribete para mas contenido."

    hashtags = normalize_hashtags(meta.get("hashtags"))
    if not hashtags:
        hashtags = DEFAULT_HASHTAGS

    # Anadir solo los hashtags que aun no aparezcan en la descripcion
    desc_lower = description.lower()
    missing_hashtags = [h for h in hashtags if h.lower() not in desc_lower]
    if missing_hashtags:
        description = f"{description}\n\n{' '.join(missing_hashtags)}"
    description = description[:5000]

    tags = normalize_tags(meta.get("tags"))
    if not tags:
        tags = normalize_tags([h.lstrip("#") for h in hashtags])

    privacy = str(meta.get("privacy_status") or default_privacy).strip().lower()
    if privacy not in ALLOWED_PRIVACY:
        privacy = default_privacy

    category_id = str(meta.get("category_id") or default_category).strip() or default_category
    made_for_kids = (
        bool(meta["made_for_kids"])
        if isinstance(meta.get("made_for_kids"), bool)
        else default_made_for_kids
    )

    return {
        "title": title,
        "description": description,
        "tags": tags,
        "privacy_status": privacy,
        "category_id": category_id,
        "made_for_kids": made_for_kids,
    }


def upload_to_youtube(
    youtube_service: Any,
    video_path: Path,
    metadata: dict[str, Any],
) -> str:
    body = {
        "snippet": {
            "title": metadata["title"],
            "description": metadata["description"],
            "tags": metadata["tags"],
            "categoryId": metadata["category_id"],
        },
        "status": {
            "privacyStatus": metadata["privacy_status"],
            "selfDeclaredMadeForKids": metadata["made_for_kids"],
        },
    }

    media = MediaFileUpload(
        str(video_path),
        chunksize=8 * 1024 * 1024,
        resumable=True,
    )
    request = youtube_service.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    retries = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                pct = int(status.progress() * 100)
                print(f"  [YouTube] Progreso de subida: {pct}%")
        except HttpError as exc:
            if exc.resp.status in RETRIABLE_STATUS_CODES and retries < 5:
                retries += 1
                wait = 2**retries
                print(f"  [YouTube] Error temporal HTTP {exc.resp.status}, reintentando en {wait}s...")
                time.sleep(wait)
                continue
            raise

    return response["id"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Sube videos nuevos de Google Drive a YouTube.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula el proceso sin subir videos a YouTube ni mover archivos en Drive.",
    )
    args = parser.parse_args()

    load_dotenv()

    pending_folder_id = require_env("DRIVE_PENDING_FOLDER_ID")
    published_folder_id = require_env("DRIVE_PUBLISHED_FOLDER_ID")
    channel_name = os.getenv("CHANNEL_NAME", "El Cartel del Éxito").strip() or "El Cartel del Éxito"
    max_videos = int(os.getenv("MAX_VIDEOS_PER_RUN", "3") or "3")

    print(f"Conectando con Google Drive y YouTube ({channel_name})...")
    drive_creds = build_credentials(
        refresh_token=require_env("GOOGLE_REFRESH_TOKEN"),
        scopes=["https://www.googleapis.com/auth/drive"],
    )
    yt_token = os.getenv("YOUTUBE_REFRESH_TOKEN", "").strip() or require_env("GOOGLE_REFRESH_TOKEN")
    yt_creds = build_credentials(
        refresh_token=yt_token,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    drive_service = build("drive", "v3", credentials=drive_creds, cache_discovery=False)
    youtube_service = build("youtube", "v3", credentials=yt_creds, cache_discovery=False)

    all_files = list_folder_files(drive_service, pending_folder_id)
    json_by_stem: dict[str, dict[str, Any]] = {}
    videos: list[dict[str, Any]] = []

    for f in all_files:
        name = f["name"]
        ext = Path(name).suffix.lower()
        stem = Path(name).stem.lower()
        if ext == ".json":
            json_by_stem[stem] = f
        elif ext in VIDEO_EXTENSIONS or str(f.get("mimeType", "")).startswith("video/"):
            videos.append(f)

    if not videos:
        print("No hay videos pendientes en Google Drive.")
        return 0

    print(f"Videos pendientes encontrados: {len(videos)} (limite por ejecucion: {max_videos})")

    processed = 0
    errors = 0
    for video_file in videos[:max_videos]:
        name = video_file["name"]
        stem = Path(name).stem.lower()
        sidecar_json = json_by_stem.get(stem)
        print(f"\n--- Procesando: {name} ---")

        with tempfile.TemporaryDirectory(prefix="yt_upload_") as tmp_dir:
            local_video_path = Path(tmp_dir) / name
            try:
                print("  [Drive] Descargando video...")
                download_drive_file(drive_service, video_file["id"], local_video_path)

                raw_meta: dict[str, Any] | None = None
                if sidecar_json is not None:
                    print(f"  [Drive] Usando metadatos de '{sidecar_json['name']}'")
                    raw_meta = download_drive_json(drive_service, sidecar_json["id"])
                else:
                    raw_meta = generate_metadata_with_gemini(local_video_path, name, channel_name)

                metadata = build_final_metadata(raw_meta, name, channel_name)
                print(f"  [Meta] Titulo: {metadata['title']}")
                print(f"  [Meta] Privacidad: {metadata['privacy_status']}")
                print(f"  [Meta] Tags ({len(metadata['tags'])}): {', '.join(metadata['tags'][:8])}")

                if args.dry_run:
                    print("  [DRY-RUN] Simulacion completada (no se subio ni se movio nada).")
                    print(f"  [DRY-RUN] Descripcion:\n{metadata['description']}")
                    processed += 1
                    continue

                print("  [YouTube] Subiendo video...")
                video_id = upload_to_youtube(youtube_service, local_video_path, metadata)
                print(f"  [YouTube] Subido con exito: https://youtu.be/{video_id}")

                move_drive_file(drive_service, video_file["id"], pending_folder_id, published_folder_id)
                if sidecar_json is not None:
                    move_drive_file(
                        drive_service,
                        sidecar_json["id"],
                        pending_folder_id,
                        published_folder_id,
                    )
                print("  [Drive] Archivo(s) movido(s) a la carpeta de Publicados.")
                processed += 1

            except Exception as exc:
                errors += 1
                print(f"  [ERROR] Fallo procesando '{name}': {exc}")

    print(f"\nResumen: {processed} procesado(s), {errors} error(es).")
    return 1 if errors > 0 and processed == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
