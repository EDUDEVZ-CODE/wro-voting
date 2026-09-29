"""Authentification par session Flask + décorateurs de protection.

Choix techniques volontairement simples :
  - le mot de passe est hashé (Werkzeug, scrypt) et jamais stocké en clair ;
  - la session ne contient que l'identifiant de l'utilisateur ;
  - deux décorateurs : ``@login_required`` et ``@admin_required`` ;
  - ``current_user`` est un proxy vers ``g.current_user``, chargé à chaque
    requête par ``load_logged_in_user``.

Inscription : ``/register`` crée TOUJOURS un compte ``USER`` actif. Le rôle et
le statut ne sont jamais lus dans le formulaire — un navigateur qui forge
``role=ADMIN`` obtient un simple compte de membre.
"""

from __future__ import annotations

import secrets
from functools import wraps

from flask import (
    Blueprint,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import select
from werkzeug.local import LocalProxy
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db
from helpers import (
    ValidationError,
    is_safe_url,
    parse_group_choice,
    parse_optional_text,
    parse_password_confirmation,
    parse_username,
    username_taken,
    validate_password,
)
from models import ROLE_USER, Group, User, utcnow

auth_bp = Blueprint("auth", __name__)

#: Hachage bidon, calculé une seule fois, utilisé pour l'anti-énumération
#: de comptes lors de la connexion (cf. ``login``).
_dummy_hash: str | None = None


def _dummy_password_hash() -> str:
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = generate_password_hash(secrets.token_urlsafe(32))
    return _dummy_hash


#: Proxy vers l'utilisateur connecté (``None`` si non connecté).
current_user: LocalProxy = LocalProxy(lambda: g.get("current_user"))


# ---------------------------------------------------------------------------
# Chargement de l'utilisateur courant
# ---------------------------------------------------------------------------
def load_logged_in_user() -> None:
    """Récupère l'utilisateur de la session avant chaque requête."""
    user_id = session.get("user_id")
    if user_id is None:
        g.current_user = None
        return

    user = db.session.get(User, user_id)
    if user is None or not user.is_active:
        # Compte supprimé ou désactivé : on invalide la session.
        session.pop("user_id", None)
        g.current_user = None
        return

    g.current_user = user


# ---------------------------------------------------------------------------
# Décorateurs
# ---------------------------------------------------------------------------
def login_required(view):
    """Exige une session valide (utilisateur actif)."""

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.get("current_user") is None:
            flash("Veuillez vous connecter pour continuer.", "warning")
            return redirect(url_for("auth.login", next=request.full_path))
        return view(*args, **kwargs)

    return wrapped_view


def admin_required(view):
    """Exige un compte administrateur actif.

    Un simple utilisateur (USER) reçoit une erreur 403 : il ne peut jamais
    atteindre les fonctionnalités d'administration, même en forgeant une URL.
    """

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        user = g.get("current_user")
        if user is None:
            flash("Veuillez vous connecter pour continuer.", "warning")
            return redirect(url_for("auth.login", next=request.full_path))
        if not user.is_admin:
            abort(403)
        return view(*args, **kwargs)

    return wrapped_view


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@auth_bp.route("/", methods=["GET"])
def index():
    if g.get("current_user") is None:
        return redirect(url_for("auth.login"))
    if current_user.is_admin:
        return redirect(url_for("admin.dashboard"))
    return redirect(url_for("main.dashboard"))


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if g.get("current_user") is not None:
        return redirect(url_for("auth.index"))

    username = ""
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or not password:
            flash("Merci de saisir votre nom d'utilisateur et votre mot de passe.", "error")
            return render_template("login.html", username=username), 400

        user = db.session.scalar(db.select(User).where(User.username == username))

        # Hachage systématique, même si l'utilisateur n'existe pas : cela évite
        # de révéler par un simple chronomètre quels identifiants sont valides.
        if user is None:
            check_password_hash(_dummy_password_hash(), password)
            flash("Nom d'utilisateur ou mot de passe incorrect.", "error")
            return render_template("login.html", username=username), 401

        if not user.check_password(password):
            flash("Nom d'utilisateur ou mot de passe incorrect.", "error")
            return render_template("login.html", username=username), 401

        if not user.is_active:
            flash(
                "Ce compte a été désactivé. Contacte un administrateur.", "error"
            )
            return render_template("login.html", username=username), 403

        # Session neuve : on évite la fixation de session.
        session.clear()
        session["user_id"] = user.id
        session.permanent = True

        user.last_login_at = utcnow()
        db.session.commit()

        target = request.args.get("next")
        if is_safe_url(target):
            return redirect(target)
        if user.is_admin:
            return redirect(url_for("admin.dashboard"))
        return redirect(url_for("main.dashboard"))

    return render_template("login.html", username=username)


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    session.clear()
    flash("À bientôt !", "success")
    return redirect(url_for("auth.login"))


# ---------------------------------------------------------------------------
# Inscription
# ---------------------------------------------------------------------------
@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Créer un compte de membre.

    Règles non négociables :
      - ``role`` et ``is_active`` sont écrits ici, jamais lus dans le
        formulaire. Le HTML ne contient d'ailleurs aucun champ ``role`` ;
      - le groupe doit exister et est choisi à l'inscription ;
      - le mot de passe est hashé avant d'être enregistré ;
      - la confirmation est comparée côté serveur.
    """
    if g.get("current_user") is not None:
        return redirect(url_for("auth.index"))

    # Seuls les groupes créés par l'administrateur sont proposé.
    groups = db.session.scalars(select(Group).order_by(Group.name)).all()
    form = {"first_name": "", "last_name": "", "username": "", "group_id": ""}

    def render_page(status: int = 200):
        return render_template("register.html", form=form, groups=groups), status

    if request.method == "POST":
        # Sans groupe, l'inscription est impossible : on ne crée pas de compte
        # qui ne pourrait rien évaluer.
        if not groups:
            flash(
                "Aucun groupe n'est actuellement disponible pour l'inscription. "
                "Contactez l'administrateur.",
                "error",
            )
            return render_page(403)

        form = {
            "first_name": str(request.form.get("first_name") or "").strip(),
            "last_name": str(request.form.get("last_name") or "").strip(),
            "username": str(request.form.get("username") or "").strip(),
            "group_id": str(request.form.get("group_id") or "").strip(),
        }

        try:
            first_name = parse_optional_text(
                request.form.get("first_name"), label="Prénom", max_length=80
            )
            last_name = parse_optional_text(
                request.form.get("last_name"), label="Nom", max_length=80
            )
            username = parse_username(request.form.get("username"))
            password = validate_password(request.form.get("password"))
            parse_password_confirmation(password, request.form.get("password_confirm"))
            group_id = parse_group_choice(
                request.form.get("group_id"), groups, required=True
            )
        except ValidationError as exc:
            flash(str(exc), "error")
            return render_page(400)

        if username_taken(username):
            flash("Ce nom d'utilisateur est déjà utilisé.", "error")
            return render_page(400)

        user = User(
            first_name=first_name,
            last_name=last_name,
            username=username,
            #.Values imposées par le serveur, jamais par le navigateur.
            role=ROLE_USER,
            is_active=True,
            group_id=group_id,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        flash("Votre compte a été créé. Vous pouvez vous connecter.", "success")
        return redirect(url_for("auth.login"))

    return render_page()
