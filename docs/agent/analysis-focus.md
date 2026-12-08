# Optional analysis focus

Use the user's suggested method when planning the current analysis. For example, a request to compare month-three retention by first-purchase cohort specifies both a grouping and a period.

When supplied, preserve the suggestion in the ask decision's `analysis_focus`. Record the method actually used in `description` and implement it in the query. Explain any incompatibility with the available grain or verified metric. Use `clarify` if the user must choose an alternative. With an empty preference, plan the analysis normally.

In an ordinary report, briefly describe the applied method in **分析結果**. For a requested independent review, preserve the user's suggestion with `review start --analysis-focus` and explain the method actually used or its limitations in **分析的邏輯跟方法**. The optional review focus is separate.
