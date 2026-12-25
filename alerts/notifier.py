"""Notification engine: Telegram Bot API and Discord webhook when configured in .env, and ALWAYS a line in logs/notifications.log.

Duplicate messages inside the dedup window and bursts above the hourly limit are suppressed (still logged, marked as suppressed).
Sending never raises: a channel that fails is recorded and the others still go out. Tokens are never written to the log.
"""
import datetime as dt
import hashlib
import json
import os
import urllib.request
from pathlib import Path

SEVERITIES = ("INFO", "WARN", "CRITICAL_ESCALATE")
ICON = {"INFO": "ℹ️", "WARN": "⚠️", "CRITICAL_ESCALATE": "🚨"}
LABEL = {"INFO": "THÔNG TIN", "WARN": "CẢNH BÁO", "CRITICAL_ESCALATE": "KHẨN CẤP - CẦN XỬ LÝ"}
DDL = "CREATE TABLE IF NOT EXISTS notifications (id INTEGER PRIMARY KEY, at TEXT NOT NULL, severity TEXT NOT NULL, key TEXT NOT NULL, title TEXT NOT NULL, channels TEXT, suppressed TEXT)"


class Notifier:
    def __init__(self, cfg, store, env=None, opener=urllib.request.urlopen, clock=None):
        self.cfg, self.store, self.opener = cfg["alerts"], store, opener
        self.env = os.environ if env is None else env
        self.log_path = Path(cfg["resolved"]["notifications_log"])
        self.clock = clock or (lambda: dt.datetime.now().replace(microsecond=0))
        store.con.execute(DDL)

    def channels(self):
        out = []
        if self.env.get("TELEGRAM_BOT_TOKEN") and self.env.get("TELEGRAM_CHAT_ID"):
            out.append("telegram")
        if self.env.get("DISCORD_WEBHOOK_URL"):
            out.append("discord")
        return out

    def _post(self, url, payload):
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json", "User-Agent": "model-ck-local/5.0"}, method="POST")
        with self.opener(req, timeout=15) as f:
            if f.status >= 300:
                raise OSError(f"HTTP {f.status}")

    def _scrub(self, text):
        for secret in (self.env.get("TELEGRAM_BOT_TOKEN"), self.env.get("DISCORD_WEBHOOK_URL")):
            if secret:
                text = text.replace(secret, "***")
        return text

    def _suppressed(self, severity, key, now):
        since = lambda minutes: (now - dt.timedelta(minutes=minutes)).isoformat()
        q = "SELECT count(*) FROM notifications WHERE suppressed IS NULL AND severity=? AND at>=?"
        if self.store.con.execute(q + " AND key=?", (severity, since(self.cfg["dedup_window_min"]), key)).fetchone()[0]:
            return "duplicate"
        if self.store.con.execute(q, (severity, since(60))).fetchone()[0] >= self.cfg["max_per_hour"][severity]:
            return "rate_limit"
        return None

    def send(self, severity, title, body="", now=None, dedup_key=None):
        """Dispatch one Vietnamese alert. Returns {"suppressed": reason or None, "delivered": [...], "errors": {...}}."""
        if severity not in SEVERITIES:
            raise ValueError(f"unknown severity {severity!r}")
        now = now or self.clock()
        key = hashlib.sha256((dedup_key or title + "|" + body).encode()).hexdigest()[:16]
        suppressed = self._suppressed(severity, key, now)
        delivered, errors = [], {}
        text = f"{ICON[severity]} [{LABEL[severity]}] {title}\n{body}".strip()
        if not suppressed:
            for ch in self.channels():
                try:
                    if ch == "telegram":
                        self._post(f"https://api.telegram.org/bot{self.env['TELEGRAM_BOT_TOKEN']}/sendMessage", {"chat_id": self.env["TELEGRAM_CHAT_ID"], "text": text[:4000]})
                    else:
                        self._post(self.env["DISCORD_WEBHOOK_URL"], {"content": text[:1900]})
                    delivered.append(ch)
                except Exception as e:
                    errors[ch] = self._scrub(f"{type(e).__name__}: {e}")[:200]
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": now.isoformat(), "severity": severity, "title": title, "body": body, "delivered": delivered + ["file"], "errors": errors, "suppressed": suppressed}, ensure_ascii=False) + "\n")
        self.store.con.execute("INSERT INTO notifications (at, severity, key, title, channels, suppressed) VALUES (?,?,?,?,?,?)", (now.isoformat(), severity, key, title, ",".join(delivered + ["file"]), suppressed))
        return {"suppressed": suppressed, "delivered": delivered + ["file"], "errors": errors}
