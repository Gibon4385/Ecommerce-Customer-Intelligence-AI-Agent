# Independent review

Activate only on explicit request. Use a fresh reviewer subagent with no inherited conversation history. The analyst uses the ordinary analysis workflow. If a separate reviewer is unavailable, report the review as incomplete.

Run review commands from the project root using `PYTHONPATH=src .venv/bin/python -m analyst_agent.cli review`. Pass JSON safely on stdin. Share checkable methods and evidence; exclude private reasoning and sensitive identifiers.

1. Start once with `review start 'original question'`. Save the ID; resume an interrupted review with `review status ID`. Supply optional user preferences independently: `--analysis-focus` for the requested analysis method and `--focus` for a review concern. Omit blank preferences.
2. For blind assessment, give the reviewer the question, user-specified objectives and preferences, and relevant registered definitions and rules. Instruct it to avoid reading other files, prior answers or query logs. Ask what evidence would support the claim; save its own words via `review criteria ID` with an `evidence_needed` string.
3. After recording criteria, give the same reviewer the original answer, actual plan, SQL, relevant result rows and limitations. Check intent, grain, dates, denominators and inference, including whether the data support causal claims. Record missing evidence. A user focus guides scrutiny; the reviewer may raise other material issues.
4. Proceed directly to a verdict when appropriate. Otherwise submit one consolidated `review challenge ID` with a `findings` array. Each finding needs a specific `claim`, `evidence_gap` and actionable `check`. The analyst may run an approved ask query, narrow the conclusion or identify missing data or a business decision. Save one response via `review revise ID` with `answer` and `evidence`, then send it to the same reviewer.
5. Close with `review verdict ID`. Supply `verdict` and `reason`. Use the exact verdict value **證據充分**, **在列出的條件下成立** or **證據不足**. State the decisive evidence, conditions or gap. A disagreement ends with that verdict.

## Final report

Use exactly these headings in order for chat and test records:

1. **問題** — original question and claim under review.
2. **分析的邏輯跟方法** — original data, metric, method and comparison.
3. **質疑分析的方法跟邏輯** — independent criteria and checks, including how any user focus was addressed.
4. **證據** — verified observations, sources and remaining gaps.
5. **裁定** — reviewer's verdict and rationale, scope and any correction. Record a direct pass accurately.
