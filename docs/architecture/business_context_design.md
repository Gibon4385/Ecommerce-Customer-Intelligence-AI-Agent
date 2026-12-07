# Phase 3: Business Context Design (`business_context_design.md`)

本文件設計 **Business Context Layer**（商業脈絡層）的四類 YAML 結構規範、驗證機制，以及其與技術 Metadata（`metadata/dbt/schema.yml`）的協作邊界。

---

## 1. Separation of Technical Metadata vs. Business Context

為了讓 `Agent Core` 保持 100% 領域無關（Domain-Agnostic），且避免重複維護已存在於 dbt 的欄位資訊，知識層嚴格劃分為兩個互補來源：

| 維度 | Technical Metadata (`metadata/dbt/schema.yml`) | Business Context (`metadata/business_context/*.yaml`) |
| :--- | :--- | :--- |
| **核心定位** | **「資料長什麼樣子（What Exists）」** | **「業務如何定義與解讀資料（Why & How to Analyze）」** |
| **權威來源** | 上游資料工程 / dbt 專案匯出（唯讀，不覆寫） | 商業分析師 / 領域專家共同維護 |
| **涵蓋內容** | 資料表名、實體欄位名、型別、基礎欄位描述、主鍵測試、`config.meta` 中的基礎 `dimension` 與原子 `metrics` | 商業目標優先級、跨表或需釐清口徑之標準 KPI 定義、資料品質/時間基準/存取限制等商業規則、常見分析場景 SOP |
| **耦合原則** | **禁止在 Business Context 重複抄寫所有欄位的型別與基礎描述** | 透過 `model_ref`、`column_ref`、`dbt_metric_ref` **指向** dbt YAML 中的既有識別碼，並於啟動時自動交叉驗證 |

### 規劃目錄結構

```text
metadata/
├── dbt/
│   └── schema.yml                    # 現有上游技術 Metadata（唯讀）
│
└── business_context/                 # 商業脈絡層（獨立維護）
    ├── business_goals.yaml           # 商業目標、優先級、關聯 KPI 與推薦模型
    ├── kpi_definitions.yaml          # 標準業務指標定義、計算口徑、加權方式與注意事項
    ├── business_rules.yaml           # 業務假設、資料限制、缺值正規化與安全約束
    └── analysis_guidelines.yaml      # 常見分析情境、推薦分析步驟與視覺化建議
```

> **重要聲明（Initialization Constraint）**：在本次架構初始化階段，我們**不會**憑空捏造未經業務確認的電商規則並寫入上述 YAML 檔案。以下第 3 節提供的 YAML 範例中，每一筆條目皆明確標註為 **`[VERIFIED DATA FACT]`（已由 Phase 1 實測驗證之技術/資料事實）** 或 **`[ILLUSTRATIVE EXAMPLE - REQUIRES BUSINESS SIGN-OFF]`（僅供展示 Schema 結構之假設性範例，待業務確認後始得正式啟用）**。

---

## 2. Schema Specifications

所有四個 YAML 檔案頂層皆包含 `schema_version: "1.0"` 與 `domain: "<domain_name>"`（例如 `"ecommerce"`），方便未來切換至其他領域（如 SaaS 訂閱、金融風控、零售門市）時直接替換整組目錄。

### 2.1 `business_goals.yaml` Schema

定義組織關注的核心商業目標，讓 `IntentAnalyzer` 與 `BusinessContextRetriever` 能將使用者的模糊商業問題對齊到具體的 KPI 與 Gold Models。

| 欄位名稱 | 型別 | 必填 | 說明 |
| :--- | :--- | :-: | :--- |
| `schema_version` | `string` | 是 | 固定為 `"1.0"` |
| `domain` | `string` | 是 | 領域識別名稱（不影響 Agent Core 邏輯） |
| `goals` | `list[Goal]` | 是 | 商業目標清單 |
| `goals[].id` | `string` | 是 | 唯一識別碼（如 `goal_customer_retention`） |
| `goals[].name` | `string` | 是 | 商業目標名稱 |
| `goals[].description` | `string` | 是 | 目標商業背景描述 |
| `goals[].priority` | `enum` | 是 | `"critical"` \| `"high"` \| `"medium"` \| `"low"` |
| `goals[].intent_keywords` | `list[string]` | 否 | 觸發此目標的中英文關鍵詞或同義詞（輔助檢索） |
| `goals[].related_kpis` | `list[string]` | 是 | 關聯的 KPI IDs（須對應 `kpi_definitions.yaml` 中的 `id`） |
| `goals[].relevant_models` | `list[string]` | 是 | 關聯的 dbt Model 名稱（啟動時與 `MetadataRegistry` 驗證） |
| `goals[].expected_outcomes` | `list[string]` | 是 | 分析應協助達成的預期商業決策或產出方向 |

