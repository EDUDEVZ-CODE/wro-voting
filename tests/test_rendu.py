"""Non-régression : le rendu de toutes les pages reste propre.

``audit_rendu`` rend chaque page accessible (anonyme, membre, administrateur)
avec des données réalistes et vérifie qu'aucune anomalie visible n'apparaît :
variables de template non résolues, balises non fermées, ``None`` affiché,
liens externes sans attributs de sécurité, résultats sans moyenne.
"""

from __future__ import annotations

from tests import audit_rendu


def test_audit_de_rendu_detecte_aucune_anomalie(capsys):
    code = audit_rendu.main()
    output = capsys.readouterr().out

    assert code == 0, f"Anomalies de rendu detectees :\n{output}"
    assert "Aucune anomalie" in output
