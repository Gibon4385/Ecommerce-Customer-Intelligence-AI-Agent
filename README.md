# AI Data Analyst for E-commerce

**English** · [繁體中文](README.zh-TW.md)

## From a business question to a decision

I designed a workflow in Orca where one **AI Team Leader** breaks a question into smaller checks, weighs customer retention alongside revenue, and recommends a next step. I documented the available tables, fields, join keys, KPI definitions, and business rules in YAML so the agent can look up what each question requires.

**Which customers should we target for a repeat purchase campaign?** The same field, `period_3`, means month-three retention in one table and average revenue per customer in another. The agent uses DuckDB to query synthetic CSVs, matches the tables by first-purchase month (`cohort_month`), and checks for missing or duplicate months, a full three months of observation, and the customer count behind each rate.

If a group has lower retention but higher revenue per customer than its peers, the agent can recommend a small campaign test, citing both metrics and group sizes. The comparison alone cannot predict campaign lift. The agent can produce an interactive HTML report on request. The [Orca workflow](AGENTS.md) calls for creating an Item with `orca bot item add` only on explicit instruction. That step has not been tested end to end.

## Why build this project?

Connecting AI to data sources through MCP lets it start running queries. In e-commerce, raw data can have inconsistent columns, query tools can expose only a subset of operations, and records can be difficult to match across systems. Even when a query runs successfully, the AI can still use the wrong fields or produce incorrect numbers.

This project extends **Ecommerce Customer Intelligence Predictive Growth Suite**. The upstream project uses dbt to prepare analytics tables (the Gold Layer) covering customer segments, product health, and marketing recommendations. The AI analyst works with CSV snapshots exported from those tables and uses the columns, metrics, and business goals defined in YAML to choose how to query the data. When an unclear definition could change the answer, it asks for clarification and keeps a query log the team can use to verify the result. [Upstream data engineering project](https://github.com/Gibon4385/Ecommerce-Customer-Intelligence-Predictive-Growth-Suite) · [Analysis data](data/3_marts/)

Marketing teams can ask “How many customers are in each segment?” Operations teams can ask “Which customers should we prioritize for win-back next week?” Product teams can ask “Which products get the most complaints about the same issue?” When it's time to share the findings, teams can ask the analyst to create interactive charts for use in presentations.

## How does the AI understand the company's data and goals?

**Define what each number means.** dbt organizes the data into tables. To choose the right fields, the AI also needs to know what each row represents, which event a date refers to, and how each metric is calculated. The project reads the upstream dbt definitions, checks them against the CSV columns, and resolves metric formulas into executable SQL. For example, a signup date tells you when someone registered. To know when that customer joined the potential customer segment, you need a record of segment changes. [Data dictionary](metadata/dbt/schema.yml)

**Define the decision the team needs to make.** Prioritizing a win-back campaign to retain the most customers can produce a different ranking from prioritizing it to preserve the most expected profit. The team records approved business goals, metric definitions, relevant tables, and decision rules in configuration files. When a new decision comes up and the question and existing definitions leave the measure of success unclear, the analyst should ask before choosing a method. [Business goals and metric definitions](metadata/business_context/)

The project guide covers the analysis workflow, report format, and CLI inputs. [English guide](AGENTS.md) · [Traditional Chinese guide](docs/agent/guide.zh-TW.md)

## Suggest an analysis method

You can add a preference to your question, such as “Group customers by first-purchase month and compare month-three retention across cohorts.” If you leave the method open, the analyst chooses one. Your preference applies to the current question. If you also request a review, you can give the reviewer a separate focus, such as “Check whether the retention denominator is defined consistently across cohorts.” [Analysis focus guide](docs/agent/analysis-focus.md)

## Ask another agent to review the analysis

In an agent session that supports independent subagents, say “Please independently review the previous conclusion.” To suggest a specific check, add “Check whether signup month tells us enough to infer segment growth.” The corresponding CLI option is `review start 'original question' --focus 'what to check'`.

The reviewer first records the evidence the question requires, then examines the analyst’s answer and query results. It can issue a verdict immediately or raise one round of objections. The analyst can respond once before the reviewer gives its final verdict, explains the reasoning, and identifies any data limitations. Independent review requires a session that supports a separate subagent and uses additional model quota. [Independent review guide](docs/agent/independent-review.md)

## Try a conversation

Once the local environment is set up, open a terminal in the project root and start your agent, for example `codex` for Codex or `claude` for Claude Code. Ask it to read `AGENTS.md` if its session does not already load the file. The agent needs access to the repository and permission to run the local CLI. It reads `agent-context` for registered definitions and submits decisions through `ask --agent-stdin`. [Project instructions](AGENTS.md)

**You ask, “Has our pool of potential customers grown or shrunk recently?”** The analyst recognizes that a trend requires comparing segment sizes at different points in time. The current snapshot contains each customer's current segment and signup date. The analyst explains that historical segment membership is missing and asks, “Would you like to see when the customers currently in this segment signed up?”

**You reply, “Yes, please break it down by signup month.”** The analyst selects customers currently classified as *General Potential Customer*, groups them by signup year and month, and runs a validated, read-only query in local DuckDB. It checks that the monthly counts add up to **3,922 customers**. Of those, 2,083 signed up in 2024, 1,836 in 2025, and 3 in 2026. Each query records the plan, SQL, and result summary, so the team can trace where the numbers came from.

**You ask, “Can you make that a bar chart?”** The analyst uses the query results to plot signup month on the horizontal axis and customer count on the vertical axis. It returns the path to an interactive HTML report where you can inspect monthly values and open the detail table. Routine answers appear in the conversation. HTML reports are generated when you explicitly request a chart or report.
