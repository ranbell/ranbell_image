# LoRA — 技術リファレンス

**Ranbell Image v0.6.0**

LoRA バケット、キャプション、学習前診断、データセットの書き出し、学習コンテナ、比較シートがどう組み合わさっているかをまとめます。
使い方は [LoRA の作り方](../guide/lora.ja.md) を参照してください。English: [lora.md](lora.md)

---

## 全体の構成

ranbell はデータセットを用意し、結果を比べるところまでを受け持ちます。学習はしません。学習器はアプリの外
（[external/musubi](../../external/musubi/README.ja.md)）にあり、両者が共有するのはフォルダ1つだけです。

```mermaid
flowchart LR
  G[ギャラリー] -->|画像| B[(lora_buckets)]
  B --> C[キャプションジョブ<br/>ALIGNMENT（EVAL）レーン]
  C -->|描写: VLM| C
  C -->|抜き取り: LLM| B
  B --> D[学習前診断<br/>要求のたびに計算]
  B --> E[書き出しジョブ<br/>SYNC レーン]
  E --> F[/書き出し先<br/>/mnt/lora_export/]
  F --> M[external/musubi<br/>train · status · publish]
  M --> L[/ComfyUI の loras/]
  L --> S[シートのジョブ<br/>GENERATION レーン]
  S --> SH[(lora_sheets)]
  S -->|画像| G
```

| 部品 | コード | 動く場所 |
|---|---|---|
| バケットとキャプション | `backend/app/lora/bucket.py`・`captioner.py`・`api.py` | ALIGNMENT（EVAL）レーン（`lora_caption`） |
| 対象モデル | `backend/app/lora/targets.py` | — |
| 学習前診断 | `backend/app/lora/diagnose.py` | リクエスト（重い部分はワーカースレッド） |
| 書き出し | `backend/app/lora/export.py` | SYNC レーン（`lora_export`） |
| 比較シート | `backend/app/lora/sheet.py`・`sheet_graph.py`・`sheet_grid.py`・`sheet_api.py` | GENERATION レーン（`lora_sheet`） |
| 学習器 | `external/musubi/work/bin/train_lora.py`・`train_status.py`・`publish_lora.py` | 専用のコンテナ |

バケットとシートは Qdrant（`lora_buckets`・`lora_sheets`）に payload だけで保存します。バケットごと・シートごとの
ジョブは `active.py`（`ActiveJobs`）で追いかけ、ジョブがまだあるかどうかはスプーラーを正とします。

---

## バケットの中の画像1枚

各画像は `full_caption`（VLM が見たもの）、`caption`（データセットに入るもの）、`status`、`edited`、`stale` を持ちます。

```mermaid
stateDiagram-v2
  [*] --> pending_describe: 追加
  pending_describe --> pending_strip: VLM が描写
  pending_strip --> done: LLM が学習対象を抜き取る
  pending_describe --> error
  pending_strip --> error
  error --> pending_describe: エラーをやり直す
  done --> pending_strip: 学習対象・トリガーの変更（手直しなし）
  done --> pending_describe: 対象モデルの変更・描写し直し
  done --> done: 手直し（edited = true）
```

- **手直しが優先です。** 作り直しは `edited` のキャプションに触れず、代わりに `stale` の印を付けます。
  「手直し分も作り直す」（`step: strip, force: true`）と「全部描写し直す」（`step: describe, force: true`）は置き換えます。
- **描写待ちの画像は、学習対象が変わっても描写待ちのままです。** 抜き取りは描写のあと、その時点の学習対象で行います。
  そうしないと描写がとばされ、古い全文が抜き取られます。
- **遅れて届いた結果は捨てます。** `apply_stripped` は、全文・トリガー・学習対象（`strip_setting`）が、抜き取りを始めたときと同じときだけ結果を保存します。
- トリガーは各キャプションの先頭に1回だけ付けます（`with_trigger`）。

### 描写

