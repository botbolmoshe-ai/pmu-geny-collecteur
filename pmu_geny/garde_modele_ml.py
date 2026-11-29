"""Décision de mise en service et retour à la dernière version validée."""
from pathlib import Path
import shutil

from .echeances_production import instant
from .ml_v19 import load, save

PREUVE_SERVICE = Path('ml/preuve_promotion.json')
FEU_VERT = Path(__file__).resolve().parents[1] / 'pilotage/autorisation-promotion-ml.json'


def autorisation(now):
    """Lire la décision de recette versionnée avec le code déployé."""
    doc = load(FEU_VERT, {})
    date = instant(doc.get('validee_utc'))
    preuve = doc.get('preuve', '')
    if (doc.get('ticket') == 127 and doc.get('stabilise') is True and date and date <= now
            and isinstance(preuve, str)
            and preuve.startswith('https://github.com/botbolmoshe-ai/pmu-geny-collecteur/')):
        return doc
    return None


def ecrire_modele(cache, source, preuve):
    """Copier l'artefact vérifié par empreinte et permettre la reprise de la décision."""
    from .maturite_ml import sha

    live = cache / 'ml/modele.joblib'
    if not live.is_file() or sha(live) != preuve['sha256']:
        temporary = live.with_suffix('.tmp')
        shutil.copyfile(source, temporary)
        temporary.replace(live)
    if load(cache / PREUVE_SERVICE) != preuve:
        save(cache / PREUVE_SERVICE, preuve)


def suivi_chemin(candidat):
    return Path('ml/suivi') / f"{candidat['sha256']}.json"


def candidat_revoque(cache, candidat):
    return candidat.get('sha256') and load(cache / suivi_chemin(candidat), {}).get('etat') == 'REPLI_DECIDE'


def surveiller(cache, now):
    """Tester des cohortes de taille fixe, chacune une seule fois."""
    from .experience_ml import paired_interval
    from .maturite_ml import candidate_path, comparisons, sha

    live = load(cache / PREUVE_SERVICE, {})
    precedent = live.get('precedent_valide') or {}
    source = candidate_path(cache, precedent)
    if live.get('decision') != 'ACCEPTE' or precedent.get('decision') != 'ACCEPTE' or not source or not candidate_path(cache, live):
        return None
    output = cache / suivi_chemin(live)
    suivi = load(output, {})
    if suivi.get('etat') == 'REPLI_DECIDE':
        ecrire_modele(cache, source, precedent)
        return suivi

    artifact = cache / 'ml/modele.joblib'
    if not artifact.is_file() or sha(artifact) != live['sha256']:
        return None
    observations = comparisons(cache, live, now, precedent=precedent['sha256'])
    n = live['seuils']['PRODUCTION']['prospectives']
    consommees = set(suivi.get('courses_deja_controlees', []))
    reste = [r for r in observations if r['course'] not in consommees]
    while len(reste) >= n:
        groupe, reste = reste[:n], reste[n:]
        actuel, ancien = ({r['course']: r['scores'][mode] for r in groupe} for mode in ('ml', 'precedent'))
        comparaison = paired_interval(actuel, ancien)
        consommees.update(actuel)
        repli = comparaison['ic95_bootstrap_par_course'][1] < 0
        qualites = [r['couverture'] for r in groupe]
        lignes = sum(c['observations'] for c in qualites)
        completude = sum(c['completes'] for c in qualites) / lignes if lignes else None
        suivi = {'etat': 'REPLI_DECIDE' if repli else 'DEGRADATION_NON_ETABLIE',
                 'controle_utc': now.isoformat(), 'sha256_actuel': live['sha256'],
                 'sha256_precedent': precedent['sha256'], 'comparaison': comparaison,
                 'completude_cohorte': completude,
                 'completude_apprentissage': live.get('apprentissage_final', {}).get('completude'),
                 'courses_deja_controlees': sorted(consommees), 'preuve': groupe}
        save(output, suivi)
        if repli:
            ecrire_modele(cache, source, precedent)
            return suivi
    return {**suivi, 'courses_en_attente': len(reste), 'taille_cohorte': n}
