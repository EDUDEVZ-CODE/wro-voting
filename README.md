# WRO Voting — sélection interne du club

Petite application web de vote interne pour choisir le projet du club qui
représentera le club à la **WRO Future Innovators**.

**Stack** : Flask · Jinja2 · HTML5 · CSS3 · JavaScript vanilla · SQLAlchemy ·
SQLite (dev) / PostgreSQL (prod) · Gunicorn.

Aucun framework frontend, aucun bundler, aucune étape de build.

---

## 1. Démarrage rapide (local)

```bash
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Linux / macOS

pip install -r requirements.txt

flask --app app init-db
flask --app app create-admin
flask --app app create-group "Groupe A"
flask --app app create-group "Groupe B"

python app.py                  # http://127.0.0.1:5000
```

`create-admin` demande le nom d'utilisateur et le mot de passe **à
l'installation**. Aucun mot de passe n'est codé en dur dans le dépôt.

### Fichier `.env` (facultatif en local)

Un fichier `.env` à la racine est lu automatiquement au démarrage
(`python-dotenv`). Copiez `.env.example` en `.env` et adaptez les valeurs :

```dotenv
SECRET_KEY=une-longue-chaine-aleatoire-unique
APP_ENV=development
```

En développement, sans `SECRET_KEY`, l'application démarre quand même avec une
clé temporaire **et affiche un avertissement** : les sessions sont alors
invalidées à chaque redémarrage. En production, l'application refuse de démarrer
si `SECRET_KEY` ou `DATABASE_URL` manque.

`APP_ENV` accepte `development` (défaut), `testing` et `production`. Toute autre
valeur provoque une erreur : on ne veut jamais démarrer en mode debug par
inadvertance.

---

## 2. Règles métier appliquées côté serveur

| Règle | Où elle est appliquée |
| --- | --- |
| Le rôle `USER` et le statut actif sont imposés à l'inscription | `auth.register` écrit `role=ROLE_USER, is_active=True` ; aucun champ `role` n'existe dans le formulaire |
| Le groupe est choisi à l'inscription parmi les groupes existants | `helpers.parse_group_choice` (l'id envoyé est vérifié en base) |
| Confirmation du mot de passe vérifiée | `helpers.parse_password_confirmation` |
| Nom d'utilisateur unique | contrainte `UNIQUE` + `helpers.username_taken` (insensible à la casse) |
| Un utilisateur n'évalue jamais le projet de son groupe | `User.can_evaluate_project` (source de vérité) → `routes.guard_can_evaluate` → `abort(403)` |
| Un membre sans groupe n'évalue rien | idem (`can_evaluate_project` renvoie `False` si `group_id` est vide) |
| Un administrateur n'évalue pas | `routes.guard_can_evaluate` (`is_evaluator`) |
| Le groupe utilisé pour autoriser vient de la session, jamais du formulaire | `current_user.group_id` dans `routes` |
| Un membre ne peut ni changer son rôle, ni son groupe, ni son statut | aucune route membre ne le permet : tout est sous `/admin` (`@admin_required`) |
| Un seul vote actif à la fois | table `vote_state`, ligne unique `id = 1` |
| Une seule évaluation par (utilisateur, projet) | contrainte `UNIQUE(user_id, project_id)` + logique de mise à jour |
| Notes dans les limites des critères | `helpers.parse_score` + `CHECK` constraints SQL |
| Aucune note négative | `helpers.parse_score` + `CHECK ... BETWEEN 0 AND n` |
| Le total est recalculé par le serveur | `Evaluation.total` (propriété) — tout champ `total` envoyé est ignoré |
| Évaluation impossible si le vote est fermé | `guard_can_evaluate` / `delete_evaluation` |
| Résultats réservés à l'admin, et seulement après fermeture | `@admin_required` + `voting.results` |
| Les résultats sont des moyennes | `voting.compute_results` (`AVG` par critère) |
| La source est facultative et ne donne aucun point | champ `source_url` nullable, jamais utilisé dans le calcul |
| Au moins un administrateur actif reste toujours | `admin._last_admin_guard` (désactivation **et** suppression) |

Le front-end **masque** simplement le bouton « Évaluer » : ce n'est qu'un confort
d'affichage. La vraie vérification est dans le serveur, donc modifier l'URL ou
forger une requête HTTP ne donne rien.

### Grille d'évaluation (100 points)

| Critère | Maximum |
| --- | ---: |
| Pertinence du problème identifié | 20 |
| Innovation et originalité | 20 |
| Impact potentiel | 20 |
| Qualité de la solution robotique / technologique | 20 |
| Faisabilité et réalisme | 10 |
| Qualité de la présentation | 10 |
| **Total** | **100** |

