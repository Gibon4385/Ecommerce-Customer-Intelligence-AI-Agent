# Step 1 成果報告：Metadata Layer 運作機制與驗證指南 (`step1_metadata_layer_guide.md`)

---

## 0. Step 1 的目的與這份文件的用途

### 為什麼要做 Step 1？（Step 1 的核心目的）

我們最終的目標是打造一個「能聽懂商業問題、自動寫 SQL 查資料並給出洞察」的 **AI 資料分析師**。但 AI 天生並不認識你公司的資料——它不知道你有哪 15 張 CSV 表、不知道欄位 `monetary` 或 `risk_flag` 代表什麼業務意義、不知道公司的「情緒風險率」公式怎麼算，更不知道哪些欄位（例如客戶信箱雜湊碼）屬於機密不能外流。

如果跳過 Step 1，直接把 1,100 多行的原始 `schema.yml` 或 CSV 丟給 AI 自己看，會立刻遇到四個大問題：
1. **說明書與實際檔案兜不攏**：YAML 說明書寫的欄位大小寫可能跟 CSV 不一樣，甚至 CSV 裡有說明書沒寫到的表或欄位，AI 照著寫 SQL 就會直接報錯或查到未授權資料。
2. **AI 看不懂自訂縮寫公式而自己瞎猜**：`schema.yml` 裡寫的是 `${at_risk_customers} / NULLIF(${total_customers}, 0)` 這種巢狀代號，不是真正的 SQL；如果讓 AI 自己猜公式，每次算出來的數字可能都不一樣，甚至發生「除以零」錯誤。
3. **機敏資料外洩風險**：像 `hashed_email` 這種敏感識別碼如果不先在字典層攔截隱藏，AI 就會把它當成一般欄位查出來顯示在報告上。
4. **資訊過載又綁死單一產業**：每次問一個小問題就把全部 14 張表、125 個欄位的原始 YAML 塞給 AI，既浪費 Token 又容易讓 AI 搞混；而且如果把電商表名寫死在程式裡，以後換一套資料整支程式就報廢了。

因此，**Step 1 的目的就是打造一位「資料字典管理員（Metadata Layer）」**：在 AI 開始工作前，先把 `schema.yml`（說明書）與 `data/3_marts/`（真實 CSV 倉庫）徹底核對一遍、把所有公式預先翻譯成標準 SQL、把機敏欄位鎖起來，最後整理成乾淨、精準的「AI 專用資料小抄」。

### 為什麼要有這份與相關設計文件？

寫這份文件（以及 `docs/architecture/` 下的架構設計文件），是為了讓你**不需要去硬啃幾百行 Python 程式碼**，就能用最直覺的方式掌握三件事：
1. **知其所以然**：明白每個程式檔案與機制「為什麼要存在」、「少掉它會出什麼亂子」。
2. **眼見為憑的驗收標準**：給你明確的終端機指令，讓你能在 1 分鐘內親眼看到「系統整理出來餵給 AI 的資料定義長什麼樣子」，確認地基完全正確後，再放心地進入下一步（Step 2 資料庫查詢與安全防護）。
3. **未來換資料時的維護依據**：以後如果要新增第 16 張資料表或換成別的領域資料，看這份文件就知道系統會如何讀取與檢查你的資料。

---

## 1. Step 1 建立了哪些檔案？（用意、設計原因與缺少時的後果）

在完全不修改任何原始 `data/3_marts/`、`metadata/dbt/schema.yml` 與 `archive/` 的前提下，Step 1 新增了 **8 個檔案**。以下逐一說明每一個檔案存在的理由：

### 1.1 `pyproject.toml` — 專案總設定與品質守門員
- **白話角色**：整座 Python 專案的「身分證與工程規章」，定義程式碼放在哪裡（`src/`）、測試去哪裡找（`tests/`）、需要哪些套件，以及程式碼排版與型別檢查標準。
- **為什麼要這樣做**：統一設定 `pytest`（測試）、`ruff`（語法與排版檢查）與 `mypy --strict`（嚴格型別檢查），並把封存區 `archive/` 排除在外，確保新舊程式碼完全隔離。
- **沒有它會怎麼樣**：每次跑測試都要手動設定複雜的 `PYTHONPATH` 環境變數，舊版 `archive/` 的程式碼會混進來干擾檢查，且團隊或 AI 寫出來的程式碼風格不一致、隱藏的型別錯誤無法在執行前被抓出來。

