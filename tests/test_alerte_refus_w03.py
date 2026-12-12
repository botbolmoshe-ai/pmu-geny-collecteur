import unittest
from datetime import datetime, timedelta, timezone

from pmu_geny.rattrapage_historiques import suivre_creneau_nocturne


class TestSuiviRefusW03(unittest.TestCase):
    def test_refus_observe_compte_malgre_la_pause_sans_doublon(self):
        debut = datetime(2026, 12, 12, 0, 0, tzinfo=timezone.utc)

        def passage(previous, minute, *, refus=False, progress=False):
            now = debut + timedelta(minutes=minute)
            return suivre_creneau_nocturne(
                previous, now, reason='COOLDOWN_GENY_GLOBAL',
                pause=now + timedelta(minutes=20), progress=progress,
                refus_geny_observe=refus,
            )

        attente = passage({}, 0)
        self.assertFalse(attente['creneau_eligible'])
        self.assertEqual(attente['consecutifs_sans_progression'], 0)
        premier = passage(attente, 5, refus=True)
        self.assertTrue(premier['refus_geny_observe'])
        self.assertEqual(premier['consecutifs_sans_progression'], 1)
        doublon = passage(premier, 20, refus=True)
        self.assertEqual(doublon['consecutifs_sans_progression'], 1)
        second = passage(doublon, 35, refus=True)
        self.assertFalse(second['nouvelle_alerte'])
        troisieme = passage(second, 65, refus=True)
        self.assertTrue(troisieme['nouvelle_alerte'])
        suivant = passage(troisieme, 95, refus=True)
        self.assertFalse(suivant['nouvelle_alerte'])
        reprise = passage(suivant, 125, progress=True)
        self.assertEqual(reprise['consecutifs_sans_progression'], 0)
        self.assertFalse(reprise['alerte_emise'])


if __name__ == '__main__':
    unittest.main()
