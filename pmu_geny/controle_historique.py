"""Classer un historique Geny selon son exhaustivite et la qualite des lignes.

Pas d'acces reseau : fonction pure utilisable avec les resultats V4/V6.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from typing import Any
from zoneinfo import ZoneInfo

PARTIELS = frozenset({"PARTIEL_A_CONTROLER", "PARTIEL_HISTORIQUE", "DONNEES_INCOMPLETES", "DONNEES_INCOHERENTES"})


DISQUALIFICATIONS_GENY = {
    'DISQUALIFIE': 'Disq',
    'DISQUALIFIE_ALLURES_IRREGULIERES': 'Dai',
    'DISQUALIFIE_POTEAU_GALOP': 'Dpg',
}


def date_capture(value):
    try:
        date = datetime.fromisoformat(value)
        return date if date.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def arrivee_isolee_passee(ecart, stamp, rows):
    """L'arrivée reste non vérifiée ; seule l'identité de la course fait preuve."""
    ident = str(ecart.get('course_geny') or '')
    date = ecart.get('date')
    if (not ident.isdecimal() or int(ident) <= 0 or not isinstance(date, str) or len(date) <= 10
            or any(str(row.get('course_geny')) == ident for row in rows)):
        return False
    try:
        depart = datetime.fromisoformat(date)
    except ValueError:
        return False
    if depart.utcoffset() is None:
        depart = depart.replace(tzinfo=ZoneInfo('Europe/Paris'))
    return depart < stamp


def preuve_ecart_unitaire(doc, *, diagnostic=None, autoriser_deux=False, residuel=False):
    """Empreinte des sorties lues et des écarts, sans créer de performance."""
    def refuser(*motifs):
        if diagnostic is not None:
            diagnostic.extend(motifs)
        return None

    expected, extracted = doc.get('nombre_annonce_geny'), doc.get('nombre_extrait')
    rows = doc.get('performances')
    ecarts = doc.get('performances_isolees') or []
    stamp = doc.get('extrait_utc')
    ident = str(doc.get('identifiant_cheval') or '')
    if type(expected) is not int or type(extracted) is not int or extracted < 1:
        return refuser('ECART_NON_UNITAIRE_OU_COMPTEURS_ABSENTS')
    manque = expected - extracted
    if manque != 1 and not ((autoriser_deux or residuel) and manque == 2):
        return refuser('ECART_NON_UNITAIRE_OU_COMPTEURS_ABSENTS')
    if (not ident.isdecimal() or not date_capture(stamp)
            or not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows)
            or not isinstance(ecarts, list) or len(ecarts) > manque):
        return refuser('DOCUMENT_DE_PREUVE_INCOMPLET')
    if residuel:
        # Ces lignes ne seront jamais publiées : elles ne servent qu'à
        # constater le même écart sur deux lectures indépendantes.
        if not all(isinstance(e, dict) for e in ecarts):
            return refuser('DOCUMENT_DE_PREUVE_INCOMPLET')
        ecarts = sorted(ecarts, key=lambda e: json.dumps(e, sort_keys=True))
    else:
        if manque == 2:
            # Deux trous ne sont acceptables que s'ils correspondent à deux
            # courses passées distinctes et identifiées, absentes des lignes lues.
            if len(ecarts) != 2 or not all(
                isinstance(e, dict) and arrivee_isolee_passee(e, date_capture(stamp), rows) for e in ecarts
            ) or len({str(e['course_geny']) for e in ecarts}) != 2:
                return refuser('DEUX_ECARTS_NON_DOCUMENTES')
            ecarts = sorted(ecarts, key=lambda e: str(e['course_geny']))
        for ecart in ecarts:
            motif = ecart.get('motif') if isinstance(ecart, dict) else None
            if motif == 'DISTANCE_NON_VERIFIEE' and manque == 1:
                # La sortie est identifiée mais reste exclue des données sportives.
                # Deux captures indépendantes et identiques restent obligatoires.
                rang = str(ecart.get('rang') or '')
                if (not ecart.get('incident') and rang.isdecimal() and int(rang) > 0
                        and arrivee_isolee_passee(ecart, date_capture(stamp), rows)):
                    continue
            if motif not in {'INCIDENT_A_VERIFIER', 'SANS_RANG_NI_INCIDENT'} and not (
                motif == 'ARRIVEE_NON_VERIFIEE' and arrivee_isolee_passee(ecart, date_capture(stamp), rows)
            ):
                return refuser(f'LIGNE_ISOLEE:{motif or "MOTIF_ABSENT"}')
    statut, motifs = classifier({'nombre_annonce_geny': extracted, 'nombre_extrait': extracted, 'performances': rows})
    if statut != 'COMPLET':
        return refuser('LIGNES_LUES_NON_VALIDES', *motifs)
    cles = ('course_geny', 'date', 'hippodrome', 'discipline', 'distance_m', 'classement', 'chrono')
    signatures = sorted(tuple(str(r.get(k, '')) for k in cles) for r in rows)
    # Inclure la ligne isolée quand la source l'identifie, sans la republier.
    digest = sha256(json.dumps([ident, expected, signatures, ecarts], sort_keys=True).encode()).hexdigest()
    return {'empreinte': digest, 'capture_utc': stamp}


def preuve_tolerance_valide(doc):
    tolerance = doc.get('tolerance_ecart_unitaire')
    if not isinstance(tolerance, dict):
        return False
    premiere = date_capture(tolerance.get('premiere_capture_utc'))
    deux = tolerance.get('ecart') == 2 and tolerance.get('origine') in {
        'RATTRAPAGE_GLOBAL', 'COLLECTE_INCREMENTALE_PRODUCTION',
    }
    residuel = tolerance.get('mode') == 'ECART_RESIDUEL' and tolerance.get('origine') in {
        'RATTRAPAGE_GLOBAL', 'COLLECTE_INCREMENTALE_PRODUCTION',
    }
    courante = preuve_ecart_unitaire(doc, autoriser_deux=deux, residuel=residuel)
    return bool(premiere and courante and courante['empreinte'] == tolerance.get('empreinte')
                and premiere < date_capture(courante['capture_utc']))



def classifier(result: dict[str, Any]) -> tuple[str, list[str]]:
    statut = str(result.get("statut", ""))
    if statut in {"ACCES_LIMITE_429", "ACCES_REFUSE_403", "ACCES_INDISPONIBLE", "ERREUR_NAVIGATION", "ERREUR"}:
        return statut, [statut]
    expected, extracted = result.get("nombre_annonce_geny"), result.get("nombre_extrait")
    rows = result.get("performances")
    reasons: list[str] = []
    if expected is None or not isinstance(expected, int) or not isinstance(extracted, int):
        reasons.append("NB_COURSES_NON_VERIFIABLE")
        return "PARTIEL_HISTORIQUE", reasons
    if extracted != expected:
        if preuve_tolerance_valide(result):
            return 'COMPLET', []
        reasons.append(f"NB_COURSES_DIFFERENT:{extracted}/{expected}")
        return "PARTIEL_HISTORIQUE", reasons
    if result.get('performances_isolees'):
        return 'PARTIEL_HISTORIQUE', ['PERFORMANCES_ISOLEES']
    if not isinstance(rows, list) or len(rows) != extracted:
        reasons.append("LIGNES_DETAIL_INDISPONIBLES_OU_INCOHERENTES")
        return "DONNEES_INCOHERENTES", reasons
    # Plusieurs performances le meme jour au meme hippodrome peuvent etre
    # reelles (cas Frank Gio, Naples, 03/05/2026, chronos distincts).
    # Ne jamais fusionner ces lignes, ni deduire un doublon de la seule date.
    # La ligne source complete sert de preuve primaire de non-duplication.
    # Sans source, employer les attributs disponibles et rester prudent.
    def cle_ligne(r):
        texte = " ".join(str(r.get("texte_source") or "").casefold().split())
        if texte:
            return ("source", texte)
        return ("champs",) + tuple(
            str(r.get(k) or "").strip().casefold()
            for k in ("date", "hippodrome", "discipline", "distance_m", "classement", "chrono")
        )
    counts = Counter(cle_ligne(r) for r in rows)
    dupl = sum(n - 1 for n in counts.values() if n > 1)
    if dupl:
        reasons.append(f"LIGNES_IDENTIQUES_REPETEES:{dupl}")
        return "DONNEES_INCOHERENTES", reasons
    mandatory = ("date", "hippodrome", "discipline", "distance_m", "classement")
    def manquant(row, field):
        if str(row.get(field) or '').strip():
            return False
        # Une distance absente ne remet pas en cause une disqualification attestée.
        if field == 'distance_m' and row.get('course_geny'):
            code = DISQUALIFICATIONS_GENY.get(str(row.get('incident_geny')))
            if code and code == row.get('classement'):
                return False
        return True

    missing = {field: sum(manquant(r, field) for r in rows) for field in mandatory}
    reasons.extend(f"CHAMP_MANQUANT:{field}:{n}" for field, n in missing.items() if n)
    if reasons:
        return "DONNEES_INCOMPLETES", reasons
    # La detection de chrono manquant n'est pas une anomalie obligatoire :
    # certaines performances n'ont aucun chrono affiche par Geny.
    return "COMPLET", []
