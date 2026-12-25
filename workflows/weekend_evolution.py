"""Weekend strategy evolution (Saturday, deadline Sunday 21:00). The live playbook is never edited in place.

Flow: read Friday's audit -> derive ONE bounded candidate from that evidence -> write it to an experiment workspace and a git branch
exp/week-YYYY-Wxx -> walk-forward both champion and candidate on data that ends before the audit week -> promotion gate.
The gate passes only if ALL hold: (1) zero look-ahead reads and zero market-rule violations, (2) out-of-sample risk-adjusted return at least
matches the champion and max drawdown does not worsen beyond the slack, (3) the full test suite is green.
Pass: the candidate becomes the active playbook with a version bump (the old one is archived by the vault). Fail: nothing changes (rollback).
Evidence that calls for more than a parameter change is escalated to Tier 2 through HANDOFF.md.
"""
import copy
import datetime as dt
import json
from pathlib import Path

import yaml

from alerts.handoff_generator import git
from backtest.walk_forward import walk_forward
from trading import strategy

from . import self_check
from .friday_audit import week_bounds
from .weekly_pipeline import ERROR_VI, ensure_playbook, pct

MIN_EVIDENCE = 10            # resolved forecasts in the audited week below which no change is proposed
OVERHAUL_BRIER = 0.30        # this bad for OVERHAUL_WEEKS audited weeks in a row means tuning is not the answer
OVERHAUL_WEEKS = 3


def propose(audit, champion):
    """One bounded change derived from the dominant error class of the audited week. Returns (candidate or None, reason in Vietnamese)."""
    f = audit["forecast"]
    if f["resolved"] < MIN_EVIDENCE:
        return None, f"Chỉ có {f['resolved']} dự báo đến hạn trong tuần (cần ít nhất {MIN_EVIDENCE}): chưa đủ bằng chứng để đổi chiến lược."
    errors = {k: v for k, v in f["errors"].items() if v}
    if not errors:
        return None, "Không có lỗi dự báo nào được ghi nhận trong tuần: giữ nguyên chiến lược."
    top = max(errors, key=errors.get)
    c = copy.deepcopy(champion)
    s, e, z = c["signal"], c["exit"], c["sizing"]
    if top == "technical_false_signal":
        s["min_momentum"] = round(min(0.30, s["min_momentum"] + 0.02), 4)
        what = f"nâng ngưỡng động lượng tối thiểu lên {s['min_momentum']:.2f} để lọc tín hiệu yếu"
    elif top in ("regime_mismatch", "macro_miss"):
        if s["regime_filter"]:
            z["target_weight"] = round(max(0.02, z["target_weight"] * 0.8), 4)
            what = f"giảm tỷ trọng mỗi vị thế xuống {z['target_weight']:.2%}"
        else:
            s["regime_filter"] = True
            what = "bật bộ lọc xu hướng VN-Index (chỉ mua khi chỉ số trên MA50)"
    elif top == "sizing_error":
        e["stop_loss"] = round(min(0.20, e["stop_loss"] + 0.01), 4)
        z["target_weight"] = round(max(0.02, z["target_weight"] * 0.9), 4)
        what = f"nới điểm dừng lỗ lên {e['stop_loss']:.0%} và giảm tỷ trọng xuống {z['target_weight']:.2%}"
    else:                                                     # news_lag: prices moved on news the rules cannot see; be less confident, do not chase
        c["forecast"]["confidence_cap"] = round(max(0.5, c["forecast"]["confidence_cap"] - 0.03), 4)
        what = f"hạ trần độ tin cậy dự báo xuống {c['forecast']['confidence_cap']:.2f}"
    c["version"] = strategy.bump(champion["version"], "minor")
    c["description"] = f"Ứng viên tuần {audit['week']}: {what}"
    return c, f"Lỗi nổi bật: {ERROR_VI[top]} ({errors[top]}/{f['resolved'] - f['hits']} dự báo sai). Đề xuất: {what}."


def needs_overhaul(ctx, day):
    """True when the last OVERHAUL_WEEKS audits all show a Brier score worse than OVERHAUL_BRIER on enough forecasts."""
    audits = []
    for rel in sorted(ctx.vault.list("03_Weekly_Reviews", "audit_*.json"))[-OVERHAUL_WEEKS:]:
        audits.append(json.loads(ctx.vault.read_text(rel)))
    bad = [a for a in audits if a["forecast"]["resolved"] >= MIN_EVIDENCE and (a["forecast"]["brier"] or 0) > OVERHAUL_BRIER]
    return len(audits) == OVERHAUL_WEEKS and len(bad) == OVERHAUL_WEEKS, audits


