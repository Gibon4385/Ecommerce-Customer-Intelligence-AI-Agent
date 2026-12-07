# Step 4 使用指南｜在 Codex 提問、釐清業務目標、查詢真實資料

## 1. 使用者怎麼用？

在專案根目錄啟動 `codex`，直接問「商品健康報表有幾筆記錄？」專案的 `AGENTS.md` 指引目前這個對話讀取資料定義、選表、提出 SQL，並用專案的唯讀入口查詢。數字由 DuckDB 從已註冊資料算出。一般問答會在終端機回覆並保存 JSON 紀錄；明確要求 HTML 報表時才輸出檔案。

這個模式沿用你已開啟的 Codex 工作階段。Python CLI 負責本機查詢，無須在 Python 再配置一組模型 API 金鑰。直接執行原本的 `ask '各客群有多少人'` 仍可重跑 Step 3 的固定案例。自由問句由對話中的 Codex 理解。

## 2. 三種情境會怎麼處理？

| 你問的問題 | Codex 的判斷與操作 | 你會看到什麼 |
| --- | --- | --- |
| 商品健康報表有幾筆記錄？ | 目標明確。讀取註冊表名後提交 `query` 決策，以 COUNT 計數。 | 實際回傳的筆數與計數單位。 |
| 下週優先挽回哪個客群？ | 「優先」會改變排序。若已簽核規則與問句皆無法決定目標，提交 `clarify` 決策，先詢問要挽回最多人或保住最多預期利潤。 | 一個具體問題。你選定口徑後，Codex 才提交下一筆決策。 |
| 把每日訂單營收畫成折線圖。 | 檢查可用資料粒度；缺每日訂單資料時提交 `unavailable` 並說明可分析的替代視角。 | 限制及替代分析，例如逐月同期群 ARPU。 |

**「先問」是如何運作的？** 判斷語意的是目前的 Codex 對話；程式會拒絕在 `clarify` 或 `unavailable` 決策中夾帶 SQL。驗證器會檢查提交的 SQL 是否符合唯讀和允許範圍。業務語意是否模糊仍取決於模型判斷，所以驗收也要觀察一次實際對話。

## 3. 八項業務決策

八項口徑已由使用者簽核，並載入正式分析入口。36 與 475 是目前快照的盤點結果，實際回答時應重新查詢。逐項證據見[資料盤點第 6 節](architecture/data_metadata_inventory.md)。

| 項目 | 已簽核口徑 |
| --- | --- |
| 風險定義 | 行為流失名單 36 人與 C360 負評風險 475 人分開；只問「風險」時釐清。 |
| 行動排序 | 分行動類型呈現；優先排序前詢問決策目標，保留零分記錄。 |
| 查詢範圍 | 維持現有 dbt 登記範圍，額外模型及欄位待納管。 |
| Lookalike | 分析使用 seed 表，隔離含雜湊識別碼版本。 |
| 金額與 LTV | 幣別待確認；90 天預測利潤獨立命名。 |
| 跨月彙總 | 預設逐月；需要單一比率時確認加權方式、適用分母及有效期間。 |
| 相對日期 | 使用有明確語意的快照基準；缺少基準時先問日期。 |
| 每日銷售 | 說明每日交易粒度缺口，提供月同期群等替代分析。 |

## 4. 哪些檔案在工作？會留下什麼？

| 檔案 | 功能與白話說明 |
| --- | --- |
| [AGENTS.md](../AGENTS.md) | 告訴 Codex 如何接手分析、何時問你，以及該呼叫哪個查詢入口。 |
| [llm/external.py](../src/analyst_agent/llm/external.py) | 將外部對話送來的一筆 JSON 決策轉成 Step 3 認得的計畫。問句必須吻合，查詢要附模型與 SQL。 |
| [llm/presentation.py](../src/analyst_agent/llm/presentation.py) | 用真正查回的列數和首列產生本機摘要，與離線 fixture 共用版面。 |
| [cli/main.py](../src/analyst_agent/cli/main.py) | `agent-context` 顯示可用定義。`ask --agent-stdin` 接收決策，將結果欄位與資料列交回同一個對話。 |
| [整合測試](../tests/integration/test_step4_external.py) | 從 CLI 驗證新問句、釐清、資料不足、違反決策格式及錯誤欄位。 |

執行紀錄以開始時間命名（例如 `logs/2026-12-07_14-30-05.123456+0800.json`），保存這次的問題、決策類型、計畫、驗證後的 SQL、摘要、錯誤與報表路徑。釐清案例應顯示 `action=clarify`、`sql=null`、`row_count=null`。一次性回覆只供該次對話使用。正式業務設定存放在 `metadata/business_context/`，由既有的 YAML loader 驗證指標、欄位及模型引用。

### 正式設定檔各負責什麼？

- [business_rules.yaml](../metadata/business_context/business_rules.yaml) 保存八項規則。Lookalike 的整表排除同時套用到候選模型、SQL 驗證器與 DuckDB 的註冊清單。
- [business_goals.yaml](../metadata/business_context/business_goals.yaml) 把風險問題連到兩個不同的 KPI，方便 Codex 選用正確的定義。
- [kpi_definitions.yaml](../metadata/business_context/kpi_definitions.yaml) 記錄行為流失名單人數與負評風險率，兩者各自引用已註冊的 dbt 指標。
- [analysis_guidelines.yaml](../metadata/business_context/analysis_guidelines.yaml) 說明逐月同期群比較要如何連表，以及何時需要確認跨月分母。

## 5. 如何驗收？

在專案根目錄執行以下指令。第一個指令顯示 Codex 規劃前應讀的定義；第二個直接示範 Codex 與本機工具的交接格式，可離線重跑。

```bash
export PYTHONPATH="$PWD/src"
.venv/bin/python -m analyst_agent.cli agent-context
.venv/bin/python -m analyst_agent.cli ask '商品健康報表有幾筆記錄？' --agent-stdin <<'JSON'
{"question":"商品健康報表有幾筆記錄？","action":"query","description":"計算商品健康表的快照筆數","models":["mart_product_health_report"],"sql":"SELECT COUNT(*) AS products FROM mart_product_health_report"}
JSON
.venv/bin/python -m analyst_agent.cli validate-context
.venv/bin/pytest -q tests/integration/test_step4_external.py
```

想測實際互動，在新的 Codex 對話先問第 2 節的排名問題。當目標未定時，應先收到釐清問題；回答後再核對 SQL 的排序是否對應你的選擇。直接送 JSON 的測試驗證本機介面，這項對話測試則驗證模型有沒有認出需要詢問的情境。
