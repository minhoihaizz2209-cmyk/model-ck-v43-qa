"""Daily code health check with bounded auto-debugging (runs after the end-of-day report).

1. Run the test suite. Green: done.
2. Red and a Tier-1 model is available: at most `llm.max_debug_attempts` (3) repair attempts. Each attempt asks for ONE unified diff, refuses
   patches touching protected paths (safety lock, broker, orchestrator, older releases), applies it in a separate git worktree on a
   `fix/auto-<date>` branch, and re-runs the tests there. The main working tree is never modified and nothing is merged automatically.
3. Still red (or no model): escalate. HANDOFF.md is written, CRITICAL_ESCALATE is sent, and the daemon opens the breaker of this module only.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from alerts.handoff_generator import compress_traceback, git
from knowledge import llm as llm_mod

PROMPT = """Bộ kiểm thử của kho mã đang thất bại. Hãy đề xuất MỘT bản vá nhỏ nhất để sửa lỗi.
Quy tắc: chỉ trả về một khối ```diff``` dạng unified diff (git apply được, đường dẫn tương đối từ gốc repo). Không sửa các đường dẫn bị khóa: {protected}.
Không sửa file kiểm thử để lách lỗi. Nếu không chắc nguyên nhân, trả về đúng một dòng: NO_PATCH.

Kết quả kiểm thử (đã nén):
{output}
"""


def run_tests(cwd, command, timeout=1200, python=sys.executable):
    """Returns (passed, output tail). A timeout counts as a failure."""
    try:
        env = os.environ | {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}      # no .pyc files: a patched module is never shadowed by a stale cache, and the tree stays clean
        p = subprocess.run([python, *command], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL, env=env)
        return p.returncode == 0, (p.stdout + "\n" + p.stderr).strip()[-6000:]
    except subprocess.TimeoutExpired:
        return False, f"test run exceeded {timeout} s"


def patch_paths(diff):
    """Files a unified diff would touch."""
    out = set()
    for m in re.finditer(r"^(?:\+\+\+|---) (\S+)", diff, re.M):
        if m.group(1) != "/dev/null":
            out.add(re.sub(r"^[ab]/", "", m.group(1)))
    return sorted(out)


def extract_diff(reply):
    m = re.search(r"```(?:diff|patch)?\s*\n(.*?)```", reply, re.S)
    text = (m.group(1) if m else reply).strip()
    return text + "\n" if "+++ " in text and "@@" in text else None


def attempt_fix(ctx, root, workdir, branch, output, command, n):
    """One bounded repair attempt. Returns (fixed, description)."""
    protected = ctx.cfg["evolution"]["protected_paths"]
    try:
        reply = ctx.llm.complete(PROMPT.format(protected=", ".join(protected), output=compress_traceback(output, 80)))
    except (llm_mod.LLMUnavailable, llm_mod.TokenBudgetExceeded) as e:
        return False, f"Lần {n}: không gọi được Tier 1 ({type(e).__name__}: {e})"
    diff = extract_diff(reply)
    if not diff:
        return False, f"Lần {n}: Tier 1 không đưa ra bản vá hợp lệ"
    touched = patch_paths(diff)
    blocked = [p for p in touched if any(p.startswith(x) for x in protected) or p.startswith("tests/") or ".." in p or p.startswith("/") or ":" in p]
    if blocked:
        return False, f"Lần {n}: từ chối bản vá vì chạm vào đường dẫn bị khóa hoặc file kiểm thử: {', '.join(blocked)}"
    if not (workdir / ".git").exists():
        if git(root, "worktree", "add", "-B", branch, str(workdir), "HEAD") is None:
            return False, f"Lần {n}: không tạo được nhánh làm việc {branch}"
    patch = workdir / ".auto_fix.patch"
    patch.write_text(diff, encoding="utf-8", newline="\n")
    try:
        if git(workdir, "apply", "--whitespace=nowarn", patch.name) is None:
            return False, f"Lần {n}: bản vá không áp dụng được vào mã ({', '.join(touched)})"
        ok, out = run_tests(workdir, command)
        if not ok:
            git(workdir, "checkout", "--", ".")
            git(workdir, "clean", "-fdq", "--", *touched)
            return False, f"Lần {n}: đã áp dụng bản vá cho {', '.join(touched)} nhưng kiểm thử vẫn lỗi: {out.splitlines()[-1][:160] if out else ''}"
        patch.unlink()
        git(workdir, "add", "-A")
        git(workdir, "-c", "user.name=model-ck-autofix", "-c", "user.email=autofix@localhost", "commit", "-q", "-m", f"Auto-fix attempt {n}: {', '.join(touched)}")
        return True, f"Lần {n}: bản vá cho {', '.join(touched)} làm kiểm thử đạt; đã commit trên nhánh {branch} (chưa gộp)"
    finally:
        patch.unlink(missing_ok=True)


def run(ctx, slot, root=None, command=None):
    root = Path(root or ctx.cfg["root"])
    command = command or ctx.cfg["evolution"]["test_command"]
    ok, output = run_tests(root, command)
    if ok:
        return {"tests": "pass", "summary": "test suite green: " + (output.splitlines()[-1][:120] if output else "")}
    attempts, branch = [], f"fix/auto-{slot:%Y%m%d}"
    workdir = Path(ctx.cfg["resolved"]["experiments_dir"]) / f"fix_{slot:%Y%m%d}"
    if ctx.llm.available and git(root, "rev-parse", "--git-dir") is not None:
        workdir.parent.mkdir(parents=True, exist_ok=True)
        for n in range(1, ctx.cfg["llm"]["max_debug_attempts"] + 1):
            fixed, what = attempt_fix(ctx, root, workdir, branch, output, command, n)
            attempts.append(what)
            if fixed:
                git(root, "worktree", "remove", "--force", str(workdir))
                ctx.notify("WARN", "Kiểm thử lỗi, đã có bản vá chờ duyệt", f"{what}\nXem: git diff HEAD..{branch}. Hệ thống KHÔNG tự gộp bản vá.")
                return {"tests": "fixed_on_branch", "branch": branch, "attempts": attempts, "summary": f"tests red on main; candidate fix committed on {branch} after {n} attempt(s)"}
        if (workdir / ".git").exists():
            git(root, "worktree", "remove", "--force", str(workdir))
            shutil.rmtree(workdir, ignore_errors=True)
    else:
        attempts.append("Không thử sửa tự động: " + ("chưa cấu hình mô hình Tier 1" if not ctx.llm.available else "thư mục mã không phải kho git"))
    raise ctx.escalate(f"Bộ kiểm thử thất bại và {len([a for a in attempts if a.startswith('Lần')])} lần sửa tự động (tối đa {ctx.cfg['llm']['max_debug_attempts']}) không khắc phục được", "code_health",
                       traceback=output, attempts=attempts, repro_cmd="python " + " ".join(command), verify_cmd="python " + " ".join(command))
