"""Test du parcours complet de l'application, étape par étape.

Ce fichier reproduit le scénario décrit dans la spécification :
créer des groupes, des utilisateurs et des projets, puis vérifier les règles
de vote et les permissions. Il sert de garde-fou de non-régression global.

Toutes les étapes utilisent la base SQLite EN MÉMOIRE : aucun fichier,
aucune donnée réelle n'est touchée.
"""

from __future__ import annotations

from extensions import db
from models import CRITERIA_MAX, Evaluation, Group, Project, User, VoteState
from tests.conftest import _csrf, login, logout, open_vote

PASSWORD = "motdepasse123"


# ---------------------------------------------------------------------------
# Helpers du scénario
# ---------------------------------------------------------------------------
def create_group(client, name):
    login(client, "admin")
    response = client.post(
        "/admin/groups",
        data={"name": name, "_csrf_token": _csrf(client)},
    )
    logout(client)
    return response


def create_project(client, name, group_id, description="Description.", source_url=""):
    login(client, "admin")
    response = client.post(
        "/admin/projects/new",
        data={
            "name": name,
            "description": description,
            "group_id": str(group_id),
            "source_url": source_url,
            "_csrf_token": _csrf(client),
        },
    )
    logout(client)
    return response


def create_user(client, username, *, group_id, role="USER", active=True):
    login(client, "admin")
    response = client.post(
        "/admin/users",
        data={
            "first_name": username.capitalize(),
            "last_name": "Test",
            "username": username,
            "password": PASSWORD,
            "group_id": str(group_id or ""),
            "role": role,
            "is_active": "1" if active else "0",
            "_csrf_token": _csrf(client)},
    )
    logout(client)
    return response


def evaluate(client, project_id, scores, **extra):
    return client.post(
        f"/projects/{project_id}/evaluate",
        data={**scores, **extra, "_csrf_token": _csrf(client)},
    )


# ---------------------------------------------------------------------------
# Étapes 1 à 4 : Constitution
# ---------------------------------------------------------------------------
def test_steps_1_to_4_create_groups_users_and_projects(client, app, data):
    """Groupes, utilisateurs, projets et association projet/groupe."""

    # Étape 1 : plusieurs groupes.
    for name in ("Groupe E", "Groupe F", "Groupe G"):
        assert create_group(client, name).status_code == 302

    with app.app_context():
        names = set(db.session.scalars(db.select(Group.name)).all())
        assert {"Groupe E", "Groupe F", "Groupe G"} <= names

        group_e = db.session.scalar(db.select(Group).where(Group.name == "Groupe E"))
        group_f = db.session.scalar(db.select(Group).where(Group.name == "Groupe F"))
        group_g = db.session.scalar(db.select(Group).where(Group.name == "Groupe G"))
        ids = {"E": group_e.id, "F": group_f.id, "G": group_g.id}

    # Étape 2 : plusieurs utilisateurs.
    for username in ("alice", "bob", "carol"):
        assert create_user(client, username, group_id=ids["E"]).status_code == 302

    # Étape 3 et 4 : plusieurs projets, chacun rattaché à son groupe.
    for letter, group_id in ids.items():
        assert create_project(
            client, f"Projet {letter}", group_id,
            source_url="https://example.com/source" if letter == "E" else "",
        ).status_code == 302

    with app.app_context():
        projects = {
            p.name: p.group_id
            for p in db.session.scalars(db.select(Project)).all()
        }
        assert projects["Projet E"] == ids["E"]
        assert projects["Projet F"] == ids["F"]
        assert projects["Projet G"] == ids["G"]

        alice = db.session.scalar(db.select(User).where(User.username == "alice"))
        assert alice.role == "USER"
        assert alice.is_active is True
        assert alice.group_id == ids["E"]


