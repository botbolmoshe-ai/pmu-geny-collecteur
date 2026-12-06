"""Relire les avis Geny dans les archives W02, sans accès réseau."""
import argparse
from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path, PurePosixPath
import re
from zipfile import ZipFile

from .avis_geny import COLONNES, capturer, partants_engagement
from .echeances_production import lire
from .liaison_chevaux_v22 import nom_normalise

RESULTAT = re.compile(r'(?:historiques-incrementaux-[^/]+/)?resultats/incremental/[^/]+/\d+/resultat\.json')
ENGAGEMENT = re.compile(r'(\d{4}-\d{2}-\d{2})_R\d+C\d+')


@contextmanager
def ouvrir_archive(chemin):
    if chemin.is_dir():
        noms = {p.relative_to(chemin).as_posix() for p in chemin.rglob('*') if p.is_file()}

        def lire_fichier(nom):
            path = chemin / nom
            if path.stat().st_size > 10 * 1024 * 1024:
                raise ValueError(f'Fichier de diagnostic trop volumineux : {nom}')
            return path.read_text(encoding='utf-8')

        yield noms, lire_fichier
        return
    with ZipFile(chemin) as archive:
        def contenu(nom):
            if archive.getinfo(nom).file_size > 10 * 1024 * 1024:
                raise ValueError(f'Fichier de diagnostic trop volumineux : {nom}')
            return archive.read(nom).decode('utf-8')

        yield set(archive.namelist()), contenu


def rejouer(cache, chemins, jour=None, *, eligibles=None):
    bilan = Counter()
    for chemin in chemins:
        with ouvrir_archive(chemin) as (noms, contenu):
            for fichier in sorted(noms):
                if not RESULTAT.fullmatch(fichier):
                    continue
                parent = PurePosixPath(fichier).parent
                tache = str(parent / 'tache.json')
                if tache not in noms:
                    continue
                cheval = json.loads(contenu(tache))
                engagement = str(cheval.get('engagement') or '')
                date_course = ENGAGEMENT.fullmatch(engagement)
                if not date_course or (jour and jour != date_course[1]):
                    continue
                numero = str(cheval.get('numero') or '')
                if eligibles is not None and (engagement, numero) not in eligibles:
                    continue
                partants = (partants_engagement(cache, engagement) if eligibles is not None else
                            lire(cache / 'partants_actuels' / f'{engagement}.json').get('chevaux', {}))
                partant = partants.get(numero, {})
                nom = nom_normalise(partant.get('nom'))
                if (not nom or nom != nom_normalise(cheval.get('nom')) or partant.get('statut_np') == 'NON_PARTANT'
                        or (partant.get('id_pmu') and cheval.get('id_pmu')
                            and partant['id_pmu'] != cheval['id_pmu'])):
                    bilan['partants_non_concordants'] += 1
                    continue
                resultat = json.loads(contenu(fichier))
                ident = str((resultat.get('geny') or {}).get('id') or '')
                if not resultat.get('identite_verifiee') or not re.fullmatch(r'\d{4,15}', ident):
                    bilan['fiches_non_verifiees'] += 1
                    continue
                html = next((str(path / 'diagnostic_geny.html') for path in (parent / ident, parent)
                             if str(path / 'diagnostic_geny.html') in noms), None)
                historique = str(parent / ident / 'historique_geny.json')
                if not html:
                    bilan['diagnostics_absents'] += 1
                    continue
                if not resultat.get('url_fiche') and historique in noms:
                    resultat['url_fiche'] = json.loads(contenu(historique)).get('source_url')
                if capturer(cache, cheval, resultat, html=contenu(html)):
                    bilan['avis_ou_statuts_recuperes'] += 1
                else:
                    bilan['avis_absents_invalides_ou_deja_recuperes'] += 1
                if resultat.get('avis_geny_lu') == 'SOURCE_STRUCTUREE':
                    champs = resultat['avis_geny_champs']
                    if COLONNES[0] not in champs:
                        bilan['statuts_absents_source'] += 1
                    if COLONNES[1] not in champs:
                        bilan['commentaires_absents_source'] += 1
    return dict(bilan)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=Path('cache_pmu'))
    parser.add_argument('--date')
    parser.add_argument('--persister', action='store_true')
    parser.add_argument('archives', type=Path, nargs='+')
    args = parser.parse_args()
    if args.persister and not args.date:
        parser.error('--persister exige une date explicite')
    bilan = rejouer(args.cache, args.archives, args.date)
    if args.persister and any(bilan.values()):
        from .echeances_production import sauver
        from .historiques_incrementaux import QUEUE
        from .persistance_production import publier

        etat = lire(args.cache / QUEUE) or {'version': 1, 'chevaux': {}}
        etat['sync_kpi'] = 'A_REPRENDRE'
        sauver(args.cache / QUEUE, etat)
        publier(args.cache, chemins=('avis_geny', QUEUE), message='PMU : rejeu des avis Geny archivés')
    print('REJEU_AVIS_GENY ' + json.dumps(bilan, ensure_ascii=False))


if __name__ == '__main__':
    main()
