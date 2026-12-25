"""Nạp dữ liệu ngoài giá, bắt buộc có thời điểm công bố.

  python -m v42.ingest fundamentals FILE.csv   # cột: symbol,period,metric,value,published_at,source
  python -m v42.ingest news FILE.csv           # cột: symbol,published_at,event_at,title,category,source,source_rank,url

published_at dạng ISO. Chỉ có ngày thì coi như công bố cuối ngày (23:59), tức là dùng được từ phiên sau. Dòng trùng bị bỏ qua, không ghi đè.
"""
import datetime as dt
import json
import math
import sys

from v4 import core
from . import db

COLS = {"fundamentals": ["symbol", "period", "metric", "value", "published_at", "source"],
        "news": ["symbol", "published_at", "event_at", "title", "category", "source", "source_rank", "url"]}


def when(v, now):
    s = str(v).strip()
    t = dt.datetime.fromisoformat(s)
    if len(s) <= 10:
        t = t.replace(hour=23, minute=59)
    if t.replace(tzinfo=None) > now.replace(tzinfo=None):
        raise ValueError(f"thời điểm công bố ở tương lai: {s}")
    return t.replace(tzinfo=None).isoformat(timespec="minutes")


def load(con, table, rows, now=None):
    now, out = now or core.now_ict(), {"added": 0, "same": 0, "errors": []}
    for n, r in enumerate(rows, 2):
        try:
            sym, pub, src = core._symbol(r["symbol"]), when(r["published_at"], now), str(r["source"]).strip()
            if not src:
                raise ValueError("thiếu nguồn")
            if table == "fundamentals":
                x = float(r["value"])
                if not math.isfinite(x) or not str(r["metric"]).strip() or not str(r["period"]).strip():
                    raise ValueError("thiếu period, metric hoặc value không hợp lệ")
                row = (sym, r["period"].strip(), r["metric"].strip().lower(), x, pub, src)
            else:
                if not str(r["title"]).strip():
                    raise ValueError("thiếu tiêu đề")
                ev = when(r["event_at"], now) if str(r.get("event_at") or "").strip() else None
                row = (sym, pub, ev, r["title"].strip(), (r.get("category") or "").strip() or None, src, (r.get("source_rank") or "").strip() or None, (r.get("url") or "").strip() or None)
        except (KeyError, ValueError, TypeError) as e:
            out["errors"].append(f"dòng {n}: {e}")
            continue
        cur = con.execute(f"INSERT OR IGNORE INTO {table} VALUES ({','.join('?' * len(row))})", row)
        out["added" if cur.rowcount else "same"] += 1
    con.commit()
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 3 or sys.argv[1] not in COLS:
        print(__doc__)
        return 2
    out = load(db.open_db(), sys.argv[1], core.read_csv(sys.argv[2], COLS[sys.argv[1]][:2] + ["source"]))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 1 if out["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
