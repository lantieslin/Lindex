# Lindex

Windows 離線全文檢索與段落管理工具（Python + PySide6 + SQLite FTS5 + 本地 PP-OCRv5）。

適合整理課程講義、掃描書頁、Word / PPT / PDF 文件，提供科目與多選標籤篩選、簡繁互通搜尋、段落拆分與編輯，並可打包為免安裝 Windows 單目錄執行檔。

## 主要功能

- **多格式匯入與邏輯分段**
  - 支援單檔「匯入檔案」與批次「**匯入資料夾**」（掃描所選資料夾**第一層**符合條件的文件檔，自動略過 Office `~$` 暫存檔，科目名稱直接採用該資料夾名稱）。
  - 支援 `.txt`、`.docx`、`.pptx`、`.pdf`、`.doc`、`.ppt`。
  - 文字型 PDF 採幾何邏輯分段（保留頁碼、不跨頁合併）；掃描型 PDF 自動執行藍紅筆手寫濾除、空白頁略過、橫／直排自動分類與本地 **PP-OCRv5** 辨識。
  - 舊版 `.doc` / `.ppt` 若本機裝有 Word 或 LibreOffice 自動走高保真轉換，否則採輕量抽取。
- **全文檢索與篩選**
  - SQLite + FTS5 單機離線檢索，支援空白（AND）、`|`（OR）、`"片語"` 精確查詢與 OpenCC 簡繁互通搜尋。
  - 四欄介面：① 科目／檔案樹（對檔案按右鍵支援改名［僅改顯示名稱，不動原檔］、更改科目、全檔加標籤、開啟原檔、在檔案總管中顯示、重新匯入此檔、匯出 `.txt`、刪除）、② 標籤（多選 AND 交集）、③ 段落清單（自動斷行＋瀏覽全文）、④ 全文編輯器（命中高亮、儲存、游標處拆分、插入空段、刪除與 `Ctrl+Z` 還原）。
- **全介面字級縮放**
  - 預設 **12 pt**，支援 **9 pt ～ 22 pt** 全介面同步縮放（頂端 `A-` / `12pt` / `A+` 或 `Ctrl++` / `Ctrl+-` / `Ctrl+0`），並自動記住上次字級。
- **詞庫後校正與備份**
  - 內建 `domain_dict.txt` 搭配使用者自訂詞庫（`%AppData%\Lindex\domain_dict.user.txt`，支援 `錯→正` 替換），並支援對未手改段落重新校正與一鍵匯出 DB 備份。

## 專案結構

```text
lindex/
  app.py          # PySide6 四欄主介面、搜尋、編輯、字級縮放、設定視窗
  db.py           # SQLite + FTS5 資料庫、科目／檔案／段落／標籤 CRUD、簡繁聯集查詢
  extract.py      # txt / docx / pptx / pdf 文字抽取與幾何邏輯分段
  ocr_router.py   # 掃描頁濾色、橫／直排分類、PP-OCRv5 本地 OCR 與段落重組
  dictfix.py      # 內建與使用者專有名詞後校正
  legacy.py       # .doc / .ppt 高保真（Word / LibreOffice）與輕量抽取
  service.py      # 匯入管線與批次重新校正
tests/            # pytest 單元與整合測試
Lindex.spec       # PyInstaller 打包設定（瘦身後整包 ~325 MB，免安裝）
domain_dict.txt   # 內建領域詞庫
```

## 開發環境與執行

需求：Python 3.12（Windows 64-bit）

```bash
pip install -r requirements.txt
python -m lindex.app
```

執行測試：

```bash
pytest -q
```

## 打包為 Windows 免安裝執行檔

```bash
pyinstaller --noconfirm --clean Lindex.spec
```

打包結果位於 `dist\Lindex\Lindex.exe`（連同同目錄 `_internal\` 整包帶走即可於其他 Windows 64-bit 電腦免安裝執行，個人資料存於 `%AppData%\Lindex\`）。

## 常用快捷鍵

| 快捷鍵 | 功能 |
|---|---|
| `Ctrl + F` | 聚焦搜尋欄 |
| `Ctrl + S` | 儲存目前段落 |
| `Ctrl + Z` | 還原剛刪除的段落 |
| `Ctrl + +` / `Ctrl + =` | 放大全介面字級 |
| `Ctrl + -` | 縮小全介面字級 |
| `Ctrl + 0` | 重設回預設 12 pt |

## 開源模型與授權說明

本專案的本地離線 OCR 功能使用以下開源專案與模型（若重新分發打包後含模型權重的執行檔，須依各授權條款保留版權與授權聲明）：

- **[PaddleOCR (PP-OCRv5)](https://github.com/PaddlePaddle/PaddleOCR)**（Baidu PaddlePaddle）：文字偵測與辨識模型，採 **Apache License 2.0** 授權。
- **[RapidOCR](https://github.com/RapidAI/RapidOCR)**（RapidAI）：提供 PP-OCRv5 之 ONNX 模型轉換與本地推理封裝，採 **Apache License 2.0** 授權。
- **[ONNX Runtime](https://github.com/microsoft/onnxruntime)**（Microsoft）：本地 CPU 推理引擎，採 **MIT License** 授權。
- **[Tesseract OCR](https://github.com/tesseract-ocr/tesseract)**（備援引擎，僅於本機另行安裝且主引擎失敗時啟用）：採 **Apache License 2.0** 授權。
