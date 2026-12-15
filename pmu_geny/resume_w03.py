"""Résumé W03 du passage courant, sans reprendre les compteurs d'une exécution ancienne."""
import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


def instant(value):
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else None
    except (TypeError, ValueError):
        return None


def lire(path):
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def rapport(etat, diagnostic, debut, collecte, preflight, referentiel):
    started = instant(debut.strip())
    cycle = etat.get("collecte_cycle") or {}
    cycle_started = instant(cycle.get("debut_utc"))
    fresh = bool(started and cycle_started and cycle_started >= started)
    stock = etat.get("bilan") or {}
    motifs = re.findall(r"^RATTRAPAGE_FOND_DIFFERE ([A-Z0-9_]+)\s*$", diagnostic, re.M)
    motif = motifs[-1] if motifs else (etat.get("motif_fin_passage") if fresh else None)
    if collecte == "failure":
        status = "Échec de la collecte. Voir le diagnostic."
    elif preflight == "false" or "RATTRAPAGE_DIFFERE_HORS_CRENEAU_OU_ECHEANCE_PMU" in diagnostic:
        status = "Pas de collecte : hors créneau ou échéance PMU prioritaire."
    elif motif == "COOLDOWN_GENY_GLOBAL" or motif == "COOLDOWN":
        status = "Collecte suspendue : pause globale Geny."
        pauses = [
            instant((etat.get("dernier_controle_nocturne") or {}).get("prochain_acces_geny_utc")),
            instant((etat.get("cooldown_geny") or {}).get("echeance_utc")),
            instant(etat.get("prochain_acces_geny_utc")),
        ]
        resume = max((x for x in pauses if x and started and x > started), default=None)
        if resume:
            status += " Reprise au plus tôt le " + resume.astimezone(ZoneInfo("Europe/Paris")).strftime(
                "%d/%m à %H:%M (Paris)") + "."
    elif motif == "ATTENTE_REESSAIS_INDIVIDUELS":
        status = "Aucun dossier éligible : attente d'un réessai individuel."
        reprise = instant(etat.get("prochain_reessai_individuel_utc"))
        if reprise:
            status += " Premier réessai possible le " + reprise.astimezone(ZoneInfo("Europe/Paris")).strftime(
                "%d/%m à %H:%M (Paris)") + "."
    elif motif == "LIMITE_REESSAIS_NOCTURNES":
        status = "Aucun dossier éligible : limite nocturne de réessais atteinte."
    elif motif == "IDENTITE_GENY_SANS_LIEN_AUTORISE":
        status = "Aucun dossier éligible : identité Geny en attente d'un lien autorisé."
    elif motif:
        status = f"Fin du passage : `{motif}`."
    else:
        status = "Aucun bilan de collecte historique pour ce passage."

    def metric(source, field):
        x = source.get(field)
        return x if type(x) is int else "—"

    def passage(source, field):
        if fresh:
            return metric(source, field)
        if collecte == "success" and (motifs or "RATTRAPAGE_DIFFERE_HORS_CRENEAU_OU_ECHEANCE_PMU" in diagnostic):
            return 0
        if collecte == "skipped" and preflight == "false":
            return 0
        return "—"

    rows = [
        ("Tentatives de collecte historique", passage(stock, "tentatives_collecte")),
        ("Requêtes HTTP Geny", passage(cycle, "requetes_http_geny")),
        ("Carrières complètes validées", passage(cycle, "carrieres_completes_distinctes")),
        ("Captures incomplètes écartées", passage(stock, "captures_incompletes_rejetees")),
        ("Chevaux dont les données ont été vérifiées dans Sheets", passage(cycle, "chevaux_confirmes_sheets")),
        ("Nouvelles lignes vérifiées dans Sheets", passage(cycle, "performances_ajoutees_et_confirmees_sheets")),
        ("Dossiers distincts restant à traiter (dernier état connu)", metric(stock, "travaux_distincts_restants")),
        ("Dossiers de ferrures dans ce reliquat", metric(stock, "historiques_ferrures_a_completer")),
        ("Noms restant sans identifiant Geny", metric(stock, "noms_distincts_sans_identifiant")),
    ]
    text = ["### W03 · Bilan du passage", "", status, "", "| KPI | Nombre |", "|:--|--:|"]
    text.extend(f"| {label} | {value} |" for label, value in rows)
    if fresh:
        refus = cycle.get("refus_geny", {})
        http = cycle.get("reponses_http_refusees_geny", {})
        for code in ("403", "429"):
            if refus.get(code, 0) > 0:
                transport = http.get(code, 0)
                detail = (f"{transport} réponse(s) HTTP {code}" if transport else
                          f"code {code} lu dans le contenu de la page, aucune réponse HTTP {code}")
                text.extend(("", f"Geny inaccessible sur la tentative · {detail}."))
    refus_avis = re.findall(r"^RATTRAPAGE_AVIS_REFUS_GENY (403|429)\s*$", diagnostic, re.M)
    if refus_avis:
        text.extend(("", f"Avis Geny : refus `{refus_avis[-1]}` ; pause commune déclenchée."))
    if referentiel == "failure":
        text.extend(("", "Échec de l’actualisation du référentiel. Voir le diagnostic."))
    text.extend(("", "Détail par cheval et traces : artefact `rattrapage-historiques`."))
    return "\n".join(text) + "\n"


def masquer_diagnostic(lines, env):
    """Les artefacts ne bénéficient pas du masquage des secrets de la console Actions."""
    brut = env.get("GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON", "")
    values = {env.get("GH_TOKEN", ""), brut}
    try:
        compte = json.loads(brut) if brut else {}
    except (ValueError, TypeError):
        compte = {}
    if isinstance(compte, dict):
        for field in ("private_key", "private_key_id", "client_email", "client_id"):
            value = compte.get(field)
            if isinstance(value, str) and value:
                values.update((value, json.dumps(value)[1:-1]))
                if field == "private_key":
                    values.update(value.splitlines())
    secrets = sorted((v for v in values if v), key=len, reverse=True)
    for line in lines:
        for secret in secrets:
            line = line.replace(secret, "***")
        yield line


def main():
    if sys.argv[1:] == ['--masquer-diagnostic']:
        sys.stdout.writelines(masquer_diagnostic(sys.stdin, os.environ))
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("--etat", required=True, type=Path)
    parser.add_argument("--diagnostic", required=True, type=Path)
    parser.add_argument("--demarrage", required=True, type=Path)
    parser.add_argument("--collecte", default="")
    parser.add_argument("--preflight", default="")
    parser.add_argument("--referentiel", default="")
    args = parser.parse_args()
    raw = lire(args.etat)
    try:
        data = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        data = {}
    print(rapport(data, lire(args.diagnostic), lire(args.demarrage), args.collecte,
                  args.preflight, args.referentiel), end="")


if __name__ == "__main__":
    main()
