"""Espace administrateur : dashboard, projets, groupes et utilisateurs."""

from __future__ import annotations

from flask import (
    Blueprint,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import func, select

from auth import admin_required, current_user
from config import BaseConfig
from extensions import db, scalars
from helpers import (
    ValidationError,
    get_or_404,
    parse_group_choice,
    parse_optional_text,
    parse_optional_url,
    parse_required_text,
    parse_role,
    parse_username,
    username_taken,
    validate_password,
)
from models import (
    ROLES,
    ROLE_ADMIN,
    ROLE_USER,
    Evaluation,
    Group,
    Project,
    User,
    VoteState,
    evaluation_counts_by_project,
    evaluation_counts_by_user,
)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


# ---------------------------------------------------------------------------
# Récupérations sûres (404 si l'objet n'existe pas)
# ---------------------------------------------------------------------------
def _active_admin_count() -> int:
    return (
        db.session.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == ROLE_ADMIN, User.is_active.is_(True))
        )
        or 0
    )


def _last_admin_guard(user: User, *, new_role: str | None = None, new_active: bool | None = None):
    """Empêche de supprimer le dernier administrateur actif.

    Sans cette protection, plus personne ne pourrait administrer l'application
    (et donc plus rouvrir le vote, ni gérer les groupes).
    """
    loses_admin = user.role == ROLE_ADMIN and user.is_active
    if new_role is not None:
        loses_admin = loses_admin and new_role != ROLE_ADMIN
    if new_active is not None:
        loses_admin = loses_admin and not new_active
    if loses_admin and _active_admin_count() <= 1:
        raise ValidationError(
            "Impossible : il doit rester au moins un administrateur actif."
        )


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@admin_bp.route("/")
@admin_required
def dashboard():
    vote_state = VoteState.current()

    stats = {
        "projects": db.session.scalar(select(func.count()).select_from(Project)) or 0,
        "groups": db.session.scalar(select(func.count()).select_from(Group)) or 0,
        "users": db.session.scalar(
            select(func.count()).select_from(User).where(User.role == ROLE_USER)
        )
        or 0,
        "evaluations": db.session.scalar(select(func.count()).select_from(Evaluation))
        or 0,
    }

    # Nombre d'évaluations par projet (repère de suivi du vote).
    counts = evaluation_counts_by_project()
    all_projects = scalars(select(Project).order_by(Project.name)).all()
    coverage = [
        {"project": p, "evaluations": counts.get(p.id, 0)} for p in all_projects
    ]

    return render_template(
        "admin/dashboard.html",
        vote_state=vote_state,
        stats=stats,
        coverage=coverage,
        active_admin_count=_active_admin_count(),
    )


# ---------------------------------------------------------------------------
# Projets
# ---------------------------------------------------------------------------
@admin_bp.route("/projects")
@admin_required
def projects():
    all_projects = scalars(
        select(Project).join(Project.group).order_by(Project.group_id, Project.name)
    ).all()
    return render_template(
        "admin/projects.html",
        projects=all_projects,
        counts=evaluation_counts_by_project(),
    )


def _project_form_data(groups):
    """Lit et valide le formulaire projet. Lève ValidationError si invalide."""
    name = parse_required_text(
        request.form.get("name"), label="Nom du projet", max_length=150
    )
    description = parse_required_text(
        request.form.get("description"), label="Description", max_length=10000
    )
    group_id = parse_group_choice(request.form.get("group_id"), groups, required=True)
    source_url = parse_optional_url(
        request.form.get("source_url"), max_length=BaseConfig.MAX_SOURCE_URL_LENGTH
    )
    return {
        "name": name,
        "description": description,
        "group_id": group_id,
        "source_url": source_url,
    }


def _project_form_raw():
    """Valeurs brutes du formulaire, pour le réafficher après une erreur."""
    return {
        "name": (request.form.get("name") or "").strip(),
        "description": (request.form.get("description") or "").strip(),
        "group_id": (request.form.get("group_id") or "").strip(),
        "source_url": (request.form.get("source_url") or "").strip(),
    }


@admin_bp.route("/projects/new", methods=["GET", "POST"])
@admin_required
def project_create():
    groups = scalars(select(Group).order_by(Group.name)).all()

    if request.method == "POST":
        try:
            data = _project_form_data(groups)
        except ValidationError as exc:
            flash(str(exc), "error")
            return (
                render_template(
                    "admin/project_form.html",
                    groups=groups,
                    form=_project_form_raw(),
                    project=None,
                ),
                400,
            )

        db.session.add(Project(**data))
        db.session.commit()
        flash("Projet créé.", "success")
        return redirect(url_for("admin.projects"))

    empty = {"name": "", "description": "", "group_id": "", "source_url": ""}
    return render_template(
        "admin/project_form.html", groups=groups, form=empty, project=None
    )


