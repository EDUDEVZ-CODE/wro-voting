"""Contrôle visuel automatisé : rendu de toutes les pages avec des données.

On construit un jeu de données réaliste (groupes, projets, évaluations,
sources, vote ouvert puis fermé) puis on rend chaque page accessible à chaque
rôle. On cherche les anomalies visibles à l'écran :

* variables de template non résolues (``{{ ... }}``, ``{% ... %}``) ;
* ``None`` / ``Undefined`` affichés à l'utilisateur ;
* balises qui se ferment dans le mauvais ordre ;
* liens sources sans attributs de sécurité ;
* pages vides alors qu'il y a des données.
"""

from __future__ import annotations

import re
import sys

sys.path.insert(0, ".")

# Importer le conftest avant l'app : il force APP_ENV=testing et allège le
# hachage des mots de passe (la base reste SQLite en mémoire).
from tests.conftest import _csrf, login  # noqa: E402

from app import create_app  # noqa: E402
from extensions import db  # noqa: E402
from models import Group, Project, User, VoteState  # noqa: E402

PASSWORD = "motdepasse123"

ANOMALIES = (
    "{{",
    "{%",
    "Undefined",
    "jinja2.exceptions",
    "werkzeug.debug",
    "Traceback (most recent call last)",
    ">None<",
    ">None ",
    "None</",
    "None)",
)


def seed(app):
    """Données de démonstration réalistes (texte français accentué)."""
    with app.app_context():
        groups = []
        for index in range(1, 4):
            group = Group(name=f"Groupe {index}")
            db.session.add(group)
            groups.append(group)
        db.session.commit()

        users = [
            ("admin", "ADMIN", None),
            ("membre1", "USER", groups[0].id),
            ("membre2", "USER", groups[1].id),
            ("membre3", "USER", groups[2].id),
        ]
        for username, role, group_id in users:
            user = User(username=username, role=role, group_id=group_id)
            user.set_password(PASSWORD)
            db.session.add(user)

        projects = []
        for number, group in enumerate(groups, start=1):
            project = Project(
                name=f"Projetretenu n°{number}",
                description=(
                    "Une description d'sufficient length to be realistic, "
                    "avec des accents : é, è, ê, ù, ç. Elle comporte "
                    "plusieurs lignes de texte afin de vérifier le rendu "
                    "sur mobile comme sur grand écran."
                ),
                group_id=group.id,
            )
            db.session.add(project)
            projects.append(project)
        db.session.commit()

        # Un projet avec une source très longue pour tester l'affichage.
        long_url = "https://exemple.gouv.fr/" + "a" * 90 + "?ref=rapport"
        projects[0].source_url = long_url
        projects[1].source_url = "https://exemple.org/demo"
        projects[2].source_url = None
        db.session.commit()

        state = VoteState.current()
        state.open()
        db.session.commit()
        return [g.id for g in groups], [p.id for p in projects]


def check(page_name, text, findings, *, expect_content=None):
    """Analyse le HTML rendu d'une page."""
    for word in ANOMALIES:
        if word in text:
            findings.append(f"{page_name}: contient {word!r}")

    # Balises non fermées (contrôle grossier mais utile).
    for tag in ("div", "table", "form", "section", "header", "footer", "nav"):
        opened = len(re.findall(rf"<{tag}[\s>]", text))
        closed = len(re.findall(rf"</{tag}>", text))
        if opened != closed:
            findings.append(f"{page_name}: <{tag}> ouverte {opened} fois, fermée {closed}")

    # Liens externes : target et rel obligatoires.
    for link in re.findall(r'<a\s[^>]*href="https?://[^"]*"[^>]*>', text):
        if "target=" not in link:
            findings.append(f"{page_name}: lien externe sans target : {link[:70]}")
        if "noopener" not in link:
            findings.append(f"{page_name}: lien externe sans noopener : {link[:70]}")

    if expect_content and expect_content not in text:
        findings.append(f"{page_name}: contenu attendu {expect_content!r} absent")


