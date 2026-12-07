# Phase 1: Data & Metadata Inventory (`data_metadata_inventory.md`)

本文件盤點專案現有的 Gold Layer CSV 資料集（`data/3_marts/`）、上游標準 dbt v2 技術 Metadata（`metadata/dbt/schema.yml`）與歷史參考文件（`docs/`），並記錄以 DuckDB 實際載入驗證後的結構比對、Metadata 涵蓋率、資料品質觀察與待釐清業務問題。

> **盤點原則聲明**：本次盤點僅做唯讀檢視與記憶體內（In-memory DuckDB）相容性測試，未修改任何原始 CSV、`metadata/dbt/schema.yml` 或 `archive/` 封存內容；歷史文件（`docs/legacy_project_reference.md`、`docs/project_archive_report.md`）僅作脈絡對照，所有結論皆以實際檔案檢驗結果為準。

---

## 1. Existing Gold Models & CSV File Mapping

目前 `data/3_marts/` 目錄（含子目錄 `marketing/`）共有 **15 個 CSV 檔案**，總資料量約 **2.71 MB**；而 `metadata/dbt/schema.yml` 共定義了 **14 個 dbt Models**。

### 1.1 CSV 檔案與 dbt Model 對照總表

| # | dbt Model 名稱 | 對應 CSV 相對路徑 | 資料筆數 (Rows) | CSV 欄數 | dbt 欄數 | 檔案大小 (Bytes) | 主鍵 / 粒度 (Grain) | 對齊狀態 |
| :-: | :--- | :--- | --: | --: | --: | --: | :--- | :--- |
| 1 | `mart_c360_table` | `data/3_marts/mart_c360_table.csv` | 6,117 | 22 | 18 | 1,199,280 | `user_id`（每位客戶一列） | CSV 多出 4 欄 |
| 2 | `mart_business_recommendations` | `data/3_marts/mart_business_recommendations.csv` | 6,117 | 6 | 6 | 597,362 | `user_id`（每位客戶一列） | 欄位完全一致（順序不同） |
| 3 | `mart_cart_abandonment_list` | `data/3_marts/mart_cart_abandonment_list.csv` | 4,510 | 7 | 7 | 305,394 | `user_id`（每位棄單客戶一列） | 完全一致 |
| 4 | `mart_sleepy_product_health` | `data/3_marts/mart_sleepy_product_health.csv` | 1,813 | 10 | 10 | 202,530 | `product_id`（實測唯一，未設 unique test） | 完全一致 |
| 5 | `mart_lookalike_hashed_email` | `data/3_marts/marketing/mart_lookalike_hashed_email.csv` | 1,322 | 7 | 2 | 159,773 | `user_id`（種子客戶雜湊信箱） | CSV 多出 5 欄；位於子目錄且被 gitignore |
| 6 | `mart_product_health_report` | `data/3_marts/mart_product_health_report.csv` | 2,000 | 11 | 11 | 150,242 | `product_id`（每件商品一列） | 完全一致 |
| 7 | `mart_lookalike_seed` | `data/3_marts/mart_lookalike_seed.csv` | 1,322 | 6 | 6 | 73,830 | `user_id`（每位高價值種子客戶一列） | 完全一致 |
| 8 | `mart_top_priority_actions` | `data/3_marts/mart_top_priority_actions.csv` | 100 | 6 | 6 | 10,726 | `user_id`（前 100 名優先名單） | 欄位完全一致（順序不同） |
| 9 | `mart_cohort_retention` | `data/3_marts/mart_cohort_retention.csv` | 31 | 15 | 15 | 6,223 | `cohort_month`（首購月份 Cohort） | 完全一致 |
| 10 | `mart_cohort_revenue` | `data/3_marts/mart_cohort_revenue.csv` | 31 | 14 | 14 | 4,776 | `cohort_month`（首購月份 Cohort） | 完全一致 |
| 11 | `mart_churn_risk_list` | `data/3_marts/mart_churn_risk_list.csv` | 36 | 7 | 7 | 1,916 | `user_id`（高價值流失風險客戶） | 完全一致 |
| 12 | `mart_brand_health_monitor` | `data/3_marts/mart_brand_health_monitor.csv` | 10 | 11 | 11 | 753 | `category`（每個商品品類一列） | 欄位完全一致（順序不同） |
| 13 | `mart_product_affinity` | `data/3_marts/mart_product_affinity.csv` | 4 | 10 | 10 | 499 | `(product_a_id, product_b_id)` 商品對 | 1 欄大小寫差異 |
| 14 | `mart_edm_suggestions` | `data/3_marts/mart_edm_suggestions.csv` | 10 | 2 | 2 | 180 | `category`（每個推薦品類一列） | 完全一致 |
| 15 | *(未定義於 dbt YAML)* | `data/3_marts/mart_model_explanations.csv` | 5 | 2 | 0 | 182 | `feature`（ML 全域特徵重要性） | **缺少 dbt Model 定義** |

