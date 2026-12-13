# 部署

工作區以 AMP 的形式提供，在 Cloudera AI 上執行。
AMP 會建立兩個作業和兩個應用程式。
作業負責建置 Python 環境和示範狀態。一個應用程式負責提供工作區，另一個應用程式負責提供本文件網站。

!!! warning "尚未在真實工作區上測試"
    AMP 尚未在真實的 Cloudera AI 工作區上執行過。
    相依套件鎖定檔記錄的是一個測試過的 macOS arm64 環境。Linux 上的安裝尚未測試。
    應用程式 Proxy 的公開主機設定，在實際執行之前只是假設。

## AMP 建立的項目

```mermaid
flowchart LR
  J1[作業 1<br/>setup_environment<br/>不呼叫模型提供者] --> J2[作業 2<br/>prepare_demo<br/>實際呼叫 Mistral]
  J2 --> APP[應用程式<br/>Semantic Workspace]
  DOCS[應用程式<br/>Semantic Workspace docs<br/>無相依]
  J1 -.建立.-> V[(venv)]
  J1 -.建立.-> AC[(應用程式副本)]
  J2 -.建置.-> ST[(狀態目錄)]
  APP -.讀取.-> ST
```

| 步驟 | 指令碼 | 用途 | 資源 |
| --- | --- | --- | --- |
| 應用程式 `Semantic Workspace docs` | `cai/start_docs.py` | 在自己的小型 venv 中以 `mkdocs build` 建置本文件網站，並在 `CDSW_APP_PORT` 上提供服務。它不依賴任何作業，也不呼叫模型提供者 | 1 CPU、2 GB |
| 作業 `setup_environment` | `cai/setup_environment.py` | 將 `requirements-v2.lock` 和 `pgserver` 安裝到 venv；將程式碼複製到應用程式資料夾；下載固定版本的 AdventureWorks 範例並建置其資料表；檢查 PostgreSQL 工具與匯入 | 2 CPU、8 GB、逾時 45 分鐘 |
| 作業 `prepare_demo` | `cai/prepare_demo.py` | 擷取兩個資料集中已登錄的來源，並建置各自的概念目錄 | 2 CPU、8 GB、逾時 90 分鐘 |
| 應用程式 `Semantic Workspace` | `cai/start_app.py` | 在 `CDSW_APP_PORT` 上提供工作區，使用示範狀態中的私有 PostgreSQL | 2 CPU、8 GB |

文件應用程式是第一個工作。它不等待任何作業，也不讀取工作區狀態。

執行階段是 PBJ Workbench 編輯器，搭配 Python 3.12 核心，Standard 版本。

在啟動頁面上：

- 如果頁面提示建議的執行階段不存在，請手動選擇 PBJ Workbench、Python 3.12 和 Standard。
- 關閉 **Enable Spark**。工作區不使用 Spark；當 Spark 附加元件無法使用時，第一個步驟會失敗。
- `MISTRAL_API_KEY` 不能留空，啟動頁面會拒絕空值。

設定指令碼會為自己的指令關閉執行階段預設的 pip「使用者層級安裝」（`PIP_USER=0`），因為 pip 無法在 venv 中進行「使用者層級」安裝。

`setup_environment` 不呼叫任何模型提供者。重新執行是安全的。執行 `git pull` 之後，請重新執行它。
`prepare_demo` 可以接續執行。它大約需要 15 分鐘。
重新執行 `prepare_demo` 之前，請先停止應用程式，因為狀態只有一個鎖。

## 資料夾

所有資料夾都位於 `/home/cdsw` 底下。這是作業和應用程式唯一共用的資料夾。

| 資料夾 | 內容 |
| --- | --- |
| `/home/cdsw` | AMP 的簽出目錄 |
| `/home/cdsw/.venv-semantic-workspace` | venv |
| `/home/cdsw/.semantic-workspace-app` | 作業和應用程式執行時所用的應用程式副本 |
| `/home/cdsw/.semantic-workspace-state` | 私有 PostgreSQL、證據索引、目錄、連線 |

