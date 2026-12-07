# Phase 2: System Architecture Design (`system_architecture.md`)

本文件基於 `docs/architecture/data_metadata_inventory.md` 的實測盤點結果，定義可重用 **AI Data Analyst Agent** 的目標系統架構、資料流、核心元件職責與標準 Python 介面契約。

---

## 1. Existing Capabilities vs. Proposed Future Components

為避免混淆現有資產與待開發模組，下表清楚區分專案目前實際具備的資源與本次架構規劃的新元件：

| 類別 | 現況狀態 | 專案路徑 / 預計模組位置 | 說明 |
| :--- | :--- | :--- | :--- |
| **Gold Layer Data** | **已存在（唯讀重用）** | `data/3_marts/**/*.csv` | 上游準備完成之 15 張電商 Gold Layer CSV（含 `marketing/` 子目錄），不重建 Pipeline、不修改原檔。 |
| **Technical Metadata** | **已存在（唯讀重用）** | `metadata/dbt/schema.yml` | 標準 dbt v2 Schema（含 14 個 Models、125 個欄位描述，以及 `config.meta` 內的 Lightdash 式 `dimension` / `metrics`）。 |
| **Legacy Implementation** | **已封存（不納入新架構）** | `archive/legacy_implementation/` | 第一代硬編碼 Typed Tools 實作，僅供業務背景參考，新系統完全獨立設計。 |
| **Business Context Files** | **待建立（預計於後續階段填充）** | `metadata/business_context/*.yaml` | 存放商業目標、KPI 定義、商業規則與分析指引；與技術 Metadata 分離管理。 |
| **Metadata & Context Layer** | **待實作（新架構）** | `src/analyst_agent/metadata/`、`src/analyst_agent/context/` | 負責解析 dbt YAML（含 `${...}` 指標模板與大小寫正規化）與 Business Context YAML。 |
| **LLM Provider Abstraction** | **待實作（新架構）** | `src/analyst_agent/llm/` | 抽象化推理介面；初期僅實作 `MockLLMProvider` / `DeterministicRuleProvider` 以支援零 API 相依測試。 |
| **Agent Core** | **待實作（新架構）** | `src/analyst_agent/core/` | 領域無關（Domain-agnostic）的 11 步分析編排核心，不含任何電商硬編碼表名或規則。 |
| **SQL Safety & DB Layer** | **待實作（新架構）** | `src/analyst_agent/sql/`、`src/analyst_agent/db/` | 唯讀 SQL AST 驗證器與 `DatabaseAdapter`（初期實作 `DuckDBAdapter` 載入 Gold CSV）。 |
| **Visualization Engine** | **待實作（新架構）** | `src/analyst_agent/viz/`、`templates/` | 分離「查詢結果 → `ChartSpec` → `HTMLRenderer` (Plotly.js + Jinja2) → 可替換版型」。 |
| **CLI Interface** | **待實作（新架構）** | `src/analyst_agent/cli/` | 終端機互動與單次查詢入口，支援版型切換、圖表覆寫與無 LLM 確定性測試模式。 |

---

## 2. System Architecture & Component Diagram

系統遵循**嚴格分層與領域解耦（Domain Decoupling）**原則：所有電商領域知識皆收斂於 `metadata/dbt/` 與 `metadata/business_context/`，使 `Agent Core`、`Database Layer` 與 `Visualization Engine` 可直接移植至任何具備 dbt YAML 與 CSV/SQL 資料源的其他商業領域。

