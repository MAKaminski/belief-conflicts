"""The screens, served to this computer only. One page (board.html); every action goes through the same registry as the chat and the CLI."""
import json, os, secrets, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from core import BeliefError
from registry import call

ALLOWED = {"board_data", "conflicts_resolve", "conflicts_reopen", "fixes_list"}
HERE = os.path.dirname(os.path.abspath(__file__))
HEAD = '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0}[hidden]{display:none!important}</style></head><body>'
_running = {}


def start(store, subject, show=True):
    if subject not in _running:
        token = secrets.token_urlsafe(24)

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, kind):
                self.send_response(code)
                for k, v in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"}.items():
                    self.send_header(k, v)
                self.end_headers(); self.wfile.write(body)

            def _local(self):  # stops other sites reaching this port through a renamed host
                return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

            def do_GET(self):
                if not self._local() or self.path != "/":
                    return self._send(404, b"not found", "text/plain")
                page = open(os.path.join(HERE, "board.html"), encoding="utf-8").read()
                self._send(200, (HEAD + "<script>window.BELIEFS_LOCAL=true</script>" + page + "</body></html>").encode(), "text/html; charset=utf-8")

            def do_POST(self):
                if not self._local() or not secrets.compare_digest(self.headers.get("X-Token", ""), token):
                    return self._send(403, b'{"error":"open the board again from Claude"}', "application/json")
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > 100_000:
                        raise BeliefError("too large")
                    q = json.loads(self.rfile.read(n))
                    if q.get("name") not in ALLOWED:
                        raise BeliefError("not available here")
                    code, out = 200, call(store, q["name"], {**(q.get("args") or {}), "subject": subject})
                except (BeliefError, ValueError, AttributeError) as e:
                    code, out = 400, {"error": str(e)}
                self._send(code, json.dumps(out, ensure_ascii=False).encode(), "application/json")

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        _running[subject] = f"http://127.0.0.1:{srv.server_port}/#t={token}"
    if show and not os.environ.get("BELIEFS_NO_BROWSER"):
        webbrowser.open(_running[subject])
    return _running[subject]
