"""Vòng sửa lỗi có kiểm soát.

  python -m v41.repair check                                      # RUN, OBSERVE, DETECT, CLASSIFY: chạy mọi nhóm test, ghi lỗi
  python -m v41.repair try PATCH --name "..." --cause "..." [--repro tests.test_x.Class.test_y]

Công cụ KHÔNG tự nghĩ ra bản vá: bản vá (unified diff) do Claude Code hoặc người viết. Công cụ lo phần không được làm ẩu:
thử trong một Git worktree tạm, so trước và sau, nhận thì commit, hỏng thì bỏ. Bản đang chạy không bị đụng tới cho đến khi mọi test đạt.
Bản vá bị từ chối ngay nếu chạm vào dữ liệu, bản gốc, chính công cụ này, giao thức thí nghiệm, hoặc xóa dòng trong test.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from v4 import core
from .store import stamp

ROOT = core.ROOT
LOG = ROOT / "reports" / "v41" / "repairs.jsonl"
GROUPS = {"unit": ["tests.test_v4.Data", "tests.test_v4.TradingRules", "tests.test_v41.Windows", "tests.test_v41.Store", "tests.test_v42.Schema", "tests.test_v42.Ingest", "tests.test_v43.Rules", "tests.test_v43.Budget", "tests.test_v43.News", "tests.test_v43.SSI",
                   "tests.test_v43_qa.Rules", "tests.test_v43_qa.Budget", "tests.test_v43_qa.News", "tests.test_v43_qa.SSI"],
          "integration": ["tests.test_v4.Host", "tests.test_v4.Guard", "tests.test_v41_server", "tests.test_v42.Pipeline", "tests.test_v42.Web", "tests.test_v42.Live", "tests.test_v42.Portfolio", "tests.test_v43.Ledger", "tests.test_v43.Web", "tests.test_v43_qa.Ledger", "tests.test_v43_qa.Worker"],
          "regression": ["tests.test_v4.Forecast", "tests.test_v41.NoLookAhead", "tests.test_v41.Learning", "tests.test_v41.Golden", "tests.test_v41.Measure",
                         "tests.test_v41.Calibration", "tests.test_v41.HoldoutOnce", "tests.test_v42.Backtest", "tests.test_v42.GeminiQA"]}
FORBIDDEN = re.compile(r"^(data/|cloud_original/|v41/repair\.py|docs/v4\.1/PROTOCOL\.md|reports/|\.git)")
CLASSES = [("CU_PHAP", r"SyntaxError|IndentationError"), ("THIEU_MODULE", r"ModuleNotFoundError|ImportError"), ("DU_LIEU", r"sqlite3\.|IntegrityError"),
           ("MANG", r"URLError|ConnectionRefused|HTTPError"), ("SAI_KET_QUA", r"AssertionError"), ("LOI_CHAY", r"\w+Error")]


def git(*a, cwd=ROOT, check=True):
    exe = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    r = subprocess.run([exe, *a], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise RuntimeError(f"git {a[0]}: {r.stderr.strip()[-400:]}")
    return r.stdout.strip() if check else r


def run_test(name, cwd):
    t = time.time()
    env = dict(os.environ, PYTHONUTF8="1", PYTHONPATH=str(cwd), PYTHONDONTWRITEBYTECODE="1")
    try:
        r = subprocess.run([sys.executable, "-m", "unittest", name], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        ok, text = r.returncode == 0, r.stderr
    except subprocess.TimeoutExpired:
        ok, text = False, "TimeoutError: quá 120 giây"
    cls = None if ok else next((c for c, pat in CLASSES if re.search(pat, text)), "KHAC")
    return {"test": name, "ok": ok, "seconds": round(time.time() - t, 1), "class": cls, "detail": "" if ok else text.strip()[-600:]}


def suite(cwd):
    names = [(g, n) for g, v in GROUPS.items() for n in v]
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(lambda x: run_test(x[1], cwd) | {"group": x[0]}, names))
    return res


def touched(patch):
    return sorted({m for m in re.findall(r"^(?:\+\+\+ b/|--- a/)(.+)$", patch, re.M)})


def screen(patch):
    files = touched(patch)
    if not files:
        return files, "không đọc được file nào trong bản vá"
    bad = [f for f in files if FORBIDDEN.match(f) or ".." in f]
    if bad:
        return files, f"chạm vào vùng cấm: {bad}"
    cur = None
    for line in patch.splitlines():
        if line.startswith("--- a/"):
            cur = line[6:]
        elif cur and cur.startswith("tests/") and line.startswith("-") and not line.startswith("---") and line[1:].strip():
            return files, f"xóa hoặc sửa dòng trong {cur}: không được làm yếu test"
    return files, None


def record(entry):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in entry.items() if k != "patch"}, ensure_ascii=False, indent=1))
    return 0 if entry["decision"] in ("NHAN", "KHONG_LOI") else 1


def attempt(patch_path, name, cause, repro=None):
    patch = Path(patch_path).read_text(encoding="utf-8")
    e = {"at": stamp(), "name": name, "cause": cause, "files": [], "repro": repro, "patch": patch, "decision": "TU_CHOI"}
    e["files"], why = screen(patch)
    if why:
        return record(e | {"reason": why})
    if git("status", "--porcelain", "--", *e["files"]):
        return record(e | {"reason": "file cần vá đang có thay đổi chưa commit"})
    e["backup_commit"] = git("rev-parse", "HEAD")
    tmp = Path(tempfile.mkdtemp(prefix="ck_repair_")) / "tree"
    try:
        git("worktree", "add", "--detach", str(tmp), "HEAD")
        before = suite(tmp)
        e["before"] = {"pass": sum(r["ok"] for r in before), "total": len(before)}
        applied = subprocess.run([shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe", "apply", "--whitespace=nowarn", str(Path(patch_path).resolve())],
                                 cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if applied.returncode:
            return record(e | {"reason": f"không áp được bản vá: {applied.stderr.strip()[-300:]}"})
        if repro:                                      # test tái hiện phải HỎNG trên code cũ, ĐẠT trên code mới
            code = [f for f in e["files"] if not f.startswith("tests/")]
            new = {f: (tmp / f).read_bytes() for f in code if (tmp / f).exists()}
            git("checkout", "HEAD", "--", *[f for f in code if git("ls-files", f, cwd=tmp)], cwd=tmp)
            old = run_test(repro, tmp)
            for f, b in new.items():
                (tmp / f).write_bytes(b)
            fixed = run_test(repro, tmp)
            e["repro_before"], e["repro_after"], e["class"] = old["ok"], fixed["ok"], old["class"]
            if old["ok"]:
                return record(e | {"reason": "test tái hiện không hỏng trên code cũ: chưa chứng minh được lỗi"})
            if not fixed["ok"]:
                return record(e | {"reason": "bản vá không sửa được lỗi", "detail": fixed["detail"]})
        after = suite(tmp)
        e["after"] = {"pass": sum(r["ok"] for r in after), "total": len(after)}
        broken = [r for r in after if not r["ok"]]
        if broken:
            return record(e | {"reason": "hỏng test: " + ", ".join(r["test"] for r in broken), "detail": broken[0]["detail"]})
        git("apply", "--whitespace=nowarn", str(Path(patch_path).resolve()))
        git("add", "--", *e["files"])
        git("commit", "-q", "-m", f"repair: {name}", "--", *e["files"])
        return record(e | {"decision": "NHAN", "reason": "mọi test đạt", "commit": git("rev-parse", "HEAD"), "rollback": f"git revert {git('rev-parse', '--short', 'HEAD')}"})
    finally:
        git("worktree", "remove", "--force", str(tmp), check=False)
        shutil.rmtree(tmp.parent, ignore_errors=True)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    p = sub.add_parser("try")
    p.add_argument("patch")
    p.add_argument("--name", required=True)
    p.add_argument("--cause", required=True)
    p.add_argument("--repro")
    a = ap.parse_args()
    if a.cmd == "try":
        return attempt(a.patch, a.name, a.cause, a.repro)
    res = suite(ROOT)
    bad = [r for r in res if not r["ok"]]
    for r in res:
        print("ĐẠT " if r["ok"] else "HỎNG", f"{r['seconds']:5.1f}s", r["group"], r["test"], r["class"] or "")
    if bad:
        return record({"at": stamp(), "name": "phát hiện lỗi", "cause": "chưa điều tra", "files": [], "patch": "", "decision": "CAN_SUA", "failures": bad, "reason": f"{len(bad)} nhóm hỏng"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