# ---------------------------------------------------------------------------
# Étapes 5 à 9 : le membre vote, et ne peut pas tricher
# ---------------------------------------------------------------------------
def test_steps_5_to_9_member_evaluates_and_cannot_bypass_rules(client, app, data):
    groups = data["groups"]
    projects = data["projects"]

    # Étape 5 : connexion d'un USER (le vote doit être ouvert pour évaluer).
    open_vote(app)
    assert login(client, "membre0").status_code == 200
    assert client.get("/dashboard").status_code == 200

    # Étape 6 : le projet de son propre groupe n'est pas évaluable.
    own = projects[groups[0].id]
    other = projects[groups[1].id]
    other2 = projects[groups[2].id]
    assert client.get(f"/projects/{own.id}/evaluate").status_code == 403
    assert f"/projects/{own.id}/evaluate" not in client.get("/dashboard").text
    assert "Vous ne pouvez pas évaluer ce projet" in client.get(
        f"/projects/{own.id}"
    ).text

    # Étape 7 : les autres projets sont évaluables.
    assert client.get(f"/projects/{other.id}/evaluate").status_code == 200
    assert client.get(f"/projects/{other2.id}/evaluate").status_code == 200

    # Étape 8 : tentative de contournement par requête HTTP directe.
    forged = evaluate(client, own.id, {field: 10 for field in CRITERIA_MAX},
                      group_id=str(groups[1].id))
    assert forged.status_code == 403
    with app.app_context():
        assert not db.session.scalar(
            db.select(Evaluation).where(Evaluation.project_id == own.id)
        )

    # Évaluation légitime du projet d'un autre groupe.
    assert evaluate(client, other.id, {"pertinence": 20, "innovation": 15,
                                       "impact": 18, "technologie": 20,
                                       "faisabilite": 8, "presentation": 9}
                    ).status_code == 302
    assert evaluate(client, other2.id, {"pertinence": 10, "innovation": 10,
                                        "impact": 10, "technologie": 10,
                                        "faisabilite": 5, "presentation": 5}
                    ).status_code == 302

    # Étape 9 : pas de doublon, et pas de total forcé par le navigateur.
    # La seconde soumission MET À JOUR l'évaluation existante (une seule ligne).
    duplicate = evaluate(client, other.id, {"pertinence": 0, "innovation": 0,
                                            "impact": 0, "technologie": 0,
                                            "faisabilite": 0, "presentation": 0},
                         total="1000")
    assert duplicate.status_code == 302  # mise à jour, pas de doublon

    with app.app_context():
        rows = {row.project_id: row for row in db.session.scalars(db.select(Evaluation)).all()}
        assert len(rows) == 2, "exactement deux évaluations pour deux projets"
        assert rows[other.id].total == 0, "total recalculé par le serveur (1000 ignoré)"
        assert rows[other.id].pertinence == 0, "notes modifiées, pas dupliquées"
        assert rows[other2.id].total == 50


# ---------------------------------------------------------------------------
# Étape 10 et 11 : fermeture du vote
# ---------------------------------------------------------------------------
def test_steps_10_and_11_closing_the_vote_freezes_evaluations(client, app, data):
    groups = data["groups"]
    projects = data["projects"]
    member = data["members"][0]

    open_vote(app)
    login(client, "membre0")
    target = projects[groups[1].id]
    evaluate(client, target.id, {"pertinence": 12, "innovation": 12, "impact": 12,
                                 "technologie": 12, "faisabilite": 5,
                                 "presentation": 5})
    evaluation = None
    with app.app_context():
        evaluation = db.session.scalar(
            db.select(Evaluation).where(
                Evaluation.user_id == member.id, Evaluation.project_id == target.id
            )
        )
    assert evaluation is not None

    # Étape 10 : fermeture du vote par l'administrateur.
    login(client, "admin")
    assert client.post(
        "/admin/vote", data={"action": "close", "_csrf_token": _csrf(client)}
    ).status_code == 302
    with app.app_context():
        assert VoteState.current().is_open is False

    # Étape 11 : plus aucune modification possible.
    login(client, "membre0")
    assert client.get(f"/projects/{target.id}/evaluate").status_code == 403

    frozen = evaluate(client, target.id, {"pertinence": 0, "innovation": 0, "impact": 0,
                                          "technologie": 0, "faisabilite": 0,
                                          "presentation": 0})
    assert frozen.status_code == 403

    with app.app_context():
        assert db.session.get(Evaluation, evaluation.id).total == 58, "valeur inchangée"


