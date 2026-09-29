"""Résultats : visibles uniquement par l'admin et seulement après fermeture du vote."""

from __future__ import annotations

from sqlalchemy import func, select

from extensions import db
from models import Evaluation, VoteState
from tests.conftest import _csrf, close_vote, login, open_vote
from tests.test_voting import submit_evaluation


def give_scores(client, project_id, scores):
    return submit_evaluation(client, project_id, scores)


def test_results_are_redirected_while_vote_is_open(client, app, data):
    open_vote(app)
    login(client, "admin")
    response = client.get("/admin/results")
    assert response.status_code == 302
    assert "/admin/vote" in response.headers["Location"]


def test_results_are_accessible_after_close(client, app, data):
    close_vote(app)
    login(client, "admin")
    response = client.get("/admin/results")
    assert response.status_code == 200
    assert "Total moyen" in response.text


def test_result_detail_is_redirected_while_vote_is_open(client, app, data):
    """Même contrat que ``/admin/results`` : redirection vers la page de vote."""
    open_vote(app)
    login(client, "admin")
    project = data["projects"][data["groups"][0].id]
    response = client.get(f"/admin/results/project/{project.id}")
    assert response.status_code == 302
    assert "/admin/vote" in response.headers["Location"]


def test_averages_are_correct_with_different_number_of_evaluators(client, app, data):
    open_vote(app)

    # Le projet B est évalué par 2 membres, le projet C par 1 seul.
    # Les évaluateurs ne font pas partie des groupes concernés.
    for username, project in (
        ("membre0", data["projects"][data["groups"][1].id]),
        ("membre2", data["projects"][data["groups"][1].id]),
        ("membre0", data["projects"][data["groups"][2].id]),
    ):
        login(client, username)
        give_scores(
            client,
            project.id,
            {"pertinence": 20, "innovation": 20, "impact": 20,
             "technologie": 20, "faisabilite": 10, "presentation": 10},
        )

    close_vote(app)
    login(client, "admin")
    body = client.get("/admin/results").text

    # Projet B : 2 évaluations à 100 -> moyenne 100.0 (pas 200, la somme)
    # Projet C : 1 évaluation à 100  -> moyenne 100.0
    # Si le total était cumulé, on verrait « 200.0 / 100 ».
    assert body.count("100.0 / 100") == 2
    assert "200.0 / 100" not in body


def test_average_is_computed_not_the_sum(app, data):
    from voting import compute_results

    with app.app_context():
        project = data["projects"][data["groups"][1].id]
        evaluators = [data["members"][0], data["members"][2]]
        for index, evaluator in enumerate(evaluators):
            db.session.add(
                Evaluation(
                    user_id=evaluator.id,
                    project_id=project.id,
                    pertinence=10 + index * 10,  # 10 et 20 -> moyenne 15
                    innovation=0,
                    impact=0,
                    technologie=0,
                    faisabilite=0,
                    presentation=0,
                )
            )
        db.session.commit()

        results = {r.project.id: r for r in compute_results()}
        target = results[project.id]
        assert target.evaluations_count == 2
        assert target.averages["pertinence"] == 15.0
        assert target.total_average == 15.0


def test_ranking_uses_average_total(client, app, data):
    with app.app_context():
        from models import Project

        best = Project(
            name="ZZZ Excellent", description="d", group_id=data["groups"][1].id
        )
        worst = Project(
            name="AAA Faible", description="d", group_id=data["groups"][2].id
        )
        db.session.add_all([best, worst])
        db.session.flush()

        db.session.add_all(
            [
                Evaluation(
                    user_id=data["members"][0].id, project_id=best.id,
                    pertinence=20, innovation=20, impact=20,
                    technologie=20, faisabilite=10, presentation=10,
                ),
                Evaluation(
                    user_id=data["members"][0].id, project_id=worst.id,
                    pertinence=1, innovation=1, impact=1,
                    technologie=1, faisabilite=1, presentation=1,
                ),
            ]
        )
        db.session.commit()

        from voting import compute_results

        results = compute_results()
        # 100 pour « best », 6 pour « worst », 0 pour les projets non notés.
        assert results[0].project.id == best.id
        assert results[0].rank == 1
        assert results[1].project.id == worst.id
        assert results[0].total_average == 100.0
        assert results[1].total_average == 6.0


def test_normal_user_never_sees_results(client, app, data):
    close_vote(app)
    login(client, "membre0")
    assert client.get("/admin/results").status_code == 403
    assert client.get("/admin/results/project/1").status_code == 403


def test_evaluation_details_are_visible_to_admin(client, app, data):
    open_vote(app)
    login(client, "membre0")
    project = data["projects"][data["groups"][1].id]
    give_scores(
        client,
        project.id,
        {"pertinence": 12, "innovation": 11, "impact": 10,
         "technologie": 13, "faisabilite": 7, "presentation": 6},
    )
    close_vote(app)

    login(client, "admin")
    response = client.get(f"/admin/results/project/{project.id}")
    assert response.status_code == 200
    assert "Détail" in response.text or "Évaluateur" in response.text


def test_participation_excludes_the_members_own_group_project(app, data):
    """``expected`` doit compter les projets évaluables, pas tous les projets.

    4 groupes, 1 projet par groupe : chaque membre peut évaluer 3 projets,
    jamais celui de son groupe.
    """
    from models import Project
    from voting import _participation_rows

    with app.app_context():
        projects_count = db.session.scalar(select(func.count()).select_from(Project))
        rows = {row["user"].username: row for row in _participation_rows(projects_count)}

        assert projects_count == 4
        assert rows["membre0"]["expected"] == 3
        assert rows["membre0"]["done"] == 0
        assert all(row["expected"] == 3 for row in rows.values())


def test_participation_reaches_100_percent(client, app, data):
    """Un membre ayant évalué tous les projets autorisés atteint 100 %."""
    open_vote(app)
    login(client, "membre0")
    for group in data["groups"][1:]:  # tous les groupes SAUF le sien
        project = data["projects"][group.id]
        give_scores(client, project.id, {"pertinence": 10})

    response = login(client, "admin")
    assert response.status_code == 200
    page = client.get("/admin/vote")
    assert page.status_code == 200
    assert "3/3" in page.text


def test_opening_an_already_open_vote_keeps_the_timestamp(client, app, data):
    """Un double-clic sur « Ouvrir » ne doit pas réécrire l'horodatage."""
    with app.app_context():
        state = VoteState.current()
        state.open()
        db.session.commit()
        first_opened_at = state.opened_at

    login(client, "admin")
    client.post(
        "/admin/vote",
        data={"action": "open", "_csrf_token": _csrf(client)},
        follow_redirects=True,
    )

    with app.app_context():
        assert VoteState.current().opened_at == first_opened_at


def test_closing_an_already_closed_vote_is_a_no_op(client, app, data):
    with app.app_context():
        close_vote(app)
        closed_at = VoteState.current().closed_at

    login(client, "admin")
    response = client.post(
        "/admin/vote",
        data={"action": "close", "_csrf_token": _csrf(client)},
        follow_redirects=True,
    )
    assert "déjà fermé" in response.text

    with app.app_context():
        assert VoteState.current().closed_at == closed_at
