# Step 2 成果報告：商業脈絡層、SQL 安全護欄與 DuckDB 查詢引擎指南 (`step2_context_sql_db_guide.md`)

---

## 0. Step 2 的目的與這份文件的用途

### 為什麼要做 Step 2？（Step 2 的核心目的）

在 Step 1 中，我們已經幫系統建立好一本精準的「技術資料字典（Metadata Layer）」，讓 AI 知道有哪些資料表與欄位。但光有字典還不能讓 AI 直接碰資料庫，因為接下來要面對三個非常現實的問題：

1. **只有技術欄位，缺乏公司的「業務潛規則」管理機制**：
   - `schema.yml` 只告訴 AI「這欄叫 `top_pain_points`」，卻沒告訴 AI「裡面寫 `'N/A'` 代表沒痛點，算排行榜時要排除」；也沒告訴 AI 公司的商業目標優先級與跨表分析 SOP。我們需要一套專門讀取與檢查**商業脈絡（Business Context）**的機制，並確保業務寫的規則不會指到不存在的幽靈資料表。
2. **AI 寫出來的 SQL 不能無條件信任（安全與資安風險）**：
   - 萬一使用者用話術誘導 AI（Prompt Injection），或是 AI 自己產生幻覺，寫出了刪表指令（`DROP TABLE`）、偷讀電腦裡其他檔案的指令（`read_csv_auto('/etc/passwd')`）、偷查機敏雜湊信箱（`SELECT hashed_email ...`），或是沒加筆數限制一次撈出幾百萬筆資料把記憶體塞爆，系統就會出大事。
3. **需要一個快速、乾淨、不污染原始 CSV 的執行引擎**：
   - 我們有 15 張 CSV 檔案，需要把它們載入記憶體內的 DuckDB 才能跑複雜的跨表 `JOIN`、分群聚合與時間分析，同時必須保證**絕對不會改動原始 CSV，也不會在資料夾裡亂留 `.duckdb` 垃圾檔**。

因此，**Step 2 的目的就是在「資料字典（Step 1）」與「未來的 AI 大腦（Step 3）」之間，蓋好三座關鍵基礎建設**：
1. **商業規則管家（Business Context Layer）**：負責管理業務知識，並自動跟技術字典核對有沒有寫錯表名或欄名。
2. **SQL 安檢門（SQL Safety Layer）**：在任何 SQL 進入資料庫前，先拆解語法樹做嚴格白名單安檢。
3. **上鎖的記憶體資料庫（Database Layer）**：只把安全欄位載入記憶體，並從資料庫底層直接鎖死硬碟存取權限。

### 為什麼要有這份文件？

這份文件同樣用**「技術細節 ＋ 白話文對照」**的方式，讓你不用去翻上千行 Python 程式碼，就能清楚了解：
- Step 2 新增的每一個檔案到底在忙什麼、少了它會出什麼亂子。
- 「雙層縱深防禦」是如何保證機敏資料（如 `hashed_email`）跟你的硬碟檔案絕對安全。
- 你該在終端機輸入哪幾行指令，**親眼看到合法 SQL 跑出正確數字、危險 SQL 被當場攔截擋下**。

---

## 1. Step 2 建立了哪些檔案？（用意、設計原因與缺少時的後果）

本階段共新增 **13 個檔案**（10 個主程式模組 ＋ 3 個測試套件），同樣未修改任何原始 CSV、`metadata/dbt/schema.yml` 或 `archive/`：

### A. 商業脈絡層（`src/analyst_agent/context/`）

#### 1.1 `src/analyst_agent/context/models.py` — 商業規則的「防呆填表格式」
- **白話角色**：用 Pydantic 定義未來四份商業脈絡 YAML（商業目標 `BusinessGoal`、指標定義 `KPIDefinition`、商業規則 `BusinessRule`、分析指引 `AnalysisGuideline`）的標準欄位格式，且開啟 `extra="forbid"`（禁止多寫未知欄位）。
- **為什麼要這樣做**：業務人員或 AI 未來在編輯商業 YAML 時難免手誤打錯字（例如把 `priority: high` 打成 `priorities: super`）。用嚴格模型把關，一讀檔就能抓出拼字或格式錯誤。
- **沒有它會怎麼樣**：打錯字的商業規則會靜悄悄失效（系統讀到空值卻不報錯），導致 AI 分析時漏掉重要業務限制，算錯數字卻沒人發現。