### 2.2 `kpi_definitions.yaml` Schema

定義具備明確業務共識的關鍵績效指標。若 dbt `schema.yml` 已有完全符合的 `metric`，可直接透過 `dbt_metric_ref` 引用並補充業務解讀與限制；若涉及加權邏輯或特定篩選條件，則明確定義 `formula_sql_hint` 與 `aggregation_method`。

| 欄位名稱 | 型別 | 必填 | 說明 |
| :--- | :--- | :-: | :--- |
| `schema_version` | `string` | 是 | 固定為 `"1.0"` |
| `kpis` | `list[KPI]` | 是 | KPI 定義清單 |
| `kpis[].id` | `string` | 是 | 唯一識別碼（如 `kpi_cohort_m1_retention`） |
| `kpis[].name` | `string` | 是 | 標準業務名稱 |
| `kpis[].aliases` | `list[string]` | 否 | 常見中英文別名（如 `["次月留存率", "M1 Retention"]`） |
| `kpis[].status` | `enum` | 是 | `"verified"` \| `"draft_pending_clarification"`（未確認前可標記為 draft） |
| `kpis[].business_definition` | `string` | 是 | 白話業務定義 |
| `kpis[].primary_model` | `string` | 是 | 主要來源 dbt Model 名稱 |
| `kpis[].dbt_metric_ref` | `string \| null` | 否 | 若直接對應 `schema.yml` 中的 `config.meta.metrics.<name>`，填寫該名稱 |
| `kpis[].referenced_columns` | `list[string]` | 是 | 計算涉及之欄位清單（格式 `model.column` 或 `column`） |
| `kpis[].calculation_logic` | `string` | 是 | 計算公式或口徑說明（例如分子、分母、排除條件） |
| `kpis[].aggregation_method` | `enum` | 是 | `"sum"` \| `"count_distinct"` \| `"simple_avg"` \| `"weighted_avg"` \| `"ratio"` |
| `kpis[].unit_and_format` | `object` | 是 | 包含 `unit`（如 `"ratio_0_to_1"`, `"currency"`, `"count"`）與 `display_format`（如 `"percent_1dp"`） |
| `kpis[].caveats` | `list[string]` | 是 | 解讀此指標時的注意事項、極端值或樣本限制 |

### 2.3 `business_rules.yaml` Schema

定義 SQL 生成、資料驗證與結果解讀時**必須遵守**的業務假設、特殊值處理規則、時間基準與欄位安全約束。

| 欄位名稱 | 型別 | 必填 | 說明 |
| :--- | :--- | :-: | :--- |
| `schema_version` | `string` | 是 | 固定為 `"1.0"` |
| `rules` | `list[Rule]` | 是 | 商業規則清單 |
| `rules[].id` | `string` | 是 | 唯一識別碼（如 `rule_pain_points_na_string`） |
| `rules[].title` | `string` | 是 | 規則簡短標題 |
| `rules[].category` | `enum` | 是 | `"data_hygiene"` \| `"metric_disambiguation"` \| `"temporal_anchor"` \| `"access_governance"` \| `"scope_boundary"` |
| `rules[].enforcement_stage` | `list[enum]` | 是 | 適用階段：`["planning", "sql_generation", "sql_validation", "interpretation"]` |
| `rules[].severity` | `enum` | 是 | `"mandatory"`（強制遵守） \| `"advisory"`（解讀時提醒） |
| `rules[].applies_to_models` | `list[string]` | 是 | 適用的 dbt Model 名稱（`["*"]` 代表全域適用） |
| `rules[].applies_to_columns` | `list[string]` | 否 | 適用的特定欄位 |
| `rules[].constraint_description` | `string` | 是 | 規則具體說明 |
| `rules[].sql_or_logic_guidance` | `string \| null` | 否 | 給 `SQLGenerator` 或 `SQLValidator` 的明確條件指引 |

### 2.4 `analysis_guidelines.yaml` Schema

