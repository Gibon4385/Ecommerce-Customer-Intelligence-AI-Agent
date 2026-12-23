# Business analysis

Use one Orca agent for routine analysis. Answer ordinary conversation without accessing data. For analysis, consult only relevant sections of metadata/dbt/schema.yml and metadata/business_context/*.yaml. Filter context locally before bringing it into chat. Never paste entire CSVs or large outputs into chat. This workflow requires access to the repository and permission to run the local CLI. From the repository root, run `PYTHONPATH=src .venv/bin/python -m analyst_agent.cli agent-context` for registered models, verified metrics and business rules. Route numerical queries through the CLI. Raw CSVs, archives, unregistered fields and sensitive identifiers are outside the analysis interface.

Plan groupings and comparisons when the metric and scope are clear. If the decision depends on an unspecified objective, risk definition, ranking, weight or date anchor that the registered context cannot resolve, ask one specific question. A clarification applies to this analysis; permanent rules require separate sign-off.

Use `PYTHONPATH=src .venv/bin/python -m analyst_agent.cli ask 'full question' --agent-stdin --chat-preview`. Pass JSON via safe stdin or a quoted heredoc. Match `question` to the CLI argument.

- For `action=query`, supply the plan in `description`, registered `models` and read-only `sql` using verified formulas. Answer from the returned columns and rows.
- For `clarify` or `unavailable`, put the question or limitation and alternatives in `description`; omit SQL. Wait for the user's answer when clarification is needed.
- Request `--output path.html` only for a requested HTML report. After SQL validation fails, inspect the reason and retry at most once.

Use these headings in order for completed ordinary reports in chat and test records: **問題**, **分析結果**, **結論**. State the confirmed scope, observed results or data limits, and the conclusion the evidence supports.

Prefer DuckDB aggregates or a few explicitly limited detail rows. The preview returns at most 20 rows and 16 KiB. If truncated, narrow or aggregate again. Never infer totals from preview length. Check coverage, missing values, grain, duplicates and denominators as relevant. Cite the figures and comparison behind each insight and recommendation. Disclose limitations and withhold unsupported conclusions.

Only run `orca bot item add` when the user explicitly requests Item creation. Include the agreed action and supporting evidence.

Read additional instructions only when the request calls for them:

- User suggests an analysis method: [Analysis focus](docs/agent/analysis-focus.md).
- User explicitly requests a challenge or independent review: [Independent review](docs/agent/independent-review.md).
