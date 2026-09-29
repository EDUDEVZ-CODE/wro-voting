"""Routes utilisateur : dashboard, fiche projet et formulaire d'évaluation."""

from __future__ import annotations

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import func, select

from auth import current_user, login_required
from extensions import db, scalars
from helpers import ValidationError, get_or_404, parse_score
from models import (
    CRITERIA,
    CRITERIA_FIELDS,
    CRITERIA_MAX,
    TOTAL_POINTS,
    Evaluation,
    Project,
    User,
    VoteState,
)

main_bp = Blueprint("main", __name__)


# ---------------------------------------------------------------------------
# Fonctions métier (réutilisées par les tests et les vues)
# ---------------------------------------------------------------------------
def evaluable_projects(user: User) -> list[Project]:
    """Projets que l'utilisateur a le droit d'évaluer (tous sauf ceux de son groupe).

    Un utilisateur sans groupe (ou un administrateur) ne peut rien évaluer :
    on renvoie une liste vide, sinon la comparaison SQL ``!= None``
    ramènerait tous les projets.
    """
    if user.group_id is None:
        return []
    return scalars(
        select(Project)
        .where(Project.group_id != user.group_id)
        .order_by(Project.name)
    ).all()


def guard_can_evaluate(user: User, project: Project) -> None:
    """Vérifications serveur AVANT toute création ou modification d'évaluation.

    Le front-end ne décide de rien : ces règles sont appliquées ici, et le
    sont aussi si quelqu'un forgerait une requête HTTP. La règle
    « jamais de vote pour son propre groupe » est déléguée au modèle
    (``User.can_evaluate_project``), qui reste la source de vérité.
    """
    if not user.is_evaluator:
        abort(403)
    if not user.can_evaluate_project(project):
        abort(403)
    if not VoteState.current().is_open:
        abort(403)


def evaluation_of(user: User, project: Project) -> Evaluation | None:
    return db.session.scalar(
        select(Evaluation).where(
            Evaluation.user_id == user.id, Evaluation.project_id == project.id
        )
    )


def _scores_from_form(form) -> dict[str, int]:
    """Lit et valide les six notes du formulaire (côté serveur)."""
    return {field: parse_score(field, form.get(field)) for field in CRITERIA_FIELDS}


def _tentative_total(form) -> int:
    """Total approximatif, uniquement pour réafficher le formulaire après une erreur.

    Les notes invalides sont ignorées et le total est plafonné : une requête
    forgée ne doit pas pouvoir afficher « 1099 / 100 ».
    """
    total = 0
    for field in CRITERIA_FIELDS:
        text = str(form.get(field, "")).strip()
        if text.isdigit():
            total += min(int(text), CRITERIA_MAX[field])
    return min(total, TOTAL_POINTS)


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@main_bp.route("/dashboard")
@login_required
def dashboard():
    projects = scalars(
        select(Project).join(Project.group).order_by(Project.group_id, Project.name)
    ).all()

    evaluable = evaluable_projects(current_user)
    evaluable_ids = [p.id for p in evaluable]
    done_count = 0
    if evaluable_ids:
        done_count = (
            db.session.scalar(
                select(func.count(Evaluation.id)).where(
                    Evaluation.user_id == current_user.id,
                    Evaluation.project_id.in_(evaluable_ids),
                )
            )
            or 0
        )

    cards = []
    for project in projects:
        is_own_group = (
            current_user.group_id is not None
            and project.group_id == current_user.group_id
        )
        can_evaluate = (
            current_user.is_evaluator and current_user.can_evaluate_project(project)
        )
        cards.append(
            {
                "project": project,
                "is_own_group": is_own_group,
                "can_evaluate": can_evaluate,
                "evaluation": (
                    evaluation_of(current_user, project) if can_evaluate else None
                ),
            }
        )

    return render_template(
        "dashboard.html",
        cards=cards,
        total_to_rate=len(evaluable),
        total_done=done_count,
        total_points=TOTAL_POINTS,
    )


# ---------------------------------------------------------------------------
# Fiche projet
# ---------------------------------------------------------------------------
@main_bp.route("/projects/<int:project_id>")
@login_required
def project_detail(project_id: int):
    project = get_or_404(Project, project_id)
    is_own_group = (
        current_user.group_id is not None
        and project.group_id == current_user.group_id
    )
    can_evaluate = (
        current_user.is_evaluator and current_user.can_evaluate_project(project)
    )
    evaluation = evaluation_of(current_user, project) if can_evaluate else None

    return render_template(
        "project.html",
        project=project,
        vote_state=VoteState.current(),
        is_own_group=is_own_group,
        can_evaluate=can_evaluate,
        evaluation=evaluation,
        total_points=TOTAL_POINTS,
    )


# ---------------------------------------------------------------------------
# Évaluation
# ---------------------------------------------------------------------------
@main_bp.route("/projects/<int:project_id>/evaluate", methods=["GET", "POST"])
@login_required
def evaluate(project_id: int):
    project = get_or_404(Project, project_id)

    # Garde-fou serveur : le front-end peut être contourné, pas cette vérification.
    guard_can_evaluate(current_user, project)

    existing = evaluation_of(current_user, project)

    if request.method == "POST":
        try:
            scores = _scores_from_form(request.form)
        except ValidationError as exc:
            flash(str(exc), "error")
            return (
                render_template(
                    "evaluate.html",
                    project=project,
                    vote_state=VoteState.current(),
                    criteria=CRITERIA,
                    scores=request.form,
                    total_points=TOTAL_POINTS,
                    computed_total=_tentative_total(request.form),
                ),
                400,
            )

        # Le total est TOUT CALCULÉ par le serveur : un éventuel champ « total »
        # envoyé par le navigateur est totalement ignoré.
        total = sum(scores.values())

        if existing is None:
            evaluation = Evaluation(user_id=current_user.id, project_id=project.id)
            db.session.add(evaluation)
            created = True
        else:
            evaluation = existing
            created = False

        for field, value in scores.items():
            setattr(evaluation, field, value)

        db.session.commit()

        flash(
            "Votre évaluation a été "
            + ("enregistrée" if created else "mise à jour")
            + f" — total : {total} / {TOTAL_POINTS}.",
            "success",
        )
        return redirect(url_for("main.project_detail", project_id=project.id))

    scores = existing.scores() if existing else {field: 0 for field in CRITERIA_FIELDS}
    return render_template(
        "evaluate.html",
        project=project,
        vote_state=VoteState.current(),
        criteria=CRITERIA,
        scores=scores,
        total_points=TOTAL_POINTS,
        computed_total=existing.total if existing else 0,
    )


@main_bp.route("/evaluations/<int:evaluation_id>/delete", methods=["POST"])
@login_required
def delete_evaluation(evaluation_id: int):
    """Suppression possible uniquement par son auteur, et seulement vote ouvert."""
    evaluation = get_or_404(Evaluation, evaluation_id)
    if evaluation.user_id != current_user.id:
        abort(403)
    if not VoteState.current().is_open:
        abort(403)

    db.session.delete(evaluation)
    db.session.commit()
    flash("Votre évaluation a été supprimée.", "success")
    return redirect(url_for("main.dashboard"))