針對常見的多維度商業提問場景，提供推薦的分析拆解路徑、模型組合方式與預設視覺化呈現建議，協助 `AnalysisPlanner` 產出高品質分析計畫。

| 欄位名稱 | 型別 | 必填 | 說明 |
| :--- | :--- | :-: | :--- |
| `schema_version` | `string` | 是 | 固定為 `"1.0"` |
| `guidelines` | `list[Guideline]` | 是 | 分析指引清單 |
| `guidelines[].id` | `string` | 是 | 唯一識別碼（如 `guide_dormant_reactivation`） |
| `guidelines[].scenario_name` | `string` | 是 | 分析場景名稱 |
| `guidelines[].trigger_intents` | `list[string]` | 是 | 觸發此指引的問題特徵或主題 |
| `guidelines[].recommended_models` | `list[string]` | 是 | 建議查詢或串聯的 dbt Models |
| `guidelines[].join_keys` | `list[string]` | 否 | 若需跨表關聯，明確指定允許的關聯鍵（補足 dbt YAML 缺乏 FK 定義之處） |
| `guidelines[].analytical_steps` | `list[string]` | 是 | 建議的分析步驟順序 |
| `guidelines[].pitfalls_to_avoid` | `list[string]` | 是 | 該場景下應避免的常見誤判 |
| `guidelines[].visualization_hint` | `object` | 否 | 推薦的 `chart_type`、`x_field`、`y_fields` 或拆圖原則 |

---

## 3. Example YAML Structures (Verified Facts vs. Illustrative Examples)

以下提供四個檔案的結構範例。請特別留意註解與 `status` 欄位中對 **已驗證資料事實** 與 **待確認假設範例** 的嚴格區分：

### 3.1 Example: `business_goals.yaml`

```yaml
schema_version: "1.0"
domain: "ecommerce"

goals:
  # [ILLUSTRATIVE EXAMPLE - REQUIRES BUSINESS SIGN-OFF]
  # 模型關聯均對應真實存在的 schema.yml Models，但目標優先級與預期產出屬架構範例
  - id: "goal_high_value_retention"
    name: "高價值與沉睡客戶留存喚醒 (High-Value Customer Retention & Reactivation)"
    description: "降低高預測價值客戶的流失風險，並針對休眠高價值客群規劃精準品類與商品喚醒策略。"
    priority: "high"
    intent_keywords:
      - "churn"
      - "retention"
      - "dormant"
      - "流失"
      - "留存"
      - "沉睡"
      - "喚醒"
    related_kpis:
      - "kpi_cohort_retention_rate"
      - "kpi_behavioral_churn_risk_count"
      - "kpi_sentiment_risk_rate"
    relevant_models:
      - "mart_c360_table"
      - "mart_churn_risk_list"
      - "mart_cohort_retention"
      - "mart_edm_suggestions"
      - "mart_sleepy_product_health"
    expected_outcomes:
      - "量化各 RFM 客群規模與風險分佈"
      - "識別適合用於休眠客 EDM 推薦的熱門品類與健康商品（排除需產品團隊檢討之高負評商品）"

  # [ILLUSTRATIVE EXAMPLE - REQUIRES BUSINESS SIGN-OFF]
  - id: "goal_product_and_brand_health"
    name: "商品品質與品牌口碑健康度監控 (Product & Brand Health Monitoring)"
    description: "追蹤各商品品類與個別商品的評分表現、風險評論佔比及顧客核心痛點。"
    priority: "medium"
    intent_keywords:
      - "brand health"
      - "product rating"
      - "pain points"
      - "負評"
      - "痛點"
      - "商品健康"
    related_kpis:
      - "kpi_category_risk_review_ratio_60d"
    relevant_models:
      - "mart_brand_health_monitor"
      - "mart_product_health_report"
      - "mart_sleepy_product_health"
    expected_outcomes:
      - "找出風險評論數最高或評分偏低的商品與品類"
      - "彙整真實顧客評論痛點供產品與客服團隊改善"
```

### 3.2 Example: `kpi_definitions.yaml`

