"""anticipation_mcr.py : anticipation par le vent, modèle tenu par MOINDRES CARRÉS RÉCURSIFS.

Étape 2b (2026-11-28), candidat 1. Même idée, mêmes garde-fous et même filtre que
`anticipation_vent.AnticipationVent` (CON-009) ; seul change le calcul du modèle
    barre_habituelle = a + b × vitesse²     (par tranche d'angle du vent de base)

  - avant (« lots ») : moindres carrés refaits sur tous les points des 10 dernières
    minutes, qui sont ensuite oubliés d'un coup ;
  - ici (« mcr ») : le modèle est corrigé à CHAQUE point, et le passé s'efface
    doucement (facteur d'oubli λ, mémoire effective = `fenetre_s`). Pas de liste de
    points à garder : deux nombres et une matrice 2 × 2 par tranche.

L'option `modele_angle` n'est pas portée (désactivée par choix de Mathieu le
2026-11-28) : une configuration qui la demande est refusée.

MODE FANTÔME comme l'original : ce module calcule, l'appelant décide. SIMULÉ.
Stdlib seulement.
"""
from __future__ import annotations

import math

from anticipation_vent import AnticipationVent, ConfigAnticipation

P_INITIAL = 1e4          # incertitude de départ (grande : les premiers points pèsent beaucoup)


class _TrancheMCR:
    """Moindres carrés récursifs à oubli pour barre = a + b·x, x = vitesse²."""

    def __init__(self):
        self.theta = [0.0, 0.0]                      # a, b
        self.P = [[P_INITIAL, 0.0], [0.0, P_INITIAL]]
        self.n = 0                                   # points reçus
        self.s0 = self.sx = self.sxx = 0.0           # sommes pondérées (identifiabilité)
        self.sa = 0.0                                # somme pondérée des angles (angle de référence)
        self.t_dernier = None

    def ajouter(self, x: float, barre: float, angle: float, lam: float, t: float):
        self.n += 1
        self.t_dernier = t
        self.s0 = lam * self.s0 + 1.0
        self.sx = lam * self.sx + x
        self.sxx = lam * self.sxx + x * x
        self.sa = lam * self.sa + angle
        phi = (1.0, x)
        P = self.P
        Pphi = (P[0][0] * phi[0] + P[0][1] * phi[1], P[1][0] * phi[0] + P[1][1] * phi[1])
        denom = lam + phi[0] * Pphi[0] + phi[1] * Pphi[1]
        k = (Pphi[0] / denom, Pphi[1] / denom)
        erreur = barre - (self.theta[0] * phi[0] + self.theta[1] * phi[1])
        self.theta = [self.theta[0] + k[0] * erreur, self.theta[1] + k[1] * erreur]
        # P = (P − k·φᵀP) / λ, symétrisée pour rester stable
        nP = [[(P[i][j] - k[i] * Pphi[j]) / lam for j in range(2)] for i in range(2)]
        m = 0.5 * (nP[0][1] + nP[1][0])
        self.P = [[nP[0][0], m], [m, nP[1][1]]]

    def ecart_type_x(self) -> float:
        if self.s0 <= 0:
            return 0.0
        moy = self.sx / self.s0
        return math.sqrt(max(self.sxx / self.s0 - moy * moy, 0.0))


class AnticipationMCR(AnticipationVent):
    """Remplace le modèle par lots d'`AnticipationVent` par des MCR à oubli."""

    def __init__(self, cfg: ConfigAnticipation, chemin_journal: str | None = None):
        if cfg.modele_angle:
            raise ValueError("anticipation « mcr » : l'option modele_angle n'est pas portée")
        super().__init__(cfg, chemin_journal)
        # mémoire effective = fenetre_s : λ = exp(−période / fenêtre)
        self.lam = math.exp(-cfg.periode_echantillon_s / cfg.fenetre_s)
        self.mcr = {}                                # tranche -> _TrancheMCR
        self._t = None

    def _apprendre(self, t, tranche, x, barre, angle):
        self.mcr.setdefault(tranche, _TrancheMCR()).ajouter(x, barre, angle, self.lam, t)

    def _oublier(self, t):
        self._t = t                                  # l'oubli est continu (λ) ; on retient l'heure

    def _calculer_modele(self, tranche: int):
        m = self.mcr.get(tranche)
        # s0 = nombre EFFECTIF de points (pondérés par l'oubli), l'équivalent du
        # nombre de points dans la fenêtre de 10 min de l'original
        if m is None or m.s0 < self.cfg.points_min:
            return None
        if self._t is not None and self._t - m.t_dernier > self.cfg.fenetre_s:
            return None                              # tranche quittée depuis plus que la mémoire
        if m.ecart_type_x() < self.cfg.ecart_type_min_x:
            return None
        a, b = m.theta
        return a, b, int(round(m.s0)), 0.0, m.sa / m.s0