```mermaid
flowchart TD
    User(["User"]) --> CLI["CLI Interface"]
    CLI --> Orch["Agent Orchestrator"]

    subgraph Knowledge["Knowledge & Semantic Layer (Read-Only Configs)"]
        DBTYaml[("metadata/dbt/schema.yml")] --> MetaLoader["Metadata Loader"]
        MetaLoader --> MetaReg["Metadata Registry"]
        BizYaml[("metadata/business_context/*.yaml")] --> BizLoader["Business Context Loader"]
        BizLoader --> BizReg["Business Context Registry"]
    end

    subgraph LLM["LLM Abstraction Layer"]
        LLMIf{{"LLMProvider Protocol"}}
        MockLLM["Mock / Deterministic Provider (Initial)"] -.-> LLMIf
        FutureLLM["OpenAI / Local / External Agent (Future)"] -.-> LLMIf
    end

    subgraph Core["Agent Core (Domain-Agnostic)"]
        Orch --> Intent["1. Intent Analyzer"]
        Orch --> CtxRet["2. Context Retriever"]
        CtxRet --> BizRet["Business Context Retriever"]
        CtxRet --> MetaRet["Metadata Retriever"]
        Orch --> Planner["3. Analysis Planner"]
        Orch --> SQLGen["4. SQL Generator"]
        Orch --> Interp["7. Result Interpreter"]
    end

    BizRet --> BizReg
    MetaRet --> MetaReg
    Intent --> LLMIf
    Planner --> LLMIf
    SQLGen --> LLMIf
    Interp --> LLMIf

    subgraph Execution["SQL Validation & Database Layer"]
        SQLGen --> SQLVal["5. SQL Validator"]
        SQLVal -->|Verified Read-Only SQL| DBAdapter{{"6. DatabaseAdapter Protocol"}}
        SQLVal --> MetaReg
        DBAdapter --> DuckDB["DuckDBAdapter"]
        DuckDB --> CSVs[("data/3_marts/**/*.csv (15 Gold Tables)")]
    end

    DBAdapter -->|QueryResult| Interp

    subgraph Viz["Visualization Layer"]
        Interp -->|Optional ChartSpec| VizEng["8. Visualization Engine"]
        VizEng --> SpecVal["ChartSpec Validator & Overrides"]
        SpecVal --> Renderer["HTML Renderer (Jinja2 + Plotly.js)"]
        Templates[("Customizable Templates: default / executive / minimal")] --> Renderer
        Renderer --> HTMLOut(["Interactive HTML Report"])
    end

    Interp -->|Structured Answer + Insights| CLI
    HTMLOut --> CLI
```

---

## 3. End-to-End 11-Step Data Flow

當使用者透過 CLI 輸入自然語言問題時，系統按以下 **11 個標準步驟**執行（任一步驟若偵測到資訊不足或安全違規，皆可提前中止並回傳明確提示）：

1. **Understand User Question（解析輸入與參數）**：
   - `CLI` 接收使用者提問及執行選項（如指定視覺化版型 `--template executive`、圖表設定覆寫 `--chart-type bar`、是否開啟 `--explain-plan`），封裝為 `AnalysisRequest` 交由 `AgentOrchestrator`。
2. **Identify Business Intent（識別商業意圖）**：
   - `IntentAnalyzer` 分析問題類型（如：指標彙總、分群比較、Cohort 趨勢、名單篩選、異常歸因、超出資料範圍之問題），提取關鍵商業實體、時間視窗與期望輸出形式，產出 `UserIntent`。
3. **Match Intent to Business Goals（對齊商業目標）**：
   - `BusinessContextRetriever` 依據 `UserIntent` 在 `BusinessContextRegistry` 中匹配關聯的 `BusinessGoal`，取得該目標對應的核心 KPIs 與推薦資料模型清單。
4. **Retrieve Metadata & Business Context（檢索技術與商業脈絡）**：
   - `ContextRetriever` 同步協調：
     - 從 `BusinessContextRegistry` 取出對應的 `KPIDefinition`、`BusinessRule`（例如資料快照基準日、`'N/A'` 字串過濾規則、敏感欄位限制）與 `AnalysisGuideline`。
     - 從 `MetadataRegistry` 取出候選 dbt Models 的精確欄位定義、型別、`dimension`（含 `time_intervals`、`colors`、`hidden`）與展開後的 `metrics` SQL 表達式，組裝為最小且完整的 `RetrievedContext`。
5. **Create Analysis Plan（建立分析計畫）**：
   - `AnalysisPlanner` 檢查現有 Gold Layer 模型是否足以回答問題（例如：若詢問每日訂單營收，而現有 Marts 無每日訂單粒度，則規劃為「說明資料限制並提供替代 Cohort ARPU / 歷史總消費視角」）；若可回答，則產出結構化 `AnalysisPlan`（目標資料表、過濾條件、分組維度、計算指標、排序與預期筆數）。
6. **Generate SQL Based on Verified Metadata（依已驗證 Metadata 產生 SQL）**：
   - `SQLGenerator` 根據 `AnalysisPlan`、`RetrievedContext` 與目標資料庫方言（`duckdb`）產生唯讀 SQL 查詢。對於 dbt `schema.yml` 中的複合指標（如 `sentiment_risk_rate: ${at_risk_customers} / NULLIF(${total_customers}, 0)`），由 `MetadataRegistry` 提供預先解析之安全表達式，避免模型自行猜測公式。
