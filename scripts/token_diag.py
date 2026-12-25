#!/usr/bin/env python3
"""token_diag.py - read-only token diagnostic for a project used with Antigravity.

Usage:   python token_diag.py "<PROJECT_FOLDER>"
Output:  prints a report and saves token_diag_report.txt NEXT TO THIS SCRIPT.

Python 3.8+, standard library only, no network. It never writes inside the
project. .env, key and credential files are not opened. MCP config is opened only
to list server names. The report holds names, sizes and counts, never contents.
Token figures are ESTIMATES from character counts, not measured usage.
"""
import ast
import json
import os
import platform
import re
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path, PurePosixPath

CODE = {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte", ".go",
        ".rs", ".java", ".kt", ".cs", ".cpp", ".c", ".h", ".hpp", ".php", ".rb", ".sql",
        ".sh", ".ps1", ".bat", ".html", ".css", ".scss"}
TEXT = CODE | {".md", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg",
               ".xml", ".csv", ".tsv", ".log", ".lock", ".ipynb"}
JS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte"}
SKIP = {".git", "node_modules", "venv", ".venv", "env", "__pycache__", "dist", "build",
        ".next", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", "site-packages",
        ".idea", ".vscode", "target", "coverage"}
SECRET = re.compile(r"(^|/)\.env($|\.)|\.(pem|key|pfx|p12)$|secret|credential|password", re.I)
MAX_READ = 2_000_000          # bigger files: estimated from size only
RULE_FILE_LIMIT = 24_000      # bytes per rule file, per Antigravity docs
RULE_TOTAL_LIMIT = 20_000     # tokens for all rules, per Antigravity docs

out = []


def p(line=""):
    out.append(line)


def est(text):
    """Rough tokens: ~4 ASCII chars each; accented characters cost more."""
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return int(ascii_n / 4 + (len(text) - ascii_n) / 1.5)


def read(path):
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def git(root, *args):
    try:
        r = subprocess.run(["git", "--no-optional-locks", "-C", str(root), *args],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
        return r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def list_files(root):
    raw = git(root, "ls-files", "-co", "--exclude-standard", "-z")
    if raw is not None:
        names = sorted(set(n for n in raw.split("\0") if n))
        return [n for n in names if (root / n).is_file()], True
    names = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x not in SKIP]
        names += [(Path(d) / f).relative_to(root).as_posix() for f in files]
    return sorted(names), False


def py_imports(text):
    """Yield (level, module, [names]) for each import."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    found = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            found += [(0, a.name, []) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            found.append((n.level, n.module or "", [a.name for a in n.names]))
    return found


def py_resolve(src, level, module, names, files):
    here = PurePosixPath(src).parent
    parts = [x for x in module.split(".") if x]
    if level:
        base = here
        for _ in range(level - 1):
            base = base.parent
        bases = [base]
    else:
        bases = [here, *here.parents]
    for b in bases:
        target = b.joinpath(*parts) if parts else b
        hits = set()
        for name in names:                       # "from pkg import module"
            for c in (target / (name + ".py"), target / name / "__init__.py"):
                if str(c) in files:
                    hits.add(str(c))
        for c in ([PurePosixPath(str(target) + ".py")] if parts else []) + [target / "__init__.py"]:
            if str(c) in files and not (hits and c.name == "__init__.py"):
                hits.add(str(c))
        if hits:
            return hits
    return set()


JS_IMP = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)['"]([^'"\n]+)['"]""")


def js_resolve(src, spec, files):
    if spec.startswith("."):
        starts = [os.path.normpath(str(PurePosixPath(src).parent / spec))]
    elif spec.startswith("@/") or spec.startswith("~/"):
        starts = [spec[2:], "src/" + spec[2:]]
    else:
        return set()
    for s in starts:
        s = s.replace("\\", "/")
        stem = re.sub(r"\.(js|jsx|mjs)$", "", s)
        cands = [s] + [x + e for x in (s, stem) for e in JS] + [s + "/index" + e for e in JS]
        for c in cands:
            if c in files:
                return {c}
    return set()


