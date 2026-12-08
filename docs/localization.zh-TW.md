# 在地化

工作區 UI 可顯示英文、簡體中文，或台灣慣用的繁體中文。
預設語言是英文。
頂端列的切換開關會儲存選擇，並重新載入頁面。
伺服器保留它的英文文字。由瀏覽器翻譯它顯示的內容。

## 設計

```mermaid
flowchart LR
  LS[(localStorage<br/>v2.lang)] --> I[i18n.js<br/>最先載入]
  I --> D1[zh-CN.server.js]
  I --> D2[zh-CN.shell.js]
  I --> D3[zh-CN.pipeline.js]
  D1 --> P[頁面指令碼<br/>t 與 V2I18n.server]
  D2 --> P
  D3 --> P
  S[伺服器回覆<br/>英文代碼與句子] --> P
```

`i18n.js` 會在任何頁面指令碼之前載入。
它從 `localStorage['v2.lang']` 讀取選擇。可用的值是 `en`、`zh-CN` 和 `zh-TW`。
它會設定文件的 `lang` 屬性。
字典檔案在它之後註冊，每個檔案負責一個區域。

如果儲存空間遭到封鎖，頁面會使用英文，新的選擇只在目前頁面有效。

## API

| 呼叫 | 傳回 |
| --- | --- |
| `t(key, vars)` | 目前語言的固定文字。缺少項目時傳回英文鍵。 |
| `V2I18n.server(text)` | 伺服器送出的文字（代碼、標籤或句子）；有中文時傳回中文，否則按原樣傳回 |
| `V2I18n.number(n, options)` | 目前語言的 `Intl.NumberFormat`；英文使用 `en-GB` |
| `V2I18n.setLang(code)` | 儲存選擇並重新載入頁面 |
| `V2I18n.register(lang, entries)` | 新增字典項目 |

React 頁面從 `app/src/lib.js` 匯入 `t` 和 `serverText`。
它們在轉譯時呼叫這兩個函式，而不是在模組載入時呼叫。

## 鍵的慣例

英文原文就是鍵：`t('Confirm write')`。
呼叫處因此保持易讀。英文不需要字典。

- 含有值的句子是一個帶具名預留位置的鍵：`t('{count} rows in {table}', {count, table})`。
- 絕不用翻譯後的片段拼成句子。中文的詞序不同。
- 長句子也是鍵，與英文顯示的內容逐字相同。
- 避免複數。英文需要複數時，依數量選擇鍵。

## 伺服器文字

伺服器送出英文代碼與句子。
`V2I18n.server` 會逐一查找。

1. 鍵完全相符時，傳回它的中文項目。
2. 帶有 `{name}` 預留位置的鍵也是一個樣式。它比對每個預留位置處為任意文字的句子。
3. 只有鍵相符時才使用中文。否則按送出的原樣顯示文字。

因此，新的伺服器句子絕不會讓頁面出錯。在字典項目建立之前，它會以英文顯示。

## 絕不翻譯的內容

- 識別碼、id、檔案名稱、資料表名稱與欄名稱、SQL、數字、日期、單位，以及遮罩後的值。
- 產品名稱：Cloudera、Cloudera AI、Iceberg、Trino、Spark、PostgreSQL、Semantic Hub。
- `data-*` 屬性值、CSS 類別名稱、`aria-*` id、路由雜湊、選項值。
- 程式碼會比較的任何內容：原因代碼、狀態、步驟鍵。

程式碼比較英文值，只在顯示文字的地方翻譯。
例如，拒答原因在程式碼中仍是 `no supported answer`。

## 標記安全

只翻譯文字節點。
標記絕不經過字典項目。
句子中的行內標記使用預留位置，由程式碼建立。
每個使用者值或資料值在進入預留位置之前，都會先逸出。
屬性文字以同樣方式翻譯，然後逸出。

## 字典檔案

| 檔案 | 區域 |
| --- | --- |
| `i18n/zh-CN.server.js` | 伺服器代碼與句子；包含詞彙表 |
| `i18n/zh-CN.shell.js` | 工作區外框 |
| `i18n/zh-CN.pipeline.js` | React 頁面 |

每個檔案只有一次呼叫：`window.V2I18n?.register('zh-CN', { ... })`。
`zh-TW` 檔案（`i18n/zh-TW.server.js`、`zh-TW.shell.js`、`zh-TW.pipeline.js`）以繁體中文存放同一組鍵。
新的鍵要同時加入兩個中文字典。
這個物件是嚴格的 JSON。
每個檔案一個區域，所以平行作業絕不會編輯同一個共用檔案。

新的字典檔案必須在兩個地方加入：

- `index.html`，放在 `i18n.js` 之後；
- `semantic_pipeline_v2/workspace_server.py` 中的 `ASSETS`。

在某個檔案加入 `ASSETS` 之前就啟動的伺服器，對該檔案會傳回 404。
該頁面會維持英文。`i18n.js` 不存在時，`workspace.js` 會定義英文的備援。

## 詞彙表

詞彙表位於 `zh-CN.server.js` 的開頭。每個檔案都使用其中的術語。
繁體中文的詞彙表位於 `zh-TW.server.js` 的開頭，下表列出其中的用語。

| 英文 | 繁體中文 |
| --- | --- |
| evidence link | 證據連結 |
| concept catalog | 概念目錄 |
| semantic layer | 語意層 |
| release | 發布版本 |
| passage | 段落 |
| restricted reader | 受限讀者 |

## 遮罩與中文文字

識別碼遮罩使用 ASCII 字元類別。
識別碼緊鄰中文文字而中間沒有空格時，仍會被視為一個語彙單元，並會被遮罩。
請參閱[存取與遮罩](access-and-masking.md)。
