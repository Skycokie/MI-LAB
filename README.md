# Market Institutional Lab (MI-LAB)

Institutional market analysis lab: GEX, COT, Volume Profile, Footprint, Scanner, Kronos Forecast, and **Watchlist Alerts** with Alpaca Paper risk.

## Repo

- GitHub: https://github.com/Skycokie/MI-LAB

## Local backend

```bash
cd backend
python -m venv venv
.\venv\Scripts\pip install -r requirements.txt
# optional Kronos:
.\venv\Scripts\pip install -r requirements-kronos.txt
copy .env.example .env   # fill Alpaca keys
.\venv\Scripts\uvicorn.exe main:app --reload --port 8000
```

## Local frontend

```bash
cd frontend
npm install
npm run dev
```

Set `NEXT_PUBLIC_API_URL` to the backend URL (default `http://localhost:8000`).

## Railway

- Project: **MI-LAB**
- **App (UI):** https://frontend-production-fe2be6b1.up.railway.app
- Backend URL: https://backend-production-35920.up.railway.app
- Dashboard: https://railway.com/project/1346917b-b043-4e28-8f67-4cf80f92ad72

Required env vars (already set on service `backend`):

- `ALPACA_API_KEY_ID`
- `ALPACA_API_SECRET_KEY`
- `CORS_ORIGINS` (comma-separated frontend origins)

Optional: `ALERT_POLL_SEC` (default `60`).

For local frontend against Railway:

```bash
# frontend/.env.local
NEXT_PUBLIC_API_URL=https://backend-production-35920.up.railway.app
```

Alerts DB lives under `/app/data` (ephemeral on free Railway unless you attach a volume).