```yaml
schema_version: "1.0"

kpis:
  # [VERIFIED DATA FACT] 直接對應 schema.yml 已定義之複合指標與實測欄位結構
  - id: "kpi_sentiment_risk_rate"
    name: "評論負向情緒風險客戶比率 (Customer Sentiment Risk Rate)"
    aliases: ["情緒風險率", "負評風險客戶佔比", "Sentiment Risk Rate"]
    status: "verified"
    business_definition: "全體客戶中，評論情緒被標記為風險（risk_flag = 1）的客戶人數佔總客戶數之比例。"
    primary_model: "mart_c360_table"
    dbt_metric_ref: "sentiment_risk_rate"
    referenced_columns:
      - "mart_c360_table.user_id"
      - "mart_c360_table.risk_flag"
    calculation_logic: "COUNT(DISTINCT CASE WHEN risk_flag = 1 THEN user_id END) * 1.0 / NULLIF(COUNT(DISTINCT user_id), 0)"
    aggregation_method: "ratio"
    unit_and_format:
      unit: "ratio_0_to_1"
      display_format: "percent_2dp"
    caveats:
      - "實測顯示 risk_flag = 1 對應負向評論情緒（compound_score < 0），不等同於 mart_churn_risk_list 的高價值行為流失名單。"

  # [VERIFIED DATA FACT + ILLUSTRATIVE AGGREGATION CHOICE]
  # period_0..12 儲存 0.0~1.0 比例為已驗證事實；跨月預設採 cohort_size 加權平均則為待業務確認範例
  - id: "kpi_cohort_retention_rate"
    name: "首購月份 Cohort 留存率 (Monthly Cohort Retention Rate)"
    aliases: ["Cohort 留存率", "月留存率", "Retention Rate"]
    status: "draft_pending_clarification"
    business_definition: "同一首購月份（cohort_month）的客戶群，在第 N 個月（period_1 至 period_12）持續回購之比例。"
    primary_model: "mart_cohort_retention"
    dbt_metric_ref: null
    referenced_columns:
      - "mart_cohort_retention.cohort_month"
      - "mart_cohort_retention.cohort_size"
      - "mart_cohort_retention.period_1"
    calculation_logic: "單一 Cohort 直接讀取 period_N；[待業務確認範例] 跨多個 Cohort 彙總時建議以 SUM(period_N * cohort_size) / SUM(CASE WHEN period_N IS NOT NULL THEN cohort_size END) 加權計算。"
    aggregation_method: "weighted_avg"
    unit_and_format:
      unit: "ratio_0_to_1"
      display_format: "percent_1dp"
    caveats:
      - "原始欄位值域為 0.0 至 1.0（例如 0.0286 代表 2.86%，切勿誤讀為 0.0286%）。"
      - "較近期之 cohort_month 在較遠期數（period_1 ~ period_12）為正常右截斷 NULL。"

  # [ILLUSTRATIVE EXAMPLE - REQUIRES BUSINESS SIGN-OFF]
  # 用於示範如何消弭 Phase 1 發現的 churn risk 口徑歧義（待業務確認標準口徑）
  - id: "kpi_behavioral_churn_risk_count"
    name: "高價值行為流失風險客戶數 (High-Value Behavioral Churn Risk Customers)"
    aliases: ["高價值流失風險人數", "流失預警名單數"]
    status: "draft_pending_clarification"
    business_definition: "[待確認範例] 具備高未來 90 天預測利潤、但近期未回購而被列入優先流失預警名單之客戶數。"
    primary_model: "mart_churn_risk_list"
    dbt_metric_ref: "total_churn_risk_users"
    referenced_columns:
      - "mart_churn_risk_list.user_id"
    calculation_logic: "COUNT(DISTINCT user_id) FROM mart_churn_risk_list（注意：不可額外加上 WHERE risk_flag = 1 過濾，因名單內 36 人中有 33 人之評論 risk_flag 為 0）。"
    aggregation_method: "count_distinct"
    unit_and_format:
      unit: "count"
      display_format: "integer"
    caveats:
      - "此指標是否作為公司唯一標準『流失風險人數』定義，需待業務團隊簽核確認。"
```

### 3.3 Example: `business_rules.yaml`