def main():
    # ``create_app("testing")`` force SQLite en mémoire : ce script ne doit
    # JAMAIS lire le DATABASE_URL du .env (qui pointe sur Supabase).
    app = create_app("testing")
    with app.app_context():
        db.create_all()
    group_ids, project_ids = seed(app)

    findings: list[str] = []
    pages_checked = 0

    with app.test_client() as client:
        # ---------- Anonyme : connexion et inscription ----------
        anonymous_pages = [
            ("/login", "WRO Future Innovators"),
            ("/register", "compte"),
        ]
        for path, expect in anonymous_pages:
            response = client.get(path)
            if response.status_code >= 400:
                findings.append(f"anonyme {path}: HTTP {response.status_code}")
            check(f"anonyme {path}", response.get_data(as_text=True), findings,
                  expect_content=expect)
            pages_checked += 1

        # ---------- Membre USER, vote ouvert ----------
        login(client, "membre1")
        member_pages = [
            ("/dashboard", "Bonjour,"),
            (f"/projects/{project_ids[0]}", "Projetretenu"),
            (f"/projects/{project_ids[1]}/evaluate", "du projet"),
            (f"/projects/{project_ids[2]}", "Projetretenu"),
        ]
        for path, expect in member_pages:
            response = client.get(path, follow_redirects=True)
            if response.status_code >= 400:
                findings.append(f"membre {path}: HTTP {response.status_code}")
            check(f"membre {path}", response.get_data(as_text=True), findings,
                  expect_content=expect)
            pages_checked += 1

        # ---------- Administrateur, vote ouvert ----------
        client.post("/logout", data={"_csrf_token": _csrf(client)})
        login(client, "admin")
        admin_pages = [
            ("/", "Dashboard administrateur"),
            ("/admin/groups", "Groupes"),
            ("/admin/projects", "Projets"),
            ("/admin/projects/new", "projet"),
            (f"/admin/projects/{project_ids[0]}/edit", "Modifier le projet"),
            ("/admin/users", "Utilisateurs"),
            ("/admin/vote", "tat du vote"),
        ]
        for path, expect in admin_pages:
            response = client.get(path, follow_redirects=True)
            if response.status_code >= 400:
                findings.append(f"admin {path}: HTTP {response.status_code}")
            check(f"admin {path}", response.get_data(as_text=True), findings,
                  expect_content=expect)
            pages_checked += 1

        # ---------- Résultats : visibles une fois le vote fermé ----------
        client.get("/admin/vote")
        client.post(
            "/admin/vote",
            data={"action": "close", "_csrf_token": _csrf(client)},
            follow_redirects=True,
        )
        closed_pages = [
            ("/admin/results", "sultats"),
            (f"/admin/results/project/{project_ids[0]}", "Projetretenu"),
        ]
        for path, expect in closed_pages:
            response = client.get(path, follow_redirects=True)
            if response.status_code >= 400:
                findings.append(f"admin {path}: HTTP {response.status_code}")
            check(f"admin {path} (vote fermé)", response.get_data(as_text=True),
                  findings, expect_content=expect)
            pages_checked += 1

        # ---------- Page d'erreur ----------
        response = client.get("/page-inexistante")
        if response.status_code != 404:
            findings.append(f"/page-inexistante: HTTP {response.status_code} au lieu de 404")
        check("/page-inexistante", response.get_data(as_text=True), findings)
        pages_checked += 1

        # ---------- Un membre ne doit pas voir l'administration ----------
        client.post("/logout", data={"_csrf_token": _csrf(client)})
        login(client, "membre1")
        for path in ("/admin/", "/admin/users", "/admin/results", "/admin/vote",
                     "/admin/projects"):
            response = client.get(path)
            if response.status_code not in (302, 401, 403):
                findings.append(
                    f"membre sur {path}: HTTP {response.status_code} (refus attendu)"
                )
            pages_checked += 1

    print(f"Pages contrôlées : {pages_checked} (groupes {len(group_ids)})")
    if findings:
        print(f"\n{len(findings)} anomalie(s) detectee(s) :")
        for item in findings:
            print(f"  - {item}")
        return 1
    print("Aucune anomalie de rendu detectee.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
