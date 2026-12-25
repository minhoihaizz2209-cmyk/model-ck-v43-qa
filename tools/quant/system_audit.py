#!/usr/bin/env python3
"""system_audit.py - kiểm kê toàn bộ dự án, CHỈ ĐỌC (thư viện chuẩn, không gọi AI, không tốn token).

  python3 system_audit.py . --out docs/rebuild/system_audit.md

Không sửa, không xóa, không gửi dữ liệu đi đâu. Database được mở ở chế độ chỉ đọc.
Giá trị khóa bí mật không bao giờ được in ra, chỉ in vị trí. Hãy xem lại báo cáo trước khi chia sẻ:
mục 8 có in 2 dòng mẫu của các bảng dự báo và quyết định.
"""
import argparse
import ast
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

SKIP_DIRS = {".git", "venv", ".venv", "env", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache",
             "site-packages", "dist", "build", ".idea", ".vscode", "_archive", "anti_mission"}      # anti_mission: gói công cụ của mission
LLM = re.compile(r"generativeai|genai\.|generate_content|openai|anthropic|ollama|chat\.completions|/api/generate|/api/chat|"
                 r"/v1/chat|llama_cpp|lmstudio|vertexai|transformers\.pipeline", re.I)
NET = re.compile(r"\brequests\.(get|post|Session)|httpx\.|aiohttp|urllib\.request|websockets?\.")
DB_WRITE = re.compile(r"\b(INSERT\s+(OR\s+\w+\s+)?INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM|CREATE\s+TABLE|DROP\s+TABLE)\b|\.to_sql\(", re.I)
RISKY = [("shift âm: lấy giá trị tương lai", re.compile(r"\.shift\(\s*-")),
         ("bfill: điền ngược từ tương lai", re.compile(r"bfill|backfill")),
         ("rolling center=True: cửa sổ nhìn cả hai phía", re.compile(r"center\s*=\s*True")),
         ("train_test_split không có shuffle=False: trộn ngẫu nhiên chuỗi thời gian", re.compile(r"train_test_split\((?![^)]*shuffle\s*=\s*False)")),
         ("KFold, ShuffleSplit: chia không theo thời gian", re.compile(r"\b(Stratified)?(KFold|ShuffleSplit)\(")),
         ("fit_transform: kiểm tra có fit trên cả tập kiểm tra không", re.compile(r"\.fit_transform\(")),
         ("datetime.now, utcnow không múi giờ", re.compile(r"datetime\.(utcnow|now)\(\s*\)")),
         ("pct_change, diff: kiểm tra dữ liệu đã sắp theo mã và ngày chưa", re.compile(r"\.(pct_change|diff)\("))]
SECRET_FILE = re.compile(r"(^\.env($|\.)|credential|secret|token|\.pem$|\.key$|service[_-]?account)", re.I)
SECRET_CODE = re.compile(r"AIza[0-9A-Za-z_\-]{30,}|sk-[A-Za-z0-9_\-]{20,}|ghp_[A-Za-z0-9]{30,}|"
                         r"(api[_-]?key|secret|token|passw(or)?d)\w*\s*[:=]\s*[\"'][A-Za-z0-9_\-\.+/=]{16,}[\"']", re.I)
FLAG_OFF = re.compile(r"\b((enabl|activ)\w*|use_\w+|with_\w+)[\"']?\s*[:=]\s*(false|0|off|no|none)\b|"
                      r"\b(disabl\w*|skip_\w+)[\"']?\s*[:=]\s*(true|1|on|yes)\b", re.I)
TIME_COL = re.compile(r"date|time|_at$|^ts$|created|updated", re.I)
STATE_COL = re.compile(r"status|state|result|outcome|verdict|signal|action|side|mode|version|horizon|regime|kind|type|exchange", re.I)
KEY_TABLE = re.compile(r"forecast|predict|decision|signal|score|trade|position|portfolio|backtest|champion|strategy|radar|news|sentiment", re.I)
HIDE_COL = re.compile(r"key|token|secret|passw|email|phone|account", re.I)
PROMPT_MIN = 800


def walk(root):
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("backup_")
                         and not (d == "quant" and Path(base).name == "tools"))               # tools/quant: bản chép công cụ của mission
        for f in sorted(files):
            if (Path(base) / f).is_file():
                yield Path(base) / f