### 1.2 `src/analyst_agent/exceptions.py` — 專屬錯誤警報分類器
- **白話角色**：定義系統專用的錯誤類型（例如 `MetadataError` 代表「資料字典設定有錯」，未來 `SQLValidationError` 代表「AI 寫的 SQL 不安全」）。
- **為什麼要這樣做**：把「設定檔寫錯」、「商業規則衝突」、「SQL 違規」、「資料庫連線失敗」明確分類。
- **沒有它會怎麼樣**：程式出錯時只會吐出籠統的 Python 內建錯誤（如 `KeyError`、`ValueError`），你跟系統都分不清楚到底是「YAML 寫錯了」、「CSV 檔案不見了」還是「程式寫出 Bug」，後續 CLI 也無法給使用者清楚的中文/友善錯誤提示。

### 1.3 `src/analyst_agent/metadata/models.py` — 資料字典的「標準表格格式」（唯讀資料模型）
- **白話角色**：規定一張表（`ModelMetadata`）、一個欄位（`ColumnMetadata`）、一個分析維度（`DimensionDef`）、一個指標公式（`MetricDef`）以及對帳報告（`ReconciliationReport`）各自應該包含哪些固定欄位，並且設定為**建立後不可竄改（`frozen=True`）**。
- **為什麼要這樣做**：把原本鬆散、巢狀又容易拼錯字的 YAML 字典（`dict`），轉成欄位固定、有自動提示且唯讀的安全物件。
- **沒有它會怎麼樣**：後續所有模組（AI 檢索、SQL 產生器、安全檢查器）都得直接去翻找原始 YAML 的多層 `dict.get("config", {}).get("meta", {})`，不僅程式碼又臭又長、極易寫錯鍵名崩潰，更有可能在執行中途不小心改動到資料表定義，造成難以追查的 Bug。

### 1.4 `src/analyst_agent/metadata/loader.py` — 負責讀檔、翻譯公式與對帳的「安檢翻譯官」（`DbtMetadataLoader`）
- **白話角色**：只在系統啟動時工作一次——負責打開 `schema.yml`、去 `data/3_marts/` 核對每一張 CSV 的第一行表頭、把 `${...}` 縮寫翻譯成真正的 SQL 公式，檢查沒問題後打包成標準資料模型。
- **為什麼要這樣做**：把「讀取與檢查髒亂外部檔案」的複雜邏輯集中在同一個地方處理完畢（Fail-fast：一啟動就把錯抓出來）。
- **沒有它會怎麼樣**：壞掉的 YAML 設定、寫錯的循環公式，或是 YAML 與 CSV 對不起來的欄位，會一路混進系統深處，直到使用者問問題、AI 產生 SQL 丟進資料庫時才突然爆炸，這時要回頭找哪裡對不上會非常痛苦。

### 1.5 `src/analyst_agent/metadata/registry.py` — 給 AI 與系統隨時查閱的「圖書館目錄」（`InMemoryMetadataRegistry`）
- **白話角色**：存放 `loader.py` 整理好的所有資料表定義，提供快速查詢功能（查某張表、不分大小寫查某個欄位、用關鍵字搜相關表、匯出給 AI 看的乾淨文字說明）。
- **為什麼要把 `loader` 跟 `registry` 拆成兩個檔案？**
  - **「建檔」與「查閱」職責分離**：`loader` 專心處理「怎麼從 dbt YAML 讀進來」；`registry` 專心處理「AI 跟 SQL 檢查器怎麼快速查資料」。未來如果你不想用 dbt YAML，改從資料庫或其他 JSON 匯入，只要換掉 `loader`，後面的 `registry` 與整個 AI 核心**一行程式碼都不用改**。
- **沒有它會怎麼樣**：每次使用者問一個問題，系統都得重新去硬碟讀檔解析一次 YAML 與 CSV；而且沒有統一的 `format_for_ai()` 出口，很容易在某個地方忘記過濾機敏欄位（如 `hashed_email`），導致機密外洩。

