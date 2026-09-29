"""Modèles SQLAlchemy : Group, User, Project, Evaluation et VoteState."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, UniqueConstraint, func, select
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db

# ---------------------------------------------------------------------------
# Rôles
# ---------------------------------------------------------------------------
ROLE_ADMIN = "ADMIN"
ROLE_USER = "USER"
ROLES = (ROLE_ADMIN, ROLE_USER)


def utcnow() -> datetime:
    """Date/heure UTC courante (naive, pour rester portable SQLite/PostgreSQL)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Grille d'évaluation (100 points au total)
# ---------------------------------------------------------------------------
# (nom du champ, libellé affiché, points maximum, explication issue du règlement)
CRITERIA: tuple[tuple[str, str, int, str], ...] = (
    (
        "pertinence",
        "Pertinence du problème identifié",
        20,
        "Le problème est-il réel, important et clairement défini ?",
    ),
    (
        "innovation",
        "Innovation et originalité",
        20,
        "La solution apporte-t-elle une idée nouvelle ou une approche personnelle ?",
    ),
    (
        "impact",
        "Impact potentiel",
        20,
        "Quels bénéfices concrets la solution apporterait-elle au quotidien ?",
    ),
    (
        "technologie",
        "Qualité de la solution robotique / technologique",
        20,
        "Le choix techniques est-il pertinent, maîtrisé et bien réalisé ?",
    ),
    (
        "faisabilite",
        "Faisabilité et réalisme",
        10,
        "Le projet est-il réalisable dans le temps et avec les moyens du club ?",
    ),
    (
        "presentation",
        "Qualité de la présentation",
        10,
        "La présentation est-elle claire, complète et facile à suivre ?",
    ),
)

CRITERIA_FIELDS: tuple[str, ...] = tuple(c[0] for c in CRITERIA)
CRITERIA_MAX: dict[str, int] = {c[0]: c[2] for c in CRITERIA}
CRITERIA_SHORT: dict[str, str] = {
    "pertinence": "Pertinence",
    "innovation": "Innovation",
    "impact": "Impact",
    "technologie": "Technologie",
    "faisabilite": "Faisabilité",
    "presentation": "Présentation",
}
TOTAL_POINTS = sum(c[2] for c in CRITERIA)  # 100


# ---------------------------------------------------------------------------
# Groupes
# ---------------------------------------------------------------------------
class Group(db.Model):
    """Un groupe du club. Un utilisateur et un projet appartiennent à un seul groupe."""

    __tablename__ = "groups"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True, index=True)

    users = db.relationship(
        "User", back_populates="group", lazy="select", foreign_keys="User.group_id"
    )
    projects = db.relationship(
        "Project", back_populates="group", lazy="select", foreign_keys="Project.group_id"
    )

    def __repr__(self) -> str:  # pragma: no cover - confort de débogage
        return f"<Group {self.id} {self.name}>"


