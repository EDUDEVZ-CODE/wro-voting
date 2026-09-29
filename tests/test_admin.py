"""Administration : projets, groupes, utilisateurs, ouverture/fermeture du vote."""

from __future__ import annotations

import pytest

from admin import _active_admin_count
from extensions import db
from helpers import ValidationError
from models import Project, User, VoteState
from tests.conftest import _csrf, login


def post_project(client, **fields):
    payload = {
        "name": "EcoSort Robot",
        "group_id": "1",
        "description": "Robot qui trie automatiquement les déchets.",
        "source_url": "",
        "_csrf_token": _csrf(client),
    }
    payload.update({k: str(v) for k, v in fields.items()})
    return client.post("/admin/projects/new", data=payload)


# ---------------------------------------------------------------------------
# Projets
# ---------------------------------------------------------------------------
def test_admin_creates_project_with_source(client, app, data):
    login(client, "admin")
    response = post_project(client, source_url="https://example.com/article")
    assert response.status_code == 302
    with app.app_context():
        project = db.session.scalar(db.select(Project).where(Project.name == "EcoSort Robot"))
        assert project.source_url == "https://example.com/article"


def test_admin_creates_project_without_source(client, app, data):
    login(client, "admin")
    response = post_project(client, source_url="")
    assert response.status_code == 302
    with app.app_context():
        project = db.session.scalar(db.select(Project).where(Project.name == "EcoSort Robot"))
        assert project.source_url is None


def test_invalid_source_url_is_refused(client, app, data):
    login(client, "admin")
    response = post_project(client, source_url="javascript:alert(1)")
    assert response.status_code == 400
    with app.app_context():
        assert db.session.scalar(db.select(Project).where(Project.name == "EcoSort Robot")) is None


def test_source_without_scheme_is_refused(client, app, data):
    login(client, "admin")
    assert post_project(client, source_url="example.com").status_code == 400


def test_project_requires_name_and_description(client, app, data):
    login(client, "admin")
    assert post_project(client, name="").status_code == 400
    assert post_project(client, description="").status_code == 400


def test_admin_edits_project(client, app, data):
    login(client, "admin")
    project = data["projects"][data["groups"][0].id]
    response = client.post(
        f"/admin/projects/{project.id}/edit",
        data={
            "name": "Nouveau nom",
            "description": "Nouvelle description",
            "group_id": str(data["groups"][1].id),
            "source_url": "https://example.org",
            "_csrf_token": _csrf(client),
        },
    )
    assert response.status_code == 302
    with app.app_context():
        updated = db.session.get(Project, project.id)
        assert updated.name == "Nouveau nom"
        assert updated.group_id == data["groups"][1].id


def test_admin_deletes_project_and_its_evaluations(client, app, data):
    from models import Evaluation

    login(client, "admin")
    project = data["projects"][data["groups"][1].id]
    with app.app_context():
        db.session.add(
            Evaluation(user_id=data["members"][0].id, project_id=project.id, pertinence=5)
        )
        db.session.commit()

    response = client.post(
        f"/admin/projects/{project.id}/delete", data={"_csrf_token": _csrf(client)}
    )
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(Project, project.id) is None
        assert db.session.scalar(db.select(Evaluation)) is None


# ---------------------------------------------------------------------------
# Groupes
# ---------------------------------------------------------------------------
def test_admin_creates_group(client, app, data):
    from models import Group

    login(client, "admin")
    response = client.post(
        "/admin/groups", data={"name": "Groupe E", "_csrf_token": _csrf(client)}
    )
    assert response.status_code == 302
    with app.app_context():
        assert db.session.scalar(
            db.select(Group).where(Group.name == "Groupe E")
        ) is not None


def test_duplicate_group_is_refused(client, app, data):
    login(client, "admin")
    response = client.post(
        "/admin/groups", data={"name": "Groupe A", "_csrf_token": _csrf(client)}
    )
    assert response.status_code == 400


def test_group_with_users_cannot_be_deleted(client, app, data):
    login(client, "admin")
    group = data["groups"][0]
    response = client.post(
        f"/admin/groups/{group.id}/delete", data={"_csrf_token": _csrf(client)}
    )
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(type(group), group.id) is not None


def test_empty_group_can_be_deleted(client, app, data):
    from models import Group

    login(client, "admin")
    with app.app_context():
        group = Group(name="Groupe Z")
        db.session.add(group)
        db.session.commit()
        group_id = group.id

    response = client.post(
        f"/admin/groups/{group_id}/delete", data={"_csrf_token": _csrf(client)}
    )
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(Group, group_id) is None


# ---------------------------------------------------------------------------
# Utilisateurs
# ---------------------------------------------------------------------------
def test_admin_creates_user(client, app, data):
    login(client, "admin")
    response = client.post(
        "/admin/users",
        data={
            "first_name": "Sacha",
            "last_name": "Durand",
            "username": "sacha",
            "password": "motdepasse123",
            "group_id": "2",
            "role": "USER",
            "_csrf_token": _csrf(client),
        },
    )
    assert response.status_code == 302
    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.username == "sacha"))
        assert user.group_id == 2
        assert user.check_password("motdepasse123")