7. **Validate SQL Before Execution（執行前 SQL 安全與結構驗證）**：
   - `SQLValidator` 解析 SQL 語法樹（AST），強制驗證：
     - 僅允許單一唯讀 `SELECT` / `WITH ... SELECT` 陳述式。
     - 禁止任何 DDL/DML（`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `COPY`, `ATTACH`）及 DuckDB 直接讀檔函式（`read_csv`, `read_parquet`, `glob` 等）。
     - 所有引用的 Table 與 Column（不分大小寫正規化後）必須存在於已註冊且允許查詢的 Gold Models 中，並攔截受保護欄位（如 `hashed_email`）。
     - 若未設定合理 `LIMIT` 且非純單列聚合查詢，自動注入安全筆數上限（如 `LIMIT 1000`）。
8. **Execute Query Through Database Adapter（透過資料庫介面卡執行查詢）**：
   - `DatabaseAdapter`（初期為 `DuckDBAdapter`）在唯讀環境與執行逾時保護下執行已驗證的 SQL，回傳標準化的 `QueryResult`（欄位名稱、邏輯型別、資料列、總筆數、執行耗時）。
9. **Interpret Results in Business Context（結合商業脈絡解讀結果）**：
   - `ResultInterpreter` 結合 `QueryResult`、`KPIDefinition`（如單位、比例格式 `0.0–1.0` 轉百分比）與 `BusinessRule`（如近期評論欄位高稀疏度樣本數提醒），產出數據摘要、關鍵商業洞察（Insights）與研究限制（Caveats）。
10. **Decide Whether Visualization Is Needed（判斷是否需要視覺化）**：
    - `ResultInterpreter`（或 `VisualizationPlanner`）根據結果維度與筆數決定是否適合產出圖表（例如：單一純量數值或 0 筆結果不產圖；類別比較產長條圖；Cohort 期數或月份序列產折線圖/熱力圖）。
11. **Generate Chart Specification & Render HTML（產生圖表規格並渲染 HTML）**：
    - 產出與前端 HTML 解耦的結構化 `ChartSpec`（可套用 dbt `segment` 預設色碼與 CLI 使用者覆寫參數），交由 `VisualizationEngine` 的 `HTMLRenderer` 結合 `Plotly.js` 與選定的 `Jinja2` 版型（`default` / `executive` / `minimal`），輸出獨立可互動的 HTML 檔案。

---

## 4. Component Responsibilities & Proposed Interfaces

所有核心介面皆使用 Python `Protocol` 與不可變資料結構（`dataclass(frozen=True)` 或 `Pydantic BaseModel`）定義，確保型別安全與模組可替換性。

### 4.1 Metadata Loader & Metadata Registry

針對 Phase 1 發現的 **大小寫差異（`confidence_A_to_B` vs `confidence_a_to_b`）**、**41 個指標缺少 `label`**、**Lightdash `${...}` 跨欄/跨指標插值** 與 **受限欄位標記**，`MetadataLoader` 與 `MetadataRegistry` 負責在啟動時完成一次性解析、正規化與實體 CSV 對帳。

- **職責**：
  - `MetadataLoader`：讀取 `metadata/dbt/schema.yml`（並可選擇性讀取實體 CSV 表頭以建立大小寫映射），將原始 YAML 轉為強型別的 `ModelMetadata`、`ColumnMetadata`、`DimensionDef` 與 `MetricDef`，並遞迴展開 `${...}` 指標公式、自動補齊缺省 `label`。
  - `MetadataRegistry`：提供執行期唯讀索引，支援依關鍵字/標籤檢索模型、不分大小寫解析實體欄位名、查詢允許存取的白名單資料表與欄位。

```python
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol


@dataclass(frozen=True)
class DimensionDef:
    name: str
    column_name: str
    label: str
    data_type: Literal["string", "number", "date", "boolean"]
    time_intervals: tuple[str, ...] = ()
    colors: dict[str, str] = field(default_factory=dict)
    hidden: bool = False


