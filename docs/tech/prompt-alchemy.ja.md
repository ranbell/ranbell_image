# プロンプト錬成 — 技術リファレンス

**Ranbell Image v0.6.0**

プロンプト錬成スタジオが、参照画像からプロンプトを作るまでの仕組みです。ジョブとストリーム、2つの経路
（ムードボードからタグを書く経路と、画像を1枚ずつ設計図に読む経路）、重みによる配合、整形、最後の見直し、
文章の執筆、描画後の読み返しを扱います。使い方は [クリエイターガイド](../guide/prompt-alchemy.ja.md) を参照してください。
English: [prompt-alchemy.md](prompt-alchemy.md)

コードの場所は行番号ではなく関数名で示します（行は動きますが、名前は残ります）。

---

## ファイル

| ファイル | 役割 |
|---|---|
| `backend/app/api/ai.py` | ルート `/api/ai/refine`・`/refine/directions`・`/refine/{job_id}/stream`、`RefineRequest`、タグのスタイルの指示（`_STYLE_INSTRUCTIONS`・`_build_vlm_prompt`） |
| `backend/app/jobs/runners.py` | `run_refine_prompt`（1回の錬成の全体）、`run_refine_directions`、`run_sheet_check` |
| `backend/app/prompt/tag_merge.py` | 複数画像の WD14 タグ → 重み付きの1つの文脈（`_build_weighted_wd14_context`）、除外タグ |
| `backend/app/prompt/visual_spec.py` | 自然文スタイルのビジュアルスクリプト（長さ・ラベル付きの項目・解析） |
| `backend/app/prompt/scene_sheet.py` | 設計図：読み取り・正規化・統合・パッチと固定・混成・演出・台帳・最後の見直し・執筆・照合 |
| `backend/app/prompt/mix.py` | 重み付きの WD14 の特徴による、複数の参照の配合 |
| `backend/app/prompt/shaping.py` | 配合・タグの配置・演出・小道具を1回の呼び出しで頼み、それぞれ専用の入口で適用する |
| `backend/app/prompt/props.py` | 小道具：そのまま・シンプル化・精緻化 |
| `backend/app/prompt/moss.py` | MOSS-Image：キャプション・レイアウト（JSON の箱）・その並び順のタグ |
| `backend/app/ai/tile_image.py` | タグのスタイル用のムードボード（`create_tile_image`、1008 px） |
| `frontend/src/components/refine/` | `SceneSheetEditor.vue`（設計図・タブ・固定）、`RefineSteps.vue`（段階の図） |

---

## ジョブとストリーム

```mermaid
sequenceDiagram
  participant UI as スタジオ
  participant API as /api/ai/refine
  participant SP as スプーラー（PROMPT レーン）
  participant RUN as run_refine_prompt
  UI->>API: POST RefineRequest
  API->>SP: submit(PROMPT, run_refine_prompt, group_id)
  API-->>UI: job_id, group_id
  UI->>API: GET /refine/{job_id}/stream（SSE）
  RUN-->>UI: phase · think · token · 結果のイベント
  RUN->>SP: submit(GENERATION, 描画, 同じ group_id)［自動投入］
```

- `POST /api/ai/refine` は、`run_refine_prompt` を `group_id`（`refine:xxxxxxxx`）付きで **PROMPT** レーンに積みます。
  あとで積む描画にも同じ印が付くので、1回の錬成はコントロールルームで **1つの作業のまとまり** になり、キャンセルでまとめて止まります。
  印は情報だけで、ジョブが互いを待つことはありません（親が子を待つと、描画の間ずっとレーンを握ってしまうため）。
- トークンはジョブごとの `asyncio.Queue` に入り、`GET /refine/{job_id}/stream` が読みます。接続が切れてもジョブは止めず、
  キューも残す（`keep_queue_on_disconnect`）ので、ブラウザを再読み込みしても錬成につながり直せます。終わったジョブのキューは、
  しばらくして片付けます（`_reap_refine_queues`）。
- イベントの種類：`phase`（`refine.phase.*` の段階名：`readingScene`・`mergingSheets`・`shapingScene`・`reconstructingScene`・
  `writingDescription` など）、`think`（途中のモデルの出力。思考欄に表示）、`token`（書かれていくプロンプト）、
  そして結果（プロンプト・ネガティブ・設計図と台帳）。モデルの呼び出しはそれぞれ時間を測り、合計と各段階の割合をログに出します。
