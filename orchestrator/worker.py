"""Isolated job worker: python -m orchestrator.worker <job> --slot ISO --run-id N --result FILE

Runs exactly one job in its own process and reports through the result file plus the exit code (0 done, 75 deferred, 76 escalated, else failed).
"""
import argparse
import datetime as dt
import json
import sys
import traceback

from .outcomes import EXIT_DEFERRED, EXIT_ESCALATED, Deferred, Escalated


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("job")
    ap.add_argument("--slot", required=True)
    ap.add_argument("--run-id", type=int, default=0)
    ap.add_argument("--result")
    a = ap.parse_args(argv)

    def report(payload, code):
        if a.result:
            with open(a.result, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, default=str)
        print(json.dumps(payload, ensure_ascii=False, default=str))
        return code

    from workflows import registry                     # imported here so an import error is reported as a job failure, with a traceback
    from workflows.context import Context
    ctx = Context.build(job=a.job, run_id=a.run_id)
    try:
        out = registry.run(a.job, ctx, dt.datetime.fromisoformat(a.slot)) or {}
        return report({"status": "DONE", "tokens": ctx.tokens_used, **out}, 0)
    except Deferred as e:
        return report({"status": "DEFERRED", "reason": str(e), "tokens": ctx.tokens_used}, EXIT_DEFERRED)
    except Escalated as e:
        return report({"status": "ESCALATED", "reason": str(e), "artifact": e.handoff_path, "tokens": ctx.tokens_used}, EXIT_ESCALATED)
    except Exception:
        traceback.print_exc()
        return report({"status": "FAILED", "tokens": ctx.tokens_used}, 1)
    finally:
        ctx.close()


if __name__ == "__main__":
    sys.exit(main())
