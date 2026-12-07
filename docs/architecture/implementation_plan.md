# Phase 4: Implementation Plan (`implementation_plan.md`)

本文件基於 `docs/architecture/data_metadata_inventory.md`、`docs/architecture/system_architecture.md` 與 `docs/architecture/business_context_design.md`，規劃由底層資料與語意基礎建設向上堆疊的實作階段、相依關係、測試策略與驗收標準。

---

## 1. Dependency Order & Module Graph

實作順序嚴格遵循「先建立確定性資料與安全底座，再建構領域無關的 Agent 編排，最後接上視覺化與 CLI（全程不依賴外部付費 LLM API）」的依賴拓撲：

```mermaid
flowchart LR
    M0["Milestone 0: Project Scaffolding (pyproject.toml, Ruff, Pytest)"]
    M1["Milestone 1: Metadata Layer (dbt YAML Loader & Metric Resolver)"]
    M2["Milestone 2: Business Context Layer (YAML Schemas & Cross-Validator)"]
    M3["Milestone 3: Database & SQL Safety Layer (DuckDBAdapter + AST SQLValidator)"]
    M4["Milestone 4: LLM Abstraction & Agent Core (Mock/Fixture LLM + 11-Step Pipeline)"]
    M5["Milestone 5: Visualization Engine (ChartSpec + Plotly.js + Jinja2 Templates)"]
    M6["Milestone 6: CLI & E2E Deterministic Verification"]
    M7["Milestone 7 (Future): Verified Business Context Population & Live LLM Adapters"]

    M0 --> M1
    M1 --> M2
    M1 --> M3
    M2 --> M4
    M3 --> M4
    M4 --> M5
    M4 --> M6
    M5 --> M6
    M6 --> M7
```

---

## 2. Detailed Implementation Milestones

### Milestone 0: Project Scaffolding & Engineering Baseline

- **目標**：建立現代化、乾淨的 Python 專案骨架與程式碼品質工具鏈，確保不干擾既有 `data/`、`metadata/` 與 `archive/`。
- **核心工作**：
  1. 建立 `pyproject.toml`（設定 Python `>=3.11`、`src/analyst_agent` 套件佈局、Ruff Linting/Formatting 規則、Pytest 設定）。
  2. 建立模組目錄骨架與共用的基礎例外類別（`MetadataError`、`ContextValidationError`、`SQLValidationError`、`DatabaseExecutionError`、`VisualizationError`）。
  3. 檢視並與使用者確認 `.gitignore` 是否需加入 `!docs/architecture/` 例外規則以便將架構文件納入版控（維持 `archive/` 與 `mart_lookalike_hashed_email.csv` 忽略狀態）。
- **驗收標準（Acceptance Criteria）**：
  - `ruff check .`、`ruff format --check .` 與 `pytest` 可於本機虛擬環境零錯誤執行。
  - `data/3_marts/` 與 `metadata/dbt/schema.yml` 之檔案雜湊（SHA-256）維持 100% 未變動。

---

### Milestone 1: Technical Metadata Layer (`src/analyst_agent/metadata/`)

- **目標**：將 `metadata/dbt/schema.yml` 解析為強型別、可檢索且已完成實體 CSV 對帳的 `MetadataRegistry`。
- **模組職責**：
  - `models.py`：定義 `ModelMetadata`、`ColumnMetadata`、`DimensionDef`、`MetricDef`。
  - `loader.py`（`DbtMetadataLoader`）：
    - 解析 dbt v2 Models、Columns、`tests` 以及 `config.meta`（`dimension`、`metrics`、`time_intervals`、`colors`、`hidden`）。
    - 自動補齊 41 個缺省 `label` 的 Metrics。
    - 解析 Lightdash 語法 `${...}`：支援單欄聚合、跨欄條件聚合（如 `at_risk_customers`）與跨指標衍生比率（如 `sentiment_risk_rate`），並偵測循環參照。
    - 遞迴掃描 `data/3_marts/**/*.csv` 表頭，建立不分大小寫的實體欄位映射（解決 `confidence_A_to_B` vs `confidence_a_to_b`），並記錄未定義於 dbt 的實體表（`mart_model_explanations`）與額外欄位（如 `mart_c360_table` 的 4 個額外欄位），但不自動將未授權表/欄位開放給 SQL 白名單。
  - `registry.py`（`InMemoryMetadataRegistry`）：提供依名稱、關鍵字檢索模型與解析實體欄位的唯讀 API。
