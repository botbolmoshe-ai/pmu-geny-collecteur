"""Record documenté avant le départ, distinct d'une limite de vitesse."""
from collections import defaultdict
from datetime import date
import math
import re
from statistics import median

from .departs_trot import mode_pmu
from .echeances_production import PARIS, instant
from .formes_contextuelles_v32 import _discipline
from .profils_partants import LIENS_VERIFIES
from .selection_metier_v20_4 import normaliser, normaliser_hippodrome

RECORD = ('chrono_record_sec_km', 'chrono_record_nb_sorties', 'chrono_record_age_jours')
RECENT = ('chrono_parcours_recent_sec_km', 'chrono_parcours_recent_nb_sorties')
RELATIF = ('chrono_ecart_mediane_lot_sec_km', 'chrono_record_couverture_lot')
BONUS_MAX = .10


def _piste(value):
    s = str(value or '').casefold().replace('_', ' ').strip()
    return {'gp': 'grande piste', 'pp': 'petite piste', 'gpp': 'grande et petite piste'}.get(s, s)


def _chrono(row):
    raw = row.get('chrono')
    if raw not in (None, '', '-'):
        match = re.fullmatch(r"""([12])['’]([0-5]\d)(?:['’]{2}|")(\d{1,2})""", str(raw).strip())
        if not match:
            return None
        valeur = int(match[1]) * 60 + int(match[2]) + float('0.' + match[3])
    else:
        raw = row.get('chrono_geny_sec_km')
        if isinstance(raw, bool):
            return None
        try:
            valeur = float(str(raw).replace(',', '.'))
        except (ValueError, TypeError):
            return None
    return valeur if math.isfinite(valeur) and 60 <= valeur <= 110 else None


def calculer(course, lien, observation, *, recul_m=0):
    doc = lien.get('historique') or {}
    capture = instant(doc.get('extrait_utc'))
    depart = instant(course.get('depart'))
    discipline = _discipline(course.get('discipline'))
    lieu = normaliser_hippodrome(course.get('hippodrome'))
    distance = str(course.get('distance_m') or '').replace(' ', '').replace('\u202f', '').replace('\xa0', '')
    piste = _piste((course.get('parametres_pmu') or {}).get('parcours') or course.get('parcours'))
    if piste in ('inconnu', 'non renseigne', '-', 'n/d'):
        piste = ''
    mode, _ = mode_pmu(course)
    if (recul_m or not capture or not depart or not observation or not observation.tzinfo
            or not capture <= observation < depart or not lieu or discipline not in ('a', 'm')
            or not distance.isdigit() or not lien.get('cheval_id')
            or lien.get('methode') not in LIENS_VERIFIES
            or str(doc.get('identifiant_cheval')) != str(lien['cheval_id'])
            or doc.get('statut') != 'COMPLET'
            or not str(doc.get('source_url') or '').startswith(('https://www.geny.com/', 'https://geny.com/'))):
        return {}
    limite = observation.astimezone(PARIS).date()
    jour_capture = capture.astimezone(PARIS).date()
    valeurs = defaultdict(set)
    for row in doc.get('performances', ()):
        if not isinstance(row, dict):
            continue
        if (_discipline(row.get('discipline')) != discipline
                or normaliser_hippodrome(row.get('hippodrome')) != lieu
                or str(row.get('distance_m') or '').replace(' ', '').replace('\u202f', '').replace('\xa0', '') != distance
                or _piste(row.get('piste_geny')) != piste
                or row.get('course_pmu')
                or not re.fullmatch(r'[1-9]\d*(?:e|er)?', str(row.get('classement') or '').strip().lower())):
            continue
        mode_historique = (row.get('depart_trot') or {}).get('mode')
        # Un autostart n'est pas assimilé à un départ dont le mode est inconnu.
        if (mode == 'Autostart' or mode_historique == 'Autostart') and mode != mode_historique:
            continue
        if mode and mode_historique and normaliser(mode) != normaliser(mode_historique):
            continue
        try:
            jour = date.fromisoformat(row.get('date'))
        except (ValueError, TypeError):
            continue
        if jour >= limite or jour > jour_capture:
            continue
        valeur = _chrono(row)
        if valeur is not None:
            valeurs[jour].add(valeur)
    points = [(jour, next(iter(temps))) for jour, temps in valeurs.items() if len(temps) == 1]
    if not points:
        return {}
    jour_record, record = min(points, key=lambda x: (x[1], -(x[0].toordinal())))
    out = dict(zip(RECORD, (record, len(points), (limite - jour_record).days)))
    recents = [temps for jour, temps in points if (limite - jour).days <= 365]
    if recents:
        out.update(zip(RECENT, (round(median(recents), 3), len(recents))))
    return out


def comparer(par_numero, effectif):
    """Ne pas traiter un record inconnu comme une performance lente."""
    records = {n: v for n, v in par_numero.items() if v}
    if not effectif or len(records) < 3 or len(records) * 2 < effectif:
        return {}
    reference = median(v[RECORD[0]] for v in records.values())
    return {n: dict(zip(RELATIF, (round(v[RECORD[0]] - reference, 3), len(records) / effectif)))
            for n, v in records.items()}


def candidat_direct(classement, priorites, chronos):
    relatifs = comparer(chronos, len(classement))
    if not relatifs:
        return {}
    def score(ligne):
        n = ligne['numero']
        v = chronos.get(n, {})
        avance = -relatifs.get(n, {}).get(RELATIF[0], 0)
        fiabilite = min(1., v.get(RECENT[1], 0) / 3)
        bonus = min(BONUS_MAX, max(0., avance) * .05) * fiabilite
        return ligne['score_direct'] + bonus
    tries = sorted(classement, key=lambda l: (-score(l), -priorites.get(l['numero'], 0), l['numero']))
    return {'top3': [l['numero'] for l in tries[:3]], 'partants_documentes': len(relatifs),
            'promotion_production': False, 'bonus_max': BONUS_MAX}

# Départage de service, pas une variable apprise ni une probabilité.
BONUS_ML_MAX = .015


def appliquer_ml(classement, lignes):
    """Un seul classement de service et un accès au score brut pour la mesure."""
    if len(classement) != len(lignes) or {h['numero'] for h in classement} != {h['numero'] for h in lignes}:
        return {'comparaison_disponible': False, 'scores_modifies': 0}
    records = {h['numero']: h['features'] for h in lignes if RECORD[0] in h['features']}
    relatifs = comparer(records, len(lignes))
    modifies = 0
    for partant in classement:
        n = partant['numero']
        if n not in relatifs or records[n].get(RECENT[1], 0) < 2:
            continue
        avance = -relatifs[n][RELATIF[0]]
        bonus = min(BONUS_ML_MAX, max(0., avance) * .01)
        brut = partant['score_non_calibre']
        ajuste = round(min(1., brut + bonus), 5)
        if ajuste > brut:
            partant['score_ml_brut_non_calibre'] = brut
            partant['ajustement_record_parcours'] = round(ajuste - brut, 5)
            partant['score_non_calibre'] = ajuste
            modifies += 1
    if modifies:
        classement.sort(key=lambda h: (-h['score_non_calibre'], h['numero']))
    return {'version': 'record-parcours-departage-v1', 'comparaison_disponible': bool(relatifs),
            'effectif': len(lignes), 'partants_documentes': len(records),
            'scores_modifies': modifies, 'bonus_max': BONUS_ML_MAX}
