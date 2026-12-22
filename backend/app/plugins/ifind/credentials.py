"""TSP credential lookup for the iFinD refresh token."""

from app import secrets_store

REFRESH_TOKEN_FIELD = "ifind_api_key"
REFRESH_TOKEN_ENV = "IFIND_API_KEY"


def get_refresh_token() -> str:
    return secrets_store.get_env_backed_secret(REFRESH_TOKEN_FIELD, REFRESH_TOKEN_ENV)