### 1.6 `src/analyst_agent/metadata/__main__.py` — 讓你「親眼檢查」的終端機透視鏡
- **白話角色**：讓你在終端機輸入一行 `python -m analyst_agent.metadata`，就能把資料字典裡的統計、CSV 對帳差異、展開後的 SQL 公式，以及「AI 實際會看到的文字畫面」直接印在螢幕上。
- **為什麼要這樣做**：後端資料結構平常藏在記憶體裡看不見；有了這個小工具，人類開發者或業務人員隨時能抽查系統到底讀到了什麼。
- **沒有它會怎麼樣**：整個 Step 1 對你來說會像個黑盒子——雖然測試顯示綠燈，但你無法直觀看到「AI 到底被餵了什麼內容」，除錯與溝通成本會大幅增加。

### 1.7 `tests/unit/test_metadata_loader.py` — 跨領域與極端錯誤的「壓力測試場」
- **白話角色**：用虛構的「B2B SaaS 訂閱制公司假資料」以及各種「故意寫壞的 YAML（例如無限循環公式、漏欄位、重複檔名）」來測試系統。
- **為什麼要這樣做**：
  1. 證明我們的程式碼**真的沒有寫死任何電商邏輯**（換成 SaaS 資料一樣能跑）。
  2. 驗證各種「壞資料」都能被精準攔截——因為真實正常的 `schema.yml` 沒有寫錯，如果不自己造假錯資料來測，就永遠不知道防呆機制有沒有壞掉。
- **沒有它會怎麼樣**：你不小心在程式裡寫死了電商專有名詞也不自知；或者哪天有人改壞了 `schema.yml` 寫出死循環公式，系統就會直接卡死當機。

### 1.8 `tests/integration/test_real_dbt_metadata.py` — 真實電商 CSV 與 DuckDB 的「實彈演習」
- **白話角色**：直接拿專案裡真實的 `metadata/dbt/schema.yml` 與 `data/3_marts/` 15 張 CSV 來跑，並把翻譯出來的 **49 條 SQL 指標公式全部丟進 DuckDB 真實執行一遍**。
- **為什麼要這樣做**：光靠「字串長得像 SQL」還不夠，必須真的丟進 DuckDB 資料庫跑出正確數字（例如總客戶數 `6,117` 人、負評風險客戶 `475` 人），才能 100% 保證這些公式在真實環境下零語法錯誤。
- **沒有它會怎麼樣**：可能某條展開後的 SQL 括號少一邊或欄位大小寫在 DuckDB 裡跑不通，卻要等到 Step 3 接上 AI 後才發現查不出數據。

---

## 2. 它是如何運作的？（技術細節 ＋ 白話文對照）

```mermaid
flowchart LR
    YAML[("metadata/dbt/schema.yml\n(資料說明書)")] --> Loader["DbtMetadataLoader\n(安檢翻譯官)"]
    CSVs[("data/3_marts/**/*.csv\n(真實資料倉庫)")] --> Loader

    subgraph Step1["Step 1: Metadata Layer (純 Python, 零外部 BI 工具)"]
        Loader --> StepA["機制一：表頭對帳與大小寫校正"]
        StepA --> StepB["機制二：${...} 公式翻譯與補齊名稱"]
        StepB --> StepC["機制三：機敏與隱藏欄位上鎖"]
        StepC --> Registry["InMemoryMetadataRegistry\n(標準資料字典)"]
    end

    Registry --> Search["機制四：search_models()\n依問題挑出相關資料表"]
    Registry --> AIContext["機制三出口：format_for_ai()\n輸出乾淨安全的 AI 說明小抄"]
    Registry --> Lookup["resolve_column()\n供下一步 SQL 安全檢查器核對"]
```

---

### 機制一：與真實 CSV 表頭對帳與大小寫正規化（Reconciliation）