@dataclass(frozen=True)
class MetricDef:
    name: str
    model_name: str
    source_column: str
    label: str  # 若 YAML 未提供，由 Loader 自動以 metric name 轉 Title Case 補齊
    agg_type: Literal["count_distinct", "sum", "average", "min", "max", "number"]
    raw_sql_template: str  # 例如 "${at_risk_customers} / NULLIF(${total_customers}, 0)"
    resolved_sql_expr: str  # 展開後的標準 SQL 聚合表達式
    number_format: str | None = None  # 例如 "percent"


@dataclass(frozen=True)
class ColumnMetadata:
    name: str                  # dbt schema 定義名稱
    physical_name: str         # 對應實體 CSV/DuckDB 表頭名稱（解決大小寫差異）
    description: str
    physical_type: str | None = None  # 例如 "VARCHAR", "BIGINT", "DOUBLE", "DATE"
    tests: tuple[str, ...] = ()
    dimension: DimensionDef | None = None
    metrics: tuple[MetricDef, ...] = ()
    restricted: bool = False   # 例如 hashed_email 等受限識別碼


@dataclass(frozen=True)
class ModelMetadata:
    name: str
    description: str
    source_path: Path | None
    columns: dict[str, ColumnMetadata]  # key 統一為 canonical lowercase
    undocumented_physical_columns: tuple[str, ...] = ()  # 記錄 CSV 多出但未入 dbt 的欄位


class MetadataLoader(Protocol):
    def load(self, dbt_schema_path: Path, data_root: Path | None = None) -> "MetadataRegistry":
        """載入 dbt v2 schema.yml 並與實體資料表頭對帳（不修改任何來源檔）。"""
        ...


class MetadataRegistry(Protocol):
    def list_models(self, include_restricted: bool = False) -> list[ModelMetadata]: ...
    def get_model(self, model_name: str) -> ModelMetadata | None: ...
    def resolve_column(self, model_name: str, column_name: str) -> ColumnMetadata | None: ...
    def get_metric(self, metric_name: str, model_name: str | None = None) -> MetricDef | None: ...
    def search_schema(self, keywords: list[str], top_k: int = 5) -> list[ModelMetadata]: ...
```

### 4.2 Business Context Loader & Registry

- **職責**：
  - 載入 `metadata/business_context/` 下的四類 YAML 檔案（`business_goals.yaml`、`kpi_definitions.yaml`、`business_rules.yaml`、`analysis_guidelines.yaml`）。
  - **啟動交叉驗證**：向 `MetadataRegistry` 核對商業脈絡中所引用的 `relevant_models`、`referenced_columns` 與 `dbt_metrics` 是否真實存在，防止商業文件與技術 Schema 脫節。
  - 若初始化初期尚無商業脈絡檔案（或部分檔案為空），應優雅降級為空集合（Graceful Fallback），不阻斷純技術 Metadata 查詢測試。

```python
@dataclass(frozen=True)
class BusinessContextBundle:
    goals: tuple["BusinessGoal", ...] = ()
    kpis: tuple["KPIDefinition", ...] = ()
    rules: tuple["BusinessRule", ...] = ()
    guidelines: tuple["AnalysisGuideline", ...] = ()


class BusinessContextLoader(Protocol):
    def load(
        self, context_dir: Path, metadata_registry: MetadataRegistry
    ) -> "BusinessContextRegistry": ...


class BusinessContextRegistry(Protocol):
    def match_goals(self, intent: "UserIntent") -> list["BusinessGoal"]: ...
    def get_kpis_for_models(self, model_names: list[str]) -> list["KPIDefinition"]: ...
    def get_applicable_rules(self, model_names: list[str]) -> list["BusinessRule"]: ...
    def get_guidelines(self, scenario_tags: list[str]) -> list["AnalysisGuideline"]: ...
```

*(四類商業物件的詳細欄位與 YAML Schema 見 `docs/architecture/business_context_design.md`。)*

### 4.3 LLM Provider Interface (Provider-Agnostic & Zero Initial API Dependency)

- **職責**：
  - 隔離所有自然語言生成與結構化推理（Structured Output）請求，使 `Agent Core` 完全不依賴 OpenAI、Anthropic 或任何特定 SDK。
  - 初期開發階段提供兩種零外部 API 相依的實作：
    1. `FixtureLLMProvider`：依據測試案例 ID 或問題雜湊回傳預先錄製的結構化物件，供單元測試、整合測試與 CLI 展示架構流程使用。
    2. `RuleBasedFallbackProvider`（選配）：針對基本 Schema 瀏覽與標準指標查詢提供確定性模板映射，驗證端到端管線。

```python
from typing import TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class LLMMessage:
    role: Literal["system", "user", "assistant"]
    content: str


