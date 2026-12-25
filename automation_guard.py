#!/usr/bin/env python3
"""automation_guard.py - bộ lập lịch bọc ngoài runner.py (chỉ dùng thư viện chuẩn, Linux).

Đặt cạnh runner.py. Các lệnh:
  python3 automation_guard.py repair            # xem trước lỗi dữ liệu cần sửa, KHÔNG ghi gì
  python3 automation_guard.py repair --apply    # sao lưu rồi sửa
  python3 automation_guard.py once              # chạy các việc đang đến hạn rồi thoát (GitHub Actions)
  python3 automation_guard.py once --only TEN   # chỉ xét một việc
  python3 automation_guard.py daemon            # chạy liên tục trong VM
  python3 automation_guard.py status            # tình trạng ngắn gọn

Cấu hình: automation.json. Trạng thái: data/automation_state.json. Log: logs/automation_NGAY.log
"""
import argparse
import datetime as dt
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

if os.name == "nt":
    import msvcrt

    def lock_file(f):
        """Khóa không chờ. Ném OSError nếu tiến trình khác đang giữ."""
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

    def kill_tree(pid):
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
else:
    import fcntl

    def lock_file(f):
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def kill_tree(pid):
        os.killpg(pid, signal.SIGKILL)

ICT = dt.timezone(dt.timedelta(hours=7))
TICK_SECONDS = 20          # ngủ từng nhịp ngắn, luôn so với đồng hồ thật
FREEZE_SECONDS = 60        # một nhịp kéo dài hơn mức này nghĩa là VM đã bị đóng băng
RETRY_MINUTES = 10
MAX_ATTEMPTS = 3
STALE_HOURS = 2


def now_ict():
    return dt.datetime.now(ICT)


def hhmm(text):
    h, m = text.split(":")
    return dt.time(int(h), int(m))