- **內部相依**：僅依賴 Milestone 0。
- **驗收標準**：
  - 實測載入 `metadata/dbt/schema.yml` 成功解析全部 14 個 Models、125 個 Columns、83 個 Dimensions 與 49 個 Metrics。
  - `sentiment_risk_rate` 可正確展開為含浮點數除法與 `NULLIF(..., 0)` 保護的標準 SQL 表達式。
  - 查詢 `resolve_column("mart_product_affinity", "confidence_A_to_B")` 與 `"confidence_a_to_b"` 均能正確對應實體欄位 `confidence_a_to_b`。

---

### Milestone 2: Business Context Layer (`src/analyst_agent/context/`)

- **目標**：實作商業脈絡四類 YAML 的 Schema 驗證、跨層引用檢查與檢索介面。
- **模組職責**：
  - `schemas.py`：依據 `business_context_design.md` 實作 `BusinessGoal`、`KPIDefinition`、`BusinessRule`、`AnalysisGuideline` 驗證模型。
  - `loader.py`（`YamlBusinessContextLoader`）：
    - 支援目錄不存在或檔案為空時的優雅降級（回傳空 Registry）。
    - 與 `MetadataRegistry` 進行交叉驗證：若引用不存在的 dbt Model、Column 或 Metric，立即拋出明確的 `ContextValidationError`。
    - 支援 `verified_only: bool = True` 過濾模式，隔離 `draft_pending_clarification` 草稿條目。
  - `registry.py`（`InMemoryBusinessContextRegistry`）：依意圖關鍵詞與目標模型清單檢索對應的目標、KPI、強制規則與分析指引。
- **內部相依**：Milestone 1（`MetadataRegistry`）。
- **驗收標準**：
  - 正確的測試用 Context YAML 可通過載入並與 `MetadataRegistry` 對齊。
  - 故意寫入錯誤表名、錯誤欄名或斷鏈 KPI ID 的測試夾具（Fixtures）會被精準攔截並回報錯誤位置。

---

### Milestone 3: Database Adapter & SQL Validator (`src/analyst_agent/db/`, `src/analyst_agent/sql/`)

- **目標**：建立安全的唯讀 DuckDB 查詢引擎與 AST 等級 SQL 安全驗證護欄。
- **模組職責**：
  - `db/base.py`：定義 `DatabaseAdapter` Protocol 與 `QueryResult`。
  - `db/duckdb_adapter.py`（`DuckDBAdapter`）：
    - 使用 `:memory:` 連線，依 `MetadataRegistry` 註冊之模型路徑（含子目錄）以 `read_csv_auto(..., header=true)` 建立唯讀 View / Table。
    - 執行查詢時套用筆數截斷標記（`truncated`）與執行時間量測，絕不修改原始 CSV。
  - `sql/validator.py`（`AstSQLValidator`，建議使用 `sqlglot` 以 `duckdb` 方言解析 AST）：
    - 阻斷非 `SELECT` 陳述式、多陳述式（`;`）、DDL/DML/PRAGMA 以及直接讀檔函式（`read_csv*`, `read_parquet*`, `glob`）。
    - 提取 AST 中所有真實 Table（排除 `WITH` CTE 名稱）與 Column 引用，向 `MetadataRegistry` 驗證白名單並攔截 `restricted=True` 欄位（例如 `hashed_email`）。
    - 自動檢查或注入安全的 `LIMIT` 子句。
- **內部相依**：Milestone 1（`MetadataRegistry`）。
- **驗收標準**：
  - 全部已註冊的 Gold Layer CSV 可於記憶體 DuckDB 中完成載入並執行聚合與跨表 JOIN 查詢。
  - 惡意或違規 SQL 測試集（`DROP TABLE`、`COPY TO`、`SELECT * FROM read_csv_auto('/etc/passwd')`、查詢未註冊表、投影 `hashed_email`、雙重陳述式 `SELECT 1; DROP ...`）攔截率達 **100%**。

---

### Milestone 4: LLM Abstraction & Domain-Agnostic Agent Core (`src/analyst_agent/llm/`, `src/analyst_agent/core/`)

- **目標**：在不引入任何外部 LLM API 計費相依的前提下，完成領域無關的 11 步分析核心編排。
- **模組職責**：
  - `llm/base.py`、`llm/mock_provider.py`：定義 `LLMProvider` Protocol，並實作 `FixtureLLMProvider`（讀取 JSON/YAML 確定性測試腳本）作為初期驗證引擎。
  - `core/intent.py`（`IntentAnalyzer`）：產出 `UserIntent`。
  - `core/retriever.py`（`ContextRetriever`）：結合 `MetadataRegistry` 與 `BusinessContextRegistry` 組裝 `RetrievedContext`。
  - `core/planner.py`（`AnalysisPlanner`）：產出 `AnalysisPlan`，並處理超出資料集粒度（例如無每日訂單明細）時的拒答與替代建議邏輯。
  - `core/sql_generator.py`（`SQLGenerator`）：組裝包含已展開 dbt Metric 表達式與適用 `BusinessRule` 的 SQL 候選句。
  - `core/interpreter.py`（`ResultInterpreter`）：將 `QueryResult` 轉為商業洞察、附加樣本稀疏/比例格式等 `caveats`，並決定是否產出 `ChartSpec`。
  - `core/orchestrator.py`（`AgentOrchestrator`）：串聯 11 步驟、處理 `SQLValidator` 錯誤回饋與組裝完整 `AgentResponse`。