### 1.2 目錄與環境配置注意事項

1. **子目錄結構**：14 張 CSV 直接位於 `data/3_marts/` 根層，唯獨 `mart_lookalike_hashed_email.csv` 位於子目錄 `data/3_marts/marketing/`。未來 `DatabaseAdapter` 與資料表探索機制需支援遞迴掃描或明確路徑映射，而非僅掃描單層目錄。
2. **`.gitignore` 影響**：目前根目錄 `.gitignore` 忽略了：
   - `data/3_marts/marketing/mart_lookalike_hashed_email.csv`（含受保護雜湊識別碼 `hashed_email`）
   - `docs/`（注意：新建於 `docs/architecture/` 的架構文件預設會受此規則影響，後續進入版本控制前需由團隊確認是否開放 `!docs/architecture/`）
   - `*.duckdb`、`*.db`、`runtime/`、`archive/`
3. **與舊版歷史文件的差異（關鍵對照）**：
   - `docs/legacy_project_reference.md` 提及的 `mart_ops_daily_kpi`（每日營收 KPI、`gross_profit`）與 `mart_ops_category_sales`（每週品類銷售）屬於舊版自建的 `data/ops_marts/`，**已封存於 `archive/`，並不存在於現有 `data/3_marts/`**。
   - 現有 15 張 Gold Layer 資料表皆為**客戶彙總快照、商品健康度快照、推薦名單或月度 Cohort 矩陣**，**不包含逐筆訂單明細（Order-level）或每日交易時間序列（Daily Revenue/Order Time-series）**。

---

## 2. Model and Column Coverage Comparison

逐欄比對 15 張 CSV 表頭與 `metadata/dbt/schema.yml` 後，確認以下 4 類差異：

### 2.1 存在於 CSV 但未定義於 `schema.yml` 的資料表（1 張）

- **`mart_model_explanations.csv`**（5 列、2 欄）：
  - 欄位：`feature` (`VARCHAR`)、`importance_gain` (`DOUBLE`)。
  - 內容：`recency` (`0.2876`)、`compound_score` (`0.2793`)、`total_views` (`0.2767`)、`total_cart_adds` (`0.0868`)、`frequency` (`0.0696`)，總和為 `1.0`。
  - 影響：若 `SQLValidator` 嚴格限定僅能查詢 `schema.yml` 註冊之 dbt Models，此表將預設不可查詢，除非在補充設定中納管或維持隱藏。

### 2.2 存在於 CSV 但未定義於 `schema.yml` 的額外欄位（共 2 表、9 欄）

1. **`mart_c360_table`**（CSV 22 欄 vs dbt 18 欄，多出 4 欄）：
   - `actual_profit`（`DOUBLE`，範圍 `-19.63` ～ `1653.30`，含 115 筆 `NULL` 與 34 筆負值）
   - `prob_sigmoid`（`DOUBLE`，範圍約 `0.50` ～ `0.99`，預測利潤之 Sigmoid 轉換分數）
   - `primary_driver`（`VARCHAR`，無缺值，值域為 `recency`, `total_views`, `compound_score`, `frequency`, `total_cart_adds`）
   - `primary_barrier`（`VARCHAR`，無缺值，值域同上，代表個別客戶層級之模型正負向影響因子）
2. **`mart_lookalike_hashed_email`**（CSV 7 欄 vs dbt 2 欄，多出 5 欄）：
   - dbt 僅定義 `user_id` 與 `hashed_email`；CSV 額外包含與 `mart_lookalike_seed` 完全相同的 5 個數值/分群欄位：`segment`, `recency`, `frequency`, `monetary`, `predicted_profit_90_days`（兩表 1,322 個 `user_id` 完全一致）。