描写の指示は対象モデルが持っています（`targets.py`）。Krea 2 では、流れのある英文で書かせます。画材と画風を先に、
次に被写体ごと、そのあと物・場所・構図、そして**カメラ（高さ・向き・距離）を、普通の構図でも毎回**書かせます
（書かれない目の高さの正面は、ほとんどの画像に共通するので、トリガーが覚えてしまうため）。
画像に保存されたプロンプトと WD14 タグは、モデルが覆してよい手がかりとして添えます。

- 長辺が `VLM_MAX_SIDE` = 1536 px を超える画像は、向きを反映して縮小してから送ります。VLM は画素数に比例して画像トークンを使うためです。
- 出力は 1024 トークンまでです（`num_predict`。OpenAI 互換のサーバーでは `max_tokens`）。そこで切れた答えや、
  8000 字を超える答えはエラーにします（「the model may be looping」）。思考は求めないので、出力枠をほかに取られることはありません。
- 画像を読めないモデルは空の答えを返すので、その原因を書いたエラーにします。

### 抜き取り

テキストの呼び出し1回で、全文を学習対象を描写しない文に書き直させます（名前でも、見た目の特徴でも）。それ以外は書かれたとおりに残します。
色・塗り・線についての画風の学習対象は、描き方の言葉だけを消し、「dark brown hair」「a blue sweater」のような物の色は残します。
消した主語は「a woman」「the character」のような中立的な言葉に置き換えます。

---

## 学習前診断

`GET /api/lora/buckets/{id}/diagnosis`。要求のたびに計算し、保存しません（キャプションもタグも変わっていくため）。
モデルは呼びません。助言だけで、書き出しを止めることはありません。

| 項目 | 材料 | 判定（`diagnose.py` の定数） |
|---|---|---|
| **焼き付き予報** | WD14 タグ（スコア `TAG_MIN_SCORE` 0.35 以上）とキャプション | `BURN_PRESENT` 60 % 以上の画像にあり、そのうち `BURN_UNCAPTIONED` 70 % 以上のキャプションに書かれていないタグ。`MIN_IMAGES` 4 枚未満では判定しない。「覚えさせたい」（`absorb_ok`）で「意図どおり」になる |
| **トリガーが覚えるもの** | 全文とキャプションの比較 | 単語単位の差分。全文にキャプションより多くある間だけ「消えた」と数えるので、どこかに書き戻せば消える。言い換え（`sitting` → `sits`）・ストップワード・所有格・中立的な主語への置き換えは数えない。光・色と画風・画材の言葉に印。上位 `STRIP_TOP` 40 語 |
| ↳ 学習対象の確認 | 全文・キャプション | 学習対象の言葉をそのまま含む全文の数と、まだ含むキャプションの数 |
| ↳ その画像だけで抜かれた言葉 | 同じ差分 | ほかのキャプションでは消えていない言葉を `OWN_WORDS_MIN` 2 語以上失った画像 |
| **構図の偏り** | WD14 の分類：距離・高さ・向き・視線・姿勢・場所・時間帯 | 1つの値が全体の `SKEW_SHARE` 70 % 以上。不明は割合を下げる側に数える |
| **ほぼ同じ画像** | dHash（9×8 のグレー） | 違うビットが `DUP_DISTANCE` 6 以下 |

差分は（全文、キャプション）の組ごとにキャッシュします（`lru_cache`、4096）。バケット画面もポーリングのたびに、
全文の印付け（`removed` の位置、処理が済んだ行だけ）に同じ差分を使うためです。どちらかが `DIFF_MAX_TOKENS` 1500 トークンを
超える組は比較せず（`SequenceMatcher` は長いくり返しの文で数秒かかる）、`too_long` として数えます。

---

## データセットの形式

`ranbell-lora-dataset/1`。`export.write_folder` が書きます。

```
<書き出し先>/<slug>/
  <sha256>.png    画像（画素だけを書き直したもの）
  <sha256>.txt    キャプション（トリガーが先頭、1行＋改行）
  meta.json
```

| `meta.json` のキー | 意味 |
|---|---|
| `format` | `"ranbell-lora-dataset/1"` |
| `bucket_id` | このフォルダを持つバケット。ほかのバケットが上書きすることはない |
| `name`・`slug` | バケット名・フォルダ名 |
| `trigger`・`targets` | バケットの設定どおり |
| `target_model`・`caption_style` | 例：`"krea2"`・`"prose"`。学習器はこれで学習手順を選ぶ |
| `exported_at` | ISO 8601、UTC |
| `count` | 画像の枚数 |
| `items[]` | `image`・`caption`・`sha256`・`width`・`height`（向きを反映したあと）・`edited` |