- **內部相依**：Milestone 1、2、3。
- **驗收標準**：
  - 靜態程式碼檢查確認 `src/analyst_agent/core/` 內**零硬編碼**任何電商表名（如 `mart_c360_table`）或電商專屬欄位名。
  - 透過 `FixtureLLMProvider` 可完整跑通至少 5 種典型分析情境（單表 KPI 彙總、客群分佈比較、Cohort 跨表關聯、痛點字串 `'N/A'` 過濾排行、無每日交易粒度之邊界說明）。

---

### Milestone 5: Visualization Engine & Customizable Templates (`src/analyst_agent/viz/`, `templates/`)

- **目標**：將結構化 `ChartSpec` 與 `QueryResult` 安全渲染為可切換版型的互動式 Plotly.js HTML 報告。
- **模組職責**：
  - `viz/spec.py`：定義與驗證 `ChartSpec`（確保 X/Y/Series 欄位皆存在於 `QueryResult.columns`），並套用 CLI 使用者覆寫設定（`chart_type`, `colors`, `labels`, `orientation`）與 dbt Metadata 預設色碼（如 `segment` 配色）。
  - `viz/plotly_builder.py`：將 `QueryResult` + `ChartSpec` 轉換為 Plotly JSON Payload（支援 `bar`, `line`, `scatter`, `heatmap`, `pie` 及百分比/數值軸格式化）。
  - `viz/renderer.py`（`Jinja2HTMLRenderer`）：設定 `autoescape=True` 防止 XSS，將洞察摘要、SQL 與 Plotly JSON 注入選定版型。
  - `templates/`：實作 `default`、`executive`、`minimal` 三套獨立可替換的 Jinja2 + CSS 版型。
- **內部相依**：Milestone 3（`QueryResult`）、Milestone 4（`AgentResponse`）。
- **驗收標準**：
  - 同一份 `QueryResult` 與 `ChartSpec` 分別指定 `default`、`executive`、`minimal` 皆能產出結構合法、樣式獨立的 HTML 檔案。
  - 使用者覆寫參數（如將垂直長條圖改為水平 `orientation="h"` 或自訂標題/色盤）無須重新查詢資料庫即可生效。

---

### Milestone 6: CLI Interface & End-to-End Deterministic Suite (`src/analyst_agent/cli/`)

- **目標**：提供完整的終端機操作入口，完成端到端無 LLM API 相依的整合驗收。
- **模組職責**：
  - `cli/main.py`：實作 `ask`、`inspect-metadata`、`validate-context` 三大子指令與完整旗標（`--template`, `--chart-type`, `--orientation`, `--output`, `--show-sql`, `--show-plan`）。
  - 終端機格式化輸出（清晰呈現商業回答、關鍵洞察、注意事項、SQL 與 HTML 報表儲存路徑）。
- **內部相依**：Milestone 1～5。
- **驗收標準**：
  - 於無網路環境（Sandbox）執行 CLI 指令即可完成 Metadata 檢視、確定性問題分析與互動式 HTML 報表輸出。

---

### Milestone 7 (Future Phase — Out of Initial Build Scope)

- **目標**（待業務問題釐清與 LLM 供應商拍板後啟動）：
  1. 依據業務團隊對 Phase 1 八項待釐清問題的回覆，正式建立經簽核的 `metadata/business_context/*.yaml`。
  2. 實作具體的外部 `LLMProvider` Adapter（如 OpenAI API、本機模型或外部 Agent CLI 橋接器），直接插拔替換 `FixtureLLMProvider`，無須修改 `Agent Core`。

---

## 3. External Dependencies Policy

為保持架構輕量、易維護且避免不必要複雜度，`pyproject.toml` 規劃的相依套件控制在最小必要集合：