### 2.3 存在於 `schema.yml` 但缺失於 CSV 的欄位（0 欄）

- `schema.yml` 所定義的 14 個 Models、共 **125 個欄位**，在對應 CSV 中 **100% 皆有實體欄位**，無斷鏈欄位。

### 2.4 欄位命名大小寫與排列順序差異

1. **大小寫不一致（1 處）**：
   - `mart_product_affinity`：CSV 表頭為全小寫 `confidence_a_to_b`，而 `schema.yml` 定義為混合大小寫 `confidence_A_to_B`（其 metric `sql` 亦寫為 `${confidence_A_to_B}`）。
   - 影響：DuckDB 預設對未加雙引號識別碼不分大小寫，但若 Python `MetadataRegistry` 或 `SQLValidator` 以區分大小寫的 `dict`/`set` 比對欄名，或 SQL 產生器加上雙引號 `"confidence_A_to_B"`（視 DuckDB 版本與設定），可能引發比對誤差，因此 **Metadata 載入與驗證層必須實作大小寫正規化（Case-insensitive canonical resolution）**。
2. **欄位順序差異（3 處，不影響名稱指定查詢，但禁止 `SELECT *` 位置假設）**：
   - `mart_brand_health_monitor`：CSV 按 `7d → 30d → 60d` 交錯排列，dbt 按指標類型分組排列。
   - `mart_business_recommendations` 與 `mart_top_priority_actions`：CSV 第 2 欄為 `segment`，dbt 第 5 欄才列 `segment`。

---

## 3. Metadata Coverage Analysis (`metadata/dbt/schema.yml`)

`metadata/dbt/schema.yml` 採用標準 **dbt `version: 2`** 格式，並於 `columns[].config.meta` 內嵌 **Lightdash 相容語意層結構**（`dimension` 與 `metrics`）。

### 3.1 結構與語意涵蓋統計

- **Models 總數**：14 個（100% 具備英文 `description`）。
- **Columns 總數**：125 個（100% 具備英文 `description`）。
  - 定義 `config.meta.dimension` 的欄位：**83 個**（含 `type`: `string` / `number` / `date`、`label`）。
  - 定義 `config.meta.metrics` 的欄位：**45 個**，共定義 **49 個 Metrics**（部分欄位如 `monetary`、`risk_flag`、`co_occurrence_count`、`estimated_revenue` 定義了 2 個指標）。
  - 同時具備 `dimension` 與 `metrics` 的欄位：**5 個**（`mart_c360_table` 的 `recency`、`frequency`、`compound_score`、`risk_flag`，以及 `mart_product_health_report` 的 `price`）。
  - 既無 `dimension` 亦無 `metrics` 的欄位：**2 個**（皆位於 `mart_lookalike_hashed_email`：`user_id`、`hashed_email`）。
- **資料品質測試（`tests`）涵蓋**：
  - 僅 9 個模型的主鍵欄位標註了 `not_null` / `unique`（如 `user_id`、`product_id`、`category`），`mart_cohort_retention.cohort_month` 與 `mart_cohort_revenue.cohort_month` 僅標註 `not_null` 未標註 `unique`。
  - 5 個模型完全未定義 `tests`：`mart_edm_suggestions`、`mart_sleepy_product_health`、`mart_product_affinity`（及未納管的 `mart_model_explanations`）。

### 3.2 進階 Meta 屬性盤點（Metadata Loader 必須支援的欄位）

1. **時間粒度（`time_intervals`）**：
   - `mart_c360_table.signup_date`：`["DAY", "WEEK", "MONTH", "YEAR"]`
   - `mart_cohort_retention.cohort_month`、`mart_cohort_revenue.cohort_month`：`["MONTH", "YEAR"]`
2. **視覺化色彩映射（`colors`）**：
   - `mart_c360_table.segment` 定義了 5 個客群對應的固定 Hex 色碼（如 `'VVIP Loyal High-Value Customer': "#ee6666"`），可供未來 `VisualizationEngine` 讀取作為一致性配色建議。
3. **隱藏欄位標記（`hidden: true`）**：
   - `mart_cart_abandonment_list.abandoned_product_ids` 標記為 `hidden: true`。
