"""Test de fumée : chaque page doit s'afficher sans erreur de template."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import delete

from extensions import db
from models import Evaluation, Group, Project
from tests.conftest import close_vote, login, open_vote


ADMIN_PAGES = [
    "/admin/",
    "/admin/projects",
    "/admin/projects/new",
    "/admin/projects/1/edit",
    "/admin/groups",
    "/admin/users",
    "/admin/users/1/edit",
    "/admin/vote",
]


@pytest.mark.parametrize("url", ADMIN_PAGES)
def test_admin_pages_render(client, app, data, url):
    login(client, "admin")
    response = client.get(url)
    assert response.status_code == 200, f"{url} a renvoyé {response.status_code}"


@pytest.mark.parametrize("url", ADMIN_PAGES)
def test_admin_pages_render_with_empty_database(client, app, data, url):
    """Les pages doivent s'afficher même sans aucun projet ni groupe.

    Seuls les utilisateurs (dont l'administrateur connecté) et l'état du vote
    subsistent : c'est le cas réel d'une installation toute fraîche.
    """
    login(client, "admin")

    with app.app_context():
        db.session.execute(delete(Evaluation))
        db.session.execute(delete(Project))
        db.session.execute(delete(Group))
        db.session.commit()

    response = client.get(url)
    assert response.status_code == 200, f"{url} a renvoyé {response.status_code}"


def test_unknown_admin_project_returns_404(client, app, data):
    """Une page qui n'existe pas doit renvoyer 404, pas 200."""
    login(client, "admin")
    assert client.get("/admin/projects/9999/edit").status_code == 404


def test_user_pages_render(client, app, data):
    open_vote(app)
    login(client, "membre0")
    own_project = data["projects"][data["groups"][0].id]
    other_project = data["projects"][data["groups"][1].id]

    assert client.get("/dashboard").status_code == 200
    assert client.get(f"/projects/{own_project.id}").status_code == 200
    assert client.get(f"/projects/{other_project.id}").status_code == 200
    assert client.get(f"/projects/{other_project.id}/evaluate").status_code == 200


def test_project_detail_renders_for_own_group(client, app, data):
    login(client, "membre0")
    own_project = data["projects"][data["groups"][0].id]
    response = client.get(f"/projects/{own_project.id}")
    assert response.status_code == 200
    assert "Vous ne pouvez pas évaluer ce projet" in response.text


def test_results_page_renders_after_close(client, app, data):
    close_vote(app)
    login(client, "admin")
    response = client.get("/admin/results")
    assert response.status_code == 200
    assert "Projet A" in response.text


def test_result_detail_page_renders(client, app, data):
    close_vote(app)
    login(client, "admin")
    project = data["projects"][data["groups"][0].id]
    response = client.get(f"/admin/results/project/{project.id}")
    assert response.status_code == 200


def test_error_pages_render(client, app, data):
    login(client, "membre0")
    assert client.get("/projects/9999").status_code == 404

    response = client.get("/projects/9999")
    assert "introuvable" in response.text.lower()


def test_403_page_renders(client, app, data):
    login(client, "membre0")
    response = client.get("/admin/")
    assert response.status_code == 403
    assert "Accès refusé" in response.text


def test_static_files_are_served(client, app):
    assert client.get("/static/css/style.css").status_code == 200
    assert client.get("/static/js/app.js").status_code == 200


def test_public_pages_render(client, app, data):
    """Pages accessibles sans être connecté."""
    for url in ("/login", "/register"):
        assert client.get(url).status_code == 200, url


def test_register_page_renders_with_empty_database(client, app, data):
    """Sans groupe, la page d'inscription reste valide (message d'attente)."""
    with app.app_context():
        db.session.execute(delete(Evaluation))
        db.session.execute(delete(Project))
        db.session.execute(delete(Group))
        db.session.commit()

    response = client.get("/register")
    assert response.status_code == 200
    assert "Aucun groupe" in response.text


# ---------------------------------------------------------------------------
# Isolation : un fichier .env ne doit JAMAIS rediriger les tests
# ---------------------------------------------------------------------------
def test_tests_always_use_an_in_memory_database(app):
    """Garde-fou : même avec un .env et un DATABASE_URL dans l'environnement,
    la suite de tests ne doit toucher que une base en mémoire.

    Sans ce test, un jour une régression pourrait faire ``drop_all()`` sur la
    vraie base de développement ``instance/database.db``.
    """
    uri = app.config["SQLALCHEMY_DATABASE_URI"]
    assert uri == "sqlite://", uri
    assert app.config["TESTING"] is True


def test_dotenv_cannot_change_the_testing_configuration(monkeypatch):
    """Un DATABASE_URL defined ailleurs est ignore par TestingConfig."""
    from config import TestingConfig

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@host:5432/wro")
    assert TestingConfig.SQLALCHEMY_DATABASE_URI == "sqlite://"


def test_env_file_is_ignored_by_git():
    """Le fichier .env ne doit jamais être commité."""
    gitignore = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(
        encoding="utf-8"
    )
    lines = [line.strip() for line in gitignore.splitlines()]
    assert ".env" in lines
    assert "!.env.example" in lines
