# AI Data Analyst for E-commerce

**English** · [繁體中文](README.zh-TW.md)

## Why build this project?

Connecting AI to data sources through MCP lets it start running queries. In e-commerce, raw data can have inconsistent columns, query tools can expose only a subset of operations, and records can be difficult to match across systems. Even when a query runs successfully, the AI can still use the wrong fields or produce incorrect numbers.

This project extends **Ecommerce Customer Intelligence Predictive Growth Suite**. The upstream project uses dbt to prepare analytics tables (the Gold Layer) covering customer segments, product health, and marketing recommendations. The AI analyst works with CSV snapshots exported from those tables and uses the columns, metrics, and business goals defined in YAML to choose how to query the data. When an unclear definition could change the answer, it asks for clarification and keeps a query log the team can use to verify the result. [Upstream data engineering project](https://github.com/Gibon4385/Ecommerce-Customer-Intelligence-Predictive-Growth-Suite) · [Analysis data](data/3_marts/)

Marketing teams can ask “How many customers are in each segment?” Operations teams can ask “Which customers should we prioritize for win-back next week?” Product teams can ask “Which products get the most complaints about the same issue?” When it's time to share the findings, teams can ask the analyst to create interactive charts for use in presentations.

## How does the AI understand the company's data and goals?

**Define what each number means.** dbt organizes the data into tables. To choose the right fields, the AI also needs to know what each row represents, which event a date refers to, and how each metric is calculated. The project reads the upstream dbt definitions, checks them against the CSV columns, and resolves metric formulas into executable SQL. For example, a signup date tells you when someone became a customer. To know when that customer joined the potential customer segment, you need a record of segment changes. [Data dictionary](metadata/dbt/schema.yml)

**Define the decision the team needs to make.** Prioritizing a win-back campaign to retain the most customers can produce a different ranking from prioritizing it to preserve the most expected profit. The team records approved business goals, metric definitions, relevant tables, and decision rules in configuration files. When a new decision comes up and the question and existing definitions leave the measure of success unclear, the analyst should ask before choosing a method. [Business goals and metric definitions](metadata/business_context/)

## Try a conversation

Once the environment is set up, open a terminal in the project root and launch the connected AI CLI.

```bash
codex
```

**You ask, “Has our pool of potential customers grown or shrunk recently?”** The analyst recognizes that a trend requires comparing segment sizes at different points in time. The current snapshot contains each customer's current segment and signup date. The analyst explains that historical segment membership is missing and asks, “Would you like to see when the customers currently in this segment signed up?”

**You reply, “Yes, please break it down by signup month.”** The analyst selects customers currently classified as *General Potential Customer*, groups them by signup year and month, and runs a validated, read-only query in local DuckDB. It checks that the monthly counts add up to **3,922 customers**. Of those, 2,083 signed up in 2024, 1,836 in 2025, and 3 in 2026. Each query records the plan, SQL, and result summary, so the team can trace where the numbers came from.

**You ask, “Can you make that a bar chart?”** The analyst uses the query results to plot signup month on the horizontal axis and customer count on the vertical axis. It returns the path to an interactive HTML report where you can inspect monthly values and open the detail table. Routine answers appear in the conversation. HTML reports are generated when you explicitly request a chart or report.
