#!/usr/bin/env python3
"""kb_audit.py - kiểm kê kho tri thức, CHỈ ĐỌC (thư viện chuẩn, không gọi AI, không tốn token).

  python3 kb_audit.py knowledge_base_v4 [thư_mục_khác ...]
  python3 kb_audit.py knowledge_base_v4 --out docs/knowledge_gap.md     # ghi báo cáo ra file

Cần ban_do_tri_thuc.json và nguon_tai_lieu.csv nằm cạnh file này.
Báo cáo gồm: độ phủ theo 38 nhánh, trùng lặp, nội dung lỗi thời, chất lượng nguồn, liên kết hỏng.
"""
import argparse
import csv
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEXT_EXT = {".md", ".txt", ".csv", ".html"}
SKIP_DIRS = {".git", "venv", ".venv", "node_modules", "__pycache__"}


def record_text(r):
    return " ".join(json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
                    for k, v in r.items() if k != "embedding")


def shingles(text, n=5):
    w = re.findall(r"\w+", text.lower())
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def load(folders):
    records, docs, errors = [], [], []
    for folder in folders:
        root = Path(folder)
        if not root.is_dir():
            errors.append(f"Không thấy thư mục {folder}")
            continue
        for p in sorted(root.rglob("*")):
            if not p.is_file() or SKIP_DIRS & set(p.parts):
                continue
            if p.suffix == ".jsonl":
                for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                    if not line.strip():
                        continue
                    try:
                        r = json.loads(line)
                    except json.JSONDecodeError as e:
                        errors.append(f"{p}:{n} JSON hỏng: {e.msg}")
                        continue
                    if isinstance(r, dict) and ("content" in r or "summary" in r):   # bỏ qua câu benchmark
                        records.append((r, f"{p}:{n}"))
            elif p.suffix not in {".py", ".bak", ".lock"}:
                docs.append(p)
    return records, docs, errors


