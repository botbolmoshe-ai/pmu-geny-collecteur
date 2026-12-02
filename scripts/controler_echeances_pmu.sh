#!/usr/bin/env bash
set -euo pipefail

# Charger uniquement les entrées du planificateur. Aucun navigateur, modèle ni accès Sheets.
cache=$(mktemp -d)
trap 'rm -rf "$cache"' EXIT
jour=$(TZ=Europe/Paris date +%F)
veille=$(TZ=Europe/Paris date -d yesterday +%F)
demain=$(TZ=Europe/Paris date -d tomorrow +%F)

git -C "$cache" init --quiet
git -C "$cache" remote add origin "$(git remote get-url origin)"
git -C "$cache" config remote.origin.promisor true
git -C "$cache" config remote.origin.partialclonefilter blob:none
git -C "$cache" sparse-checkout set --no-cone --stdin <<EOF
/orchestration/production_etat.json
/sources_pmu/programme_$jour.json
/sources_pmu/programme_$demain.json
/sources_pmu/diagnostic_$jour.json
/sources_pmu/diagnostic_$demain.json
/partants_actuels/${jour}_*.json
/partants_actuels/${demain}_*.json
/jalons/jours/$jour.json
/jalons/${jour}_R*C*.json
/arrivees/${jour}_*.json
/rapprochements/
/sources_pmu/programme_$veille.json
/qualite/retrospectives/$veille.json
/qualite/preparations_j1/$jour.json
/qualite/preparations_j1/$demain.json
EOF
git -C "$cache" fetch --quiet --depth=1 --filter=blob:none origin pmu-data
git -C "$cache" checkout --quiet --detach FETCH_HEAD
# Les reprises plus anciennes sont durables. Leurs programmes sont chargés
# seulement si le rapprochement est encore en attente.
python - "$cache" "$jour" "$veille" "$demain" <<'PY'
from pathlib import Path
import subprocess
import sys

from pmu_geny.echeances_production import lire
from pmu_geny.rapprochement_reunions import ATTENTES, rapprochement_termine

cache = Path(sys.argv[1])
reprises = set(lire(cache / ATTENTES))
reprises.update(path.stem for path in (cache/'rapprochements').glob('????-??-??_R*.json')
                if not rapprochement_termine(path.stem, lire(path)))
dates = {reunion.split('_', 1)[0] for reunion in reprises} - set(sys.argv[2:])
if dates:
    patterns = '\n'.join(f'/sources_pmu/programme_{day}.json' for day in sorted(dates))
    subprocess.run(['git', '-C', str(cache), 'sparse-checkout', 'add', '--no-cone', '--stdin'],
                   input=patterns, text=True, check=True)
PY
python -m pmu_geny.echeances_production --cache "$cache" --anticiper-jalon