# ---------------------------------------------------------------------------
# Utilisateurs
# ---------------------------------------------------------------------------
class User(db.Model):
    """Un membre du club ou un administrateur."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('ADMIN', 'USER')", name="ck_users_role"),
    )

    id = db.Column(db.Integer, primary_key=True)
    first_name = db.Column(db.String(80), nullable=False, default="")
    last_name = db.Column(db.String(80), nullable=False, default="")
    username = db.Column(db.String(80), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(10), nullable=False, default=ROLE_USER, index=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    group_id = db.Column(db.Integer, db.ForeignKey("groups.id"), nullable=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    last_login_at = db.Column(db.DateTime, nullable=True)

    group = db.relationship("Group", back_populates="users", foreign_keys=[group_id])
    evaluations = db.relationship(
        "Evaluation",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="select",
    )

    # -- Mot de passe (hashé, jamais stocké en clair) -----------------------
    def set_password(self, raw_password: str) -> None:
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password: str) -> bool:
        if not self.password_hash or raw_password is None:
            return False
        return check_password_hash(self.password_hash, raw_password)

    # -- Aides ---------------------------------------------------------------
    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def is_evaluator(self) -> bool:
        """Seuls les utilisateurs actifs non administrateurs évaluent."""
        return self.role == ROLE_USER and self.is_active

    @property
    def full_name(self) -> str:
        name = f"{self.first_name} {self.last_name}".strip()
        return name or self.username

    def can_evaluate_project(self, project: "Project") -> bool:
        """Règle métier : on n'évalue jamais le projet de son propre groupe.

        Cette méthode est LA source de vérité : toutes les routes passent par
        elle (voir ``routes.guard_can_evaluate``). Un simple ``return False``
        dans le HTML ne constitue pas une protection.
        """
        if project is None or self.group_id is None:
            return False
        return self.group_id != project.group_id

    def __repr__(self) -> str:  # pragma: no cover - confort de débogage
        return f"<User {self.id} {self.username} {self.role}>"


# ---------------------------------------------------------------------------
# Projets
# ---------------------------------------------------------------------------
class Project(db.Model):
    """Un projet soumis par un groupe."""

    __tablename__ = "projects"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=False)
    group_id = db.Column(
        db.Integer, db.ForeignKey("groups.id"), nullable=False, index=True
    )
    source_url = db.Column(db.String(2000), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    group = db.relationship("Group", back_populates="projects", foreign_keys=[group_id])
    evaluations = db.relationship(
        "Evaluation",
        back_populates="project",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def __repr__(self) -> str:  # pragma: no cover - confort de débogage
        return f"<Project {self.id} {self.name}>"


# ---------------------------------------------------------------------------
# Évaluations
# ---------------------------------------------------------------------------
class Evaluation(db.Model):
    """Une note individuelle d'un utilisateur sur un projet (100 points max)."""

    __tablename__ = "evaluations"
    __table_args__ = (
        UniqueConstraint("user_id", "project_id", name="uq_evaluation_user_project"),
        CheckConstraint("pertinence BETWEEN 0 AND 20", name="ck_eval_pertinence"),
        CheckConstraint("innovation BETWEEN 0 AND 20", name="ck_eval_innovation"),
        CheckConstraint("impact BETWEEN 0 AND 20", name="ck_eval_impact"),
        CheckConstraint("technologie BETWEEN 0 AND 20", name="ck_eval_technologie"),
        CheckConstraint("faisabilite BETWEEN 0 AND 10", name="ck_eval_faisabilite"),
        CheckConstraint("presentation BETWEEN 0 AND 10", name="ck_eval_presentation"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id"), nullable=False, index=True
    )
    project_id = db.Column(
        db.Integer, db.ForeignKey("projects.id"), nullable=False, index=True
    )
    pertinence = db.Column(db.Integer, nullable=False, default=0)
    innovation = db.Column(db.Integer, nullable=False, default=0)
    impact = db.Column(db.Integer, nullable=False, default=0)
    technologie = db.Column(db.Integer, nullable=False, default=0)
    faisabilite = db.Column(db.Integer, nullable=False, default=0)
    presentation = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    user = db.relationship("User", back_populates="evaluations")
    project = db.relationship("Project", back_populates="evaluations")

    @property
    def total(self) -> int:
        """Total recalculé par le serveur. Le total envoyé par le navigateur est ignoré."""
        return sum(int(getattr(self, field) or 0) for field in CRITERIA_FIELDS)

    def scores(self) -> dict[str, int]:
        return {field: int(getattr(self, field) or 0) for field in CRITERIA_FIELDS}

    def __repr__(self) -> str:  # pragma: no cover - confort de débogage
        return f"<Evaluation user={self.user_id} project={self.project_id}>"


# ---------------------------------------------------------------------------
# État du vote
# ---------------------------------------------------------------------------
class VoteState(db.Model):
    """Ligne unique (id = 1) décrivant l'état du vote : ouvert ou fermé."""

    __tablename__ = "vote_state"

    id = db.Column(db.Integer, primary_key=True, default=1)
    is_open = db.Column(db.Boolean, nullable=False, default=False)
    opened_at = db.Column(db.DateTime, nullable=True)
    closed_at = db.Column(db.DateTime, nullable=True)

    @classmethod
    def current(cls) -> "VoteState":
        """Renvoie la ligne d'état, en la créant au besoin (écriture)."""
        state = db.session.get(cls, 1)
        if state is None:
            state = cls(id=1, is_open=False)
            db.session.add(state)
            db.session.commit()
        return state

    @classmethod
    def peek(cls) -> "VoteState":
        """Lecture seule de l'état, SANS écriture en base.

        Utilisé lors du rendu des pages : un simple affichage ne doit jamais
        provoquer de requête d'écriture (ni échouer si la base est indisponible).
        Si la ligne n'existe pas encore, un état « fermé » est renvoyé.
        """
        state = db.session.get(cls, 1)
        return state if state is not None else cls(id=1, is_open=False)

    def open(self) -> None:
        self.is_open = True
        self.opened_at = utcnow()
        self.closed_at = None

    def close(self) -> None:
        self.is_open = False
        self.closed_at = utcnow()

    def __repr__(self) -> str:  # pragma: no cover - confort de débogage
        return f"<VoteState open={self.is_open}>"


# ---------------------------------------------------------------------------
# Agrégations réutilisées par les vues d'administration
# ---------------------------------------------------------------------------
def evaluation_counts_by_project() -> dict[int, int]:
    """{project_id: nombre d'évaluations reçues}."""
    return dict(
        db.session.execute(
            select(Evaluation.project_id, func.count(Evaluation.id)).group_by(
                Evaluation.project_id
            )
        ).all()
    )


def evaluation_counts_by_user() -> dict[int, int]:
    """{user_id: nombre d'évaluations données}."""
    return dict(
        db.session.execute(
            select(Evaluation.user_id, func.count(Evaluation.id)).group_by(
                Evaluation.user_id
            )
        ).all()
    )