def gate(champion_res, candidate_res, cfg):
    """Gates 1 and 2 (cheap, no test run). Returns the list of failed-gate reasons in Vietnamese."""
    ev, fails = cfg["evolution"], []
    a, b = champion_res["aggregate"], candidate_res["aggregate"]
    if candidate_res["leakage_violations"] or not all(candidate_res["leakage_checks"].values()):
        fails.append(f"Rò rỉ dữ liệu: {candidate_res['leakage_violations']} lần đọc dữ liệu tương lai (yêu cầu 0)")
    if candidate_res["rule_violations"]:
        fails.append(f"Vi phạm luật thị trường Việt Nam: {candidate_res['rule_violations']} (yêu cầu 0)")
    if fails:
        return fails                                          # a leaky backtest's performance numbers mean nothing: stop here
    if b["trades"] < ev["min_trades"]:
        fails.append(f"Quá ít giao dịch ngoài mẫu: {b['trades']} (cần ít nhất {ev['min_trades']})")
    if b["sharpe"] < a["sharpe"]:
        fails.append(f"Lợi nhuận điều chỉnh rủi ro ngoài mẫu kém hơn bản đang dùng: Sharpe {b['sharpe']:.2f} so với {a['sharpe']:.2f}")
    if b["max_drawdown"] > a["max_drawdown"] + ev["max_drawdown_slack"]:
        fails.append(f"Sụt giảm tối đa xấu đi quá ngưỡng: {b['max_drawdown']:.2%} so với {a['max_drawdown']:.2%} (cho phép thêm {ev['max_drawdown_slack']:.0%})")
    return fails


def record_branch(root, branch, workspace, candidate_text, message):
    """Commit the candidate file on its own branch through a temporary worktree. The main checkout is never touched. Returns the commit or None."""
    if git(root, "rev-parse", "--git-dir") is None:
        return None
    tree = workspace / "_worktree"
    if git(root, "worktree", "add", "-B", branch, str(tree), "HEAD") is None:
        return None
    try:
        (tree / "strategy_playbook_candidate.yaml").write_text(candidate_text, encoding="utf-8", newline="\n")
        git(tree, "add", "-f", "strategy_playbook_candidate.yaml")
        git(tree, "-c", "user.name=model-ck-evolution", "-c", "user.email=evolution@localhost", "commit", "-q", "-m", message)
        return git(tree, "rev-parse", "--short", "HEAD")
    finally:
        git(root, "worktree", "remove", "--force", str(tree))


def evaluate(ctx, week, day, champion, candidate, reason, test_runner=None, git_root=None, allow_lag_zero=False):
    """Run one candidate through workspace, branch, walk-forward and the promotion gate. Returns the verdict dict; promotes or rolls back."""
    cfg, ev, now = ctx.cfg, ctx.cfg["evolution"], ctx.now()
    branch = f"exp/week-{week}"
    workspace = Path(cfg["resolved"]["experiments_dir"]) / f"exp_week-{week}" / candidate["version"].replace(".", "_")
    workspace.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(candidate, allow_unicode=True, sort_keys=False)
    (workspace / "strategy_playbook_candidate.yaml").write_text(text, encoding="utf-8", newline="\n")
    commit = record_branch(git_root or cfg["root"], branch, workspace, text, f"Candidate playbook {candidate['version']} for {week}")
    verdict = {"week": week, "branch": branch, "branch_commit": commit, "workspace": str(workspace), "champion_version": champion["version"], "candidate_version": candidate["version"], "reason": reason,
               "evaluated_at": now.isoformat(), "promoted": False, "failed_gates": [], "tests": "not run"}
    problems = strategy.validate(candidate, allow_lag_zero=allow_lag_zero)
    if problems:
        verdict["failed_gates"] = ["Playbook ứng viên không hợp lệ: " + "; ".join(problems)]
    else:
        cutoff = (week_bounds(day)[0] - dt.timedelta(days=1)).isoformat()         # evaluation data ends before the week whose evidence produced the candidate
        args = (cfg["resolved"]["research_db"],), dict(end=cutoff, paper_cfg=cfg["paper"], folds=ev["folds"], fold_sessions=ev["fold_sessions"], purge=ev["purge_sessions"], holidays=ctx.holidays, market_db=cfg["resolved"]["market_db"])
        champ = walk_forward(args[0][0], champion, **args[1])
        cand = walk_forward(args[0][0], candidate, **args[1])
        verdict |= {"cutoff": cutoff, "windows": cand["windows"], "champion": champ["aggregate"], "candidate": cand["aggregate"], "leakage_violations": cand["leakage_violations"], "rule_violations": cand["rule_violations"]}
        verdict["failed_gates"] = gate(champ, cand, cfg)
        if not verdict["failed_gates"]:                                           # the expensive gate runs last, and only for a candidate that earned it
            ok, out = (test_runner or (lambda: self_check.run_tests(cfg["root"], ev["test_command"])))()
            verdict["tests"] = "pass" if ok else "fail"
            if not ok:
                verdict["failed_gates"].append("Bộ kiểm thử không đạt 100%: " + (out.splitlines()[-1][:160] if out else ""))
    if verdict["failed_gates"]:
        ctx.vault.add_lesson(f"{week}: ứng viên {candidate['version']} bị loại, giữ {champion['version']}. " + " | ".join(verdict["failed_gates"]), now)
        ctx.notify("WARN", f"Tiến hóa tuần {week}: giữ nguyên playbook {champion['version']}", f"Ứng viên {candidate['version']} bị loại (hoàn tác an toàn, playbook đang dùng không đổi):\n- " + "\n- ".join(verdict["failed_gates"]))
    else:
        assert ctx.vault.playbook()["version"] == champion["version"], "active playbook changed during evaluation"
        saved = ctx.vault.save_playbook(candidate)
        verdict |= {"promoted": True, "archived_previous": saved["archived"]}
        a, b = verdict["champion"], verdict["candidate"]
        ctx.vault.add_lesson(f"{week}: nâng playbook {champion['version']} -> {candidate['version']} ({reason}) | OOS Sharpe {a['sharpe']:.2f} -> {b['sharpe']:.2f}, sụt giảm tối đa {a['max_drawdown']:.2%} -> {b['max_drawdown']:.2%}", now)
        ctx.notify("INFO", f"Tiến hóa tuần {week}: playbook {candidate['version']} được nâng cấp", f"{reason}\nNgoài mẫu: Sharpe {a['sharpe']:.2f} -> {b['sharpe']:.2f}, sụt giảm tối đa {pct(a['max_drawdown'], False)} -> {pct(b['max_drawdown'], False)}, "
                   f"{b['trades']} giao dịch. Kiểm thử đạt 100%. Bản cũ lưu tại {saved['archived']}.")
    (workspace / "result.json").write_text(json.dumps(verdict, ensure_ascii=False, indent=1), encoding="utf-8")
    ctx.vault.write_text(ctx.vault.weekly_path(day, f"evolution_{week}_{candidate['version']}.json"), json.dumps(verdict, ensure_ascii=False, indent=1))
    return verdict


