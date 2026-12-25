#!/usr/bin/env python3
"""install_kb.py - nạp D2-D6 và 32 câu benchmark vào knowledge_base_v4 (chỉ dùng thư viện chuẩn).

  python3 install_kb.py --target knowledge_base_v4            # so cấu trúc với D1, KHÔNG ghi gì
  python3 install_kb.py --target knowledge_base_v4 --apply    # ghi file mới, có sao lưu benchmark
Tùy chọn --process-map map.json: điền trường "process", khóa là miền ("D2") hoặc loại ("formula").
Không bao giờ ghi đè file d*.jsonl đã có.
"""
import argparse
import json
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent / "kb"


def load(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def compare(name, old, new):
    """Trường có trong dữ liệu cũ mà dữ liệu mới thiếu hoặc khác kiểu."""
    keys = set.intersection(*(set(r) for r in old))
    missing = sorted(keys - set(new[0]))
    kinds = [k for k in sorted(keys & set(new[0]))
             if all(r[k] is not None for r in old) and type(old[0][k]) is not type(new[0][k])]
    extra = sorted(set(new[0]) - set().union(*old))
    print(f"{name}: thiếu {missing or 'không'}; khác kiểu {kinds or 'không'}; thừa {extra or 'không'}")
    return not missing and not kinds


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True)
    ap.add_argument("--process-map")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    target = Path(a.target)
    d1, bench = target / "d1_logic.jsonl", target / "benchmark_v4.jsonl"
    if not d1.exists() or not bench.exists():
        sys.exit(f"Không thấy {d1} hoặc {bench}")
    old, old_bench = load(d1), load(bench)
    packs = {p.name: load(p) for p in sorted(HERE.glob("d[2-6]_*.jsonl"))}
    new = [r for rows in packs.values() for r in rows]
    new_bench = load(HERE / "benchmark_d2_d6.jsonl")

    mapping = json.loads(Path(a.process_map).read_text(encoding="utf-8")) if a.process_map else {}
    for r in new:
        r["process"] = mapping.get(r["domain"], mapping.get(r["type"], ""))
    empty = sum(not r["process"] for r in new)

    ok = compare("Bản ghi", old, new)
    ok = compare("Benchmark", old_bench, new_bench) and ok
    if "process" in old[0]:
        print("Giá trị process trong D1:", sorted({json.dumps(r["process"], ensure_ascii=False) for r in old}))
    print(f"D1: {len(old)} bản ghi | mới: {len(new)} bản ghi, {empty} bản ghi chưa có process")
    ids = {r["id"] for r in old + new}
    if len(ids) != len(old) + len(new):
        sys.exit("DỪNG: trùng id giữa D1 và dữ liệu mới")
    broken = [(r["id"], x) for r in new for x in r["prerequisites"] + [q["id"] for q in r["related"]] if x not in ids]
    if broken:
        sys.exit(f"DỪNG: liên kết hỏng {broken}")
    have = {r.get("question") for r in old_bench} | {r.get("id") for r in old_bench}
    add = [r for r in new_bench if r["question"] not in have and r["id"] not in have]
    exist = [n for n in packs if (target / n).exists()]
    print(f"Benchmark: có {len(old_bench)}, sẽ thêm {len(add)}" + (f" | bỏ qua file đã có: {exist}" if exist else ""))
    if not ok:
        print("DỪNG: cấu trúc khác D1. Gửi kết quả này cùng 1 dòng của d1_logic.jsonl để sửa, đừng tự đổi nội dung.")
        return 2
    if empty and any(r.get("process") for r in old):
        print("DỪNG: D1 có trường process, cần --process-map để điền cho bản ghi mới.")
        return 2
    if not a.apply:
        print("Mới kiểm tra, chưa ghi gì. Thêm --apply để ghi.")
        return 0
    for name, rows in packs.items():
        if name not in exist:
            (target / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    if add:
        shutil.copy2(bench, bench.with_name(f"benchmark_v4.{time.strftime('%Y%m%d_%H%M%S')}.bak"))
        text = bench.read_text(encoding="utf-8")
        text += "" if text.endswith("\n") or not text else "\n"
        bench.write_text(text + "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in add), encoding="utf-8")
    print("ĐÃ GHI XONG.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
