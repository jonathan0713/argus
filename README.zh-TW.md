<h1 align="center">Argus</h1>

<p align="center">
  <b>給一台塞滿 AI 代理的工作站用的任務中控台。</b><br>
  一眼看出哪個 Claude Code session 需要你、GPU 在做什麼，以及佇列什麼時候跑完。
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="#開始使用">開始使用</a> ·
  <a href="docs/how-it-works.md">運作方式（英文）</a> ·
  <a href="LICENSE">MIT</a>
</p>

<p align="center"><img src="docs/screenshots/board.png" alt="Argus 儀表板" width="900"></p>

---

你開著五個 Claude Code session，GPU 上跑著一個訓練，後面還排著兩個評估。有一個 session 已經等你核准指令二十分鐘了。
另一個一小時前就做完了。而你昨晚排的那個工作根本沒開始，因為有別的東西占著 GPU。

Argus 把這些全放進一個視窗，並在有事需要你時告訴你。

## 它能做什麼

### 每個 session 一行

每個 Claude Code session 一行，配一個彩色圓點，像側邊欄一樣：

- 🟡 **黃色**：在等你（一個權限、一個問題、一份計畫）；
- 🔵 **藍色**：做完了，該你回覆了；
- **藍色空心圈**：它已經回覆，但它啟動的工作還在跑；
- **灰色空心圈**：工作中。

點一行就直接跳進 Claude 桌面 App 裡的那段對話。

### 它會找到你

當某個 session 需要你、而你正在別的視窗時，一張小卡片會浮在畫面上。它從不搶走鍵盤。

<p><img src="docs/screenshots/floating-card.png" alt="浮動卡片" width="380"></p>

### 像機場出發看板一樣的佇列

正在跑的工作會像一趟航班那樣顯示：何時出發、何時抵達，以及是否準時。下方是接下來要跑的工作，以及它們何時開始。

### 幫你省下一整晚的告警

- **工作卡住。** 某個工作等 GPU 或 RAM 已經十分鐘，或是因記憶體不足而失敗，正擋著後面的工作。Argus 會說明原因、
  擋住了什麼，以及是哪個程序占著 GPU。
- **太熱。** GPU、CPU 或某顆 SSD 溫度過高，或 GPU 正在自行降速。

兩種告警都會留在畫面上，直到你處理為止。

### 在你的手機上

打開手機網頁，就能在你自己的 Tailscale 網路內隨處查看儀表板。它是唯讀的，網際網路上連不到。

<p><img src="docs/screenshots/phone.png" alt="手機網頁" width="260"></p>

### 等待時有東西可讀

你的 [Scholar Inbox](https://www.scholar-inbox.com) 論文推薦，以及這一週 AI 與機器人的重大新聞。

### 它只負責看

Argus 從不啟動、停止或更改任何工作或 session。它負責讀取；由你決定。

## 開始使用

你需要有桌面環境的 Linux，以及裝了 PyQt5 的 Python 3（Ubuntu 上是 `sudo apt install python3-pyqt5`）。

```bash
git clone https://github.com/jonathan0713/argus.git && cd argus
python3 hooks/install.py --apply                  # 讓 Argus 看得到你的 Claude Code session
/usr/bin/python3 app.py --install --autostart     # 加進應用程式選單，並在登入時啟動
```

接著從應用程式選單打開 **Argus**。要列出你的專案，把 `config.example.json` 複製到 `~/.config/argus/config.json` 再編輯它。

可選的額外功能：

- **快捷鍵。** `app.py --toggle` 會把 Argus 帶到最前面，或把它隱藏。把它綁到一個按鍵上，例如 Ctrl+Alt+A。
  GNOME 的指令在[運作方式](docs/how-it-works.md#keyboard-shortcut)裡。
- **手機網頁。** 在設定檔裡加上 `"web": {"host": "<你的 Tailscale 位址>", "port": 8780}`。
- **論文。** 把你的 Scholar Inbox API key 放進 `~/.config/argus/scholar_inbox_key`。

## 常見問題

**它會花 token 嗎？**
不會。hook 只寫一個小檔案，不輸出任何東西，所以不會有任何內容送到模型。

**我需要工作佇列嗎？**
不需要。session、溫度告警、分支、pull request、手機網頁和閱讀清單都能單獨運作。如果你使用
[jobq](docs/how-it-works.md#without-jobq) 的佇列格式，佇列面板也會亮起來。

**手機網頁安全嗎？**
它只在你的 Tailscale 位址上監聽，所以只有你自己已登入的裝置打得開。它不能執行任何東西，也不顯示檔案路徑。

**它在哪裡能跑？**
它是在 Ubuntu 22.04 與 GNOME 上開發和測試的。其他 Linux 桌面應該也能用，但浮動卡片和系統列圖示在那些環境沒有測試過。
介面目前是繁體中文。

**可以移除嗎？**
執行 `python3 hooks/install.py --remove` 和 `app.py --uninstall`。

## 路線圖

- 英文介面
- 經過測試的 KDE 與 Wayland 支援

## 授權

[MIT](LICENSE)
