# WRO Voting — sélection interne du projet

Petite application web qui permet aux membres d'un club de **noter les projets**
déposés par les groupes et de choisir le projet qui représentera le club à la
**WRO Future Innovators**.

**Stack** : Flask · Jinja2 · HTML5 · CSS3 · JavaScript vanilla · SQLAlchemy ·
SQLite (local) / PostgreSQL Supabase (production) · Gunicorn.

Aucun framework frontend, aucun bundler, aucune étape de build.

---

## 1. Fonctionnalités

**Pour les membres**

- Créer un compte (nom d'utilisateur, prénom, nom, mot de passe, groupe).
- Consulter les projets des autres groupes et les noter sur 6 critères.
- Une seule évaluation par projet : la ré-noter remplace la précédente.
- Voir l'état du vote et le nombre de projets.

**Pour les administrateurs**

- Gérer les groupes, les projets (nom, description, lien source) et les comptes.
- Ouvrir et fermer le vote.
- Consulter les résultats détaillés (moyennes par critère, total, nombre
  d'évaluateurs, participation).

**Règles appliquées côté serveur** (jamais seulement dans le navigateur)

| Règle | Effet |
| --- | --- |
| Rôle `USER` et compte actif imposés à l'inscription | Personne ne peut s'auto-attribuer le rôle admin |
| Notes limitées à 20/20/20/20/10/10 | Une note hors bornes est refusée |
| Total recalculé par le serveur | Le total envoyé par le navigateur est ignoré |
| Interdiction d'évaluer un projet de son groupe | Contrôle fait à chaque requête |
| Une évaluation par couple (utilisateur, projet) | La ré-soumission met à jour |
| Résultats visibles seulement après fermeture du vote | Impossible de consulter les résultats avant la fin |
| Désactivation d'un compte = sessions invalidées | L'utilisateur doit se reconnecter |

---

## 2. Démarrage local

```bash
python -m venv venv
venv\Scripts\activate            # Windows
# source venv/bin/activate       # Linux / macOS

pip install -r requirements.txt

flask --app app init-db          # crée les tables (sans rien supprimer)
flask --app app create-admin     # demande l'identifiant et le mot de passe
flask --app app create-group "Groupe A"
flask --app app create-group "Groupe B"

python app.py                    # http://127.0.0.1:5000
```

> `init-db` ne supprime rien. Il n'existe pas d'outil de migration : le schéma
> est créé tel quel par SQLAlchemy (`create_all`). Pour repartir de zéro en
> local, supprimer `instance/database.db` puis relancer `init-db`.

### Variables d'environnement

Un fichier `.env` à la racine est lu automatiquement au démarrage. Copiez
`.env.example` en `.env` et adaptez :

```dotenv
APP_ENV=development
SECRET_KEY=une-longue-chaine-aleatoire-unique
# DATABASE_URL=postgresql://utilisateur:motdepasse@hote:5432/base
```

| Variable | Obligatoire | Rôle |
| --- | --- | --- |
| `APP_ENV` | non (`development`) | `development`, `testing` ou `production`. Toute autre valeur est refusée. |
| `SECRET_KEY` | en production | Signature des sessions. En développement, une clé temporaire est générée avec un avertissement. |
| `DATABASE_URL` | en production | Connexion PostgreSQL. Absente en local, l'application utilise SQLite. |

**Attention** : dès que `DATABASE_URL` est défini, `python app.py` s'y connecte.
Pour travailler sur les données locales, laissez `DATABASE_URL` vide ou
exportez `APP_ENV=testing` (base en mémoire, jamais Supabase).

Si votre mot de passe PostgreSQL contient `@`, `:` ou `/`, encodez-le
(`%40`, `%3A`, `%2F`) ou utilisez des crochets — l'application retire les
crochets automatiquement.

### Commandes utiles

```bash
flask --app app check-db        # vérifie la connexion et affiche le type de base
flask --app app create-admin     # crée un administrateur
flask --app app init-db          # crée les tables manquantes
```

---

## 3. Tests

```bash
.\venv\Scripts\python.exe -m pytest -q            # 168 tests
.\venv\Scripts\python.exe -m pyflakes *.py tests\*.py
.\venv\Scripts\python.exe tests\audit_rendu.py   # rendu de toutes les pages
```

La suite couvre le parcours complet (inscription → connexion → évaluation →
ouverture/fermeture → résultats), les règles serveur, la sécurité (CSRF,
sessions, pages d'erreur, absence de fuite de secrets), la robustesse de la
configuration PostgreSQL et le rendu HTML. Les tests tournent **toujours** sur
une base SQLite en mémoire : ils ne touchent jamais Supabase.

---

## 4. Déploiement sur Render

1. **Rendre** : Nouveau → Web Service → connecter le dépôt Git.
2. **Environment** : `APP_ENV=production`
3. **Variables d'environnement** (obligatoires) :
   - `SECRET_KEY` : chaîne aléatoire longue, par ex. `python -c "import secrets; print(secrets.token_hex(32))"`
   - `DATABASE_URL` : l'URL PostgreSQL de Supabase, par ex.
     `postgresql://USER:PASSWORD@HOST:5432/postgres`
4. **Build Command** : `pip install -r requirements.txt`
5. **Start Command** : `gunicorn "wsgi:app"`
6. **Une seule fois**, créer les tables et le premier administrateur. Sur le
   plan gratuit, Render n'offre **pas d'accès shell** : lancez ces commandes
   depuis votre machine, en pointant sur la même base (`.env` contenant
   `DATABASE_URL`) :
   ```bash
   flask --app app check-db
   flask --app app init-db
   flask --app app create-admin
   ```
   Sur un plan payant, les mêmes commandes fonctionnent depuis le shell Render.
   Le mot de passe de l'administrateur s'affiche une seule fois : notez-le,
   puis changez-le depuis **Administration → Utilisateurs → Modifier**.

### Notes Render

- `render.yaml` utilise le plan **gratuit** : l'application s'arrête après
  15 minutes d'inactivité et redémarre à la première visite (~1 minute).
  C'est normal pour un usage club.
- Le système de fichiers est **éphémère** sur le plan gratuit : rien ne doit
  être stocké dans des fichiers locaux. C'est le cas ici, toutes les données
  sont dans Supabase.
- Supabase n'est pas joignable en IPv6 depuis Render : utilisez l'URL du
  **Session pooler** (port `5432`), pas celle du direct connection.
- Vérifiez que le mot de passe est percent-encodé dans l'URL ; l'application
  retire aussi d'elle-même les crochets autour du mot de passe.
- `flask --app app check-db` n'affiche jamais le mot de passe.

### Sécurité en production

- Sessions `HttpOnly` + `Secure` + `SameSite=Lax`.
- Protection CSRF sur toutes les requêtes modifiantes (jeton en session,
  comparaison en temps constant).
- Mots de passe hachés avec **scrypt** (`werkzeug.security`).
- `DEBUG = False` : pas de traceback ni de Werkzeug debugger exposé.
- Pages d'erreur propres (400/403/404/500) sans détail technique.
- Le dernier administrateur actif ne peut pas être supprimé ni désactivé.

---

## 5. Structure

```
wro-voting/
├── app.py              # fabrique Flask, sécurité, erreurs, CLI
├── config.py           # configuration par APP_ENV, URL PostgreSQL
├── extensions.py       # instance SQLAlchemy
├── models.py           # User, Group, Project, Evaluation, VoteState
├── helpers.py          # CSRF, validation, helpers de vue
├── auth.py             # connexion, inscription, session
├── routes.py           # dashboard, projets, évaluation
├── admin.py            # groupes, projets, utilisateurs
├── voting.py           # ouverture/fermeture, résultats
├── templates/          # Jinja2 (base, macros, pages, admin/)
├── static/             # CSS et JS
├── tests/              # pytest (base en mémoire)
├── instance/           # database.db local (ignoré par git)
├── wsgi.py             # point d'entrée Gunicorn
├── Procfile            # web: gunicorn "wsgi:app"
├── render.yaml         # configuration Render
└── requirements.txt
```

## 6. Compte administrateur initial

Le compte créé à l'installation affiche son mot de passe **une seule fois**.
Si ce mot de passe a été partagé dans un canal non sécurisé (capture d'écran,
message public), changez-le immédiatement depuis
**Administration → Utilisateurs → Modifier**.
