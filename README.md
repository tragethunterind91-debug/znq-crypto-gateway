# ZNQ Crypto Payment Gateway

This repository is the mock-only ZNQ Network gateway application. It contains no production wallet signing, live network integration, settlement, forwarding, or withdrawals. Current invoice endpoints create persistent records only; no browser action can mark an invoice paid.

## Isolated local development

Use Python 3.11+, Node.js 20+, and Docker only for local DynamoDB persistence. Keep all services bound to loopback. Do not expose them to a network.

1. Start DynamoDB Local:

   ```bash
   docker run --rm --name znq-dynamodb-local -p 127.0.0.1:8001:8000 amazon/dynamodb-local:latest -jar DynamoDBLocal.jar -sharedDb
   ```

2. Create and activate a Python virtual environment, install backend development requirements, and load local environment settings. Copy `.env.example` to `.env`, generate fresh local secrets (do not commit `.env`), then export its values in your shell. Set `ZNQ_DEV_ADMIN_TOKEN` and `ZNQ_PROJECT_HMAC_SECRET` to independent random values of at least 32 characters.

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   python -m pip install -r backend/requirements-dev.txt
   set -a; source .env; set +a
   PYTHONPATH=backend uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

   On Windows, use PowerShell equivalents to activate the venv and set environment variables. The API validates the DynamoDB endpoint as loopback HTTP and only accepts the fictional mock network/asset IDs.

3. In a separate terminal, install and start the frontend:

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

4. Run backend checks:

   ```bash
   PYTHONPATH=backend pytest -q backend/tests
   ```

## Current implemented workflow boundary

- Product invoice creation requires an HMAC-signed ZNQ project request, a replay-resistant nonce, a persistent idempotency key, and a product found in the mock trusted pricing catalog (`mock-product-60`: USD 60 original, USD 10 discount, USD 50 final).
- Guest donation invoices are separate records; minimum USD 0.01, no application maximum, optional donor details, and opaque checkout capability.
- Product and donation invoice, quote, and event records persist in DynamoDB Local using conditional transactional writes. Financial events are application-enforced append-only; status is a versioned projection.
- Checkout/status access is scoped to the invoice capability. Customer manual rechecks are capped at three and do not initiate payment verification.
- Invoices remain `CREATED`. Payment observation, verification, finality, reconciliation, receipts, fulfilment, wallet operations, transfers, and settlement are not implemented. No testnet or live network is connected.

The local admin sign-in is an isolated development convenience, not production authentication. It is process-local and unavailable when configuration is not explicitly local development. Do not deploy it.
