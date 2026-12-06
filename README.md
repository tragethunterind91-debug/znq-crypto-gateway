# ZNQ Crypto Payment Gateway

Mock-only development foundation for ZNQ Network. This increment intentionally contains no payment processing, blockchain integration, wallet operations, transfers, withdrawals, or customer accounts.

## Isolated local development

Requirements: Python 3.11+ and Node.js 20+ with npm. Run the backend and frontend on loopback only. Do not expose these development services to a network.

### Backend

```bash
python -m venv .venv
source .venv/bin/activate  # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements-dev.txt
export APP_ENV=development
export MOCK_MODE=true
export MOCK_NETWORK_ID=ZNQ-MOCKNET-1
export MOCK_ASSET_ID=ZNQ-MOCK-USD6
export BIND_HOST=127.0.0.1
export ZNQ_DEV_ADMIN_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
PYTHONPATH=backend uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Keep the generated admin token private. Enter it in the local admin form. Authentication is intentionally limited to explicit local-development configuration, loopback binding, and a strong configured token. The app refuses other environments, network/asset identifiers, live-payment settings, and signing configuration.

### Frontend

In another terminal, from the repository root:

```bash
cd frontend
npm install
npm run dev
```

Open the loopback URL printed by Vite (normally `http://127.0.0.1:5173`). Vite proxies `/api` requests to the loopback backend. The frontend is only a foundation and local admin-authentication shell; it does not offer customer checkout or payment functionality.

### Tests

With the virtual environment active and from the repository root:

```bash
PYTHONPATH=backend pytest -q backend/tests
```

Frontend type-check/build:

```bash
cd frontend
npm run build
```

## Configuration contract

The backend requires `APP_ENV=development`, `MOCK_MODE=true`, `MOCK_NETWORK_ID=ZNQ-MOCKNET-1`, `MOCK_ASSET_ID=ZNQ-MOCK-USD6`, and `BIND_HOST=127.0.0.1`. It uses a fictional six-decimal mock stablecoin, a 1:1 mock USD conversion, and a 30-minute invoice-expiry default for the approved contract; no invoice or payment processing is implemented in this increment. A local admin token of at least 32 characters is required. Never configure a real network, real asset, private key, seed phrase, signing option, or live-payment mode.

Customer login is not implemented. Product and donation data models and payment workflows are also not implemented in this foundation.