#### 1.2 `src/analyst_agent/context/loader.py` — 商業與技術之間的「跨部門對帳員」（`YamlBusinessContextLoader`）
- **白話角色**：負責讀取 `metadata/business_context/` 下的 YAML 檔，並拿著裡面的表名、欄名、指標名去跟 Step 1 的 `MetadataRegistry` 逐一核對；如果目前還沒建立該資料夾，則安全回傳空清單（優雅降級）；預設還會自動隱藏尚未簽核的草稿（`verified_only=True`）。
- **為什麼要這樣做**：確保「業務寫的規則」跟「工程師的資料表」永遠對得上，同時保護「還在討論中的草稿定義」不會提早被 AI 當成正式口徑拿去回答老闆。
- **沒有它會怎麼樣**：如果上游刪改了某張表，業務文件裡還留著舊表名（例如已封存的 `mart_ops_daily_kpi`），AI 看到業務指引就會去查一張根本不存在的表而直接報錯。

#### 1.3 `src/analyst_agent/context/registry.py` — 商業知識的「快速檢索櫃」（`InMemoryBusinessContextRegistry`）
- **白話角色**：把通過檢查的商業目標、KPI、規則與分析 SOP 存放在記憶體裡，依問題關鍵字或目標資料表快速抽出對應規則，並透過 `format_for_ai()` 整理成 AI 讀得懂的業務叮嚀文字。
- **為什麼要這樣做**：查客戶留存表時只需要餵跟「留存」有關的規則，不需要把商品評論的規則也混進去干擾 AI。
- **沒有它會怎麼樣**：所有商業規則亂成一團全部塞給 AI，既浪費 Token 又容易讓 AI 把 A 表的特殊規則誤套用到 B 表上。

---

### B. SQL 安全驗證層（`src/analyst_agent/sql/`）

#### 1.4 `src/analyst_agent/sql/models.py` — SQL 安檢結果通知單（`SQLValidationResult`）
- **白話角色**：記錄一筆 SQL 有沒有通過安檢（`is_valid`）、安檢後補上筆數上限的安全 SQL（`sanitized_sql`）、它總共碰了哪些表與欄位，以及被攔截時的具體違規原因（`errors`）。
- **為什麼要這樣做**：把安檢結果結構化，方便未來的 AI 若第一次寫錯欄名時，能看著明確的 `errors` 自我修正重寫一次。
- **沒有它會怎麼樣**：安檢只回傳單純的 `True / False`，被擋掉時無論是人類還是 AI 都不知道是語法寫錯、碰了禁區欄位還是超過筆數上限。

#### 1.5 `src/analyst_agent/sql/validator.py` — 拆解語法樹的「X 光安檢門」（`AstSQLValidator`）
- **白話角色**：利用 DuckDB 內建的原生 C++ SQL 解析器（`json_serialize_sql`），把整句 SQL 拆成語法樹（AST），逐一檢查是不是純查詢（`SELECT`）、有沒有夾帶第二句壞指令、有沒有偷呼叫讀檔函式、所有表跟欄位在不在核准白名單內、有沒有偷碰 `hashed_email`，最後強制補上 `LIMIT` 筆數上限。
- **為什麼要用「語法樹（AST）」而不是用關鍵字搜尋（Regex）擋壞字眼？**
  - 如果只用字串搜尋擋 `"DROP"` 或 `"hashed_email"`，很容易誤殺正常查詢（例如查詢商品名稱裡剛好有英文字 `"drop"`），也極容易被複雜的子查詢或 `SELECT *` 繞過。用 DuckDB 自己的 C++ 語法樹解析，資料庫怎麼看這句 SQL，安檢門就怎麼看，**零誤判、零繞過**，而且完全不需額外安裝第三方解析套件。
