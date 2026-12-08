"""Rejeu figé des interactions métier, avec cotes contemporaines en référence."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import re

from . import avis_zeturf
from .audit_ml import marche
from .avis_geny import champs_sheet as avis_geny
from .echeances_production import instant
from .engagement_ml import rangs_gains
from .experience_classement_ml import BASE, ajuster, cohortes
from .experience_ml import evaluate, matrix
from .liaison_chevaux_v22 import nom_normalise
from .ml_v19 import load, numeric
from .rapprochement_v20_6 import norm
from .selection_metier_v20_4 import normaliser_hippodrome
from .statistiques_predictions import paired_interval, summary

OBJECTIF = re.compile(
    r"\b(?:a fait de cette course (?:un|son) objectif|"
    r"(?:cette course|cet engagement|cette epreuve) (?:est|constitue) (?:(?:un|son) (?:bel )?)?objectif|"
    r"(?:a ete|est) prepare (?:specialement )?pour (?:cette course|cet engagement|cette epreuve))\b"
)
TRANSITION = re.compile(
    r"\b(?:course (?:de preparation|de transition|pour le remettre en route)|"
    r"prepare (?:un autre|ses prochains|son prochain) objectifs?|"
    r"(?:cette course|cette epreuve) (?:lui )?servira de preparation|court pour preparer)\b"
)
ATTRIBUTION = re.compile(
    r"\b(?:selon|d apres) (?:son|sa|l) (?:entraineur|driver)|"
    r"\b(?:son|sa|l) (?:entraineur|driver) (?:indique|annonce|precise|explique)\b"
)
NEGATION = re.compile(r"\b(?:pas|sans|jamais|aucun|aucune|ni|ne|non)\b")
FACTEURS = ('parcours', 'forme_ecurie_30j', 'risque_faute', 'engagement_lot',
            'objectif_annonce', 'transition_annoncee')
INTERACTIONS = (
    ('parcours', 'forme_ecurie_30j'), ('parcours', 'risque_faute'), ('parcours', 'engagement_lot'),
    ('forme_ecurie_30j', 'risque_faute'), ('forme_ecurie_30j', 'engagement_lot'),
    ('risque_faute', 'engagement_lot'), ('parcours', 'objectif_annonce'),
    ('engagement_lot', 'objectif_annonce'), ('forme_ecurie_30j', 'objectif_annonce'),
    ('parcours', 'transition_annoncee'), ('engagement_lot', 'transition_annoncee'),
    ('risque_faute', 'transition_annoncee'),
)


def intention(textes):
    """Qualifier le sens du texte et conserver l'attribution comme axe distinct."""
    attestations = defaultdict(set)
    for texte in textes:
        for phrase in re.split(r'[.;!?]', texte or ''):
            phrase = norm(phrase)
            # Une phrase ambiguë ou négative ne produit aucune inférence.
            if NEGATION.search(phrase):
                continue
            for etiquette, motif in (('OBJECTIF_COURSE', OBJECTIF), ('TRANSITION', TRANSITION)):
                if motif.search(phrase):
                    attestations[etiquette].add('ENTOURAGE_ATTRIBUE' if ATTRIBUTION.search(phrase)
                                                else 'MENTION_EDITORIALE')
    if len(attestations) != 1:
        return 'CONTRADICTOIRE' if attestations else 'INCONNUE', None
    etiquette, preuves = next(iter(attestations.items()))
    return etiquette, 'ENTOURAGE_ATTRIBUE' if 'ENTOURAGE_ATTRIBUE' in preuves else 'MENTION_EDITORIALE'


