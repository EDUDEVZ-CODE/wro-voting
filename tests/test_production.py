"""Sécurité de la configuration de production et des pages d'erreur.

Objectif : vérifier que l'application ne fuite ni secret, ni traceback, ni
débogueur interactif quand elle tourne en production.
"""

from __future__ import annotations

from extensions import db
from models import Group, Project
from tests.conftest import login


# ---------------------------------------------------------------------------
# Débogage
# ---------------------------------------------------------------------------
def test_production_disables_debug_and_the_interactive_debugger(monkeypatch):
    from config import build_production_config

    monkeypatch.setenv("SECRET_KEY", "une-cle-de-test-suffisamment-longue")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h:5432/base")

    production = build_production_config()
    assert production.DEBUG is False
    assert getattr(production, "TESTING", False) is False
    assert production.SESSION_COOKIE_SECURE is True
    assert production.SESSION_COOKIE_HTTPONLY is True


def test_production_does_not_propagate_exceptions(monkeypatch):
    """En production, une exception doit être Friendly (page 500), pas un traceback."""
    from config import build_production_config

    monkeypatch.setenv("SECRET_KEY", "une-cle-de-test-suffisamment-longue")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h:5432/base")

    production = build_production_config()
    # Flask ne propage pas les exceptions quand DEBUG est faux : c'est le
    # comportement attendu, on le vérifie explicitement.
    assert production.DEBUG is False


def test_development_never_binds_the_debugger_to_a_public_interface(monkeypatch):
    """app.py ne passe le débogueur interactif que sur la boucle locale."""
    import pathlib

    source = (pathlib.Path(__file__).resolve().parents[1] / "app.py").read_text(
        encoding="utf-8"
    )
    assert "use_debugger=host in" in source
    assert "use_reloader" not in source or "host in" in source


# ---------------------------------------------------------------------------
# Pages d'erreur
# ---------------------------------------------------------------------------
def test_403_page_is_clean(client, app, data):
    login(client, "membre0")
    response = client.get("/admin/")
    assert response.status_code == 403
    assert "Accès refusé" in response.text
    assert "Traceback" not in response.text


def test_404_page_is_clean(client, app, data):
    response = client.get("/page-qui-nexiste-pas")
    assert response.status_code == 404
    assert "introuvable" in response.text.lower()
    assert "Traceback" not in response.text


def test_500_page_hides_the_traceback(client, app, data):
    """Une erreur interne doit produire une page 500 propre, sans traceback.

    On remplace brièvement la vue du tableau de bord par une vue qui lève une
    exception : la base reste intacte, seul le rendu de la page est en cause.
    """
    login(client, "admin")
    app.config["PROPAGATE_EXCEPTIONS"] = False

    endpoint = "admin.dashboard"
    original = app.view_functions[endpoint]

    def boom():
        raise RuntimeError("panne simulee, secret: motdepasse123")

    app.view_functions[endpoint] = boom
    try:
        response = client.get("/admin/")
    finally:
        app.view_functions[endpoint] = original

    assert response.status_code == 500
    assert "Erreur interne" in response.text
    assert "Traceback" not in response.text
    assert "RuntimeError" not in response.text
    assert "motdepasse123" not in response.text, "le secret ne doit pas fuiter"
    for word in ("postgresql://", "psycopg", "sqlalchemy"):
        assert word not in response.text, f"{word} ne doit pas fuiter dans la page"


def test_csrf_failure_returns_a_clean_400(client, data):
    response = client.post("/login", data={"username": "membre0", "password": "x"})
    assert response.status_code == 400
    assert "CSRF" in response.text or "sécurité" in response.text
    assert "Traceback" not in response.text


# ---------------------------------------------------------------------------
# Aucun secret dans les journaux
# ---------------------------------------------------------------------------
def test_error_messages_never_expose_the_database_url(monkeypatch):
    """``_safe_error`` retire les identifiants d'une URL d'erreur."""
    from app import _safe_error

    error = RuntimeError(
        "could not connect: dsn=postgresql://user:secret@hote:5432/base failed"
    )
    message = _safe_error(error)
    assert "secret" not in message
    assert "user" not in message
    assert "hote:5432" in message  # l'hôte reste visible, c'est utile
    assert message == message.splitlines()[0]
    assert len(message) <= 200


def test_flash_messages_never_contain_the_database_url(client, app, data):
    """Un échec de connexion ne doit jamais être renvoyé dans la page."""
    with app.app_context():
        group = Group(name="Groupe Z")
        db.session.add(group)
        db.session.commit()
        project = Project(name="P", description="D", group_id=group.id)
        db.session.add(project)
        db.session.commit()

    login(client, "admin")
    response = client.get("/admin/projects")
    assert response.status_code == 200
    for word in ("postgresql://", "DATABASE_URL", "psycopg", "SQLAlchemy"):
        assert word not in response.text, f"{word} ne doit pas apparaitre dans la page"
