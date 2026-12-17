# Argus

[English](README.md)

Argus 是一個小型桌面儀表板，給一台由多個 AI 寫程式代理（Claude Code session）和一個工作佇列共用 GPU 的 Linux
工作站使用。它在一個視窗裡顯示：

- 哪些代理 session 需要你，哪些已經完成；
- 佇列現在在跑什麼、那個工作預計何時結束，以及接下來跑什麼；
- 被機器擋住的工作（等 GPU 或 RAM 太久，或因記憶體不足而失敗）；
- 過熱的硬體（GPU、CPU、SSD）；
- 一份簡短的閱讀清單：你的 Scholar Inbox 論文摘要，以及這一週 AI 與機器人的重大新聞。

Argus 只讀取。它從不啟動、停止或更改任何工作或 session。

名字來自 Argus Panoptes，希臘神話中有一百隻眼睛的守望者。

> **狀態：個人工具，照原樣開放。** 介面是繁體中文。它是圍繞一個工作佇列 jobq（未公開）寫的，沒有它也能用：見
> [沒有 jobq 時](#沒有-jobq-時)。

## 你會看到什麼

**Session。** 每個近期的 Claude Code session 佔一行，帶一個彩色圓點，像側邊欄的一個項目：

| 圓點 | 意思 |
|---|---|
| 實心黃 | 在等你：一個權限、一個問題，或一份待核准的計畫 |
| 實心藍 | 這一輪已完成，它啟動的東西都沒有在跑：該回覆了 |
| 空心藍圈 | 它已經回覆，但它啟動的工作或背景任務還在跑 |
| 空心灰圈 | 工作中 |

- 點一行會在 Claude 桌面 App 裡打開那段對話。
- ▸ 顯示這個 session 的工作、失敗和未推送的分支。
- × 隱藏這個 session，直到它的下一個事件。
- 滑鼠移到 session 上會框出它的工作，移到工作上會框出它的 session。
- 黃色與藍色的行會閃爍，直到你把滑鼠移上去。
- Argus 不是作用中視窗時，右上角會有一張小卡片浮在其他視窗上方。它不會搶走鍵盤。

**佇列。** 正在跑的工作畫成像一趟航班：開始時間、預計結束、表示進度的標記，以及準時或延誤。下方的佇列是一張
出發時刻表。

**告警。** 最上方的紅字，加上一則會停留在畫面上的桌面通知：

- **工作卡住。** 某條閒置隊伍的下一個工作，等 RAM、GPU 記憶體、GPU 鎖或資料碟已達 10 分鐘以上。或者某個工作
  因記憶體不足而失敗（資源預檢、CUDA 記憶體不足、記憶體上限），並擋住它後面的工作。那一行會寫出原因、多久、
  擋住什麼，以及哪些程序占著 GPU。當工作開始、被取消或重試，或被擋住的步驟重新排入佇列時，它就會消失。
- **溫度。** 以下任一項，連續兩次讀取都出現：
  - GPU 達到或超過 83 °C，或因過熱而自行降速；
  - CPU 與其臨界溫度相差 5 °C 以內；
  - SSD 超過它的警告溫度。

**閱讀。** 透過 Scholar Inbox 的使用者 API 取得最新摘要，以及 AI 與機器人的重大新聞。新聞來自實驗室部落格、
機器人媒體，以及 Hacker News 上 300 分以上、宣布新發布的文章。最多每小時抓取一次。

**手機上。** 一個可選的唯讀網頁，內容相同。見[手機網頁](#手機網頁)。

## 需求

- 有桌面環境的 Linux。在 Ubuntu 22.04、GNOME on X11 上測試過。
- 系統的 Python 3 加上 PyQt5（Debian 與 Ubuntu 上是 `python3-pyqt5`）。
- [Claude Code](https://claude.com/claude-code)，用於 session 面板。點一下就打開對話的連結需要 Claude 桌面 App。
- 可選：
  - `nvidia-smi`，用於 GPU 記憶體與溫度；
  - `git` 與 `gh`，用於分支與 pull request；
  - [Tailscale](https://tailscale.com)，用於手機網頁。
- 其他都不需要：不安裝任何套件，除了可選的 Scholar Inbox key 之外也不需要任何帳號。

## 安裝

```bash
git clone https://github.com/jonathan0713/argus.git
cd argus
mkdir -p ~/.config/argus
cp config.example.json ~/.config/argus/config.json   # 然後編輯它
python3 hooks/install.py            # 顯示它會加入的 Claude Code hook
python3 hooks/install.py --apply    # 備份 ~/.claude/settings.json 並加入
/usr/bin/python3 app.py             # 執行
/usr/bin/python3 app.py --install --autostart   # 應用程式選單項目、桌面圖示、登入時啟動
```

這個 hook（`hooks/agent_event.py`）把每個 session 的狀態寫到 `~/.local/state/argus/sessions/`。它不輸出任何東西，
所以不會在模型的 context 裡加入任何內容，也不花 token。它一律以 0 結束，約需 20 毫秒。
`python3 hooks/install.py --remove` 會把 hook 移除，`app.py --uninstall` 會移除啟動器。

### 鍵盤快捷鍵

`app.py --toggle` 會把正在執行的儀表板帶到最前面，若已在最前面則隱藏它。在 GNOME 上，以下指令把它綁到 Ctrl+Alt+A：

```bash
P=/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/argus/
S=org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:$P
gsettings set $S name Argus
gsettings set $S command "/usr/bin/python3 $PWD/app.py --toggle"
gsettings set $S binding '<Primary><Alt>a'
gsettings set org.gnome.settings-daemon.plugins.media-keys custom-keybindings "['$P']"   # 取代整份清單
```

最後一行會取代你的自訂快捷鍵清單。如果你已經有一些，請改為把 `$P` 加進現有的清單。

## 沒有 jobq 時

Argus 是和作者的兩個輔助模組一起寫的：`jobq.py`（工作佇列）與 `kb.py`（git 與 STATUS 的輔助函式）。`tools_dir`
指向它們時，Argus 會使用它們；否則改用 `fallback.py` 裡自己較小的版本：

| 面板 | 有 jobq 與 kb | 沒有它們 |
|---|---|---|
| Session、溫度告警、閱讀、手機網頁 | 完整 | 完整 |
| 分支與 pull request | 完整 | 完整；squash 合併的分支可能顯示為未合併 |
| 佇列 | jobq 的排程，用過去的執行時間估計 | 沒有佇列目錄時是空的；jobq 格式的目錄會得到一個依宣告分鐘數的較簡單排程 |
| 工作卡住告警 | 完整 | 只在有 jobq 格式的佇列目錄時 |
| STATUS 頁面 | 會讀取 | 不讀取 |

jobq 格式的佇列目錄包含 `jobs/<id>.json`（欄位如 `id`、`name`、`state`、`lane`、`started`、`ended`、`expect_min`、
`after`、`wait_reason`）與 `logs/<id>.log`。

## 設定

設定檔在 `~/.config/argus/config.json`；設定 `$ARGUS_CONFIG` 可以改用其他路徑。`config.example.json` 是範本。

| 鍵 | 內容 |
|---|---|
| `title` | 顯示在視窗、系統列與啟動器上的名稱。 |
| `jobq_dir` | 可選：jobq 的佇列目錄。 |
| `tools_dir` | 可選：放 `jobq/jobq.py` 與 `kb/kb.py` 的目錄。 |
| `mount` | 要顯示用量的磁碟（預設 `/`）。 |
| `projects` | 一份 `{"name", "path", "status"}` 清單。會顯示每個專案的分支與開啟中的 pull request。設 `"status": true` 時，也會讀取它的 `docs/STATUS.md`。 |
| `web` | 可選：手機網頁的 `{"host", "port"}`。 |

Scholar Inbox 的 key 放在 `~/.config/argus/scholar_inbox_key`（一行，`chmod 600`），或放在
`$SCHOLAR_INBOX_API_KEY`。它只會送到 `api.scholar-inbox.com`。沒有 key 時，論文清單會是空的。

## 手機網頁

設定檔裡有 `"web": {"host": "<這台機器的 Tailscale 位址>", "port": 8780}` 時，正在執行的儀表板會在
`http://<host>:8780/` 提供一個唯讀網頁，每 15 秒更新一次。

- 它只在那一個位址上監聽。代表所有網路介面的 host（`0.0.0.0`、`::` 或空白）會被拒絕，所以只有你自己在同一個
  tailnet 上的裝置連得到這個網頁，區網或網際網路都連不到。
- 它沒有任何操作，也沒有檔案路徑或對話連結。
- 啟動時如果位址還不存在（例如登入時 Argus 比 Tailscale 先啟動），它每 30 秒重試一次。

在手機上安裝 Tailscale，登入同一個帳號，打開這個位址，再把它加到主畫面。

## 按鍵與選項

| 按鍵或選項 | 作用 |
|---|---|
| Ctrl + / Ctrl − / Ctrl 0 | 文字大小（會記住） |
| Ctrl+1 … Ctrl+4 | 切換頁面 |
| Ctrl+M | 一行的置頂小條 |
| F5 / Ctrl+Q | 立刻重新讀取 / 結束 |
| `--small` | 以一行小條啟動 |
| `--snapshot-png <file>` | 把視窗畫一次存成 PNG 後結束（搭配 `QT_QPA_PLATFORM=offscreen`） |
| `BOARD_NOTIFY=` | 關閉桌面通知 |
| `snapshot.py --out <file>` | 把儀表板的資料寫成 JSON |

## 運作方式

```
Claude Code hooks ──> ~/.local/state/argus/sessions/*.json ──┐
session transcripts (background tasks) ──────────────────────┤
jobq job files ──────────────────────────────────────────────┼─> snapshot.py ─> app.py (window, tray, notices)
git / gh, docs/STATUS.md ────────────────────────────────────┤                    └─> web.py (phone page)
nvidia-smi, /sys/class/hwmon, /proc, df ─────────────────────┤
Scholar Inbox API, RSS feeds, Hacker News (hourly) ──────────┘   feeds.py, cached in ~/.cache/argus/
```

- Argus 在背景執行緒裡每 30 秒讀取一次全部資料，hook 寫入後一秒內也會重新讀取。分支與 pull request 每 5 分鐘
  讀取一次。
- 它不保存資料庫。除了視窗設定與新聞快取，它唯一寫入的檔案是 `dismissed.json`，也就是被隱藏的 session 清單。
- 點一個 session 會打開 `claude://code/continue?session=local_…`。Argus 從 `~/.config/Claude/claude-code-sessions`
  找到桌面 App 給這個 session 的 id。終端機裡的 session 沒有這種連結，所以點一下會改為展開它的細節。

## 測試

```bash
python3 -m pytest -q
```

測試不需要 GPU、網路，也不需要 jobq。

## 待辦

- 英文介面。
- GNOME on X11 以外的桌面（浮動卡片與系統列在其他環境沒有測試過）。

## 授權

MIT。見 [LICENSE](LICENSE)。