應用程式副本的存在只有一個原因。
伺服器拒絕使用位於存放庫內的狀態資料夾，而在 Cloudera AI 上，存放庫就是 `/home/cdsw` 本身。

### 狀態目錄

| 路徑 | 內容 |
| --- | --- |
| `pgdata/` | 私有 PostgreSQL 的資料目錄 |
| `mapped-evidence/chunk-index/` | LanceDB 區塊索引 |
| `mapped-evidence/embedding-cache/` | 快取的嵌入向量 |
| `connections.json` | 寫入目標的設定，僅擁有者可讀取 |

PostgreSQL 16 來自 `pgserver` wheel。它不需要 root 權限，也不需要 Docker。
沒有 PostgreSQL 工具時，伺服器仍會啟動，但為唯讀模式，沒有審核、證據或回答。

## 環境變數

### 在 AMP 資訊清單中宣告

| 變數 | 必要 | 預設值 | 說明 |
| --- | --- | --- | --- |
| `MISTRAL_API_KEY` | 是 | — | Mistral API 金鑰。屬於機密。從不列印。 |
| `MISTRAL_OCR_MODEL` | 否 | `mistral-ocr-4-1` | OCR 模型 |
| `MISTRAL_AUDIO_MODEL` | 否 | `voxtral-mini-transcribe-3` | 上傳音訊所用的轉錄模型。未設定時，程式碼的預設值是 `voxtral-mini-2602`。 |
| `DEMO_HOLD_OUT` | 否 | `MFG-114` | 以逗號分隔的來源鍵。`prepare_demo` 不處理這些來源，留給現場擷取。留空則準備所有來源。 |
| `V2_ICEBERG_ROUTE` | 否 | 空 | `trino` 會透過 Cloudera Lakehouse Engine (Trino) 將已確認的列寫入 Iceberg |
| `V2_TRINO_URL` | 否 | 空 | Trino 端點的 HTTPS URL |
| `V2_TRINO_CA` | 否 | 空 | Trino 端點的 CA 憑證組合，位於專案內 |
| `CDE_TOKEN` | 否 | 空 | Trino 路徑使用的工作負載權杖（JWT）。屬於機密。從不列印。 |
| `V2_PROVIDER_BASE_URL` | 否 | 空 | 所有模型呼叫（對話、OCR、轉錄、嵌入）的基底位址，例如 `http://host:8000/v1`。位址必須以 `/v1` 結尾。位址錯誤時，伺服器在啟動時就會停止。留空則沿用 Mistral。 |
| `V2_CHAT_BASE_URL` | 否 | 空 | 僅供對話呼叫使用的基底位址。優先於 `V2_PROVIDER_BASE_URL`。 |
| `V2_OCR_BASE_URL` | 否 | 空 | 僅供 OCR 使用的基底位址。優先於 `V2_PROVIDER_BASE_URL`。 |
| `V2_TRANSCRIBE_BASE_URL` | 否 | 空 | 僅供轉錄使用的基底位址。優先於 `V2_PROVIDER_BASE_URL`。 |
| `V2_EMBED_BASE_URL` | 否 | 空 | 僅供嵌入使用的基底位址。優先於 `V2_PROVIDER_BASE_URL`。嵌入空間改變後，需要建立新的索引。 |
| `V2_EMBED_MODEL` | 否 | 空 | 嵌入模型名稱；預設為 `mistral-embed`。嵌入空間改變後，需要建立新的索引。 |
| `V2_EMBED_DIMENSION` | 否 | 空 | 嵌入維度；預設為 `1024`。嵌入空間改變後，需要建立新的索引。 |

OCR 和轉錄沿用 Mistral 格式的請求，因此其位址必須支援這種請求格式。API 金鑰設定的名稱不變；若伺服器不需要驗證，可設定任意值。

### 由 Cloudera AI 注入

