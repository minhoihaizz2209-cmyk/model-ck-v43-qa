"""Worker nền của V4.2: bộ máy điều phối agent.

  python -m v42.worker [--interval 30]

Mỗi vòng: ghi kết quả thực tế cho các dự báo đã đến hạn; chạy lại chuỗi agent khi dữ liệu thay đổi hoặc khi dashboard yêu cầu.
Dữ liệu không đổi thì chỉ chờ, không chạy lại cho có. Trạng thái thật được ghi vào data/run/worker.json; máy chủ chỉ đọc file này.
"""
import argparse
import json
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

from v4 import core
from v41 import store as s41
from . import agents as ag, db, orchestrator, sysinfo


def read_status(run_dir=None):
    try:
        return json.loads(((run_dir or db.RUN) / "worker.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def is_online(w, now=None):
    return bool(w) and sysinfo.alive(w["pid"]) and (now or time.time()) - w["heartbeat_ts"] < 3 * w["interval"] + 10


def fingerprint(con):
    return list(con.execute("""SELECT (SELECT max(date) FROM prices), (SELECT count(*) FROM prices), (SELECT count(*) FROM news), (SELECT count(*) FROM fundamentals),
                                      (SELECT count(*) FROM positions)""").fetchone())


class Worker:
    def __init__(self, path=None, run_dir=None, interval=30, kind="RESEARCH"):
        self.path, self.dir, self.kind = path or db.DB, run_dir or db.RUN, kind
        self.dir.mkdir(parents=True, exist_ok=True)
        old = read_status(self.dir) or {}
        self.s = {"pid": os.getpid(), "started_at": s41.stamp(), "interval": interval, "state": "KHOI_DONG", "current": None, "reason": None, "ticks": 0, "runs": 0,
                  "fingerprint": old.get("fingerprint"), "last_run": old.get("last_run"), "last_resolved": old.get("last_resolved"), "last_error": None,
                  "agents": {c.name: {"phase": "CHO", "task": None} for c in ag.PIPELINE}}
        self.beat()

    def beat(self):
        self.s |= {"heartbeat": s41.stamp(), "heartbeat_ts": time.time()}
        tmp = self.dir / f"worker.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(self.s, ensure_ascii=False), encoding="utf-8")
        for _ in range(20):                            # trên Windows, đổi tên hỏng nếu máy chủ đang đọc đúng lúc đó
            try:
                return os.replace(tmp, self.dir / "worker.json")
            except PermissionError:
                time.sleep(.05)

    def event(self, agent, phase, info):
        a = self.s["agents"][agent]
        if phase == "DANG_XU_LY":
            a |= {"phase": phase, "task": f"{info['role']} Ngày dữ liệu {info['asof']}, {info['symbols']} mã.", "started_at": s41.stamp()}
            self.s["current"] = agent
        else:
            a |= {"phase": phase} | info
        self.beat()

    def tick(self):
        """Một vòng. Trả về kết quả lượt chạy agent, hoặc None nếu không có gì để làm."""
        self.s["ticks"] += 1
        trigger = self.dir / "trigger"
        asked = trigger.exists()
        if asked:
            trigger.unlink()
        con = db.open_db(self.path, self.kind)
        try:
            fp, resolved = fingerprint(con), orchestrator.resolve(con)
            if resolved:
                self.s["last_resolved"] = {"at": s41.stamp(), "outcomes": resolved}
                logging.info("Đã ghi %s kết quả thực tế cho dự báo đến hạn", resolved)
            reason = "yêu cầu từ dashboard" if asked else "dữ liệu thay đổi" if fp != self.s["fingerprint"] else None
            if not reason:
                return None
            self.s |= {"state": "DANG_CHAY", "reason": reason}
            for a in self.s["agents"].values():
                a |= {"phase": "XEP_HANG", "task": None}
            self.beat()
            logging.info("Chạy chuỗi agent: %s", reason)
            res = orchestrator.run(con, on_event=self.event)
            self.s |= {"fingerprint": fp, "runs": self.s["runs"] + 1, "last_run": {k: res[k] for k in ("run_id", "asof", "status", "sealed", "failed")} | {"at": s41.stamp(), "reason": reason}}
            logging.info("Xong: %s, khóa %s dự báo, agent hỏng: %s", res["status"], res["sealed"], res["failed"] or "không")
            return res
        finally:
            con.close()
            for a in self.s["agents"].values():
                a["phase"] = "CHO"
            self.s |= {"state": "NGHI", "current": None}
            self.beat()

    def loop(self, stop=lambda: False):
        while not stop():
            try:
                self.tick()
                self.s["last_error"] = None
            except Exception as e:                     # worker không được chết vì một vòng hỏng
                logging.exception("Vòng worker hỏng")
                self.s["last_error"] = f"{s41.stamp()} {type(e).__name__}: {e}"
            until = time.time() + self.s["interval"]
            while time.time() < until and not stop() and not (self.dir / "trigger").exists():
                self.beat()
                time.sleep(2)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--interval", type=int, default=30)
    a = ap.parse_args()
    (core.ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(handlers=[RotatingFileHandler(core.ROOT / "logs" / "v42_worker.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
                        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    old = read_status()
    if is_online(old):
        sys.exit(f"Worker đã chạy (PID {old['pid']}). Không khởi động bản thứ hai.")
    logging.info("Worker khởi động, PID %s, chu kỳ %s giây", os.getpid(), a.interval)
    Worker(interval=a.interval).loop()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