def q(name):
    return '"' + str(name).replace('"', '""') + '"'


class Module:
    def __init__(self, root, path):
        self.path, self.rel = path, path.relative_to(root).as_posix()
        parts = list(path.relative_to(root).with_suffix("").parts)
        self.dotted = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        self.text = path.read_text(encoding="utf-8", errors="replace")
        self.loc = sum(1 for line in self.text.splitlines() if line.strip() and not line.strip().startswith("#"))
        self.is_test = path.name.startswith("test_") or path.name.endswith("_test.py") or path.name == "conftest.py" or "tests" in parts
        self.imports, self.funcs, self.flags, self.prompts = [], [], [], []
        self.classes, self.entry, self.error = 0, False, None
        try:
            tree = ast.parse(self.text)
        except (SyntaxError, ValueError) as e:
            self.error = f"{type(e).__name__}: dòng {getattr(e, 'lineno', '?')}"
            return
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.imports += [(a.name, 0, None) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                self.imports += [(node.module or "", node.level, a.name) for a in node.names]
            elif isinstance(node, ast.Call):
                fn = node.func
                name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
                arg = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) else None
                if name in ("import_module", "__import__") and isinstance(arg, str):
                    self.imports.append((arg, 0, None))
                elif name == "add_argument":
                    self.flags += [a.value for a in node.args if isinstance(a, ast.Constant) and str(a.value).startswith("--")]
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = node.body[1:] if node.body and isinstance(node.body[0], ast.Expr) and isinstance(getattr(node.body[0], "value", None), ast.Constant) else node.body
                size = sum(isinstance(n, ast.stmt) for b in body for n in ast.walk(b))
                digest = hashlib.md5("".join(ast.dump(b) for b in body).encode()).hexdigest()
                self.funcs.append((node.name, node.lineno, size, digest))
            elif isinstance(node, ast.ClassDef):
                self.classes += 1
            elif isinstance(node, ast.If) and isinstance(node.test, ast.Compare):
                names = [getattr(node.test.left, "id", None)] + [getattr(c, "value", None) for c in node.test.comparators]
                self.entry = self.entry or ("__name__" in names and "__main__" in names)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) >= PROMPT_MIN:
                self.prompts.append((node.lineno, len(node.value)))

    def lines(self, pattern, limit=6):
        return [i for i, line in enumerate(self.text.splitlines(), 1) if pattern.search(line)][:limit]


def build_graph(mods):
    by_name = defaultdict(set)
    for m in mods:
        parts = m.dotted.split(".")
        for i in range(len(parts)):
            by_name[".".join(parts[i:])].add(m.rel)         # khớp cả khi thư mục con được đưa vào sys.path

    def find(name):
        return by_name.get(name, set())

    edges = {m.rel: set() for m in mods}
    for m in mods:
        pkg = m.dotted.split(".")[:-1] if not m.path.name == "__init__.py" else m.dotted.split(".")
        for mod, level, name in m.imports:
            base = ".".join(pkg[:len(pkg) - level + 1] + ([mod] if mod else [])) if level else mod
            hits = set()
            if name:
                hits |= find(f"{base}.{name}" if base else name)
            parts = base.split(".") if base else []
            while parts and not hits:
                hits |= find(".".join(parts))
                parts.pop()
            edges[m.rel] |= hits - {m.rel}
    return edges


def reach(edges, starts):
    seen, todo = set(starts), list(starts)
    while todo:
        for nxt in edges.get(todo.pop(), ()):
            if nxt not in seen:
                seen.add(nxt)
                todo.append(nxt)
    return seen


def shingles(text, n=6):
    w = re.findall(r"\w+", text)
    return {hash(tuple(w[i:i + n])) for i in range(len(w) - n + 1)}