- モデルのクライアントは `ollama.for_feature("refine")` です。Ollama なら `refine_model`（空なら `vlm_model`）、
  錬成を外部の OpenAI 互換サーバーに向けていれば、そのサーバーです。

---

## 2つの経路

| | タグの経路 | 設計図の経路 |
|---|---|---|
| スタイル | `natural`・`danbooru`・MOSS の `tags` | `detailed`（Krea 2）・MOSS の `caption` / `layout` |
| モデルが見るもの | すべての参照をまとめた1枚のムードボード（`create_tile_image`） | 重みが 0 でない参照を **1枚ずつ**、元の解像度で |
| 重みが効く先 | WD14 タグの割り当てと矛盾の解決 | 配合の計画と、重み付きの WD14 のレシピ |
| 出力 | タグ／タグ＋ビジュアルスクリプト | 設計図から書いた文章／MOSS のキャプションかレイアウト |

どちらの経路でも、先に次を行います。

- **直接バイパス** —— `direct_prompt` があればモデルは呼ばず、後処理に回し、自動投入なら ComfyUI に送ります。
- **指示** —— `instruction_mode`：`none` はそのまま渡し、`basic` は絵に描く文字（`text "X"`）を正規表現で取り出し、
  `enhanced` はさらにモデルが指示を仕分けします。翻訳の段階はありません（モデルは日本語を読みます）。
- **参照の seed** —— `use_ref_seed` と自動投入のとき、1枚目の参照画像の seed を使います。

---

## タグの経路

1. **WD14 の文脈** —— `_build_weighted_wd14_context` が、参照の WD14 タグを、共通のもの（平均確度で並べ、`wd14_common_ratio` まで）と、
   各画像に固有のもの（重みに比例した割り当て、`wd14_unique_count`）に分けます。トークンの重なりで、矛盾するもの
   （`blonde_hair` と `black_hair`）の軽い側を外します。役割（`both` / `style` / `content`）で、画像のどのタグを数えるかが決まります。
2. **矛盾タグ除外**（`suppress_conflict_tags`） —— 指示と矛盾する WD14 タグを、モデルの呼び出し（`_find_conflict_tags`）で見つけて外します。
3. **トランスミュート**（`divergence`、0〜1） —— 共通タグの固定を緩め（`common_ratio × (1 − 0.7·divergence)`）、
   変異のタグを選びます（`_sample_mutation_tags`）。0.5 を超えると、参照のタグを入れ直しません。
4. **感情シフト** —— 参照の主な感情と、目標の感情を示し、雰囲気・光・色・空気をそちらへ書き換えさせます。
5. **執筆**
   - `danbooru`：`_STYLE_INSTRUCTIONS["danbooru"]` で VLM を1回呼びます（人数を先頭に、1つの場面に、コラージュのタグは禁止、カテゴリごとに 80〜120 タグ）。
   - `natural`：2段階です。1段目はタグだけを書かせ、人数のタグと WD14 の必須タグをコードで戻します（`_ensure_subject_anchor`・`_inject_wd14_must_tags`）。
     2段目は **ビジュアルスクリプト**（`visual_spec.py`）：タグを織り込んだ文章と、ラベル付きの項目。長さは `prose_paragraphs` で 3〜7 段落です。
     `variation_count` を 2〜3 にすると、2段目を温度を上げながら（0.5 / 0.8 / 1.1）書き直します。
   - MOSS の `tags`：danbooru のタグを、MOSS-Image の並び順と綴りにします（`moss.compile_tags`）。
6. **ネガティブ** —— `negative_prompt` のとき、POSITIVE / NEGATIVE のラベル付きの答えを解析します。

---

## 設計図の経路

```mermaid
graph TD
  R["各参照<br/>(重み > 0)"] -->|"sheet_prompt · VLM"| S1["設計図たち"]
  S1 -->|"normalize_sheet<br/>build_mix_plan · merge_sheets"| S2["1枚の設計図"]
  S2 -->|"混成（世界の扱い = 混成）"| S3
  S2 --> S3["設計図"]
  S3 -->|"shaping.shape_prompt<br/>配合 · 配置 · 演出 · 小道具"| S4["整えた設計図"]
  S4 -->|"patch_prompt（言葉で直す）"| S5
  S4 --> S5["設計図"]
  S5 -->|"reconstruct_prompt · VLM<br/>参照 + 台帳"| S6["まとめ直した設計図"]
  S6 -->|"script_prompt · finish_script"| P["文章／MOSS のキャプション・レイアウト"]
```

