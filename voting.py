"""Ouverture / fermeture du vote et calcul des résultats.

Règles appliquées :
  - un seul vote actif : une seule ligne ``VoteState`` (id = 1) ;
  - vote fermé -> aucune création, modification ou suppression d'évaluation ;
  - les résultats ne sont visibles que par un administrateur, et seulement
    une fois le vote fermé ;
  - les résultats sont des MOYENNES par critère (les projets peuvent être
    notés par un nombre différent de personnes).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import func, select

from auth import admin_required
from extensions import db, scalars
from helpers import get_or_404
from models import (
    CRITERIA,
    CRITERIA_FIELDS,
    ROLE_USER,
    TOTAL_POINTS,
    Evaluation,
    Project,
    User,
    VoteState,
    evaluation_counts_by_user,
)

vote_bp = Blueprint("admin_vote", __name__, url_prefix="/admin")


# ---------------------------------------------------------------------------
# Ouverture / fermeture
# ---------------------------------------------------------------------------
@vote_bp.route("/vote", methods=["GET", "POST"])
@admin_required
def vote():
    vote_state = VoteState.current()
    projects_count = db.session.scalar(select(func.count()).select_from(Project)) or 0

    if request.method == "POST":
        action = (request.form.get("action") or "").strip()

        if action == "open":
            if projects_count == 0:
                flash(
                    "Impossible d'ouvrir le vote : aucun projet n'a été créé.", "error"
                )
                return redirect(url_for("admin_vote.vote"))
            if vote_state.is_open:
                flash("Le vote était déjà ouvert.", "warning")
                return redirect(url_for("admin_vote.vote"))
            vote_state.open()
            db.session.commit()
            flash(
                "Le vote est ouvert. Les membres peuvent évaluer les projets.", "success"
            )
        elif action == "close":
            if not vote_state.is_open:
                flash("Le vote était déjà fermé.", "warning")
                return redirect(url_for("admin_vote.vote"))
            vote_state.close()
            db.session.commit()
            flash(
                "Le vote est fermé. Les résultats sont désormais disponibles.",
                "success",
            )
        else:
            flash("Action inconnue.", "error")
            return redirect(url_for("admin_vote.vote"))

        return redirect(url_for("admin_vote.vote"))

    return render_template(
        "admin/vote.html",
        vote_state=vote_state,
        projects_count=projects_count,
        evaluations_count=db.session.scalar(select(func.count()).select_from(Evaluation))
        or 0,
        participations=_participation_rows(projects_count),
    )


# ---------------------------------------------------------------------------
# Résultats
# ---------------------------------------------------------------------------
@dataclass
class ProjectResult:
    project: Project
    evaluations_count: int
    averages: dict[str, float] = field(default_factory=dict)
    total_average: float = 0.0
    rank: int = 0


def compute_results() -> list[ProjectResult]:
    """Calcule la moyenne par critère et la moyenne totale de chaque projet.

    Un projet sans évaluation est conservé (total 0) pour que l'administrateur
    voie qu'il n'a pas été noté.
    """
    rows = db.session.execute(
        select(
            Project,
            func.count(Evaluation.id).label("n"),
            *[func.avg(getattr(Evaluation, name)) for name in CRITERIA_FIELDS],
        )
        .outerjoin(Evaluation, Evaluation.project_id == Project.id)
        .group_by(Project.id)
    ).all()

    results: list[ProjectResult] = []
    for row in rows:
        project = row[0]
        count = int(row[1] or 0)
        averages: dict[str, float] = {}
        for index, name in enumerate(CRITERIA_FIELDS):
            raw = row[2 + index]
            averages[name] = round(float(raw), 2) if raw is not None else 0.0

        results.append(
            ProjectResult(
                project=project,
                evaluations_count=count,
                averages=averages,
                # La moyenne des sommes est égale à la somme des moyennes.
                total_average=round(sum(averages.values()), 2),
            )
        )

    # Classement : meilleure moyenne totale d'abord.
    results.sort(key=lambda r: (-r.total_average, r.project.name.lower()))
    for index, result in enumerate(results, start=1):
        result.rank = index
    return results


@vote_bp.route("/results")
@admin_required
def results():
    vote_state = VoteState.current()
    if vote_state.is_open:
        flash(
            "Les résultats ne sont accessibles qu'une fois le vote fermé.", "warning"
        )
        return redirect(url_for("admin_vote.vote"))

    return render_template(
        "admin/results.html",
        results=compute_results(),
        criteria=CRITERIA,
        total_points=TOTAL_POINTS,
        vote_state=vote_state,
    )


@vote_bp.route("/results/project/<int:project_id>")
@admin_required
def result_detail(project_id: int):
    vote_state = VoteState.current()
    if vote_state.is_open:
        # Même comportement que ``results`` : on renvoie vers la page de vote.
        flash(
            "Les résultats ne sont accessibles qu'une fois le vote fermé.", "warning"
        )
        return redirect(url_for("admin_vote.vote"))

    project = get_or_404(Project, project_id)

    evaluations = scalars(
        select(Evaluation)
        .where(Evaluation.project_id == project.id)
        .order_by(Evaluation.created_at, Evaluation.id)
    ).all()

    return render_template(
        "admin/result_detail.html",
        project=project,
        evaluations=evaluations,
        criteria=CRITERIA,
    )


def _participation_rows(projects_count: int) -> list[dict]:
    """Suivi de la participation : une entrée par membre évaluant.

    ``expected`` est le nombre de projets réellement évaluables par ce membre,
    c'est-à-dire tous les projets SAUF ceux de son propre groupe. La barre de
    progression peut ainsi atteindre 100 %.
    """
    users = scalars(
        select(User)
        .where(User.role == ROLE_USER, User.is_active.is_(True))
        .order_by(User.username)
    ).all()

    # Nombre de projets par groupe, pour exclure le groupe du membre.
    projects_per_group = dict(
        db.session.execute(
            select(Project.group_id, func.count(Project.id)).group_by(Project.group_id)
        ).all()
    )
    counts = evaluation_counts_by_user()

    rows = []
    for user in users:
        own_group_projects = (
            projects_per_group.get(user.group_id, 0) if user.group_id else projects_count
        )
        rows.append(
            {
                "user": user,
                "done": counts.get(user.id, 0),
                "expected": max(projects_count - own_group_projects, 0),
            }
        )
    return rows
