"""Contrat commun au registre et à Streamlit."""
AXES = (
    "Collecte et couverture historique",
    "Complétude et fiabilité métier",
    "Expérimentations",
    "Maturité et calibration ML",
    "Performance Direct / ML",
)
SOURCE_HEADERS = [
    "Dimension", "Indicateur", "Valeur (automatique)", "Définition / réserve",
    "Total de référence (automatique)",
]
DELTAS = ["Évolution J-1", "Évolution J-3", "Évolution J-7"]
PROGRESS = "Avancement"
HEADERS = [
    *SOURCE_HEADERS, "Unité", "Cible", "Écart à la cible", "Complétude", *DELTAS,
    "Tendance", PROGRESS, "Blocage", "Prochaine étape", "Barre de progression",
]
