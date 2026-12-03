"""Relire les avis Geny dans les archives W02, sans accès réseau."""
import argparse
from collections import Counter
import json
from pathlib import Path, PurePosixPath
import re
from zipfile import ZipFile

from .avis_geny import capturer
from .echeances_production import lire
from .liaison_chevaux_v22 import nom_normalise

RESULTAT = re.compile(r'resultats/incremental/[^/]+/\d+/resultat\.json')
ENGAGEMENT = re.compile(r'(\d{4}-\d{2}-\d{2})_R\d+C\d+')


def rejouer(cache, chemins, jour=None):
    bilan = Counter()
    for chemin in chemins:
        with ZipFile(chemin) as archive:
            noms = set(archive.namelist())

            def contenu(nom):
                if archive.getinfo(nom).file_size > 10 * 1024 * 1024:
                    raise ValueError(f'Fichier de diagnostic trop volumineux : {nom}')
                return archive.read(nom).decode('utf-8')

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
                partant = lire(cache / 'partants_actuels' / f'{engagement}.json').get('chevaux', {}).get(numero, {})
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
                html = str(parent / ident / 'diagnostic_geny.html')
                historique = str(parent / ident / 'historique_geny.json')
                if html not in noms:
                    bilan['diagnostics_absents'] += 1
                    continue
                if not resultat.get('url_fiche') and historique in noms:
                    resultat['url_fiche'] = json.loads(contenu(historique)).get('source_url')
                if capturer(cache, cheval, resultat, html=contenu(html)):
                    bilan['avis_ou_statuts_recuperes'] += 1
                else:
                    bilan['avis_absents_invalides_ou_deja_recuperes'] += 1
    return dict(bilan)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=Path('cache_pmu'))
    parser.add_argument('--date')
    parser.add_argument('archives', type=Path, nargs='+')
    args = parser.parse_args()
    print(json.dumps(rejouer(args.cache, args.archives, args.date), ensure_ascii=False))


if __name__ == '__main__':
    main()
