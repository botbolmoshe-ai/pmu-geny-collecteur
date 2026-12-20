"""Réutilisation prospective des entrées du ML certifié H−2, sans écriture."""
import json
import re

from .echeances_production import PARIS, PHASES, instant, lire, preuve_jalon
from .performance_prospective import prevision_publiee
from .selection_metier_v20_4 import normaliser_hippodrome

VERSION = 'entrees-h2-v1'
SOURCE = 'PMU_API_PARTICIPANTS'
CLE = re.compile(r'\d{4}-\d{2}-\d{2}_R\d+C\d+')


def _document(path):
    try:
        doc = lire(path)
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def reference_h2(cache, key):
    """Repères exacts réutilisables par l'apprentissage et son empreinte."""
    if not CLE.fullmatch(key):
        return None
    cert = _mapping(_document(cache / 'jalons' / f'{key}.json').get('H2'))
    preuve = _mapping(_mapping(cert.get('versions')).get('ml'))
    dossier = cache / 'jalons' / key
    chemin = cache / str(preuve.get('fichier') or '')
    if (chemin.parent != dossier or not chemin.name.startswith('H2_ml_')
            or chemin.suffix != '.json' or chemin.resolve().parent != dossier.resolve()):
        return None
    return cert, preuve, chemin


def capture_h2(cache, key, arrivee, schemas):
    """Retourner exactement la photo publiée, jamais les derniers calculs."""
    if arrivee.get('source') != SOURCE:
        return None
    refs = reference_h2(cache, key)
    if not refs:
        return None
    cert, preuve, chemin = refs
    if not chemin.is_file():
        return None
    date, code = key.split('_')
    programme = _mapping(preuve.get('programme_pmu'))
    identite = _mapping(programme.get('identite'))
    depart = instant(programme.get('depart'))
    first = instant(cert.get('reference_utc'))
    jour = _document(cache / 'jalons' / 'jours' / f'{date}.json')
    heure_label = instant(arrivee.get('verifie_utc'))
    calcul = instant(preuve.get('calcul_utc'))
    publication = instant(preuve.get('publication_utc'))
    lecture = instant(preuve.get('lecture_sheets_utc'))
    capture = instant(preuve.get('capture_partants_utc'))
    lieu = normaliser_hippodrome(identite.get('hippodrome'))
    lieu_arrivee = normaliser_hippodrome(arrivee.get('hippodrome'))
    if (not all((depart, first, heure_label, calcul, publication, lecture, capture))
            or instant(jour.get('reference_utc')) != first
            or first.astimezone(PARIS).date().isoformat() != date
            or not preuve_jalon(cert, first, 'H2')
            or instant(cert.get('echeance')) != first - PHASES['H2']
            or not first - PHASES['H2'] <= capture <= calcul <= lecture <= publication < depart < heure_label
            or instant(cert.get('publication_utc')) != publication
            or (identite.get('date'), identite.get('code')) != (date, code)
            or not lieu or (lieu_arrivee and lieu_arrivee != lieu)):
        return None
    try:
        # Cette fonction vérifie notamment le SHA-256 du fichier et le TOP3 publié.
        doc, _ = prevision_publiee(cache, key, 'ml', preuve, depart)
        avis_at = instant(doc.get('avis_observes_utc')) or capture
        if (not capture <= avis_at <= calcul
                or doc.get('contrat_entrees_apprentissage') != VERSION
                or doc.get('source_entrees_apprentissage') != SOURCE
                or doc.get('schema_entrees_apprentissage') not in schemas
                or instant(doc.get('donnees_observees_utc')) != capture):
            return None
        chevaux = doc['entrees_modele']
        a = {int(h['numero']): (h['nom'], str(h['cheval_id'])) for h in chevaux}
        b = {int(h['numero']): (h['nom'], str(h['cheval_id'])) for h in doc['classement_complet']}
        podium = [int(h['numero']) for h in sorted(
            (h for h in arrivee['arrivee'] if h.get('rang') in (1, 2, 3)),
            key=lambda h: h['rang'])]
        if (len(a) != len(chevaux) or len(b) != len(doc['classement_complet']) or a != b
                or len(a) < 3 or len(podium) != 3 or not set(podium) <= a.keys()
                or podium != arrivee.get('podium_definitif_pmu')
                or any(not isinstance(h.get('features'), dict) for h in chevaux)):
            return None
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return None
    return {'date': date, 'code': code, 'depart': doc['depart'],
            'hippodrome': identite['hippodrome'],
            'capture_utc': doc['calcul_utc'], 'observation_utc': avis_at.isoformat(),
            'features_schema': doc['schema_entrees_apprentissage'], 'source': SOURCE,
            'chevaux': chevaux, 'photo_apprentissage': 'H2_CERTIFIE'}