def textes_avant_course(cache, cle, observation, row):
    depart = instant(row['depart'])
    pmu = load(cache / 'avis_experts' / f'{cle}.json', {})
    source = pmu.get('sources', {}).get('pmu', {})
    cheval = source.get('chevaux', {}).get(str(row['numero']), {})
    capture = instant(source.get('capture_utc'))
    if (pmu.get('version') == 23 and f"{pmu.get('date')}_{pmu.get('course')}" == cle
            and capture and capture <= observation < depart and row.get('nom')
            and nom_normalise(cheval.get('nom')) == nom_normalise(row['nom'])
            and isinstance(cheval.get('commentaire'), str)):
        yield cheval['commentaire']
    avis = avis_geny(cache, cle, row['numero'], row, depart, observation)
    if texte := avis.get('avis_geny_synthetise'):
        yield texte


def intervenants(courses):
    sortis = defaultdict(list)
    for cle, course in courses.items():
        if course['discipline'] != 'TROT_ATTELE':
            continue
        for row in course['lignes']:
            entraineur = row['intervenants_pmu'].get('entraineur_score')
            if entraineur:
                sortis[entraineur].append((course['label'], instant(row['depart']), cle, row['y']))
    return sortis


def forme_ecurie(sortis, cle, observation):
    limite = observation - timedelta(days=30)
    precedents = [(c, y) for publication, depart, c, y in sortis
                  if c != cle and limite <= depart < publication < observation]
    if len(precedents) >= 5 and len({c for c, _ in precedents}) >= 2:
        # Même a priori fixe pour toutes les écuries, indépendant des résultats test.
        return (sum(y for _, y in precedents) + 1) / (len(precedents) + 4)
    return None


def facteurs(row, observation, sortis, rang, taille):
    f = row['features']
    risque = numeric(f.get('disqualifications_120j_documentees'))
    courses = numeric(f.get('courses_120j'))
    entraineur = row['intervenants_pmu'].get('entraineur_score')
    return {
        'parcours': numeric(f.get('geny_forme_parcours')),
        'forme_ecurie_30j': forme_ecurie(sortis.get(entraineur, ()), row['course'], observation),
        'risque_faute': risque / courses if risque is not None and courses and 0 <= risque <= courses else None,
        'engagement_lot': (taille - rang) / (taille - 1) if rang is not None and taille and 1 <= rang <= taille
                           and taille > 1 else None,
    }


def enrichir(cache, courses, sortis):
    couverture = Counter()
    lignes = []
    for cle, course in sorted(courses.items()):
        partants = course['lignes']
        # Reconstituer uniquement le rang dans le lot figé, à partir de ses gains capturés.
        rangs = rangs_gains({row['numero']: numeric(row['features'].get('gains_euros')) for row in partants})
        observation = course['observation']
        releves_zeturf = avis_zeturf.observations(cache, cle, instant(partants[0]['depart']), observation)
        for row in partants:
            avis = avis_zeturf.champs_partant(releves_zeturf, row['numero'], row.get('nom'))
            textes = (*textes_avant_course(cache, cle, observation, row),
                      *(avis[champ] for champ in (avis_zeturf.COMMENTAIRE, avis_zeturf.BRUIT) if champ in avis))
            etat, source = intention(textes)
            couverture[etat if textes else 'SANS_TEXTE_AVANT_RELEVE', source] += 1
            vals = facteurs(row, observation, sortis, rangs.get(row['numero']), len(partants))
            vals.update({champ: int(etat == cible) if source == 'ENTOURAGE_ATTRIBUE' else None
                         for champ, cible in (('objectif_annonce', 'OBJECTIF_COURSE'),
                                              ('transition_annoncee', 'TRANSITION'))})
            produits = {f'{a}__{b}': vals[a] * vals[b] if vals[a] is not None and vals[b] is not None else None
                        for a, b in INTERACTIONS}
            lignes.append({**row, 'features': {**row['features'], **vals, **produits}})
    return lignes, {f'{etat}|{source or "SANS_ATTRIBUTION"}': n for (etat, source), n in couverture.items()}


