"""Run digital_engineer.na in the Dana runtime.

stdin:  {"cases": [features, ...], "rules": [...]}   (features may contain null = unknown)
stdout: a line "HXRESULT <json list>" with one {scores, fired, unknown} per case.
Run with a Python that has the `dana` package (e.g. ~/.cache/humanxai-dana/bin/python).
"""
import json
import sys
from pathlib import Path


def resolve(x):
    """Dana returns EagerPromise objects for some function results: unwrap them."""
    for attr in ("_wait_for_delivery", "_ensure_resolved"):
        if hasattr(x, attr) and not isinstance(x, (dict, list, str, int, float)):
            try:
                x = getattr(x, attr)()
            except Exception:  # noqa: BLE001
                pass
            break
    if isinstance(x, dict):
        return {str(k): resolve(v) for k, v in x.items()}
    if isinstance(x, list):
        return [resolve(v) for v in x]
    return x


def main():
    program = Path(sys.argv[1]).read_text()
    data = json.load(sys.stdin)
    cases = [{k: v for k, v in f.items() if v is not None} for f in data["cases"]]
    rules = [{"id": r["id"], "when": r["when"], "cause": r["cause"], "weight": r["weight"]} for r in data["rules"]]
    driver = (f"\nCASES = {json.dumps(cases)}\nRULES = {json.dumps(rules)}\n"
              "results = []\nfor f in CASES:\n    r = engineer.diagnose(f, RULES)\n    results.append(r)\nresults\n")
    from dana import DanaSandbox  # noqa: PLC0415  (heavy import, only here)

    res = DanaSandbox.execute_string_once(program + driver, filename="digital_engineer.na")
    if not res.success:
        print(f"Dana error: {res.error}", file=sys.stderr)
        sys.exit(2)
    out = resolve(res.result)
    for o in out:
        o["scores"] = {k: float(v) for k, v in o["scores"].items()}
    print("HXRESULT " + json.dumps(out))


if __name__ == "__main__":
    main()
