"""Deux passages autonomes bornés. Aucun accès aux files historiques ni à Sheets."""
import argparse
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import time

from . import avis_geny, collecte_zeturf, geny_public
from .echeances_production import PARIS, course_annulee, instant, inventaire_pmu, lire, sauver
from .liaison_chevaux_v22 import nom_geny_concordant

ETAT = 'orchestration/avis_geny_futurs.json'


def programme(cache, now):
    jour = now.astimezone(PARIS).date().isoformat()
    doc = lire(cache / 'sources_pmu' / f'programme_{jour}.json')
    courses = {c['code']: c for c in [*inventaire_pmu(doc), *doc.get('programme', [])]}
    for c in sorted(courses.values(), key=lambda c: c.get('depart') or ''):
        depart = instant(c.get('depart'))
        if (depart and now < depart <= now + timedelta(hours=3)
                and depart.astimezone(PARIS).date().isoformat() == jour and not course_annulee(c)
                and c.get('discipline') in ('TROT_MONTE', 'TROT_ATTELE')):
            yield dict(c, date=jour)


def geny(cache, courses, clock, fetch=geny_public.charger, sleep=time.sleep):
    # Une seule lecture du répertoire, puis au plus huit fiches avant départ.
    path = cache / ETAT
    state = lire(path)
    now = clock()
    courses = [c for c in courses if (instant(c.get('depart')) or now) > now]
    if not courses or (instant(state.get('pause')) or now) > now:
        return
    jour = courses[0]['date']
    if state.get('jour') != jour:
        state = {'jour': jour, 'essais': {}}
    essais = state['essais']

    def lire_page(route):
        html, meta = fetch(route)
        if not html:
            fin = clock()
            reprise = fin + timedelta(minutes=60 if meta.get('refus') else 15)
            state.update(pause=max(reprise, instant(meta.get('reprise_au_plus_tot_utc')) or fin).isoformat(),
                         motif=meta['statut'])
            sauver(path, state)
            print('::warning::Avis Geny différés', meta['statut'])
        return html

    # L'index historique est facultatif. Une panne de W02 ne bloque pas les avis.
    index = lire(cache / geny_public.DOSSIER / f'{jour}.json')
    stamp = instant(index.get('capture'))
    frais = stamp and timedelta(0) <= now - stamp < timedelta(hours=2)
    if not frais:
        html = lire_page('chevaux/' + jour)
        if not html:
            return
        index = {'liens': geny_public.repertoire(html, jour)}
        sleep(10)
    candidats = []
    for c in courses:
        engagement = jour + '_' + c['code']
        depart = instant(c['depart'])
        cle = geny_public.cle_course(c['hippodrome'], int(c['code'].split('C')[1]),
                                     depart.astimezone(PARIS).strftime('%H:%M:%S'))
        liens = index.get('liens', {}).get(cle, {})
        for numero, p in lire(cache / 'partants_actuels' / f'{engagement}.json').get('chevaux', {}).items():
            fiche = liens.get(numero)
            if not fiche or p.get('statut_np') != 'PARTANT' or not nom_geny_concordant(p['nom'], fiche):
                continue
            key = engagement + '_' + numero
            precedent = essais.get(key, {})
            if precedent.get('termine') or (instant(precedent.get('reprise')) or now) > now:
                continue
            candidats.append((bool(precedent), depart, key, engagement, numero, p, fiche, c))
    for i, (_, depart, key, engagement, numero, p, fiche, c) in enumerate(sorted(candidats)[:8]):
        if i:
            sleep(10)
        if clock() >= depart:
            continue
        url = fiche['url_geny']
        html = lire_page(url.split('.com/', 1)[1])
        fin = clock()
        if not html:
            return
        if fin >= depart:
            continue
        valeurs = avis_geny.extraire_fiche_structuree(
            html, identifiant=fiche['id'], course_id=fiche['course'], jour=jour,
            hippodrome=c['hippodrome'], numero=numero, nom=p['nom'])
        if valeurs is not None:
            avis_geny.enregistrer(cache, engagement, numero, p, valeurs, url, fin, structure=True)
        essais[key] = dict(termine=bool(valeurs and len(valeurs) == 2),
                           reprise=(fin + timedelta(hours=1)).isoformat())
        sauver(path, state)
        print('AVIS_GENY', key, len(valeurs or {}))


def zeturf(cache, courses, clock, publier, sleep=time.sleep):
    total = 0
    for course in courses:
        if total >= 6:
            break
        if total:
            sleep(5)
        statut = collecte_zeturf.collecter(cache, course, clock, publier=publier)
        print('ZETURF', course['code'], statut)
        if statut.split()[0] in {'SOURCE_EN_PAUSE', 'HTTP_403', 'HTTP_429'}:
            break
        if statut not in {'DEJA_RELEVE', 'HORS_PERIMETRE'}:
            total += 1


def main():
    from .persistance_production import publier
    parser = argparse.ArgumentParser()
    parser.add_argument('source', choices=['geny', 'zeturf'])
    source = parser.parse_args().source
    cache = Path('cache_pmu')
    def clock():
        return datetime.now(timezone.utc)
    courses = list(programme(cache, clock()))
    print('AVIS_AVANT_DEPART', source, 'courses_eligibles', len(courses), flush=True)
    if not courses:
        return
    if source == 'geny':
        geny(cache, courses, clock)
        chemins = (ETAT, avis_geny.DOSSIER)
    else:
        actif = os.getenv('ZETURF_COLLECTE_AUTORISEE') == 'true'
        if not actif and os.getenv('ZETURF_PILOTE_ACTIF') != 'true':
            return
        zeturf(cache, courses, clock, actif)
        chemins = (collecte_zeturf.ETAT, collecte_zeturf.DOSSIER)
    publier(cache, chemins=chemins, message='Avis avant départ : ' + source)


if __name__ == '__main__':
    main()
