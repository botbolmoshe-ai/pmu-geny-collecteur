"""Historical NiceGUI page, read-only and loaded on demand."""
import asyncio
import csv
import io
import time
from datetime import datetime
from google.auth.transport.requests import AuthorizedSession
from nicegui import ui
from history import normalize_rows, filter_rows, rank_number, date_key

CACHE = {}
LOCK = asyncio.Lock()

def fetch_history(credentials, sid):
    with AuthorizedSession(credentials()) as session:
        response = session.get(f'https://sheets.googleapis.com/v4/spreadsheets/{sid}/values:batchGet',
            params=[('ranges', "'Historique chevaux'"), ('valueRenderOption', 'FORMATTED_VALUE')], timeout=60)
        response.raise_for_status()
        values = response.json()['valueRanges'][0].get('values', [])
    return normalize_rows([dict(zip(values[0], row)) for row in values[1:] if row]) if values else []

async def load_history(credentials, sid, force=False):
    async with LOCK:
        if force or not CACHE or time.monotonic() - CACHE['time'] >= 300:
            rows = await asyncio.to_thread(fetch_history, credentials, sid)
            CACHE.update(rows=rows, time=time.monotonic())
        return CACHE['rows']

async def render_history(credentials, sid, force=False):
    try:
        rows = await load_history(credentials, sid, force)
    except Exception as exc:
        ui.label('Historique indisponible : ' + type(exc).__name__).classes('text-red-700')
        return
    filters = dict(start='', end='', horse='', driver='', hip='Tous', rank='Tous')
    hips = ['Tous'] + sorted({r['Hippodrome'] for r in rows if r['Hippodrome']})
    ranks = ['Tous', 'Top 3', 'Top 5'] + sorted({r['Classement'] for r in rows if r['Classement']})
    ui.label('Historique Geny · indépendant des filtres de la journée').classes('text-sm text-grey')
    ui.label(f"{sum(bool(r['Driver']) for r in rows)} / {len(rows)} performances avec driver renseigné").classes('text-sm')
    def change(field, event):
        filters[field] = event.value or ('Tous' if field in ('hip', 'rank') else '')
        results.refresh()
    controls = {}
    with ui.row().classes('w-full items-center'):
        controls['start'] = ui.input('Date début', on_change=lambda e: change('start', e)).props('type=date')
        controls['end'] = ui.input('Date fin', on_change=lambda e: change('end', e)).props('type=date')
        controls['horse'] = ui.input('Cheval', on_change=lambda e: change('horse', e)).props('debounce=350')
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
                ui.table(columns=cols, rows=formatted, row_key='_row', pagination=0).classes('w-full').props('dense wrap-cells')
        pages = max(1, (len(selected)+page_size-1)//page_size)
        if pages > 1:
            ui.pagination(1, pages, direction_links=True, on_change=lambda e: display(e.value))
        details = ui.column().classes('w-full')
        display()
    results()