#### 技術細節
- `DbtMetadataLoader` 遞迴掃描 `data/3_marts/`（含子目錄 `marketing/`）所有 CSV 的**第一行表頭**（唯讀、不載入整份資料、不改原檔）。
- **大小寫自動對齊**：例如 `mart_product_affinity` 在 YAML 寫 `confidence_A_to_B`，但實體 CSV 表頭是全小寫 `confidence_a_to_b`。Loader 會將該欄位的 `physical_name` 校正為真實的 `confidence_a_to_b`，並在 `Registry` 建立不分大小寫索引。
- **白名單邊界控制**：
  - CSV 有、但 YAML 沒寫的第 15 張表（`mart_model_explanations.csv`）及多出的欄位（如 `mart_c360_table` 多出的 4 欄），會記錄在 `ReconciliationReport`，但**不放入可查詢白名單**。
  - YAML 有寫、但 CSV 實際缺漏的欄位，在預設嚴格模式下會直接拋出 `MetadataError` 中止啟動。

#### 💡 白話文說明
- **這在幹嘛？**
  就像餐廳開店前，拿「菜單（`schema.yml`）」去廚房跟「實際食材標籤（`CSV 表頭`）」逐一核對：名字大小寫對不上的先幫它統一；廚房裡有但還沒上菜單的私房菜先收好不對外開放；菜單上有寫但廚房根本沒這道菜的，立刻拉警報。
- **目的是什麼？**
  確保 AI 拿到的那份菜單，**100% 跟真實 CSV 檔案一模一樣、每一欄都真的查得到**，同時不讓未經整理的原始欄位隨便暴露出去。
- **如果不這麼做，會發生什麼事？**
  1. 後續檢查程式看到 AI 寫 `confidence_a_to_b`，拿去跟 YAML 的 `confidence_A_to_B` 比對時會誤判為「欄位不存在」而把合法查詢擋掉。
  2. `marketing/` 子目錄裡的檔案會因為沒遞迴掃描而找不到。
  3. 哪天上游匯出 CSV 少了一個欄位，系統啟動時渾然不覺，等到老闆問問題時才當場報錯。

---

### 機制二：純 Python 展開 `${...}` 指標公式與補齊名稱（Metric Resolution）

#### 技術細節
`schema.yml` 中的 49 個指標使用了 `${變數}` 模板語法。Loader 利用純 Python 正規表達式與深度優先搜尋（DFS）將其展開為**標準可執行 SQL**，並自動補齊缺漏的顯示標籤：
- **單欄聚合**：`type: sum`, `sql: "${monetary}"` → 展開為 `SUM(monetary)`
- **跨欄位條件聚合**（`at_risk_customers`）：
  - YAML：`type: count_distinct`, `sql: "CASE WHEN ${risk_flag} = 1 THEN ${user_id} END"`
  - 展開為：`COUNT(DISTINCT CASE WHEN risk_flag = 1 THEN user_id END)`
- **跨指標衍生比率**（`sentiment_risk_rate`）：
  - YAML：`type: number`, `sql: "${at_risk_customers} / NULLIF(${total_customers}, 0)"`
  - Loader 自動辨識這兩個變數是同表的其他指標，先遞迴展開它們，再加上括號保護運算優先順序：
  - 展開為：`(COUNT(DISTINCT CASE WHEN risk_flag = 1 THEN user_id END)) / NULLIF((COUNT(DISTINCT user_id)), 0)`
- **防呆攔截**：遇到不存在的 `${變數}`、死循環引用（A 用到 B、B 又用到 A）或非法巢狀聚合（例如 `AVG(SUM(...))`），載入時直接拋出 `MetadataError`。
- **補齊缺漏名稱**：YAML 中有 41 個指標沒寫 `label`（如 `avg_predicted_ltv`），系統自動轉為人類易讀的 `"Avg Predicted LTV"`（自動保留 `LTV`、`ARPU`、`RFM`、`EDM`、`ID` 大寫）。

#### 💡 白話文說明
- **這在幹嘛？**
  把說明書裡的「代號縮寫算式（例如：風險率 = `${風險人數}` ÷ `${總人數}`）」，預先一步步拆解、翻譯成資料庫真正看得懂的「完整標準 SQL 算式」，順便幫沒取好顯示名稱的 41 個指標補上整齊的英文標題。
