# Copyright 2026 CNOE
# SPDX-License-Identifier: Apache-2.0

"""
Thin typed wrapper around SigNoz query-service's HTTP API.

Verified 2026-11-30 against a live self-hosted SigNoz v0.151.0 instance
(`https://fjkn4x4s.kendralabs.com`, Cloudflare Access-protected):

- `GET /api/v1/health` - confirmed, returns `{"status": "ok"}`.
- `GET /api/v1/services` - WRONG, does not exist in this version (falls
  through to the SPA's index.html). The real endpoint is
  `POST /api/v2/services` with a JSON body `{"start": "<epoch_ms>", "end":
  "<epoch_ms>"}` - note `start`/`end` must be strings, not JSON numbers
  (`strconv.ParseUint` on the server side rejects a bare int or an ISO
  timestamp).
- `POST /api/v3/query_range` (`query_traces`/`query_logs` below) -
  STILL UNVERIFIED. `compositeQuery.queryType: "traces"`/`"logs"` is
  rejected ("invalid query type") - this version wants `queryType:
  "builder"` with the signal selected via each builder query's
  `dataSource`, plus a non-empty `aggregateOperator` (e.g. `"noop"` for a
  raw list panel) and a `selectColumns` list for `panelType: "list"` (the
  exact column shape wasn't pinned down - no real trace/log data exists
  yet to validate against, since nothing in this platform emits OTel
  traces/logs today). Treat these two functions' payloads as still broken
  until re-tested once CAIPE has real instrumented traffic to query.

Cloudflare Access: this app sits behind Access, so every request needs
`CF-Access-Client-Id`/`CF-Access-Client-Secret` headers from a Service
Token with a Service Auth policy on the app - plain `SIGNOZ_QUERY_SERVICE_URL`
reachability is not enough on its own. See `OBSERVABILITY_OPS_CF_ACCESS_*`
env vars.

Same error-return convention as other agents' API wrappers (e.g.
argocd/tools/api_v1_applications.py's `make_api_request`): on any failure
this module returns a plain dict shaped like `{"error": "..."}` rather than
raising, so a calling MCP tool can hand the error straight back to the
caller without a try/except at every call site.
"""

import logging
import os
import time
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = float(os.getenv("OBSERVABILITY_OPS_HTTP_TIMEOUT", "30"))


def _auth_headers() -> Dict[str, str]:
    headers = {}
    client_id = os.getenv("CF_ACCESS_CLIENT_ID")
    client_secret = os.getenv("CF_ACCESS_CLIENT_SECRET")
    if client_id and client_secret:
        headers["CF-Access-Client-Id"] = client_id
        headers["CF-Access-Client-Secret"] = client_secret
    return headers


def _base_url() -> Optional[str]:
    url = os.getenv("SIGNOZ_QUERY_SERVICE_URL")
    return url.rstrip("/") if url else None


async def _get(path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base_url = _base_url()
    if not base_url:
        return {"error": "SIGNOZ_QUERY_SERVICE_URL is not configured"}

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers=_auth_headers()) as client:
            response = await client.get(f"{base_url}{path}", params=params)
            response.raise_for_status()
            return {"data": response.json()}
    except httpx.HTTPStatusError as e:
        logger.error(f"SigNoz query-service GET {path} failed: {e}")
        return {"error": f"SigNoz query-service returned {e.response.status_code}: {e.response.text}"}
    except httpx.HTTPError as e:
        logger.error(f"SigNoz query-service GET {path} failed: {e}")
        return {"error": f"SigNoz query-service request failed: {e}"}


async def _post(path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    base_url = _base_url()
    if not base_url:
        return {"error": "SIGNOZ_QUERY_SERVICE_URL is not configured"}

    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, headers=_auth_headers()) as client:
            response = await client.post(f"{base_url}{path}", json=payload)
            response.raise_for_status()
            return {"data": response.json()}
    except httpx.HTTPStatusError as e:
        logger.error(f"SigNoz query-service POST {path} failed: {e}")
        return {"error": f"SigNoz query-service returned {e.response.status_code}: {e.response.text}"}
    except httpx.HTTPError as e:
        logger.error(f"SigNoz query-service POST {path} failed: {e}")
        return {"error": f"SigNoz query-service request failed: {e}"}


