"""Relire le registre et ses parcours Streamlit pour le bilan de la veille."""
import os
from datetime import datetime, timezone
from pathlib import Path

from pmu_geny.echeances_production import lire, reunions_du_jour, sauver
from pmu_geny.rapprochement_reunions import rapprochement_termine
from pmu_geny.moteur_sheets import SynchroniseurSheets
from pmu_geny.retrospective_production import fichier
from pmu_geny.sync_google_sheets import SHEET_TABS, verifier_rapprochements_sheets


def controler_registre(engine, jour):
    courses, historique, resultats = SHEET_TABS
    tables = engine.metadata()
    rows = [row for row in engine.lire_courses(tables) if row.get('date_course') == jour]
    keys = [(row.get('rncn'), str(row.get('numero') or '')) for row in rows]
    if not all(code and numero for code, numero in keys) or len(keys) != len(set(keys)):
        raise ValueError('CLES_PARTANTS_MANQUANTES_OU_DUPLIQUEES')
    archives = set()
    for reunion in reunions_du_jour(engine.cache, jour):
        key = reunion['reunion']
        record = lire(engine.cache/'rapprochements'/f'{key}.json')
        if not rapprochement_termine(key, record, reunion['courses']):
            raise ValueError(f'RAPPROCHEMENT_ATTENDU_NON_CERTIFIE:{key}')
        archives.add(key)
    scope = {key: row for key, row in engine.source()[resultats].items() if row.get('reunion_pmu') in archives}
    if verifier_rapprochements_sheets(engine, resultats, archives, scope) != archives:
        raise ValueError('RAPPROCHEMENTS_NON_RELUS')
    attendus = set()
    for path in (engine.cache/'partants_actuels').glob(f'{jour}_R*C*.json'):
        code = path.stem.split('_', 1)[1]
        attendus.update((code, str(numero)) for numero in lire(path).get('chevaux', {}))
    if not attendus or not attendus <= set(keys):
        raise ValueError('PARTANTS_ARCHIVES_NON_RELUS')
    performances = engine._lire_historique_courant(tables[historique])
    return {'partants_relus': len(keys), 'partants_archives': len(attendus), 'resultats_relus': len(scope),
            'performances_relues': len(performances), 'ferrures_absentes': sum(not row.get('ferrure') for row in rows)}


def main():
    from scripts.valider_streamlit_registre import main as valider_streamlit

    cache = Path('cache_pmu')
    jour = os.environ['PMU_DATE_BILAN']
    path = cache/fichier(jour)
    bilan = lire(path)
    preuve = {'run': os.environ['GITHUB_RUN_ID'], 'lecture_utc': datetime.now(timezone.utc).isoformat(),
              'sheets': False, 'streamlit': False, 'integrite': False}
    try:
        engine = SynchroniseurSheets(cache, os.environ['GOOGLE_SHEETS_ID'])
        try:
            preuve.update(controler_registre(engine, jour), sheets=True, integrite=True)
        finally:
            engine.fermer()
        valider_streamlit()
        preuve['streamlit'] = True
    finally:
        bilan['verification_vues'] = preuve
        sauver(path, bilan)


if __name__ == '__main__':
    main()