Modifiable en un seul endroit : `CRITERIA` dans `models.py`.

---

## 3. Structure du projet

```
wro-voting/
├── app.py               # fabrique d'application, sécurité, commandes CLI
├── config.py            # configuration via variables d'environnement
├── extensions.py        # instance SQLAlchemy
├── models.py            # Group, User, Project, Evaluation, VoteState
├── helpers.py           # CSRF + validation serveur
├── auth.py              # connexion, inscription (/register), gardes
├── routes.py            # espace membre : dashboard, projet, évaluation
├── admin.py             # espace admin : projets, groupes, utilisateurs
├── voting.py            # ouverture/fermeture du vote + résultats
├── wsgi.py              # entrée Gunicorn
├── Procfile / render.yaml / .env.example
├── templates/           # base, macros, /login, /register, pages membre et admin
├── static/css/style.css # une seule feuille de style, sans framework
├── static/js/app.js     # total en direct, menu mobile, confirmations
├── tests/               # 143 tests pytest
└── instance/database.db # créé automatiquement (SQLite, développement)
```

---

## 4. Parcours d'utilisation

**Administrateur**

1. *Groupes* : créer Groupe A, B, C, D.
2. *Utilisateurs* : créer un compte `ADMIN` (lui-même), puis éventuellement
   certains comptes `USER` à la main. Les autres membres s'inscrivent seuls.
3. *Projets* : créer un projet par groupe (nom, description, source facultative).
4. *Vote* : ouvrir le vote.
5. Les membres évaluent. La page *Vote* suit l'avancement de chacun.
6. *Vote* : fermer le vote.
7. *Résultats* : moyennes par critère, moyenne totale, détail par évaluateur.

**Membre**

1. Créer un compte sur `/register` (lien « Créer un compte » sur la page de
   connexion), en choisissant son groupe.
2. Se connecter immédiatement : le compte est actif dès l'inscription.
3. Voir les projets et leur description.
4. Évaluer tous les projets sauf ceux de son groupe.
5. Modifier ou supprimer son évaluation tant que le vote est ouvert.
6. Voir l'état de sa propre progression.

> Si l'administrateur n'a créé **aucun groupe**, l'inscription est désactivée et
> affiche « Aucun groupe n'est actuellement disponible pour l'inscription ».

**Inscription : ce qui est impossible à tricher**

Le formulaire ne contient aucun champ `role`. Le serveur écrit lui-même :

```python
role = ROLE_USER        # jamais lu dans request.form
is_active = True        # jamais lu dans request.form
```

Envoyer `role=ADMIN` dans une requête forgée crée donc un simple compte de
membre. C'est vérifié par les tests `test_forged_role_is_ignored` et
`test_forged_is_active_is_ignored` (`tests/test_register.py`).

---

## 5. Sécurité

- Mots de passe **hashés** (Werkzeug / scrypt), jamais stockés en clair.
- Session Flask : seul l'`id` de l'utilisateur est stocké ; la session est
  renouvelée (`session.clear()`) à la connexion.
- **CSRF** sur toutes les requêtes `POST` / `PUT` / `PATCH` / `DELETE`
  (`helpers.csrf_protect`), jeton comparé en temps constant.
- `abort(403)` côté serveur pour : `/admin/*`, auto-vote, vote fermé, suppression
  d'une évaluation qui n'est pas la sienne.
- `user_id` n'est **jamais** lu depuis le formulaire : il vient de la session.
- En-têtes `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`.
- Cookies de session `HttpOnly` + `SameSite=Lax`, et `Secure` en production.
- Requêtes limitées à 1 Mo (`MAX_CONTENT_LENGTH`) : les formulaires sont petits.
- Protection contre la redirection ouverte après connexion
  (`helpers.is_safe_url` : URL locale obligatoire).
- Le hachage du mot de passe est toujours effectué, même pour un identifiant
  inconnu : le temps de réponse ne révèle pas les comptes existants.
- Un administrateur ne peut ni se désactiver, ni se supprimer, ni retirer ses
  propres droits ; il doit toujours rester un administrateur actif.
- L'inscription libre crée **toujours** un compte `USER` actif : le rôle et le
  statut sont écrits par le serveur, jamais lus dans le formulaire. Le groupe,
  lui, est choisi par le membre et vérifié en base. Aucun administrateur ne peut
  donc être créé depuis le site.
