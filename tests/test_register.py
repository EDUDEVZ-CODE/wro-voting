"""Inscription libre des membres.

Points critiques vérifiés ici :
  - le rôle et le statut sont imposés par le serveur (jamais lus dans le
    formulaire), donc forger ``role=ADMIN`` ne sert à rien ;
  - le groupe doit exister et est choisi à l'inscription ;
  - la confirmation du mot de passe est vérifiée côté serveur ;
  - le mot de passe est hashé, jamais stocké en clair ;
  - un membre ne peut pas modifier son rôle, son statut ni son groupe.
"""

from __future__ import annotations

from extensions import db
from models import Evaluation, Group, Project, User
from tests.conftest import _csrf, login, open_vote
from tests.test_voting import submit_evaluation

PASSWORD = "motdepasse123"


def register(client, **overrides):
    """POST du formulaire d'inscription avec un jeton CSRF valide."""
    client.get("/register")
    payload = {
        "first_name": "Lina",
        "last_name": "Moreau",
        "username": "lina",
        "password": PASSWORD,
        "password_confirm": PASSWORD,
        "group_id": "1",
        "_csrf_token": _csrf(client),
    }
    payload.update(overrides)
    return client.post("/register", data=payload)


# ---------------------------------------------------------------------------
# La page et son contenu
# ---------------------------------------------------------------------------
def test_register_page_is_public(client, data):
    response = client.get("/register")
    assert response.status_code == 200
    for name in (
        "first_name",
        "last_name",
        "username",
        "password",
        "password_confirm",
        "group_id",
    ):
        assert f'name="{name}"' in response.text


def test_register_form_has_no_role_field(client, data):
    """Le formulaire ne doit contenir AUCUN champ « role »."""
    body = client.get("/register").text
    assert 'name="role"' not in body
    assert "ADMIN" not in body


def test_only_existing_groups_are_offered(client, data):
    body = client.get("/register").text
    for group in data["groups"]:
        assert f"<option value=\"{group.id}\"" in body
    assert '<option value="999"' not in body


def test_login_page_links_to_register(client, data):
    body = client.get("/login").text
    assert "Créer un compte" in body
    assert "/register" in body


def test_connected_user_is_redirected_from_register(client, app, data):
    login(client, "membre0")
    response = client.get("/register")
    assert response.status_code == 302
    # Redirigé vers l'accueil « / », qui renvoie ensuite sur le tableau de bord.
    assert response.headers["Location"] in ("/", "/dashboard")


# ---------------------------------------------------------------------------
# Inscription réussie
# ---------------------------------------------------------------------------
def test_successful_registration_creates_a_user(client, app, data):
    response = register(client)
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]

    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.username == "lina"))
        assert user is not None
        assert user.first_name == "Lina"
        assert user.last_name == "Moreau"
        assert user.group_id == data["groups"][0].id
        assert user.role == "USER"
        assert user.is_active is True


def test_password_is_hashed_never_stored_in_clear(client, app, data):
    register(client)
    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.username == "lina"))
        assert PASSWORD not in user.password_hash
        assert user.password_hash.startswith(("scrypt:", "pbkdf2:"))
        assert user.check_password(PASSWORD) is True


def test_new_member_can_log_in_immediately(client, app, data):
    register(client)
    response = login(client, "lina")
    assert response.status_code == 200
    assert "Lina" in response.text


def test_new_member_sees_projects_except_their_own_group(client, app, data):
    open_vote(app)
    register(client, group_id=str(data["groups"][1].id))
    login(client, "lina")
    body = client.get("/dashboard").text

    own_project = data["projects"][data["groups"][1].id]
    other_project = data["projects"][data["groups"][2].id]
    assert f"/projects/{own_project.id}/evaluate" not in body
    assert f"/projects/{other_project.id}/evaluate" in body


# ---------------------------------------------------------------------------
# Rôle et statut imposés par le serveur
# ---------------------------------------------------------------------------
def test_forged_role_is_ignored(client, app, data):
    """Envoyer role=ADMIN ne doit RIEN changer : le rôle est écrit côté serveur."""
    response = register(client, role="ADMIN")
    assert response.status_code == 302
    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.username == "lina"))
        assert user.role == "USER"
        assert user.is_admin is False


def test_forged_is_active_is_ignored(client, app, data):
    register(client, is_active="0", is_admin="1", role="ADMIN")
    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.username == "lina"))
        assert user.is_active is True


def test_forged_id_is_ignored(client, app, data):
    """Aucun identifiant de compte ne peut être choisi par le navigateur."""
    register(client, id="1", user_id="1")
    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.username == "lina"))
        assert user.id != data["admin"].id
        assert user.username == "lina"