- **画素だけ。** EXIF の向きと sRGB 以外の ICC プロファイルを画素に反映してから、新しい PNG として書きます。
  プロンプト・ワークフロー・EXIF・XMP・ICC は入りません。原本の置き場所もどこにも書きません。
- **一度に入れ替え。** 古いフォルダの横で組み立ててから rename で入れ替えるので、学習器が半分だけのセットを見ることはありません。
- **フォルダ名（slug）はバケット名に合わせて変わります**（`[a-z0-9_-]`、64 字、重なると `-2`）。前の名前のフォルダは残ります。
- zip（`GET …/export.zip`）は同じファイルを `<slug>/` の下に入れたものです。同じバケットの zip は1本ずつ作り、1時間を過ぎた一時ファイルは片付けます。
- 画像と同名の `.txt` の組を読む学習器なら、このフォルダをそのまま使えます（musubi-tuner、kohya sd-scripts、ai-toolkit など）。

---

## 学習コンテナ

[external/musubi](../../external/musubi/README.ja.md) は、書き出し先を `/work/datasets` に読み取り専用でマウントします。

- `train <フォルダ名>` は、`meta.json` を読み、全画像に空でないキャプションがあることとモデルのファイルを確かめ、カードを空け
  （ComfyUI に `POST /free`、Ollama に `keep_alive: 0`、そのあとプリセットの空き VRAM を待つ）、`dataset.toml` を書き、
  latent（sha ごと）とテキストエンコーダの出力（キャプションのハッシュごと）をキャッシュして学習します。
  VRAM 不足なら退避するブロックを 4 増やしてやり直します（26 まで）。
