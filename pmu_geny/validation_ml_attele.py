"""Entraîner et comparer des modèles attelés à partir des archives en lecture seule."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .audit_ml import groupes
from .echeances_production import PARIS, instant, lire, sauver
from .experience_ml import matrix
from .liaison_chevaux_v22 import nom_normalise
from .ml_v19 import SCHEMAS_CAPTURES_PMU, dataset, numeric
from .performance_prospective import prevision_publiee
from .rapprochement_reunions import podium_officiel
from .statistiques_predictions import paired_interval, summary

CHAMPS = (
    'forme_pmu_discipline', 'age_ans', 'gains_euros', 'sexe_male', 'sexe_femelle', 'sexe_hongre',
    'ferrure_d4', 'ferrure_dp', 'ferrure_da', 'ferrure_p4', 'ferrure_pa', 'ferrure_pp',
    'forme_geny_comparable', 'jours_repos', 'podiums_120j', 'disqualifications_120j',
)
SCHEMA = 'validation-attele-logistique-v1'
MIN_COURSES, MIN_LIGNES, TAILLE_COHORTE = 150, 1500, 100


def corpus(source, arrete):
    from .echeances_production import filtre_evaluation

    admissible = filtre_evaluation(source, apprentissage=True)
    lignes, _ = dataset(source, arrete)
    admises, rejets = {}, Counter()
    for cle, rows in groupes(lignes).items():
        if not admissible(cle):
            rejets['HORS_PERIMETRE_P1_P2'] += 1
            continue
        if not all(r['capture_qualifiante'] and numeric(r['features'].get('discipline_montee')) == 0
                   for r in rows):
            rejets['DISCIPLINE_OU_CAPTURE_NON_QUALIFIEE'] += 1
            continue
        if not podium_officiel(source, cle, instant(rows[0]['depart']), arrete):
            rejets['PODIUM_NON_ATTESTE'] += 1
            continue
        if sum(numeric(r['features'].get(CHAMPS[0])) is not None for r in rows) < 3:
            rejets['FORME_ATTELEE_INSUFFISANTE'] += 1
            continue
        resultat = lire(source / 'arrivees' / f'{cle}.json')
        statuts = resultat.get('statuts_participation')
        if statuts is not None and any(statuts.get(str(r['numero'])) != 'PARTANT' for r in rows):
            rejets['PARTANTS_MODIFIES_APRES_CAPTURE'] += 1
            continue
        admises[cle] = (rows, statuts is not None)
    return admises, dict(rejets)


def direct_apparie(source, cle, rows, *, disponible_au=None):
    dep = instant(rows[0]['depart'])
    releve = instant(rows[0]['observation_utc'])
    identites = {r['numero']: nom_normalise(r.get('nom') or '') for r in rows}
    jalons = lire(source / 'jalons' / f'{cle}.json')
    for phase in ('H2', 'H3'):
        cert = jalons.get(phase, {})
        preuve = cert.get('versions', {}).get('direct', {})
        calc, publication = (instant(preuve.get(k)) for k in ('calcul_utc', 'publication_utc'))
        if not (calc and publication and releve <= calc <= publication < dep
                and (disponible_au is None or publication <= disponible_au)
                and instant(preuve.get('lecture_sheets_utc')) == publication
                and instant(preuve.get('capture_partants_utc')) == releve):
            continue
        try:
            doc, top3 = prevision_publiee(source, cle, 'direct', preuve, dep)
            classement = {int(r['numero']): nom_normalise(r['nom']) for r in doc['classement_complet']}
        except (KeyError, TypeError, ValueError):
            continue
        if (instant(doc.get('donnees_observees_utc')) == releve and all(identites.values())
                and classement == identites and top3 <= identites.keys()):
            hippodrome = preuve.get('programme_pmu', {}).get('identite', {}).get('hippodrome', '')
            ordre_direct = list(classement)
            if set(ordre_direct[:3]) == top3 and len(doc['classement_complet']) == len(classement):
                return phase, ordre_direct, preuve['sha256'], hippodrome
    return None


def empreinte(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def entrainer(lignes, identifiant, sortie, role):
    x = matrix(lignes, CHAMPS)
    modele = make_pipeline(SimpleImputer(strategy='median', add_indicator=True), StandardScaler(),
                           LogisticRegression(C=1, max_iter=500))
    modele.fit(x, [r['y'] for r in lignes])
    path = sortie / f'{role}-{identifiant}.joblib'
    joblib.dump(modele, path)
    return {
        'schema': SCHEMA, 'donnees_sha256': identifiant, 'modele_sha256': empreinte(path),
        'fichier': path.name, 'fige_utc': datetime.now(timezone.utc).isoformat(),
        'champs': list(CHAMPS), 'courses': len(groupes(lignes)), 'observations': len(lignes),
        'dernier_label_utc': max(instant(r['verifie_utc']) for r in lignes).isoformat(),
        'couverture': dict(zip(CHAMPS, np.isfinite(x).sum(axis=0).tolist())),
    }


def charger_modeles(modeles, sortie):
    estimateurs = {}
    for role, item in modeles.items():
        fichier = sortie / item['fichier']
        if (fichier.resolve().parent != sortie or item['schema'] != SCHEMA
                or item['champs'] != list(CHAMPS) or empreinte(fichier) != item['modele_sha256']
                or not instant(item['dernier_label_utc']) <= instant(item['fige_utc'])):
            raise ValueError(f'Intégrité du modèle {role} non vérifiée')
        estimateurs[role] = joblib.load(fichier)
    return estimateurs


def evaluer(source, admises, modeles, sortie):
    archives = {}
    for cle, (rows, statuts_finaux) in admises.items():
        if not statuts_finaux:
            continue
        releve = instant(rows[0]['observation_utc'])
        disponibles = {role: item for role, item in modeles.items()
                       if instant(item['fige_utc']) < releve}
        if not disponibles:
            continue
        direct = direct_apparie(source, cle, rows)
        if not direct:
            continue
        phase, ordre_direct, preuve, hippodrome = direct
        top3 = ordre_direct[:3]
        podium = {r['numero'] for r in rows if r['y']}
        datum = {
            'observation_utc': rows[0]['observation_utc'], 'arrivee_verifiee_utc': rows[0]['verifie_utc'],
            'jalon_direct': phase, 'direct_sha256': preuve, 'hippodrome': hippodrome,
            'podium': sorted(podium), 'top3_direct': top3, 'direct': len(podium & set(top3)),
        }
        archives[cle] = (rows, disponibles, podium, datum)

    estimateurs = charger_modeles(modeles, sortie)

    details = {}
    for cle, (rows, disponibles, podium, datum) in archives.items():
        for role, item in disponibles.items():
            scores = estimateurs[role].predict_proba(matrix(rows, CHAMPS))[:, 1]
            ordre_ml = [n for _, n in sorted(zip(scores, (r['numero'] for r in rows)),
                                             key=lambda p: (-p[0], p[1]))]
            selection = ordre_ml[:3]
            datum[role] = len(podium.intersection(selection))
            datum[f'top3_{role}'] = selection
            datum[f'{role}_sha256'] = item['modele_sha256']
        details[cle] = datum
    return details


def bilan(details):
    mesures = {}
    for role in ('reference', 'candidat'):
        apparies = {cle: d for cle, d in details.items() if role in d}
        for zone, courses in (('tous', apparies), ('vincennes', {
            cle: d for cle, d in apparies.items() if 'VINCENNES' in d['hippodrome'].upper()
        })):
            gauche = {cle: d[role] for cle, d in courses.items()}
            droite = {cle: d['direct'] for cle, d in courses.items()}
            communs = {cle: d for cle, d in courses.items() if {'reference', 'candidat'} <= d.keys()}
            mesures[f'{role}_{zone}'] = {
                'ml': summary(gauche), 'direct': summary(droite),
                'ml_moins_direct': paired_interval(gauche, droite),
                'candidat_moins_reference': paired_interval(
                    {cle: d['candidat'] for cle, d in communs.items()},
                    {cle: d['reference'] for cle, d in communs.items()},
                ) if role == 'candidat' else None,
            }
    return mesures


def prevoir_a_venir(source, sortie, modeles, arrete):
    """Archiver les prévisions qui peuvent être calculées avant départ."""
    reference = modeles.get('reference')
    if not reference:
        return {}
    modele_fige = instant(reference['fige_utc'])
    jour = arrete.astimezone(PARIS).date().isoformat()
    estimateur = None
    previsions = {}
    from .echeances_production import filtre_evaluation
    suivie = filtre_evaluation(source)
    for path in sorted((source / 'ml' / 'instantanes').glob('*.json')):
        if path.stem[:10] < jour or not suivie(path.stem):
            continue
        doc = lire(path)
        depart, capture = instant(doc.get('depart')), instant(doc.get('capture_utc'))
        observation = instant(doc.get('observation_utc') or doc.get('capture_utc'))
        if not (depart and capture and observation and modele_fige and modele_fige < observation
                <= capture <= arrete < depart and doc.get('features_schema') in SCHEMAS_CAPTURES_PMU
                and doc.get('source') == 'PMU_API_PARTICIPANTS' and not doc.get('np_non_verifies')
                and f"{doc.get('date')}_{doc.get('code')}" == path.stem):
            continue
        chevaux = doc.get('chevaux') or []
        if (len(chevaux) < 3 or any(not isinstance(h.get('numero'), int) or h['numero'] <= 0
                or not isinstance(h.get('features'), dict)
                or numeric(h['features'].get('discipline_montee')) != 0 for h in chevaux)
                or len({h['numero'] for h in chevaux}) != len(chevaux)
                or sum(numeric(h['features'].get(CHAMPS[0])) is not None for h in chevaux) < 3):
            continue
        rows = [{**h, 'depart': doc['depart'], 'observation_utc': observation.isoformat()} for h in chevaux]
        direct = direct_apparie(source, path.stem, rows, disponible_au=arrete)
        if not direct:
            continue
        phase, ordre_direct, preuve, hippodrome = direct
        if estimateur is None:
            estimateur = charger_modeles({'reference': reference}, sortie)['reference']
        scores = estimateur.predict_proba(matrix(rows, CHAMPS))[:, 1]
        ordre_ml = [n for _, n in sorted(zip(scores, (r['numero'] for r in rows)),
                                         key=lambda p: (-p[0], p[1]))]
        calcul = datetime.now(timezone.utc)
        if calcul < depart:
            previsions[path.stem] = {
                'calcul_utc': calcul.isoformat(), 'observation_utc': observation.isoformat(),
                'depart': doc['depart'], 'phase': phase, 'hippodrome': hippodrome,
                'direct_sha256': preuve, 'reference_sha256': reference['modele_sha256'],
                'top3_direct': ordre_direct[:3],
                'top3_ml': ordre_ml[:3],
            }
    return previsions


def executer(source, sortie, revision):
    source, sortie = source.resolve(), sortie.resolve()
    if source == sortie or source in sortie.parents or sortie in source.parents:
        raise ValueError('Les archives et les résultats doivent être dans des répertoires distincts')
    sortie.mkdir(parents=True, exist_ok=True)
    arrete = datetime.now(timezone.utc)
    etat = lire(sortie / 'etat.json')
    if etat and etat.get('schema') != SCHEMA:
        raise ValueError('Schéma de validation incompatible')
    modeles = etat.get('modeles', {})
    admises, rejets = corpus(source, arrete)
    lignes = [r for rows, _ in admises.values() for r in rows]
    identifiant = hashlib.sha256(json.dumps({
        'schema': SCHEMA, 'exemples': [
            [r['course'], r['numero'], r['capture_utc'], r['verifie_utc'], r['y'],
             [numeric(r['features'].get(c)) for c in CHAMPS]] for r in lignes
        ],
    }, sort_keys=True).encode()).hexdigest()
    from .echeances_production import filtre_evaluation
    suivie = filtre_evaluation(source)
    details = evaluer(source, {cle: data for cle, data in admises.items() if suivie(cle)}, modeles, sortie)
    mesures = bilan(details)
    decision = 'DONNEES_INSUFFISANTES'
    precedent = None
    if len(admises) >= MIN_COURSES and len(lignes) >= MIN_LIGNES:
        decision = 'VERSION_FIGEE_EN_VALIDATION'
        role = 'candidat' if 'reference' in modeles else 'reference'
        deja_entraine = any(item['donnees_sha256'] == identifiant for item in modeles.values())
        cohorte_ouverte = role in modeles and mesures['candidat_tous']['ml']['courses'] < TAILLE_COHORTE
        if not deja_entraine and not cohorte_ouverte:
            precedent = modeles.get(role)
            modeles[role] = entrainer(lignes, identifiant, sortie, role)
            decision = f'{role.upper()}_FIGE'
    previsions = prevoir_a_venir(source, sortie, modeles, arrete)
    sauver(sortie / 'previsions_avant_depart.json', {'revision_pmu_data': revision, 'courses': previsions})
    sauver(sortie / 'etat.json', {'schema': SCHEMA, 'modeles': modeles})
    sauver(sortie / 'bilan.json', {
        'arrete_utc': arrete.isoformat(), 'revision_pmu_data': revision, 'decision': decision,
        'nature': 'REJEU_DE_CAPTURES_POSTERIEURES_AU_FIGEMENT',
        'corpus': {'courses': len(admises), 'observations': len(lignes),
                   'courses_statuts_finaux': sum(st for _, st in admises.values()), 'rejets': rejets},
        'cohorte_minimale': TAILLE_COHORTE, 'mesures': mesures, 'courses': details,
        'previsions_avant_depart': len(previsions),
        'candidat_remplace': precedent,
    })
    if precedent:
        (sortie / precedent['fichier']).unlink()
    return decision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--sortie', type=Path, required=True)
    parser.add_argument('--revision', required=True)
    args = parser.parse_args()
    print(executer(args.source, args.sortie, args.revision))


if __name__ == '__main__':
    main()
