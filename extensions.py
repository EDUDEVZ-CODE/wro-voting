"""Objets Flask extension et petits utilitaires de requêtage.

``db.scalars(...)`` n'existe pas dans Flask-SQLAlchemy 3.x : on fournit ici un
équivalent explicite basé sur SQLAlchemy 2.0, pour garder les routes lisibles.
"""

from __future__ import annotations

from typing import Any

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def scalars(statement) -> Any:
    """Exécute un ``select()`` et renvoie un ``ScalarResult`` itérable."""
    return db.session.execute(statement).scalars()