def db_section(root, mods, L):
    dbs = [p for p in walk(root) if p.suffix in (".db", ".sqlite", ".sqlite3") and p.stat().st_size < 3_000_000_000]
    L += ["", "## 8. Cơ sở dữ liệu", ""]
    if not dbs:
        L.append("Không thấy file SQLite.")
    for p in dbs:
        L += [f"### {p.relative_to(root)} ({p.stat().st_size / 1e6:.1f} MB)", ""]
        try:
            con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
            tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            L += ["| Bảng | Số dòng | Cột | Khoảng thời gian | Số file code nhắc tới |", "|---|--:|--:|---|--:|"]
            detail = []
            for t in tables:
                cols = [r[1] for r in con.execute(f"PRAGMA table_info({q(t)})")]
                n = con.execute(f"SELECT count(*) FROM {q(t)}").fetchone()[0]
                span = ""
                tc = next((c for c in cols if TIME_COL.search(c)), None)
                if tc and n:
                    lo, hi = con.execute(f"SELECT min({q(tc)}), max({q(tc)}) FROM {q(t)}").fetchone()
                    span = f"{tc}: {str(lo)[:19]} -> {str(hi)[:19]}"
                used = sum(bool(re.search(rf"\b{re.escape(t)}\b", m.text)) for m in mods)
                L.append(f"| {t} | {n} | {len(cols)} | {span} | {used} |")
                if KEY_TABLE.search(t) and n:
                    detail.append((t, cols, n))
            L += ["", "Bảng 0 dòng hoặc không file code nào nhắc tới là ứng viên cấu trúc không còn dùng."]
            for t, cols, n in detail[:12]:
                L += ["", f"**{t}** ({n} dòng). Cột: {', '.join(cols)}"]
                for c in cols:
                    if STATE_COL.search(c) and not HIDE_COL.search(c):
                        vals = con.execute(f"SELECT {q(c)}, count(*) FROM {q(t)} GROUP BY 1 ORDER BY 2 DESC LIMIT 9").fetchall()
                        if 0 < len(vals) <= 8:
                            L.append(f"- {c}: " + ", ".join(f"{str(v)[:30]} = {k}" for v, k in vals))
                show = [c for c in cols if not HIDE_COL.search(c)]
                for row in con.execute(f"SELECT {', '.join(map(q, show))} FROM {q(t)} ORDER BY rowid DESC LIMIT 2"):
                    L.append("- mẫu: " + "; ".join(f"{c}={str(v)[:40]!r}" for c, v in zip(show, row) if v is not None)[:600])
            con.close()
        except sqlite3.Error as e:
            L.append(f"Không đọc được: {e}")
        L.append("")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root")
    ap.add_argument("--out")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    files = list(walk(root))
    mods = [Module(root, p) for p in files if p.suffix == ".py" and p.stat().st_size < 3_000_000]
    edges = build_graph(mods)
    imported_by = defaultdict(set)
    for src, dst in edges.items():
        for d in dst:
            imported_by[d].add(src)
    by_rel = {m.rel: m for m in mods}

    scheduled, used_flags = set(), set()
    auto = root / "automation.json"
    if auto.exists():
        try:
            for job in json.loads(auto.read_text(encoding="utf-8")).get("jobs", []):
                if job.get("enabled", True):
                    scheduled |= {c for c in job.get("cmd", []) if str(c).endswith(".py") and c in by_rel}
                    used_flags |= {c for c in job.get("cmd", []) if str(c).startswith("--")}
        except (ValueError, AttributeError):
            pass
    if not scheduled:
        scheduled = {"runner.py"} & set(by_rel) or {m.rel for m in mods if m.entry and not m.is_test}
    live = reach(edges, scheduled)
    for m in mods:                                          # gói có module đang chạy thì __init__ của gói cũng đang chạy
        if m.path.name == "__init__.py" and any(r.startswith(m.rel[:-len("__init__.py")]) for r in list(live)):
            live.add(m.rel)

    today = dt.date.today()
    L = [f"# Kiểm kê hệ thống ({today})", "",
         f"Thư mục: {root}. {len(files)} file, trong đó {len(mods)} file Python, {sum(m.loc for m in mods)} dòng code.",
         f"Điểm vào theo lịch chạy: {', '.join(sorted(scheduled)) or 'không xác định được'}.", "",
         "## 1. Bảng module", "",
         "| Module | Dòng | Hàm | Được import bởi | Trong chu trình theo lịch | Ghi chú |", "|---|--:|--:|--:|---|---|"]
    for m in sorted(mods, key=lambda x: (x.is_test, x.rel)):
        if m.is_test or (m.path.name == "__init__.py" and not m.loc):
            continue
        notes = [n for n, on in (("điểm vào", m.entry), ("gọi LLM", bool(LLM.search(m.text))), ("gọi mạng", bool(NET.search(m.text))),
                                 ("ghi DB", bool(DB_WRITE.search(m.text))), (f"LỖI CÚ PHÁP {m.error}", m.error)) if on]
        L.append(f"| {m.rel} | {m.loc} | {len(m.funcs)} | {len(imported_by[m.rel])} | {'có' if m.rel in live else 'KHÔNG'} | {', '.join(notes)} |")

    L += ["", "## 2. Thành phần đang bị ẩn hoặc không chạy theo lịch", ""]
    hidden = [m for m in mods if not m.is_test and m.rel not in live and m.path.name != "__init__.py"]
    for m in sorted(hidden, key=lambda x: -x.loc)[:40]:
        who = sorted(imported_by[m.rel])
        why = "không ai import" + (", tự chạy được" if m.entry else "") if not who else "chỉ được dùng bởi " + ", ".join(who[:3])
        L.append(f"- {m.rel} ({m.loc} dòng): {why}")
    L += [] if hidden else ["Không có."]
    L += ["", "Cờ dòng lệnh có khai báo nhưng lịch chạy không dùng:"]
    unused = [f"- {m.rel}: {', '.join(sorted(set(m.flags) - used_flags))}" for m in mods if m.rel in scheduled and set(m.flags) - used_flags]
    L += unused or ["- không có"]
    L += ["", "Cờ cấu hình đang tắt:"]
    off = []
    for p in files:
        if p.suffix in (".py", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg") and p.stat().st_size < 1_000_000 and not SECRET_FILE.search(p.name):
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                hit = FLAG_OFF.search(line)
                if hit and "add_argument" not in line:
                    off.append(f"- {p.relative_to(root)}:{i} `{line[max(0, hit.start() - 40):hit.end() + 10].strip()}`")
    L += off[:40] or ["- không thấy"]

    L += ["", "## 3. Trùng lặp", ""]
    groups = defaultdict(list)
    for m in mods:
        for name, line, size, digest in m.funcs:
            if size >= 5 and not m.is_test:
                groups[digest].append(f"{m.rel}:{line} {name}")
    dup = [f"- thân hàm giống hệt nhau: {'; '.join(v[:5])}" for v in groups.values() if len(v) > 1]
    names = defaultdict(set)
    for m in mods:
        for name, *_ in m.funcs:
            if not m.is_test and not name.startswith("_") and name not in ("main", "run", "setup", "get", "load", "save"):
                names[name].add(m.rel)
    dup += [f"- hàm cùng tên `{n}` ở {len(v)} file: {', '.join(sorted(v)[:5])}" for n, v in sorted(names.items(), key=lambda x: -len(x[1])) if len(v) >= 3][:15]
    big = sorted((m for m in mods if m.loc >= 60 and not m.is_test), key=lambda x: -x.loc)[:300]
    sh = [(m, shingles(m.text)) for m in big]
    for i in range(len(sh)):
        for j in range(i + 1, len(sh)):
            x, y = sh[i][1], sh[j][1]
            if x and y and min(len(x), len(y)) / max(len(x), len(y)) >= 0.5:
                s = len(x & y) / len(x | y)
                if s >= 0.5:
                    dup.append(f"- hai file giống nhau {s:.0%}: {sh[i][0].rel} và {sh[j][0].rel}")
    L += dup[:40] or ["Không thấy."]

    L += ["", "## 4. Mẫu code cần kiểm tra về nhìn trước tương lai và rò rỉ dữ liệu", "",
          "Đây là chỗ cần người đọc xác nhận, không phải kết luận có lỗi.", ""]
    risky = [f"- {name}: {m.rel} dòng {', '.join(map(str, m.lines(pat)))}" for name, pat in RISKY for m in mods if not m.is_test and m.lines(pat)]
    L += risky[:50] or ["Không thấy mẫu nào."]

    L += ["", "## 5. Gọi mô hình ngôn ngữ và prompt", ""]
    llm = [f"- {m.rel} dòng {', '.join(map(str, m.lines(LLM)))}" for m in mods if not m.is_test and m.lines(LLM)]
    L += llm[:30] or ["Không thấy chỗ gọi LLM trong code Python."]
    L += ["", "Prompt và chuỗi dài (ước lượng thô 1 token khoảng 3,5 ký tự):"]
    pr = [(sum(c for _, c in m.prompts), f"{m.rel}: {len(m.prompts)} chuỗi") for m in mods if m.prompts]
    pr += [(p.stat().st_size, f"{p.relative_to(root)}") for p in files if "prompt" in p.as_posix().lower() and p.suffix in (".md", ".txt", ".yaml", ".yml", ".json", ".j2")]
    L += [f"- {name}, khoảng {size} ký tự, cỡ {round(size / 3.5)} token" for size, name in sorted(pr, reverse=True)[:20]] or ["- không thấy"]

    L += ["", "## 6. Kiểm thử", ""]
    tests = [m for m in mods if m.is_test]
    covered = set().union(*(reach(edges, {t.rel}) for t in tests)) if tests else set()
    L.append(f"{len(tests)} file test, {sum(n.startswith('test') for t in tests for n, *_ in t.funcs)} hàm test.")
    bare = sorted((m for m in mods if not m.is_test and m.rel in live and m.rel not in covered and m.loc >= 30), key=lambda x: -x.loc)
    L += ["Module trong chu trình theo lịch mà không test nào chạm tới:"] + ([f"- {m.rel} ({m.loc} dòng)" for m in bare[:25]] or ["- không có"])

    L += ["", "## 7. Vận hành (từ logs/automation_*.log)", ""]
    stats, missed, frozen = defaultdict(lambda: [0, 0, 0]), 0, 0
    for p in sorted((root / "logs").glob("automation_*.log")) if (root / "logs").is_dir() else []:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if (m := re.search(r"\[(\w+)\] (XONG|THẤT BẠI) sau (\d+)s", line)):
                s = stats[m[1]]
                s[0] += 1
                s[1] += m[2] != "XONG"
                s[2] += int(m[3])
            elif (m := re.search(r"LỠ (\d+) lượt", line)):
                missed += int(m[1])
            elif (m := re.search(r"đóng băng khoảng (\d+) phút", line)):
                frozen += int(m[1])
    L += [f"- {k}: {v[0]} lượt, {v[1]} thất bại, trung bình {v[2] / v[0]:.0f} giây" for k, v in stats.items()] or ["Chưa có log của automation_guard."]
    if stats:
        L.append(f"- Lỡ {missed} lượt, VM đóng băng tổng {frozen} phút.")

    db_section(root, mods, L)

    L += ["## 9. Dữ liệu và file lớn", "", "| Thư mục | Số file | Dung lượng MB | Sửa gần nhất |", "|---|--:|--:|---|"]
    top = defaultdict(lambda: [0, 0, 0.0])
    for p in files:
        rel = p.relative_to(root)
        k = rel.parts[0] if len(rel.parts) > 1 else "(gốc)"
        st = p.stat()
        top[k][0] += 1
        top[k][1] += st.st_size
        top[k][2] = max(top[k][2], st.st_mtime)
    L += [f"| {k} | {v[0]} | {v[1] / 1e6:.1f} | {dt.date.fromtimestamp(v[2])} |" for k, v in sorted(top.items(), key=lambda x: -x[1][1])[:25]]
    L += ["", "File lớn nhất: " + "; ".join(f"{p.relative_to(root)} {p.stat().st_size / 1e6:.1f} MB" for p in sorted(files, key=lambda x: -x.stat().st_size)[:8])]

    L += ["", "## 10. Bí mật (chỉ vị trí, không in giá trị)", ""]
    sec = [f"- file nhạy cảm: {p.relative_to(root)}" for p in files if SECRET_FILE.search(p.name) and p.suffix != ".py"]
    sec += [f"- nghi có khóa gắn cứng: {m.rel} dòng {', '.join(map(str, m.lines(SECRET_CODE)))}" for m in mods if m.lines(SECRET_CODE)]
    L += sec[:30] or ["Không thấy."]

    text = "\n".join(L) + "\n"
    if a.out:
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"Đã ghi {a.out}: {len(mods)} module, {len(hidden)} không chạy theo lịch, {len(dup)} trùng lặp, "
              f"{len(risky)} chỗ cần kiểm tra nhìn trước, {len(llm)} file gọi LLM, {len(sec)} cảnh báo bí mật.")
    else:
        print(text)


if __name__ == "__main__":
    main()
