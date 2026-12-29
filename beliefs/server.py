"""MCP server over stdio (newline-delimited JSON-RPC). Standard library only, so there is nothing to install."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core import BeliefError, Store
from registry import REG, call

VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


def handle(msg, store):
    m, i = msg.get("method"), msg.get("id")
    if i is None:
        return None
    ok = lambda r: {"jsonrpc": "2.0", "id": i, "result": r}
    if m == "initialize":
        want = (msg.get("params") or {}).get("protocolVersion")
        return ok({"protocolVersion": want if want in VERSIONS else VERSIONS[0], "capabilities": {"tools": {}}, "serverInfo": {"name": "beliefs", "version": "0.2.0"}})
    if m == "ping":
        return ok({})
    if m == "tools/list":
        return ok({"tools": [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": r, "additionalProperties": False}} for n, (_, d, p, r, _f) in REG.items()]})
    if m == "tools/call":
        p = msg.get("params") or {}
        try:
            text, err = json.dumps(call(store, p.get("name"), p.get("arguments") or {}), ensure_ascii=False), False
        except BeliefError as e:
            text, err = str(e), True
        except Exception as e:
            print(f"internal error: {e!r}", file=sys.stderr); text, err = f"internal error: {type(e).__name__}", True
        return ok({"content": [{"type": "text", "text": text}], "isError": err})
    return {"jsonrpc": "2.0", "id": i, "error": {"code": -32601, "message": f"method not found: {m}"}}


def main():
    store = Store()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
            out = handle(msg, store) if isinstance(msg, dict) else {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
        except json.JSONDecodeError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if out:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n"); sys.stdout.flush()


if __name__ == "__main__":
    main()
