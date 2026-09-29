"""Règles d'évaluation : auto-vote interdit, unicité, limites des notes, vote fermé."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from extensions import db
from models import Evaluation, VoteState
from tests.conftest import _csrf, close_vote, login, make_user, open_vote


def submit_evaluation(client, project_id, scores=None, extra=None):
    """POST du formulaire d'évaluation avec un jeton CSRF valide."""
    token = _csrf(client)
    payload = {
        "pertinence": 15,
        "innovation": 16,
        "impact": 14,
        "technologie": 17,
        "faisabilite": 8,
        "presentation": 7,
        "_csrf_token": token,
    }
    payload.update(scores or {})
    payload.update(extra or {})
    return client.post(f"/projects/{project_id}/evaluate", data=payload)


def evaluation_count(app, username):
    with app.app_context():
        return db.session.scalar(
            select(func.count())
            .select_from(Evaluation)
            .join(Evaluation.user)
            .where(Evaluation.user.has(username=username))
        )


# ---------------------------------------------------------------------------
# Interdiction de noter son propre projet
# ---------------------------------------------------------------------------
def test_user_cannot_evaluate_own_group_project_get(client, app, data):
    open_vote(app)
    login(client, "membre0")
    own_project = data["projects"][data["groups"][0].id]

    response = client.get(f"/projects/{own_project.id}/evaluate")
    assert response.status_code == 403


def test_user_cannot_evaluate_own_group_project_post(client, app, data):
    open_vote(app)
    login(client, "membre0")
    own_project = data["projects"][data["groups"][0].id]

    response = submit_evaluation(client, own_project.id)
    assert response.status_code == 403
    assert evaluation_count(app, "membre0") == 0


def test_forged_request_cannot_bypass_check(client, app, data):
    """Même en forgeant la requête HTTP, le serveur refuse (contrôle serveur)."""
    open_vote(app)
    login(client, "membre0")
    own_project = data["projects"][data["groups"][0].id]

    response = client.post(
        f"/projects/{own_project.id}/evaluate",
        data={
            "user_id": 999,  # champ ignoré
            "pertinence": 20,
            "innovation": 20,
            "impact": 20,
            "technologie": 20,
            "faisabilite": 10,
            "presentation": 10,
            "_csrf_token": _csrf(client),
        },
    )
    assert response.status_code == 403
    assert evaluation_count(app, "membre0") == 0


def test_admin_cannot_evaluate(client, app, data):
    open_vote(app)
    login(client, "admin")
    other_project = data["projects"][data["groups"][0].id]
    assert client.get(f"/projects/{other_project.id}/evaluate").status_code == 403


def test_user_without_group_cannot_evaluate(app, data):
    """Un compte USER sans groupe ne peut évaluer aucun projet."""
    with app.app_context():
        orphan = make_user("sans_groupe")
        db.session.add(orphan)
        db.session.commit()
        assert orphan.can_evaluate_project(data["projects"][data["groups"][0].id]) is False


def test_user_without_group_is_blocked_by_the_route(client, app, data):
    """... et la ROUTE le refuse aussi (pas seulement la méthode du modèle)."""
    with app.app_context():
        db.session.add(make_user("sans_groupe"))
        db.session.commit()

    open_vote(app)
    login(client, "sans_groupe")
    project = data["projects"][data["groups"][0].id]
    assert client.get(f"/projects/{project.id}/evaluate").status_code == 403
    assert submit_evaluation(client, project.id).status_code == 403


def test_dashboard_shows_no_evaluate_button_without_group(client, app, data):
    """Un membre sans groupe ne doit pas voir de bouton « Évaluer » inutilisable."""
    with app.app_context():
        db.session.add(make_user("sans_groupe"))
        db.session.commit()

    open_vote(app)
    login(client, "sans_groupe")
    response = client.get("/dashboard")
    assert response.status_code == 200
    assert "Projets à évaluer : 0/0" in response.text
    assert "Non évaluable" in response.text


# ---------------------------------------------------------------------------
# Une seule évaluation par projet
# ---------------------------------------------------------------------------
def test_user_can_evaluate_other_projects(client, app, data):
    open_vote(app)
    login(client, "membre0")
    other_project = data["projects"][data["groups"][1].id]

    assert client.get(f"/projects/{other_project.id}/evaluate").status_code == 200
    assert submit_evaluation(client, other_project.id).status_code == 302
    assert evaluation_count(app, "membre0") == 1


def test_evaluating_twice_updates_instead_of_duplicating(client, app, data):
    open_vote(app)
    login(client, "membre0")
    other_project = data["projects"][data["groups"][1].id]

    submit_evaluation(client, other_project.id, {"pertinence": 5})
    submit_evaluation(client, other_project.id, {"pertinence": 19})

    assert evaluation_count(app, "membre0") == 1
    with app.app_context():
        evaluation = db.session.scalar(select(Evaluation))
        assert evaluation.pertinence == 19


def test_unique_constraint_exists(app, data):
    with app.app_context():
        project = data["projects"][data["groups"][1].id]
        user = data["members"][0]
        db.session.add(
            Evaluation(
                user_id=user.id, project_id=project.id, pertinence=1, innovation=1
            )
        )
        db.session.commit()

        db.session.add(
            Evaluation(user_id=user.id, project_id=project.id, pertinence=1)
        )
        with pytest.raises(Exception):
            db.session.commit()
        db.session.rollback()