```yaml
schema_version: "1.0"

rules:
  # [VERIFIED DATA FACT] Phase 1 實測確認：top_pain_points 含大量字面字串 'N/A'
  - id: "rule_pain_points_na_literal"
    title: "商品痛點欄位 'N/A' 字面字串正規化"
    category: "data_hygiene"
    enforcement_stage: ["sql_generation", "interpretation"]
    severity: "mandatory"
    applies_to_models:
      - "mart_product_health_report"
      - "mart_sleepy_product_health"
    applies_to_columns:
      - "top_pain_points"
    constraint_description: "top_pain_points 無痛點時在 CSV 中儲存為字串 'N/A'（分別佔 933 筆與 838 筆），並非 SQL NULL。"
    sql_or_logic_guidance: "進行痛點排行、計數或篩選有痛點商品時，必須加上 WHERE top_pain_points IS NOT NULL AND TRIM(top_pain_points) <> '' AND UPPER(TRIM(top_pain_points)) <> 'N/A'。"

  # [VERIFIED DATA FACT] Phase 1 實測確認：hashed_email 為受保護雜湊識別碼，且分析欄位已完整存在於 mart_lookalike_seed
  - id: "rule_restrict_hashed_email_exposure"
    title: "禁止於分析查詢輸出受保護雜湊信箱識別碼"
    category: "access_governance"
    enforcement_stage: ["planning", "sql_validation"]
    severity: "mandatory"
    applies_to_models:
      - "mart_lookalike_hashed_email"
    applies_to_columns:
      - "hashed_email"
    constraint_description: "hashed_email 為供外部廣告平台匯入用的 SHA-256 假名化識別碼，不應在一般對話分析或 HTML 報表中裸露；所有 Lookalike 客群特徵分析均應優先使用 mart_lookalike_seed。"
    sql_or_logic_guidance: "SQLValidator 預設阻斷對 hashed_email 欄位的 SELECT 投影。"

  # [VERIFIED DATA FACT] Phase 1 實測確認：現有 15 張 Gold CSV 無逐筆訂單或每日營收表
  - id: "rule_no_daily_transaction_grain"
    title: "資料集粒度邊界：無每日訂單或交易明細時間序列"
    category: "scope_boundary"
    enforcement_stage: ["planning", "interpretation"]
    severity: "mandatory"
    applies_to_models: ["*"]
    applies_to_columns: []
    constraint_description: "現有 Gold Layer 為客戶彙總快照、商品快照與首購月份 Cohort 矩陣，不含每日營收（Daily Revenue）或逐筆訂單明細。"
    sql_or_logic_guidance: "不可將 mart_c360_table.signup_date（註冊日）搭配 monetary（歷史累積總消費）誤當作『每日/每月訂單營收趨勢』；應清楚說明限制並引導參考 mart_cohort_revenue 或客戶總消費分佈。"

  # [VERIFIED DATA FACT] Phase 1 實測確認：近期評論視窗極度稀疏
  - id: "rule_sparse_recent_ratings_caveat"
    title: "近期評分與 7 日情緒視窗之稀疏樣本提醒"
    category: "data_hygiene"
    enforcement_stage: ["planning", "interpretation"]
    severity: "advisory"
    applies_to_models:
      - "mart_product_health_report"
      - "mart_sleepy_product_health"
      - "mart_brand_health_monitor"
    applies_to_columns:
      - "rating_30d"
      - "rating_45d"
      - "rating_60d"
      - "avg_sentiment_score_7d"
      - "risk_review_ratio_7d"
    constraint_description: "mart_brand_health_monitor 的 7 日視窗僅 1 個品類有評論（9 品類為 NULL）；商品健康表的 30/45/60 日評分超過 98% 為 NULL。"
    sql_or_logic_guidance: "跨品類品牌健康度預設優先採用 60d 欄位；若查詢 7d/30d 欄位，必須同時回傳非空樣本數（COUNT(col) 或 review_count）並在解讀中提示小樣本限制。"

  # [ILLUSTRATIVE EXAMPLE - REQUIRES BUSINESS SIGN-OFF]
  - id: "rule_snapshot_reference_date"
    title: "[待確認範例] 靜態快照基準日規範"
    category: "temporal_anchor"
    enforcement_stage: ["planning", "sql_generation"]
    severity: "advisory"
    applies_to_models:
      - "mart_c360_table"
      - "mart_cohort_retention"
      - "mart_cohort_revenue"
    applies_to_columns:
      - "signup_date"
      - "cohort_month"
    constraint_description: "[待業務確認] 資料集為靜態快照（最新 cohort_month 為 2026-07-01，最新 signup_date 為 2026-06-16），不應使用執行當下的系統 CURRENT_DATE 過濾近期月份。"
    sql_or_logic_guidance: "使用子查詢 (SELECT MAX(cohort_month) FROM mart_cohort_retention) 作為相對時間錨點。"
```

### 3.4 Example: `analysis_guidelines.yaml`

