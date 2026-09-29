"""Point d'entrée WSGI pour Gunicorn / Render.

    gunicorn "wsgi:app"
"""

from app import app  # noqa: F401  (objet WSGI attendu par Gunicorn)

__all__ = ["app"]