# ---------------------------------------------------------------------------
# Étape 12 et 13 : résultats et vérification manuelle des moyennes
# ---------------------------------------------------------------------------
def test_steps_12_and_13_results_are_averages(client, app, data):
    """Deux évaluateurs (groupes B et D), un total moyen calculé à la main."""
    groups = data["groups"]
    projects = data["projects"]
    target = projects[groups[0].id]  # projet du groupe A

    # Un membre du groupe A ne peut pas évaluer le projet A.
    open_vote(app)
    login(client, "membre0")
    assert client.get(f"/projects/{target.id}/evaluate").status_code == 403

    # membre1 (groupe B) évalue le projet A : autorisé. Total 100.
    login(client, "membre1")
    assert client.get(f"/projects/{target.id}/evaluate").status_code == 200
    evaluate(client, target.id, {"pertinence": 20, "innovation": 20, "impact": 20,
                                 "technologie": 20, "faisabilite": 10,
                                 "presentation": 10})

    # membre3 (groupe D) évalue le projet A : autorisé. Total 50.
    login(client, "membre3")
    evaluate(client, target.id, {"pertinence": 10, "innovation": 10, "impact": 10,
                                 "technologie": 10, "faisabilite": 5,
                                 "presentation": 5})

    login(client, "admin")
    client.post("/admin/vote", data={"action": "close",
                                     "_csrf_token": _csrf(client)})

    # Étape 12 : les résultats sont accessibles à l'administrateur.
    page = client.get("/admin/results")
    assert page.status_code == 200

    with app.app_context():
        from voting import compute_results

        result = next(r for r in compute_results() if r.project.id == target.id)

    assert result.evaluations_count == 2
    # Étape 13 : vérification manuelle.
    #   pertinence  : (20 + 10) / 2 = 15
    #   total moyen : (100 + 50) / 2 = 75
    assert result.averages["pertinence"] == 15.0
    assert result.averages["innovation"] == 15.0
    assert result.averages["impact"] == 15.0
    assert result.averages["technologie"] == 15.0
    assert result.averages["faisabilite"] == 7.5
    assert result.averages["presentation"] == 7.5
    assert result.total_average == 75.0

    detail = client.get(f"/admin/results/project/{target.id}")
    assert detail.status_code == 200

    # Un membre simple ne voit jamais les résultats.
    login(client, "membre2")
    assert client.get("/admin/results").status_code == 403


# ---------------------------------------------------------------------------
# Étape 14 : permissions ADMIN / USER
# ---------------------------------------------------------------------------
def test_step_14_permissions(client, data):
    """Toutes les routes admin sont interdites à un USER, sur toutes les méthodes."""
    forbidden = [
        "/admin/",
        "/admin/users",
        "/admin/groups",
        "/admin/projects",
        "/admin/projects/new",
        "/admin/vote",
        "/admin/results",
    ]
    login(client, "membre0")
    for url in forbidden:
        assert client.get(url).status_code == 403, f"GET {url}"

    login(client, "admin")
    for url in forbidden:
        assert client.get(url).status_code == 200, f"GET {url} en admin"

    # Un utilisateur non authentifié est redirigé vers la connexion.
    logout(client)
    for url in forbidden:
        response = client.get(url)
        assert response.status_code == 302, f"GET {url} anonyme"
        assert "/login" in response.headers["Location"]


# ---------------------------------------------------------------------------
# Étape bonus : limites des notes et validation stricte
# ---------------------------------------------------------------------------
def test_score_limits_are_enforced_server_side(client, app, data):
    open_vote(app)
    login(client, "membre0")
    target = data["projects"][data["groups"][1].id]

    too_high = evaluate(client, target.id, {"pertinence": 21, "innovation": 0,
                                            "impact": 0, "technologie": 0,
                                            "faisabilite": 0, "presentation": 0})
    assert too_high.status_code == 400

    too_high_low_criterion = evaluate(client, target.id,
                                      {"pertinence": 0, "innovation": 0, "impact": 0,
                                       "technologie": 0, "faisabilite": 11,
                                       "presentation": 0})
    assert too_high_low_criterion.status_code == 400

    negative = evaluate(client, target.id, {"pertinence": -1, "innovation": 0,
                                            "impact": 0, "technologie": 0,
                                            "faisabilite": 0, "presentation": 0})
    assert negative.status_code == 400

    not_a_number = evaluate(client, target.id, {"pertinence": "abc", "innovation": 0,
                                                "impact": 0, "technologie": 0,
                                                "faisabilite": 0, "presentation": 0})
    assert not_a_number.status_code == 400

    with app.app_context():
        assert not db.session.scalar(
            db.select(Evaluation).where(Evaluation.user_id == data["members"][0].id)
        )


def test_source_url_is_optional_and_validated(client, app, data):
    login(client, "admin")
    group_id = data["groups"][2].id

    without = create_project(client, "Sans source", group_id, source_url="")
    assert without.status_code == 302
    with app.app_context():
        project = db.session.scalar(
            db.select(Project).where(Project.name == "Sans source")
        )
        assert project.source_url is None

    bad = create_project(client, "Mauvaise source", group_id,
                         source_url="javascript:alert(1)")
    assert bad.status_code == 400
    with app.app_context():
        assert db.session.scalar(
            db.select(Project).where(Project.name == "Mauvaise source")
        ) is None

    good = create_project(client, "Bonne source", group_id,
                          source_url="https://example.com/rapport.pdf")
    assert good.status_code == 302
