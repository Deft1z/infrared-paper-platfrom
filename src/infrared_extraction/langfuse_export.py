"""Submit a completed paper trace to a configured Langfuse OTLP/HTTP receiver."""

import base64
import ipaddress
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _StayAtEndpoint(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_to_langfuse(payload: dict) -> None:
    base = os.environ.get("LANGFUSE_BASE_URL", "").strip().rstrip("/")
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    if not (base and public_key and secret_key):
        raise ValueError("Set LANGFUSE_BASE_URL, LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY for this project.")
    parts = urlsplit(base)
    host = parts.hostname or ""
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if not host or parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("LANGFUSE_BASE_URL must be a server URL without embedded credentials, query or fragment.")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise ValueError("Use HTTPS for a remote Langfuse receiver, or HTTP on loopback.")
    credential = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode("ascii")
    request = Request(base + "/api/public/otel/v1/traces",
                      data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Authorization": "Basic " + credential, "Content-Type": "application/json",
                               "Accept": "application/json", "x-langfuse-ingestion-version": "4"})
    try:
        with build_opener(_StayAtEndpoint()).open(request, timeout=30) as response:
            if response.status != 200:
                raise ValueError(f"Unexpected OTLP HTTP status {response.status}.")
            result = json.loads(response.read() or b"{}")
    except HTTPError as exc:
        raise ValueError(f"Langfuse rejected the request (HTTP {exc.code}).") from exc
    except (URLError, TimeoutError) as exc:
        raise ValueError("Unable to reach the configured Langfuse endpoint.") from exc
    if not isinstance(result, dict):
        raise ValueError("Unexpected OTLP response body.")
    partial = result.get("partialSuccess") or {}
    if int(partial.get("rejectedSpans") or 0) or partial.get("errorMessage"):
        raise ValueError("Langfuse reported partial success. Inspect the receiving project's ingestion log.")