| 變數 | 用途 |
| --- | --- |
| `CDSW_APP_PORT` | 應用程式的連接埠。伺服器在此連接埠上綁定回送位址。本機預設值：8137。 |
| `CDSW_DOMAIN` | 與子網域 `semantic-workspace` 組合後，得出公開主機 |

### 由啟動指令碼設定

| 變數 | 用途 |
| --- | --- |
| `V2_PG_BIN` | `pgserver` 所提供的 PostgreSQL 工具所在資料夾 |
| `V2_ALLOWED_HOSTS` | 伺服器在 `Host` 標頭中接受的公開主機名稱 |

### 選用的調校項目，由程式碼讀取

| 變數 | 預設值 | 說明 |
| --- | --- | --- |
| `V2_ANSWER_MODEL` | `mistral-small-2603` | 回答規劃與讀取所用的模型 |
| `V2_INTERPRETER_MODEL` | `mistral-small-2603` | 管線 A 的決策模型 |
| `V2_INTERPRET_PROMPT` | `interp-v3` | 管線 A 的決策提示詞 |
| `V2_CANDIDATE_VARIANT` | `two_step` | 候選方法 |
| `V2_SHORTLIST_POOL` | 60 | 第一步清單的大小 |
| `V2_WHOLE_CATALOG_MAX` | 150 | 目錄大小不超過此值時，提供整個目錄 |
| `V2_SHORTLIST_EXTRA` | 0 | 額外加入候選清單的候選數 |
| `V2_INTERPRET_WORKERS` | 4 | 平行判斷呼叫的數量 |
| `V2_MAX_LINKED_CHUNKS` | 256 | 每個來源解讀的區塊數 |
| `V2_FIELD_PASSAGES` | 開啟 | `0` 會關閉欄位段落 |
| `V2_ASK_CATALOG` | `published` | 設為其他任何值，回答就不再讀取已發布的目錄 |
| `V2_LINK_FIXES` | 關閉 | `1` 會為連結開啟較新的段落切分與記錄鍵規則。版本設定檔將它設為 `1` |
| `V2_LINK_P2` | 關閉 | 未設定即關閉。`1` 會開啟第二輪連結改進：對敘述文字逐值追問、含 3 個以上數值的段落最多 8 個連結、明細項目的記錄鍵，以及每個連結的檢查改用較寬鬆的「否」。以逗號分隔的 `prose`、`cap`、`linekeys`、`verify` 清單只開啟列出的項目。版本設定檔將它設為 `1` |

追蹤和安全規則預設關閉，設定後才會開啟。

| 變數 | 預設值 | 說明 |
| --- | --- | --- |
| `V2_TRACE_DIR` | 未設定 | 存放追蹤檔案的資料夾，每個 span 一行 JSON。未設定即不追蹤 |
| `PHOENIX_COLLECTOR_ENDPOINT` | 未設定 | Phoenix 收集器的位址。追蹤也會傳送到那裡 |
| `PHOENIX_API_KEY` | 未設定 | Phoenix 收集器開啟登入時所需的金鑰。從不列印 |
| `V2_TRACE_CONTENT` | 未設定 | `full` 會記錄問題、段落和回覆的文字。預設只記錄識別碼、計數、模型名稱和耗時 |
| `V2_TRACE_UI_URL` | 未設定 | 追蹤介面的位址（http 或 https）。管理頁面和提問回覆會連結到它。位址錯誤時，伺服器在啟動時就會停止 |
| `V2_GUARD_MODEL` | 未設定 | 提問使用的安全檢查模型。它在回答執行前檢查問題，並在回覆送出前檢查回覆。未設定即安全規則不生效 |
| `V2_GUARD_CARDS_OFF` | 未設定 | 預設值：要關閉的規則卡編號，以逗號分隔。管理員可在「安全規則」管理頁逐張開啟或關閉規則卡，該已儲存的選擇優先於此設定。清單，例如 `off_topic,personal_data`。已關閉的規則卡不會送給檢查模型，也不會被回報。未知編號會被忽略，並顯示在「安全規則」頁。某一階段的規則卡全部關閉時，該階段不呼叫檢查模型，狀態為 `inactive`。填入 `secret_leak` 只移除模型規則卡：對回覆中已設定密鑰的程式碼檢查仍然有效 |

