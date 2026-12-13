"""Audit hors réseau des confirmations PMU–Geny issues des captures conservées."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from .sorties_pmu import (REPRISE_ARCHIVES, candidats, charger, chemin_preuve, ecrire,
                         instant, lire, nom_geny_concordant, rapprocher_geny)


def rejouer(cache, *, appliquer=False):
    sorties = list(charger(cache))
    par_identifiant = defaultdict(list)
    for sortie in sorties:
        par_identifiant[sortie['id_geny']].append(sortie)
    statuts = {}
    a_confirmer = {}
    lots = []
    for ident, groupe in par_identifiant.items():
        if not re.fullmatch(r'\d+', ident):
            continue
        captures = [lire(cache / dossier / ident / 'historique_geny.json')
                    for dossier in ('historiques', 'historiques_partiels')]
        captures = [doc for doc in captures
                    if instant(doc.get('extrait_utc')) and isinstance(doc.get('performances'), list)
                    and re.fullmatch(rf'https://www\.geny\.com/cheval/{ident}(?:-[^/?#]+)?/?',
                                     doc.get('source_url') or '')]
        doc = max(captures, key=lambda x: instant(x['extrait_utc']), default=None)
        for sortie in groupe:
            cle = sortie['cle']
            preuve = next((p for p in reversed(lire(chemin_preuve(cache, sortie)).get('observations', []))
                           if p.get('cle_sortie_pmu') == cle), {})
            if preuve and not preuve.get('motif'):
                statuts[cle] = 'Déjà confirmé'
            elif sortie.get('methode_identite') not in ('ID_PMU_VERIFIE', 'NOM_EXACT_ET_ID_GENY_CONFIRME'):
                statuts[cle] = 'Identité à vérifier'
            elif not doc:
                statuts[cle] = 'Capture Geny indisponible'
            elif not instant(sortie.get('depart')) or instant(doc['extrait_utc']) <= instant(sortie['depart']):
                statuts[cle] = 'Capture antérieure à la course'
            elif not candidats(sortie, doc['performances']):
                statuts[cle] = preuve.get('motif') or 'Sortie absente de la dernière capture'
            else:
                statuts[cle] = preuve.get('motif') or 'Correspondance non confirmée'
        eligibles = [s for s in groupe if s.get('methode_identite') in
                     ('ID_PMU_VERIFIE', 'NOM_EXACT_ET_ID_GENY_CONFIRME')]
        if not doc or len(eligibles) != len(groupe):
            continue
        cheval = {'nom': doc.get('nom') or eligibles[0]['nom']}
        if any(not nom_geny_concordant(s['nom'], cheval) for s in groupe):
            continue
        cles = rapprocher_geny(cache, groupe, cheval, doc, confirmations_seules=True, ecriture=False)
        if cles:
            a_confirmer.update({s['cle']: s['nom'] for s in groupe if s['cle'] in cles})
            lots.append((groupe, cheval, doc))
    for sortie in sorties:
        statuts.setdefault(sortie['cle'], 'Identité à vérifier')
    for cle in a_confirmer:
        statuts[cle] = 'Confirmable sur les captures'
    if appliquer and a_confirmer:
        # Cette file est relue par le prochain passage GLOBAL W01.
        file = cache / REPRISE_ARCHIVES
        attente = lire(file)
        for cle in a_confirmer:
            course = cle.split('|', 2)[1]
            attente[course] = sorted(set(attente.get(course, [])) | {cle})
        ecrire(file, attente)
        for groupe, cheval, doc in lots:
            rapprocher_geny(cache, groupe, cheval, doc, confirmations_seules=True)
    return {'sorties': len(sorties), 'statuts': dict(Counter(statuts.values())),
            'confirmations': a_confirmer, 'applique': appliquer}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--appliquer', action='store_true')
    args = parser.parse_args()
    print(json.dumps(rejouer(args.cache, appliquer=args.appliquer), ensure_ascii=False))