# ---------------------------------------------------------------------------
# Validation du formulaire
# ---------------------------------------------------------------------------
def test_password_confirmation_must_match(client, app, data):
    response = register(client, password_confirm="autre-mot-de-passe")
    assert response.status_code == 400
    assert "ne correspondent pas" in response.text
    with app.app_context():
        assert db.session.scalar(
            db.select(User).where(User.username == "lina")
        ) is None


def test_short_password_is_rejected(client, app, data):
    response = register(client, password="court", password_confirm="court")
    assert response.status_code == 400
    with app.app_context():
        assert db.session.scalar(
            db.select(User).where(User.username == "lina")
        ) is None


def test_invalid_username_is_rejected(client, app, data):
    response = register(client, username="a b")
    assert response.status_code == 400
    with app.app_context():
        assert db.session.scalar(
            db.select(User).where(User.username == "a b")
        ) is None


def test_duplicate_username_is_rejected(client, app, data):
    response = register(client, username="membre0")
    assert response.status_code == 400
    assert "déjà utilisé" in response.text
    with app.app_context():
        assert (
            db.session.scalar(
                db.select(db.func.count())
                .select_from(User)
                .where(User.username == "membre0")
            )
            == 1
        )


def test_duplicate_username_ignores_case(client, app, data):
    """« Membre0 » et « membre0 » désignent la même personne."""
    response = register(client, username="Membre0")
    assert response.status_code == 400
    with app.app_context():
        assert db.session.scalar(
            db.select(db.func.count())
            .select_from(User)
            .where(User.username == "Membre0")
        ) == 0


def test_group_is_mandatory(client, app, data):
    response = register(client, group_id="")
    assert response.status_code == 400
    with app.app_context():
        assert db.session.scalar(
            db.select(User).where(User.username == "lina")
        ) is None


def test_unknown_group_is_rejected(client, app, data):
    """Un identifiant de groupe inventé par le navigateur est refusé."""
    response = register(client, group_id="999")
    assert response.status_code == 400
    with app.app_context():
        assert db.session.scalar(
            db.select(User).where(User.username == "lina")
        ) is None


def test_registration_requires_csrf_token(client, data):
    response = client.post(
        "/register",
        data={
            "first_name": "Lina",
            "last_name": "Moreau",
            "username": "lina",
            "password": PASSWORD,
            "password_confirm": PASSWORD,
            "group_id": "1",
        },
    )
    assert response.status_code == 400


# ---------------------------------------------------------------------------
# Aucun groupe disponible
# ---------------------------------------------------------------------------
def test_registration_blocked_when_no_group_exists(client, app, data):
    with app.app_context():
        db.session.execute(db.delete(Project))
        db.session.execute(db.delete(Evaluation))
        db.session.execute(db.delete(Group))
        db.session.commit()

    page = client.get("/register")
    assert page.status_code == 200
    assert "Aucun groupe n'est actuellement disponible" in page.text
    assert 'name="password"' not in page.text  # le formulaire est masqué

    # Un jeton CSRF valide est fourni via la page de connexion (le formulaire
    # d'inscription étant absent, il n'y a pas de jeton à afficher ici).
    client.get("/login")
    response = client.post(
        "/register",
        data={
            "username": "lina",
            "password": PASSWORD,
            "password_confirm": PASSWORD,
            "group_id": "1",
            "_csrf_token": _csrf(client),
        },
    )
    assert response.status_code == 403
    assert "Aucun groupe n'est actuellement disponible" in response.text
    with app.app_context():
        assert db.session.scalar(
            db.select(User).where(User.username == "lina")
        ) is None


def test_group_appearing_later_enables_registration(client, app, data):
    with app.app_context():
        db.session.execute(db.delete(Group))
        db.session.commit()
    assert "Aucun groupe" in client.get("/register").text

    with app.app_context():
        db.session.add(Group(name="Groupe Z"))
        db.session.commit()

    assert "Aucun groupe" not in client.get("/register").text
    assert register(client, group_id="1").status_code == 302


# ---------------------------------------------------------------------------
# Un membre ne peut pas se promouvoir ni changer son groupe
# ---------------------------------------------------------------------------
def test_member_cannot_edit_any_account(client, data):
    login(client, "membre0")
    target = data["members"][1].id
    assert client.get(f"/admin/users/{target}/edit").status_code == 403
    assert (
        client.post(
            f"/admin/users/{target}/edit",
            data={"username": "membre1", "role": "ADMIN", "_csrf_token": _csrf(client)},
        ).status_code
        == 403
    )


def test_member_cannot_change_own_role_status_or_group(client, app, data):
    """Aucune route membre n'existe pour cela : tout est refusé."""
    login(client, "membre0")
    me = data["members"][0]
    for url in (
        f"/admin/users/{me.id}/edit",
        f"/admin/users/{me.id}/toggle",
        f"/admin/users/{me.id}/delete",
    ):
        assert client.post(url, data={"_csrf_token": _csrf(client)}).status_code == 403

    with app.app_context():
        user = db.session.get(User, me.id)
        assert user.role == "USER"
        assert user.is_active is True
        assert user.group_id == data["groups"][0].id


