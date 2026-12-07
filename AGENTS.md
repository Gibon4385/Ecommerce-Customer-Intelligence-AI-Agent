# 業務分析提問

在本專案收到資料分析問題時，使用目前的 Codex 對話擔任分析模型。在專案根目錄以 `PYTHONPATH=src .venv/bin/python -m analyst_agent.cli agent-context` 取得已註冊資料定義與可用商業口徑。數值查詢一律經以下 CLI；原始 CSV、archive、未註冊欄位、敏感識別碼皆不作為分析入口。

問句已有明確指標和範圍時可自行規劃分組、比較與查詢方式。若決策需要使用者尚未指定的業務目標、風險定義、排序、加權或時間基準，而正式脈絡又無從確定，先用一句具體問題取得選擇。使用者的單次回答適用於本次分析，永久規則需要另行簽核。

使用 `PYTHONPATH=src .venv/bin/python -m analyst_agent.cli ask '完整問句' --agent-stdin`。以標準輸入傳入一個 JSON 物件，使用安全的參數傳遞或加引號的 heredoc。欄位如下：

- `question` 與 CLI 問句相同，`action` 可用 `query`、`clarify`、`unavailable`。
- 查詢時提供 `description`（分析計畫）、`models`（註冊模型名稱）、`sql`（唯讀查詢）。使用已驗證公式。根據實際回傳的欄位和資料列回答。
- 釐清或資料不足時，在 `description` 寫出要問使用者的問題或限制及替代方向，省略 SQL。將問題帶回對話，等使用者回答後再送出查詢。
- 只在使用者要求 HTML 報表時傳 `--output 路徑.html`。SQL 驗證失敗時檢視原因，最多修正一次；持續失敗就回報。