Phoenix 收集器預設開啟登入。沒有金鑰時，它會拒絕追蹤，追蹤頁面會顯示收集器拒絕接收追蹤。

追蹤需要套件的 `trace` 額外相依套件（鎖定檔已包含）。
追蹤中從不包含機密、例外訊息或堆疊追蹤。
違反安全規則時，回答會被一則通知取代。超出範圍卡片只會標記問題：回答照常傳回，並標示為 `flagged`。
安全檢查模型失敗或逾時時，回答照常傳回，狀態為 `not_checked`。
安全規則涵蓋 `/api/ask` 和 `/api/answer`。它們不涵蓋寫入預覽與確認的路由，也不涵蓋擷取時的文件文字。

## 版本設定檔

應用程式和 `prepare_demo` 作業啟動時會套用這些開關，與示範相同。專案設定中的同名變數會覆寫它們。其中不含 Iceberg 和 Trino 設定。空白的專案設定視為未設定；若要關閉某個開關，請將它設為 `0`。

| 開關 | 值 | 開啟的功能 |
| --- | --- | --- |
| `V2_AMENDMENTS` | `1` | 將編號條款切成各自的段落，並將修訂某條款或變更某個值的段落，連結到它所變更的定義；舊值會保留，角色為「earlier」，該連結會標記為待審核。不寫入任何檔案 |
| `V2_ASK_AGENT` | `1` | 提問代理迴圈 |
| `V2_ASK_ONTOLOGY` | `1` | 讓提問代理迴圈依鍵查詢一筆記錄，並從該記錄沿著給定本體的連結繼續查找 |
| `V2_ASK_VERIFY` | `1` | 檢查每個提問回答：問題所述的條件是否與規劃相符，以及引用的段落是否回答了問題；無法讀取的檢查一律不算通過 |
| `V2_CONCEPT_GATES` | `1` | 新概念先以候選身分等待，只有在文件中重複出現、附著於已知實體並通過投票後，才會進入審核；只使用已核准的概念 |
| `V2_DOC_CONCEPTS` | `1` | 沒有定義的已核准新概念會成為連結目標，並連結到語意層 |
| `V2_FORM_FIELDS` | `1` | 將任何語言的任何表單切分為「標籤加值」的段落 |
| `V2_FOUNDATION` | `1` | 讀取給定本體及其模型對應，讓連結採用其中宣告的記錄識別與關係；缺少這兩個檔案時，管線照舊執行 |
| `V2_LINK_VERIFY` | `flag` | 對模型未連結的帶標籤欄位再詢問一次；以此方式找到的連結會標記為待審核。不會重新檢查既有連結 |
| `V2_ONTOLOGY` | `1` | 針對每個目錄版本，在給定本體旁的新 Ossie 檔案中建立新的實體與連結，並隨目錄一起發布 |
| `V2_PROSE_PASS` | `1` | 對敘述文字中未連結的值再詢問一次，並忽略只是條款引用或屬於更長數字一部分的數字 |
| `V2_RECORD_KEYS` | `1` | 將段落中寫出的訂單、採購單和帳戶編號，比對到存有這些編號的資料表列 |
| `V2_TURN_PASSAGES` | `1` | 依發言輪次切分段落 |
| `V2_ZH_LINKING` | `1` | 支援中文的連結：正規化的日期和數字、供檢索用的英文釋義，以及中文實體詞 |
| `V2_ZH_SOURCES` | `1` | 將中文製造合約加入來源 |
| `V2_DECISION_MODEL` | `mistral-medium-2604` | 決定連結的模型 |
| `V2_LINK_FIXES` | `1` | 第一輪連結改進：較新的段落切分與記錄鍵規則 |
| `V2_LINK_P2` | `1` | 第二輪連結改進：對敘述文字逐值追問、含 3 個以上數值的段落最多 8 個連結、明細項目的記錄鍵，以及每個連結的檢查改用較寬鬆的「否」 |
| `V2_SHORTLIST_MODEL` | `mistral-medium-2604` | 為候選項目建立候選清單的模型 |
| `V2_ASK_ROUTE` | `one` | 問答先做一次路由呼叫，選擇直接路徑、彙總路徑或代理迴圈。`0` 使用先前的單一計畫鏈路 |
| `V2_GATE3_EXAMPLE_UNIT` | `1` | 概念檢查依範例的單位判定新概念的類型 |

