"""HANDOFF.md writer for Tier-2 escalation (Vietnamese). One call writes the repo-root HANDOFF.md and a timestamped copy plus context pack in the vault.

Everything in the document is read from real state (git, SQLite, the vault); a value that cannot be read is reported as unavailable, never guessed.
"""
import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

URGENCY = {"CRITICAL": "KHẨN CẤP: module đã bị cô lập, cần người xử lý", "HIGH": "CAO: cần xử lý trước phiên giao dịch kế tiếp", "NORMAL": "BÌNH THƯỜNG: xử lý trong đợt rà soát cuối tuần"}


def git(root, *args):
    exe = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
    try:
        p = subprocess.run([exe, *args], cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        return p.stdout.strip() if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def compress_traceback(text, lines=50, width=300):
    """Last `lines` lines, each cut to `width` characters, with runs of identical lines collapsed."""
    out, last, repeat = [], None, 0
    for line in (text or "").splitlines()[-lines:]:
        line = line.rstrip()[:width]
        if line == last:
            repeat += 1
            continue
        if repeat:
            out.append(f"    ... (dòng trên lặp lại {repeat} lần)")
        out.append(line)
        last, repeat = line, 0
    if repeat:
        out.append(f"    ... (dòng trên lặp lại {repeat} lần)")
    return "\n".join(out)


def locations(text):
    """(file, line) pairs named in a Python traceback, innermost last, without duplicates."""
    seen, out = set(), []
    for path, line in re.findall(r'File "([^"]+)", line (\d+)', text or ""):
        if (path, line) not in seen and "<" not in path:
            seen.add((path, line))
            out.append((path, int(line)))
    return out


def positions(paper_db):
    """Open paper positions read straight from the ledger (read-only)."""
    if not Path(paper_db).exists():
        return None
    con = sqlite3.connect(f"{Path(paper_db).resolve().as_uri()}?mode=ro", uri=True)
    try:
        return [tuple(r) for r in con.execute("SELECT symbol, sum(remaining), round(sum(remaining * price) / sum(remaining), 2) FROM lots WHERE remaining > 0 GROUP BY symbol ORDER BY symbol")]
    except sqlite3.Error:
        return None
    finally:
        con.close()


def system_state(cfg, store, vault, now):
    root = cfg["root"]
    playbook = vault.playbook() if vault else None
    jobs = []
    for j in store.jobs():
        last = store.last_run(j["name"])
        jobs.append((j["name"], j["module"], "bật" if j["enabled"] else "tạm dừng", last["status"] if last else "chưa chạy", last["slot"] if last else "-", (last or {}).get("error_summary") or ""))
    tokens = [tuple(r) for r in store.con.execute("SELECT provider, tier, sum(prompt_tokens), sum(completion_tokens), max(budget_cap) FROM token_ledger WHERE date=? GROUP BY provider, tier", (now.date().isoformat(),))]
    breakers = [tuple(r) for r in store.con.execute("SELECT module_name, state, consecutive_failures, cooldown_until FROM circuit_breakers ORDER BY module_name")]
    return {"branch": git(root, "rev-parse", "--abbrev-ref", "HEAD"), "commit": git(root, "rev-parse", "--short", "HEAD"), "dirty": git(root, "status", "--porcelain"),
            "playbook": (playbook or {}).get("version"), "positions": positions(cfg["resolved"]["paper_db"]), "jobs": jobs, "tokens": tokens, "breakers": breakers}


def render(now, reason, urgency, module, state, scope, attempts, repro_cmd, verify_cmd, prompt):
    na = "không đọc được"
    L = [f"# HANDOFF - Chuyển giao xử lý cho Tier 2 (Anthropic / con người)", "", f"Tạo lúc: {now:%Y-%m-%d %H:%M:%S} (giờ Việt Nam) | Module: `{module}` | Chế độ giao dịch: PAPER_DEMO (không có lệnh thật)", ""]
    L += ["## 1. Lý do kích hoạt & Mức độ khẩn cấp", "", f"- **Lý do:** {reason}", f"- **Mức độ:** {URGENCY.get(urgency, urgency)}", ""]
    L += ["## 2. Trạng thái hệ thống hiện tại", "", f"- **Git branch:** `{state['branch'] or na}` tại commit `{state['commit'] or na}`" + (" (có thay đổi chưa commit)" if state["dirty"] else ""),
          f"- **Phiên bản playbook đang dùng:** {state['playbook'] or 'chưa có playbook'}"]
    pos = state["positions"]
    L.append("- **Vị thế giấy đang mở:** " + (na if pos is None else "không có" if not pos else "; ".join(f"{s} {int(q):,} cp, giá vốn {p}" for s, q, p in pos)))
    L += ["- **Trạng thái tác vụ (SQLite `job_runs`):**", "", "| Tác vụ | Module | Lịch | Lần chạy gần nhất | Khung giờ | Ghi chú |", "|---|---|---|---|---|---|"]
    L += [f"| {n} | {m} | {e} | {s} | {slot} | {str(err).splitlines()[0][:90] if err else ''} |" for n, m, e, s, slot, err in state["jobs"]]
    L += ["", "- **Bộ ngắt mạch:** " + ("chưa có bản ghi" if not state["breakers"] else "; ".join(f"{m}={s} ({n} lỗi liên tiếp" + (f", mở lại sau {c}" if c else "") + ")" for m, s, n, c in state["breakers"]))]
    L += ["- **Sổ token hôm nay:** " + ("chưa dùng token nào" if not state["tokens"] else "; ".join(f"{p}/{t}: {a + b:,} token ước tính (trần {cap or 'không đặt'})" for p, t, a, b, cap in state["tokens"])), ""]
    L += ["## 3. Phạm vi lỗi / Khối lượng dữ liệu cần xử lý", ""]
    if scope.get("files"):
        L += ["Vị trí trong mã nguồn:"] + [f"- `{p}` dòng {n}" for p, n in scope["files"]] + [""]
    if scope.get("dataset"):
        L += ["Khối lượng dữ liệu:", "", scope["dataset"], ""]
    if scope.get("pack"):
        L += ["Gói ngữ cảnh kèm theo:"] + [f"- `{p}`" for p in scope["pack"]] + [""]
    if scope.get("traceback"):
        L += ["50 dòng cuối của log lỗi (đã nén):", "", "```text", scope["traceback"], "```", ""]
    if not any(scope.get(k) for k in ("files", "dataset", "pack", "traceback")):
        L += ["Không có thông tin chi tiết ngoài lý do ở mục 1.", ""]
    L += ["## 4. Những gì Antigravity Pro đã thử & thất bại", ""] + ([f"{i}. {a}" for i, a in enumerate(attempts, 1)] or ["Chưa có lần thử nào ở Tier 1 (sự cố được chuyển thẳng lên Tier 2)."]) + [""]
    L += ["## 5. Lệnh tái hiện lỗi tối thiểu (Minimal Repro Command) & Tiêu chí nghiệm thu (Verification Command)", "", "Tái hiện:", "", "```powershell", repro_cmd, "```", "", "Nghiệm thu (phải thoát mã 0):", "", "```powershell", verify_cmd, "```", ""]
    L += ["## 6. Prompt sẵn dùng cho Anthropic", "", "```text", prompt, "```", ""]
    return "\n".join(L)


def generate(cfg, store, vault, now, reason, module, urgency="CRITICAL", traceback="", dataset=None, attempts=(), repro_cmd=None, verify_cmd=None, pack=None):
    """Write HANDOFF.md (repo root) and 04_Escalation_Handoffs/HANDOFF_<timestamp>.md (+ context pack files). Returns the paths.

    pack: {file name: text} saved next to the vault copy so the heavy model gets the exact data without re-fetching it.
    """
    stamp = f"{now:%Y%m%d_%H%M%S}"
    state = system_state(cfg, store, vault, now)
    files = locations(traceback)
    packed = []
    for name, text in (pack or {}).items():
        rel = f"04_Escalation_Handoffs/pack_{stamp}/{name}"
        vault.write_text(rel, text)
        packed.append(rel)
    repro_cmd = repro_cmd or f"python scripts/control.py run-once {module}"
    verify_cmd = verify_cmd or "python -m pytest -q"
    where = "\n".join(f"- {p} dòng {n}" for p, n in files[-6:]) or "- (xem mục 3)"
    prompt = (f"Bạn tiếp nhận một sự cố từ hệ thống MODEL-CK V5 (nghiên cứu và giao dịch giấy chứng khoán Việt Nam, chế độ PAPER_DEMO).\n"
              f"Module bị cô lập: {module}. Lý do: {reason}\n"
              f"Nhánh git: {state['branch']} @ {state['commit']}. Playbook: {state['playbook']}.\n"
              f"Vị trí liên quan:\n{where}\n"
              + (f"Gói dữ liệu: {', '.join(packed)} (trong thư mục vault data/vault_mirror).\n" if packed else "")
              + f"Việc cần làm:\n1. Đọc HANDOFF.md ở gốc repo (mục 3 và 4) và các file nêu trên.\n2. Tái hiện bằng: {repro_cmd}\n3. Tìm nguyên nhân gốc, sửa trên một nhánh riêng (không sửa thẳng nhánh chính, không đổi trading/safety.py).\n"
              f"4. Nghiệm thu bằng: {verify_cmd}\n5. Khi đạt, chạy: python scripts/control.py resume {module} để đóng bộ ngắt mạch.\n"
              f"Ràng buộc: không bật giao dịch thật, không xóa dữ liệu trong vault (chỉ chuyển vào _archive/), không bịa dữ liệu thị trường.")
    text = render(now, reason, urgency, module, state, {"files": files, "dataset": dataset, "pack": packed, "traceback": compress_traceback(traceback)}, list(attempts), repro_cmd, verify_cmd, prompt)
    root_path = Path(cfg["handoff_dir"]) / "HANDOFF.md"
    root_path.parent.mkdir(parents=True, exist_ok=True)
    root_path.write_text(text, encoding="utf-8")
    vault_rel = f"04_Escalation_Handoffs/HANDOFF_{stamp}.md"
    vault.write_text(vault_rel, text)
    store.put("last_handoff", {"at": now.isoformat(), "module": module, "reason": reason, "path": str(root_path), "vault_path": vault_rel}, now)
    return {"root_path": str(root_path), "vault_path": vault_rel, "pack": packed, "text": text}
