#!/usr/bin/env python3
"""
Script de un solo uso para obtener el GOOGLE_REFRESH_TOKEN con permisos
de Google Drive y subida de videos a YouTube.

Uso:
  1. Descarga tu archivo client_secret.json (OAuth Desktop App) desde Google Cloud Console
     y colocalo en la raiz del proyecto.
  2. Ejecuta:
       python scripts/get_refresh_token.py
  3. Inicia sesion en el navegador con la cuenta Google dueña del canal "El Cartel del Exito"
     y de las carpetas de Google Drive.
  4. Copia los valores que imprime la consola a los Secrets de tu repositorio en GitHub.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

DRIVE_SCOPES = [
    "https://www.googleapis.com/auth/drive",
]
YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
SCOPES = DRIVE_SCOPES + YOUTUBE_SCOPES


def find_client_secret() -> Path:
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
        if path.exists():
            return path
        raise FileNotFoundError(f"No se encontro el archivo: {path}")

    root = Path(__file__).resolve().parent.parent
    candidates = sorted(root.glob("client_secret*.json"))
    if not candidates:
        raise FileNotFoundError(
            "No se encontro client_secret*.json en la raiz del proyecto.\n"
            "Descargalo desde Google Cloud Console -> APIs y servicios -> Credenciales."
        )
    return candidates[0]


def main() -> None:
    youtube_only = "--youtube-only" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--youtube-only"]
    sys.argv = [sys.argv[0]] + args

    secret_path = find_client_secret()
    with secret_path.open("r", encoding="utf-8") as f:
        raw = json.load(f)

    creds_section = raw.get("installed") or raw.get("web") or {}
    client_id = creds_section.get("client_id", "")
    client_secret = creds_section.get("client_secret", "")

    selected_scopes = YOUTUBE_SCOPES if youtube_only else SCOPES
    label = "YOUTUBE_REFRESH_TOKEN" if youtube_only else "GOOGLE_REFRESH_TOKEN"

    flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), selected_scopes)
    creds = flow.run_local_server(
        port=0,
        access_type="offline",
        prompt="consent select_account",
    )

    if not creds.refresh_token:
        print(
            "\nADVERTENCIA: Google no devolvio refresh_token.\n"
            "Revoca el permiso previo en https://myaccount.google.com/permissions "
            "y vuelve a ejecutar este script."
        )
        sys.exit(1)

    try:
        from googleapiclient.discovery import build

        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        ch_resp = yt.channels().list(part="snippet", mine=True).execute()
        items = ch_resp.get("items", [])
        if items:
            print("\n=== CANAL DE YOUTUBE CONECTADO ===")
            for ch in items:
                print(f"Nombre: {ch['snippet'].get('title')} | ID: {ch['id']}")
            print("==================================\n")
        else:
            print("\nADVERTENCIA: No se encontro ningun canal de YouTube en esta cuenta.\n")
    except Exception as exc:
        print(f"\n(No se pudo verificar el nombre del canal: {exc})\n")

    print("\n=== COPIA ESTOS VALORES EN GITHUB -> SETTINGS -> SECRETS -> ACTIONS ===\n")
    print(f"GOOGLE_CLIENT_ID={client_id}")
    print(f"GOOGLE_CLIENT_SECRET={client_secret}")
    print(f"{label}={creds.refresh_token}")
    print("\n=====================================================================\n")


if __name__ == "__main__":
    main()