- **目的是什麼？**
  **統一計算口徑，不讓 AI 自由發揮亂算數學。** 只要把展開好的標準 SQL 公式直接交給 AI，AI 查「情緒風險率」時就會乖乖照著經過驗證的公式（包含 `NULLIF(..., 0)` 防除以零保護）去查。
- **如果不這麼做，會發生什麼事？**
  1. 如果把沒展開的 `${at_risk_customers}` 直接放進 SQL 丟給 DuckDB，資料庫根本看不懂 `${...}`，會 **100% 語法錯誤崩潰**。
  2. 如果不給公式、讓 AI 自己看欄位猜怎麼算風險率，AI 今天可能用 `AVG(risk_flag)`（把 NULL 也忽略掉導致分母變小），明天可能忘記寫 `NULLIF` 導致分母為 0 時當機，同一個問題問兩次算出不同答案，失去商業分析的可信度。

---

### 機制三：機敏與隱藏欄位自動過濾（`restricted` / `hidden` 與 `format_for_ai`）

#### 技術細節
- Loader 預設會將常見機敏識別碼欄位（如 `hashed_email`、`email`、`phone` 等，可由參數自訂，或於 YAML 標註 `meta.restricted: true`）標記為 `restricted=True`。
- 同時保留 YAML 中原有的 `dimension.hidden: true` 標記（如 `mart_cart_abandonment_list.abandoned_product_ids`）。
- 當呼叫 `registry.format_for_ai()` 輸出給 AI 的 Schema 提示文字時，預設 `include_restricted=False` 且 `include_hidden=False`，這兩類欄位會被**徹底從 AI 的視野中移除**。

#### 💡 白話文說明
- **這在幹嘛？**
  在印製「給 AI 看的資料表小抄」時，自動把標記為「機密（如客戶雜湊信箱）」或「內部雜訊（隱藏欄位）」的那幾行塗黑拿掉，根本不讓 AI 知道有這些欄位存在。
- **目的是什麼？**
  從源頭做到**資安防護（不外洩個資/雜湊識別碼）**與**降噪（不讓內部過渡欄位干擾 AI 判斷）**。
- **如果不這麼做，會發生什麼事？**
  當使用者問「幫我列出高價值潛力種子客戶名單」，AI 看到表裡有 `hashed_email`，就會很熱心地執行 `SELECT user_id, hashed_email ...` 把上千筆受保護的客戶雜湊信箱直接印在終端機或 HTML 報表上，造成合規與資安事故；同時，這個 `restricted=True` 標記也是下一步（Step 2 `SQLValidator`）用來硬性阻斷違規 SQL 的核心依據。

---

### 機制四：依問題關鍵字快速挑出相關資料表（`search_models`）

#### 技術細節
- `InMemoryMetadataRegistry.search_models(keywords, top_k=5)` 會針對輸入的關鍵字，對每張表的「表名（權重最高）、表描述、欄位名、維度標籤、指標名稱與標籤（排除機敏欄位）」進行確定性計分排序，挑出最相關的前 N 張表。

#### 💡 白話文說明
- **這在幹嘛？**
  就像去圖書館找書時先查檢索台：使用者問跟 `churn`（流失）有關的問題時，先幫 AI 從 14 張表裡挑出最相關的 3～5 張表，只把這幾張表的詳細定義餵給 AI。
- **目的是什麼？**
  隨著未來資料表越來越多（例如從 14 張變成 80 張），不可能每次都把整間公司的資料表塞進 AI 對話框。先篩出相關表，能**大幅節省 AI Token 成本、加快回應速度，並降低 AI 選錯表的機率**。
- **如果不這麼做，會發生什麼事？**
  每次提問都要把全部 14 張表、125 個欄位的長篇說明整包丟給 AI，不僅每次呼叫都燒掉大量不必要的 Token，AI 也更容易在名稱相似的不同表之間張冠李戴（例如把商品健康表的欄位誤寫進客戶表的查詢裡）。

---

## 3. 如何親自驗證 Step 1 做得好不好？（Verification Guide）

你可以在專案根目錄打開終端機，依序執行以下兩組驗證（**全程不需網路、不需任何 API Key**）：

### 驗證方式 A：執行自動化測試與靜態品質檢查（一鍵驗收）