def run(ctx, slot, candidate=None, reason=None, test_runner=None, git_root=None, allow_lag_zero=False):
    """Weekend job. `candidate` lets a human, Tier 2 or the simulation submit a specific playbook; otherwise one is derived from the audit."""
    friday = slot.date() - dt.timedelta(days=(slot.weekday() - 4) % 7)
    week = ctx.vault.week_of(friday)
    deadline = dt.datetime.combine(friday + dt.timedelta(days=2), dt.time(21, 0))
    if ctx.now() > deadline:
        return {"summary": f"past the Sunday 21:00 deadline for {week}; playbook unchanged", "skipped": True}
    champion = ensure_playbook(ctx)
    audit_rel = ctx.vault.weekly_path(friday, f"audit_{week}.json")
    if not ctx.vault.exists(audit_rel):
        return {"summary": f"no Friday audit for {week}; playbook unchanged", "skipped": True}
    audit = json.loads(ctx.vault.read_text(audit_rel))
    overhaul, audits = needs_overhaul(ctx, friday)
    if overhaul and candidate is None:
        raise ctx.escalate(f"Brier của dự báo vượt {OVERHAUL_BRIER} trong {OVERHAUL_WEEKS} tuần kiểm toán liên tiếp: cần xem lại cấu trúc chiến lược, không chỉ chỉnh tham số", "evolution", "NORMAL",
                           dataset="\n".join(f"- {a['week']}: {a['forecast']['hits']}/{a['forecast']['resolved']} đúng, Brier {a['forecast']['brier']:.3f}" for a in audits),
                           pack={"audits.json": json.dumps(audits, ensure_ascii=False, indent=1), "playbook.yaml": yaml.safe_dump(champion, allow_unicode=True, sort_keys=False)},
                           attempts=["Tiến hóa cuối tuần chỉ được đổi tham số trong giới hạn cho trước; mức sai lệch này nằm ngoài phạm vi đó."],
                           repro_cmd="python scripts/control.py run-once weekend_evolution", verify_cmd="python -m backtest.walk_forward")
    if candidate is None:
        candidate, reason = propose(audit, champion)
        if candidate is None:
            ctx.vault.add_lesson(f"{week}: không đề xuất thay đổi. {reason}", ctx.now())
            ctx.notify("INFO", f"Tiến hóa tuần {week}: không thay đổi", reason)
            return {"week": week, "promoted": False, "summary": f"{week}: no candidate ({reason})"}
    v = evaluate(ctx, week, friday, champion, candidate, reason or "Ứng viên do người vận hành cung cấp", test_runner, git_root, allow_lag_zero)
    ctx.sync.sync()
    return {"week": week, "promoted": v["promoted"], "candidate": v["candidate_version"], "failed_gates": v["failed_gates"], "branch": v["branch"], "artifact": v["workspace"],
            "summary": f"{week}: candidate {v['candidate_version']} " + ("PROMOTED" if v["promoted"] else "rejected (" + str(len(v["failed_gates"])) + " gate(s) failed), playbook stays " + v["champion_version"])}