def cycles(graph):
    """Tarjan strongly connected components, iterative."""
    idx, low, on, stack, res = {}, {}, set(), [], []
    for start in sorted(graph):
        if start in idx:
            continue
        work = [(start, iter(sorted(graph[start])))]
        idx[start] = low[start] = len(idx)
        stack.append(start)
        on.add(start)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in idx:
                    idx[w] = low[w] = len(idx)
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(graph.get(w, ())))))
                    break
                if w in on:
                    low[v] = min(low[v], idx[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == idx[v]:
                    comp = []
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        comp.append(w)
                        if w == v:
                            break
                    if len(comp) > 1:
                        res.append(sorted(comp))
    return res


def reach(node, graph):
    seen, todo = set(), [node]
    while todo:
        for w in graph.get(todo.pop(), ()):
            if w not in seen and w != node:
                seen.add(w)
                todo.append(w)
    return seen


def is_test(f):
    n = PurePosixPath(f).name
    return bool(re.search(r"(^test_.*\.py$)|(_test\.(py|go)$)|(\.(test|spec)\.[jt]sx?$)", n))


def rules_section(root):
    p("\n## 3. ALWAYS-LOADED INSTRUCTIONS (cost repeated in every conversation)")
    total, seen = 0, False
    places = []
    for label, base in (("project", root), ("global", Path.home() / ".gemini")):
        cands = [base / "AGENTS.md", base / "GEMINI.md"]
        sub = [".agents", ".agent"] if label == "project" else ["config"]
        for s in sub:
            cands += [base / s / "AGENTS.md", base / s / "GEMINI.md"]
            cands += sorted((base / s / "rules").glob("*.md"))
        places += [(label, base, c) for c in cands]
    for label, base, c in places:
        if not c.is_file():
            continue
        seen = True
        text = read(c)
        size, tok = c.stat().st_size, est(text)
        total += tok
        note = "  <-- over 24,000-byte per-file limit" if size > RULE_FILE_LIMIT else ""
        p(f"  [{label}] {c.relative_to(base).as_posix()}  ~{tok:,} tok, {size:,} bytes{note}")
    p(f"  Total if all are active: ~{total:,} tok (documented budget {RULE_TOTAL_LIMIT:,})"
      if seen else "  none found")

    skills = [c for b in (root / ".agents", root / ".agent", Path.home() / ".gemini" / "config")
              for c in b.glob("skills/*/SKILL.md")]
    flows = [c for b in (root / ".agents", root / ".agent") for c in b.glob("workflows/*.md")]
    p(f"  Skills: {len(skills)}   Workflows: {len(flows)}")
    servers = set()
    for c in (root / ".agents/mcp_config.json", Path.home() / ".gemini/config/mcp_config.json",
              Path.home() / ".gemini/antigravity/mcp_config.json"):
        if c.is_file():
            try:
                servers |= set((json.loads(read(c)).get("mcpServers") or {}).keys())
            except (ValueError, AttributeError):
                p(f"  MCP config could not be parsed: {c.name}")
    p(f"  MCP servers configured: {len(servers)}" + (f" ({', '.join(sorted(servers))})" if servers else ""))


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_dir():
        sys.exit('Usage: python token_diag.py "<PROJECT_FOLDER>"')
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = Path(sys.argv[1]).resolve()
    files, in_git = list_files(root)

    tokens, lines, texts, hidden, heavy = {}, {}, {}, 0, []
    for f in files:
        path, ext = root / f, PurePosixPath(f).suffix.lower()
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if SECRET.search(f) and ext not in CODE:
            hidden += 1
            continue
        if size > 1_000_000:
            heavy.append((size, f))
        if ext not in TEXT:
            continue
        if size > MAX_READ:
            tokens[f], lines[f] = size // 4, 0
            continue
        text = read(path)
        tokens[f], lines[f] = est(text), text.count("\n") + 1
        if ext == ".py" or ext in JS:
            texts[f] = text
    code = {f: t for f, t in tokens.items() if PurePosixPath(f).suffix.lower() in CODE}
    code_total = sum(code.values())

    p("# TOKEN DIAGNOSTIC (token figures are estimates, not measured usage)")
    p(f"System: {platform.system()} {platform.release()}, Python {platform.python_version()}")
    p(f"Git: {'yes' if in_git else 'NO (built-in ignore list used)'}   Files visible: {len(files):,}"
      f"   Secret-like files not opened: {hidden}")
    p(f"Code: {len(code):,} files, ~{code_total:,} tok   Other text: {len(tokens) - len(code):,} files, "
      f"~{sum(tokens.values()) - code_total:,} tok")

    p("\n## 1. FOLDERS (depth 2)")
    agg = defaultdict(lambda: [0, 0])
    for f, t in tokens.items():
        d = "/".join(PurePosixPath(f).parts[:-1][:2]) or "(root)"
        agg[d][0] += 1
        agg[d][1] += t
    rows = sorted(agg.items(), key=lambda x: -x[1][1])
    for d, (n, t) in rows[:30]:
        p(f"  {d:<44} {n:>5} files  ~{t:>10,} tok")
    if len(rows) > 30:
        p(f"  ... {len(rows) - 30} more folders")

    p("\n## 2. LARGEST CODE FILES")
    for f, t in sorted(code.items(), key=lambda x: -x[1])[:20]:
        p(f"  ~{t:>8,} tok  {lines[f]:>6} lines  {f}")
    p("  Non-code or large files the agent could open by mistake:")
    risky = {f: t for f, t in tokens.items() if f not in code and t > 10_000}
    for f, t in sorted(risky.items(), key=lambda x: -x[1])[:12]:
        p(f"  ~{t:>8,} tok  {f}")
    for size, f in sorted(heavy, reverse=True)[:8]:
        if f not in tokens:
            p(f"  {size / 1e6:>8.1f} MB   {f}")

    rules_section(root)

    known, deps, unparsed = set(files), defaultdict(set), []
    for f, text in texts.items():
        deps[f]
        if f.endswith(".py"):
            imps = py_imports(text)
            if imps is None:
                unparsed.append(f)
                continue
            for level, module, names in imps:
                deps[f] |= py_resolve(f, level, module, names, known)
        else:
            for spec in JS_IMP.findall(text):
                deps[f] |= js_resolve(f, spec, known)
        deps[f].discard(f)
    rev = defaultdict(set)
    for f, ds in deps.items():
        for d in ds:
            rev[d].add(f)

    p("\n## 4. DEPENDENCIES (Python and JS/TS static imports only)")
    if texts:
        p(f"  {len(texts)} files, {sum(len(d) for d in deps.values())} internal links, "
          f"{len(unparsed)} could not be parsed" + (f": {', '.join(unparsed[:5])}" if unparsed else ""))
        p("  Most depended on (direct / total files affected):")
        for f in sorted(rev, key=lambda x: (-len(rev[x]), x))[:12]:
            p(f"    {len(rev[f]):>3} / {len(reach(f, rev)):>3}  {f}")
        p("  Import most internal files:")
        for f in sorted(deps, key=lambda x: (-len(deps[x]), x))[:8]:
            if deps[f]:
                p(f"    {len(deps[f]):>3}  {f}")
        cyc = cycles(deps)
        p(f"  Circular groups: {len(cyc)}")
        for c in sorted(cyc, key=len, reverse=True)[:5]:
            p(f"    {len(c)} files: {', '.join(c[:6])}{' ...' if len(c) > 6 else ''}")
        near = [tokens.get(f, 0) + sum(tokens.get(x, 0) for x in deps[f] | rev[f])
                for f in deps if not is_test(f)]
        if near:
            near.sort()
            p(f"  Context for one file + its direct neighbours: median ~{int(statistics.median(near)):,} tok, "
              f"90th pct ~{near[int(0.9 * (len(near) - 1))]:,} tok, all code ~{code_total:,} tok")
    else:
        p("  no Python or JS/TS files found")

    p("\n## 5. CHANGE HISTORY (last 180 days)")
    log = git(root, "-c", "core.quotepath=off", "log", "--since=180.days", "--no-merges",
              "--name-only", "--pretty=format:@@%h", "--", ".") if in_git else None
    commits = []
    if log:
        prefix = (git(root, "rev-parse", "--show-prefix") or "").strip()
        for block in log.split("@@")[1:]:
            names = [n[len(prefix):] for n in block.splitlines()[1:] if n.startswith(prefix) and n]
            commits.append([n for n in names if n in code])
        commits = [c for c in commits if c]
    if commits:
        sizes = [len(c) for c in commits]
        p(f"  {len(commits)} commits touching code; code files per commit: median "
          f"{statistics.median(sizes):g}, max {max(sizes)}; {sum(s > 5 for s in sizes)} commits touch more than 5")
        churn = Counter(f for c in commits for f in c)
        for f, n in churn.most_common(12):
            p(f"    {n:>3}x  ~{tokens[f]:>7,} tok  {f}")
        pairs = Counter(x for c in commits if len(c) <= 15 for x in combinations(sorted(set(c)), 2))
        hits = [(x, n) for x, n in pairs.most_common(8) if n >= 3]
        if hits:
            p("  Files that change together (* = no direct import, a hidden dependency):")
            for (a, b), n in hits:
                star = " " if b in deps.get(a, ()) or a in deps.get(b, ()) else "*"
                p(f"   {star}{n:>3}x  {a}  +  {b}")
    else:
        p("  no usable git history")

    p("\n## 6. VALIDATION TOOLS ALREADY PRESENT")
    tests = [f for f in files if is_test(f)]
    p(f"  Test files: {len(tests)}" + (f" (e.g. {', '.join(tests[:4])})" if tests else ""))
    wanted = {"pyproject.toml", "requirements.txt", "setup.cfg", "pytest.ini", "tox.ini", "ruff.toml",
              "mypy.ini", "tsconfig.json", "Makefile", "docker-compose.yml", "Dockerfile",
              ".pre-commit-config.yaml", ".gitignore"}
    found = [f for f in files if PurePosixPath(f).name in wanted and f.count("/") <= 2]
    p(f"  Config files: {', '.join(found[:20]) or 'none'}")
    for f in [f for f in files if PurePosixPath(f).name == "package.json" and f.count("/") <= 2][:4]:
        try:
            p(f"  {f} scripts: {', '.join((json.loads(read(root / f)).get('scripts') or {}).keys()) or 'none'}")
        except (ValueError, AttributeError):
            p(f"  {f}: could not be parsed")
    docs = [f for f in files if re.search(r"(^|/)docs/(PROGRESS|AUDIT|BASELINE|DECISIONS)\.md$", f, re.I)]
    p(f"  Progress docs: {', '.join(docs) or 'none'}")

    report = "\n".join(out) + "\n"
    print(report)
    here = Path(__file__).resolve().parent
    if here == root or root in here.parents:
        print("Report NOT saved: this script sits inside the project. Copy the text above instead.")
        return
    target = here / "token_diag_report.txt"
    target.write_text(report, encoding="utf-8")
    print(f"Saved: {target}")


if __name__ == "__main__":
    main()