#### 1. 執行單元測試與真實資料整合測試
```bash
.venv/bin/pytest -v
```
**看到什麼代表成功？** 畫面最後顯示綠色的 **`12 passed`**（0 failed, 0 warnings）。這代表系統已經自動幫你驗完四件大事：
1. **盤點數字分毫不差**：14 張表、125 個欄位、83 個維度、49 個指標、41 個自動補齊標題、1 個機敏欄位。
2. **49 條 SQL 公式真槍實彈跑過 DuckDB**：測試程式已經把展開後的 49 條公式全部丟進 DuckDB 對真實 CSV 執行過一遍，100% 語法正確且數字精準（例如驗出總客戶數 `6,117`、負評風險客戶 `475`、高價值流失名單 `36`）。
3. **跨領域可重用**：換成虛構的「SaaS 訂閱公司資料」也能不改一行程式碼直接跑通。
4. **壞資料攔得住**：故意寫錯的死循環公式、不存在的變數、漏掉的 CSV 欄位，全數都能精準報錯攔截。

#### 2. 執行程式碼品質、型別安全與零硬編碼檢查
```bash
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
.venv/bin/mypy src tests
grep -rn "mart_" src/
```
**看到什麼代表成功？**
- `ruff` 顯示 `All checks passed!` 與 `already formatted`。
- `mypy` 顯示 `Success: no issues found`。
- `grep -rn "mart_" src/` **完全沒有印出任何東西**（證明 `src/` 核心程式碼裡真的完全沒有寫死任何 `mart_...` 電商表名）。

---

### 驗證方式 B：用終端機檢視工具「眼見為憑」

你可以直接執行以下四組指令，親眼看看系統整理出來的結果：

#### 1. 看全專案載入總覽與 CSV 對帳報告
```bash
.venv/bin/python -m analyst_agent.metadata
```
👉 **觀察重點**：檢查 `Physical CSV Reconciliation` 區塊，你會看到系統自動抓出 `mart_model_explanations` 未記載於 dbt、`mart_c360_table` 多出 4 欄，以及 `confidence_A_to_B -> confidence_a_to_b` 已經完成大小寫校正。

#### 2. 看單一資料表的欄位細節與展開後的 SQL 公式對照
```bash
.venv/bin/python -m analyst_agent.metadata --model mart_c360_table
```
👉 **觀察重點**：拉到最下面的 `Resolved Metrics`，直接對比 `template`（原本的 `${...}` 縮寫）跟 `SQL expr`（翻譯好的完整 SQL 公式）。

#### 3. 測試關鍵字能不能幫 AI 找對表
```bash
.venv/bin/python -m analyst_agent.metadata --search churn risk
```
👉 **觀察重點**：確認排在最前面的就是 `mart_churn_risk_list` 與 `mart_c360_table` 等相關表。

#### 4. 親眼查看「未來餵給 AI 看的資料小抄」，並確認機敏欄位真的消失了
```bash
.venv/bin/python -m analyst_agent.metadata --ai-context --model mart_c360_table
.venv/bin/python -m analyst_agent.metadata --ai-context --model mart_lookalike_hashed_email
.venv/bin/python -m analyst_agent.metadata --ai-context --model mart_cart_abandonment_list
```
👉 **觀察重點**：
- 第一行指令會印出整齊清楚的 `mart_c360_table` 欄位意義與 11 條可直接使用的標準 SQL 公式。
- 第二行指令（`mart_lookalike_hashed_email`）印出來的欄位**只有 `user_id`，機敏的 `hashed_email` 已經完全被隱藏**。
- 第三行指令（`mart_cart_abandonment_list`）印出來的欄位中，標記隱藏的 `abandoned_product_ids` 也已經自動被過濾掉。

---

## 4. 本階段實際執行驗證紀錄

| 檢查項目 | 執行指令 | 實測結果 |
| :--- | :--- | :--- |
| Linting & 格式檢查 | `.venv/bin/ruff check src tests` / `ruff format --check` | **通過**（0 errors） |
| Strict 靜態型別檢查 | `.venv/bin/mypy src tests` | **通過**（9 source files, 0 issues） |
| 單元與真實 CSV + DuckDB 整合測試 | `.venv/bin/pytest -v` | **通過**（12 passed in ~2.2s, 0 warnings） |
| 核心程式碼零電商表名硬編碼 | `grep -rn "mart_" src/` | **通過**（0 matches） |
| 原始 CSV 與 `schema.yml` 唯讀完整性 | `git status` 與檔案檢視 | **通過**（原始資料與 `archive/` 零更動，無殘留 `.duckdb` 檔） |

