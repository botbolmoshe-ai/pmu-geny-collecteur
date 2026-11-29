"""Comparer les preuves PMU et les candidats ML sans écrire dans le cache source."""
import argparse
from pathlib import Path

from pmu_geny.audit_ml import audit, audit_captures
from pmu_geny.echeances_production import instant
from pmu_geny.experience_classement_ml import rejeu
from pmu_geny.ml_v19 import save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--arrete', type=instant, required=True)
    parser.add_argument('--sortie', type=Path, required=True)
    parser.add_argument('--cache-reference', type=Path)
    parser.add_argument('--revision-reference')
    parser.add_argument('--arrete-reference', type=instant)
    parser.add_argument('--ranker', action='append', choices=('catboost', 'lightgbm'), default=[])
    args = parser.parse_args()
    refs = (args.cache_reference, args.revision_reference, args.arrete_reference)
    if not args.arrete or (any(refs) and not all(refs)):
        parser.error('Arrêté avec fuseau et, le cas échéant, référence complète requis')
    if any(root and args.sortie.resolve().is_relative_to(root.resolve())
           for root in (args.cache, args.cache_reference)):
        parser.error('Le rapport doit être écrit en dehors des caches sources')
    rapport = audit(args.cache, args.arrete, args.revision)
    if all(refs):
        rapport['reference'] = {
            'revision_pmu_data': args.revision_reference, 'arrete_utc': args.arrete_reference.isoformat(),
            'captures': audit_captures(args.cache_reference, args.arrete_reference),
        }
    rapport['rejeu'] = rejeu(args.cache, args.arrete, rapport['publications'], rankers=args.ranker)
    save(args.sortie, rapport)


if __name__ == '__main__':
    main()