@admin_bp.route("/projects/<int:project_id>/edit", methods=["GET", "POST"])
@admin_required
def project_edit(project_id: int):
    project = get_or_404(Project, project_id)
    groups = scalars(select(Group).order_by(Group.name)).all()

    if request.method == "POST":
        try:
            data = _project_form_data(groups)
        except ValidationError as exc:
            flash(str(exc), "error")
            return (
                render_template(
                    "admin/project_form.html",
                    groups=groups,
                    form=_project_form_raw(),
                    project=project,
                ),
                400,
            )

        project.name = data["name"]
        project.description = data["description"]
        project.group_id = data["group_id"]
        project.source_url = data["source_url"]
        db.session.commit()
        flash("Projet mis à jour.", "success")
        return redirect(url_for("admin.projects"))

    form = {
        "name": project.name,
        "description": project.description,
        "group_id": str(project.group_id),
        "source_url": project.source_url or "",
    }
    return render_template(
        "admin/project_form.html", groups=groups, form=form, project=project
    )


@admin_bp.route("/projects/<int:project_id>/delete", methods=["POST"])
@admin_required
def project_delete(project_id: int):
    project = get_or_404(Project, project_id)
    name = project.name
    db.session.delete(project)  # les évaluations liées sont supprimées en cascade
    db.session.commit()
    flash(f"Projet « {name} » supprimé (avec ses évaluations).", "success")
    return redirect(url_for("admin.projects"))


# ---------------------------------------------------------------------------
# Groupes
# ---------------------------------------------------------------------------
@admin_bp.route("/groups", methods=["GET", "POST"])
@admin_required
def groups():
    form = {"name": ""}

    def render_page(status=200):
        """Réaffiche la page complète (le tableau des groupes reste visible)."""
        all_groups = scalars(select(Group).order_by(Group.name)).all()
        return (
            render_template(
                "admin/groups.html",
                form=form,
                groups=all_groups,
                user_counts=dict(
                    db.session.execute(
                        select(User.group_id, func.count(User.id)).group_by(User.group_id)
                    ).all()
                ),
                project_counts=dict(
                    db.session.execute(
                        select(Project.group_id, func.count(Project.id)).group_by(
                            Project.group_id
                        )
                    ).all()
                ),
            ),
            status,
        )

    if request.method == "POST":
        try:
            name = parse_required_text(
                request.form.get("name"), label="Nom du groupe", max_length=80
            )
        except ValidationError as exc:
            flash(str(exc), "error")
            form = {"name": str(request.form.get("name") or "")}
            return render_page(400)

        if db.session.scalar(select(Group).where(Group.name == name)) is not None:
            flash(f"Le groupe « {name} » existe déjà.", "error")
            form = {"name": name}
            return render_page(400)

        db.session.add(Group(name=name))
        db.session.commit()
        flash(f"Groupe « {name} » créé.", "success")
        return redirect(url_for("admin.groups"))

    return render_page()


@admin_bp.route("/groups/<int:group_id>/delete", methods=["POST"])
@admin_required
def group_delete(group_id: int):
    group = get_or_404(Group, group_id)
    if db.session.scalar(
        select(func.count()).select_from(User).where(User.group_id == group.id)
    ):
        flash(
            "Impossible de supprimer ce groupe : des utilisateurs y sont encore rattachés.",
            "error",
        )
        return redirect(url_for("admin.groups"))
    if db.session.scalar(
        select(func.count()).select_from(Project).where(Project.group_id == group.id)
    ):
        flash(
            "Impossible de supprimer ce groupe : des projets y sont encore rattachés.",
            "error",
        )
        return redirect(url_for("admin.groups"))

    name = group.name
    db.session.delete(group)
    db.session.commit()
    flash(f"Groupe « {name} » supprimé.", "success")
    return redirect(url_for("admin.groups"))


# ---------------------------------------------------------------------------
# Utilisateurs
# ---------------------------------------------------------------------------
def _user_form_data(groups, *, require_password: bool):
    """Lit et valide le formulaire utilisateur."""
    data = {
        "first_name": parse_optional_text(
            request.form.get("first_name"), label="Prénom", max_length=80
        ),
        "last_name": parse_optional_text(
            request.form.get("last_name"), label="Nom", max_length=80
        ),
        "username": parse_username(request.form.get("username")),
        "role": parse_role(request.form.get("role")),
        "is_active": bool(request.form.get("is_active")),
    }
    data["group_id"] = parse_group_choice(
        request.form.get("group_id"),
        groups,
        required=data["role"] == ROLE_USER,
    )

    password = (request.form.get("password") or "").strip()
    if require_password or password:
        data["password"] = validate_password(password)
    else:
        data["password"] = ""
    return data


def _users_page_context(groups, form):
    all_users = scalars(select(User).order_by(User.role, User.username)).all()
    return {
        "groups": groups,
        "form": form,
        "users": all_users,
        "eval_counts": evaluation_counts_by_user(),
        "roles": ROLES,
    }


def _redisplay_form() -> dict:
    """Copie du formulaire soumis, sans le mot de passe (jamais renvoyé au client)."""
    raw = dict(request.form)
    raw["password"] = ""
    return raw


