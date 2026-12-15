"""Lien stable entre partant PMU (course, numéro) et cheval Geny.

Le nom exact normalise est la cle logique d'identite, le numero de course sert
uniquement au rattachement du partant actuel. L'identifiant Geny stable peut
confirmer la correspondance et departager des homonymes.
"""
from __future__ import annotations
import re
import unicodedata
from pathlib import Path
from .ml_v19 import load

def nom_normalise(value):
    value=unicodedata.normalize('NFKD',str(value or '').upper())
    return ''.join(ch for ch in value if ch.isalnum() and not unicodedata.combining(ch))

def separer_pays_pmu(nom):
    countries = {'SWE': 'SE', 'ITY': 'IT', 'ITA': 'IT', 'DEN': 'DK',
                 'BEL': 'BE', 'GER': 'DE', 'NOR': 'NO'}
    suffix = re.fullmatch(r'(.+?)\s*\(([A-Z]{3})\)\s*', str(nom or ''), flags=re.I)
    country = countries.get(suffix[2].upper(), '') if suffix else ''
    return (suffix[1], country) if country else (nom, '')


def nom_geny_concordant(nom_pmu, fiche):
    """Les suffixes de pays PMU sont confirmés par la nationalité Geny."""
    expected = nom_normalise(nom_pmu)
    actual = nom_normalise(fiche.get('nom'))
    if not expected or not actual:
        return False
    if expected == actual:
        return True
    base, country = separer_pays_pmu(nom_pmu)
    return bool(country and country == fiche.get('nationalite_geny') and nom_normalise(base) == actual)


def _capture_geny(doc, observation):
    from .echeances_production import instant

    stamp = instant(doc.get('extrait_utc'))
    if (stamp and stamp <= observation
            and str(doc.get('source_url', '')).startswith(('https://www.geny.com/', 'https://geny.com/'))
            and isinstance(doc.get('performances'), list)
            and (doc.get('statut') == 'COMPLET'
                 or (doc.get('statut') in ('PARTIEL', 'PARTIEL_HISTORIQUE')
                     and doc.get('identite_verifiee') is True))):
        return stamp
    return None


def _historique_observe(cache, ident, complete, partial, observation):
    for doc in (complete, partial):
        if _capture_geny(doc, observation):
            return doc
    archives = []
    for path in (cache/'historiques_versions'/ident).glob('*.json'):
        doc = load(path, {}) or {}
        stamp = _capture_geny(doc, observation)
        if stamp:
            archives.append((stamp, doc))
    if not archives:
        return {}
    latest = max(stamp for stamp, _ in archives)
    captures = [doc for stamp, doc in archives if stamp == latest]
    return captures[0] if all(doc == captures[0] for doc in captures) else {}


def etablir(cache, course, participants=None, *, index=None, observation=None, secours_pmu=False):
    from collections import Counter
    from .identites_chevaux import IndexGeny
    from .historiques_incrementaux import course_geny_connue

    cache = Path(cache)
    index = IndexGeny(cache) if index is None else index
    names = {}
    for h in participants or []:
        if not isinstance(h, dict):
            continue
        number = h.get('numero', h.get('numPmu'))
        if number is not None:
            names[str(number)] = h.get('nom', h.get('nomCheval', ''))
    ages = {str(h.get('numero', h.get('numPmu'))): str(h.get('age_ans', h.get('age', '')))
            for h in participants or [] if isinstance(h, dict)}
    ids_pmu = {str(h.get('numero', h.get('numPmu'))): h.get('id_pmu')
               for h in participants or [] if isinstance(h, dict)}
    counts = Counter(nom_normalise(name) for name in names.values())
    cid = course_geny_connue(cache, f"{course['date']}_{course['code']}", observation=observation)
    if cid:
        manifest = load(cache/'manifestes'/f'{cid}.json', {}) or {}
        for block in manifest.get('courses', []):
            if block.get('course_id') != cid:
                continue
            for h in block.get('partants', []):
                ident = str(h.get('id', ''))
                if ident in index.noms.get(nom_normalise(h.get('nom')), {}):
                    index.contextes[(nom_normalise(h['nom']), cid, str(h.get('numero', '')))].add(ident)
    matches = {}
    for number, name in names.items():
        age = ages[number]
        year = int(course['date'][:4]) - int(age) if age.isdigit() else None
        link, method = index.resoudre(name, cid, number, nom_repris=counts[nom_normalise(name)] > 1, annee=year, id_pmu=ids_pmu.get(number))
        ident = link.get('id', '')
        doc = {}
        if ident:
            doc = load(cache/'historiques'/ident/'historique_geny.json', {}) or {}
            if observation is not None:
                partial = load(cache/'historiques_partiels'/ident/'historique_geny.json', {}) or {}
                doc = _historique_observe(cache, ident, doc, partial, observation)
            elif doc.get('statut') != 'COMPLET':
                partial = load(cache/'historiques_partiels'/ident/'historique_geny.json', {}) or {}
                if partial.get('identite_verifiee') is True:
                    doc = partial
            if (doc.get('statut') not in ('COMPLET', 'PARTIEL', 'PARTIEL_HISTORIQUE')
                    or not isinstance(doc.get('performances'), list)):
                doc = {}
        matches[number] = {'cheval_id': ident, 'historique': doc, 'methode': method}
    if secours_pmu and observation:
        from .sorties_pmu import conditions, contexte_sortie, performances_officielles

        identites_pmu = {number: (ids_pmu[number], nom_normalise(name))
                         for number, name in names.items() if ids_pmu[number]}
        if identites_pmu:
            pmu = performances_officielles(cache, set(identites_pmu.values()), observation)
            for number, identite in identites_pmu.items():
                lignes = pmu.get(identite)
                if not lignes:
                    continue
                lien = matches[number]
                geny = lien['historique'].get('performances', [])
                if not geny:
                    lien['historique_pmu'] = {'performances': lignes}
                    continue
                # Une sortie Geny conserve ses détails (chrono, ferrure, driver).
                deja_presentes = {(contexte_sortie(row), conditions(row)) for row in geny}
                ajouts = []
                for row in lignes:
                    cle = (contexte_sortie(row), conditions(row))
                    if cle not in deja_presentes:
                        ajouts.append(row)
                        deja_presentes.add(cle)
                if ajouts:
                    performances = sorted([*geny, *ajouts], key=lambda row: row.get('date') or '', reverse=True)
                    lien['historique'] = {**lien['historique'], 'performances': performances}
    return matches
