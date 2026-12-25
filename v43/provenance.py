"""Phong bì nguồn gốc dữ liệu: mọi phản hồi API của V4.3 có dạng {"meta": {...}, "data": ...}.

meta nói rõ số liệu đến từ đâu, thuộc loại nào và tính đến lúc nào, để giao diện không bao giờ hiển thị số mô phỏng như số thật.
"""
import json
from pathlib import Path

from v4 import core

SOURCES = ("SSI_FC_DATA", "LOCAL_DB", "MODEL_ENGINE", "DEMO_FIXTURE")
STATUSES = ("LIVE", "DELAYED", "CACHED", "SIMULATED", "PREDICTED", "DEMO")
VERSION_FILE = core.ROOT / "config" / "version.json"


def stamp(t=None):
    """ISO-8601 kèm múi giờ Việt Nam."""
    t = t or core.now_ict()
    return t.replace(microsecond=0, tzinfo=None).isoformat() + "+07:00"


def price_asof(con):
    """Thời điểm của giá mới nhất trong CSDL (giá đóng cửa, 15:00) và lý do nếu đã cũ."""
    day = con.execute("SELECT max(date) FROM prices").fetchone()[0]
    if not day:
        return None, True, "CSDL chưa có giá"
    age = (core.now_ict().date() - core.dt.date.fromisoformat(day)).days
    current = core.last_closed_session(core.now_ict(), core.holidays())
    stale = day < current
    return day + "T15:00:00+07:00", stale, f"Giá mới nhất là ngày {day}, cũ {age} ngày; chưa có nguồn giá trực tuyến (SSI FastConnect chưa cấu hình)" if stale else None


def demo(con):
    """CSDL thử nghiệm (kind=TEST) chỉ chứa dữ liệu dựng sẵn."""
    try:
        return core.db_kind(con) == "TEST"
    except Exception:
        return False


def envelope(con, source="LOCAL_DB", status="CACHED", as_of=None, stale=None, reason=None):
    if source not in SOURCES or status not in STATUSES:
        raise ValueError(f"nguồn hoặc trạng thái dữ liệu không hợp lệ: {source}, {status}")
    if demo(con):                                           # G43-13: số dựng sẵn không bao giờ mang nhãn nào khác ngoài DEMO
        source, status = "DEMO_FIXTURE", "DEMO"
    p_asof, p_stale, p_reason = price_asof(con)
    return {"data_source": source, "data_status": status, "as_of_timestamp": as_of or p_asof, "fetched_at": stamp(),
            "is_stale": p_stale if stale is None else stale, "stale_reason": (p_reason if stale is None else reason)}


def git_head():
    """(nhánh, commit, số commit) đọc thẳng từ .git; không gọi tiến trình con."""
    try:
        g = core.ROOT / ".git"
        if g.is_file():
            g = Path(g.read_text(encoding="utf-8").split("gitdir:", 1)[1].strip())
        head, common = (g / "HEAD").read_text(encoding="utf-8").strip(), g
        if (g / "commondir").exists():
            common = (g / (g / "commondir").read_text(encoding="utf-8").strip()).resolve()
        if not head.startswith("ref:"):
            return "(không ở nhánh nào)", head[:7], None
        ref = head[4:].strip()
        if (common / ref).exists():
            commit = (common / ref).read_text(encoding="utf-8").strip()
        else:
            commit = next((l.split()[0] for l in (common / "packed-refs").read_text(encoding="utf-8").splitlines() if l.endswith(" " + ref)), "")
        log = g / "logs" / "HEAD"
        return ref.removeprefix("refs/heads/"), commit[:7], len(log.read_text(encoding="utf-8", errors="replace").splitlines()) if log.exists() else None
    except (OSError, IndexError):
        return None, None, None


def version():
    """Nguồn duy nhất của thông tin phiên bản: config/version.json. Số build lấy từ Git lúc chạy."""
    v = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
    branch, commit, n = git_head()
    return {k: v[k] for k in ("product", "version", "released", "release_date", "environment", "model_version", "updated_at")} | {
        "label": f"{v['product']} V{v['version']}", "build": f"{commit or 'không rõ'}" + (f".{n}" if n else ""), "branch": branch, "changelog": v["changelog"]}