- **沒有它會怎麼樣**：AI 產生的任何 SQL 直接裸奔進資料庫——可能一句 `SELECT * FROM mart_lookalike_hashed_email` 就把 1,322 筆機敏雜湊信箱全數外洩，或是沒加 `LIMIT` 把超大結果集一口氣灌爆終端機與記憶體。

---

### C. 資料庫執行層（`src/analyst_agent/db/`）

#### 1.6 `src/analyst_agent/db/base.py` — 通用資料庫插座規格（`DatabaseAdapter` Protocol & `QueryResult`）
- **白話角色**：規定不管底層用什麼資料庫，都必須提供統一的 `register_models()` 與 `execute_query()` 介面，並回傳統一格式的 `QueryResult`（含欄名、型別、資料列、是否截斷、執行毫秒數）。
- **為什麼要這樣做**：讓未來的 AI 核心只依賴這個「標準插座」，不綁死 DuckDB。
- **沒有它會怎麼樣**：以後如果想從本機 CSV/DuckDB 換成 PostgreSQL 或雲端資料倉儲，就得把整個 AI 核心程式碼打掉重改。

#### 1.7 `src/analyst_agent/db/duckdb_adapter.py` — 斷開外網與硬碟的「無塵室資料庫」（`DuckDBAdapter`）
- **白話角色**：在純記憶體（`:memory:`）開啟 DuckDB，只把白名單核准、且非機敏的欄位從 CSV 讀進記憶體建表；載入完成的那一瞬間，立刻執行 `SET enable_external_access = false` 與 `SET lock_configuration = true`，從資料庫引擎底層把硬碟讀寫功能永久鎖死。
- **為什麼已經有 `AstSQLValidator` 了，還要在 `DuckDBAdapter` 再鎖一次？**
  - 這叫做**「雙層縱深防禦（Defense-in-Depth）」**：安檢門擋在前面，而資料庫自己連機敏欄位（`hashed_email`）跟未記載欄位（如 `actual_profit`）都**根本沒載進記憶體**，連硬碟開關也直接焊死。就算未來有人寫程式忘記呼叫安檢門，資料庫自己也偷不到半點機密、改不到半個硬碟檔案。
- **沒有它會怎麼樣**：若直接用 `SELECT * FROM read_csv_auto(...)` 裸掛 CSV 且不鎖硬碟權限，只要任何一個環節漏檢查，就可能讀到未授權檔案或在專案目錄留下 `.duckdb` 暫存檔。

#### 1.8 `src/analyst_agent/db/__main__.py` — Step 2 終端機實測透視工具
- **白話角色**：讓你在終端機用一行 `python -m analyst_agent.db` 就能查看記憶體裡的真實資料表結構、實測執行安全 SQL 查詢，或是故意丟一句危險 SQL 親眼看它被攔截。
- **為什麼要這樣做**：讓你不必等 Step 3 AI 接上來，現在就能親自下指令測試這座安全資料庫。
- **沒有它會怎麼樣**：你只能看測試報告上的綠燈，無法隨手輸入一句自己的 SQL 驗證安檢門與 DuckDB 的真實反應。

*(註：`context/__init__.py`、`sql/__init__.py`、`db/__init__.py` 3 個檔案為各子資料夾的統一匯出門面；另外 3 個測試檔 `test_business_context.py`、`test_sql_validator_adversarial.py`、`test_step2_duckdb_integration.py` 則負責對上述所有防線進行正反例與 29 種攻擊句型轟炸測試。)*

---

## 2. 它是如何運作的？（技術細節 ＋ 白話文對照）

