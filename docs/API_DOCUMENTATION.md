# SmartGrocer REST API

The FastAPI REST API is mounted inside the existing HTTPS owner-dashboard server. It runs on the Main Till or standalone till at the same port as the dashboard (default `8800`) and requires no internet connection.

## Authentication

Owner and Admin accounts can log in with their existing staff PIN.

```text
POST /api/auth/login
Content-Type: application/json

{"staff_id": 3, "pin": "1234"}
```

The response contains a bearer token valid for 30 minutes. Requests extend the idle session expiry.

```text
Authorization: Bearer <access_token>
```

Cashiers cannot access protected Owner/Admin API routes. Existing account lockout and PIN verification rules apply.

## Public Endpoints

- `GET /api/system/health` - database integrity and invoice count
- `GET /docs` - interactive OpenAPI documentation
- `GET /openapi.json` - OpenAPI schema

## Protected Dashboard Endpoints

- `GET /api/dashboard/summary?start=YYYY-MM-DD&end=YYYY-MM-DD`
- `GET /api/sales/daily?start=YYYY-MM-DD&end=YYYY-MM-DD`
- `GET /api/sales/top-products?start=YYYY-MM-DD&end=YYYY-MM-DD&limit=15&by=sales`
- `GET /api/inventory/summary?limit=50`

The `by` top-product option accepts `sales`, `profit`, or `qty`. Date ranges are inclusive for `end` and use existing SmartGrocer KPI definitions.

## Response Format

Successful responses use a `data` envelope:

```json
{"data": {}}
```

Errors use FastAPI JSON responses with an appropriate HTTP status such as 401, 403, 423, or 422.

## Business Logic

The API reuses:

- `staff.verify_pin()` for authentication and lockout
- `dashboard.kpis` for sales, stock, customer, supplier, and financial figures
- `db.get_conn()` for SQLite connection and WAL behavior

The API is read-only in this first implementation. Sales, stock, customer, supplier, and financial mutation remains in the existing POS business functions until separate mutation endpoints are approved and tested.
