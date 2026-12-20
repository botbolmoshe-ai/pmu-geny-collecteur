"""Historical NiceGUI page, read-only and loaded on demand."""
import asyncio
import csv
import io
import time
from datetime import datetime
from google.auth.transport.requests import AuthorizedSession
from nicegui import ui
from history import FIELDS, normalize_rows, filter_rows, rank_number, date_key, norm, column_a1, row_blocks

CACHE = {}
LOCK = asyncio.Lock()
TAB = "'Historique chevaux'"
TTL = 300


class IndexPerime(Exception):
    """Le registre a changé depuis la lecture de ses numéros de ligne."""


def _values(session, sid, ranges):
    response = session.get(f'https://sheets.googleapis.com/v4/spreadsheets/{sid}/values:batchGet',
        params=[('ranges', r) for r in ranges] + [('valueRenderOption', 'FORMATTED_VALUE')],
        timeout=30)
    response.raise_for_status()
    found = response.json()['valueRanges']
    if len(found) != len(ranges):
        raise ValueError('Lecture historique incomplète.')
    return [entry.get('values', []) for entry in found]


def fetch_index(credentials, sid):
    with AuthorizedSession(credentials()) as session:
        headers, = _values(session, sid, [f"{TAB}!1:1"])
        if not headers:
            raise ValueError('En-têtes historiques absents.')
        names = headers[0]
        horse_columns = [i for i, name in enumerate(names) if name in FIELDS['Cheval']]
        projected = [i for i, name in enumerate(names) if any(name in values for values in FIELDS.values())]
        if len(horse_columns) != 1 or not projected:
            raise ValueError('Colonne cheval ambiguë ou absente.')
        horse_col = column_a1(horse_columns[0])
        values, = _values(session, sid, [f"{TAB}!{horse_col}2:{horse_col}"])
    names_by_key, positions = {}, {}
    for number, row in enumerate(values, 2):
        horse = str(row[0]).strip() if row and row[0] is not None else ''
        if key := norm(horse):
            names_by_key.setdefault(key, horse)
            positions.setdefault(key, []).append(number)
    return names, names_by_key, positions, len(values) + 1, column_a1(max(projected))


def fetch_rows(credentials, sid, index, horse=None):
    names, _, positions, end, last_column = index
    expected = set(positions.get(horse, [])) if horse else set()
    blocks = row_blocks(expected) if horse else [(row, min(row + 1499, end)) for row in range(2, end + 1, 1500)]
    rows, verified = [], set()
    with AuthorizedSession(credentials()) as session:
        batch_size = 12 if horse else 3
        for offset in range(0, len(blocks), batch_size):
            batch = blocks[offset:offset + batch_size]
            data = _values(session, sid, [f"{TAB}!A{begin}:{last_column}{stop}" for begin, stop in batch])
            for (begin, _), cells in zip(batch, data, strict=True):
                for i, row in enumerate(cells, begin):
                    if not row or (horse and i not in expected):
                        continue
                    item, = normalize_rows([dict(zip(names, row))])
                    actual = norm(item['Cheval'])
                    if horse:
                        if actual != horse:
                            raise IndexPerime()
                        verified.add(i)
                    if actual:
                        rows.append(item)
    if horse and expected != verified:
        raise IndexPerime()
    return rows


async def load_index(credentials, sid, force=False):
    async with LOCK:
        if force or not CACHE or time.monotonic() - CACHE['time'] >= TTL:
            index = await asyncio.to_thread(fetch_index, credentials, sid)
            CACHE.update(index=index, time=time.monotonic())
        return CACHE['index']


async def render_history(credentials, sid, force=False, horse=''):
    ui.label('Sélectionnez un cheval pour ouvrir sa carrière.').classes('text-sm text-grey')
    spinner = ui.spinner(size='sm')
    try:
        index = await load_index(credentials, sid, force)
    except Exception as exc:
        ui.label('Impossible de charger la liste des chevaux. Réessayez avec Actualiser.').classes('text-red-700')
        print('Index historique :', type(exc).__name__, flush=True)
        return
    finally:
        spinner.delete()
    options = dict(sorted(index[1].items()))
    key = norm(horse)
    controls_area = ui.element('div').classes('pmu-grid pmu-filters')
    result_area = ui.column().classes('w-full min-w-0')
    request_id = 0

    async def open_rows(selected=None, all_rows=False):
        nonlocal index, request_id
        request_id += 1
        current = request_id
        result_area.clear()
        if not selected and not all_rows:
            return
        with result_area:
            pending = ui.spinner(size='sm')
            status = ui.label('Lecture des performances…').classes('text-sm')
        try:
            try:
                rows = await asyncio.to_thread(fetch_rows, credentials, sid, index, selected)
            except IndexPerime:
                index = await load_index(credentials, sid, True)
                rows = await asyncio.to_thread(fetch_rows, credentials, sid, index, selected)
        except Exception as exc:
            if current == request_id and not result_area.is_deleted:
                result_area.clear()
                with result_area:
                    ui.label('Carrière indisponible. Actualisez le registre puis réessayez.').classes('text-red-700')
            print('Lecture historique :', type(exc).__name__, flush=True)
            return
        if current == request_id and not result_area.is_deleted:
            pending.delete()
            status.delete()
            with result_area:
                if all_rows:
                    ui.label('Recherche dans toutes les carrières')
                elif selected:
                    ui.label(options.get(selected, horse)).classes('text-xl font-bold')
                if not rows:
                    ui.label('Aucune performance enregistrée pour cette sélection.').classes('text-sm')
                else:
                    render_rows(rows)

    async def change_horse(event):
        await open_rows(event.value)

    async def open_global():
        await open_rows(all_rows=True)

    with controls_area:
        ui.select(options, label='Cheval', value=key if key in options else None,
                  with_input=True, clearable=True, on_change=change_horse).classes('pmu-select')
        ui.button('Recherche globale', on_click=open_global).props('outline')

    if horse and key not in options:
        with result_area:
            ui.label(f'Aucune carrière enregistrée pour {horse}.').classes('text-sm')
    elif key in options:
        await open_rows(key)