4. **指標表達式語法（`${...}` 模板插值）**：
   - 49 個 Metrics 中，47 個為單欄簡單聚合（`sum`、`average`、`count_distinct`，SQL 為 `${column_name}`）。
   - **2 個進階指標**位於 `mart_c360_table.risk_flag`：
     - 跨欄條件聚合：`at_risk_customers`（`type: count_distinct`, `sql: "CASE WHEN ${risk_flag} = 1 THEN ${user_id} END"`，引用同表另一欄位 `${user_id}`）。
     - 跨指標衍生比率：`sentiment_risk_rate`（`type: number`, `sql: "${at_risk_customers} / NULLIF(${total_customers}, 0)"`, `format: "percent"`，引用同表另外兩個 **Metric 名稱**）。
   - **架構意涵**：`MetadataRegistry` 與 `SQLGenerator` 解析 `metrics` 時，必須區分 `${identifier}` 指向的是「實體欄位（Column）」還是「衍生指標（Derived Metric）」，並支援遞迴展開與浮點數除法（避免整數相除截斷）。

### 3.3 Metadata 缺漏與不完整處

1. **大量 Metric 缺少 `label` 屬性**：49 個 Metrics 中有 **41 個未填寫 `label`**（僅 `mart_c360_table` 前 8 個指標有 `label`），`MetadataLoader` 需在缺省時自動退回使用 Metric Name 或格式化標題。
2. **Cohort 模型缺乏聚合指標定義**：`mart_cohort_revenue` 全部 14 欄皆標記為 `dimension`（0 個 metric）；`mart_cohort_retention` 的 `period_0`～`period_12` 亦全部標記為 `dimension`（`type: number`），無定義留存率或 ARPU 的彙總方式。
3. **模型間關聯（Relationships / Joins）未定義**：`schema.yml` 沒有任何 `relationships` 測試或 Foreign Key 描述（例如 `user_id` 可串聯 `mart_c360_table`、`mart_business_recommendations`、`mart_cart_abandonment_list`；`product_id` 可串聯 `mart_product_health_report` 與 `mart_sleepy_product_health`；`cohort_month` 可串聯兩張 Cohort 表）。

---

## 4. Potential Semantic Inconsistencies & Analytical Traps

透過實測查詢實際資料值，發現以下容易導致 AI Agent 誤判的業務語意矛盾與計算陷阱：

### 4.1 `risk_flag` 定義矛盾：評論情緒風險 vs 客戶流失風險

- **現象**：
  - `mart_c360_table.risk_flag` 的欄位 `description` 寫為 `"Flag indicating customer churn risk (1 = at risk, 0 = not at risk)"`，但其下掛載的兩個 Metrics 卻命名為 `At-risk Sentiment Customers` 與 `Sentiment Risk Rate`。
  - 實測 `mart_c360_table`：`risk_flag = 1` 共 475 人，其 `compound_score` 全部落在 `-0.7096` ～ `-0.1174`（負向評論情緒）；而 `risk_flag = 0` 共 5,642 人。
  - 反觀專門的流失風險名單 **`mart_churn_risk_list`（共 36 人）**：其中竟有 **33 人的 `risk_flag = 0`**，僅 3 人的 `risk_flag = 1`！這 36 人的共同特徵是 `segment` 為 `At-Risk Repeat Customer`（19 人）或 `Dormant High-Value Customer`（17 人），且 `recency_score = 2, frequency_score = 3`。
- **風險**：若使用者詢問「目前有多少高流失風險客戶？」，Agent 若查詢 `mart_c360_table WHERE risk_flag = 1` 會得到 **475 人（評論負評風險）**，查詢 `mart_churn_risk_list` 則得到 **36 人（高價值行為流失風險）**。此口徑差異必須在 `Business Context Layer` 明確規範。

### 4.2 `mart_business_recommendations` 與 `mart_top_priority_actions` 的 `priority_score` 異常分佈