@admin_bp.route("/users", methods=["GET", "POST"])
@admin_required
def users():
    groups = scalars(select(Group).order_by(Group.name)).all()

    if request.method == "POST":
        try:
            data = _user_form_data(groups, require_password=True)
        except ValidationError as exc:
            flash(str(exc), "error")
            return (
                render_template(
                    "admin/users.html", **_users_page_context(groups, _redisplay_form())
                ),
                400,
            )

        if username_taken(data["username"]):
            flash(
                f"Le nom d'utilisateur « {data['username']} » est déjà utilisé.", "error"
            )
            return (
                render_template(
                    "admin/users.html", **_users_page_context(groups, _redisplay_form())
                ),
                400,
            )

        user = User(
            first_name=data["first_name"],
            last_name=data["last_name"],
            username=data["username"],
            role=data["role"],
            group_id=data["group_id"],
            is_active=True,
        )
        user.set_password(data["password"])
        db.session.add(user)
        db.session.commit()

        flash(f"Utilisateur « {data['username']} » créé.", "success")
        return redirect(url_for("admin.users"))

    empty = {
        "first_name": "",
        "last_name": "",
        "username": "",
        "password": "",
        "group_id": "",
        "role": ROLE_USER,
        "is_active": "1",
    }
    return render_template("admin/users.html", **_users_page_context(groups, empty))


@admin_bp.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
@admin_required
def user_edit(user_id: int):
    user = get_or_404(User, user_id)
    groups = scalars(select(Group).order_by(Group.name)).all()

    def render_user_form(form, status=200):
        return (
            render_template(
                "admin/user_form.html",
                groups=groups,
                form=form,
                user=user,
                roles=ROLES,
            ),
            status,
        )

    if request.method == "POST":
        try:
            data = _user_form_data(groups, require_password=False)
        except ValidationError as exc:
            flash(str(exc), "error")
            return render_user_form(_redisplay_form(), 400)

        if username_taken(data["username"], exclude_id=user.id):
            flash(
                f"Le nom d'utilisateur « {data['username']} » est déjà utilisé.", "error"
            )
            return render_user_form(_redisplay_form(), 400)

        if user.id == current_user.id and (
            data["role"] != ROLE_ADMIN or not data["is_active"]
        ):
            flash(
                "Tu ne peux pas retirer tes propres droits d'administration "
                "ni désactiver ton propre compte.",
                "error",
            )
            return render_user_form(_redisplay_form(), 400)

        try:
            _last_admin_guard(
                user, new_role=data["role"], new_active=data["is_active"]
            )
        except ValidationError as exc:
            flash(str(exc), "error")
            return render_user_form(_redisplay_form(), 400)

        user.first_name = data["first_name"]
        user.last_name = data["last_name"]
        user.username = data["username"]
        user.role = data["role"]
        user.group_id = data["group_id"]
        user.is_active = data["is_active"]
        if data["password"]:
            user.set_password(data["password"])
        db.session.commit()

        flash("Utilisateur mis à jour.", "success")
        return redirect(url_for("admin.users"))

    form = {
        "first_name": user.first_name,
        "last_name": user.last_name,
        "username": user.username,
        "password": "",
        "group_id": str(user.group_id or ""),
        "role": user.role,
        "is_active": "1" if user.is_active else "0",
    }
    return render_user_form(form)


@admin_bp.route("/users/<int:user_id>/toggle", methods=["POST"])
@admin_required
def user_toggle_active(user_id: int):
    """Activer / désactiver un utilisateur (le désactivé ne peut plus se connecter)."""
    user = get_or_404(User, user_id)
    if user.id == current_user.id:
        flash("Tu ne peux pas désactiver ton propre compte.", "error")
        return redirect(url_for("admin.users"))

    try:
        _last_admin_guard(user, new_active=not user.is_active)
    except ValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.users"))

    user.is_active = not user.is_active
    db.session.commit()
    flash(
        f"Compte « {user.username} » {'réactivé' if user.is_active else 'désactivé'}.",
        "success",
    )
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def user_delete(user_id: int):
    """Supprime définitivement un compte et les évaluations qu'il a données.

    Le groupe n'est jamais supprimé : seul le compte disparaît.
    """
    user = get_or_404(User, user_id)

    if user.id == current_user.id:
        flash("Tu ne peux pas supprimer ton propre compte.", "error")
        return redirect(url_for("admin.users"))

    # Supprimer le dernier administrateur actif rendrait l'application
    # inutilisable : même garde-fou que pour la désactivation.
    try:
        _last_admin_guard(user, new_active=False)
    except ValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.users"))

    username = user.username
    # La relation est en « delete-orphan » : ses évaluations partent avec lui.
    evaluations_count = len(user.evaluations)
    db.session.delete(user)
    db.session.commit()

    detail = (
        f" et {evaluations_count} évaluation(s) associée(s)"
        if evaluations_count
        else ""
    )
    flash(f"Compte « {username} » supprimé{detail}.", "success")
    return redirect(url_for("admin.users"))