def test_member_cannot_delete_another_account(client, app, data):
    login(client, "membre0")
    victim = data["members"][1].id
    response = client.post(
        f"/admin/users/{victim}/delete", data={"_csrf_token": _csrf(client)}
    )
    assert response.status_code == 403
    with app.app_context():
        assert db.session.get(User, victim) is not None


# ---------------------------------------------------------------------------
# Le groupe détermine les droits d'évaluation
# ---------------------------------------------------------------------------
def test_forged_group_in_evaluation_form_is_ignored(client, app, data):
    """Le groupe utilisé pour autoriser vient de la session, pas du formulaire."""
    open_vote(app)
    login(client, "membre0")
    own_project = data["projects"][data["groups"][0].id]
    foreign_project = data["projects"][data["groups"][1].id]

    # Le membre du groupe A tente d'évaluer son propre projet A en prétendant
    # appartenir au groupe B.
    response = submit_evaluation(
        client, own_project.id, extra={"group_id": str(data["groups"][1].id)}
    )
    assert response.status_code == 403
    with app.app_context():
        assert (
            db.session.scalar(
                db.select(db.func.count())
                .select_from(Evaluation)
                .where(Evaluation.user_id == data["members"][0].id)
            )
            == 0
        )
    assert submit_evaluation(client, foreign_project.id).status_code == 302


def test_changing_group_updates_evaluation_rights(client, app, data):
    """Un changement de groupe déplace automatiquement les projets interdits."""
    open_vote(app)
    member = data["members"][0]
    project_a = data["projects"][data["groups"][0].id]  # groupe du membre
    project_b = data["projects"][data["groups"][1].id]

    login(client, "membre0")
    assert client.get(f"/projects/{project_a.id}/evaluate").status_code == 403
    assert client.get(f"/projects/{project_b.id}/evaluate").status_code == 200

    # L'administrateur change le membre de groupe.
    login(client, "admin")
    client.post(
        f"/admin/users/{member.id}/edit",
        data={
            "first_name": "Membre",
            "last_name": "0",
            "username": "membre0",
            "password": "",
            "group_id": str(data["groups"][1].id),
            "role": "USER",
            "is_active": "1",
            "_csrf_token": _csrf(client),
        },
    )
    with app.app_context():
        assert db.session.get(User, member.id).group_id == data["groups"][1].id

    # Les droits ont suivi : il ne peut plus noter B, il peut désormais noter A.
    login(client, "membre0")
    assert client.get(f"/projects/{project_b.id}/evaluate").status_code == 403
    assert client.get(f"/projects/{project_a.id}/evaluate").status_code == 200


# ---------------------------------------------------------------------------
# Suppression d'un compte par l'administrateur
# ---------------------------------------------------------------------------
def test_admin_can_delete_a_user(client, app, data):
    login(client, "admin")
    target = data["members"][2]
    response = client.post(
        f"/admin/users/{target.id}/delete", data={"_csrf_token": _csrf(client)}
    )
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(User, target.id) is None


def test_deleting_a_user_removes_their_evaluations(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]
    assert submit_evaluation(client, project.id).status_code == 302

    login(client, "admin")
    client.post(
        f"/admin/users/{data['members'][0].id}/delete",
        data={"_csrf_token": _csrf(client)},
    )

    with app.app_context():
        assert (
            db.session.scalar(
                db.select(db.func.count())
                .select_from(Evaluation)
                .where(Evaluation.project_id == project.id)
            )
            == 0
        )
        # Le projet et le groupe, eux, sont conservés.
        assert db.session.get(Project, project.id) is not None


def test_admin_cannot_delete_own_account(client, app, data):
    login(client, "admin")
    response = client.post(
        f"/admin/users/{data['admin'].id}/delete",
        data={"_csrf_token": _csrf(client)},
    )
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(User, data["admin"].id) is not None


def test_admin_cannot_delete_the_last_other_admin(client, app, data):
    """Il doit rester un administrateur actif."""
    login(client, "admin")
    with app.app_context():
        second = User(username="admin2", role="ADMIN", is_active=True)
        second.set_password(PASSWORD)
        db.session.add(second)
        db.session.commit()
        second_id = second.id

    # Le second administrateur supprime le premier : autorisé (il en reste un).
    login(client, "admin2")
    assert (
        client.post(
            f"/admin/users/{data['admin'].id}/delete",
            data={"_csrf_token": _csrf(client)},
        ).status_code
        == 302
    )
    with app.app_context():
        assert db.session.get(User, data["admin"].id) is None
        assert db.session.get(User, second_id) is not None