- **現象**：
  - 在 `mart_business_recommendations`（6,117 列）中：
    - `recommended_action = 'Monitor'`（`reason = 'No high-priority business trigger matched'`，共 4,544 列）：其中 **36 列（恰好 100% 對應 `mart_churn_risk_list` 的 36 名客戶）具有 `priority_score > 0`（`23.25` ～ `86.93`）**，其餘 4,508 列為 `0.0`。
    - `recommended_action = 'Retargeting Campaign'`（1,180 列）：**所有列的 `priority_score` 皆為 `0.0`**（但 `estimated_revenue` 介於 `1.33` ～ `14.44`）。
    - `recommended_action = 'Lookalike Expansion'`（393 列）：**所有列的 `priority_score` 皆為 `0.0`**（但 `estimated_revenue` 介於 `0.02` ～ `15.90`）。
  - 在 `mart_top_priority_actions`（100 列）中：包含了上述 36 筆 `priority_score > 0` 的 `'Monitor'` 客戶，外加 38 筆 `'Lookalike Expansion'` 與 26 筆 `'Retargeting Campaign'`（此 64 筆 `priority_score` 皆為 `0.0`，係依 `estimated_revenue` 排序選入）。
- **風險**：
  1. 若依字面排除 `recommended_action = 'Monitor'`，反而會把唯一擁有 `priority_score > 0` 的 36 位核心高流失風險客戶全數過濾掉。
  2. 若單純對 `mart_top_priority_actions` 計算 `avg_top_priority_score`（dbt 內建 metric），會將 64 筆 `0.0` 與 36 筆正分混合平均，產生難以解釋的數值。

### 4.3 比率與平均指標的「未加權平均（Average of Averages）」陷阱

- `schema.yml` 在多個模型對「已經是比率或平均數」的欄位定義了 `type: average` 的指標：
  - `mart_brand_health_monitor`：`avg_risk_ratio_7d` / `30d` / `60d`、`avg_sentiment_7d` / `30d` / `60d`（各品類評論數差異極大，7 天內 10 個品類僅 `Beauty` 有 1 則評論、其餘 9 品類為 0 則且分數為 `NULL`）。
  - `mart_product_health_report`：`avg_rating` 對每件商品的 `avg_rating_overall` 取算術平均（未依評論數加權）。
  - `mart_cohort_retention` 與 `mart_cohort_revenue`：若跨月份比較留存率或 ARPU，`mart_cohort_revenue` 甚至不包含 `cohort_size` 欄位，若需計算整體加權 ARPU，必須與 `mart_cohort_retention` 以 `cohort_month` 進行 JOIN。

### 4.4 數值比例格式與時間序列範圍

- **留存率比例值**：`mart_cohort_retention` 的 `period_0`～`period_12` 儲存 `0.0`～`1.0` 的浮點數（例如 `period_0 = 1.0` 代表 `100%`、`0.0286` 代表 `2.86%`），但 `schema.yml` 未標註 `format: "percent"`。
- **靜態資料時間錨點**：`mart_c360_table.signup_date` 介於 `2024-01-01` 至 `2026-06-16`；`mart_cohort_retention.cohort_month` 介於 `2024-01-01` 至 `2026-07-01`。因此，當使用者詢問「上個月」或「最近 30 天」時，不可直接使用資料庫系統當下日期 `CURRENT_DATE`，而應以資料集最大日期或預先計算好的滾動視窗欄位（如 `_30d`、`_60d`）為準。

---

## 5. Data Quality Observations & DuckDB Compatibility

使用 DuckDB 記憶體引擎（`read_csv_auto(..., header=true)`）對全部 15 個 CSV 檔案進行實測載入與完整性檢查，結果如下：

### 5.1 DuckDB 載入相容性與型別推斷結果

