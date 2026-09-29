"""Point d'entrée de l'application WRO Voting.

Lancement en développement :

    pip install -r requirements.txt
    python app.py

Initialisation :

    flask --app app init-db
    flask --app app create-admin

Production :

    gunicorn "wsgi:app"
"""

from __future__ import annotations

import os
import sys

import click
from flask import Flask, render_template

from admin import admin_bp
from auth import auth_bp, current_user, load_logged_in_user
from config import INSTANCE_DIR, get_config
from extensions import db
from helpers import (
    ValidationError,
    csrf_protect,
    generate_csrf_token,
    parse_username,
    validate_password,
)
from models import ROLE_ADMIN, Group, User, VoteState
from routes import main_bp
from voting import vote_bp


def create_app(config_name: str | None = None) -> Flask:
    """Fabrique d'application Flask (pattern officiel Flask)."""
    app = Flask(__name__, instance_relative_config=False)
    app.config.from_object(get_config(config_name))

    if not app.config.get("SECRET_KEY"):
        raise RuntimeError(
            "SECRET_KEY est obligatoire. Définissez-la dans les variables "
            "d'environnement (ou dans un fichier .env)."
        )

    os.makedirs(INSTANCE_DIR, exist_ok=True)

    db.init_app(app)

    # --- Sécurité -----------------------------------------------------------
    app.before_request(csrf_protect)
    app.before_request(load_logged_in_user)

    @app.after_request
    def set_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "no-referrer-when-downgrade")
        return response

    # --- Blueprints ---------------------------------------------------------
    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(vote_bp)
    app.register_blueprint(main_bp)

    # --- Jinja : variables disponibles partout ------------------------------
    from models import CRITERIA_SHORT

    @app.context_processor
    def inject_globals():
        try:
            vote_state = VoteState.peek()
        except Exception:  # pragma: no cover - base indisponible
            db.session.rollback()
            vote_state = VoteState(id=1, is_open=False)
        return {
            "current_user": current_user,
            "vote_state": vote_state,
            "csrf_token": generate_csrf_token,
            "short_labels": CRITERIA_SHORT,
        }

    # --- Gestion des erreurs ------------------------------------------------
    _register_error_handlers(app)

    # --- Commandes CLI ------------------------------------------------------
    _register_cli(app)

    return app


def _register_error_handlers(app: Flask) -> None:
    @app.errorhandler(400)
    def bad_request(error):
        return _error_page(400, "Requête invalide", getattr(error, "description", "")), 400

    @app.errorhandler(403)
    def forbidden(error):
        return (
            _error_page(
                403,
                "Accès refusé",
                "Vous n'avez pas le droit d'accéder à cette page.",
            ),
            403,
        )

    @app.errorhandler(404)
    def not_found(error):
        return _error_page(404, "Page introuvable", "Cette page n'existe pas."), 404

    @app.errorhandler(500)
    def server_error(error):  # pragma: no cover - difficile à reproduire en test
        db.session.rollback()
        return _error_page(500, "Erreur interne", "Une erreur est survenue."), 500


def _error_page(code: int, title: str, message: str):
    return render_template("error.html", code=code, title=title, message=message)


def _register_cli(app: Flask) -> None:
    @app.cli.command("init-db")
    @click.option("--drop", is_flag=True, help="Supprime les tables existantes avant.")
    def init_db(drop: bool) -> None:
        """Crée les tables de la base de données."""
        if drop:
            if not click.confirm(
                "Supprimer toutes les tables existantes ?", abort=True
            ):
                raise click.Abort()
            db.drop_all()
            click.echo("Tables supprimées.")
        db.create_all()
        VoteState.current()
        click.echo("Base de données initialisée.")

    @app.cli.command("create-admin")
    @click.option("--username", prompt=True, help="Nom d'utilisateur de l'admin.")
    @click.option("--first-name", default="", help="Prénom (facultatif).")
    @click.option("--last-name", default="", help="Nom (facultatif).")
    @click.option(
        "--password",
        prompt=True,
        hide_input=True,
        confirmation_prompt=True,
        help="Mot de passe (au moins 8 caractères).",
    )
    def create_admin(username: str, first_name: str, last_name: str, password: str) -> None:
        """Crée le premier compte administrateur (mot de passe saisi à l'installation)."""
        # On réutilise EXACTEMENT les validations des formulaires web, pour qu'un
        # administrateur créé en ligne de commande reste modifiable ensuite.
        try:
            username = parse_username(username)
            password = validate_password(password)
        except ValidationError as exc:
            click.echo(str(exc), err=True)
            sys.exit(1)

        db.create_all()

        if db.session.scalar(db.select(User).where(User.username == username)):
            click.echo(f"L'utilisateur « {username} » existe déjà.", err=True)
            sys.exit(1)

        user = User(
            username=username,
            first_name=(first_name or "").strip(),
            last_name=(last_name or "").strip(),
            role=ROLE_ADMIN,
            is_active=True,
            group_id=None,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        click.echo(f"Administrateur « {username} » créé avec succès.")

    @app.cli.command("create-group")
    @click.argument("name")
    def create_group(name: str) -> None:
        """Crée un groupe : flask --app app create-group "Groupe A" """
        name = (name or "").strip()
        if not name:
            click.echo("Le nom du groupe est obligatoire.", err=True)
            sys.exit(1)
        db.create_all()
        if db.session.scalar(db.select(Group).where(Group.name == name)):
            click.echo(f"Le groupe « {name} » existe déjà.", err=True)
            sys.exit(1)
        db.session.add(Group(name=name))
        db.session.commit()
        click.echo(f"Groupe « {name} » créé.")


app = create_app()


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    app.run(
        host=host,
        port=int(os.environ.get("PORT", 5000)),
        debug=app.config.get("DEBUG", False),
        # Le débogueur interactif reste réservé à la machine locale : il ne doit
        # jamais être exposé sur un réseau.
        use_debugger=host in ("127.0.0.1", "localhost", "::1"),
    )
