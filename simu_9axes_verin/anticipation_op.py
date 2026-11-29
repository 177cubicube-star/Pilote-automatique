"""anticipation_op.py : OBSERVATEUR DE PERTURBATION (étape 2b, candidat 2, 2026-11-28).

L'idée, en clair
----------------
Le bateau répond à la barre selon le modèle de Nomoto (celui du banc) :
    T · (variation du lacet) + lacet = K · (barre + perturbation)
On mesure le lacet (gyroscope) et la barre (potentiomètre). Si le bateau tourne
plus, ou moins, que la barre ne l'explique, c'est qu'une PERTURBATION pousse :
vent qui forcit, gîte, ardeur, vague. L'observateur la chiffre, en degrés de barre
équivalents, puis prépare le coup de barre contraire.

Il ne regarde PAS le vent : il réagit à toute poussée, même sans girouette. En
échange, il a besoin du modèle du bateau (K, T), inconnu pour le Capri 22 : les
valeurs du fichier sont celles du banc, et l'essai les fausse exprès de ±30 %.

Le calcul, sans dériver le gyroscope (trop bruité)
--------------------------------------------------
    perturbation ≈ Q · [ (T·s + 1)/K · lacet − barre ],   Q = filtre de τ secondes
et (T·s + 1)/(τ·s + 1) = T/τ + (1 − T/τ)/(τ·s + 1), donc :
    perturbation = [ (T/τ)·lacet + (1 − T/τ)·filtre_τ(lacet) ] / K − filtre_τ(barre)

Comme l'anticipation par le vent, la correction ne porte que sur le CHANGEMENT :
    correction = −(perturbation − perturbation de base),  bornée,
la base étant une moyenne lente (`base_lente_s`). Le terme intégral du régulateur
garde la partie lente (barre ardente).

Garde-fous : démarrage (filtres pas encore établis), lacet hors plage, veille →
correction à 0 avec le motif. MODE FANTÔME : ce module calcule, l'appelant décide ;
au banc seulement, la variante « active » applique la correction. SIMULÉ.

Interface : la même que `AnticipationVent.mettre_a_jour` (la mesure de vent est
reçue et ignorée), pour que le banc les échange sans autre changement.
Stdlib seulement.
"""
from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, fields

from anticipation_vent import EtatAnticipation

COLONNES_JOURNAL_OP = ("t", "lacet_dps", "angle_barre_mesure_deg", "perturbation_deg",
                       "perturbation_base_deg", "barre_prevue_deg", "correction_deg", "etat", "motif")


@dataclass(frozen=True)
class ConfigObservateur:
    """Toutes les constantes viennent du fichier JSON (pas de valeur par défaut ici)."""
    K_par_s: float
    T_s: float
    tau_s: float
    base_lente_s: float
    borne_deg: float
    demarrage_s: float
    lacet_max_plausible_dps: float

    def __post_init__(self):
        for f in fields(self):
            v = getattr(self, f.name)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0:
                raise ValueError(f"{f.name} doit être un nombre >= 0 (reçu {v!r})")
        if self.K_par_s <= 0 or self.T_s <= 0 or self.tau_s <= 0 or self.base_lente_s <= 0:
            raise ValueError("K_par_s, T_s, tau_s et base_lente_s doivent être > 0")


def charger_config_op(chemin: str, **remplacements) -> ConfigObservateur:
    with open(chemin, encoding="utf-8") as f:
        brut = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
    brut.update(remplacements)
    noms = {f.name for f in fields(ConfigObservateur)}
    inconnus, manquants = set(brut) - noms, noms - set(brut)
    if inconnus or manquants:
        raise ValueError(f"configuration : inconnus {sorted(inconnus)}, manquants {sorted(manquants)}")
    return ConfigObservateur(**brut)


class ObservateurPerturbation:
    def __init__(self, cfg: ConfigObservateur, chemin_journal: str | None = None):
        self.cfg = cfg
        self.lacet_f = None          # filtre_τ(lacet)
        self.barre_f = None          # filtre_τ(barre)
        self.perturbation = None
        self.base = None
        self.t0 = None
        self._fichier = self._journal = None
        if chemin_journal:
            self._fichier = open(chemin_journal, "w", newline="", encoding="utf-8")
            self._journal = csv.writer(self._fichier)
            self._journal.writerow(COLONNES_JOURNAL_OP)

    def mettre_a_jour(self, t: float, dt: float, mesure, angle_barre_deg: float,
                      taux_lacet_dps: float, ecart_cap_deg: float, cap_deg: float,
                      engage: bool = True, vent_tete_mat=None) -> EtatAnticipation:
        """`mesure`, `ecart_cap_deg`, `cap_deg` et `vent_tete_mat` : reçus, non utilisés."""
        c = self.cfg
        motif = ""
        if not (math.isfinite(taux_lacet_dps) and abs(taux_lacet_dps) <= c.lacet_max_plausible_dps
                and math.isfinite(angle_barre_deg)):
            motif = "hors_plage"
        else:
            if self.t0 is None:
                self.t0 = t
                self.lacet_f, self.barre_f = taux_lacet_dps, angle_barre_deg
            k = min(dt / c.tau_s, 1.0)
            self.lacet_f += (taux_lacet_dps - self.lacet_f) * k
            self.barre_f += (angle_barre_deg - self.barre_f) * k
            r = c.T_s / c.tau_s
            self.perturbation = (r * taux_lacet_dps + (1.0 - r) * self.lacet_f) / c.K_par_s - self.barre_f
            kb = min(dt / c.base_lente_s, 1.0)
            self.base = (self.perturbation if self.base is None
                         else self.base + (self.perturbation - self.base) * kb)
            if t - self.t0 < c.demarrage_s:
                motif = "demarrage"
            elif not engage:
                motif = "veille"
        correction = 0.0
        if not motif:
            correction = max(-c.borne_deg, min(c.borne_deg, -(self.perturbation - self.base)))
        # barre qu'il faudrait tenir pour annuler la perturbation estimée (pour l'indicateur « prévision »)
        prevue = float("nan") if self.perturbation is None or motif == "demarrage" else -self.perturbation
        etat = EtatAnticipation(correction, prevue, "calculee" if not motif else "coupee",
                                motif, None, 0, float("nan"))
        if self._journal:
            fmt = lambda v: "" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.3f}"
            self._journal.writerow([f"{t:.2f}", fmt(taux_lacet_dps), fmt(angle_barre_deg),
                                    fmt(self.perturbation), fmt(self.base), fmt(prevue),
                                    f"{correction:.3f}", etat.etat, motif])
        return etat

    def fermer(self):
        if self._fichier:
            self._fichier.close()
            self._fichier = None