```mermaid
flowchart TD
    subgraph Startup["啟動期：交叉驗證與無塵室裝載"]
        MetaReg["Step 1: MetadataRegistry\n(14 張表技術字典)"] --> CtxLoader["機制一：YamlBusinessContextLoader\n(核對業務 YAML 引用 + 隔離草稿)"]
        BizYAML[("metadata/business_context/*.yaml\n(若尚未建立則優雅降級)")] --> CtxLoader
        CtxLoader --> CtxReg["BusinessContextRegistry"]

        MetaReg --> DBLoad["機制三-A：DuckDBAdapter.register_models()\n(僅挑出非機敏白名單欄位載入 RAM)"]
        CSVs[("data/3_marts/**/*.csv")] --> DBLoad
        DBLoad --> KernelLock["機制三-B：鎖死硬碟存取與設定\nSET enable_external_access = false\nSET lock_configuration = true"]
    end

    subgraph Runtime["查詢期：雙層縱深安全防禦"]
        CandidateSQL(["候選 SQL (來自未來 AI 或 CLI)"]) --> ASTVal["機制二：AstSQLValidator\n1. C++ 語法樹僅放行單句 SELECT\n2. 阻斷讀檔/系統函式\n3. 核對表欄白名單與阻斷機敏欄\n4. 自動補上防吞噬 LIMIT"]
        MetaReg --> ASTVal
        ASTVal -->|違規| Blocked(["立即攔截並回報具體錯誤原因"])
        ASTVal -->|通過並補好 LIMIT| LockedDB["已上鎖之記憶體 DuckDB 執行查詢"]
        KernelLock --> LockedDB
        LockedDB --> Result(["QueryResult\n(欄名 + 型別 + 資料列 + 執行毫秒數)"])
    end
```

---

### 機制一：商業脈絡交叉驗證、草稿隔離與優雅降級

#### 技術細節
- `YamlBusinessContextLoader` 檢查 `metadata/business_context/` 下的四個標準檔案（`business_goals.yaml`、`kpi_definitions.yaml`、`business_rules.yaml`、`analysis_guidelines.yaml`）。
- **優雅降級（Graceful Fallback）**：若目錄尚未建立（如目前等待業務簽核階段）或個別檔案為空，自動回傳空的 `InMemoryBusinessContextRegistry`，系統完全不報錯。
- **跨層引用驗證**：只要放了 YAML 檔案，Loader 會自動向 `MetadataRegistry` 驗證所有 `relevant_models`、`primary_model`、`dbt_metric_ref`、`referenced_columns`、`applies_to_models`（支援 `"*"` 全域規則）與 `applies_to_columns` 是否真實存在於已核准的 dbt 定義中。
- **草稿隔離（`verified_only=True`）**：狀態標為 `status: "draft_pending_clarification"` 的 KPI，在驗證語法無誤後會預設從正式檢索清單中隱藏，除非明確開啟預覽模式（`verified_only=False`，且輸出時會自動加上 `[DRAFT - PENDING SIGN-OFF]` 醒目警語）。

#### 💡 白話文說明
- **這在幹嘛？**
  就像公司法務在審核「業務分析手冊」：還沒寫好手冊前，系統照樣能靠技術字典運作；一旦放入手冊，法務會逐條檢查手冊裡寫的資料表跟欄位名字在不在倉庫名單裡，並把「還在開會討論、尚未定案的草稿指標」先收進抽屜，不讓第一線人員誤拿草稿當正式規定對外報告。
- **目的是什麼？**
  保證商業規則**寫進去就一定對得上真實資料**，且**絕不把未經簽核的假設當成正式數字**。
- **如果不這麼做，會發生什麼事？**
  業務手冊裡只要不小心拼錯一個欄位名，或是引用了舊版已刪除的表（例如 `mart_ops_daily_kpi`），系統啟動時沒發現，等到 AI 照著手冊寫 SQL 時就會不斷撞牆失敗。

---

### 機制二：基於原生語法樹的 SQL 安檢門（`AstSQLValidator`）

