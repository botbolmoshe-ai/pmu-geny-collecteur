from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.error import HTTPError

from pmu_geny import avis_zeturf as avis
from pmu_geny.collecte_zeturf import collecter, url_course

NOW = datetime.fromisoformat('2026-12-09T10:00:00+01:00')
COURSE = {'date': '2026-12-09', 'code': 'R1C1', 'nom': 'Prix Exemple',
          'hippodrome': 'Vincennes', 'discipline': 'TROT_ATTELE',
          'depart': '2026-12-09T13:00:00+01:00'}
HTML = """<h1 class="nom-course">VINCENNES 09/12/2026</h1>
<h2 class="nom-course">Prix Exemple</h2>
<div id="tab-informations"><div class="bruits"><h2>Bruits d'écurie</h2>
<div><span class="numero-cheval-card">1</span>
<a class="horse-name" data-popup-name="Fiche Partant : ASTRE"
 href="/fr/course-du-jour/2026-12-09/R1C1-vincennes-prix-exemple/1/infos">ASTRE</a>
<p class="wysiwyg">Il a été préparé spécialement pour cette course.</p></div></div></div>
<ul class="dernieres-minutes-liste">
<li><span class="informations-course"><span>09:45:00</span></span>
<span class="informations-dermin">Selon notre journaliste Martin, le n°1 - ASTRE (FR) retrouve son parcours favori.</span></li>
<li><span class="informations-course"><span>10:01:00</span></span>
<span class="informations-dermin">Selon notre journaliste Martin, le n°1 - ASTRE (FR) doit rester sage.</span></li>
<li><span class="informations-course"><span>09:46:00</span></span>
<span class="informations-dermin">Selon notre journaliste Martin, le n°1 - AUTRE (FR) convient à ce parcours.</span></li>
</ul>"""