## Proxy 主機設定

伺服器只接受同源請求。
在 Cloudera AI 應用程式 Proxy 之後，瀏覽器使用的是應用程式的公開主機。
伺服器必須知道這個主機。

`cai/start_app.py` 以已列出的主機，加上 `semantic-workspace.<CDSW_DOMAIN>`，組成 `V2_ALLOWED_HOSTS`。
它會在啟動時列印結果。
如果公開主機不同，請在專案設定中將 `V2_ALLOWED_HOSTS` 設為正確的名稱。
`SEMANTIC_WORKSPACE_SUBDOMAIN` 可變更子網域部分。

## 模型提供者流量

Mistral 會收到每個已處理檔案的內容。
`prepare_demo` 會傳送兩個資料集中已登錄的來源。
應用程式會傳送上傳的檔案、用於連結的段落，以及用於回答的問題。

## 存取

示範帳號是模擬的。它們沒有密碼。
請讓應用程式只在專案內使用。
請參閱[存取與遮罩](access-and-masking.md)。

## 選用的 Iceberg 寫入

設定 `V2_ICEBERG_ROUTE=trino`、`V2_TRINO_URL` 和 `CDE_TOKEN` 之後，已確認的寫入也會透過 Trino 寫入 Iceberg。
這時產生的 Spark 作業只供下載。
請參閱[資料表列](output-c.md)。

Cloudera Data Engineering 的連線也可以在工作區中設定，儲存在 `connections.json`。
以存取金鑰登入時，會用 `cdp` CLI 將金鑰組換成工作負載權杖。
這項交換尚未對實際服務執行過。

## 管理頁面

管理員帳號會在左側選單看到「管理」群組。這三個頁面都是唯讀的。若要變更，需透過上述設定進行，並重新啟動。

| 頁面 | 顯示內容 |
| --- | --- |
| 追蹤與監控 | 追蹤是否開啟及其傳送位置、追蹤介面的連結，以及過去 24 小時的執行記錄，含狀態、耗時、模型呼叫次數和安全檢查結果 |
| 安全規則 | 安全檢查模型，以及針對問題和回答的預建卡片。每張卡片顯示它檢查的內容，以及它會攔截或只會標記 |
| 模型 | 每種角色（對話、OCR、轉錄、嵌入）的位址、模型名稱和金鑰狀態，並附有「測試」按鈕 |

這些頁面從不顯示金鑰、標頭或完整位址。「測試」按鈕只向模型提供者要求模型清單，不會呼叫任何模型。
在提問頁面上，若安全規則攔截、標記了某個回答，或無法檢查它，該回答會顯示一個標籤。

## 尚未測試的項目

| 項目 | 狀態 |
| --- | --- |
| 在真實 Cloudera AI 工作區上的 AMP | 尚未執行 |
| 搭配實際安全檢查模型的安全規則卡片 | 尚未執行 |
| 與 Docker 容器並行的 Phoenix 收集器 | 尚未執行 |
| Mistral 以外的模型提供者位址 | 尚未執行 |
| 鎖定檔在 Linux 上的安裝 | 尚未測試 |
| 由 `CDSW_DOMAIN` 得出的公開主機 | 假設 |
| 以存取金鑰登入 | 尚未對實際服務執行 |
| 以 Spark 作業寫入 Iceberg | 在一個環境中提交兩次；遭目錄拒絕 |
| 以 Trino 寫入 Iceberg | 在一個環境中實際執行過 |
