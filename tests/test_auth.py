"""Authentification, rôles et protections de base."""

from __future__ import annotations

import pytest

from tests.conftest import _csrf, login, logout


def test_login_page_is_public(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert "WRO Future Innovators" in response.text


def test_anonymous_is_redirected_from_private_pages(client, data):
    response = client.get("/dashboard")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_login_success_and_logout(client, data):
    login(client, "membre0")
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert "Projet" in response.text

    logout(client)
    assert client.get("/dashboard").status_code == 302


def test_login_with_wrong_password_fails(client, data):
    response = login(client, "membre0", password="mauvais-mot-de-passe")
    assert response.status_code == 401
    assert "incorrect" in response.text


def test_login_with_unknown_user_fails(client, data):
    response = login(client, "inconnu", password="motdepasse123")
    assert response.status_code == 401


def test_inactive_user_cannot_login(client, data):
    response = login(client, "desactive")
    assert response.status_code == 403
    assert "désactivé" in response.text


def test_password_is_never_stored_in_clear(app, data):
    with app.app_context():
        user = data["members"][0]
        assert "motdepasse123" not in user.password_hash
        assert user.password_hash.startswith(("scrypt:", "pbkdf2:"))
        assert user.check_password("motdepasse123") is True
        assert user.check_password("autre chose") is False


def test_user_cannot_access_admin_pages(client, data):
    login(client, "membre0")

    for url in (
        "/admin/",
        "/admin/projects",
        "/admin/projects/new",
        "/admin/groups",
        "/admin/users",
        "/admin/vote",
        "/admin/results",
    ):
        response = client.get(url)
        assert response.status_code == 403, f"{url} devrait être interdit"


def test_user_cannot_reach_admin_with_forged_url(client, data):
    """Forge d'URL : changer l'id ne donne aucun droit supplémentaire."""
    login(client, "membre0")
    assert client.get("/admin/users/1/edit").status_code == 403
    assert client.get("/admin/projects/1/edit").status_code == 403
    assert client.get("/admin/results/project/1").status_code == 403

    response = client.post(
        "/admin/projects/1/delete", data={"_csrf_token": _csrf(client)}
    )
    assert response.status_code == 403

    response = client.post(
        "/admin/vote", data={"action": "close", "_csrf_token": _csrf(client)}
    )
    assert response.status_code == 403


def test_admin_reaches_admin_dashboard(client, data):
    login(client, "admin")
    response = client.get("/admin/")
    assert response.status_code == 200
    assert "Dashboard administrateur" in response.text


def test_user_does_not_see_results(client, data):
    login(client, "membre0")
    response = client.get("/admin/results")
    assert response.status_code == 403
    assert "TOTAL MOYEN" not in response.text


def test_csrf_token_required_for_post(client, data):
    login(client, "membre0")
    response = client.post("/logout")  # sans jeton
    assert response.status_code == 400


def test_open_redirect_is_blocked(client, data):
    client.get("/login")
    token = _csrf(client)
    response = client.post(
        "/login?next=https://evil.example.com",
        data={"username": "membre0", "password": "motdepasse123", "_csrf_token": token},
    )
    assert response.status_code == 302
    assert "evil.example.com" not in response.headers["Location"]


# ---------------------------------------------------------------------------
# Configuration : pas de démarrage silencieux en mode debug
# ---------------------------------------------------------------------------
def test_unknown_app_env_is_rejected():
    """Une faute de frappe dans APP_ENV ne doit pas démarrer en DEBUG."""
    from config import get_config

    with pytest.raises(ValueError, match="Configuration inconnue"):
        get_config("prodcution")  # faute de frappe volontaire


def test_production_requires_secret_key_and_database_url(monkeypatch):
    from config import get_config

    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("FLASK_SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        get_config("production")

    monkeypatch.setenv("SECRET_KEY", "une-cle-suffisamment-longue")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        get_config("production")


def test_development_has_a_working_fallback_secret():
    """En développement, l'application démarre malgré tout (avec un avertissement)."""
    from config import get_config

    config = get_config("development")
    assert config.SECRET_KEY
    assert config.DEBUG is True


def test_production_enables_secure_cookies(monkeypatch):
    from config import get_config

    monkeypatch.setenv("SECRET_KEY", "une-cle-suffisamment-longue")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h:5432/db")
    config = get_config("production")
    assert config.SESSION_COOKIE_SECURE is True
    assert config.DEBUG is False
    assert config.SQLALCHEMY_DATABASE_URI.startswith("postgresql+psycopg://")


def test_postgres_url_is_normalized():
    from config import normalize_database_url

    assert (
        normalize_database_url("postgres://u:p@h/db")
        == "postgresql+psycopg://u:p@h/db"
    )
    assert normalize_database_url("sqlite:///x.db") == "sqlite:///x.db"


# ---------------------------------------------------------------------------
# Anti-énumération de comptes
# ---------------------------------------------------------------------------
def test_unknown_username_gets_the_same_response_as_a_wrong_password(client, data):
    """Message et code identiques : impossible de deviner un identifiant valide."""
    client.get("/login")

    unknown = client.post(
        "/login",
        data={
            "username": "compte_inexistant",
            "password": "motdepasse123",
            "_csrf_token": _csrf(client),
        },
    )
    known = client.post(
        "/login",
        data={
            "username": "membre0",
            "password": "mauvais-mot-de-passe",
            "_csrf_token": _csrf(client),
        },
    )
    assert unknown.status_code == known.status_code == 401
    assert "incorrect" in unknown.get_data(as_text=True)


def test_dotenv_example_does_not_contain_real_secrets():
    """`.env.example` ne doit contenir que des valeurs d'exemple."""
    import pathlib

    content = pathlib.Path(__file__).resolve().parents[1] / ".env.example"
    text = content.read_text(encoding="utf-8")
    assert "SECRET_KEY" in text
    for line in text.splitlines():
        if line.strip().startswith("SECRET_KEY="):
            value = line.split("=", 1)[1].strip()
            assert "change-me" in value, "SECRET_KEY d'exemple trop réaliste"
    assert "postgresql://username:password@host:5432/database" in text


# ---------------------------------------------------------------------------
# Robustesse de la configuration PostgreSQL / Supabase
# ---------------------------------------------------------------------------
def test_database_url_is_normalized_for_psycopg():
    from config import normalize_database_url

    assert normalize_database_url(
        "postgres://u:p@h:5432/b"
    ) == "postgresql+psycopg://u:p@h:5432/b"
    assert normalize_database_url(
        "postgresql://u:p@h:5432/b"
    ) == "postgresql+psycopg://u:p@h:5432/b"


def test_brackets_around_password_are_removed():
    """Les crochets copiés depuis un dashboard cassent l'analyse de l'URL.

    Une URL comme ``postgresql://user:[mdp]@hote:5432/base`` fait échouer
    ``urlsplit`` (Python 3.14) et fait échouer la connexion : on les retire.
    """
    from config import normalize_database_url, sanitize_database_url

    source = "postgresql://utilisateur:[MdpSupabase1]@hote.supabase.co:5432/postgres"
    assert sanitize_database_url(source) == (
        "postgresql://utilisateur:MdpSupabase1@hote.supabase.co:5432/postgres"
    )
    assert normalize_database_url(source) == (
        "postgresql+psycopg://utilisateur:MdpSupabase1@hote.supabase.co:5432/postgres"
    )


def test_database_url_whitespace_and_quotes_are_trimmed():
    from config import sanitize_database_url

    assert sanitize_database_url("  postgresql://u:p@h:5432/b  ") == (
        "postgresql://u:p@h:5432/b"
    )
    assert sanitize_database_url('"postgresql://u:p@h:5432/b"') == (
        "postgresql://u:p@h:5432/b"
    )


def test_describe_database_url_never_reveals_the_password():
    from config import describe_database_url, mask_database_url

    url = "postgresql://utilisateur:MonMotDePasseSecret@hote:5432/base"
    info = describe_database_url(url)
    assert info["user"] == "utilisateur"
    assert info["host"] == "hote"
    assert info["database"] == "base"
    assert info["has_password"] is True
    assert "MonMotDePasseSecret" not in str(info)
    assert "MonMotDePasseSecret" not in mask_database_url(url)


def test_describe_database_url_detects_brackets_on_the_raw_value():
    """L'indicateur de crochets doit regarder la valeur saisie, pas nettoyée."""
    from config import describe_database_url

    with_brackets = describe_database_url(
        "postgresql://utilisateur:[Mdp]@hote:5432/base"
    )
    assert with_brackets["had_brackets"] is True
    assert with_brackets["user"] == "utilisateur"

    without = describe_database_url("postgresql://utilisateur:Mdp@hote:5432/base")
    assert without["had_brackets"] is False


def test_check_db_command_exists():
    """La commande de diagnostic doit exister pour aider au déploiement."""
    from app import create_app

    app = create_app("testing")
    assert "check-db" in app.cli.commands