class CollecteZeturfTests(unittest.TestCase):
    def setUp(self):
        dossier = TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.cache = Path(dossier.name)
        self.requetes = []

    def lire_page(self, url):
        self.requetes.append(url)
        return HTML.encode()

    def test_capture_avant_depart_puis_dedoublonnage(self):
        self.assertEqual(collecter(self.cache, COURSE, lambda: NOW, publier=True, lire_page=self.lire_page), 'AVIS_RECUS')
        self.assertEqual(collecter(self.cache, COURSE, lambda: NOW, publier=True, lire_page=self.lire_page), 'DEJA_RELEVE')
        self.assertEqual(len(self.requetes), 1)
        releves = avis.observations(self.cache, '2026-12-09_R1C1',
                                    datetime.fromisoformat(COURSE['depart']), NOW)
        row = avis.champs_partant(releves, 1, 'Astre')
        self.assertIn('parcours favori', row[avis.COMMENTAIRE])
        self.assertNotIn('doit rester sage', row[avis.COMMENTAIRE])
        self.assertNotIn('AUTRE', row[avis.COMMENTAIRE])
        self.assertIn('préparé', row[avis.BRUIT])
        self.assertEqual(collecter(self.cache, COURSE, lambda: NOW + timedelta(minutes=21),
                                   publier=True, lire_page=self.lire_page), 'AVIS_RECUS')
        self.assertEqual(len(list((self.cache / avis.DOSSIER).rglob('*.json'))), 2)
        self.assertEqual(collecter(self.cache, COURSE, lambda: NOW + timedelta(minutes=43),
                                   publier=True, lire_page=self.lire_page), 'AVIS_RECUS')
        self.assertEqual(len(list((self.cache / avis.DOSSIER).rglob('*.json'))), 2)

    def test_tableau_individuel_lu_la_veille_sans_requete_par_cheval(self):
        def ligne(numero, fiche, nom, texte):
            path = url_course(COURSE).split('www.zeturf.fr', 1)[1]
            return f'''<tr><td class="numero"><span class="partant">{numero}</span></td>
                <td class="cheval"><a class="horse-name popupLink" data-popup-name="Fiche Partant : {nom}"
                href="{path}/{fiche}/infos">{nom}</a></td>
                <td class="info"><span class="score-ia-hidden">{texte}</span></td></tr>'''

        html = HTML + '<table class="table-runners"><tbody>' + ''.join((
            ligne(1, 1, 'ASTRE', '<strong>Apprécie ce parcours.</strong>'),
            ligne(2, 2, 'ÉTOILE', 'Peut finir vite si le rythme est soutenu.'),
            ligne(3, 3, 'CÉLESTE', 'Tous les paramètres sont réunis pour envisager la victoire'),
            ligne(4, 5, 'COMÈTE', 'Numéro de lien différent.'),
            ligne(6, 6, 'POLLUX', 'Première version contradictoire.'),
            ligne(6, 6, 'POLLUX', 'Seconde version contradictoire.'),
            '<tr class="child"><td><span class="score-ia-hidden">Copie mobile.</span></td></tr>',
        )) + '</tbody></table>'

        def charger(url):
            self.requetes.append(url)
            return html.encode()

        veille = NOW - timedelta(hours=14)
        self.assertEqual(collecter(self.cache, COURSE, lambda: veille, publier=True, lire_page=charger), 'AVIS_RECUS')
        self.assertEqual(self.requetes, [url_course(COURSE)])
        depart = datetime.fromisoformat(COURSE['depart'])
        r = avis.observations(self.cache, '2026-12-09_R1C1', depart, veille)
        self.assertEqual(set(r), {('1', 'ASTRE'), ('2', 'ETOILE')})
        self.assertEqual(r['1', 'ASTRE'][avis.COMMENTAIRE], 'Apprécie ce parcours.')
        self.assertIn('préparé', r['1', 'ASTRE'][avis.BRUIT])
        self.assertFalse(avis.observations(self.cache, '2026-12-09_R1C1', depart, veille - timedelta(seconds=1)))
        self.assertEqual(collecter(self.cache, COURSE, lambda: NOW, publier=True, lire_page=charger), 'AVIS_RECUS')
        r = avis.observations(self.cache, '2026-12-09_R1C1', depart, NOW)
        self.assertIn('Apprécie ce parcours.', r['1', 'ASTRE'][avis.COMMENTAIRE])
        self.assertIn('parcours favori', r['1', 'ASTRE'][avis.COMMENTAIRE])
        self.assertNotIn('doit rester sage', r['1', 'ASTRE'][avis.COMMENTAIRE])

    def test_diagnostic_distingue_tableau_absent_avis_vides_et_generiques(self):
        from pmu_geny.collecte_zeturf import extraire
        url = url_course(COURSE)
        entete = '<h1 class="nom-course">VINCENNES 09/12/2026</h1><h2 class="nom-course">Prix Exemple</h2>'
        diagnostic = {}
        self.assertEqual(extraire(entete, COURSE, url, NOW, diagnostic=diagnostic), ('AUCUN_AVIS', {}))
        self.assertEqual(diagnostic['lignes_tableau'], 0)
        path = url.split('www.zeturf.fr', 1)[1]
        def ligne(n, texte):
            return f'<tr><td class="numero">{n}</td><td class="cheval"><a class="horse-name" data-popup-name="Fiche Partant : ASTRE{n}" href="{path}/{n}/infos">ASTRE{n}</a></td><td class="info">{texte}</td></tr>'
        table = '<table class="table-runners"><tbody>' + ligne(1, '') + ligne(2, '<span class="score-ia-hidden"></span>') + ligne(3, '<span class="score-ia-hidden">Tous les paramètres sont réunis pour envisager la victoire</span>') + '</tbody></table>'
        diagnostic = {}
        self.assertEqual(extraire(entete + table, COURSE, url, NOW, diagnostic=diagnostic), ('AUCUN_AVIS', {}))
        self.assertEqual((diagnostic['lignes_tableau'], diagnostic['cellules_avis'], diagnostic['avis_vides'], diagnostic['avis_generiques']), (3, 2, 1, 1))

    def test_pas_de_capture_si_course_partie_ou_erreur_de_correspondance(self):
        for html, statut in (('<h3>Arrivée officielle</h3>' + HTML, 'COURSE_PARTIE'),
                             (HTML.replace('Prix Exemple', 'Autre Prix'), 'COURSE_NON_CONCORDE')):
            with TemporaryDirectory() as dossier:
                cache = Path(dossier)
                self.assertEqual(collecter(cache, COURSE, lambda: NOW, publier=True, lire_page=lambda _: html.encode()),
                                 statut)
                self.assertFalse((cache / avis.DOSSIER).exists())

    def test_libelle_pmu_paris_vincennes_utilise_la_fiche_zeturf_canonique(self):
        course = {**COURSE, 'hippodrome': 'HIPPODROME DE PARIS-VINCENNES'}
        self.assertEqual(url_course(course), url_course(COURSE))
        self.assertEqual(collecter(self.cache, course, lambda: NOW,
                                  publier=True, lire_page=self.lire_page), 'AVIS_RECUS')

    def test_meme_prix_avec_autre_hippodrome_ou_date_est_refuse(self):
        for html in (HTML.replace('VINCENNES 09/12', 'ENGHIEN 09/12'),
                     HTML.replace('VINCENNES 09/12', 'VINCENNES 08/12')):
            with TemporaryDirectory() as dossier:
                self.assertEqual(collecter(Path(dossier), COURSE, lambda: NOW,
                    publier=True, lire_page=lambda _: html.encode()), 'COURSE_NON_CONCORDE')

    def test_url_et_releve_des_variantes_pmu_attestees(self):
        for pmu, site in (('HIPPODROME DE CAGNES/MER', 'CAGNES SUR MER'),
                          ('HIPPODROME DU MANS', 'LE MANS'),
                          ('HIPPODROME DU CROISE LAROCHE', 'LE CROISE LAROCHE')):
            with self.subTest(pmu=pmu), TemporaryDirectory() as dossier:
                course = {**COURSE, 'hippodrome': pmu}
                slug = site.lower().replace(' ', '-')
                html = HTML.replace('VINCENNES', site).replace('vincennes', slug)
                self.assertIn(f'/R1C1-{slug}-prix-exemple', url_course(course))
                self.assertEqual(collecter(Path(dossier), course, lambda: NOW,
                    publier=True, lire_page=lambda _: html.encode()), 'AVIS_RECUS')

    def test_groupe_abrege_dans_pmu_sans_confondre_les_divisions(self):
        course = {**COURSE, 'nom': 'Prix Exemple (Gr A)'}
        html = HTML.replace('Prix Exemple', 'Prix Exemple (Groupe A)').replace(
            'prix-exemple/1/infos', 'prix-exemple-groupe-a/1/infos')
        self.assertTrue(url_course(course).endswith('prix-exemple-groupe-a'))
        self.assertEqual(collecter(self.cache, course, lambda: NOW, publier=True,
                                  lire_page=lambda _: html.encode()), 'AVIS_RECUS')
        with TemporaryDirectory() as dossier:
            self.assertEqual(collecter(Path(dossier), course, lambda: NOW, publier=True,
                lire_page=lambda _: html.replace('Groupe A', 'Groupe B').encode()), 'COURSE_NON_CONCORDE')

    def test_rejet_identifie_le_champ_precis(self):
        import json
        from pmu_geny.collecte_zeturf import ETAT

        course = {**COURSE, 'hippodrome': 'Lyon-Parilly'}
        html = HTML.replace('VINCENNES', 'LYON LA SOIE')
        self.assertEqual(collecter(self.cache, course, lambda: NOW, publier=True,
                                  lire_page=lambda _: html.encode()), 'COURSE_NON_CONCORDE')
        etat = json.loads((self.cache / ETAT).read_text())
        diagnostic = etat['courses']['2026-12-09_R1C1']['diagnostic_concordance']
        self.assertEqual(diagnostic['champs_en_ecart'], ['hippodrome'])
        self.assertFalse((self.cache / avis.DOSSIER).exists())

    def test_tous_hippodromes_attele_et_monte(self):
        for discipline in ('TROT_ATTELE', 'TROT_MONTE'):
            with TemporaryDirectory() as dossier:
                course = {**COURSE, 'hippodrome': 'Nantes', 'discipline': discipline}
                html = HTML.replace('VINCENNES', 'NANTES').replace('vincennes', 'nantes')
                self.assertEqual(collecter(Path(dossier), course, lambda: NOW,
                    publier=True, lire_page=lambda _: html.encode()), 'AVIS_RECUS')
        with TemporaryDirectory() as dossier:
            self.assertEqual(collecter(Path(dossier), {**COURSE, 'discipline': 'PLAT'},
                lambda: NOW, publier=True, lire_page=self.lire_page), 'HORS_PERIMETRE')

    def test_pilote_compte_sans_persister_les_textes(self):
        statut = collecter(self.cache, COURSE, lambda: NOW, publier=False, lire_page=self.lire_page)
        self.assertIn('commentaires=1 bruits_ecurie=1', statut)
        self.assertFalse((self.cache / avis.DOSSIER).exists())
        etat = (self.cache / 'orchestration/collecte_zeturf.json').read_text(encoding='utf-8')
        self.assertNotIn('ASTRE', etat)
        self.assertNotIn('parcours favori', etat)

    def test_refus_suspend_les_autres_courses(self):
        def refus(url):
            raise HTTPError(url, 429, 'Too Many Requests', {}, None)
        self.assertEqual(collecter(self.cache, COURSE, lambda: NOW, publier=True, lire_page=refus), 'HTTP_429')
        autre = {**COURSE, 'code': 'R1C2'}
        self.assertEqual(collecter(self.cache, autre, lambda: NOW, publier=True, lire_page=self.lire_page), 'SOURCE_EN_PAUSE')
        self.assertEqual(self.requetes, [])
        self.assertTrue(url_course(COURSE).endswith('/R1C1-vincennes-prix-exemple'))