def render_rows(rows):
    filters = dict(start='', end='', horse='', driver='', hip='Tous', rank='Tous')
    hips = ['Tous'] + sorted({r['Hippodrome'] for r in rows if r['Hippodrome']})
    ranks = ['Tous', 'Top 3', 'Top 5'] + sorted({r['Classement'] for r in rows if r['Classement']})
    ui.label('Historique Geny · indépendant des filtres de la journée').classes('text-sm text-grey')
    ui.label(f"{sum(bool(r['Driver']) for r in rows)} / {len(rows)} performances avec driver renseigné").classes('text-sm')
    def change(field, event):
        filters[field] = event.value or ('Tous' if field in ('hip', 'rank') else '')
        results.refresh()
    controls = {}
    with ui.element('div').classes('pmu-grid pmu-filters'):
        controls['start'] = ui.input('Date début', on_change=lambda e: change('start', e)).props('type=date')
        controls['end'] = ui.input('Date fin', on_change=lambda e: change('end', e)).props('type=date')
        controls['horse'] = ui.input('Filtrer par nom', on_change=lambda e: change('horse', e)).props('debounce=350')
        controls['driver'] = ui.input('Driver', on_change=lambda e: change('driver', e)).props('debounce=350')
        controls['hip'] = ui.select(hips, value='Tous', label='Hippodrome', with_input=True, on_change=lambda e: change('hip', e))
        controls['rank'] = ui.select(ranks, value='Tous', label='Classement', with_input=True, on_change=lambda e: change('rank', e))
        def reset():
            for field, control in controls.items():
                control.value = 'Tous' if field in ('hip', 'rank') else ''
        ui.button('Réinitialiser', on_click=reset).props('outline')
    @ui.refreshable
    def results():
        if filters['start'] and filters['end'] and filters['start'] > filters['end']:
            ui.label('La date de début doit précéder la date de fin.').classes('text-red-700')
            return
        selected = filter_rows(rows, **filters)
        ui.label(f'{len(selected)} performances correspondantes').classes('font-bold')
        if not selected:
            ui.label('Aucune performance correspondante.')
            return
        fields = list(selected[0])
        def export():
            stream = io.StringIO()
            writer = csv.DictWriter(stream, fieldnames=fields, delimiter=';')
            writer.writeheader()
            for row in selected:
                writer.writerow({k: "'" + v if v.lstrip().startswith(('=', '+', '-', '@')) else v for k,v in row.items()})
            ui.download(stream.getvalue().encode('utf-8-sig'), 'historiques.csv')
        with ui.row().classes('items-center'):
            ranks_numeric = [rank_number(r['Classement']) for r in selected]
            ui.label(f"Victoires : {sum(n == 1 for n in ranks_numeric)}")
            ui.label(f"Top 3 : {sum(n is not None and n <= 3 for n in ranks_numeric)}")
            ui.button('Exporter CSV', on_click=export).props('outline')
        ui.label('Faites défiler le tableau pour voir les autres colonnes.').classes('pmu-scroll-hint text-xs text-slate-600')
        page_size = 100
        def display(page=1):
            details.clear()
            with details:
                subset = selected[(page-1)*page_size:page*page_size]
                cols = [{'name': f, 'label': f, 'field': f, 'align': 'left', 'sortable': False} for f in fields]
                formatted = []
                for i, row in enumerate(subset):
                    day = date_key(row['Date'])
                    formatted.append({**row, 'Date': datetime.fromisoformat(day).strftime('%d/%m/%Y') if day else row['Date'], '_row': i})
                ui.table(columns=cols, rows=formatted, row_key='_row', pagination=0).classes('pmu-data-table').props('dense wrap-cells')
        pages = max(1, (len(selected)+page_size-1)//page_size)
        if pages > 1:
            ui.pagination(1, pages, direction_links=True, on_change=lambda e: display(e.value)).props('max-pages=3')
        details = ui.column().classes('w-full')
        display()
    results()