- **15 張 CSV 皆可 100% 零錯誤直接載入 DuckDB**，編碼皆為標準 UTF-8、逗號分隔、首列為表頭。
- **`schema.yml` 定義的所有 `not_null`（11 項）與 `unique`（9 項）測試 100% 通過**；此外，未設測試的 `mart_sleepy_product_health.product_id`（1,813 筆）、`mart_cohort_retention.cohort_month`（31 筆）、`mart_cohort_revenue.cohort_month`（31 筆）、`mart_edm_suggestions.category`（10 筆）經實測亦完全唯一且無 `NULL`。
- **日期型別推斷正常**：`signup_date` 與 `cohort_month`（原始字串格式如 `2024-01-01`）皆被 DuckDB 自動正確推斷為 `DATE` 型別，可直接執行 `DATE_TRUNC`、`EXTRACT` 等日期運算。
- **整數欄位帶 `.0` 浮點尾綴現象**：
  - 以下計數型欄位因上游 Pandas/Python 匯出時帶有 `.0`（如 `4.0`、`1112.0`），被 `read_csv_auto` 推斷為 `DOUBLE` 而非 `BIGINT`：
    - `mart_c360_table.total_views`、`mart_c360_table.total_cart_adds`
    - `mart_cart_abandonment_list.total_views`、`mart_cart_abandonment_list.total_cart_adds`
    - `mart_edm_suggestions.total_quantity`
  - 影響：在 DuckDB 中對 `DOUBLE` 做 `SUM` / `AVG` 完全相容，但在格式化呈現整數計數（如商品銷量、瀏覽次數）時應注意小數點顯示。

### 5.2 缺值（NULL）、特殊字串與資料邊界現象

| 資料表 | 欄位 | 觀察現象與影響筆數 | 建議處理方式（於查詢或 View 層，不改原始 CSV） |
| :--- | :--- | :--- | :--- |
| `mart_product_health_report` | `top_pain_points` | `NULL` 為 0 筆，但有 **933 / 2,000 筆（46.7%）為字面字串 `'N/A'`** | 查詢痛點排行或篩選有痛點商品時，必須排除 `'N/A'`（或於 DuckDB View 以 `NULLIF(top_pain_points, 'N/A')` 正規化，需確認是否允許 View 包裝） |
| `mart_sleepy_product_health` | `top_pain_points` | `NULL` 為 0 筆，但有 **838 / 1,813 筆（46.2%）為字面字串 `'N/A'`**（恰好全對應 `action_required = 'Consider Re-exposure...'`） | 同上，不可將 `'N/A'` 當成第一名痛點關鍵字聚合 |
| `mart_product_health_report` | `rating_30d`, `rating_45d`, `rating_60d` | 高度稀疏：2,000 件商品中分別有 **1,989、1,974、1,963 筆為 `NULL`**（僅 11、26、37 件商品近期有評論） | 進行近期評分比較時需提示有效樣本數極少，避免小樣本偏誤 |
| `mart_sleepy_product_health` | `rating_30d` | **1,804 / 1,813 筆為 `NULL`**（僅 9 件商品近 30 天有評分），且無 `45d` / `60d` 欄位 | 評估沉睡商品健康度應以 `avg_rating_overall` 與 `total_risk_reviews` 為主 |
| `mart_brand_health_monitor` | `avg_sentiment_score_7d`, `risk_review_ratio_7d`, `_30d` | 10 個品類中，`_7d` 有 **9 筆為 `NULL`**（僅 `Beauty` 有 1 則評論）；`_30d` 有 **4 筆為 `NULL`** | 跨品類品牌健康度分析預設應優先採用 `_60d` 視窗（10 品類皆有值） |
| `mart_cohort_retention` / `mart_cohort_revenue` | `period_1` ～ `period_12` | 隨時間推移呈階梯式右截斷（Right-censored）`NULL`（5 筆至 13 筆 `NULL`） | 屬於正常 Cohort 現象（較新月份尚未滿 N 個月），聚合時 `AVG()` 會自動忽略 `NULL`，但需注意各期有效 Cohort 數量不同 |
| `mart_c360_table` | `total_views`, `total_cart_adds`, `actual_profit` | `total_views` 與 `total_cart_adds` 各有 58 筆 `NULL`；`actual_profit` 有 115 筆 `NULL` | 聚合時留意 `NULL` 與 `0` 的差異，不可任意 `COALESCE(..., 0)` 扭曲平均值 |
| `mart_c360_table` / `mart_cart_abandonment_list` | `total_cart_adds > total_views` | C360 中有 **122 位**客戶（棄單表中有 **116 位**）出現「加購次數 > 商品頁瀏覽次數」 | 可能源自列表頁直接加購或事件追蹤起算點差異，計算 `cart / view` 比率時可能超過 100%，不可假設嚴格單調遞減漏斗 |
| `mart_cart_abandonment_list` | `abandoned_product_ids` | 逗號分隔字串（如 `"P000003,P000793,..."`），且於 dbt 標記 `hidden: true` | 若需統計熱門被棄單商品，需使用 DuckDB `string_split` + `UNNEST` 展開並與 `mart_product_health_report` 關聯 |
| `mart_c360_table` / `mart_business_recommendations` | 負值利潤 / 預估營收 | `actual_profit < 0` 有 34 筆（最低 `-19.63`）、`predicted_profit_90_days < 0` 有 1 筆（`-0.20`）、`estimated_revenue < 0` 有少數負值（最低 `-0.02`） | 退貨/折扣或線性模型外推所致，繪圖與商業解讀時應保留真實數值並加以說明 |
| `mart_lookalike_hashed_email` | `hashed_email` | 64 字元 SHA-256 雜湊字串（受保護行銷識別碼） | 應於 SQL 安全驗證或欄位存取規則中限制一般分析查詢直接輸出原始雜湊名單 |

