# Study Calendar

A tiny local web app for keeping a study log and viewing live pivot charts.
No Excel, no online account, no upload — data stays in `data.csv` next to these files.

## Run

Double-click **`start.bat`** (Windows). It starts a local server on
`http://127.0.0.1:8765/` and opens your browser. Close the console window to stop.

Requires Python 3 on PATH.

## Files

| File | Purpose |
| --- | --- |
| `start.bat` | Launcher: runs `server.py` and opens the browser |
| `server.py` | Local HTTP server (binds 127.0.0.1 only) + JSON API |
| `index.html` | The page: entry form, record table, pivots, charts |
| `lib/chart.umd.js` | Chart.js 4.4.1, bundled for offline use |
| `data.csv` | Your records: `date,content,span,duration,month` |

## Data format

```
date,content,span,duration,month
2026-12-08,AI,21:44,,2026-12
```

- `span` is `HH:MM-HH:MM`; a start time alone is allowed (`21:44`).
- `duration` and `month` are recalculated by the server — leave them alone.
- Back up `data.csv` now and then; it is the only copy.

## Features

- Add, edit (click a row) and delete records.
- Duration auto-computed from the time span (overnight spans handled).
- Pivot by month and by content, with bar and doughnut charts that refresh instantly.
- Totals: overall hours/entries and current-month hours/entries.