---

## 5. 延伸說明：未來若 Gold Layer 新增或刪除資料表／欄位，系統會怎麼處理？

核心原則：**`src/` 底下的 Python 程式碼「一行都不用改」**。因為 `DbtMetadataLoader` 每次啟動都是動態讀取 `metadata/dbt/schema.yml` 並動態掃描 `data/3_marts/` 下的 CSV，程式內沒有寫死任何表名或欄位。

系統會依**「CSV 檔案與 `schema.yml` 是否同步更新」**自動進行以下處理：

### 5.1 正常情況：CSV 與 `schema.yml` 同步新增或刪除

- **同步新增資料表或欄位**：把新 CSV 放進 `data/3_marts/`，並在 `metadata/dbt/schema.yml` 補上對應描述與指標後，系統下次啟動即**自動納管**，關鍵字檢索與給 AI 的小抄（`format_for_ai`）會立刻出現新表與新欄位。
- **同步刪除資料表或欄位**：將 CSV（或欄位）移除，並從 `metadata/dbt/schema.yml` 刪除對應區塊後，系統下次啟動即**自動移除**，AI 不會再看到舊表或舊欄位。

### 5.2 防呆情況：只改了一邊、忘記改另一邊（不同步保護）

| 發生的狀況 | 系統會怎麼處理？ | 設計用意 |
| :--- | :--- | :--- |
| **1. 多放了新 CSV（或 CSV 多了新欄位），但還沒寫進 `schema.yml`** | **不報錯當機，但「自動隔離隱藏」**（不開放給 AI 查），並列入對帳報告的 `Undocumented CSV files` 或 `Extra CSV columns`。 | 未寫進 `schema.yml` 代表尚無明確業務定義，先隱藏避免 AI 亂猜，等補上說明後才自動開放。 |
| **2. CSV 刪掉了某個欄位，但 `schema.yml` 忘記刪** | **啟動時立刻攔截報錯（`MetadataError`）**，明確指出哪張表的哪個欄位在實體 CSV 找不到。 | 避免說明書誤導 AI 以為有該欄位，導致 AI 寫出查不到資料的錯誤 SQL。 |
| **3. `schema.yml` 刪了某欄位／指標，但同表其他指標公式 `${...}` 還引用它** | **啟動時立刻攔截報錯（`MetadataError: unknown reference`）**，指出哪條公式斷鏈。 | 防止殘缺算式混入系統算錯數字。 |
| **4. `schema.yml` 新增了表，但 `data/3_marts/` 還沒放對應的 CSV** | 在 Step 1 字典層會記錄於對帳報告的 `Missing CSV models`（方便先單獨檢查 YAML 語法）；進入 Step 2 掛載資料庫時則會攔截提醒缺少實體 CSV。 | 兼顧資料準備期的 YAML 語法檢查彈性與執行期的查詢安全。 |

### 5.3 未來異動資料表後的快速檢查 SOP

每當你新增或刪除 Gold Layer 資料表與欄位後，只需在終端機執行一行指令即可確認對齊狀態：

```bash
.venv/bin/python -m analyst_agent.metadata
```

- 若兩邊完全同步：畫面會列出更新後的模型總數，且 `Missing CSV models` 為 `0`。
- 若不小心漏改一邊：畫面會直接報錯指出缺漏欄位，或在 `Physical CSV Reconciliation` 區塊提醒哪張新 CSV 尚未寫入 `schema.yml`。

*(備註：唯一會因正式表數變動而亮紅燈提醒的只有整合測試 `tests/integration/test_real_dbt_metadata.py`，因為該測試刻意核對目前這批電商資料集為「14 張表、125 欄、49 個指標」；未來正式增刪資料表後，只需同步更新測試檔中的預期總數即可，`src/` 主程式完全不需修改。)*