def test_short_password_is_refused(client, app, data):
    login(client, "admin")
    response = client.post(
        "/admin/users",
        data={
            "username": "sacha",
            "password": "court",
            "group_id": "2",
            "role": "USER",
            "_csrf_token": _csrf(client),
        },
    )
    assert response.status_code == 400


def test_duplicate_username_is_refused(client, app, data):
    login(client, "admin")
    response = client.post(
        "/admin/users",
        data={
            "username": "membre0",
            "password": "motdepasse123",
            "group_id": "1",
            "role": "USER",
            "_csrf_token": _csrf(client),
        },
    )
    assert response.status_code == 400


def test_admin_can_deactivate_and_reactivate_user(client, app, data):
    login(client, "admin")
    user = data["members"][3]

    client.post(
        f"/admin/users/{user.id}/toggle", data={"_csrf_token": _csrf(client)}
    )
    with app.app_context():
        assert db.session.get(User, user.id).is_active is False

    client.post(
        f"/admin/users/{user.id}/toggle", data={"_csrf_token": _csrf(client)}
    )
    with app.app_context():
        assert db.session.get(User, user.id).is_active is True


def test_admin_cannot_deactivate_own_account(client, app, data):
    login(client, "admin")
    response = client.post(
        f"/admin/users/{data['admin'].id}/toggle",
        data={"_csrf_token": _csrf(client)},
    )
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(User, data["admin"].id).is_active is True


def test_admin_cannot_remove_own_admin_role(client, app, data):
    login(client, "admin")
    response = client.post(
        f"/admin/users/{data['admin'].id}/edit",
        data={
            "first_name": "Admin",
            "last_name": "Test",
            "username": "admin",
            "password": "",
            "group_id": "",
            "role": "USER",
            "is_active": "1",
            "_csrf_token": _csrf(client),
        },
    )
    assert response.status_code == 400
    with app.app_context():
        assert db.session.get(User, data["admin"].id).role == "ADMIN"


def test_last_active_admin_guard_blocks_demotion(app, data):
    """Garde-fou « dernier administrateur actif ».

    La règle est surtout unreachable via l'interface (un administrateur connecté
    est toujours actif, donc il en reste un autre), mais elle protège si la
    logique évolue : on la teste donc directement.
    """
    from admin import _last_admin_guard

    with app.app_context():
        admin = db.session.get(User, data["admin"].id)
        assert _active_admin_count() == 1

        with pytest.raises(ValidationError, match="administrateur actif"):
            _last_admin_guard(admin, new_role="USER")

        with pytest.raises(ValidationError, match="administrateur actif"):
            _last_admin_guard(admin, new_active=False)

        # Rien ne change si le compte garde son rôle et reste actif.
        _last_admin_guard(admin, new_role="ADMIN", new_active=True)

        # Un membre USER n'est pas concerné.
        _last_admin_guard(data["members"][0], new_role="ADMIN", new_active=False)


def test_admin_can_demote_another_admin(client, app, data):
    """Un administrateur peut devenir USER si un autre administrateur actif reste."""
    login(client, "admin")
    client.post(
        "/admin/users",
        data={
            "username": "admin2",
            "password": "motdepasse123",
            "group_id": "",
            "role": "ADMIN",
            "_csrf_token": _csrf(client),
        },
    )
    with app.app_context():
        admin2 = db.session.scalar(db.select(User).where(User.username == "admin2"))

    response = client.post(
        f"/admin/users/{admin2.id}/edit",
        data={
            "username": "admin2",
            "password": "",
            "group_id": str(data["groups"][1].id),
            "role": "USER",
            "is_active": "1",
            "_csrf_token": _csrf(client),
        },
    )
    assert response.status_code == 302
    with app.app_context():
        updated = db.session.get(User, admin2.id)
        assert updated.role == "USER"
        assert updated.group_id == data["groups"][1].id
        # L'administrateur connecté a conservé ses droits.
        assert db.session.get(User, data["admin"].id).role == "ADMIN"


# ---------------------------------------------------------------------------
# Ouverture / fermeture du vote
# ---------------------------------------------------------------------------
def test_admin_can_open_and_close_vote(client, app, data):
    login(client, "admin")

    response = client.post(
        "/admin/vote", data={"action": "open", "_csrf_token": _csrf(client)}
    )
    assert response.status_code == 302
    with app.app_context():
        assert VoteState.current().is_open is True
        assert VoteState.current().opened_at is not None

    response = client.post(
        "/admin/vote", data={"action": "close", "_csrf_token": _csrf(client)}
    )
    assert response.status_code == 302
    with app.app_context():
        assert VoteState.current().is_open is False
        assert VoteState.current().closed_at is not None


def test_user_cannot_toggle_vote(client, app, data):
    login(client, "membre0")
    response = client.post(
        "/admin/vote", data={"action": "close", "_csrf_token": _csrf(client)}
    )
    assert response.status_code == 403
    with app.app_context():
        assert VoteState.current().is_open is False


def test_reopening_resets_closed_at(client, app, data):
    login(client, "admin")
    client.post("/admin/vote", data={"action": "open", "_csrf_token": _csrf(client)})
    client.post("/admin/vote", data={"action": "close", "_csrf_token": _csrf(client)})
    client.post("/admin/vote", data={"action": "open", "_csrf_token": _csrf(client)})
    with app.app_context():
        state = VoteState.current()
        assert state.is_open is True
        assert state.closed_at is None