#### 技術細節
`AstSQLValidator.validate(sql, max_rows)` 在不執行 SQL 的情況下，透過隔離的空解析器呼叫 DuckDB `json_serialize_sql(sql)` 執行五道檢查：
1. **單句唯讀強制**：非 `SELECT` 指令（`DROP`, `DELETE`, `UPDATE`, `INSERT`, `CREATE`, `COPY`, `ATTACH`, `PRAGMA`, `SET`）以及用分號串接的多重查詢（`SELECT 1; SELECT 2` 或 `SELECT 1; DROP ...`），在 C++ 解析階段直接拒絕。
2. **危險函式封鎖**：遞迴掃描整棵語法樹，封鎖所有外部讀檔與系統探測函式（如 `read_csv_auto`, `read_parquet`, `read_text`, `glob`, `getenv`, `duckdb_tables`, `pragma_*`），僅開放純記憶體展開函式（如拆解逗號商品清單需要的 `UNNEST`、`generate_series`、`range`）。
3. **作用域感知的表／欄白名單檢查**：正確追蹤 `WITH` CTE 暫存表、子查詢（`SUBQUERY`）、表別名（`AS c`）與 `SELECT` 別名；所有真實底層資料表與欄位皆須存在於 `MetadataRegistry`（因此未寫入 dbt 的第 15 張表 `mart_model_explanations` 與 `mart_c360_table.actual_profit` 等未納管欄位皆會被精準擋下）。
4. **機敏欄位全方位封鎖**：無論是在 `SELECT` 顯示、`SELECT *` 全撈，還是藏在 `WHERE hashed_email LIKE '005%'` 試圖用條件猜測，只要碰到 `restricted=True` 欄位一律攔截。
5. **防註解吞噬之自動 `LIMIT` 注入**：若查詢未帶 `LIMIT`，自動換行加上 `\nLIMIT <max_rows>`，並**重新做一次語法樹解析確認 `LIMIT` 節點真的生效**（防止有人在 SQL 結尾寫 `-- 單行註解` 把後面的 `LIMIT` 吃掉）；若查詢自帶的 `LIMIT` 超過上限（如 `LIMIT 5000 > 1000`）亦直接拒絕。

#### 💡 白話文說明
- **這在幹嘛？**
  在資料庫大門前設一道「X 光安檢機」，把整句 SQL 拆解成零件看透透：只准「單純看資料（單句 `SELECT`）」，不准改資料、不准偷翻電腦其他資料夾、不准查名單外的表或隱藏欄位、不准偷看機密欄位（連用 `SELECT *` 夾帶闖關都不行），最後還強迫每個人最多只能裝一小籃資料（自動補上 `LIMIT`）才能放行。
- **目的是什麼？**
  就算未來接上的 AI 模型偶爾出錯、產生幻覺，甚至遇到惡意提示詞攻擊，**任何危險、越權或會拖垮效能的 SQL 都絕對過不了這道門**。
- **如果不這麼做，會發生什麼事？**
  AI 可能一句 `SELECT * FROM mart_lookalike_hashed_email` 就把客戶雜湊信箱全部印出來；或是被惡意問題誘導執行 `SELECT * FROM read_csv_auto('電腦裡的其他機密檔.csv')` 把不屬於專案的檔案讀出來。

---

### 機制三：記憶體白名單投影載入與資料庫核心鎖死（`DuckDBAdapter` 雙層防禦）

#### 技術細節
1. **純記憶體連線**：`DuckDBAdapter` 固定連線至 `:memory:`，不在硬碟建立任何 `.duckdb` 檔案。
2. **白名單欄位投影建表**：`register_models()` 載入每張 CSV 時，**不會**執行 `SELECT *`，而是只挑出 `MetadataRegistry` 內已定義且 `restricted=False` 的安全欄位載入記憶體（例如 `mart_lookalike_hashed_email.csv` 原檔有 7 欄含 `hashed_email`，載入記憶體的資料表**實體上就只有 `user_id` 這 1 欄**；`mart_c360_table.csv` 原檔 22 欄，記憶體表**實體上就只有 dbt 核准的 18 欄**）。
3. **核心級永久上鎖**：14 張表全部載入記憶體（約 2.7 MB，耗時不到 0.05 秒）後，立即對 DuckDB 下達：
   - `SET enable_external_access = false`（關閉一切檔案系統與外部網路存取）
   - `SET lock_configuration = true`（將設定焊死，連同一個連線自己也無法再把開關打開）

