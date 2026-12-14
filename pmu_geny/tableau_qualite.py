"""Valeurs décisionnelles et publication bornée du tableau de bord qualité."""
from datetime import timedelta
from pathlib import Path
from math import isclose

from dashboard.trot_analytics.dates import PARIS, depuis_nombre
from dashboard.trot_analytics.quality import CRITERES_PREFIX
from dashboard.trot_analytics.quality_schema import AXES, HEADERS
from .kpi_registre import _load, _nombre, calculer_kpi


def tableau(cache, source, now, history=(), *, sheets_courses=None, sheets_results=None):
    """Réutilise les comptes existants, puis explicite unités, cibles et périmètres."""
    from .audit_ml import audit_publications

    cache = Path(cache)
    legacy = calculer_kpi(cache, source, now, sheets_courses=sheets_courses)
    publications = audit_publications(cache, now, detail=False)
    backfill = _load(cache / "rattrapage_historiques/bilan.json").get("bilan", {})
    maturity = _load(cache / "ml/maturite.json")
    active = _load(cache / "ml/modele_experimental_actif.json")
    results = _load(cache / "ml/performance_prospective.json")
    ipr = _load(cache / "ipr/bilan.json")
    thresholds = maturity.get("seuils", {}).get("PRODUCTION", {})
    quality = maturity.get("couverture", {})
    rows = [HEADERS]
    day = now.astimezone(PARIS).date()
    previous = {}
    for entry in history[1:]:
        if len(entry) < 7 or type(entry[5]) not in (int, float):
            continue
        key = (depuis_nombre("Date du relevé", entry[1]), entry[4], entry[6])
        previous[key] = entry[5] if key not in previous else None

    def add(axis, name, value=None, *, note, total=None, unit="", target=None,
            completeness=None, progress=None, blocker="", next_step=""):
        numeric = type(value) in (float, int)
        deltas = []
        for days in (1, 3, 7):
            prior = previous.get(((day - timedelta(days=days)).isoformat(), name, note))
            deltas.append(round(value - prior, 6) if numeric and prior is not None else "")
        trend = next(("Hausse" if d > 0 else "Baisse" if d < 0 else "Stable"
                      for d in reversed(deltas) if d != ""), "")
        gap = round(value - target, 6) if numeric and target is not None else None
        if progress is None and target and numeric:
            progress = max(0, min(1, value / target))
        rows.append(["" if v is None else v for v in (
            AXES[axis], name, value, note, total, unit, target, gap, completeness,
            *deltas, trend, progress, blocker, next_step,
            ("█" * round(progress * 10) + "░" * (10 - round(progress * 10))) if progress is not None else "",
        )])

    def ratio(count, total):
        return count / total if count is not None and total else None

    def prior_metric(axis, label, **kwargs):
        value, note, *_ = legacy.get(label, (None, kwargs.pop("fallback", "")))
        add(axis, label, value, note=note, **kwargs)

    inventory = backfill.get("cibles_inventoriees")
    completed = backfill.get("cibles_completees")
    add(0, "Cibles historiques complétées", completed, total=inventory, target=inventory,
        completeness=ratio(completed, inventory), note="Cibles W03 complétées sur l’inventaire courant, extensions incluses.")
    add(0, "Carrières distinctes à compléter", backfill.get("carrieres_distinctes_a_completer"),
        target=0, note="File W03. Les cibles équivalentes ne comptent qu’une fois.")
    add(0, "Historiques avec ferrures manquantes", backfill.get("historiques_ferrures_a_completer"),
        target=0, note="Stock W03 de carrières nécessitant un enrichissement ferrure.")
    for label in ("J", "J+1"):
        total = legacy.get(f"{label} · Partants confirmés", (None,))[0]
        if total is None:
            continue
        for field in ("Historiques publiés avec performances", "Ferrures renseignées"):
            value = legacy.get(f"{label} · {field}", (None,))[0]
            add(0 if field.startswith("Historiques") else 1, f"{label} · {field}", value,
                total=total, target=total, completeness=ratio(value, total),
                note="Partants confirmés relus dans Courses & Prévisions pour le jour indiqué.")

    n = quality.get("observations")
    for field in ("Historique comparable", "Driver", "Entraîneur", "Tandem cheval-driver",
                  "Comparaison ferrures historiques", "Avis PMU structuré"):
        count = quality.get("criteres", {}).get(field)
        add(1, f"ML · {field}", count, total=n, completeness=ratio(count, n),
            note="Observations renseignées parmi les captures qualifiantes du checkpoint de maturité.")
    for field in ("Aptitude hippodrome normalisée (candidat)", "Chronos comparables", "Repos",
                  "Disqualifications documentées (candidat)", "Position autostart"):
        label = CRITERES_PREFIX + field
        measure = legacy.get(label)
        value, details, applicable = measure if measure else (None, "", None)
        add(1, label, value, total=applicable, unit="%", completeness=value,
            note="Captures PMU du schéma courant avant départ. Dénominateur hors cas non applicables.",
            blocker=details)
    from dashboard.trot_analytics.engagement import plafond_gains
    from .engagement_ml import LIBELLES as ENGAGEMENT_ML

    publiees = sheets_courses if sheets_courses is not None else source['Courses & Prévisions'].values()
    if sheets_courses is not None:
        from .controle_transmission_geny import controler

        for offset, label in enumerate(("J", "J+1")):
            date = (day + timedelta(days=offset)).isoformat()
            for course, statuts in sorted(controler(cache, publiees, date, now).items()):
                details = " · ".join(f"{nombre} {statut.lower()}" for statut, nombre in sorted(statuts.items()))
                add(0, f"{label} · W02 · {course}", statuts.get("Absent de la file W02", 0),
                    total=sum(statuts.values()), blocker=details,
                    note="Partants P1/P2 publiés sans entrée correspondante dans la dernière file W02.")
    vincennes = [r for r in publiees if r.get('non_partant') == 'PARTANT'
                 and r.get('discipline') == 'TROT_ATTELE' and '|VINCENNES|' in str(r.get('course_key'))
                 and (day - timedelta(days=6)).isoformat() <= str(r['course_key'])[:10] <= day.isoformat()]
    for champ, label in ENGAGEMENT_ML.items():
        marge = champ == 'marge_plafond_gains_eur'
        eligibles = [r for r in vincennes if not marge or plafond_gains(r.get('conditions_course'))]
        count = sum(_nombre(r.get(champ)) is not None for r in eligibles)
        perimetre = 'Uniquement les courses avec un plafond simple attesté.' if marge else 'Tous les partants confirmés.'
        add(1, label, count, total=len(eligibles), completeness=ratio(count, len(eligibles)),
            note=f'Vincennes attelé sur sept jours. {perimetre} Valeurs PMU avant départ.')
    for phase in ("H3", "H2"):
        pairs = publications.get(phase, {}).get("paires", [])
        line = [p["qualite"] for p in pairs if p["qualite"]]
        total = sum(v["partants"] for v in line)
        add(1, f"{phase} · historique complet consommé par le ML",
            sum(v["historique_complet"] for v in line) if total else None, total=total or None,
            completeness=ratio(sum(v["historique_complet"] for v in line), total),
            note="Entrées de modèles conservées dans les prévisions appariées. Historique daté et sourcé.")
    linked = [r for r in source["Courses & Prévisions"].values()
              if r.get("non_partant") == "PARTANT" and str(r.get("top3_direct_source_forme") or "").strip()]
    if linked:
        used = sum(((_nombre(r.get("top3_direct_historiques_exploites")) or 0) > 0) for r in linked)
        add(1, "Direct · historique effectivement exploité", used, total=len(linked),
            completeness=ratio(used, len(linked)), note="Participations avec calcul Direct et au moins un historique comparable utilisé.")

    # Jalons cumulatifs et preuve associée au dernier jalon franchi.
    def experiment(label, milestone, evidence, blocker, next_step):
        add(2, label, milestone / 5, unit="%", target=1, note=evidence,
            blocker=blocker, next_step=next_step)
    experiment("IPR en parallèle", 3 if ipr.get("agrege") else 1,
               "Comparaisons par phase et version dans ipr/bilan.json.",
               "Gain indépendant à démontrer.", "Mesurer les écarts par phase sur des courses appariées.")
    experiment("Forme par mode de départ", 3 if results.get("candidat_depart", {}).get("courses") else 1,
               "Variante figée dans les prévisions Direct. Comparaison prospective archivée.",
               "Série appariée insuffisante.", "Étendre l’évaluation prospective.")
    experiment("Direct · tandem, ferrure et DAI", 2 if n else 1,
               "Ticket #130. Des observations existent pour le tandem et les ferrures.",
               "Couverture faible et preuves de gain absentes.", "Tester les ablations sur les mêmes prévisions figées.")
    experiment("Avis PMU / Geny", 2,
               "Avis PMU et Geny disponibles dans le registre. Signaux Geny préparés pour les essais Direct et ML.",
               "Apport prédictif hors échantillon à démontrer.",
               "Comparer le statut et les avis Geny aux références sur les mêmes courses et relevés avant départ.")
    experiment("ML Gradient Boosting", 3 if active.get("evaluation") else 1,
               "Candidat entraîné en parallèle et suivi à empreinte de données constante.",
               "Calibration indépendante et gain prospectif à établir.",
               "Comparer sur des journées séparées, avec les mêmes partants que le Direct.")

    prior_metric(3, "Maturité ML · Courses qualifiantes", target=thresholds.get("courses"),
                 total=maturity.get("courses"))
    prior_metric(3, "Maturité ML · Observations qualifiantes", target=thresholds.get("observations"),
                 total=maturity.get("lignes"))
    prior_metric(3, "Maturité ML · Taux de complétude", unit="%", target=thresholds.get("completude"),
                 total=n, completeness=quality.get("completude") if n else None)
    prior_metric(3, "Maturité ML · Courses prospectives appariées", target=thresholds.get("prospectives"))
    test = _load(cache / "ml/cycle_experimental.json").get("decoupage", {})
    for split, label in (("train", "Entraînement"), ("validation", "Validation"), ("test", "Test")):
        add(3, f"Gradient Boosting · {label}", test.get(split, {}).get("courses"),
            note="Dernier cycle expérimental archivé. Effectif en courses.")
    prior_metric(3, "Maturité ML · Version en service")
    prior_metric(3, "ML expérimental · État")
    add(3, "Dernier entraînement effectif", active.get("entrainement_utc"),
        note="Horodatage UTC de l’ajustement du modèle expérimental.")
    add(3, "Calibration du candidat", "À valider" if active else None,
        note="Une probabilité de podium exige une validation séparée sur des journées indépendantes.")

    for phase in ("COURANT", "H3", "H2"):
        report = publications.get(phase, {})
        pair = report.get("bilan", {})
        count = pair.get("courses", 0)
        scope = "Même relevé, mêmes partants et arrivée PMU définitive attestée."
        add(4, f"{phase} · courses appariées Direct / ML", count, note=scope)
        for method in ("direct", "ml"):
            label = method.upper()
            perf = pair.get(method) or {}
            add(4, f"{phase} · {label} · chevaux retrouvés", perf.get("moyenne"), unit="/3",
                total=count, note=scope)
            if phase == "COURANT":
                for metric, field in (("≥2 sur 3", "au_moins_2_sur_3"), ("3 sur 3", "exact_3_sur_3")):
                    add(4, f"{phase} · {label} · {metric}", ratio(perf.get(field), count),
                        unit="%", total=count, note=scope)
        comparison = pair.get("ecart_apparie") or {}
        bounds = comparison.get("ic95_bootstrap_par_course")
        add(4, f"{phase} · écart ML − Direct", comparison.get("ecart_moyen"),
            unit="/3", total=count, note="Écart moyen apparié. Bootstrap par course.",
            blocker=f"IC 95 % [{bounds[0]:+.3f} ; {bounds[1]:+.3f}]" if bounds else "")
    from dashboard_nicegui.performance import METHODS, evaluate, winner_metrics
    from .sync_google_sheets import DISPLAY_NAMES, SHEET_TABS

    def labels(records):
        return ({label: depuis_nombre(label, value) for key, value in row.items()
                 for label in (DISPLAY_NAMES.get(key, key),)} for row in records)

    evaluated = evaluate(
        labels(sheets_results if sheets_results is not None else source.get(SHEET_TABS[2], {}).values()),
        labels(publiees),
        "0001-01-01", day.isoformat(), now=now,
    )
    for method in METHODS:
        kpi = winner_metrics(evaluated, method)
        for field, caption in (("first", "classé 1er"), ("top3", "dans le TOP3")):
            count = kpi[field]
            total = kpi["n"]
            add(4, f"{method} · Vainqueur {caption}", ratio(count, total), unit="%", total=total,
                note="Trot attelé P1/P2. Sélection pré-départ vérifiée et arrivée officielle. Historique par méthode.",
                blocker=f"{count} / {total}" if total else "Aucune course évaluable")

    return [rows[0], *sorted(rows[1:], key=lambda row: AXES.index(row[0]))]