def write_json(path, data):
    """Ghi nguyên tử: mất điện giữa chừng cũng không hỏng file cũ."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def parse_time(value):
    """Đọc mốc thời gian ISO. Không ghi múi giờ thì hiểu là UTC."""
    try:
        t = dt.datetime.fromisoformat(str(value).strip().replace(" UTC", "+00:00").replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def run_stamps(node, key=""):
    """Các mốc giờ chạy có ghi múi giờ trong file trạng thái (bỏ qua giờ sửa tài liệu nguồn)."""
    if isinstance(node, dict):
        return [t for k, v in node.items() for t in run_stamps(v, k)]
    if isinstance(node, list):
        return [t for v in node for t in run_stamps(v, key)]
    text = str(node).strip().replace(" ICT", "+07:00")
    if re.search(r"run|complet|finish|execut|updated", key, re.I) and re.search(r"\d\d:\d\d.*(Z|UTC|[+-]\d\d:?\d\d)$", text):
        t = parse_time(text)
        return [t] if t else []
    return []


class Guard:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.cfg = json.loads((self.root / "automation.json").read_text(encoding="utf-8"))
        self.state_path = self.root / "data" / "automation_state.json"
        self.state = {"jobs": {}}
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))

    # ---------- log và trạng thái ----------
    def log_path(self):
        return self.root / "logs" / f"automation_{now_ict():%Y-%m-%d}.log"

    def log(self, message):
        line = f"{now_ict():%Y-%m-%d %H:%M:%S} ICT | {message}"
        print(line, flush=True)
        path = self.log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def save(self):
        write_json(self.state_path, self.state)

    # ---------- quyết định việc nào đến hạn ----------
    def due_key(self, job, now):
        """Trả về khóa của lượt chạy đang đến hạn, hoặc None."""
        if now.isoweekday() not in job.get("days", [1, 2, 3, 4, 5, 6, 7]):
            return None
        if f"{now:%Y-%m-%d}" in job.get("skip_dates", []):
            return None
        if job["type"] == "daily":
            return f"{now:%Y-%m-%d}" if now.time() >= hhmm(job["not_before"]) else None
        start_t, end_t = (hhmm(x) for x in job["window"].split("-"))
        start = now.replace(hour=start_t.hour, minute=start_t.minute, second=0, microsecond=0)
        end = now.replace(hour=end_t.hour, minute=end_t.minute, second=0, microsecond=0)
        step = dt.timedelta(minutes=job["interval_minutes"])
        if now < start:
            return None
        slot = start + ((now - start) // step) * step
        return f"{slot:%Y-%m-%d %H:%M}" if slot <= end else None

    def is_due(self, job, now):
        key = self.due_key(job, now)
        if key is None:
            return None
        st = self.state["jobs"].get(job["name"], {})
        if st.get("last_success_key") == key:
            return None
        if st.get("last_key") == key:                      # lượt này đã thử và hỏng
            if st.get("attempts", 0) >= MAX_ATTEMPTS:
                return None
            last = parse_time(st.get("last_started_at"))
            if last and now - last < dt.timedelta(minutes=RETRY_MINUTES):
                return None
        return key

    def log_missed(self, job, key):
        """Lỡ nhiều lượt thì chỉ chạy bù lượt mới nhất và ghi rõ số lượt đã lỡ."""
        prev = self.state["jobs"].get(job["name"], {}).get("last_key")
        if job["type"] != "slot":
            return
        start = f"{key[:10]} {job['window'].split('-')[0]}"
        fmt = "%Y-%m-%d %H:%M"
        cur = dt.datetime.strptime(key, fmt)
        step = dt.timedelta(minutes=job["interval_minutes"])
        base = dt.datetime.strptime(start, fmt) - step
        if prev and prev[:10] == key[:10]:
            base = dt.datetime.strptime(prev, fmt)
        missed = (cur - base) // step - 1
        if missed > 0:
            self.log(f"[{job['name']}] LỠ {missed} lượt trước {key[11:]}, chỉ chạy lượt mới nhất")

    # ---------- chạy một việc ----------
    def run_job(self, job, key):
        self.log_missed(job, key)
        st = self.state["jobs"].setdefault(job["name"], {})
        st["attempts"] = st.get("attempts", 0) + 1 if st.get("last_key") == key else 1
        st.update(last_key=key, last_started_at=now_ict().isoformat(timespec="seconds"), last_result="running")
        self.save()
        cmd = [sys.executable if c in ("python", "python3") else c for c in job["cmd"]]
        self.log(f"[{job['name']}] BẮT ĐẦU lượt {key} (lần thử {st['attempts']})")
        t0 = time.time()
        with self.log_path().open("ab") as out:
            try:
                p = subprocess.Popen(cmd, cwd=self.root, stdout=out, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, start_new_session=True)
                try:
                    code = p.wait(timeout=job.get("timeout_minutes", 15) * 60)
                except subprocess.TimeoutExpired:
                    kill_tree(p.pid)
                    p.wait()
                    code = "timeout"
                except BaseException:                       # daemon bị dừng: không bỏ lại tiến trình con
                    kill_tree(p.pid)
                    p.wait()
                    raise
            except OSError as e:
                code = f"không chạy được: {e}"
        missing = [f for f in job.get("must_exist", []) if not (self.root / f).exists()]
        ok = code == 0 and not missing
        st["last_result"] = "ok" if ok else f"lỗi: {code}" + (f", thiếu {missing}" if missing else "")
        st["last_finished_at"] = now_ict().isoformat(timespec="seconds")   # luôn là giờ thật
        if ok:
            st["last_success_key"] = key
        self.save()
        self.log(f"[{job['name']}] {'XONG' if ok else 'THẤT BẠI'} sau {time.time() - t0:.0f}s - {st['last_result']}")
        return ok

    def run_due(self, only=None):
        """Chạy mọi việc đến hạn. Trả về số việc thất bại."""
        failed = 0
        for job in self.cfg["jobs"]:
            if (only and job["name"] != only) or not job.get("enabled", True):
                continue
            key = self.is_due(job, now_ict())
            if key and not self.run_job(job, key):
                failed += 1
        return failed

    def daemon(self):
        self.log(f"Daemon khởi động, PID {os.getpid()}")
        while True:
            self.run_due()
            self.state["heartbeat"] = now_ict().isoformat(timespec="seconds")
            self.save()
            before = time.time()
            time.sleep(TICK_SECONDS)
            gap = time.time() - before
            if gap > FREEZE_SECONDS:
                self.log(f"CẢNH BÁO: VM bị đóng băng khoảng {gap / 60:.0f} phút")

    # ---------- sửa dữ liệu hỏng ----------
    def repair(self, apply):
        todo = []
        ks = self.root / self.cfg.get("knowledge_state", "data/knowledge_workflow_state.json")
        if ks.exists():
            raw = ks.read_text(encoding="utf-8")
            data = json.loads(raw)
            stamps = [t for t in run_stamps(data) if t <= now_ict()]
            real = max(stamps) if stamps else dt.datetime.fromtimestamp(ks.stat().st_mtime, ICT)
            real_day = f"{real.astimezone(ICT):%Y-%m-%d}"
            if str(data.get("last_completed_date", "")) > real_day:
                todo.append(("knowledge", ks, data, real_day))
                print(f"- {ks.name}: last_completed_date={data['last_completed_date']} nhưng lần chạy thật là {real_day}")
        db = self.root / self.cfg.get("database", "data/platform.db")
        stale = self.find_stale(db) if db.exists() else None
        if stale and stale["ids"]:
            todo.append(("db", db, stale, None))
            print(f"- {db.name}: {len(stale['ids'])} dòng analysis_cycles kẹt 'running' quá {STALE_HOURS} giờ: {stale['ids']}")
        if not todo:
            print("Không có gì cần sửa.")
            return 0
        if not apply:
            print("Mới xem trước, chưa ghi gì. Thêm --apply để sửa.")
            return 0
        backup = self.root / "data" / f"backup_{now_ict():%Y%m%d_%H%M%S}"
        backup.mkdir(parents=True)
        for kind, path, info, day in todo:
            if kind == "knowledge":
                shutil.copy2(path, backup / path.name)
                info["repaired_from"] = info["last_completed_date"]
                info["last_completed_date"] = day
                write_json(path, info)
            else:
                with sqlite3.connect(path) as src, sqlite3.connect(backup / path.name) as dst:
                    src.backup(dst)
                marks = ",".join("?" * len(info["ids"]))
                with sqlite3.connect(path, timeout=30) as con:
                    con.execute(f"UPDATE analysis_cycles SET status=? WHERE status='running' "
                                f"AND \"{info['id_col']}\" IN ({marks})", [info["new_status"], *info["ids"]])
        self.log(f"Đã sửa {len(todo)} mục, bản sao lưu ở {backup.relative_to(self.root)}")
        return 0

    @staticmethod
    def find_stale(db):
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as con:
            info = con.execute("PRAGMA table_info(analysis_cycles)").fetchall()
            cols = [c[1] for c in info]
            time_col = next((c for c in ("started_at", "start_time", "created_at", "timestamp") if c in cols), None)
            id_col = next((c[1] for c in info if c[5]), None) or next((c for c in ("cycle_id", "id") if c in cols), None)
            if "status" not in cols or not time_col or not id_col:
                print(f"- Bỏ qua analysis_cycles: không nhận ra cột (có: {cols})")
                return None
            known = {r[0] for r in con.execute("SELECT DISTINCT status FROM analysis_cycles")}
            limit = now_ict() - dt.timedelta(hours=STALE_HOURS)
            rows = con.execute(f"SELECT \"{id_col}\", \"{time_col}\" FROM analysis_cycles WHERE status='running'").fetchall()
        ids = [i for i, t in rows if (p := parse_time(t)) and p < limit]
        new = next((s for s in ("failed", "error", "aborted") if s in known), "failed")
        return {"ids": ids, "id_col": id_col, "new_status": new}

    def status(self):
        now = now_ict()
        beat = parse_time(self.state.get("heartbeat"))
        age = f"{(now - beat).total_seconds() / 60:.0f} phút trước" if beat else "chưa có"
        print(f"Bây giờ {now:%Y-%m-%d %H:%M} ICT | nhịp daemon gần nhất: {age}")
        for job in self.cfg["jobs"]:
            st = self.state["jobs"].get(job["name"], {})
            print(f"  {job['name']}: thành công gần nhất {st.get('last_success_key', '-')} | "
                  f"kết quả cuối: {st.get('last_result', '-')} | đến hạn: {self.is_due(job, now) or 'không'}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")                # console Windows mặc định không in được tiếng Việt
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["once", "daemon", "status", "repair"])
    ap.add_argument("--root", default=Path(__file__).resolve().parent)
    ap.add_argument("--only")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    if a.command == "status":
        return Guard(a.root).status()
    lock_path = Path(a.root) / "data" / "automation.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock:
        try:
            lock_file(lock)
        except OSError:
            print("Đã có một tiến trình automation_guard đang chạy, thoát.")
            return 3
        g = Guard(a.root)                                   # đọc trạng thái sau khi giữ khóa
        if a.only and a.only not in [j["name"] for j in g.cfg["jobs"]]:
            print(f"Không có việc tên {a.only}")
            return 2
        if a.command == "repair":
            return g.repair(a.apply)
        if a.command == "once":
            return 1 if g.run_due(a.only) else 0
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        try:
            g.daemon()
        except (KeyboardInterrupt, SystemExit):
            g.log("Daemon dừng")
    return 0


if __name__ == "__main__":
    sys.exit(main())
