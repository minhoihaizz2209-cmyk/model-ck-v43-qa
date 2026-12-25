<!-- Nguyen van bao cao cua Gemini (agy -p --mode plan), 25/12/2026, tren commit 5bdc95f. Claude Code chi luu lai, khong sua noi dung. -->
# Independent QA Review Report — `v42/`

**Scope reviewed:** [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py), [v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py), [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py), [v42/ingest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/ingest.py), [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py), [v42/db.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/db.py), [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html), plus supporting modules ([v4/core.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v4/core.py), [v4/app.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v4/app.py), [v41/store.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/store.py), [v41/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/agents.py), [v41/experiment.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/experiment.py), [v41/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/server.py), [tools/quant/forecast_eval.py](file:///C:/Users/Hi/Projects/model-ck-gemini/tools/quant/forecast_eval.py), [tools/quant/regime.py](file:///C:/Users/Hi/Projects/model-ck-gemini/tools/quant/regime.py), [tools/quant/strategy_gate.py](file:///C:/Users/Hi/Projects/model-ck-gemini/tools/quant/strategy_gate.py)) and [tests/test_v42.py](file:///C:/Users/Hi/Projects/model-ck-gemini/tests/test_v42.py).

---

## Summary of Findings

| ID | Severity | Area | Location | Short Description |
|---|---|---|---|---|
| QA-01 | **BLOCKER** | Financial calculation | [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L235) (`Risk.run`) | `var5_5d` and `worst_5d` are always `0.0` when `len(c) <= 500`, and use wrong horizons (1–4d) for `501..504` |
| QA-02 | **BLOCKER** | Look-ahead leakage | [v42/ingest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/ingest.py#L20-L27) (`when`) | Timezone offsets are stripped without converting to ICT (+07:00), and seconds are truncated, leaking post-close/future news & fundamentals |
| QA-03 | **MAJOR** | Look-ahead leakage | [v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py#L25-L33) (`evidence`, `gate`, `run`) | Historical `orchestrator.run(con, asof=D)` injects future `reports/v41/dev.json` and `holdout.json` results and stamps them `as_of=D` |
| QA-04 | **MAJOR** | Look-ahead leakage | [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L50-L53) (`parts`, `run`) | No purge/embargo gap between `train`/`val` and `val`/`test`; last `h-1` days of `val` realize outcomes inside `test` |
| QA-05 | **MAJOR** | Financial calculation | [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L261-L262) (`Portfolio.run`) | Multi-lot holdings of the same symbol overwrite each other in `val` while `cost` sums all lots, corrupting PnL and weights |
| QA-06 | **MAJOR** | Financial calculation | [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L266-L267) (`Portfolio.run`) | Portfolio volatility aligns cross-stock returns by reverse array index `-k` instead of calendar date |
| QA-07 | **MAJOR** | Financial calculation | [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L120-L132) (`feedback`) | Overlapping daily `T+5`/`T+10` dates are passed as independent `clusters`, prematurely promoting memory entries to `DA_KIEM_CHUNG` |
| QA-08 | **MAJOR** | Financial calculation | [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L136-L146) (`Fundamental.run`) | P/E hardcodes `* 1000` with no unit/TTM-vs-quarterly check, and `ORDER BY published_at` is non-deterministic when multiple periods share `published_at` |
| QA-09 | **MAJOR** | Logic / edge case | [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L156-L170) (`Macro.run`) | `TypeError` crash when `USDVND` has `1..20` recent rows (`fx is None` while `stale is False`); `IndexError`/`KeyError` on empty or short market/price tables |
| QA-10 | **MAJOR** | Logic / edge case | [v42/ingest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/ingest.py#L30-L51) (`load`) | `None` CSV fields become literal `"NONE"`/`"None"` or raise uncaught `AttributeError`, aborting ingestion |
| QA-11 | **MAJOR** | Integrity | [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L29-L63) (`last_run`, `overview`) & [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L177-L194) | Rejected (`BAC_BO`) or failed (`LOI`) latest runs are served and rendered in the Overview Watchlist without warning or fallback |
| QA-12 | **MAJOR** | Integrity | [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L42-L45) (`health`) | `/health` only checks V4 `forecast_ledger` triggers, not the V4.1/V4.2 immutability triggers on `replay_forecast`, `replay_outcome`, `memory` |
| QA-13 | **MAJOR** | Integrity | [v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py#L36-L48) (`seal`) & [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L87-L95) | `seal()` always writes `regime=None`; namespace collision on `(v42_baseline, D1/D5/D10)` with `INSERT OR IGNORE` causes DB vs `backtest.json` divergence |
| QA-14 | **MAJOR** | Logic / UI bug | [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L189) (`drawOverview`, `openSymbol`) | `SIM` symbol with `< 120` sessions (`close == null`) displays `-100,0%` PnL; `SIM` symbol with 0 price rows throws `TypeError` in `openSymbol` |
| QA-15 | **MINOR** | Look-ahead / edge case | [tools/quant/forecast_eval.py](file:///C:/Users/Hi/Projects/model-ck-gemini/tools/quant/forecast_eval.py#L257-L269) (`score_group`) | Cumulative baseline `ref[i]` indexes by `i - h + 1` rather than `due <= dates[i]`, leaking halted-stock outcomes across sessions |
| QA-16 | **MINOR** | Look-ahead / validation | [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L51-L54) (`validate`, `Validation.run`) | `validate()` checks only `as_of[:10]` (allowing same-day post-close timestamps & non-ISO dates); `Validation` trusts self-reported `evidence_t` and `calibrated` |
| QA-17 | **MINOR** | Look-ahead / encapsulation | [v41/store.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/store.py#L76-L95) (`Panel.view`) | `Panel.view(day)` exposes uncut `full_index` and shared mutable `labels` containing future dates |
| QA-18 | **MINOR** | Financial calculation | [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L115-L121) (`Quant.run`, `Macro.run`) | Cutler's SMA RSI instead of Wilder's smoothed RSI; ambiguous `vol_annual` (20d vs 60d); `Macro` breadth divides `len(ok)` numerator by `n_symbols` denominator |
| QA-19 | **MINOR** | Logic / edge cases | [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L50-L112), [v42/ingest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/ingest.py#L23-L26), [v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py#L76), [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L108-L118) | Small-dataset crashes in `backtest.py` (`parts`, `proto[5]` lock, commit before `weekly_strategy`, `weekly_strategy` ignoring `dev`/`--tag`); same-day date-only rejection in `ingest.when`; unisolated duplicate-symbol outputs in `orchestrator`; query validation before `Host` check in `server.py` |

---

## Detailed Findings

### QA-01 — `BLOCKER` — Wrong 5-day return slicing makes `var5_5d` and `worst_5d` equal `0.0` for `len(c) <= 500`
- **File & function:** [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L223-L246), `Risk.run` (line 235)
- **What is wrong:**
  ```python
  r5 = sorted(b / a - 1 for a, b in zip(c[-505:], c[-500:]))
  ```
  `Risk.run` only guards `len(c) < 61`. Whenever `61 <= len(c) <= 500`, Python clamps both `c[-505:]` and `c[-500:]` to the entire list `c[0:]`, so `zip` pairs every element with itself (`c[i]` with `c[i]`), producing `r5 = [0.0, 0.0, ..., 0.0]`. Consequently, `var5_5d` and `worst_5d` are silently reported as `0.0%` (zero 5-day tail risk!). Furthermore, when `501 <= len(c) <= 504`, `c[-505:]` starts at index `0` while `c[-500:]` starts at `len(c) - 500`, so `zip` computes `(len(c) - 500)`-day returns (1d, 2d, 3d, or 4d) instead of 5-day returns.
- **Concrete input that triggers it:** Any symbol with `len(c) = 420` (including every symbol in `tests/test_v42.py`'s `panel()`!). `Risk.run` outputs `"var5_5d": 0.0`, `"worst_5d": 0.0`, and fact `"420 cửa sổ 5 phiên; tệ nhất +0.0%"`. With `len(c) = 502`, it computes 2-day returns.
- **Suggested fix:** Slice once and offset by `+5`, matching `core.baseline`:
  ```python
  c5 = c[-505:]
  r5 = sorted(b / a - 1 for a, b in zip(c5, c5[5:]))
  ```

---

### QA-02 — `BLOCKER` — Timezone stripping and second truncation in `ingest.when()` cause look-ahead leakage
- **File & function:** [v42/ingest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/ingest.py#L20-L27), `when` (and [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L77), `Ctx.__init__`)
- **What is wrong:**
  ```python
  t = dt.datetime.fromisoformat(s)
  if len(s) <= 10:
      t = t.replace(hour=23, minute=59)
  if t.replace(tzinfo=None) > now.replace(tzinfo=None):
      raise ValueError(f"thời điểm công bố ở tương lai: {s}")
  return t.replace(tzinfo=None).isoformat(timespec="minutes")
  ```
  1. **Timezone look-ahead:** Calling `t.replace(tzinfo=None)` discards any timezone offset without converting to ICT (`+07:00`). An ISO timestamp in UTC (`Z` or `+00:00`) or US time is stored as if it were Vietnam local time—shifting it backwards by 7+ hours—and is also compared against naive `now` in the wrong timezone (bypassing the future-timestamp guard).
  2. **Seconds truncation:** `isoformat(timespec="minutes")` truncates `15:00:01`–`15:00:59` down to `15:00`, which then passes `published_at <= asof + "T15:00"`.
- **Concrete input that triggers it:**
  - `now = dt.datetime(2025, 7, 31, 15, 0, tzinfo=core.ICT)`, CSV row `published_at = "2025-07-31T10:00:00Z"` (which is **17:00 ICT**, 2 hours after HOSE close and 2 hours in the future). `when()` does not reject it and returns `"2025-07-31T10:00"`. `News.run` / `Fundamental.run` for `asof = "2025-07-31"` then includes this post-close event.
  - `published_at = "2025-07-31T15:00:45"` is truncated to `"2025-07-31T15:00"` and passes `published_at <= "2025-07-31T15:00"`.
- **Suggested fix:** Normalize aware datetimes to `core.ICT` before comparing and storing, and preserve seconds (`timespec="seconds"`, with `Ctx.cutoff = asof + "T15:00:00"`):
  ```python
  now_ict = now.astimezone(core.ICT) if now.tzinfo else now.replace(tzinfo=core.ICT)
  t = dt.datetime.fromisoformat(s)
  if len(s) <= 10:
      if t.date() > now_ict.date():
          raise ValueError(f"thời điểm công bố ở tương lai: {s}")
      t = t.replace(hour=23, minute=59, second=59, tzinfo=core.ICT)
  else:
      t = t.astimezone(core.ICT) if t.tzinfo else t.replace(tzinfo=core.ICT)
      if t > now_ict:
          raise ValueError(f"thời điểm công bố ở tương lai: {s}")
  return t.replace(tzinfo=None).isoformat(timespec="seconds")
  ```

---

### QA-03 — `MAJOR` — Historical `orchestrator.run(con, asof=D)` leaks future `dev.json` / `holdout.json` reports
- **File & function:** [v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py#L25-L33) (`evidence`, `gate`, `run` line 61); [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L107-L124) (`Quant.run`), [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L256-L273) (`Portfolio.run`)
- **What is wrong:** `orchestrator.run(con, asof=D)` unconditionally loads static `reports/v41/dev.json` (computed through `2024-03-21`) and `reports/v41/holdout.json` (computed through `2025-08-01`) regardless of `asof`. `Quant` and `Portfolio` embed those future results in their metrics/summaries and stamp their `facts` with `as_of=ctx.asof`, bypassing `validate()`'s future-date check. Currently baseline probabilities are unaffected because `mom` t-stat is 0.84 and `gate` is `CHUA_CHUNG_MINH`, but if a future strategy gate ever passes (`DAT`), historical runs would retroactively use future holdout verdicts. (`tests/test_v42.py`'s `test_no_lookahead` misses this because both `full.db` and `cut.db` read the same on-disk `reports/v41/*.json`.)
- **Concrete input that triggers it:** `orchestrator.run(con, asof="2022-06-01")` when `reports/v41/holdout.json` (covering `2024-03-22`..`2025-08-01`) exists. `Portfolio` emits `fact("Kết quả cổng chiến lược: chưa chứng minh", "reports/v41/holdout.json", "2022-06-01")`.
- **Suggested fix:** Check the report's evaluation end date (e.g., `holdout.json`'s `_sample.to` and `dev.json`'s `holdout_from`) against `asof`; if `asof` precedes the report's period end, pass `{}` for `evidence` and `{"verdict": "CHUA_CO", "reason": "chưa có kết quả tại thời điểm asof"}` for `gate`.

---

### QA-04 — `MAJOR` — Missing purge/embargo gap between `train`/`val` and `val`/`test` in daily backtest
- **File & function:** [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L50-L53) (`parts`), [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L86-L103) (`run`)
- **What is wrong:** `parts()` assigns partitions solely by `asof` (`d < cut` -> `train`, `cut <= d < test_from` -> `val`, `d >= test_from` -> `test`) without purging forecasts whose `due` date crosses into the next partition. Because `D5` and `D10` are daily overlapping horizons, the last 4 days of `val` (for `T+5`) and last 9 days of `val` (for `T+10`) have realized outcomes computed from prices **inside the locked `test` holdout** (`>= 2024-03-22`). The same leakage occurs across the `train`/`val` boundary. This is visible in [reports/v42/backtest.json](file:///C:/Users/Hi/Projects/model-ck-gemini/reports/v42/backtest.json#L3218-L3229) (`val.to = "2024-03-21"`, `test.from = "2024-03-22"`). While `v42_baseline` is fixed, `backtest.py` supports `--tag` for new models and feeds `val` vs `test` errors into `feedback()`.
- **Concrete input that triggers it:** Running `v42.backtest` with `test_from = "2024-03-22"`: forecasts with `asof = "2024-03-21"` and `h = 10` are labeled `part = "val"` even though their realized price comes from early April 2024 (inside `test`).
- **Suggested fix:** Exclude (purge) any `train` row with `due >= cut` and any `val` row with `due >= test_from` (or assign `part` only when both `asof` and `due` lie strictly before the next split boundary).

---

### QA-05 — `MAJOR` — `Portfolio.run` (and `server.overview`) corrupts PnL and weights when a symbol has multiple `SIM` lots
- **File & function:** [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L253-L276), `Portfolio.run` (lines 261–262); [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L52), `overview`; [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L217), `openSymbol`
- **What is wrong:** `positions` has `PRIMARY KEY (book, lot_id)` and allows multiple lots of the same symbol. However, `Portfolio.run` computes:
  ```python
  val = {r["symbol"]: r["quantity"] * r["last"] for r in rows}
  total, cost = sum(val.values()), sum(r["quantity"] * r["buy_price"] for r in rows)
  ```
  The dict comprehension overwrites earlier lots for the same symbol in `val`, while `cost` sums **all** lots. `total`, `pnl`, `pnl_pct`, `max_weight`, `sector_weights`, and `vol_annual` are all corrupted. Similarly, `server.overview()` (`sim = {r["symbol"]: dict(r) ...}`) and `dashboard.html` (`sim = d.sim[0]`) silently drop extra lots.
- **Concrete input that triggers it:** Insert two `SIM` lots for `T00` (`lot_id="a"`, qty 100, buy_price 100; `lot_id="b"`, qty 100, buy_price 100) when latest close is `100`. `val` becomes `{"T00": 10000}`, `total = 10000`, `cost = 20000`, so `Portfolio` reports `pnl = -10000` and **`pnl_pct = -50.0%`** instead of `0.0%`.
- **Suggested fix:** Accumulate `val[s] = val.get(s, 0.0) + r["quantity"] * r["last"]` (and aggregate quantity & weighted-average `buy_price` per symbol in `server.overview()` and `openSymbol()`).

---

### QA-06 — `MAJOR` — `Portfolio.run` aligns historical returns across symbols by array index `-k` instead of date
- **File & function:** [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L266-L267), `Portfolio.run`
- **What is wrong:**
  ```python
  n = min(120, *(len(ctx.view.px[s][1]) - 1 for s in val))
  port = [sum(val[s] / total * (ctx.view.px[s][1][-k] / ctx.view.px[s][1][-k - 1] - 1) for s in val) for k in range(1, n + 1)]
  ```
  If one holding had a trading halt or missing session (including being halted on `ctx.asof`, since `Portfolio.run` queries `date <= asof` rather than restricting to `ctx.symbols`), `px[s][1][-k]` refers to different calendar dates across stocks, corrupting daily portfolio returns and `vol_annual`.
- **Concrete input that triggers it:** A 2-stock `SIM` portfolio where stock A trades every day and stock B was halted for 5 sessions (or halted on `asof`). Every index `k` pairs stock A's return on day `t` with stock B's return on day `t - 5`.
- **Suggested fix:** Map each symbol's returns by date (`{ds[i]: c[i]/c[i-1] - 1}`) and sum weighted returns across the sorted common/union dates (using `0.0` return on days a stock did not trade, over the last 120 market sessions).

---

### QA-07 — `MAJOR` — `backtest.feedback()` counts overlapping daily sessions as independent `clusters`
- **File & function:** [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L61-L70) (`error_classes`), [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L120-L132) (`feedback`)
- **What is wrong:** The `memory` table enforces `CHECK (status <> 'DA_KIEM_CHUNG' OR (n >= 30 AND clusters >= 8))` to prevent promoting patterns from too few independent time periods. However, `feedback()` passes raw distinct forecast dates (`a["dates"] + b["dates"]`) as `clusters` and checks `min(a["dates"], b["dates"]) >= 8`. For daily `T+5` and `T+10` forecasts, 8 consecutive trading days overlap almost completely and represent roughly 1 single 10-day market move, not 8 independent clusters (contrast with `tools/quant/forecast_eval.py` line 482, which groups into `7 * ceil(h / 5)`-day clusters). Combined with QA-04, a single shock near `test_from` can satisfy `min >= 8` in both `val` and `test`.
- **Concrete input that triggers it:** A single 2-week selloff spanning 8 consecutive sessions across 30 stocks in `val` and another 2-week selloff in `test` produces `n = 240`, `dates = 8` for `T+10`, promoting the error class to `status = "DA_KIEM_CHUNG"`, `confidence = "cao"`.
- **Suggested fix:** Count non-overlapping clusters of width `max(1, h)` sessions (or `7 * math.ceil(h / 5)` calendar days as in `forecast_eval.build_autopsy`) for both `ok` gating and the `clusters` column.

---

### QA-08 — `MAJOR` — `Fundamental.run` hardcodes P/E price scaling (`* 1000`) with no unit/period checks, and breaks ties arbitrarily
- **File & function:** [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L134-L149), `Fundamental.run` (lines 136, 141, 145)
- **What is wrong:**
  1. Line 145 computes `ctx.view.px[s][1][-1] * 1000 / m["eps"]`. This silently assumes `prices.close` is in **thousands of VND** (as in Kaggle `research.db`, contradicting `README.md` `"giá theo đồng"` and `v4.app demo`) AND `eps` is **annual/TTM in VND**. If a user ingests quarterly EPS (e.g., `period="2022Q1"` as in `tests/test_v42.py` line 142) or VND-denominated prices, `pe_adjusted_price` is off by ~4x or 1,000x with no check or warning. (Note: `Risk.run` line 236 `liq = .../1e6` has the same undocumented thousands-of-VND assumption.)
  2. Line 136 queries `ORDER BY published_at` without a secondary sort key. Because `fundamentals` has `PRIMARY KEY (symbol, period, metric, published_at)`, multiple periods released in the same filing (e.g., restated `2023Q4` and current `2024Q4`, or `2024Q4` and `2024FY`) have identical `published_at`. SQLite's return order is arbitrary, so `last = {r["metric"].lower(): r for r in rows}` can overwrite the newer period with an older one.
- **Concrete input that triggers it:**
  - Ingest `{"symbol": "FPT", "period": "2024Q1", "metric": "eps", "value": 1500, "published_at": "2024-04-20", "source": "BCTC"}` with `close = 120` (120,000 VND): P/E is reported as `80.0` instead of `~20.0`.
  - Ingest two rows with identical `published_at = "2025-01-20T09:00"` for `period = "2023Q4"` and `period = "2024Q4"`: SQLite returns them in arbitrary/PK order and can pick the wrong period.
- **Suggested fix:** Add `ORDER BY published_at, period` (and document/enforce period format such as `YYYYQ#` / `YYYYFY` / `YYYYTTM`), compute P/E only from an explicit `eps_ttm` metric (or clearly require and validate unit conventions in `ingest.py` / `meta`).

---

### QA-09 — `MAJOR` — `Macro.run` crashes when `USDVND` has `1..20` recent rows, and empty/short tables crash pipeline startup
- **File & function:** [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L156-L171), `Macro.run` (lines 157–168); [v41/store.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/store.py#L80), `Panel.__init__`; [v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py#L53), `run`
- **What is wrong:**
  1. In `Macro.run`:
     ```python
     stale = fxd is None or (core.dt.date.fromisoformat(ctx.asof) - core.dt.date.fromisoformat(fxd)).days > 7
     ...
     + ([] if stale else [fact(f"USD/VND 20 phiên {fx:+.2%}", SRC["market"], fxd)])
     ```
     `a41.market_state(ctx.view)` returns `fx = None` whenever `len(USDVND) <= 20`, even if `fxd` is recent (`stale == False`). Formatting `f"{fx:+.2%}"` then raises `TypeError: unsupported format string passed to NoneType.__format__`, failing `Macro` and marking the entire run `LOI`.
  2. `Macro.run` unconditionally indexes `c[-2]`, `c[-6]`, `c[-21]` on `VNINDEX` without checking `len(c)` (`IndexError` if `< 21` sessions exist up to `asof`), and `a41.market_state` crashes with `KeyError` if `USDVND` is absent or `IndexError` if `VNINDEX` has 0 rows `<= asof`.
  3. On an empty database (no `prices`/`bars` or no `VNINDEX` in `market`), `Panel.load(con)` crashes with `KeyError: 'VNINDEX'` and `orchestrator.run(con)` crashes with `IndexError` on `panel.sessions()[-1]`.
- **Concrete input that triggers it:** Populate `market` with 250 `VNINDEX` rows and 10 recent `USDVND` rows ending on `asof - 1 day`, then call `orchestrator.run(con)`. `Macro` fails with `TypeError`, causing `status = "LOI"` and `sealed = 0`.
- **Suggested fix:** Change `stale` in `Macro.run` to include `fx is None` (`stale = fx is None or fxd is None or ...`). Guard `len(c)` before computing `index_1d`/`5d`/`20d` (yield `THIEU_DU_LIEU` if `VNINDEX` is missing/empty), use `.get("VNINDEX", ([], []))` / `.get("USDVND", ([], []))` in `Panel`/`market_state`, and handle empty `panel.sessions()` gracefully in `orchestrator.run`.

---

### QA-10 — `MAJOR` — `ingest.load()` turns `None` fields into `"NONE"`/`"None"` or crashes with uncaught `AttributeError`
- **File & function:** [v42/ingest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/ingest.py#L30-L51), `load` (lines 34–46); [v4/core.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v4/core.py#L66-L70), `_symbol`
- **What is wrong:** When `csv.DictReader` parses a truncated CSV row (fewer columns than headers), missing fields have value `None`:
  1. `str(r["source"]).strip()` turns `None` into the truthy string `"None"`, bypassing `if not src:` and inserting `"None"` as the source.
  2. `core._symbol(None)` runs `str(None).strip().upper()` -> `"NONE"`, which matches `[A-Z0-9]{1,12}` and silently ingests a bogus ticker `"NONE"`.
  3. On lines 38–40 and 42–44, `not str(r["period"]).strip()` / `not str(r["title"]).strip()` evaluates `str(None)` -> `"None"` (truthy), then `r["period"].strip()` / `r["title"].strip()` raises `AttributeError`, which is **not** caught by `except (KeyError, ValueError, TypeError)`—crashing the whole batch and rolling back uncommitted valid rows.
- **Concrete input that triggers it:**
  - `ingest.load(con, "news", [{"symbol": None, "published_at": "2025-01-02", "title": "x", "source": None}], NOW)` -> inserts `symbol="NONE"`, `source="None"` with 0 errors.
  - `ingest.load(con, "news", [{"symbol": "FPT", "published_at": "2025-01-02", "title": None, "source": "s"}], NOW)` -> crashes with `AttributeError: 'NoneType' object has no attribute 'strip'`.
- **Suggested fix:** Reject `None` before stringifying in `_symbol` (`if v is None: raise ValueError(...)`) and in `ingest.load` use helper `def _req(r, k): v = r.get(k); s = "" if v is None else str(v).strip(); ...` for `source`, `period`, `metric`, and `title`. Also validate `table in COLS` inside `load()`.

---

### QA-11 — `MAJOR` — Dashboard Overview serves and displays forecasts from a rejected (`BAC_BO`) or failed (`LOI`) run
- **File & function:** [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L29-L31) (`last_run`), [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L48-L63) (`overview`), [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L177-L194) (`drawOverview`)
- **What is wrong:** `last_run(con)` selects the most recent finished row in `runs` regardless of `status`. If the latest run was rejected by `Validation` (`BAC_BO`, e.g., due to an overconfident or corrupted `Model` output) or failed (`LOI`), `overview(con)` still serves that rejected run's unsealed `model` outputs into `rows`, and `drawOverview()` renders them in the main Watchlist table with no warning banner or visual rejection state on the Overview tab (and if `Model` itself crashed, the Watchlist silently renders empty instead of indicating failure).
- **Concrete input that triggers it:** Trigger a rejected run (such as `Loud` in `test_validation_rejects_overconfident_model`, which produces `shown_confidence = 0.9` and `status = "BAC_BO"`), then fetch `/api/overview` or open `/`. The Watchlist displays the rejected `90%`-confidence forecast rows as if valid.
- **Suggested fix:** In `overview(con)` (and `symbol(con)`), either omit/redact `forecast` fields when `run["status"] != "DAT"` (or serve the last `DAT` run alongside `latest_failed_run` metadata), and render a prominent error banner in `drawOverview()` whenever the latest run is `BAC_BO` or `LOI`.

---

### QA-12 — `MAJOR` — `/health` does not verify V4.1/V4.2 immutability triggers
- **File & function:** [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L42-L45) (`health`), calling [v41/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/server.py#L32-L36) (`health`) and [v4/core.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v4/core.py#L344-L352) (`health`)
- **What is wrong:** `core.health(con)` only checks `set(fe.TRIGGERS) <= trig`, which covers the 4 V4 `forecast_ledger` triggers. V4.2 seals forecasts and outcomes in `replay_forecast`, `replay_outcome`, and `memory`, protected by 7 triggers defined in [v41/store.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/store.py#L40-L44) (`replay_forecast_update/delete`, `replay_outcome_update/delete`, `memory_update/delete`, `replay_sealed_first`). None of these 7 triggers are checked by `/health`.
- **Concrete input that triggers it:** Execute `DROP TRIGGER replay_forecast_update; DROP TRIGGER replay_sealed_first;` on `data/research.db`. `GET /health` still returns HTTP `200` with `{"status": "ok"}`.
- **Suggested fix:** Export the expected V4.1/V4.2 trigger names from `v41/store.py` and verify they are all present in `sqlite_master` inside `v41.server.health` (or `v42.server.health`), returning `status: "error"` (HTTP 503) if any are missing.

---

### QA-13 — `MAJOR` — `orchestrator.seal()` drops `regime` and collides with `backtest.run()` on `(v42_baseline, D1/D5/D10)`
- **File & function:** [v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py#L36-L48) (`seal`), [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L87-L95) (`run`)
- **What is wrong:**
  1. `seal()` initializes `reg = None` (line 38) and never reads `Macro`'s computed regime (`done["macro"][0]["metrics"]["regime"]`), so every forecast sealed by `orchestrator` has `regime = NULL` in `replay_forecast`.
  2. Both `orchestrator.seal()` and `backtest.run()` write to the same `(model='v42_baseline', protocol='D1'/'D5'/'D10', symbol, asof)` key space, but with different metadata: `seal()` writes `part='open'`, `regime=None`, and `due=core.add_sessions(asof, h, off)` (which uses [config/calendar.json](file:///C:/Users/Hi/Projects/model-ck-gemini/config/calendar.json) lacking 2021–2026 holidays), whereas `backtest.run()` writes `part='train'/'val'/'test'`, `regime=reg.get(d)`, and `due=ds[i+h]`. If `orchestrator.run(con, asof=D)` was run on a historical date before `backtest.run()`, `backtest.py`'s `INSERT OR IGNORE INTO replay_forecast` silently keeps the orchestrator's `part='open'`/`regime=None`/wrong-`due` row in the DB while scoring its own in-memory `raw` list for `backtest.json`—making the DB and `backtest.json` disagree.
- **Concrete input that triggers it:** Run `orchestrator.run(con, asof="2025-01-24")` (right before Tết 2025, which is missing from `calendar.json`) and then run `backtest.run(con)`. In `replay_forecast`, the `2025-01-24` rows remain `part='open'`, `regime=NULL`, and have a Tết-holiday `due` date, while `replay_outcome` and `backtest.json` evaluate them as `part='test'` using post-Tết trading sessions.
- **Suggested fix:** Pass `Macro`'s regime into `seal()`. Separate live/orchestrator protocols (e.g. `LIVE1`/`LIVE5`/`LIVE10`) from historical backtest protocols (`D1`/`D5`/`D10`), or prevent `backtest.run()` from silently ignoring pre-existing conflicting rows in `replay_forecast`.

---

### QA-14 — `MAJOR` — Dashboard shows `-100,0%` PnL when `r.close` is `null` and crashes `openSymbol` when `prices` is empty
- **File & function:** [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L189) (`drawOverview`), [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L219) (`openSymbol`); [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L55) (`overview`)
- **What is wrong:**
  1. In `server.overview()`, `close` is pulled from `h5.get("ref_price")`. If a symbol has `< 120` sessions, `Model` returns `THIEU_DU_LIEU` with `metrics = {}`, so `r.close` is `null`. In `dashboard.html` line 189:
     ```javascript
     ['Lãi/lỗ (mô phỏng)', r => r.sim ? [spct(r.close / r.sim.buy_price - 1), tone(r.close - r.sim.buy_price)] : '–']
     ```
     In JavaScript, `null / buy_price - 1` coerces `null` to `0`, evaluating to `-1` and displaying **`-100,0%`** in red!
  2. In `openSymbol()` line 219, when `sim` is present and `d.prices` is empty (`last === undefined`), `last[1] / sim.buy_price - 1` throws `TypeError: Cannot read properties of undefined (reading '1')`, aborting rendering of the rest of the Symbol tab.
- **Concrete input that triggers it:**
  - Add a `SIM` position for a newly listed stock with 80 price rows, run `orchestrator.run(con)`, open `/`: Watchlist shows `-100,0%` PnL.
  - Add a `SIM` position for a symbol with 0 price rows, open `/api/symbol` tab for that symbol: `openSymbol` throws `TypeError`.
- **Suggested fix:** Populate `close` in `server.overview()` from `prices` directly (not only `h5.get("ref_price")`), and guard `r.sim && r.close != null` in `drawOverview` and `sim && last` in `openSymbol`.

---

### QA-15 — `MINOR` — Cumulative baseline `brier_base` in `score_group` leaks halted-stock outcomes
- **File & function:** [tools/quant/forecast_eval.py](file:///C:/Users/Hi/Projects/model-ck-gemini/tools/quant/forecast_eval.py#L257-L269), `score_group` (called by [v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L57))
- **What is wrong:** `score_group` builds the causal cumulative base-rate `ref[i]` using `c = prefix[max(0, i - h + 1)]`, assuming every forecast issued on `dates[i - h]` has matured by `dates[i]`. In `v42/backtest.py`, `replay_symbol` defines `due = ds[i + h]` using each symbol's **own** traded sessions. If a symbol is halted for `k` sessions while the market trades, its forecast from `dates[i - h]` matures on `dates[i + k] > dates[i]`, yet `score_group` includes its realized outcome in `ref[i]` at `dates[i]`.
- **Concrete input that triggers it:** Stock A is suspended for 5 sessions after `dates[100]`, so its `T+5` forecast from `dates[100]` has `due = dates[110]`. At `i = 105`, `prefix[101]` already counts Stock A's `dates[110]` outcome in `brier_base` and `log_loss_base`.
- **Suggested fix:** When `r["due"]` is populated, accumulate realized outcomes into `ref[i]` only for rows with `r["due"] <= dates[i]` (falling back to `i - h + 1` only if `due` is missing).

---

### QA-16 — `MINOR` — `validate()` misses same-day post-close `as_of` timestamps and `Validation` trusts self-reported agent flags
- **File & function:** [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L51-L54) (`validate`), [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L293-L305) (`Validation.run`)
- **What is wrong:**
  1. `validate()` checks `elif str(f["as_of"])[:10] > asof:`. A fact with `as_of = "2025-07-31T16:30"` (after 15:00 close on `asof = "2025-07-31"`) or a non-ISO string like `"01/08/2025"` (`"01/08/2025" < "2025-07-31"`) passes validation.
  2. `Validation.run` line 301 checks `(o["metrics"].get("evidence_t") or 0) < MIN_T` using the agent's own self-reported `evidence_t` instead of `ctx.evidence`; line 297 exempts `f["calibrated"] == True` from the `CONF_CAP` check without verifying that a calibrated model is approved; and top-level `o["confidence"]` is not checked against `CONF_CAP`.
- **Concrete input that triggers it:**
  - `ag.validate(ag.out("news", "T00", "2025-07-31", "BOI_CANH", "x", facts=[ag.fact("post-close", "s", "2025-07-31T16:30")]), "2025-07-31")` returns `[]` (valid).
  - A custom agent returning `status="DUOC_DUNG"` with `metrics={"evidence_t": 5.0}` when `ctx.evidence == {}` passes `Validation`.
- **Suggested fix:** Parse `f["as_of"]` as strict ISO date/datetime in `validate()` and reject timestamps `> asof + "T15:00"` (when a time component is present) or dates `> asof`. In `Validation.run`, verify `DUOC_DUNG` against `ctx.evidence` directly and cap `o["confidence"]` as well as `shown_confidence`.

---

### QA-17 — `MINOR` — `Panel.view(day)` leaks uncut `full_index` and shared mutable `labels` into agent `Ctx`
- **File & function:** [v41/store.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/store.py#L76-L95) (`Panel.__init__`, `Panel.view`), [v41/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/agents.py#L53-L61) (`market_state`)
- **What is wrong:** `Panel.view(day)` passes `self.full_index` (the entire uncut VNINDEX series including future dates) and the shared `self.labels` dict to the returned `view`. Calling `market_state(view)` populates `view.labels` for all future dates up to the end of `full_index`. Although `rg.label` is causal so `Macro` itself does not leak future information when reading `view.labels[ds[-1]]`, the view object violates its stated invariant ("mô hình không có đường nào nhìn thấy tương lai"): any agent given `ctx.view` can read future index closes and future regime labels directly.
- **Concrete input that triggers it:** `v = panel.view(DAYS[200]); a41.market_state(v); max(v.full_index[0])` and `max(v.labels)` both equal `DAYS[-1]` (`> DAYS[200]`).
- **Suggested fix:** Slice `full_index` to `<= day` inside `Panel.view(day)` (or precompute causal labels on the parent `Panel` and pass a read-only/sliced copy `{d: v for d, v in self.labels.items() if d <= day}` to `view`).

---

### QA-18 — `MINOR` — RSI methodology, ambiguous `vol_annual` windows, and `Macro` breadth denominator mismatch
- **File & function:** [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L114-L121) (`Quant.run`), [v42/agents.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/agents.py#L160-L165) (`Macro.run`), [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L181)
- **What is wrong:**
  1. `Quant.run` computes `rsi14` as `100 * gain / (gain + loss)` over the last 14 simple price changes (Cutler's SMA-based RSI), rather than standard Wilder's smoothed RSI-14.
  2. `Quant.run` computes `vol_annual` over **20** sessions while `Risk.run` computes `vol_annual` over **60** sessions; both use the same key `"vol_annual"` and label `"Biến động năm"` on the Symbol page, showing two different numbers for the same label with no window indicated.
  3. `Macro.run` filters `ok = [p for p in px if len(p) > 50]` (excluding stocks with `<= 50` sessions—even though `breadth_up_1d` only needs `len >= 2` and `MA50` needs `len >= 50`), while setting `n_symbols = len(px)`. On the dashboard, both tiles display `breadth_up_1d / n_symbols` and `breadth_above_ma50 / n_symbols`, understating breadth whenever newly listed stocks (`<= 50` sessions) are present.
- **Concrete input that triggers it:** Run on a universe of 10 stocks where 3 have 30 sessions (all up today) and 7 have 250 sessions (all up today). `Macro` reports `breadth_up_1d = 7`, `n_symbols = 10` (70% instead of 100%).
- **Suggested fix:** Either implement Wilder's RMA for RSI-14 or label it `rsi14_sma`; rename/label volatility fields as `vol_annual_20d` and `vol_annual_60d`; compute `breadth_up_1d` over `[p for p in px if len(p) >= 2]`, `breadth_above_ma50` over `[p for p in px if len(p) >= 50]`, and expose matching denominators (`n_1d`, `n_ma50`).

---

### QA-19 — `MINOR` — Edge-case bugs across `backtest.py`, `ingest.py`, `orchestrator.py`, and `server.py`
- **File & functions:**
  1. **[v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L50-L53) (`parts`) & [L75-L112](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L75-L112) (`run`, `weekly_strategy`):**
     - `parts()` raises `IndexError` if `len(pre) <= 1` (`round(1 * 4 / 7) == 1` -> `pre[1]`), and `run()` raises `ValueError` on `min(...)` if any partition is empty.
     - Line 75 only checks whether `proto[5]` exists in `replay_outcome`, ignoring `proto[1]` and `proto[10]`.
     - Line 92 commits `replay_outcome` **before** calling `weekly_strategy(con)` and `ex.write_json("backtest.json", ...)`. If `weekly_strategy` raises (e.g. zero-variance returns in `sg.moments` or empty `rows`), the protocol is permanently locked in DB with no `backtest.json` written.
     - `weekly_strategy(con)` ignores `dev["holdout_from"]` (using `ex.split()` on `CAL7` instead) and always simulates hardcoded `v4_baseline` (`ex.run([], ...)`), even when `backtest.py` is run with `--tag` or a custom `dev`.
     - In [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L246), `Object.entries(b.errors.test[h])` throws `TypeError` if any horizon had 0 directional forecasts (omitted by `error_classes`).
  2. **[v42/ingest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/ingest.py#L23-L26) (`when`, `load`, `main`):**
     - Date-only `published_at = "2025-07-31"` ingested at `2025-07-31T18:00` becomes `23:59`, which fails `t > now` and is wrongly rejected as future.
     - `when(r["event_at"], now)` rejects news announcing scheduled future events (e.g. upcoming AGM/dividend dates).
     - `main()` passes `COLS[...][:2] + ["source"]` to `read_csv`, checking only 3 columns instead of all required columns (`metric`, `value`, `published_at`, `title`).
  3. **[v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py#L65-L76) (`run`):**
     - `con.executemany("INSERT INTO agent_outputs ...")` sits outside the per-agent `try/except`, so a buggy agent emitting duplicate `symbol` entries crashes the entire orchestrator with `sqlite3.IntegrityError` instead of being isolated as `LOI`.
  4. **[v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L108-L118) (`Handler.do_GET`):**
     - Query-parameter validation runs before `super().do_GET()`'s `Host` header check, returning HTTP `400` instead of `403` to disallowed `Host` headers on malformed queries.
- **Concrete inputs that trigger them:**
  - `backtest.parts(["2024-03-21", "2024-03-22"], "2024-03-22")` -> `IndexError`.
  - `ingest.when("2026-01-05", core.dt.datetime(2026, 1, 5, 16, 0))` -> `ValueError: thời điểm công bố ở tương lai: 2026-01-05`.
  - `GET /api/history?h=7 HTTP/1.1` with `Host: evil.example` -> returns `400` instead of `403`.
- **Suggested fix:** Guard empty/small partitions and check all `proto.values()` in `backtest.py`; compute `weekly_strategy` before committing `replay_outcome` (or commit atomically at the end); allow same-day date-only `published_at` and future `event_at` in `ingest.py`; move duplicate-symbol check into the per-agent `try/except` in `orchestrator.py`; check `Host` before query validation in `server.py`.

---

## Test Gaps in [tests/test_v42.py](file:///C:/Users/Hi/Projects/model-ck-gemini/tests/test_v42.py)

1. **No assertions on `Risk` metrics (`var5_5d`, `worst_5d`, `mdd_250`, `vol_annual`, `liquidity_bn`, `risk_reward_h5`):** Because `test_v42.py` uses a 420-session panel and never checks `Risk` output values, QA-01 (`var5_5d == 0.0`, `worst_5d == 0.0`) passed all tests unnoticed. Also no tests for `len(c) >= 505`, `len(c) == 502`, or `len(c) < 61`.
2. **No timezone, second-precision, same-day, or `None`/malformed CSV tests for `ingest.py`:** Only naive timestamps strictly before `NOW.date()` are tested—missing UTC/`+00:00`/`-04:00` offsets, `15:00:30` post-close seconds, same-day `YYYY-MM-DD`, and short CSV rows with `None` fields (QA-02, QA-10).
3. **No multi-lot or halted-symbol `Portfolio` tests:** Only a single `SIM` lot on a continuously traded symbol (`T00`) is tested—missing multiple lots of the same symbol (QA-05), halted holdings (QA-06), `< 120`-session `SIM` holdings (QA-14), and empty `SIM` book.
4. **No empty/degraded DB or short-history tests:** Missing tests for empty tables (`prices`/`bars`/`market`), `USDVND` with `1..20` recent rows (QA-09), short `VNINDEX` (`< 21` rows), `< 201` sessions (`Quant`), `< 120` sessions (`Model`), and a symbol missing from the latest date (`skipped`).
5. **No server security, rejected-run UI, or trigger-health tests:** Missing tests for `Host` header rejection (`403`), XSS payload in `news.title` rendered safely, security headers (`CSP`, `X-Content-Type-Options`), `/api/overview` after a `BAC_BO`/`LOI` run (QA-11), `/api/history?h=abc`, `/api/symbol` without `s` or for an unknown symbol, and `/health` when `replay_*` triggers are dropped (QA-12).
6. **`test_no_lookahead` does not isolate external files:** Both `full.db` and `cut.db` read the real `reports/v41/dev.json` and `holdout.json` from disk, masking QA-03.
7. **Untested features:** `orchestrator.seed()`, `backtest.run(..., tag=...)`, `orchestrator.run()` + `backtest.run()` interaction on the same DB (QA-13), `Fundamental` P/E calculation and multi-period same-`published_at` ties (QA-08), and `DELETE`/`replay_sealed_first` trigger checks in V4.2 tests (currently only in `test_v41.py`).

---

## Checked and Correct

- **Server binding & read-only DB:** [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L125) delegates to [v4/app.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v4/app.py#L117) (`Server(("127.0.0.1", port), handler)`, `allow_reuse_address = False`) and opens SQLite with `?mode=ro` ([v4/app.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v4/app.py#L72)).
- **HTML/XSS safety & CSP in dashboard:** [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html) never uses `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `eval`, or dynamic `href`; news titles and all agent text are rendered via `textContent` or `Element.append` text nodes, and [v4/app.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v4/app.py#L22) sets strict `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, and `Cache-Control: no-store`.
- **SQL injection & query parameter validation:** All SQL queries in `v42/` use parameterized `?` bindings; `/api/symbol` validates `s` against `^[A-Z0-9]{1,12}$` via `core._symbol`, and `/api/history` restricts `h` to `(1, 5, 10)`, returning HTTP `400` on invalid values.
- **No false real-time framing on the dashboard:** [v42/server.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/server.py#L45) hardcodes `"realtime": False` with `price_age_days`; [v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L51-L56) and [#L295](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L295) prominently tag historical, simulated, and AI-forecast values and display `"KHÔNG CÓ GIÁ THỜI GIAN THỰC"`.
- **Rejected/failed runs cannot seal forecasts:** In [v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py#L78-L79), `seal()` is only invoked when `failed` is empty and `validation` outputs `status == "DAT"`; exceptions inside `seal()` leave the transaction uncommitted.
- **Immutability triggers in SQLite:** [v41/store.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/store.py#L40-L44) prevents `UPDATE`/`DELETE` on `replay_forecast`, `replay_outcome`, and `memory`, and blocks inserting into `replay_forecast` once any `replay_outcome` exists for `(protocol, asof)`.
- **Core baseline, replay indexing, regime causality, and weekly simulation math:**
  - `core.baseline` ([v4/core.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v4/core.py#L165-L177)) and `backtest.replay_symbol` ([v42/backtest.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/backtest.py#L36-L42)) have no off-by-one errors in `T+1`/`T+5`/`T+10` slicing, `min(lo[i+1:i+h+1])`, or `max(hi[i+1:i+h+1])`.
  - `regime.label` ([tools/quant/regime.py](file:///C:/Users/Hi/Projects/model-ck-gemini/tools/quant/regime.py#L31-L55)) is strictly causal, using `rv[max(0, i-250):i]` (strictly before `i`) and `rets[j-60:j]` (strictly before `j`).
  - `Panel.view(day)` lags `USDVND` by 1 calendar day (`day - 1`) to avoid same-day FX look-ahead ([v41/store.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/store.py#L90-L93)).
  - `v41.experiment.simulate` ([v41/experiment.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v41/experiment.py#L154-L169)) enters at next-session close `c[a]`, deducts round-trip costs (`0.60%`: buy fee + sell fee + tax + 2× slip), and splits tie weights accurately across tied stocks at the cutoff.
  - `dashboard.html` `result(r)` ([v42/dashboard.html](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/dashboard.html#L166-L171)) matches `forecast_eval.direction(r)` exactly, including ties (`p_up == p_down` or `ret == 0`).
  - `run_id` uniqueness ([v42/orchestrator.py](file:///C:/Users/Hi/Projects/model-ck-gemini/v42/orchestrator.py#L57)) uses microsecond timestamp + random UUID suffix so back-to-back runs in the same second cannot collide.
  - `Quant` 20-day volatility (`c[-21:]`/`c[-20:]`, guarded by `len >= 201`) and `Risk` 60-day volatility (`c[-61:]`/`c[-60:]`, guarded by `len >= 61`) compute exact daily returns annualized by `sqrt(252)`.

---

## Not Verified

- **Runtime test execution & live DB inspection:** Per instructions ("Do not modify any file. Only read files and report"), no tests, CLI commands, SQL queries against `data/research.db`, or live browser/HTTP checks against `v42.server` were executed. All findings above are verified directly from static inspection of the source code and existing JSON artifacts (`reports/v41/dev.json`, `reports/v41/holdout.json`, `reports/v42/backtest.json`, `models/registry.json`, `config/calendar.json`).
- **Actual price unit scale inside `data/research.db`:** Confirmed indirectly via `v42/dashboard.html` ("Giá tính bằng nghìn đồng") and `v42/agents.py` (`* 1000`, `/ 1e6`), but raw rows in `data/research.db` were not queried.