| 套件名稱 | 用途 | 分類 |
| :--- | :--- | :--- |
| `pyyaml` | 解析 `metadata/dbt/schema.yml` 與 `business_context/*.yaml` | 核心執行期 |
| `duckdb` | 本機記憶體 OLAP 查詢引擎，直接讀取 Gold Layer CSV | 核心執行期 |
| `pydantic` | Metadata、Business Context、LLM Structured Output 與 `ChartSpec` 強型別驗證 | 核心執行期 |
| `sqlglot` | DuckDB 方言之 SQL AST 解析、唯讀驗證、表欄白名單提取與 `LIMIT` 注入 | 核心執行期 |
| `jinja2` | 安全的 HTML 視覺化版型渲染引擎 | 核心執行期 |
| `typer` / `rich` *(或標準庫 `argparse`)* | 終端機 CLI 指令解析與表格美化輸出 | CLI 執行期 |
| `pytest`, `ruff` | 單元/整合測試與程式碼 Linting / Formatting | 開發測試期 (`dev`) |

*(註：初期明確**不安裝** `openai`、`anthropic`、`langchain`、`google-cloud-bigquery` 等外部 SDK。)*

---

## 4. Testing Strategy

所有測試均須可在**無網際網路、無任何 API Key** 的本機環境中 100% 確定性重現：

1. **Unit Tests（單元測試，`tests/unit/`）**：
   - **Metadata 解析測試**：涵蓋 Lightdash `${...}` 巢狀指標展開、缺省 `label` 補齊、欄位大小寫正規化、循環指標錯誤處理。
   - **Context 交叉驗證測試**：驗證合法與非法 YAML 引用（斷鏈 Model/Column/KPI）的錯誤回報準確度。
   - **SQL 安全對抗測試（Adversarial SQL Safety Suite）**：涵蓋 DDL/DML 注入、多陳述式、`read_csv_auto` 繞過嘗試、CTE 名稱遮蔽、受限欄位（`hashed_email`）存取阻斷、`LIMIT` 自動附加。
   - **Visualization 規格與渲染測試**：驗證 `ChartSpec` 欄位檢查、覆寫優先序、Plotly JSON 結構正確性與三種 Jinja2 版型的 HTML 輸出完整性。
2. **Integration Tests（真實資料整合測試，`tests/integration/`）**：
   - 直接載入專案真實的 `metadata/dbt/schema.yml` 與 `data/3_marts/` 15 張 CSV 至 `:memory:` DuckDB。
   - 搭配 `FixtureLLMProvider` 執行完整 11 步管線，驗證回傳的 `QueryResult` 數值（例如客群人數總和 `6,117`、`sentiment_risk_rate` 為 `475 / 6117`、排除 `'N/A'` 後的商品痛點排行）完全精確。
3. **Domain-Agnostic Portability Test（跨領域可重用性測試）**：
   - 在測試夾具中提供一組**非電商領域的微型測試資料**（例如 2 張 SaaS 訂閱假資料 CSV + 迷你 `schema.yml` + 迷你 `business_context/`），驗證 `AgentOrchestrator`、`SQLValidator`、`DuckDBAdapter` 與 `VisualizationEngine` **不改一行程式碼即可直接運作**，從工程上證明架構的可重用性。

---

## 5. Summary of Architectural Assumptions & Unresolved Questions

### 5.1 核心架構假設（Verified Assumptions）

1. **唯讀資料源假設**：`data/3_marts/` 與 `metadata/dbt/schema.yml` 由上游流程產出，本系統僅以唯讀方式載入記憶體 DuckDB，不負責上游 ETL 更新。
2. **以 dbt Schema 為白名單基礎**：預設僅註冊 `metadata/dbt/schema.yml` 中有定義的模型與欄位供 SQL 查詢；未記載於 `schema.yml` 的實體表（`mart_model_explanations.csv`）與額外欄位，預設保持隱藏直到業務確認納管方式。
3. **敏感欄位預設封鎖**：位於 `data/3_marts/marketing/mart_lookalike_hashed_email.csv` 的 `hashed_email` 在 Metadata 載入層預設標記為受限（Restricted），禁止透過 SQL 投影輸出。

### 5.2 待決議事項（Unresolved Questions Before Full Domain Rollout）

1. **業務口徑簽核**：見 `docs/architecture/data_metadata_inventory.md` 第 6 節所列之 8 項業務問題（特別是 `risk_flag` 與 `mart_churn_risk_list` 的流失定義區分、`priority_score = 0` 的推薦排序規則、Cohort 加權方式與靜態快照時間基準日）。
2. **`.gitignore` 對 `docs/` 的忽略規則**：目前 `.gitignore` 第 24 行包含 `docs/`，是否需調整為允許追蹤 `docs/architecture/` 由專案擁有者決定。
3. **未來 LLM 執行環境選型**：待 Milestone 1～6 架構底座驗證完成後，再決定首個生產環境 `LLMProvider` 採用雲端 API、本機模型或外部 Agent 執行環境。