- Aucun `APP_ENV` inconnu : impossible de démarrer en `DEBUG` par inadvertance.
- Le mot de passe administrateur est choisi à l'installation, pas dans le code.

---

## 6. Tests

```bash
pytest
```

143 tests, environ 45 secondes. Ils utilisent une base SQLite **en mémoire**
(`APP_ENV=testing`) : aucun fichier n'est touché et les tests sont indépendants.

Couverture des points critiques :

| Test | Fichier |
| --- | --- |
| un `USER` ne peut pas accéder à `/admin` | `tests/test_auth.py` |
| URL forgée par un `USER` → 403 | `tests/test_auth.py` |
| `role=ADMIN` forgé à l'inscription → compte `USER` | `tests/test_register.py` |
| `is_active=false` / `id` forgés à l'inscription → ignorés | `tests/test_register.py` |
| groupe inexistant ou absent à l'inscription → refus | `tests/test_register.py` |
| inscription impossible si aucun groupe n'existe | `tests/test_register.py` |
| confirmation du mot de passe vérifiée | `tests/test_register.py` |
| nom d'utilisateur unique, insensible à la casse | `tests/test_register.py` |
| inscription → connexion immédiate | `tests/test_register.py` |
| un membre ne peut ni changer son rôle, ni son groupe, ni son statut | `tests/test_register.py` |
| `group_id` forgé dans un formulaire d'évaluation → ignoré | `tests/test_register.py` |
| changer le groupe d'un membre déplace ses droits d'évaluation | `tests/test_register.py` |
| suppression admin : cascade sur les évaluations, refus de l'auto-suppression, dernier admin protégé | `tests/test_register.py` |
| pas de vote pour son propre groupe (GET et POST forgé) | `tests/test_voting.py` |
| membre sans groupe : ni route ni bouton « Évaluer » | `tests/test_voting.py` |
| une seule évaluation par projet | `tests/test_voting.py` |
| notes hors limites / négatives / non entières | `tests/test_voting.py` |
| total recalculé par le serveur | `tests/test_voting.py` |
| vote fermé : ni création, ni modification, ni suppression | `tests/test_voting.py` |
| résultats inaccessibles avant fermeture et aux membres | `tests/test_results.py` |
| moyennes correctes avec un nombre d'évaluateurs différent | `tests/test_results.py` |
| avancement 100 % quand tous les projets autorisés sont notés | `tests/test_results.py` |
| ouvrir/fermer deux fois ne réécrit pas l'horodatage | `tests/test_results.py` |
| source facultative, ouverte en nouvel onglet, sans bonus | `tests/test_voting.py` |
| mot de passe jamais stocké en clair | `tests/test_auth.py` |
| CSRF obligatoire | `tests/test_auth.py` |
| garde-fou « dernier administrateur actif » | `tests/test_admin.py` |
| pages publiques (`/login`, `/register`) et admin affichées avec une base vide | `tests/test_smoke.py` |

> Les tests remplacent volontairement l'algorithme de hachage par PBKDF2 rapide
> (`tests/conftest.py`). La production utilise toujours scrypt.

Analyse statique du code (imports morts, variables inutilisées) :

```bash
python -m pyflakes *.py tests\*.py
```

---

## 7. Déploiement (Render + Supabase)

### Variables d'environnement

| Variable | Obligatoire | Exemple |
| --- | --- | --- |
| `SECRET_KEY` | oui (prod) | `python -c "import secrets; print(secrets.token_hex(32))"` |
| `DATABASE_URL` | oui (prod) | `postgresql://USER:PASSWORD@HOST:5432/postgres?sslmode=require` |
| `APP_ENV` | oui (prod) | `production` |
| `PORT` | non | fourni par Render |

`config.py` convertit automatiquement `postgres://` et `postgresql://` vers
`postgresql+psycopg://`. Les identifiants ne sont **jamais** dans le code.

### Render

`render.yaml` est fourni (build `pip install -r requirements.txt`, démarrage
`gunicorn "wsgi:app"`). Renseigner `SECRET_KEY` et `DATABASE_URL` dans le
dashboard Render.

### Supabase

1. *Project Settings → Database → Connection string*.
2. Coller l'URL dans `DATABASE_URL` sur Render.
3. Initialiser les tables une fois :

```bash
flask --app app init-db
flask --app app create-admin
```

(ou depuis un shell sur le service : `render shell wro-voting`)

> `psycopg[binary]` est dans `requirements.txt` : nécessaire pour PostgreSQL.
> En développement SQLite, ce n'est pas utilisé.