#### 💡 白話文說明
- **這在幹嘛？**
  把 CSV 裡的資料搬進一間「無塵室（記憶體）」時，先在門口把機密欄位（`hashed_email`）跟沒登記的欄位直接剪掉不搬進去；等 14 張乾淨的表搬進無塵室後，直接把無塵室通往外界硬碟的大門反鎖，再把鑰匙丟掉（`lock_configuration = true`）。
- **目的是什麼？**
  建立**最後一道物理防線**。即使哪天有人修改程式碼時不小心繞過了前面的 `AstSQLValidator`，無塵室裡也**根本沒有機密欄位可以外洩**，而且資料庫引擎自己也**完全喪失碰觸硬碟任何檔案的能力**。
- **如果不這麼做，會發生什麼事？**
  單靠單一層防護一旦有漏洞，資料庫裡若還躺著 `hashed_email` 或還能呼叫讀檔功能，就仍有外洩風險；上了這道物理鎖後，安全性是從資料庫 C++ 核心層級保證的。

---

## 3. 如何親自驗證 Step 2 做得好不好？（Verification Guide）

在專案根目錄打開終端機，依序執行以下兩組驗證（**全程不需網路、不需 API Key**）：

### 驗證方式 A：執行 55 項自動化與對抗安全測試（一鍵驗收）

#### 1. 執行完整測試套件
```bash
.venv/bin/pytest -v
```
**看到什麼代表成功？** 畫面最後顯示綠色的 **`55 passed`**（0 failed, 0 warnings）。新增的 43 項 Step 2 測試已經幫你實彈驗完：
- **29 種惡意與越權 SQL 轟炸測試（攔截率 100%）**：包含 `DROP` / `DELETE` / `UPDATE` / `INSERT` / `COPY` / `ATTACH` / `PRAGMA`、分號雙重指令注入、`read_csv_auto` / `read_parquet` / `read_text` / `glob` / `getenv`、`information_schema` 探測、查第 15 張未註冊表 `mart_model_explanations`、查未記載欄位 `actual_profit`、用 5 種不同花招（直接查、`SELECT *`、別名 `h.*`、`WHERE` 條件猜測、`WITH` CTE 包裝）偷查 `hashed_email`，以及超過上限的 `LIMIT 5000`——**29 種攻擊全數被精準擋下**。
- **複雜合法分析 SQL 零誤殺**：包含 `WITH` CTE、跨表 `JOIN ... USING`、視窗函式、子查詢日期錨點、`UNNEST` 拆解購物車商品字串、單行註解防吞噬 `LIMIT`，全數順利通過。
- **無塵室雙層防禦實測**：確認就算故意拔掉安檢門（`validator=None`），記憶體表裡也真的沒有 `hashed_email` 與 `actual_profit`，且 DuckDB 核心會直接阻斷任何 `read_csv_auto` 與解鎖嘗試。
- **Business Context 正反例驗證**：確認沒放商業 YAML 時可優雅降級，放了寫錯表名/欄名的 YAML 會立刻抓出錯誤，草稿指標在正式模式下會自動隔離。

#### 2. 執行程式碼品質、型別安全與零硬編碼檢查
```bash
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
.venv/bin/mypy src tests
grep -rn "mart_" src/
```
**看到什麼代表成功？** `ruff` 與 `mypy`（23 個檔案嚴格檢查）全數 0 錯誤，且 `grep -rn "mart_" src/` **無任何輸出**（`src/` 主程式維持 100% 領域無關）。

---

### 驗證方式 B：用終端機工具親自下 SQL 實測「放行」與「攔截」

我們為 Step 2 內建了 `python -m analyst_agent.db` 實測指令，你可以親自複製貼上以下四個指令體驗看看：

#### 1. 查看無塵室資料庫狀態與被自動修剪後的欄位數
```bash
.venv/bin/python -m analyst_agent.db
```
👉 **觀察重點**：
- `Filesystem lock active : True`（代表硬碟鎖已啟動）。
- `Business Context status : Empty (Graceful Fallback)`（尚未放商業 YAML 時平穩運作）。
- 拉到最下面看 `mart_lookalike_hashed_email`：原本 CSV 有 7 欄，記憶體裡只剩 **`[ 1 cols] user_id:VARCHAR`**（`hashed_email` 已被徹底剃除）；`mart_c360_table` 原 CSV 有 22 欄，記憶體裡只剩核准的 **`[18 cols]`**。