def etudier(cache, arrete, debut_test):
    courses, _ = cohortes(cache, arrete)
    atteles = {cle: c for cle, c in courses.items()
               if c['discipline'] == 'TROT_ATTELE' and normaliser_hippodrome(c['hippodrome']) == 'vincennes'}
    train, test = {}, {cle: c for cle, c in atteles.items() if c['jour'] >= debut_test}
    if not test:
        raise ValueError('Aucune course admissible sur la réserve demandée')
    coupe = min(c['observation'] for c in test.values())
    train = {cle: c for cle, c in atteles.items() if c['jour'] < debut_test and c['label'] < coupe}
    if not train:
        raise ValueError('Aucune course d’apprentissage antérieure à la réserve')
    sortis = intervenants(courses)
    a, intentions_a = enrichir(cache, train, sortis)
    t, intentions_t = enrichir(cache, test, sortis)
    champs = (*FACTEURS, *(f'{x}__{y}' for x, y in INTERACTIONS))
    support = {k: {'apprentissage': sum(r['features'].get(k) is not None for r in a),
                   'test': sum(r['features'].get(k) is not None for r in t),
                   'courses_non_nulles_apprentissage': len({r['course'] for r in a if r['features'].get(k)}),
                   'courses_non_nulles_test': len({r['course'] for r in t if r['features'].get(k)})} for k in champs}
    # Écarter à l'apprentissage les colonnes sans variation sur les valeurs documentées
    # ou isolées dans une ou deux courses. Aucun filtrage dicté par les résultats du test.
    actifs = {k for k in champs if support[k]['courses_non_nulles_apprentissage'] >= 3
              and len({r['features'][k] for r in a if r['features'].get(k) is not None}) >= 2}
    additifs = tuple(k for k in FACTEURS if k in actifs)
    interactions = tuple(k for k in champs if k in actifs and '__' in k
                         and all(parent in additifs for parent in k.split('__')))
    market = {}
    for cle, c in test.items():
        nums = {row['numero'] for row in c['lignes']}
        if classement := marche(cache, cle, c['observation'], nums):
            market[cle] = classement[:3]
    modes = {'reference': BASE, 'additif': (*BASE, *additifs),
             **({'interactions': (*BASE, *additifs, *interactions)} if interactions else {}),
             **{k: (*BASE, *additifs, k) for k in interactions}}
    selections = {'cotes': market}
    for nom, fields in modes.items():
        predict = ajuster(nom, fields, a, 'regression_logistique')
        selections[nom] = evaluate(t, predict(matrix(t, fields)))['selections']
    podiums = {cle: set(c['podium']) for cle, c in test.items()}
    hits = {m: {cle: len(podiums[cle].intersection(nums)) for cle, nums in choix.items()}
            for m, choix in selections.items()}
    return {
        'debut_test': debut_test, 'fin_test': max(c['jour'] for c in test.values()),
        'courses_train': len(train), 'courses_test': len(test), 'partants_train': len(a), 'partants_test': len(t),
        'fin_train': max(c['jour'] for c in train.values()),
        'dernier_label_apprentissage': max(c['label'] for c in train.values()).isoformat(),
        'premier_releve_test': coupe.isoformat(),
        'marches_apparies': len(market), 'intentions_train': intentions_a, 'intentions_test': intentions_t,
        'support': support, 'facteurs_actifs': additifs, 'interactions_actives': interactions,
        'resultats': {m: {**summary(scores),
                          'apparie_cotes': summary({c: h for c, h in scores.items() if c in market}),
                          'ecart_cotes': paired_interval(scores, hits['cotes']) if m != 'cotes' else None,
                          'ecart_additif': paired_interval(scores, hits['additif']) if m in
                          ('reference', 'interactions', *interactions) else None}
                      for m, scores in hits.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--arrete', type=datetime.fromisoformat, required=True)
    parser.add_argument('--debut-test', type=lambda value: datetime.fromisoformat(value).date().isoformat(),
                        required=True)
    args = parser.parse_args()
    if args.arrete.tzinfo is None:
        parser.error('--arrete doit inclure son fuseau')
    print(json.dumps(etudier(args.cache, args.arrete, args.debut_test), indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