class LLMProvider(Protocol):
    @property
    def provider_name(self) -> str: ...

    def generate_structured(
        self,
        messages: list[LLMMessage],
        response_schema: type[T],
        temperature: float = 0.0,
    ) -> T:
        """要求提供者回傳符合指定 Schema (Pydantic/Dataclass) 的結構化物件。"""
        ...

    def generate_text(
        self,
        messages: list[LLMMessage],
        temperature: float = 0.0,
    ) -> str: ...
```

### 4.4 Agent Core Components

`Agent Core` 由 `AgentOrchestrator` 串聯五個專職分析元件，每個元件輸入與輸出皆為明確定義的結構化資料物件，方便單獨對任一環節進行單元測試：

- **`IntentAnalyzer`**：將自然語言提問轉為 `UserIntent`（分析類型、目標主題詞、時間範圍描述、是否要求視覺化、是否模糊需追問）。
- **`ContextRetriever`**：聚合 `BusinessContextRegistry` 與 `MetadataRegistry` 的檢索結果為 `RetrievedContext`，裁剪無關資料表以節省 Context 並降低幻覺風險。
- **`AnalysisPlanner`**：決定分析是否可行（`is_answerable`）。若不可行（例如資料集缺乏每日訂單明細），回傳原因與替代建議；若可行，產出 `AnalysisPlan`（選用 Models、JOIN 鍵、維度、指標、必套用之 `BusinessRule` IDs）。
- **`SQLGenerator`**：將 `AnalysisPlan` 轉換為目標資料庫方言（預設 `duckdb`）的 `SQLCandidate`，並記錄所使用的欄位與指標清單。
- **`ResultInterpreter`**：接收執行後的 `QueryResult`，對照商業規則與單位格式，產出 `AnalysisInterpretation`（核心結論、條列商業洞察、資料限制提醒、以及選配的 `ChartSpec`）。
- **`AgentOrchestrator`**：管理上述 11 步狀態轉換、SQL 驗證失敗時的有限次修正重試（例如最多 1 次自我修正），並組裝最終 `AgentResponse`（包含完整執行軌跡 `ExecutionTrace` 供 CLI 檢視與除錯）。

```python
@dataclass(frozen=True)
class AnalysisRequest:
    question: str
    template_name: str = "default"
    chart_overrides: dict[str, object] = field(default_factory=dict)
    render_html: bool = True
    max_rows: int = 1000


@dataclass(frozen=True)
class UserIntent:
    raw_question: str
    category: Literal[
        "kpi_summary",
        "segment_comparison",
        "cohort_analysis",
        "entity_ranking",
        "diagnostic_attribution",
        "metadata_exploration",
        "unsupported_or_ambiguous",
    ]
    keywords: tuple[str, ...]
    time_scope: str | None = None
    wants_visualization: bool | None = None
    clarification_needed: str | None = None


@dataclass(frozen=True)
class AnalysisPlan:
    is_answerable: bool
    unanswerable_reason: str | None
    target_models: tuple[str, ...]
    dimensions: tuple[str, ...]
    metrics_or_aggregates: tuple[str, ...]
    filters: tuple[str, ...]
    applied_rule_ids: tuple[str, ...]
    expected_grain: str
    recommend_visualization: bool


@dataclass(frozen=True)
class AgentResponse:
    request: AnalysisRequest
    intent: UserIntent
    plan: AnalysisPlan | None
    validated_sql: str | None
    query_result: "QueryResult | None"
    answer_markdown: str
    insights: tuple[str, ...]
    caveats: tuple[str, ...]
    chart_spec: "ChartSpec | None" = None
    rendered_html_path: Path | None = None
