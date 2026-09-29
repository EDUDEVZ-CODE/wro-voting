"""Utilitaires transverses : CSRF, validation serveur, messages d'erreur."""

from __future__ import annotations

import hmac
import re
import secrets
from urllib.parse import urlparse

from flask import abort, request, session
from sqlalchemy import func, select

from extensions import db
from models import CRITERIA_MAX

# ---------------------------------------------------------------------------
# CSRF
# ---------------------------------------------------------------------------
CSRF_SESSION_KEY = "_csrf_token"
CSRF_FIELD_NAME = "_csrf_token"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def generate_csrf_token() -> str:
    """Renvoie (et mémorise en session) le jeton CSRF courant."""
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def validate_csrf_token() -> bool:
    expected = session.get(CSRF_SESSION_KEY)
    submitted = request.form.get(CSRF_FIELD_NAME) or request.headers.get(
        "X-CSRF-Token"
    )
    if not expected or not submitted:
        return False
    return hmac.compare_digest(str(expected), str(submitted))


def csrf_protect() -> None:
    """Bloque toute requête modifiante sans jeton CSRF valide."""
    if request.method not in UNSAFE_METHODS:
        return
    if (request.endpoint or "").startswith("static"):
        return
    if not validate_csrf_token():
        abort(400, "Jeton de sécurité (CSRF) invalide ou expiré. Rechargez la page.")


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,50}$")


class ValidationError(Exception):
    """Erreur de validation avec un message lisible en français."""


def parse_score(field: str, raw: object) -> int:
    """Valide une note de critère : entier compris entre 0 et son maximum."""
    maximum = CRITERIA_MAX[field]
    if raw is None:
        raise ValidationError(f"Merci d'indiquer une note pour « {field} ».")

    text = str(raw).strip()
    if not text:
        raise ValidationError("Merci de renseigner toutes les notes.")
    if not re.fullmatch(r"[+-]?\d+", text):
        raise ValidationError(f"« {field} » doit être un nombre entier.")

    value = int(text)
    if value < 0:
        raise ValidationError("Aucune note ne peut être négative.")
    if value > maximum:
        raise ValidationError(f"« {field} » ne peut pas dépasser {maximum} points.")
    return value


def parse_optional_url(
    raw: object, *, max_length: int = 2000, field_name: str = "source_url"
) -> str | None:
    """Valide une URL de source facultative (http/https uniquement)."""
    text = (str(raw).strip() if raw is not None else "")
    if not text:
        return None
    if len(text) > max_length:
        raise ValidationError("L'adresse de la source est trop longue.")
    try:
        parsed = urlparse(text)
    except ValueError:
        raise ValidationError("L'adresse de la source n'est pas valide.") from None

    if parsed.scheme not in ("http", "https"):
        raise ValidationError(
            "L'adresse de la source doit commencer par http:// ou https://"
        )
    if not parsed.netloc:
        raise ValidationError("L'adresse de la source n'est pas valide.")
    return text


def parse_required_text(raw: object, *, label: str, max_length: int = 5000) -> str:
    """Valide un champ texte obligatoire."""
    text = (str(raw).strip() if raw is not None else "")
    if not text:
        raise ValidationError(f"Le champ « {label} » est obligatoire.")
    if len(text) > max_length:
        raise ValidationError(f"Le champ « {label} » est trop long ({max_length} caractères max).")
    return text


def parse_optional_text(
    raw: object, *, label: str, max_length: int = 255
) -> str:
    """Valide un champ texte facultatif (retourne '' si vide)."""
    text = (str(raw).strip() if raw is not None else "")
    if len(text) > max_length:
        raise ValidationError(f"Le champ « {label} » est trop long ({max_length} caractères max).")
    return text


def parse_username(raw: object) -> str:
    """Valide un nom d'utilisateur (identique à la création)."""
    text = (str(raw).strip() if raw is not None else "")
    if not text:
        raise ValidationError("Le nom d'utilisateur est obligatoire.")
    if not USERNAME_RE.match(text):
        raise ValidationError(
            "Le nom d'utilisateur doit faire 3 à 50 caractères "
            "(lettres, chiffres, point, tiret, underscore) et sans espace."
        )
    return text


def validate_password(raw: object) -> str:
    """Valide un mot de passe non vide."""
    text = str(raw) if raw is not None else ""
    if len(text) < 8:
        raise ValidationError("Le mot de passe doit contenir au moins 8 caractères.")
    if len(text) > 200:
        raise ValidationError("Le mot de passe est trop long.")
    return text


def parse_password_confirmation(password: str, confirmation: object) -> str:
    """Vérifie la confirmation du mot de passe, côté serveur.

    Le navigateur envoie deux champs : rien ne garantit qu'ils correspondent,
    la comparaison se fait donc ici et non dans le formulaire.
    """
    if str(confirmation or "") != password:
        raise ValidationError("Les deux mots de passe ne correspondent pas.")
    return password


def parse_group_choice(raw: object, groups, *, required: bool) -> int | None:
    """Valide le groupe choisi dans un <select>.

    Seuls les groupes réellement existants sont acceptés : on ne fait jamais
    confiance à l'identifiant envoyé par le navigateur.
    """
    text = (str(raw).strip() if raw is not None else "")
    if not text:
        if required:
            raise ValidationError("Merci de choisir un groupe.")
        return None
    try:
        value = int(text)
    except ValueError:
        raise ValidationError("Merci de choisir un groupe valide.") from None
    if value not in {g.id for g in groups}:
        raise ValidationError("Merci de choisir un groupe valide.")
    return value


def username_taken(username: str, *, exclude_id: int | None = None) -> bool:
    """Vrai si ce nom d'utilisateur est déjà utilisé (sans distinction de casse).

    « Alice » et « alice » seraient deux comptes distincts en SQL, mais deux
    personnes ne pourraient plus se souvenir lequel est le bon.
    """
    from models import User

    statement = select(User.id).where(func.lower(User.username) == username.lower())
    if exclude_id is not None:
        statement = statement.where(User.id != exclude_id)
    return db.session.scalar(statement) is not None


def parse_role(raw: object) -> str:
    """Valide le rôle choisi (ADMIN ou USER)."""
    from models import ROLES

    value = (str(raw).strip().upper() if raw is not None else "")
    if value not in ROLES:
        raise ValidationError("Merci de choisir un rôle valide (ADMIN ou USER).")
    return value


def get_or_404(model, object_id: int):
    """Charge un objet par son identifiant, ou renvoie une erreur 404.

    Factorisé pour être réutilisé par les vues utilisateur et administrateur.
    """
    obj = db.session.get(model, object_id)
    if obj is None:
        abort(404)
    return obj


def is_safe_url(target: str | None) -> bool:
    """Empêche les redirections ouvertes (open redirect) après connexion.

    Seules les URL strictement locales sont acceptées : chemin absolu,
    aucune autorité, aucun autre schéma.
    """
    if not target:
        return False
    if not target.startswith("/"):
        return False
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc:
        return False
    return not target.startswith("//") and not target.startswith("/\\")