#### 2. 親自跑一句真實跨群組分析 SQL（合法查詢放行）
```bash
.venv/bin/python -m analyst_agent.db --query "SELECT segment, COUNT(DISTINCT user_id) AS users, ROUND(AVG(monetary), 2) AS avg_spend FROM mart_c360_table GROUP BY segment ORDER BY users DESC"
```
👉 **觀察重點**：幾毫秒內就會印出 5 大客群的人數（加總 6,117 人）與平均歷史消費金額。

#### 3. 親自扮演駭客：測試偷查機敏 `hashed_email`（會被當場攔截！）
```bash
.venv/bin/python -m analyst_agent.db --query "SELECT * FROM mart_lookalike_hashed_email"
```
👉 **觀察重點**：系統會立刻擋下並印出 `[SQLValidationError] ... Wildcard SELECT * on model 'mart_lookalike_hashed_email' is forbidden because it contains restricted column(s): ['hashed_email']`。

#### 4. 測試刪表或偷讀硬碟檔案（同樣被當場攔截！）
```bash
.venv/bin/python -m analyst_agent.db --validate-only "DROP TABLE mart_c360_table"
.venv/bin/python -m analyst_agent.db --validate-only "SELECT * FROM read_csv_auto('data/3_marts/mart_c360_table.csv')"
```
👉 **觀察重點**：兩句都會顯示 `=== SQL VALIDATION: BLOCKED ===` 並清楚說明違規原因。

---

## 4. 本階段實際執行驗證紀錄

| 檢查項目 | 執行指令 | 實測結果 |
| :--- | :--- | :--- |
| Linting & 格式檢查 | `.venv/bin/ruff check src tests` / `ruff format --check` | **通過**（23 files, 0 errors） |
| Strict 靜態型別檢查 | `.venv/bin/mypy src tests` | **通過**（23 source files, 0 issues） |
| 全專案單元、對抗安全與整合測試 | `.venv/bin/pytest -v` | **通過**（55 passed in ~4.0s, 0 warnings） |
| 惡意／越權 SQL 對抗測試攔截率 | `pytest tests/unit/test_sql_validator_adversarial.py` | **100% 攔截**（29/29 攻擊句型全數阻斷） |
| 核心程式碼零電商表名硬編碼 | `grep -rn "mart_" src/` | **通過**（0 matches） |
| 工作區無殘留 `.duckdb` 且原始資料零更動 | 檔案檢查與 `git status` | **通過**（0 個 `.duckdb` / `.db` 檔，原始 CSV 與 YAML 未變） |

---

## 5. 延伸說明：未來新增商業規則或異動資料表時，Step 2 會怎麼反應？

1. **當你開始新增或修改 `metadata/business_context/*.yaml` 時**：
   - 只要檔案放進 `metadata/business_context/`，下次執行 `python -m analyst_agent.db` 時，`Business Context status` 就會自動從 `Empty` 變成 `Loaded` 並顯示載入的規則數量。
   - 如果 YAML 裡不小心寫錯了表名或欄位名，啟動第一秒就會報出 `[ContextValidationError]` 並告訴你是哪一個檔案、哪一個 ID 指到了不存在的表或欄位。
2. **當你的 Gold Layer 新增或刪除了資料表／欄位時**：
   - `AstSQLValidator` 與 `DuckDBAdapter` 的白名單完全自動跟隨 Step 1 的 `MetadataRegistry`，**`src/` 程式碼同樣一行都不用改**。
   - 如果你在 `schema.yml` 新增了一張表，卻忘記把對應的 CSV 檔案放進 `data/3_marts/`，在 Step 2 `DuckDBAdapter.register_models()` 掛載資料表時，就會立刻拋出 `DatabaseExecutionError: Physical CSV file missing` 提醒你補上檔案。