```

### 4.5 SQL Validator & Database Adapter

#### SQL Validator（安全護欄核心）

- **職責**：在任何 SQL 送入 `DatabaseAdapter` 前進行靜態語法樹（AST）層級驗證：
  1. **唯讀強制**：僅接受單一 `SELECT`（含 `WITH` CTE），拒絕多陳述式（`;` 分隔）與任何寫入/系統管理指令（`INSERT`, `UPDATE`, `DELETE`, `CREATE`, `DROP`, `COPY`, `EXPORT`, `ATTACH`, `INSTALL`, `LOAD`, `PRAGMA`, `SET`）。
  2. **外部檔案存取阻斷**：禁止生成的 SQL 直接呼叫 `read_csv`, `read_csv_auto`, `read_parquet`, `read_json` 等表值函式繞過註冊表。
  3. **Model & Column 白名單驗證**：解析所有被引用的資料表（排除 CTE 別名後）與欄位，必須存在於 `MetadataRegistry` 註冊模型中。
  4. **敏感欄位防護**：拒絕直接投影或匯出標記為 `restricted=True` 的欄位（如 `mart_lookalike_hashed_email.hashed_email`）。
  5. **筆數保護**：對未含 `LIMIT` 的明細查詢自動附加或強制檢查 `LIMIT <= max_rows`。

```python
@dataclass(frozen=True)
class SQLValidationResult:
    is_valid: bool
    sanitized_sql: str | None
    referenced_models: tuple[str, ...] = ()
    referenced_columns: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


class SQLValidator(Protocol):
    def validate(self, sql: str, max_rows: int = 1000) -> SQLValidationResult: ...
