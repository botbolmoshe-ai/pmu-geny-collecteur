"""Vérifier les parcours de l'interface Streamlit sur le registre réel, en lecture seule."""
from datetime import date
import json
import os
from pathlib import Path

from streamlit.testing.v1 import AppTest


def main():
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'dashboard' / 'app.py'), default_timeout=90)
    app.secrets['app_password'] = 'test-interne-github-actions'
    app.secrets['google_service_account'] = json.loads(os.environ['GOOGLE_SHEETS_SERVICE_ACCOUNT_JSON'])
    app.secrets['spreadsheet_id'] = os.environ['GOOGLE_SHEETS_ID']
    app.session_state.authenticated = True
    app.run()
    if app.exception or app.error or not app.radio:
        raise RuntimeError('Échec de lecture du registre Streamlit')
    if cible := os.getenv('PMU_DATE_STREAMLIT'):
        preuve = json.loads(Path('resultats/synchronisation/preuves_top3.json').read_text(encoding='utf-8'))
        attendues = set(preuve['preparation_j1']['codes_relus'])
        app.radio[0].set_value('Courses').run()
        app.date_input[0].set_value(date.fromisoformat(cible)).run()
        affichees = {item.label.split(' · ', 1)[0] for item in app.expander}
        if app.exception or app.error or not attendues or affichees != attendues:
            raise RuntimeError(f'STREAMLIT_J1 {cible} attendues={sorted(attendues)} affichées={sorted(affichees)}')
        print(f'STREAMLIT_J1_VERIFIE date={cible} courses={len(affichees)}')
        return
    for page in ('Courses', 'Résultats', 'Performance', 'Qualité'):
        app.radio[0].set_value(page).run()
        if app.exception or app.error:
            raise RuntimeError(f'Échec de rendu Streamlit : {page}')
    for mode in ('Registre actuel', 'Relevés historiques'):
        app.selectbox(key='quality_mode').set_value(mode).run()
        if app.exception or app.error:
            raise RuntimeError(f'Échec de rendu Streamlit : {mode}')
    print('STREAMLIT_REGISTRE_REEL_VERIFIE=1')


if __name__ == '__main__':
    main()
