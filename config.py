"""Configuration de l'application, lue depuis les variables d'environnement.

Trois configurations :
  - ``development`` : SQLite dans ``instance/database.db`` (par défaut)
  - ``testing``     : SQLite en mémoire, pour la suite de tests
  - ``production``  : PostgreSQL via ``DATABASE_URL`` (Render / Supabase)

Aucun secret n'est codé en dur dans le dépôt. La configuration ``production``
est construite à la demande afin qu'un import du module ne échoue jamais
à cause d'une variable d'environnement manquante.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"

# Charge le fichier .env s'il existe (optionnel : aucun paquet obligatoire).
try:  # pragma: no cover - dépend de l'environnement
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except ImportError:  # pragma: no cover
    pass


def sanitize_database_url(url: str) -> str:
    """Nettoie une URL de base de données coming de l'environnement.

    Deux correction utiles, qui évite des messages d'erreur incompréhensibles :

    1. les espaces autour de la valeur (souvent introduits en collant depuis un
       tableau de bord) ;
    2. les crochets autour du mot de passe. En copiant une ligne de connexion
       depuis certains interfaces, on obtient parfois ``:([mot-de-passe])@hôte``.
       Or un crochets dans la partie « autorité » de l'URL fait échouer
       l'analyse de l'URL elle-même (Python lève une ``ValueError`` sur
       ``urlsplit``) avant même que la connexion ne soit tentée.

    Les identifiants ne sont jamais modifiés, seulement leur habillage.
    """
    cleaned = (url or "").strip().strip('"').strip("'")
    match = re.match(
        r"^(?P<prefix>[a-zA-Z0-9+]+://[^:@/]+:)(?P<password>\[[^\]]*\]|[^@]*)(?P<suffix>@.*)$",
        cleaned,
    )
    if match:
        password = match.group("password").strip("[]\"'")
        cleaned = f"{match.group('prefix')}{password}{match.group('suffix')}"
    return cleaned


def normalize_database_url(url: str) -> str:
    """Normalise une URL de base de données pour SQLAlchemy.

    Render et Supabase fournissent souvent des URL ``postgres://`` ou
    ``postgresql://``. On force le driver ``psycopg`` (psycopg 3).
    """
    cleaned = sanitize_database_url(url)
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def describe_database_url(url: str) -> dict[str, object]:
    """Décrit une URL de base de données SANS jamais révéler de secret.

    Utilisé par la commande ``flask check-db`` et par les messages d'erreur :
    seuls le schéma, la présence des identifiants et la base sont exposés.
    """
    cleaned = sanitize_database_url(url)
    match = re.match(
        r"^(?P<scheme>[a-zA-Z0-9+]+)://"
        r"(?:(?P<user>[^:@/]*)(?::(?P<password>[^@]*))?@)?"
        r"(?P<host>[^:/?]*)(?::(?P<port>\d+))?"
        r"(?P<path>/[^?]*)?",
        cleaned,
    )
    if not match:
        return {"scheme": None, "valid": False}

    parts = match.groupdict()
    return {
        "scheme": parts["scheme"],
        "user": parts["user"] or "",
        "has_password": bool(parts["password"]),
        "host": parts["host"] or "",
        "port": parts["port"] or "",
        "database": (parts["path"] or "").lstrip("/"),
        # Indicatif calculé sur la valeur BRUTE : sans cela, il serait
        # toujours False puisque l'URL a déjà été nettoyée au-dessus.
        "had_brackets": "[" in url or "]" in url,
        "valid": True,
    }


def mask_database_url(url: str) -> str:
    """Version affichable d'une URL : les identifiants sont remplacés par « *** »."""
    return re.sub(r"://([^@/]*@)", r"://***@", sanitize_database_url(url))



class BaseConfig:
    """Réglages communs à toutes les configurations."""

    SECRET_KEY = os.environ.get("SECRET_KEY") or os.environ.get("FLASK_SECRET_KEY")

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS: dict = {}

    # Durée de la session de connexion (24 h).
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 24

    # Longueur maximale acceptée pour une URL de source.
    MAX_SOURCE_URL_LENGTH = 2000

    # Longueur maximale d'une requête HTTP (1 Moctet) : les formulaires
    # de cette application sont très petits, cela bloque les abus.
    MAX_CONTENT_LENGTH = 1 * 1024 * 1024

    # Cookies de session.
    SESSION_COOKIE_NAME = "wro_voting_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False


class DevelopmentConfig(BaseConfig):
    DEBUG = True
    SQLALCHEMY_DATABASE_URI = normalize_database_url(
        os.environ.get("DATABASE_URL")
        or "sqlite:///" + str(INSTANCE_DIR / "database.db").replace("\\", "/")
    )
    # Clé de développement uniquement : les sessions sont invalidées à chaque
    # redémarrage. En production, build_production_config() refuse de démarrer
    # sans SECRET_KEY.
    SECRET_KEY = BaseConfig.SECRET_KEY or "dev-insecure-key-change-me"


class TestingConfig(BaseConfig):
    TESTING = True
    DEBUG = False
    SECRET_KEY = "testing-secret-key"
    SQLALCHEMY_DATABASE_URI = "sqlite://"


def build_production_config() -> type[BaseConfig]:
    """Construit la configuration production en vérifiant l'environnement."""
    secret_key = os.environ.get("SECRET_KEY") or os.environ.get("FLASK_SECRET_KEY")
    if not secret_key:
        raise RuntimeError(
            "Variable d'environnement SECRET_KEY obligatoire en production.\n"
            "Générez-en une avec : python -c \"import secrets; print(secrets.token_hex(32))\""
        )

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError(
            "Variable d'environnement DATABASE_URL obligatoire en production.\n"
            "Exemple : postgresql://user:password@host:5432/database?sslmode=require"
        )

    class ProductionConfig(BaseConfig):
        DEBUG = False
        SECRET_KEY = secret_key
        SQLALCHEMY_DATABASE_URI = normalize_database_url(database_url)
        SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}
        SESSION_COOKIE_SECURE = True

    ProductionConfig.__name__ = "ProductionConfig"
    return ProductionConfig


def get_config(name: str | None = None) -> type[BaseConfig]:
    """Renvoie la configuration correspondant au nom demandé.

    ``APP_ENV`` (ou ``FLASK_ENV``) permet de choisir la configuration
    sans modifier le code. Un nom inconnu provoque une erreur : on ne veut
    surtout pas démarrer en mode debug par inadvertance.
    """
    if name is None:
        name = os.environ.get("APP_ENV") or os.environ.get("FLASK_ENV") or "development"

    key = str(name).strip().lower()
    if key in ("production", "prod"):
        return build_production_config()
    if key in ("development", "dev", "default"):
        if not BaseConfig.SECRET_KEY:
            print(
                "[avertissement] SECRET_KEY n'est pas définie : une clé de "
                "développement temporaire est utilisée. Les sessions seront "
                "invalidées au prochain redémarrage.",
                file=sys.stderr,
            )
        return DevelopmentConfig
    if key == "testing":
        return TestingConfig
    raise ValueError(
        f"Configuration inconnue : {name!r}. "
        "Valeurs acceptées : development, testing, production."
    )