def outdated(text, rules):
    return [r["canh_bao"] for r in rules if re.search(r["mau_cu"], text, re.I) and not re.search(r["phai_kem"], text, re.I)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--out")
    a = ap.parse_args()
    kb_map = json.loads((HERE / "ban_do_tri_thuc.json").read_text(encoding="utf-8"))
    branches = {b["nhanh"]: b for b in kb_map["nhanh"]}
    with (HERE / "nguon_tai_lieu.csv").open(encoding="utf-8-sig", newline="") as f:
        sources = list(csv.DictReader(f))
    records, docs, errors = load(a.folders)

    where, unmapped = defaultdict(list), []
    for r, loc in records:
        rid = str(r.get("id", ""))
        path = r.get("taxonomy_path")
        if path not in branches:
            path = next((p for pat, p in kb_map["anh_xa_ban_ghi_cu"] if re.search(pat, rid)), None)
        (where[path] if path else unmapped).append(rid or loc)

    today = dt.date.today()
    L = [f"# Kiểm kê kho tri thức ({today})", "",
         f"Thư mục: {', '.join(a.folders)}. {len(records)} bản ghi, {len(docs)} tài liệu khác, {len(errors)} lỗi đọc.", "",
         "## 1. Độ phủ theo nhánh (theo thứ tự nên làm)", "",
         "| # | Nhánh | Ưu tiên | Có / mục tiêu | Còn thiếu | Nguồn dùng được | Sẵn sàng soạn |", "|--:|---|--:|--:|--:|--:|---|"]
    usable = Counter(s["nhanh"] for s in sources if s["quyen_dung"] in ("NAP_DUOC", "DIEN_DAT"))
    enough = {p for p, b in branches.items() if len(where[p]) >= b["muc_tieu_ban_ghi"] / 2}
    missing_total = 0
    for p, b in branches.items():
        have, goal = len(where[p]), b["muc_tieu_ban_ghi"]
        lack = max(0, goal - have)
        missing_total += lack
        block = [q.split("/")[1] for q in b["tien_quyet"] if q not in enough]
        state = "đủ" if not lack else "có thể soạn" if not block else "chờ " + ", ".join(block)
        L.append(f"| {b['thu_tu']} | {p} | {b['uu_tien']} | {have}/{goal} | {lack} | {usable[p]} | {state} |")
    L += ["", f"Tổng còn thiếu: {missing_total} bản ghi, khoảng {-(-missing_total // 15)} đợt nếu mỗi đợt 15 bản ghi."]
    if unmapped:
        L += ["", f"Chưa xếp được nhánh ({len(unmapped)}): " + ", ".join(unmapped[:30])]

    L += ["", "## 2. Trùng lặp", ""]
    ids = Counter(str(r.get("id")) for r, _ in records)
    dup = [f"- id trùng: {i} ({n} lần)" for i, n in ids.items() if n > 1]
    sh = [(str(r.get("id")), shingles(str(r.get("content", r.get("summary", ""))))) for r, _ in records]
    for i in range(len(sh)):
        for j in range(i + 1, len(sh)):
            x, y = sh[i][1], sh[j][1]
            if x and y and min(len(x), len(y)) / max(len(x), len(y)) >= 0.4:
                s = len(x & y) / len(x | y)
                if s >= 0.4:
                    dup.append(f"- {sh[i][0]} và {sh[j][0]}: giống {s:.0%}")
    L += dup[:40] or ["Không thấy."]

    L += ["", "## 3. Nội dung có thể lỗi thời (nhắc văn bản cũ mà không nhắc bản mới)", ""]
    old, rules = [], kb_map["noi_dung_loi_thoi"]
    for r, loc in records:
        old += [f"- {r.get('id', loc)}: {w}" for w in outdated(record_text(r), rules)]
        for key in ("review_after", "effective_to"):
            if re.fullmatch(r"\d{4}-\d\d-\d\d", str(r.get(key, ""))) and r[key] < str(today):
                old.append(f"- {r.get('id', loc)}: {key} = {r[key]} đã qua")
    for p in docs:
        if p.suffix in TEXT_EXT and p.stat().st_size < 2_000_000 and p.name != "nguon_tai_lieu.csv":
            old += [f"- {p}: {w}" for w in outdated(p.read_text(encoding="utf-8", errors="ignore"), rules)]
    L += old[:60] or ["Không thấy theo các mẫu đã khai trong ban_do_tri_thuc.json."]

    L += ["", "## 4. Chất lượng nguồn", ""]
    no_source, unverified, refs = [], [], Counter()
    for r, loc in records:
        src = r.get("sources") if isinstance(r.get("sources"), list) else []
        src = [s if isinstance(s, dict) else {"title": str(s)} for s in src]
        if not src and not r.get("source_ids"):
            no_source.append(str(r.get("id", loc)))
        elif src and not any(s.get("verified") is True for s in src):
            unverified.append(str(r.get("id", loc)))
        for s in src:
            if s.get("verified") is not True:
                refs[f"{s.get('author', '?')}, {s.get('title', '?')} ({s.get('year', '?')})"] += 1
    L += [f"- Không có nguồn: {len(no_source)}" + (f" ({', '.join(no_source[:20])})" if no_source else ""),
          f"- Có nguồn nhưng chưa nguồn nào được đối chiếu: {len(unverified)}" + (f" ({', '.join(unverified[:20])})" if unverified else ""),
          "- Nguồn cần đối chiếu, xếp theo số bản ghi phụ thuộc:"]
    L += [f"  - {n} bản ghi: {t}" for t, n in refs.most_common(20)] or ["  - không có"]

    L += ["", "## 5. Lỗi cấu trúc", ""]
    known = set(ids)
    broken = sorted({f"- {r.get('id')}: liên kết tới {t} không tồn tại" for r, _ in records
                     for t in [*(r.get("prerequisites") or []), *((x.get("id") if isinstance(x, dict) else x) for x in r.get("related") or [])]
                     if t not in known})
    L += [f"- {e}" for e in errors] + broken[:40] or ["Không thấy."]

    L += ["", "## 6. Tài liệu khác trong kho (chỉ liệt kê, chưa đọc nội dung)", ""]
    L += [f"- {p} ({p.stat().st_size // 1024} KB, sửa {dt.date.fromtimestamp(p.stat().st_mtime)})" for p in docs[:40]] or ["Không có."]
    text = "\n".join(L) + "\n"
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"Đã ghi {a.out}. Còn thiếu {missing_total} bản ghi; {len(dup)} trùng lặp; {len(old)} cảnh báo lỗi thời; "
              f"{len(no_source)} không nguồn; {len(errors) + len(broken)} lỗi cấu trúc.")
    else:
        print(text)


if __name__ == "__main__":
    main()
