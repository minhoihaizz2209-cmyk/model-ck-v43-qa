#!/usr/bin/env python3
"""mission_check.py - cho biết mission đang ở đâu và đã thật sự xong chưa (thư viện chuẩn, chỉ đọc).

  python3 tools/quant/mission_check.py            # chạy từ thư mục gốc dự án

Đọc docs/mission/PROGRESS.md. Một mục chỉ được tính DONE khi có file bằng chứng không rỗng
docs/mission/evidence/<mã mục>*  (ví dụ W04_ledger.txt) chứa lệnh đã chạy và kết quả thật.
Mục BLOCKED phải ghi lý do ở cột Ghi chú. Mã thoát: 0 = mission xong; 1 = còn việc; 2 = có mục ghi DONE mà thiếu bằng chứng.
"""
import re
import sys
from pathlib import Path

if sys.argv[1:] and sys.argv[1] in ("-h", "--help"):
    print(__doc__)
    sys.exit(0)
ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
M = ROOT / "docs" / "mission"
STATES = ("TODO", "DOING", "DONE", "BLOCKED")


def main():
    prog = M / "PROGRESS.md"
    if not prog.exists():
        print(f"Chưa có {prog}. Bắt đầu từ mục W00 trong MISSION.md.")
        return 1
    items = []
    for line in prog.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and re.fullmatch(r"W\d\d", cells[0]):
            items.append((cells[0], cells[1], cells[2].upper(), cells[3] if len(cells) > 3 else ""))
    if not items:
        print("PROGRESS.md không có dòng nào dạng | W00 | ... | TRẠNG THÁI | ghi chú |")
        return 1
    fake, left, bad = [], [], []
    ev = M / "evidence"
    for code, name, state, note in items:
        if state not in STATES:
            bad.append(f"{code}: trạng thái lạ {state!r}")
        elif state == "DONE" and not any(f.is_file() and f.stat().st_size > 50 for f in ev.glob(code + "*")):
            fake.append(f"{code} {name}: ghi DONE nhưng không có file bằng chứng docs/mission/evidence/{code}*")
        elif state == "BLOCKED" and len(note) < 10:
            bad.append(f"{code}: BLOCKED nhưng chưa ghi lý do")
        elif state in ("TODO", "DOING"):
            left.append(f"{code} {name} ({state})")
    count = {s: sum(i[2] == s for i in items) for s in STATES}
    print("Tiến độ: " + ", ".join(f"{k} {v}" for k, v in count.items()) + f" / {len(items)} mục")
    acc = M / "ACCEPTANCE.md"
    text = acc.read_text(encoding="utf-8") if acc.exists() else ""
    missing = [n for n in range(1, 11) if not re.search(rf"^## {n}\.", text, re.M)]
    for x in fake + bad:
        print("SAI: " + x)
    if left:
        print("Việc kế tiếp: " + left[0])
    if missing:
        print(f"ACCEPTANCE.md còn thiếu mục: {missing}")
    if fake:
        return 2
    if left or bad or missing:
        return 1
    print("MISSION XONG: mọi mục đã DONE hoặc BLOCKED có lý do, báo cáo nghiệm thu đủ 10 mục.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
