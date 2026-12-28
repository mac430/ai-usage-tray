# AI Usage Tray

在 Windows 工作列通知區顯示 **Claude**（Pro／Max 訂閱）、**Gemini**（網頁版／App 聊天方案）、**Codex**（ChatGPT 方案）與 **Antigravity** 的用量，一個平台一個圖示，點一下打開總覽視窗。

> ⚠️ 非官方工具，與 Google、OpenAI、Anthropic 無關。讀取方式都不是官方公開 API，對方改版可能隨時失效。

## 功能

- 圖示：大數字＝目前用量（預設顯示「已使用 %」，可切換成「剩餘 %」）；上條＝短時窗、下條＝每週（Codex Go 方案只有每月一條）。用各家代表色，快用完時變黃、變紅；有深色描邊，透明工作列也看得清楚。設定頁「顯示」分頁可換成純數字、色塊、圓環、電池、雙數字。
- 總覽視窗（點任一圖示）：所有平台的用量、重設時間，以及照目前平均速度會不會在重設前用完。一條額度一行，滑鼠移上去看完整說明；高度最多佔螢幕七成。進度條是一把刻度尺：亮的是已用的部分，淡色是照目前速度到重設時會再用到的，白線是這段週期已經過的時間，亮的超過白線代表用得比時間快。用各家的代表色（Claude 橘、Gemini 藍、Codex 綠、Antigravity 紫），快用完時百分比變黃、變紅。點別的地方自動關閉，可釘選在最上層。沒讀到新資料的平台標題前會出現紅色 ✕，數字變灰並註明是幾點的資料。
- 用量紀錄（總覽的「紀錄」）：每家最近 30 天、一天一根，以及上週（或上個月）用到多少。只存在這台電腦，保留一年；程式沒開的那幾天會算在下次打開的那天。
- 滑鼠移上去看詳細與重設時間；右鍵選單：打開總覽、立即更新（全部）、設定…、結束。
- 每個圖示是各自的 exe，可以分別拖到工作列或收進 ^ 裡；沒登入的平台、沒開著的 Antigravity 自動隱藏。
- 預設每 10 分鐘讀一次（可選 5／10／15／30），失敗自動退避（最長 30 分鐘）；暫時讀不到時沿用最近 2 小時內的資料並標示為過期。合併顯示多個 Gemini 帳號時，沒讀到的帳號在總覽沿用它自己上次的數字。
- 剩餘 20%、5% 時各發一次 Windows 通知（門檻可調、可關閉）；額度重設後重新計算。
- 照目前速度會在重設前用完時另外通知，每個上限在每次重設前最多一次（可單獨關閉）。
- 設定頁（桌面「AI 用量」捷徑或右鍵「設定…」）：帳號登入／登出、要顯示哪些圖示、已使用或剩餘、通知、更新頻率、開機啟動。第一次執行自動開啟。

## 運作方式

| 平台 | 資料來源 |
| --- | --- |
| Gemini | 用獨立的 Chrome 設定檔（`%LOCALAPPDATA%\ai-usage-tray\gemini-profile`）登入一次 Google，之後以無頭模式啟動你已安裝的 Chrome，透過本機 DevTools 介面（只連 127.0.0.1）讀取 `gemini.google.com/usage` 頁面文字並解析。 |
| Codex | 讀本機 Codex 的登入檔 `%USERPROFILE%\.codex\auth.json`（只讀、不刷新不改寫），查詢 `chatgpt.com/backend-api/wham/usage`。 |
| Antigravity | 讀 `%USERPROFILE%\.gemini\antigravity*\daemon\hub_*.json` 找到正在執行的 Antigravity，只向 `127.0.0.1` 查詢。要開著 Antigravity 才讀得到；兩組模型（Gemini、Claude／GPT）各有 5 小時與每週額度，圖示顯示用得比較多的那組。 |
| Claude | 讀本機 Claude Code 的登入檔 `%USERPROFILE%\.claude\.credentials.json`（只讀），查詢 `api.anthropic.com/api/oauth/usage`。登入過期時執行 `claude update` 讓 Claude Code 自己更新登入（會順便更新 Claude Code；可在設定關閉）。實際查詢至少間隔 3 分鐘，被限制時會等到伺服器指定的時間。 |

- Gemini 專用設定檔裡存有 Google 登入狀態，請像密碼一樣保管；刪除該資料夾＝登出。
- Gemini 頁面解析目前只在**繁體中文**介面實測過，英文標籤為推測。
- 用量紀錄用每週（沒有的話用最長的那個）上限的 % 計算，存在 `%LOCALAPPDATA%\ai-usage-tray\history-*.json`。
- 用量預測是平均速度的概估。Gemini 用量頁沒寫週期長度，以 5 小時與 7 天計算。
- 從 usage-monitor-for-claude 換過來的話，請把它關掉並取消開機啟動，兩邊一起查容易被限制。
- Anthropic 的條款不允許第三方程式提供 Claude 登入或代送訂閱請求；本工具不提供登入、只查你自己的用量，但沒有得到官方明文許可，請自行評估。
- Google 要求確認「我不是機器人」時，程式不會嘗試通過，會通知你並暫停讀取那個帳號 1 小時；到設定頁按「開啟登入視窗」自己完成驗證即可恢復。
- 自動讀取網頁可能不符合服務條款的預期用途，請自行評估；本工具只讀你自己的帳號，頻率很低。

## 需求

- Windows 10／11、Google Chrome
- 從原始碼執行：Python 3.11+
- Claude：安裝 Claude Code 並登入（`claude auth login`）
- Codex：用 ChatGPT 帳號登入過 Codex（CLI、VS Code 擴充或桌面版皆可）

## 使用方式

### 直接下載（最簡單）

到 [Releases](https://github.com/mac430/ai-usage-tray/releases) 下載最新的 `AIUsageTray-win-vX.Y.Z.zip`，解壓到固定位置（例如 `%LOCALAPPDATA%\Programs\AIUsageTray`），雙擊 `AIUsageTray.exe`。不需要 Python。
Release 由 GitHub Actions 在 Windows 上自動打包（見 `.github/workflows/build.yml`）。

### 自己打包成 exe

在有 Python 的電腦上執行一次：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
```

會產生 `dist\AIUsageTray\`（資料夾版 exe），安裝到 `%LOCALAPPDATA%\Programs\AIUsageTray-exe`，並在桌面輸出 `AIUsageTray-win.zip`。
其他電腦解壓到固定位置後雙擊 `AIUsageTray.exe` 即可，不需要 Python；第一次會自動開設定頁。

### 從原始碼執行

```powershell
python -m pip install -r requirements.txt
python -m aiusage settings        # 設定頁（登入、顯示、通知、更新頻率）
python -m aiusage tray all        # 啟動全部圖示
```

其他指令（除錯用）：

```powershell
python -m aiusage gemini once     # 讀一次 Gemini 並印出結果
python -m aiusage antigravity once # 讀一次 Antigravity（要先開著）
python -m aiusage claude once     # 讀一次 Claude 並印出結果（不含 token）
python -m aiusage overview        # 只開總覽視窗
python -m aiusage codex once      # 讀一次 Codex 並印出結果（不含 token）
python -m aiusage tray gemini     # 只開 Gemini 圖示
python -m unittest discover -s tests -t .
```

記錄檔與設定：`%LOCALAPPDATA%\ai-usage-tray\`

## 授權

MIT，見 [LICENSE](LICENSE)。第三方套件與設計參考見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
