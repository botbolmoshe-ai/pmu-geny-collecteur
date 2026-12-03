import unittest

from trot_analytics.avis_pmu import relever_mentions


class AvisPmuTests(unittest.TestCase):
    def test_avis_jerzinho_sport_vincennes_2026_11_30(self):
        avis = ("Après deux courses de remise en jambes, cet élève de Claire Desmontils a pris une "
                "courageuse troisième place face aux 6 ans le 12 novembre sur ce parcours. "
                "Il va évoluer pieds nus pour l'occasion, ce qui n'a plus été le cas depuis mai 2025. "
                "Sur la montante, il fait face à un bel engagement et pourrait bien en profiter "
                "pour renouer avec la victoire.")
        mentions = relever_mentions(avis)
        self.assertEqual(mentions['Préparation passée'], 'courses de remise en jambes')
        self.assertEqual(mentions['Ferrure mentionnée'], 'évoluer pieds nus')
        self.assertEqual(mentions['Progression évoquée'], 'Sur la montante')
        self.assertIn('Ambition évoquée', mentions)
        self.assertNotIn('Préparation annoncée', mentions)
        self.assertNotIn('Objectif évoqué', mentions)

    def test_mentions_explicites_dans_des_avis_distincts(self):
        self.assertEqual(relever_mentions('Il semble avoir toute sa chance.'), {})
        self.assertEqual(relever_mentions(None), {})
        avis = 'Cette course servira de préparation. Il manque encore de condition.'
        self.assertEqual(set(relever_mentions(avis)), {'Préparation annoncée', 'Réserve exprimée'})
