"""Cas synthétiques. Aucun accès réseau."""
from datetime import datetime, timezone
from urllib.error import HTTPError

import pytest

from experiments.avis_multisources import collecter as avis

DAY = '2026-12-03'
STAMP = datetime(2026, 12, 2, 20, tzinfo=timezone.utc)
COURSE = {'code': 'R1C1', 'nom': 'PRIX DU TEST', 'date': DAY,
          'depart': '2026-12-03T13:55:00+01:00'}
URL = f'https://www.zeturf.fr/fr/course-du-jour/{DAY}/R1C1-vincennes-prix-du-test'
HP = {'1': {'nom': 'ECLAIR', 'statut_np': 'PARTANT', 'ferrure': 'F'},
      '2': {'nom': 'SATURNE', 'statut_np': 'NON_PARTANT'}}


def html(header='R1 VINCENNES - C1 Prix du Test - 03/12/2026 13h55', name='Éclair'):
    root = avis.urlsplit(URL).path
    return f'''
    <span class="sticky-header__title">{header}</span>
    <table aria-label="Partants">
      <tr data-runner="1" data-partant="true">
        <td class="cheval"><a href="{root}/1/infos" class="horse-name"
          data-popup-name="Fiche Partant : {name}">{name}</a></td>
        <td><div role="tooltip" id="avis-entraineur-123_content">
          Plusieurs paramètres sont réunis pour envisager la victoire</div></td>
      </tr>
      <tr data-runner="2" data-partant="false">
        <td class="cheval"><a href="{root}/2/infos" class="horse-name"
          data-popup-name="Fiche Partant : Saturne">Saturne</a></td>
      </tr>
    </table>
    <div id="analyse-zeturf"><div class="pronostic">
      <strong>Saturne dans le titre uniquement<br></strong>
      <strong>Éclair</strong>, désormais déferré des quatre pieds, progresse au travail.
    </div></div>
    '''


def test_restrictions_robots():
    rules = '''User-agent: *
Disallow: /*/api/
Disallow: /fr/course-du-jour/
Allow: /fr/course-du-jour/2026-12-03/R1C1$
'''
    assert not avis.robots_allows(rules, '/fr/api/avis')
    assert not avis.robots_allows(rules, '/fr/course-du-jour/2026-12-03/R1C11')
    assert avis.robots_allows(rules, '/fr/course-du-jour/2026-12-03/R1C1')
    assert not avis.robots_allows('User-agent: *\nCrawl-delay: 15', '/fr')


def test_zeturf_provenance_nouveaute_et_divergence():
    entries, errors = avis.parser_zeturf(html(), URL, COURSE, HP)
    assert not errors
    assert list(entries) == ['1']
    rows, _, pmu = avis.evaluer('zeturf', COURSE, {'1': HP['1']}, {'chevaux': {}},
                               entries, errors, STAMP, URL, 'PAGE_LUE')
    badge, journalist = rows[0]['commentaires']
    assert pmu == 0
    assert not badge['valide']
    assert journalist['valide']
    assert journalist['signaux'] == ['ferrure', 'progression']
    assert journalist['signaux_candidats_nouveaux'] == ['progression']
    assert journalist['divergence_ferrure'] == {'champ': 'ferrure', 'source': 'D4', 'pmu': 'F'}
    assert rows[0]['publication_utc'] is None
    assert rows[0]['statut'] == 'VALIDE'


def test_zeturf_rejette_mauvaise_course_et_identite():
    with pytest.raises(ValueError, match='COURSE_ZETURF_NON_CORRESPONDANTE'):
        avis.parser_zeturf(html(header='R2 VINCENNES'), URL, COURSE, HP)
    entries, errors = avis.parser_zeturf(html(name='MERCURE'), URL, COURSE, HP)
    assert not entries
    assert errors == {'1': 1}


def test_geny_portee_date_course_numero_et_id(monkeypatch):
    record = {'numero': 1, 'cheval': {'nom': 'Éclair', 'id': 42},
              'commentaire': 'Sa préparation a été axée sur ce parcours.'}
    query = {'queryKey': ['course', 99, 'withPartants'], 'state': {'status': 'success', 'data': {
        'dateReunion': DAY, 'course': {'id': 99, 'participants': [record]}}}}
    history = {'commentaire': 'Cet avis historique ne concerne pas la course.'}
    monkeypatch.setattr(avis, 'documents', lambda _: [[history, query]])
    assert avis.parser_geny('', COURSE, HP, '99', {'1': {'id': 42}})[0] == {
        '1': [('auteur_non_atteste', record['commentaire'])]}
    entries, errors = avis.parser_geny('', COURSE, HP, '99', {'1': {'id': 43}})
    assert not entries and errors == {'1': 1}
    with pytest.raises(ValueError, match='SCHEMA_PARTANTS_GENY_NON_VERIFIE'):
        avis.parser_geny('', COURSE, HP, '100', {})


def test_refus_source_pas_de_relance(monkeypatch, tmp_path):
    client = avis.Public(lambda: None, tmp_path / 'pause.json')

    def blocked(req, timeout):
        raise HTTPError(req.full_url, 429, '', {'Retry-After': '3600'}, None)

    monkeypatch.setattr(client.opener, 'open', blocked)
    with pytest.raises(ValueError, match='HTTP_429'):
        client.page('geny', 'https://www.geny.com/course/99/partants-pronostics', 'R1C1')
    with pytest.raises(ValueError, match='SOURCE_ARRETEE_HTTP_429'):
        client.page('geny', 'https://www.geny.com/course/98/partants-pronostics', 'R1C2')
    assert len(client.events) == 1
    assert avis.load(tmp_path / 'pause.json')['http'] == 429


def test_apres_depart_refuse_avant_reseau(monkeypatch, tmp_path):
    stamp = datetime(2026, 12, 3, 14, tzinfo=timezone.utc)
    monkeypatch.setattr(avis, 'now', lambda: stamp)
    course = {**COURSE, 'hippodrome': 'VINCENNES', 'nombre_declares': 1}
    avis.save(tmp_path / 'sources_pmu' / f'programme_{DAY}.json',
              {'date_controle_utc': STAMP.isoformat(), 'inventaire_reunions': [course]})
    avis.save(tmp_path / 'partants_actuels' / f'{DAY}_R1C1.json',
              {'date': DAY, 'course': 'R1C1', 'capture_utc': STAMP.isoformat(),
               'source': 'PMU_API_PARTICIPANTS', 'chevaux': {'1': HP['1']}})
    monkeypatch.setattr(avis.Public, 'page', lambda *args: pytest.fail('Accès réseau après départ'))
    with pytest.raises(ValueError, match='PARTANTS_PMU_NON_VERIFIES_AVANT_DEPART'):
        avis.collecter(tmp_path, tmp_path / 'sortie.json', DAY, 1, [1], False)
