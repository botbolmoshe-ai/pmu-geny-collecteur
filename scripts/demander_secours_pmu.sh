#!/usr/bin/env bash
set -euo pipefail

# Le cycle demandé attend la libération du verrou de production.
recent=$(date -u -d '3 minutes ago' +%FT%TZ)
active=$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/pmu-v16.yml/runs?branch=main&per_page=30" \
    --jq ".workflow_runs[] | select(.event != \"schedule\" and (.status != \"completed\" or (.conclusion == \"success\" and .created_at >= \"$recent\"))) | .id")
if [ -n "$active" ]; then
    echo "SECOURS_PMU_DIFFERE cycle actif ou recent: $active"
    exit 0
fi
gh workflow run pmu-v16.yml --repo "$GITHUB_REPOSITORY" --ref main -f mode=auto -f secours=true -f sans_relais_geny=true
echo 'SECOURS_PMU_DEMANDE publication a confirmer'
