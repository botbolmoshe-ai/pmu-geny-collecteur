"""Publication ciblée des seuls avis admissibles déjà sauvegardés."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

from . import avis_geny, avis_zeturf
from .avis_futurs import avis_ouvert, fenetre_avis, jour_confirme_sans_course, soiree_zeturf_apres_courses
from .echeances_production import PARIS, instant, lire, selection_predictive, profil_preparation_disponible
from .liaison_chevaux_v22 import nom_normalise
from .publier_avis_geny import CLE, NUMERO, CHEVAL, STATUT, AVIS, ONGLET, lire_plages, valide
from .sync_google_sheets import colname, course_key

ZE = tuple(avis_zeturf.LIBELLES.values())
GENY = (STATUT, AVIS)

def courses_admissibles(cache, now, source=None):
    courses = fenetre_avis(cache, now)[1]
    if jour_confirme_sans_course(cache, now) or (source == 'zeturf' and soiree_zeturf_apres_courses(cache, now)):
        jour = (now.astimezone(PARIS).date() + timedelta(days=1)).isoformat()
        doc = lire(cache / 'sources_pmu' / f'programme_{jour}.json')
        stamp = instant(doc.get('date_controle_utc'))
        if stamp and stamp <= now:
            courses += [dict(c, date=jour) for c in selection_predictive(doc).values()
                        if c.get('date') == jour and c.get('discipline') in ('TROT_MONTE','TROT_ATTELE')]
    return [c for c in courses if avis_ouvert(cache, c, now)
            and profil_preparation_disponible(cache, c['date'], c, now)]

def candidats(cache, source, now):
    rows = {}
    for c in courses_admissibles(cache, now, source):
        engagement = c['date'] + '_' + c['code']
        depart = instant(c['depart'])
        releves = avis_zeturf.observations(cache, engagement, depart, now) if source == 'zeturf' else {}
        for n, p in lire(cache / 'partants_actuels' / f'{engagement}.json').get('chevaux', {}).items():
            if p.get('statut_np') != 'PARTANT' or not nom_normalise(p.get('nom')):
                continue
            if source == 'geny':
                champs = avis_geny.champs_sheet(cache, engagement, n, p, depart, now)
                valeurs = {col: champs[k] for col,k in zip(GENY,avis_geny.COLONNES)
                           if k in champs and valide(col,champs[k])}
            else:
                champs = avis_zeturf.champs_partant(releves, n, p['nom'])
                valeurs = {v: champs[k] for k,v in avis_zeturf.LIBELLES.items() if champs.get(k)}
            if valeurs:
                rows[(course_key(c['date'],c['hippodrome'],c['code']),str(n))] = (p['nom'], valeurs)
    return rows

def planifier(positions, cellules, rows, source):
    def lu(col, i):
        v = cellules[col]
        return v[i][0] if i < len(v) and v[i] else ''
    keys = [(str(lu(CLE,i)),str(lu(NUMERO,i))) for i in range(len(cellules[CLE]))]
    counts = Counter(keys)
    indexes = {k:i for i,k in enumerate(keys) if counts[k] == 1}
    changes = []
    skipped = 0
    for key,(nom, fields) in rows.items():
        i = indexes.get(key)
        if i is None or nom_normalise(nom) != nom_normalise(lu(CHEVAL,i)):
            skipped += 1
            continue
        complement_preuve = False
        if source == 'zeturf':
            # Ne jamais donner une nouvelle provenance à un texte différent.
            if any(lu(col,i) and lu(col,i) != fields.get(col) for col in ZE[:2]):
                skipped += 1
                continue
            # Provenance complète et texte doivent rester cohérents.
            preuve = lu(ZE[2], i)
            future = fields.get(ZE[2], '')
            if preuve and preuve != future:
                # Le nouveau relevé atteste exactement l'ancien texte
                # (vérifié ci-dessus) ET le champ jusque-là vide. Publier
                # les deux champs et leur preuve cohérente en même temps.
                complement_preuve = bool(future and all(fields.get(col) for col in ZE[:2])
                                         and bool(lu(ZE[0], i)) != bool(lu(ZE[1], i)))
                if not complement_preuve:
                    skipped += 1
                    continue
        for col,val in fields.items():
            present = lu(col,i)
            if (valide(col,present) if source == 'geny' else bool(present)) and not (
                    source == 'zeturf' and col == ZE[2] and complement_preuve):
                continue
            if val != present:
                changes.append({'range':f"'{ONGLET}'!{positions[col]}{i+2}",'values':[[val]]})
    return changes,skipped

def publier(engine, cache, source, clock):
    rows = candidats(cache, source, clock())
    if not rows:
        return 0,0
    [header] = lire_plages(engine,[f"'{ONGLET}'!1:1"])
    entetes = header[0] if header else []
    cols = (CLE,NUMERO,CHEVAL,*(GENY if source=='geny' else ZE))
    positions = {}
    for col in cols:
        if entetes.count(col) != 1:
            raise ValueError(f'Colonne absente ou ambiguë : {col}')
        positions[col] = colname(entetes.index(col)+1)
    cellules = dict(zip(cols,lire_plages(engine,[f"'{ONGLET}'!{x}2:{x}" for x in positions.values()])))
    # Revalider H2 après la lecture ; aucun avis publié après calcul final.
    rows = candidats(cache,source,clock())
    changes,skipped = planifier(positions,cellules,rows,source)
    if changes:
        [nouveau] = lire_plages(engine,[f"'{ONGLET}'!1:1"])
        if not nouveau or nouveau[0] != entetes:
            raise ValueError('Colonnes déplacées')
        # Dernière revalidation après la lecture d'en-tête : si H2 est
        # atteint pendant les lectures Sheets, aucune écriture du lot.
        rows = candidats(cache,source,clock())
        changes,skipped = planifier(positions,cellules,rows,source)
        if not changes:
            return 0,skipped
        # Un seul lot atomique ; source et textes ZEturf restent ensemble.
        engine.check(engine.session.post(engine.base+'/values:batchUpdate',
                     json={'valueInputOption':'RAW','data':changes},timeout=30))
        if lire_plages(engine,[item['range'] for item in changes]) != [item['values'] for item in changes]:
            raise RuntimeError('Avis ciblés non confirmés')
    return len(changes),skipped

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', choices=['geny','zeturf'])
    source = parser.parse_args().source
    if source=='zeturf' and os.getenv('ZETURF_COLLECTE_AUTORISEE') != 'true':
        return
    from .moteur_sheets import SynchroniseurSheets,verrou_local
    cache = Path('cache_pmu')
    engine = SynchroniseurSheets(cache,os.environ['GOOGLE_SHEETS_ID'])
    try:
        with verrou_local(engine.spreadsheet):
            cellules,attente = publier(engine,cache,source,lambda:datetime.now(timezone.utc))
    finally:
        engine.fermer()
    print(f'AVIS_CIBLES {source} cellules_confirmees={cellules} partants_ignores={attente}',flush=True)

if __name__ == '__main__':
    main()
