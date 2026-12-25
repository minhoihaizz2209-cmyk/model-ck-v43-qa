# QA task for Gemini (independent reviewer)

You are the QA engineer for this repository. Claude Code wrote the `v42/` package. Review it independently. **Do not modify any file.** Only read files and report.

## Scope (read these)
- `v42/agents.py`, `v42/orchestrator.py`, `v42/backtest.py`, `v42/ingest.py`, `v42/server.py`, `v42/db.py`, `v42/dashboard.html`
- Supporting code they call: `v4/core.py` (`baseline`, `add_sessions`, `import_positions`), `v41/store.py` (`Panel.view`, triggers), `v41/experiment.py` (`simulate`, `context`), `tools/quant/forecast_eval.py` (`score_group`, `classify_misses`)
- Tests: `tests/test_v42.py`

## What to look for
1. **Look-ahead leakage**: any path where a forecast or agent output dated D can depend on data after D (prices, news, fundamentals, regime labels, calibration, partition boundaries).
2. **Financial calculation errors**: returns, volatility annualisation, drawdown, RSI, VaR, P/E units, costs and slippage, win rate, partition logic, off-by-one errors in horizons (T+1, T+5, T+10).
3. **Logic bugs and edge cases**: empty tables, a symbol with a trading halt or fewer sessions than required, duplicated runs, division by zero, a symbol missing from the latest date, ties, NaN/inf.
4. **Integrity**: can a sealed forecast be changed or re-scored? Can a rejected run still seal forecasts? Can the dashboard present simulated or historical data as real-time?
5. **Security of the local server**: input validation on query parameters, HTML injection through news titles, binding address.
6. **Test gaps**: important behaviour that `tests/test_v42.py` does not cover.

## Report format (plain Markdown, in English or Vietnamese)
For each finding: `ID`, severity (`BLOCKER` / `MAJOR` / `MINOR`), file and function, what is wrong, a concrete input that triggers it, and a suggested fix. Then a short list of things you checked and found correct. If you could not verify something, say so. Do not invent findings: if a suspected problem turns out to be handled, list it under "checked and correct".