def grille_lue(values):
    """Sheets retire les cellules et les lignes vides en fin de plage."""
    trimmed = [list(row) for row in values]
    while trimmed and not any(v != "" for v in trimmed[-1]):
        trimmed.pop()
    return [row + [""] * (len(HEADERS) - len(row)) for row in trimmed]


def meme_grille(values, expected):
    actual = grille_lue(values)
    return (len(actual) == len(expected) and all(
        len(row) == len(target) and all(
            current == desired or (type(current) in (float, int) and type(desired) in (float, int)
                                   and isclose(current, desired, rel_tol=1e-12, abs_tol=1e-12))
            for current, desired in zip(row, target))
        for row, target in zip(actual, expected)
    ))


def remplacement(properties, grid, *, backup_id=None):
    """Écrase l’ancienne plage et les lignes excédentaires dans le même batch."""
    sheet_id = properties["sheetId"]
    old = properties["gridProperties"]
    height, width = max(old["rowCount"], len(grid)), max(old["columnCount"], len(HEADERS))
    requests = []
    migration = backup_id is not None
    if migration:
        requests.extend([
            {"duplicateSheet": {"sourceSheetId": sheet_id, "newSheetId": backup_id,
                                "newSheetName": "Sauvegarde KPI avant refonte"}},
            {"updateSheetProperties": {"properties": {"sheetId": backup_id, "hidden": True}, "fields": "hidden"}},
        ])
    for dimension, change in (("ROWS", height - old["rowCount"]), ("COLUMNS", width - old["columnCount"])):
        if change:
            requests.append({"appendDimension": {"sheetId": sheet_id, "dimension": dimension, "length": change}})

    def cell(value):
        if value == "":
            return {}
        kind = "numberValue" if type(value) in (float, int) else "stringValue"
        return {"userEnteredValue": {kind: value}}

    area = {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": height,
            "startColumnIndex": 0, "endColumnIndex": width}
    fields = "userEnteredValue"
    if migration:
        fields += ",userEnteredFormat,dataValidation,note"
    requests.append({"updateCells": {"range": area, "fields": fields,
                                    "rows": [{"values": list(map(cell, row))} for row in grid]}})
    if migration:
        for i, size in enumerate((220, 290, 135, 360, 140, 65, 75, 110, 110, 105, 105, 105, 85, 110, 265, 290, 120)):
            requests.append({"updateDimensionProperties": {
                "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
                "properties": {"pixelSize": size}, "fields": "pixelSize",
            }})
        requests.append({"repeatCell": {
            "range": {**area, "endRowIndex": 1}, "fields": "userEnteredFormat",
            "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP", "textFormat": {"bold": True},
                                          "backgroundColor": {"red": .91, "green": .93, "blue": .95}}},
        }})
        for i in (3, 14, 15):
            requests.append({"repeatCell": {
                "range": {**area, "startRowIndex": 1, "startColumnIndex": i, "endColumnIndex": i + 1},
                "fields": "userEnteredFormat.wrapStrategy",
                "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP"}},
            }})
    for col in (2, 6, 7, 8, 9, 10, 11, 13):
        formats = []
        for row in grid[1:]:
            percentage = row[5] == "%" or col in (8, 13)
            pattern = {"type": "PERCENT", "pattern": "0.0%"} if percentage else {"type": "NUMBER", "pattern": "0.###"}
            formats.append({"values": [{"userEnteredFormat": {"numberFormat": pattern}}]})
        requests.append({"updateCells": {"start": {"sheetId": sheet_id, "rowIndex": 1, "columnIndex": col},
                                        "fields": "userEnteredFormat.numberFormat", "rows": formats}})
    return requests