async def get_service_health() -> Dict[str, Any]:
    """
    Hit query-service's health endpoint and the services list endpoint,
    returning both. Confirmed against a live instance - see module
    docstring: services is POST /api/v2/services, not GET /api/v1/services.
    """
    health = await _get("/api/v1/health")
    if "error" in health:
        return health

    window = _lookback_window_ms(30)
    services = await _post("/api/v2/services", window)
    return {
        "health": health.get("data"),
        "services": services.get("data") if "error" not in services else None,
        "services_error": services.get("error"),
    }


def _lookback_window_ms(lookback_minutes: int) -> Dict[str, str]:
    # query-service's start/end fields are parsed server-side with
    # strconv.ParseUint - a JSON number or an ISO timestamp are both
    # rejected, it must be the epoch-millisecond value as a string.
    end_ms = int(time.time() * 1000)
    start_ms = end_ms - (lookback_minutes * 60 * 1000)
    return {"start": str(start_ms), "end": str(end_ms)}


async def query_traces(service_name: str, lookback_minutes: int = 60, limit: int = 20) -> Dict[str, Any]:
    """
    Query recent traces for a service via query-service's v3 query_range
    API.

    STILL UNVERIFIED past `queryType`/`aggregateOperator` - see module
    docstring. `queryType: "builder"` + a non-empty `aggregateOperator`
    get past query-service's input validation (confirmed 2026-11-30
    against a live instance), but panelType "list" then rejects for an
    empty `selectColumns` - no real trace data existed yet to work out the
    right column list against. Re-test once CAIPE emits real traces.

    Args:
        service_name: The service name as reported by `get_service_health`.
        lookback_minutes: How far back to look, in minutes.
        limit: Max number of trace results to return.
    """
    window = _lookback_window_ms(lookback_minutes)
    payload = {
        "start": window["start"],
        "end": window["end"],
        "compositeQuery": {
            "queryType": "builder",
            "panelType": "list",
            "builderQueries": {
                "A": {
                    "dataSource": "traces",
                    "queryName": "A",
                    "aggregateOperator": "noop",
                    "expression": "A",
                    "filters": {
                        "op": "AND",
                        "items": [{"key": {"key": "serviceName"}, "op": "=", "value": service_name}],
                    },
                    "limit": limit,
                }
            },
        },
    }
    return await _post("/api/v3/query_range", payload)


async def query_logs(
    service_name: str,
    lookback_minutes: int = 60,
    limit: int = 50,
    query_filter: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Query recent logs for a service via query-service's v3 query_range API.

    STILL UNVERIFIED - same `queryType`/`aggregateOperator`/`selectColumns`
    gap as `query_traces`, see its docstring and the module docstring.

    Args:
        service_name: The service name to filter logs by.
        lookback_minutes: How far back to look, in minutes.
        limit: Max number of log lines to return.
        query_filter: Optional free-text filter passed through to
            query-service as an additional "contains" filter on the log
            body. Never built into a raw SQL/shell string - query-service
            itself turns this structured filter object into its own
            ClickHouse query.
    """
    window = _lookback_window_ms(lookback_minutes)
    filter_items = [{"key": {"key": "service.name"}, "op": "=", "value": service_name}]
    if query_filter:
        filter_items.append({"key": {"key": "body"}, "op": "contains", "value": query_filter})

    payload = {
        "start": window["start"],
        "end": window["end"],
        "compositeQuery": {
            "queryType": "builder",
            "panelType": "list",
            "builderQueries": {
                "A": {
                    "dataSource": "logs",
                    "queryName": "A",
                    "aggregateOperator": "noop",
                    "expression": "A",
                    "filters": {"op": "AND", "items": filter_items},
                    "limit": limit,
                }
            },
        },
    }
    return await _post("/api/v3/query_range", payload)