# ---------------------------------------------------------------------------
# Validation des notes
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "field",
    ["pertinence", "innovation", "impact", "technologie", "faisabilite", "presentation"],
)
def test_negative_scores_are_refused(client, app, data, field):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]

    response = submit_evaluation(client, project.id, {field: -5})
    assert response.status_code == 400
    assert evaluation_count(app, "membre0") == 0


def test_score_above_maximum_is_refused(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]

    response = submit_evaluation(client, project.id, {"pertinence": 21})
    assert response.status_code == 400
    assert evaluation_count(app, "membre0") == 0

    response = submit_evaluation(client, project.id, {"faisabilite": 11})
    assert response.status_code == 400
    assert evaluation_count(app, "membre0") == 0


def test_non_integer_score_is_refused(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]

    response = submit_evaluation(client, project.id, {"pertinence": "12.5"})
    assert response.status_code == 400
    assert evaluation_count(app, "membre0") == 0


def test_missing_score_is_refused(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]

    response = submit_evaluation(client, project.id, {"impact": ""})
    assert response.status_code == 400
    assert evaluation_count(app, "membre0") == 0


def test_total_is_recalculated_by_server(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]

    submit_evaluation(
        client,
        project.id,
        {
            "pertinence": 10,
            "innovation": 10,
            "impact": 10,
            "technologie": 10,
            "faisabilite": 5,
            "presentation": 5,
            # Valeurs forgées par le navigateur : totalement ignorées.
            "total": 1000000,
            "user_id": 42,
        },
    )

    with app.app_context():
        evaluation = db.session.scalar(select(Evaluation))
        # 10 + 10 + 10 + 10 + 5 + 5 = 50, et non 1 000 000.
        assert evaluation.total == 50


# ---------------------------------------------------------------------------
# Vote fermé
# ---------------------------------------------------------------------------
def test_no_evaluation_when_vote_closed(client, app, data):
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]

    assert client.get(f"/projects/{project.id}/evaluate").status_code == 403
    assert submit_evaluation(client, project.id).status_code == 403
    assert evaluation_count(app, "membre0") == 0


def test_existing_evaluation_cannot_be_modified_when_closed(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]
    submit_evaluation(client, project.id, {"pertinence": 4})

    close_vote(app)

    response = submit_evaluation(client, project.id, {"pertinence": 20})
    assert response.status_code == 403
    with app.app_context():
        assert db.session.scalar(select(Evaluation)).pertinence == 4


def test_existing_evaluation_cannot_be_deleted_when_closed(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]
    submit_evaluation(client, project.id)
    with app.app_context():
        evaluation_id = db.session.scalar(select(Evaluation.id))

    close_vote(app)

    response = client.post(
        f"/evaluations/{evaluation_id}/delete", data={"_csrf_token": _csrf(client)}
    )
    assert response.status_code == 403
    assert evaluation_count(app, "membre0") == 1


def test_evaluation_can_be_deleted_while_vote_is_open(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]
    submit_evaluation(client, project.id)
    with app.app_context():
        evaluation_id = db.session.scalar(select(Evaluation.id))

    response = client.post(
        f"/evaluations/{evaluation_id}/delete", data={"_csrf_token": _csrf(client)}
    )
    assert response.status_code == 302
    assert evaluation_count(app, "membre0") == 0


def test_user_cannot_delete_another_evaluation(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]
    submit_evaluation(client, project.id)
    with app.app_context():
        evaluation_id = db.session.scalar(select(Evaluation.id))

    login(client, "membre2")
    response = client.post(
        f"/evaluations/{evaluation_id}/delete", data={"_csrf_token": _csrf(client)}
    )
    assert response.status_code == 403


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
def test_dashboard_progress_counts_only_evaluable_projects(client, app, data):
    open_vote(app)
    login(client, "membre0")
    assert "Projets à évaluer : 0/3" in client.get("/dashboard").text

    project = data["projects"][data["groups"][1].id]
    submit_evaluation(client, project.id)
    assert "Projets à évaluer : 1/3" in client.get("/dashboard").text


def test_dashboard_hides_evaluate_button_for_own_project(client, app, data):
    open_vote(app)
    login(client, "membre0")
    own_project = data["projects"][data["groups"][0].id]
    body = client.get("/dashboard").text
    assert "Votre groupe" in body
    assert f"/projects/{own_project.id}/evaluate" not in body


def test_source_is_optional_and_not_shown_when_absent(client, app, data):
    login(client, "membre0")
    with_source = data["projects"][data["groups"][0].id]
    without_source = data["projects"][data["groups"][1].id]

    body = client.get("/dashboard").text
    assert with_source.source_url in body
    assert 'target="_blank"' in body
    assert 'rel="noopener noreferrer"' in body

    assert "En savoir plus" not in client.get(f"/projects/{without_source.id}").text


def test_source_gives_no_extra_points(client, app, data):
    """La source est un support : le total dépend uniquement des six critères."""
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]
    submit_evaluation(
        client,
        project.id,
        {"pertinence": 10, "innovation": 10, "impact": 10,
         "technologie": 10, "faisabilite": 5, "presentation": 5},
    )
    with app.app_context():
        assert db.session.scalar(select(Evaluation)).total == 50


def test_vote_state_singleton(app):
    with app.app_context():
        first = VoteState.current()
        second = VoteState.current()
        assert first.id == second.id == 1


def test_criteria_sum_to_100():
    from models import TOTAL_POINTS

    assert TOTAL_POINTS == 100


def test_user_cannot_open_vote_page(client, app, data):
    login(client, "membre0")
    assert client.get("/admin/vote").status_code == 403
