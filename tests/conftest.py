"""Fixtures de tests : une application Flask isolée sur une base SQLite en mémoire."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ["APP_ENV"] = "testing"

from app import create_app  # noqa: E402
from extensions import db  # noqa: E402
import models  # noqa: E402
from models import Group, Project, User, VoteState  # noqa: E402

# Accélérateur de tests uniquement : on remplace l'algorithme de hachage
# (scrypt, très lent) par PBKDF2 avec peu d'itérations. La production utilise
# toujours scrypt — c'est vérifié par tests/test_auth.py.
from werkzeug.security import generate_password_hash as _hash  # noqa: E402

models.generate_password_hash = lambda password, *a, **k: _hash(  # noqa: E731
    password, method="pbkdf2:sha256:1000"
)


def make_user(username, *, group=None, role="USER", password="motdepasse123", is_active=True):
    user = User(
        username=username,
        first_name=username.capitalize(),
        last_name="Test",
        role=role,
        is_active=is_active,
        group_id=group.id if group else None,
    )
    user.set_password(password)
    return user


@pytest.fixture()
def app():
    app = create_app("testing")
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def data(app):
    """Jeu de données : 4 groupes, 1 projet par groupe, des utilisateurs."""
    groups = [Group(name=f"Groupe {letter}") for letter in "ABCD"]
    db.session.add_all(groups)
    db.session.flush()

    projects = [
        Project(
            name=f"Projet {letter}",
            description=f"Description du projet {letter}.",
            group_id=group.id,
            source_url="https://example.com/article" if letter == "A" else None,
        )
        for letter, group in zip("ABCD", groups)
    ]
    db.session.add_all(projects)

    admin = make_user("admin", role="ADMIN")
    members = [
        make_user(f"membre{i}", group=groups[i]) for i in range(4)
    ]
    extra = make_user("membre_extra", group=groups[0])
    inactive = make_user("desactive", group=groups[1], is_active=False)

    db.session.add_all([admin, *members, extra, inactive])
    db.session.commit()

    return {
        "groups": groups,
        "projects": {p.group_id: p for p in projects},
        "admin": admin,
        "members": members,
        "extra": extra,
        "inactive": inactive,
    }


def login(client, username, password="motdepasse123"):
    """Connecte un utilisateur (en repartant d'une session vierge)."""
    with client.session_transaction() as session:
        session.clear()
    client.get("/login")
    return client.post(
        "/login",
        data={"username": username, "password": password, "_csrf_token": _csrf(client)},
        follow_redirects=True,
    )


def logout(client):
    client.get("/dashboard")
    client.post("/logout", data={"_csrf_token": _csrf(client)})


def _csrf(client):
    with client.session_transaction() as session:
        return session.get("_csrf_token")


def open_vote(app):
    with app.app_context():
        state = VoteState.current()
        state.open()
        db.session.commit()


def close_vote(app):
    with app.app_context():
        state = VoteState.current()
        state.close()
        db.session.commit()
