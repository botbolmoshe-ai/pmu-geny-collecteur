from datetime import date

from pmu_geny.sync_tandem import TAB, TITRES, actualiser, chevaux_cibles, comparer


def sortie(jour, rang, driver, discipline='Attelé', ident='17'):
    return [ident, 'Jolly', jour, 'Vincennes', discipline, 2700, rang] + [''] * 9 + [driver]


def historique():
    return [sortie(f'2026-04-0{i}', rang, driver)
            for i, (rang, driver) in enumerate([(1, 'M. Mottier'), (1, 'M. Mottier'),
                (2, 'M. Mottier'), (4, 'J. Martin'), (4, 'J. Martin'), (5, 'J. Martin')], 1)]


def test_identite_et_discipline_sportive():
    partant = {'_id_geny_correspondance': '17', 'cheval': 'Jolly',
               'date_course': '2026-12-22', 'discipline': 'TROT_ATTELE', 'non_partant': 'PARTANT'}
    cibles = chevaux_cibles([partant, {**partant, '_id_geny_correspondance': '17x'},
                             {**partant, 'discipline': 'TROT_MONTE', 'non_partant': 'NON_PARTANT'}])
    assert cibles == {('17', 'Attelé'): (date(2026, 12, 22), 'Jolly')}


def test_preuve_comparatif_sans_fuite_ni_doublon():
    lignes = historique()
    lignes += [lignes[0], sortie('2026-04-07', 1, 'J. Martin'),
               sortie('2026-04-08', 1, 'J. Martin')]
    victoire, podium = comparer(lignes, date(2026, 4, 7))
    assert victoire.startswith('M. Mottier : 2/3 (66,7 %) · reste 0/3')
    assert podium.startswith('M. Mottier : 3/3 (100 %) · reste 0/3')


def test_pas_de_signal_invente_sans_driver_ou_en_conflit():
    lignes = historique()
    assert comparer(lignes + [sortie('2026-04-07', 1, 'Mottier')], date(2026, 5, 1)) is None
    assert comparer(lignes + [sortie('2026-04-02', 3, 'J. Martin')], date(2026, 5, 1)) is None


class Moteur:
    base = 'sheets'

    def __init__(self):
        self.session = self
        self.postes = []
        self.manuel = ['Valeur manuelle, à conserver', 'Discipline hors cible']
        self.courant = ['', '']

    def check(self, valeur):
        return valeur

    def get(self, url, params, timeout):
        if url.endswith('B5:C'):
            return {'values': [['ID historique', 'Discipline'], ['17', 'Attelé'], ['17', 'Monté']]}
        if url.endswith('W5:X'):
            return {'values': [TITRES, self.courant, self.manuel]}
        if url.endswith('A1:A'):
            return {'values': [['identifiant_cheval']] + [['17']] * 6 + [['19']]}
        assert url.endswith('values:batchGet')
        assert params == [('valueRenderOption', 'UNFORMATTED_VALUE'),
                          ('ranges', "'Historique chevaux'!A1:Q1"),
                          ('ranges', "'Historique chevaux'!A2:Q7")]
        entetes = ['identifiant_cheval', 'cheval', 'date_course_historique', 'hippodrome',
                   'discipline', 'distance_m', 'classement'] + [''] * 9 + ['Geny · Driver / Jockey']
        return {'valueRanges': [{'values': [entetes]}, {'values': historique()}]}

    def post(self, url, json, timeout):
        assert url.endswith('values:batchUpdate')
        self.postes.append(json)
        for ent in json['data']:
            assert ent['range'] in (f"'{TAB}'!W6", f"'{TAB}'!X6")
            self.courant['WX'.index(ent['range'][-2])] = ent['values'][0][0]
        return {}


def test_ne_touche_que_WX_de_lidentite_et_ne_reecrit_pas():
    moteur = Moteur()
    cible = {('17', 'Attelé'): (date(2026, 12, 22), 'Jolly')}
    assert actualiser(moteur, cible) == 2
    assert actualiser(moteur, cible) == 0
    assert len(moteur.postes) == 1
    assert moteur.manuel == ['Valeur manuelle, à conserver', 'Discipline hors cible']


def test_ligne_ambigue_non_modifiee():
    moteur = Moteur()
    moteur.get = lambda *a, **k: {'values': [['ID historique', 'Discipline'], ['17', 'Attelé'], ['17', 'Attelé']]}
    assert actualiser(moteur, {('17', 'Attelé'): (date(2026, 12, 22), 'Jolly')}) == 0
    assert not moteur.postes


def test_ajoute_la_cle_nouvelle_sans_ecraser_les_autres_champs():
    moteur = Moteur()
    get = moteur.get
    moteur.get = lambda url, params, timeout: (
        {'values': [['ID historique', 'Discipline']]}
        if url.endswith('B5:C') else get(url, params, timeout))
    moteur.metadata = lambda: {TAB: {'sheetId': 812026220}}
    moteur.post = lambda url, json, timeout: moteur.postes.append((url, json)) or {}
    cible = {('17', 'Attelé'): (date(2026, 12, 22), 'Jolly')}
    assert actualiser(moteur, cible) == 2
    url, payload = moteur.postes[0]
    assert url.endswith(':batchUpdate')
    requete = payload['requests'][0]['appendCells']
    assert requete['sheetId'] == 812026220
    cellules = requete['rows'][0]['values']
    assert cellules[:3] == [{'userEnteredValue': {'stringValue': x}}
                            for x in ('Jolly', '17', 'Attelé')]
    assert cellules[3:22] == [{}] * 19
    assert len(cellules) == 24


def test_nouvelle_course_seulement_relecture_et_reprise_sur_echec():
    from pathlib import Path
    from unittest.mock import patch
    from pmu_geny import echeances_production, sync_tandem

    moteur = Moteur()
    moteur.cache = Path('cache')
    capture = {}
    base = {'_id_geny_correspondance': '17', 'cheval': 'Jolly', 'rncn': 'R1C1',
            'date_course': '2026-12-22', 'discipline': 'TROT_ATTELE', 'non_partant': 'PARTANT'}
    jour = date(2026, 12, 21)
    with (patch.object(echeances_production, 'lire', side_effect=lambda _: dict(capture)),
          patch.object(echeances_production, 'sauver', side_effect=lambda _, data: capture.update(data)),
          patch.object(sync_tandem, 'actualiser', side_effect=[2, RuntimeError('Sheets'), 1]) as projection):
        assert sync_tandem.actualiser_nouvelles_courses(moteur, [base], jour) == 2
        # H4/H3/H2 d'une même course, capture plus récente mais engagement identique.
        assert sync_tandem.actualiser_nouvelles_courses(
            moteur, [{**base, 'actuel_maj_utc': '2026-12-22T11:53:00Z'}], jour) == 0
        assert projection.call_count == 1
        nouveau = {**base, 'rncn': 'R1C2'}
        try:
            sync_tandem.actualiser_nouvelles_courses(moteur, [nouveau], jour)
        except RuntimeError:
            pass
        else:
            raise AssertionError("l'échec doit laisser la course à reprendre")
        assert list(capture) == ['2026-12-22|R1C1|17|Attelé']
        assert sync_tandem.actualiser_nouvelles_courses(moteur, [nouveau], jour) == 1
        assert projection.call_count == 3
        assert sorted(capture) == ['2026-12-22|R1C1|17|Attelé', '2026-12-22|R1C2|17|Attelé']