### 設計図

名前の付いた **箱** の JSON です。画材・塗り・場所・前景/中景/背景（`layers`）・小道具・光・カメラ・見える文字・
`unclassified`（どの箱にも入らなかった WD14 タグ）と、人物ごとの項目（誰か・位置・`signature`（そのポーズらしさ）・
今していること・手・顔・髪・服など）。`normalize_sheet` が既知の箱を文字列として残し、人数と人物の数を合わせます。

### 読み取り

`sheet_prompt` は、VLM に **1枚** の画像について箱を埋めさせます。指示、文字、画材（`visual_medium`：参照から判定・アニメ・実写。
Krea 2 は画材が書かれていないと写真に寄るため）、そして必要なら **WD14 の手がかり**（`wd14_hints`）を添えます。手がかりは、
その画像のいちばん確度の高いタグを推薦として渡すもので、読み手は覆してかまいません。`wd14_hint_min_score` より低いタグは、
先にコードで外します。作り直し（restage）のときは、読み手が陥りそうな **定番のポーズ** も挙げさせ、演出でそれを避けます。
画面で直した設計図（リクエストの `sheet`）は、読み直しません。

### 複数の参照

- `build_mix_plan` が重みを、画像ごとの割合・帯・箱の持ち主にします。いちばん重いものが **主役** で、人物を出します。
  `merge_sheets` が1枚の設計図を作り、各箱の出どころを記録します。`combine_mode`：`merge` は人物を1人にまとめ、`coexist` は全員を残します。
- **特徴による配合**（`mix.py`）：タグの経路の重み付き WD14 の分析を、そのままレシピにします。`build_recipe` が、重みが絵に入れる特徴を選び、
  整形の呼び出しでそれを配置させ（`mix_rules`）、それでも足りないものは `force_in` が `unclassified` に入れます。
  文章は割合では押し込めませんが、特徴なら押し込めます。
- **混成**（`world_mode = fuse`）：`pick_ingredients` が各画像の WD14 タグを材料として取り出し（1枚なら異質な語彙を）、
  `fuse_prompt`・`apply_fusion` が場面に溶け込ませます。`divergence` が混ざり具合です。人物の同一性は保ちます。

### 1回の呼び出しで整える

`shaping.shape_prompt` は、最大4つの部分をまとめて頼みます。**配合**、残ったタグの箱への **配置**（`place_rules`）、
**演出**（`staging`：`read` / `move` / `restage`、`stage_rules`）、**小道具**（`props_mode`：`keep` / `simplify` / `elaborate`、`props.props_task`）。
開発機での実測では、別々の7回の呼び出しが、同じ設計図をそのたびに考え直すことにトークンのほぼ半分を使っていました。1回にまとめると、
その読み取りを共有できます。`apply_shape` は、各部分を **専用の入口** から順に適用します（`apply_mix`・`apply_placement`・`apply_staging`・`apply_props`）。

### 入口と固定

モデルは提案し、決めるのはコードです。変更はすべて、`apply_patch` かその範囲を限った版を通るパッチです。

- 固定した箱と人物（`locked`、画面の 🔒）への変更は断ります
- 入口は自分の範囲しか触れません（`scope_locks`・`direction_locks`）。演出は人物の動きを変えても、誰なのかは変えません。演出案は1つの観点だけを変えます。
  混成と演出案は、人物を足しも減らしもしません
- 書かれなかった項目は元の値のまま。1つの物は1回だけ。書き換えても同じ物のまま。シンプル化は減らすだけ
- 断ったものと落としたものは、すべて思考欄に出します

### 台帳と最後の見直し

読み取りのあとの各段階は、**台帳** に1行を足します（`ledger_step`：どの段階で、何のために、何を変えたか）。どこかの段階が設計図を変えたときは、
`reconstruct_prompt` が VLM に **参照画像と台帳** を見せ、1枚の筋の通った絵としてまとめ直させます（`rebuild_rules`：1つの出来事、
1つの人数、1人に1つの体、足場、1つの場所、参照どおりのポーズ）。`apply_reconstruction` が答えを適用し、言葉を濁した箱
（「桟橋か埠頭」、`hedged_boxes`）はこのとき開きます。各段階が自分の箱しか変えず、設計図全体を絵と見比べる段階がなかったために作ったものです。