- 学習結果は `work/output/<フォルダ名>-<日時>/` に、`train.log`・`summary.json`・epoch ごとの LoRA として出ます。最後の epoch は番号なしです。
- `status` は tensorboard のログを読みます。`publish` は1つの epoch を、safetensors のメタデータから日時・セッション ID・ファイル名を消してコピーします（重みは1バイトも変えません）。
- 対象モデルを増やすには、`targets.py`（ranbell）に1件、`train_lora.py`（学習器）の `Recipe` に1件足します。
  [ターゲットモデルを増やすには](../../external/musubi/README.ja.md#ターゲットモデルを増やすには) を参照してください。

---

## 比較シート

シートは、LoRA の行 × strength の列を、1つのシード・プロンプト・モデル・描画設定で描きます。

- **render key** ＝（最終的なプロンプト、LoRA、strength）のハッシュ。strength 0 では LoRA を外すので、トリガーが同じ行どうしは
  0 の絵を1枚だけ共有します。「トリガーなし列」は、トリガーを外した strength 1 です。
- **描く順番**：共有の 0 の列を先に、そのあと行ごと（1つの LoRA を読み込んだまま、その strength を続けて描くため）。
  ジョブは1枚ごとに保存するので、止めたシートも描けた分は残ります。「続きを描く」は失敗した絵もやり直します。
- **グラフ**：対象モデルごとに ComfyUI の標準ノードで組みます（`sheet_graph.py`。Krea 2 は `LoraLoaderModelOnly`）。
  絵は共通の描画経路を通って、生成画像のフォルダ（`lora_sheet/`）に入り、シート・LoRA・strength を書いた `lora_sheet` の payload が付きます。
- **プレビュー**：シートごとに、描いている途中の最新の JPEG を 600 ms ごとに取りに来ます。`?after=<seq>` が今表示している絵と同じなら、
  step だけを付けて 204 を返します。
- **一覧**：各シートは一覧用の要約（`summary`、版番号付き）と一緒に保存し、一覧はその要約だけを読みます。
  所要時間の見積もりは、新しい 30 シートの中央値の中央値です。
- **PNG**：`sheet_grid.py` が表を組みます（60 MP を超えないようにマスを縮めます）。12 シートまでを積んだ PNG では、違う設定だけを見出しに出します。

---

## 共有のカード

アプリ・ComfyUI・Ollama・学習器は、1枚の GPU を共有します。[CLAUDE.md](../../CLAUDE.md) の決まりがそのまま当てはまります。

| 決まり | ここでは |
|---|---|
| GPU を使う処理はジョブスケジューラを通す | キャプションは ALIGNMENT（EVAL。描画中は自動で一時停止）、シートは GENERATION。学習は外なので、GENERATION レーンを手で止める |
| 描画の前に VLM を降ろす | シートの絵を積む前に、共通の描画経路が降ろす |
| VRAM を埋めるのは latent の大きさ | シートの絵は 4 MP まで |
| 画像を読めないモデルは黙って落ちる | 空の描写は、原因を書いたエラーにする |

### 上限

| | 上限 | 場所 |
|---|---|---|
| シートの絵 | 各辺 256〜4096 px、4 MP 以内、16 の倍数に丸める | `sheet.py` `_clean_sampling` |
| シートの描画設定 | steps 1〜100、cfg 0〜30 | 同上 |
| シートの形 | LoRA 16 行まで、strength 10 個まで（−2〜3）、160 枚まで、プロンプト 4000 字まで | `sheet.py` |
| 積んだ PNG | 12 シートまで | `sheet_api.py` |
| キャプション | 8000 字まで（手直しと VLM の答え）。VLM の答えは 1024 トークンまで | `api.py`・`captioner.py` |
| バケット | 名前 200 字まで、学習対象 64 語まで（1語 200 字まで） | `api.py` |

---

## API

すべて `/api/lora` の下にあり、ほかの `/api` と同じく API トークンの確認を通ります。

| メソッド | パス | 内容 |
|---|---|---|
| GET | `/targets` | 対象モデルとキャプションの書き方 |
| GET / POST | `/buckets` | 一覧（要約）／作成（画像つき） |
| GET / PATCH / DELETE | `/buckets/{id}` | 読む（画像ごとの `removed` の位置つき）／設定（名前 → フォルダ名、トリガー、学習対象、モデル、`absorb_ok`）／削除（書き出したフォルダは残る） |
| GET | `/buckets/{id}/diagnosis` | 学習前診断 |
| POST | `/buckets/{id}/images` | 画像を足す |
| DELETE | `/buckets/{id}/images/{sha}` | 画像を外す |
| PUT | `/buckets/{id}/images/{sha}/caption` | 手直し |
| POST | `/buckets/{id}/recaption` | `{sha256s, step: describe\|strip, force}`。空のリストは全画像 |
| POST | `/buckets/{id}/resume` ・ `/stop` | キャプション処理の再開／停止。待っている画像は待ったまま |
| POST | `/buckets/{id}/export` | フォルダへの書き出しを積む |
| GET | `/buckets/{id}/export.zip` | 同じ内容の zip |
| GET | `/sheet-options` | ComfyUI のモデル一覧・サンプラー・対象モデルの既定値・所要時間の見積もり |
| GET | `/sheet-prefill/{sha}` | ギャラリーの絵のプロンプト・シード・モデル・縦横比 |
| GET / POST | `/sheets` | 一覧（要約）／作成（と描画開始） |
| GET / PATCH / DELETE | `/sheets/{id}` | 読む／名前を変える／削除（ジョブも止める） |
| POST | `/sheets/{id}/render` ・ `/cancel` ・ `/duplicate` | 続きを描く／止める／シードを変えて複製 |
| GET | `/sheets/{id}/preview?after=` | 描いている途中の絵 |
| GET | `/sheets/{id}/grid.png` | シートの PNG |
| POST | `/sheets/stack.png` | 複数のシートを積んだ PNG |

---

## テスト

`tests/lora/`（GPU もモデルも不要）：画像の状態と手直し、LLM を差し替えたキャプション処理、学習前診断、書き出し
（画素だけの PNG・入れ替え・持ち主）、シート（グラフ・render key・上限・一覧の要約）、各ルート。
`external/musubi/tests/` は学習器のスクリプトを確かめます。