---

## 6. Questions Requiring Business Clarification

在後續填充 `metadata/business_context/`（Phase 3 實作階段）前，建議與業務/資料團隊確認以下 **8 項關鍵問題**：

1. **「流失風險客戶（Churn Risk）」的標準業務定義為何？**
   - 當業務詢問流失風險時，應以 `mart_churn_risk_list`（36 位高價值行為衰退客戶）為準，還是以 `mart_c360_table.risk_flag = 1`（475 位負向評論情緒客戶）為準，抑或兩者分別代表「行為流失風險」與「體驗/評論流失風險」？
2. **`mart_business_recommendations` 與 `mart_top_priority_actions` 的優先級排序邏輯為何？**
   - 為何 `Retargeting Campaign` 與 `Lookalike Expansion` 的 `priority_score` 全數為 `0.0`，而 `Monitor` 卻擁有 `23.25`～`86.93` 的高分？業務端檢視「最優先行動」時，應按 `priority_score` 排序、按 `estimated_revenue` 排序，還是依 `recommended_action` 分開檢視？
3. **未記載於 `schema.yml` 的資料表與欄位是否開放 AI Agent 使用？**
   - `mart_model_explanations.csv`（全域特徵重要性）以及 `mart_c360_table` 中的 `actual_profit`、`prob_sigmoid`、`primary_driver`、`primary_barrier` 是否應透過補充 Metadata 或 Business Context 開放查詢，還是嚴格依現有 `schema.yml` 範圍隱藏？
4. **`mart_lookalike_hashed_email` 的存取邊界為何？**
   - 既然 `mart_lookalike_seed` 已包含完全相同的 1,322 位客戶分析欄位（僅無 `hashed_email`），AI Data Analyst 是否應完全排除 `mart_lookalike_hashed_email`，將所有 Lookalike 分析導向 `mart_lookalike_seed`？
5. **營收與獲利指標的標準名稱與貨幣單位為何？**
   - 資料集中的 `monetary`、`price`、`actual_profit`、`predicted_profit_90_days`、`estimated_revenue` 貨幣單位為何（USD / TWD）？`predicted_profit_90_days` 在 `schema.yml` 的 metric 名為 `avg_predicted_ltv`，業務上是否將「未來 90 天預測利潤」直接等同於「預測 LTV」？
6. **跨維度比率與 Cohort 指標的預設加權規則為何？**
   - 計算整體 Cohort M1～M12 留存率或整體 ARPU 時，應採用「各月份簡單算術平均（Unweighted Cohort Average）」還是「依 `cohort_size` 加權平均（Weighted Average）」？
7. **「近期 / 當月 / 最近 N 天」的基準日期（Reference Date）如何定義？**
   - 由於此資料集為靜態快照（最新註冊與 Cohort 日期落在 `2026-06` ～ `2026-07`），分析時間相關問題時，是否統一以資料表內最大日期作為「當下基準日」？
8. **訂單與每日銷售趨勢問題的處理策略為何？**
   - 現有 15 張 Gold Layer 表不含每日營收或訂單明細。若使用者詢問「上個月總營收成長率」或「各品類每月銷售額」，Agent 應明確告知目前 Gold Layer 僅提供「客戶歷史總消費（`monetary`）、首購 Cohort 月均 ARPU（`mart_cohort_revenue`）與休眠客推薦品類銷量（`mart_edm_suggestions`）」，還是未來預計補入交易彙總 Mart？