### 言葉で直す・演出案

- **言葉で直す**（`sheet_instruction`）：`patch_prompt` が1行をパッチにします。書いた箱だけが変わります。
- **演出案**（`POST /refine/directions`、`run_refine_directions`、PROMPT レーン）：観点ごとに1回ずつ呼びます —— `light`・`camera`・`moment`・`world`。
  `direction_prompt` を使い、`avoid` にこれまでの案の題を入れて「もう一度」にします。選んだ案は `apply_direction` で適用します。
- どちらも、参照画像を読み直さずに文章を書き直します。

### 執筆

- Krea 2：`script_prompt` は、被写体のまとまりごとに1段落の、属性を持ち主に結びつけた、タグ・箇条書き・markdown を使わない文章を頼みます
  （Krea 自身の書き方の指針）。長さは `prose_paragraphs` です。`finish_script` は、書き手が残したタグの書き方を消し（`clean_script`）、
  落とした内容を戻します。`uncovered` は、文章が触れていない設計図の箱を挙げます。`emphasise` は、強調する箱を指定します（読み返しから）。
- MOSS-Image：`caption` は同じ書き手を MOSS の決まりで使います。`layout` は、箱をコードで挙げ（`layout_items`）、それぞれの位置を書き手に頼み
  （`layout_prompt`）、MOSS-Image の JSON に組み立てます（`compile_layout`、中心が原点のピクセル）。見える文字にかなが入っていれば注意を付けます（`kana_note`）。
- 見える文字は、引用付きの文として織り込みます。

---

## プロンプトのあと

- **後処理**（タグのスタイル）：管理画面の `prompt_removal_tags` を外し、`text "X"` を最後に足します。文章の出力は、カンマで切りません。
- **自動投入**：変奏ごとに1つの描画を、同じ `group_id` で GENERATION レーンに積みます。ワークフロー、ノード ID（`positive_node_id` / `negative_node_id`）、
  `batch_count`、seed を使います。プロンプトが空になった錬成は、送らずに断ります。

### 読み返し

作成記録に設計図を持つ描画が保存されると、`run_sheet_check` を **EVALUATION** レーン（コントロールルームの表示は ALIGNMENT）に積みます。
このレーンは GENERATION・PROMPT・EMBEDDING が動いている間は自動で止まるので、読み返しはカードが空くのを自然に待ちます。
VLM が描いた絵を設計図と照らし合わせ、`compare_sheets` が絵に出なかった箱を返します。結果は詳細パネルに出て、**これを強調して再生成** は
同じ設計図を `emphasise` 付きで送り直します（読み直しはしません）。レーンを止めているとき、または実行時の設定 `auto_sheet_check` がオフのときは行いません。

---

## モデルと設定

| 設定 | 場所 | 効果 |
|---|---|---|
| `refine_model` | 管理 → 設定 | 錬成・演出案・読み返しに使う Ollama のモデル。空なら `vlm_model`。画像を読む段階がある |
| 外部 LLM サーバ | 管理 → 設定 | 錬成（とインスパイア）を OpenAI 互換のサーバーで動かす。モデルの一覧と既定の温度はサーバーのもの（`temperature: null` は送らない） |
| `num_ctx` | リクエスト | Ollama のコンテキスト。外部サーバーでは使わない |
| `prompt_removal_tags` | 管理画面 | プロンプトに書かないタグ |
| `auto_sheet_check` | 実行時の設定 | 設計図のスタイルで描いた絵を読み返す（既定はオン） |

## 補足

- WD14 の使い方は段階で違います。タグの経路では、タグがプロンプトを組み立てる文脈そのものです。設計図の経路では、**手がかり** は読み手が覆してよい推薦
  （`wd14_hint_min_score` で選別）ですが、**配合のレシピ** は必ず入れます。設計図に足りない重み付きの特徴は `unclassified` に入ります（`mix.force_in`）。
  文章だけでは、軽い参照の特徴が絵に届かなかったためです。
- `tag_merge.py` は Inspire / 錬成の資産で、Muse は使いません。