```

#### Database Adapter & DuckDB Implementation

- **職責**：
  - 提供與底層資料庫引擎無關的唯讀查詢介面 `DatabaseAdapter`。
  - `DuckDBAdapter`：啟動時使用記憶體連線（`:memory:`），將已註冊的 Gold Layer CSV（包含 `data/3_marts/*.csv` 與子目錄檔案，依安全政策決定是否載入受限表）以唯讀 View 或記憶體 Table 形式掛載（**絕不寫入或更動原始 CSV，亦不在專案目錄隨意產生殘留 `.duckdb` 檔案**）。

```python
@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    column_types: tuple[str, ...]
    rows: tuple[tuple[object, ...], ...]
    row_count: int
    truncated: bool
    execution_time_ms: float


class DatabaseAdapter(Protocol):
    @property
    def dialect(self) -> str: ...

    def register_models(self, models: list[ModelMetadata]) -> None: ...
    def execute_query(self, validated_sql: str, timeout_seconds: float = 10.0) -> QueryResult: ...
    def introspect_table(self, table_name: str) -> list[tuple[str, str]]: ...
    def close(self) -> None: ...
```

### 4.6 Visualization Engine

為確保商業分析邏輯與 HTML 呈現徹底分離，視覺化層嚴格拆分為四個獨立層次：

1. **Query Result Data（查詢結果資料）**：來自 `DatabaseAdapter` 的純結構化表格 `QueryResult`，由渲染器注入前端 JSON 資料區，避免 AI 逐筆複製資料列造成 Token 浪費與數值竄改。
2. **Chart Specification（`ChartSpec` 結構化圖表規格）**：AI（或規則規劃器）僅輸出宣告式的圖表映射規格（圖表類型、X/Y/分組欄位、標題、數值格式、方向），**絕不直接生成 HTML 或 JavaScript 字串**。
3. **Chart Overrides & Renderer（`HTMLRenderer`）**：
   - 先合併三層視覺設定優先序：`CLI 使用者覆寫參數` > `ChartSpec 建議設定` > `dbt Metadata 預設色碼（如 segment colors）與版型預設主題`。
   - 將 `QueryResult` + `ChartSpec` 轉換為標準 **Plotly.js** `data` 與 `layout` JSON 結構，並連同文字洞察、SQL 摘要與資料表預覽交給 **Jinja2** 渲染為獨立 HTML。
4. **Customizable Presentation Templates（可替換 HTML/CSS 版型）**：
   - `templates/default/`：平衡呈現互動圖表、商業洞察摘要、資料限制提醒與可折疊的 SQL / 資料明細表。
   - `templates/executive/`：高階主管簡報風格，強調頂部 KPI 摘要卡、關鍵決策建議與高對比品牌配色，預設收合技術細節。
   - `templates/minimal/`：極簡滿版圖表模式，適合快速檢視或嵌入其他報告。

```python
@dataclass(frozen=True)
class ChartSpec:
    chart_type: Literal["bar", "line", "scatter", "heatmap", "pie", "table_only"]
    title: str
    subtitle: str | None = None
    x_field: str | None = None
    y_fields: tuple[str, ...] = ()
    series_field: str | None = None  # 分組/多序列欄位（如 segment）
    orientation: Literal["v", "h"] = "v"
    x_label: str | None = None
    y_label: str | None = None
    y_format: Literal["number", "currency", "percent"] | None = None
    color_map: dict[str, str] = field(default_factory=dict)
    sort_by: Literal["x", "y_asc", "y_desc", "none"] = "none"


@dataclass(frozen=True)
class RenderContext:
    title: str
    question: str
    answer_markdown: str
    insights: tuple[str, ...]
    caveats: tuple[str, ...]
    validated_sql: str
    query_result: QueryResult
    plotly_payload_json: str
    generated_at_iso: str


class VisualizationEngine(Protocol):
    def apply_overrides(
        self, spec: ChartSpec, overrides: dict[str, object]
    ) -> ChartSpec: ...

    def render_html(
        self,
        spec: ChartSpec,
        result: QueryResult,
        interpretation: AgentResponse,
        template_name: str = "default",
        output_path: Path | None = None,
    ) -> Path: ...
```

### 4.7 CLI Interface

初期使用者介面為終端機 CLI，設計上確保**無須串接真實 LLM API 即可獨立驗證完整架構**：

- **核心指令規劃**：
  - `analyst ask "<question>"`：執行完整 11 步分析流程，於終端機輸出結構化洞察與表格摘要，並在需要時產出互動式 HTML 圖表。
    - 支援參數：`--template [default|executive|minimal]`、`--chart-type [bar|line|heatmap|...]`、`--orientation [v|h]`、`--color-palette <name>`、`--output <path.html>`、`--provider [mock|fixture|...]`、`--show-sql`、`--show-plan`。
  - `analyst inspect-metadata`：列出已載入的 dbt Models、欄位、Dimensions、展開後的 Metrics 以及與實體 CSV 的對帳狀態（驗證 Metadata Layer）。
  - `analyst validate-context`：驗證 `metadata/business_context/*.yaml` 的 Schema 語法與對 dbt Models 的引用完整性（驗證 Business Context Layer）。

---

## 5. Proposed Repository & Package Layout

在進入實作階段時，建議採用標準 Python `src/` 佈局與 `pyproject.toml`，確保職責邊界清晰且完全不干擾現有 `data/`、`metadata/` 與 `archive/`：

```text
Ecommerce-Customer-Intelligence-AI-Agent/
├── pyproject.toml                        # Python 專案設定、相依套件與 Ruff / Pytest 規範
├── data/
│   └── 3_marts/                          # [現有唯讀] 15 張 Gold Layer CSV
├── metadata/
│   ├── dbt/
│   │   └── schema.yml                    # [現有唯讀] 技術 Metadata 唯一真實來源
│   └── business_context/                 # [規劃新增] 商業脈絡定義層
│       ├── business_goals.yaml
│       ├── kpi_definitions.yaml
│       ├── business_rules.yaml
│       └── analysis_guidelines.yaml
├── templates/                            # [規劃新增] Jinja2 + CSS 可替換視覺化版型
│   ├── base/
│   ├── default/
│   ├── executive/
│   └── minimal/
├── src/
│   └── analyst_agent/
│       ├── cli/                          # CLI 入口與參數解析
│       ├── core/                         # Orchestrator, Intent, Planner, SQLGen, Interpreter
│       ├── metadata/                     # dbt YAML Loader, Metric Resolver & Registry
│       ├── context/                      # Business Context Loader, Schemas & Retriever
│       ├── llm/                          # LLMProvider Protocol, Fixture/Mock Providers
│       ├── sql/                          # AST SQLValidator & Dialect Rules
│       ├── db/                           # DatabaseAdapter Protocol & DuckDBAdapter
│       └── viz/                          # ChartSpec, Plotly Builder & Jinja2 HTMLRenderer
├── tests/
│   ├── unit/                             # 各元件獨立單元測試
│   ├── integration/                      # DuckDB + Real dbt YAML + Mock LLM 端到端測試
│   └── fixtures/                         # 確定性測試案例與預期輸出
└── docs/
    ├── legacy_project_reference.md
    ├── project_archive_report.md
    └── architecture/                     # 本次初始化建立之架構設計文件群
```
