"""beliefs <noun> <verb> [--key value ...]   Generated from the registry. JSON to stdout, errors to stderr.
Use --key @file to read a value from a file. Exit codes: 0 ok, 1 bad input, 2 system error."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core import BeliefError, Store
from registry import REG, call


def main(argv):
    if len(argv) < 2 or "--help" in argv:
        print(__doc__ + "\n" + "\n".join(f"  beliefs {n.replace('_',' '):18} {' '.join('--'+k if k in r else '[--'+k+']' for k in p)}" for n, (_, _d, p, r, _f) in REG.items()))
        return 0 if "--help" in argv else 1
    name, args, rest = "_".join(argv[:2]), {}, argv[2:]
    try:
        props = REG.get(name, (0, 0, {}))[2]
        while rest:
            k = rest.pop(0)
            if not k.startswith("--"):
                raise BeliefError(f"expected --key, got {k!r}")
            k = k[2:].replace("-", "_"); t = props.get(k, {}).get("type")
            if t == "boolean" and (not rest or rest[0].startswith("--")):
                args[k] = True; continue
            if not rest:
                raise BeliefError(f"--{k} needs a value")
            v = rest.pop(0)
            if v.startswith("@"):
                v = open(v[1:], encoding="utf-8").read()
            args[k] = v if t in ("string", None) else json.loads(v)
        r = call(Store(), name, args)
        if name == "board_open":  # the screens live as long as this command does
            import threading
            print(json.dumps(r, indent=2), flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                return 0
        print(r["markdown"] if name == "report_show" else json.dumps(r, indent=2, ensure_ascii=False))
        return 0
    except (BeliefError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr); return 1
    except OSError as e:
        print(f"system error: {e}", file=sys.stderr); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
