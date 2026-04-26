"""
secrets.py — Secret resolution with env var override for cross-cloud deployment.

Resolution order for every secret name:
  1. Environment variable (mapped via _ENV_MAP) — used by AWS ECS deployment
  2. Google Cloud Secret Manager — used by GCP Cloud Run deployment (unchanged)

This keeps the GCP deployment fully intact while allowing AWS to supply secrets
through ECS task definition environment variables instead of Secret Manager.
"""

import os
from google.cloud import secretmanager

_PROJECT_ID = "boston-rerouting"
_cache: dict[str, str] = {}
_client: secretmanager.SecretManagerServiceClient | None = None

_ENV_MAP: dict[str, str] = {
    "google-server-api-key":      "GOOGLE_SERVER_API_KEY",
    "openweather-api-key":        "OPENWEATHER_API_KEY",
    "google-maps-api-key":        "GOOGLE_MAPS_API_KEY",
    "cloudsql-postgres-password": "CLOUDSQL_POSTGRES_PASSWORD",
    "export-admin-token":         "EXPORT_ADMIN_TOKEN",
    "gemini-api-key":             "GEMINI_API_KEY",
}


def _get_client() -> secretmanager.SecretManagerServiceClient:
    global _client
    if _client is None:
        _client = secretmanager.SecretManagerServiceClient()
    return _client


def get_secret(name: str) -> str:
    """Return the value of a secret, checking env vars before Secret Manager.

    Args:
        name: The GCP secret name (e.g. "google-server-api-key").

    Returns:
        The secret value as a plain string.

    Raises:
        google.api_core.exceptions.NotFound: If not in env var and not in Secret Manager.
        google.api_core.exceptions.PermissionDenied: If Secret Manager access is denied.
    """
    env_var = _ENV_MAP.get(name)
    if env_var:
        value = os.environ.get(env_var, "").strip()
        if value:
            return value

    if name not in _cache:
        secret_path = f"projects/{_PROJECT_ID}/secrets/{name}/versions/latest"
        response = _get_client().access_secret_version(name=secret_path)
        _cache[name] = response.payload.data.decode("utf-8").strip()
    return _cache[name]
