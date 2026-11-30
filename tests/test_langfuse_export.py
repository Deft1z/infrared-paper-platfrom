import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from infrared_extraction.langfuse_export import send_to_langfuse


@pytest.mark.parametrize("result", [{}, {"partialSuccess": {"rejectedSpans": "1"}}])
def test_otlp_request_to_loopback(monkeypatch, result):
    received = {}

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            received.update(path=self.path, headers=self.headers,
                            data=json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result).encode("utf-8"))

        def log_message(self, *args):
            pass

    payload = {"resourceSpans": [{"scopeSpans": []}]}
    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        worker = threading.Thread(target=server.handle_request, daemon=True)
        worker.start()
        monkeypatch.setenv("LANGFUSE_BASE_URL", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "local-test")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "local-secret")
        if result:
            with pytest.raises(ValueError, match="partial success"):
                send_to_langfuse(payload)
        else:
            send_to_langfuse(payload)
        worker.join(2)
    assert received["data"] == payload
    assert received["path"] == "/api/public/otel/v1/traces"
    assert received["headers"]["x-langfuse-ingestion-version"] == "4"
    assert received["headers"]["Authorization"] == "Basic " + base64.b64encode(b"local-test:local-secret").decode()