```yaml
schema_version: "1.0"

guidelines:
  # [ILLUSTRATIVE EXAMPLE GROUNDED IN VERIFIED SCHEMA]
  - id: "guide_dormant_customer_reactivation"
    scenario_name: "沉睡高價值客戶喚醒與商品推薦分析"
    trigger_intents:
      - "如何喚醒沉睡客戶"
      - "休眠高價值客戶適合推薦什麼品類或商品"
      - "dormant customer EDM campaign"
    recommended_models:
      - "mart_c360_table"
      - "mart_edm_suggestions"
      - "mart_sleepy_product_health"
    join_keys:
      - "mart_edm_suggestions.category = mart_sleepy_product_health.category"
    analytical_steps:
      - "步驟 1：從 mart_c360_table 統計 'Dormant High-Value Customer' 客群人數、平均歷史消費 (monetary) 與平均 90 天預測利潤。"
      - "步驟 2：查詢 mart_edm_suggestions 取得休眠高價值客群歷史購買量最高的 Top 品類。"
      - "步驟 3：關聯或查詢 mart_sleepy_product_health，僅篩選 action_required 為可再曝光/推薦（排除 'Product Team Review' 或高風險評論商品）的健康商品作為具體推薦標的。"
    pitfalls_to_avoid:
      - "切勿將 mart_sleepy_product_health 中 action_required = 'Product Team Review' 的問題商品直接列入行銷推薦名單。"
      - "彙整沉睡商品痛點時記得排除 top_pain_points = 'N/A'。"
    visualization_hint:
      chart_type: "bar"
      x_field: "category"
      y_fields: ["total_quantity"]
      orientation: "h"

  # [ILLUSTRATIVE EXAMPLE GROUNDED IN VERIFIED SCHEMA]
  - id: "guide_cohort_retention_and_arpu"
    scenario_name: "月度首購 Cohort 留存率與 ARPU 綜合診斷"
    trigger_intents:
      - "Cohort 留存與營收表現"
      - "新客留存率變化"
      - "cohort retention and ARPU"
    recommended_models:
      - "mart_cohort_retention"
      - "mart_cohort_revenue"
    join_keys:
      - "mart_cohort_retention.cohort_month = mart_cohort_revenue.cohort_month"
    analytical_steps:
      - "步驟 1：以 cohort_month 關聯 mart_cohort_retention（取得 cohort_size 與留存率）與 mart_cohort_revenue（取得各期 ARPU）。"
      - "步驟 2：比較 M1、M3、M6 留存率與同期 ARPU 走勢，辨識規模較大且留存/變現表現突出的首購月份。"
    pitfalls_to_avoid:
      - "mart_cohort_revenue 本身不含 cohort_size，若需依人數加權或過濾小樣本月份，必須 JOIN mart_cohort_retention。"
      - "近期月份的遠期欄位（如近 3 個月 Cohort 的 period_6）為 NULL，比較 M6 表現時應僅納入已滿 6 個月的成熟 Cohort。"
    visualization_hint:
      chart_type: "heatmap"
      x_field: "period"
      y_fields: ["cohort_month"]
```

---

## 4. Validation & Maintenance Workflow

為確保商業脈絡層長期可維護且不破壞系統穩定性，`BusinessContextLoader` 實作以下三道自動化檢核：

1. **結構與型別驗證（Schema Validation）**：使用 Pydantic 模型驗證四個 YAML 的必填欄位、列舉值（Enum）與 ID 唯一性。
2. **跨層引用完整性驗證（Cross-Layer Referential Integrity）**：
   - 檢查所有 `relevant_models`、`primary_model`、`applies_to_models`、`recommended_models` 是否存在於 `MetadataRegistry`（來自 `metadata/dbt/schema.yml`）。
   - 檢查所有 `referenced_columns`、`applies_to_columns` 是否存在於對應 Model（透過不分大小寫解析）。
   - 檢查所有 `dbt_metric_ref` 是否對應 `schema.yml` 中真實存在的 Metric，以及 `related_kpis` 是否對應 `kpi_definitions.yaml` 中已定義的 KPI ID。
3. **草稿狀態隔離（Draft Isolation）**：標記為 `status: "draft_pending_clarification"` 的 KPI，預設在 CLI 中可選擇「嚴格模式（僅載入 `verified` 定義）」或「預覽模式（載入草稿並自動將待確認假設附加至回答的 `caveats` 警語中）」，徹底杜絕未經確認的商業假設被當成定論輸出。
