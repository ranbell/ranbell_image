# Ranbell Image における Qdrant の使い方

## 設計思想：なぜ Qdrant に何もかも乗せるのか

ほとんどの Qdrant 導入事例では、Qdrant にベクトルを、リレーショナル DB にその他のデータを、と役割を分担します。このプロジェクトはそうしません。Qdrant が唯一の永続化レイヤーです。SQL データベースも Redis もアプリ設定用の JSON ファイルも存在しません。その理由を以下に説明します。

### 不変の原材料と、再生成可能な派生データ

このアーキテクチャは**イベントソーシング**や **Kappa Architecture** と同じ原則に従っています。ディスク上の画像ファイルが不変の真実の源泉（immutable source of record）であり、Qdrant ペイロードはそこから再計算される派生ビューです。工業生産に喩えれば、原材料は永続的で貴重だが、製品は消耗品であり再製造できます。ここで画像が原材料であり、WD14 タグ・意味埋め込みベクトル・カラーパレット・VLM 評価・UMAP 座標・適合度スコアが製品にあたります。

「画像だけで何が分かるのか」という疑問に答えると、AI 生成画像のファイルには画像データそのものに加えて、生成時のパラメータが PNG メタデータとして埋め込まれています。

- **ポジティブ / ネガティブプロンプト** — 生成に使用したテキスト指示
- **利用モデル** — チェックポイント名・LoRA など
- **seed 値** — 再現性のある乱数シード
- **CFG スケール** — プロンプト遵守度
- **その他生成パラメータ** — サンプラー、ステップ数など

これらが画像ファイルに内包されているため、Qdrant のデータを全破棄しても、ファイルさえあれば同一の情報を完全に復元できます。

Qdrant に格納されている情報のすべては、AI モデルまたは決定論的アルゴリズムを画像に適用することで得られる派生データです。つまり Qdrant は、運用上は検索・フィルタリング・パイプライン状態管理・設定永続化を一手に担う高機能なキャッシュです。仮に全データを削除しても、再構築シーケンスを一度走らせれば完全に復元できます。

この考え方によって、リレーショナル DB とベクトルストアが少しずつ乖離していく「同期バグ」という問題クラスを根本から排除しています。

### AI モデルの交代サイクルに対して、再構築はコストではなく設計

Embedding モデルやタガーはおよそ半年で新しい優れたモデルに代替されます。その際に正しい対応は、古いモデルで計算したベクトルを保持し続けることではなく、新しいモデルでインデックスを再構築することです。すべての書き込みパスが冪等に設計されており、状態が Qdrant に集約されているため、完全な再構築は次の 2 ステップで完結します。

1. `reset_scope()` を呼び出して全ポイントの `embedding_status` を `"pending"` に戻す。
2. パイプラインを再起動する。

ETL も手動マイグレーションも外部ジョブオーケストレーションも不要です。初回インストールと完全インデックス再構築を、同じ冪等な起動シーケンスが処理します。

### ステートレスなパイプラインワーカーと、唯一の状態としての Qdrant

よくある AI パイプラインの構成は「リレーショナル DB でジョブ状態を追跡 → Redis/Celery でキューを管理 → ベクトルストアに結果を格納」というものです。3 つのサービス、3 つの障害点、それらの間の同期契約が生まれます。

このプロジェクトでは、各画像ポイントの `embedding_status`（KEYWORD インデックス済み）が即ちキューです。パイプラインワーカーはステートレスです。Qdrant から `embedding_status = "pending"` のポイントをスクロールして処理し、完了後に `embedding_status = "done"` を書き戻すだけです。インメモリのジョブ状態は一切保持しないため、ワーカーがクラッシュしても孤立した状態は残らず、次のワーカーが `"pending"` から自然に続きを拾います。`alignment` コレクションも同じ `status` ライフサイクルを採用しています。ランタイム設定は `app_config` コレクションの単一固定ポイントとして格納され、JSON ファイルも環境変数サイドカーも使用していません。

サービスは 1 つ、障害点は 1 つ、同期契約はゼロです。

### Qdrant のフィルター API がリレーショナルなアクセスパターンを代替する

この設計への反論として「Qdrant はベクトル検索エンジンであって RDB ではない。JOIN やトランザクションが足りなくなるはずだ」という声があります。

実際には、このアプリケーションのすべてのアクセスパターンは次のいずれかです。

- **インデックス済みペイロードフィールドへの完全一致** — `model_name`、`batch_category`、`star_rating`、`embedding_status`、`wd14_tags`
- **全文検索** — `positive_prompt`（TEXT/WORD インデックス）
- **数値・日時範囲** — `palette_hues`、`avg_saturation`、`score`
- **フィルター＋ベクトル検索の組み合わせ** — 最も主要なパターン。RDB を使う場合でも結局 Qdrant に ID を渡し返すことになる

ペイロードインデックスがこれらすべてを処理します。フィルター・ベクトル検索・結果取得が 1 回のラウンドトリップで完結し、2 システム間でデータを往復させる必要がありません。

### 再構築保証によるフェイルセーフ設計

Qdrant データベースが破損・不整合・陳腐化した場合の復旧手順は、全削除と画像ファイルからの再構築だけです。すべての書き込みパスは冪等であり、起動シーケンスが不足しているコレクションの作成とマイグレーションを自動的に実行します。**画像の索引については**、バックアップなしでゼロから完全稼働状態に戻せます。ただし、人が手で書いたもの（星の評価、Muse の撮影と記憶、動画スタジオの会話、LoRA のキャプション）は画像ファイルから作り直せません。それを守るのが毎日のバックアップです（[バックアップ](#バックアップ) を参照）。

これが可能なのは、唯一の真実の源泉である画像ファイルが、決して Qdrant の中に入らないからです。

---

Ranbell Image プロジェクトで使用しているすべての Qdrant 機能を説明します。コレクション設計、名前付きベクトル、ペイロードスキーマ、検索パターン、ジョブステータス管理、高度な機能をカバーします。

- **Qdrant バージョン:** 1.20.2
- **クライアント:** Python SDK `qdrant-client` の `AsyncQdrantClient`
- **主要実装:** `backend/app/db/qdrant_client.py`
- **設定:** `backend/app/config.py`

---

## コレクション

定数は `backend/app/db/qdrant_client.py`（`*_COLLECTION`）にあります。

| コレクション | 用途 |
|---|---|
| `images` | 主コレクション：埋め込みベクトル・カラーベクトル・リッチなペイロードを持つ全画像ポイント（実体のコレクション、例 `images_v1` へのエイリアス） |
| `images_color` | `images` から分けた、色のベクトルとパレット |
| `alignment` | VLM プロンプト適合度評価レコード（評価済み画像 1 枚につき 1 ポイント） |
| `app_config` | 永続化ランタイム設定の単一ドキュメントストア |
| `wd14_vocab` | Invoke のタグ検索に使う WD14 タグの埋め込み |
| `scan_dirs` | スキャナが前回見たもの。フォルダごとに1点（`path`・`parent`・`mtime_ns`・`n_images`）と、メタ点1つ（前回の終わりの画像数）。payload のみ —— 失っても全フォルダを一度一覧し直すだけ |
| `character_presets`・`character_compat` | Muse のキャストと、その相性 |
| `muse_sessions`・`muse_memories`・`muse_lounge`・`muse_handpost` | Muse の撮影、キャストの記憶、ラウンジ、手帖 |
| `muse_video_talks` | 動画スタジオの会話 |
| `lora_buckets`・`lora_sheets` | LoRA バケット（手直ししたキャプションを含む）と比較シート —— [LoRA](lora.ja.md) を参照 |

すべてのコレクションは起動時にべき等に作成されます。存在しないコレクションは自動作成されます。

### バックアップ

上のコレクションはすべて、毎日のバックアップ（`backend/app/backup/`）の対象です。コレクションごとの Qdrant のスナップショットを
数世代残し、さらに小さくて手で書かれたもの（`WHOLE_COLLECTIONS`）は、payload を Qdrant の外の gzip した JSONL の台帳にも追記します
（データベースごと失っても残ります）。新しい `*_COLLECTION` がバックアップに入っていないと、テストが失敗します。

---

## 名前付きベクトル

`images` コレクションは 1 ポイントにつき **3 本の名前付きベクトル**を持ちます。各ベクトルは異なる検索次元を担当します。

### `embedding` — セマンティック埋め込み（768 次元、COSINE）

Ollama 経由の `embeddinggemma:300m` が生成する、各画像の主要なセマンティック表現です。すべてのセマンティック検索の最終段階リランクに使用される完全次元ベクトルです。

- **次元数:** 768（`embed_dim` で設定可能）
- **距離:** COSINE
- **ストレージ:** ディスク上
- **量子化:** INT8 スカラー量子化（`quantile=0.99`、`always_ram=True`）

### `embedding_small` — MRL プリフェッチベクトル（256 次元、COSINE）

`embedding` の Matryoshka Representation Learning（MRL）打ち切りプレフィックスです。MRL の学習により、長い埋め込みの先頭 k 次元はその短い次元での有効な埋め込みとなります。このベクトルはフル埋め込みの代替として低コストで使用できます。

- **次元数:** 256（`embed_dim_small` で設定可能；`embed_dim` 以下である必要があります）
- **距離:** COSINE
- **ストレージ:** ディスク上
- **量子化:** INT8 スカラー量子化
- **2フェーズ検索における役割:** 高速プリフェッチフェーズとして機能し、`n_results × 20` 件の候補を生成した後、フル `embedding` ベクトルでリランクします

```python
# MRL 2フェーズ検索パターン
query_points(
    prefetch=[Prefetch(query=small_vec, using="embedding_small", limit=n * 20)],
    query=full_vec,
    using="embedding",
)
```

このパターンが使用される関数: `search_vector()`、`search_vector_tag_or()`、`search_similar()`、`search_images_grouped()`。

### `color_vector` — 知覚的カラーベクトル（3 次元、EUCLID）

画像のパレットにおける支配色を表す 3 次元 CIE L\*a\*b\* カラーベクトル `[L*, a*, b*]` です。L\*a\*b\* 空間でのユークリッド距離は CIE76 ΔE 知覚色差と等価であり、知覚的に正確なカラー類似度メトリクスとなります。

- **次元数:** 3（固定）
- **距離:** EUCLID
- **ストレージ:** ディスク上
- **用途:** カラーベースの画像検索（色相範囲除外オプション付き）; カラー近接フィルタリング

---

## JSON ペイロード

### `images` コレクション

各画像ポイントは、ファイル識別情報・AI 処理状態・カラーデータ・空間座標・ユーザーアノテーションを含むリッチなペイロードを持ちます。

#### 識別情報・ファイルメタデータ

| フィールド | インデックス種別 | 説明 |
|---|---|---|
| `sha256` | KEYWORD | 画像の一意識別子（ファイル内容の SHA-256 ハッシュ） |
| `name` | KEYWORD | 画像ファイル名 |
| `path` | — | フルファイルシステムパス（本体のコピー） |
| `dir` | KEYWORD | `path` の親ディレクトリ。スキャナはフォルダ単位で突き合わせ、そこにある点だけを引く |
| `dup_paths` | — | 同じバイト列を持つ別パス `[{path, size, mtime_ns}]`。全コピーを覚えているので、どれも読み直さない |
| `dup_dirs` | KEYWORD | `dup_paths` の親ディレクトリ（フォルダで引いたときにコピーも見つかるように） |
| `mtime_ns` | — | ナノ秒の mtime。`size` と合わせて、変わっていないファイルを読まずに済ませる。これを持たない古い点は `mtime` で照合 |
| `mtime` | DATETIME | ファイル更新タイムスタンプ |
| `size` | INTEGER | ファイルサイズ（バイト） |
| `raw_metadata` | — | 完全な EXIF / PNG メタデータ辞書 |

#### AI 処理状態

| フィールド | インデックス種別 | 説明 |
|---|---|---|
| `embedding_status` | KEYWORD | `"pending"` \| `"done"` — 埋め込みパイプラインのキューを制御 |
| `wd14_tags` | KEYWORD | WD14 タガーが予測した Danbooru タグリスト |
| `positive_prompt` | TEXT (WORD) | テキスト-to-画像生成プロンプト；全文検索可能 |
| `params` | — | 完全な生成パラメータ辞書（サンプラー・ステップ数・CFG・シードなど） |
| `model_name` | KEYWORD | `params` から抽出したモデル名 |
| `batch_category` | KEYWORD | `"AI"`（AI 生成）\| `"NR"`（自然/参照画像） |
| `is_reference` | BOOL | 参照ソースディレクトリ由来の画像は `true` |

#### カラーパレット

HSV / L\*a\*b\* 空間での 5 クラスター KMeans で抽出されます。

| フィールド | インデックス種別 | 説明 |
|---|---|---|
| `palette_hex` | KEYWORD | `#RRGGBB` 形式の Hex カラー文字列リスト（クラスターごとに 1 件） |
| `palette_hues` | FLOAT | クラスターごとの HSV 色相角度（0〜360） |
| `avg_saturation` | FLOAT | 全クラスターの HSV 彩度の平均（0〜1） |
| `avg_value` | FLOAT | 全クラスターの HSV 明度の平均（0〜1） |

#### 空間投影

| フィールド | インデックス種別 | 説明 |
|---|---|---|
| `umap_x` | — | 2D UMAP 投影の X 座標 |
| `umap_y` | — | 2D UMAP 投影の Y 座標 |

インデックスなし（存在確認には範囲ベースのフィルタリングを使用）。

#### ユーザーデータ

| フィールド | インデックス種別 | 説明 |
|---|---|---|
| `star_rating` | INTEGER | ユーザーのスター評価（0〜5） |
| `creation_record` | — | 作成方法・元画像参照・インスパイアコンテキスト・生成パラメータを含む辞書 |
| `creation_record.method` | KEYWORD | 作成方法識別子（フィルタリング用にインデックス済み） |

#### 感情スコア（Subjective Emotion）

Ollama が `positive_prompt` + `wd14_tags` を解析して付与する 12 次元の主観的感情スコアです。`run_emotion_tag` ランナー（EMBEDDING レーン）が処理し、`POST /api/ai/emotion-tag` でトリガーできます。フィールド名はネスト構造ではなくフラットキー形式を採用しています（`FieldCondition` との確実な互換性のため）。

| フィールド | インデックス種別 | 感情次元 |
|---|---|---|
| `emotion_loneliness` | FLOAT | 孤独感 |
| `emotion_nostalgia` | FLOAT | 郷愁・懐かしさ |
| `emotion_ephemeral` | FLOAT | 儚さ・一瞬性 |
| `emotion_melancholy` | FLOAT | メランコリー・哀愁 |
| `emotion_serenity` | FLOAT | 静けさ・平穏 |
| `emotion_wonder` | FLOAT | 驚嘆・畏敬 |
| `emotion_joy` | FLOAT | 喜び・明るさ |
| `emotion_tension` | FLOAT | 緊張感・不安 |
| `emotion_warmth` | FLOAT | 温もり・親しみ |
| `emotion_mystery` | FLOAT | 神秘・謎 |
| `emotion_desolation` | FLOAT | 荒廃・虚無感 |
| `emotion_vitality` | FLOAT | 生命力・躍動感 |

すべて 0.0〜1.0 の範囲。フィールドが存在しない画像は未処理（`IsEmptyCondition` で検出可能）。感情タグが付与された画像は `POST /api/ai/emotion-search` で次元別スコア閾値検索が可能です。

### `alignment` コレクション

評価済み画像 1 枚につき 1 ポイント。ポイント ID は `image_id` から決定論的に生成されます。

| フィールド | インデックス種別 | 説明 |
|---|---|---|
| `image_id` | KEYWORD | 対応画像の `sha256` |
| `status` | KEYWORD | `"pending"` \| `"done"` \| `"skipped"` \| `"error"` |
| `score` | FLOAT | 適合度スコア 0.0〜1.0 |
| `evaluated_at` | DATETIME | 評価タイムスタンプ |
| `summary` | — | テキスト形式の分析サマリー |
| `summary_i18n` | — | 言語コードをキーとした翻訳済みサマリー辞書 |
| `matched_elements` | — | 画像中に確認されたプロンプト要素のリスト |
| `matched_elements_i18n` | — | 確認済み要素の翻訳 |
| `unmatched_elements` | — | 画像中に存在しないプロンプト要素のリスト |
| `unmatched_elements_i18n` | — | 未確認要素の翻訳 |
| `categories` | — | カテゴリ分類 |

### `app_config` コレクション

ランタイム状態を永続化する単一ポイント（ID `"config"`）。アプリケーション再起動をまたいで保持されます。

- ジョブレーンごとの一時停止フラグ
- アクティブな埋め込みモデル名
- アクティブな VLM モデル名
- UMAP 計算状態

---

## 検索操作

すべての検索関数は `backend/app/db/qdrant_client.py` で `query_points()` または `query_batch_points()` を使用して実装されています。

### セマンティック検索バリアント

| メソッド | 説明 |
|---|---|
| `search_vector()` | オプションの単一タグフィルター付きセマンティック検索；MRL 2フェーズ |
| `search_vector_tag_or()` | OR 包含 / NOT 除外タグフィルター付きセマンティック検索；MRL 2フェーズ |
| `search_similar()` | 指定参照画像に類似した画像を検索；`HasIdCondition` でソース自身を除外 |
| `search_by_vector()` | sha256 の明示的な除外リストを受け付ける生ベクトル検索 |
| `search_by_vector_scored()` | 上記と同じだが、下流のスコア範囲フィルタリング用に `(payload, score)` タプルを返す |

### カラー検索

`search_by_color_vector()` は L\*a\*b\* 空間のユークリッド距離で `color_vector` を検索します。`palette_hues` FLOAT インデックス済みフィールドのフィルタリングにより色相範囲の除外（例：「このブルーに近い色を探すが、グリーン系は除く」）をサポートします。

### Discovery API

`discover_images()` は Qdrant の Discovery API（`query_batch_points()` 経由の `DiscoverQuery`）を使用します。呼び出し元はターゲット画像とコンテキストペア（ポジティブ/ネガティブ画像 ID のリスト）を提供します。クエリはターゲットに幾何学的に近く、かつコンテキストペアが表す方向的な対比を尊重する画像を探します — ガイド付き創作探索に有用です。

### GroupBy 検索

`search_images_grouped()` は `query_points_groups()` を使用してペイロードフィールド（例: `model_name`）で結果をグループ化します。各グループには `group_size` 件の代表的なヒットが含まれます。グループ化の前に MRL 2フェーズプリフェッチが適用されます。

### 使用されているフィルター種別

| フィルター | 用途 |
|---|---|
| `FieldCondition(match=MatchValue)` | 単一値の完全一致 |
| `FieldCondition(match=MatchAny)` | リストに対する OR 一致 |
| `FieldCondition(match=MatchText)` | TEXT インデックス済みフィールドへの全文検索 |
| `FieldCondition(range=Range)` | 数値 / 日時範囲；フィールドの存在確認にも使用 |
| `HasIdCondition` | 特定のポイント ID の包含または除外 |
| `IsEmptyCondition` | ペイロードフィールドの欠如または null チェック |
| `FilterSelector` | バルク操作（ベクトル削除・ペイロード削除）を絞り込んだサブセットに適用 |
| `Filter(must=[...])` | AND 結合 |
| `Filter(must_not=[...])` | NOT 結合 |
| `Filter(must=[...], must_not=[...])` | AND + NOT の組み合わせ |

---

## Upsert・削除操作

### 書き込み操作

| メソッド | Qdrant 操作 | 説明 |
|---|---|---|
| `upsert_new()` | `upsert()` | プレースホルダーポイント（ベクトルなし）を挿入 |
| `upsert_new_batch()` | `upsert()`、`wait=False` | スキャンで見つけた新規画像を 64 件ずつ挿入 |
| `set_payload_batch()` | `batch_update_points()`、`wait=False` | 多数の点の payload 更新。同じ更新は 1 操作にまとめ、1 リクエスト最大 32 操作 |
| `images_barrier()` | 存在しない id の `delete()`、`wait=True` | それ以前の書き込みがすべて反映されたら返る —— `wait=False` の書き込みの締め |
| `set_payload()` | `set_payload()` | 部分ペイロード更新；既存ベクトルは変更なし |
| `set_embedding()` | `update_vectors()` | `embedding` + `embedding_small`（フルベクトルを打ち切り）を格納 |
| `set_color_vector()` | `update_vectors()` | 単一の `color_vector` を格納 |
| `set_color_vectors_batch()` | `update_vectors()` | 複数ポイントのカラーベクトル一括更新 |
| `upsert_alignment()` | `upsert()` | 適合度評価レコードを格納または上書き |

### 削除操作

| メソッド | Qdrant 操作 | 説明 |
|---|---|---|
| `delete_embedding()` | `delete_vectors()` | `embedding` + `embedding_small` を削除；ペイロード保持（ポイントは残存） |
| `delete()` | `delete()` with `PointIdsList` | ポイント全体を削除 |
| `delete_payload_keys()` | `delete_payload()` | 単一ポイントから特定のペイロードフィールドを削除 |
| `delete_payload_keys_batch()` | `delete_payload()` with `PointIdsList` | 複数ポイントから特定のペイロードフィールドを削除 |
| `reset_scope()` | `delete_vectors()` with `FilterSelector` | `embedding_status` 値でフィルタリングしたベクトルを一括リセット（`all` / `done` / `pending`） |
| `delete_batch()` | `delete()` with `PointIdsList`、`wait=False` | 多数の点を 512 件ずつ削除 |
| `delete_all_images()` | `delete()` with empty `Filter` | `images` コレクション全体を消去（`scan_dirs` も消し、次の heal で全フォルダを一覧させる） |

---

## スクロール・ページネーション

スクロール操作はページネーションから分析・パイプライン入力まで、アプリケーションの読み取りパスを支えています。バッチサイズは通常 1 スクロール呼び出しにつき 1,000 ポイントです。

### 画像一覧・ページネーション

`scroll_images()` はカーソルベースのページネーションを実装します。カーソルは `{start, last_id}` 構造体を Base64 エンコードしたものです。各呼び出しでは `limit + 2` 件を取得してページ境界を検出します。ソート方向は `OrderBy` で制御されます。

`scroll_all()` は完全にフィルタリングされたデータセットを収集します（例：一括ダウンロード用）。タグ・キーワード・モデル・評価・カテゴリ・ID リストのフィルターを適用します。

### パイプライン入力

| メソッド | 用途 |
|---|---|
| `get_all_embeddings()` | UMAP 次元削減のための全 `embedding` ベクトル収集 |
| `scroll_color_lab_points()` | カラーベクトルのバックフィルが必要な画像を収集 |
| `scroll_tags()` | タグカウント用の `positive_prompt` + `wd14_tags` を収集 |
| `find_by_dirs()` | 指定フォルダにファイルかコピーを持つ画像すべて（`dir` / `dup_dirs`、1 問い合わせ 64 フォルダ）—— スキャナが `images` を読むのはこれだけ |
| `get_locations()` | 既知の sha256 の置き場所をまとめて取得 —— 読んだファイルが新規か既存のコピーかの判定 |
| `load_scan_dirs()` | フォルダのスナップショットとメタ点 |
| `distinct_image_dirs()` | 画像が記録されている全フォルダ（厳密チェックのときだけ） |
| `scroll_dup_groups()` | 別パスのコピーを持つ画像（`/admin/duplicates`） |
| `scroll_by_extraction_method()` | 指定の抽出方法で取られた画像 —— メタデータ更新の対象を絞る |

**書き込みの重さ。** 実機（16k 枚・`on_disk_payload`・payload 索引 34 本）では `set_payload` 1 操作が点 1 つでも 1000 でも約 90 ms。まとめて書くと最適化（status yellow）が走り、その間は 1 リクエストが 30 秒を超えた例もある。だからスキャナは書く量を最小にし、同じ更新はまとめ、`wait=False` で流して最後に `images_barrier()` で 1 回だけ待つ。まとめ処理は 600 秒のタイムアウトを持つ別クライアントで行う。

### 可視化・分析

| メソッド | 用途 |
|---|---|
| `scroll_umap_points()` | 2D ギャラリー散布図用の `umap_x / umap_y / palette_hex / name` を取得 |
| `scroll_umap_points_with_tags()` | 同座標に `wd14_tags` を加えたクラスターラベリング用データ |
| `scroll_model_facets()` | モデル名ファセット用の `params` ペイロードを収集 |
| `list_dirs()` | ディレクトリブラウザ UI 用に `path` 値を親ディレクトリでグループ化 |

### 適合度読み取り

| メソッド | 用途 |
|---|---|
| `scroll_alignment_sha256s()` | 評価済みの全 `image_id` 集合を返す |
| `get_alignment_sorted_sha256s()` | `score` DESC でソートした sha256 リストを返す |
| `get_aligned_sha256s()` | 最低スコア閾値でフィルタリングした sha256 リストを返す |

### カウント操作

`count_with_embedding()`・`count_with_color_vector()`・`count_with_color_lab()`・`count_pending_color_extraction()` — すべて `Filter` 付きの `count()` でパイプライン進捗を追跡します。

---

## Qdrant によるジョブ・ステータス管理

Qdrant は AI 処理パイプラインの**ステータス永続化レイヤー**として機能します。別途のジョブキューデータベースは存在せず、パイプラインは Qdrant のペイロードフィールドを参照・更新して残作業を判断します。

### 埋め込みパイプライン

各画像ポイントの `embedding_status` フィールド（KEYWORD インデックス済み）が埋め込みパイプラインを制御します。

1. スキャナーが `embedding_status: "pending"` で新規ポイントを挿入します。
2. パイプラインが保留中の画像を処理し、ベクトル格納後に `embedding_status: "done"` をセットします。
3. `reset_scope()` で `"done"` ポイントを `"pending"` に戻す（または全クリアする）ことで再処理を強制できます。

### 適合度評価パイプライン

`alignment` コレクションは以下のライフサイクルを持つ `status` フィールドを使用します。

```
"pending" → "done" | "skipped" | "error"
```

評価が必要な画像は `status == "pending"` のクエリで特定されます。評価器が最終スコアと分析を同じポイントに書き戻します。

### 永続的なアプリケーション状態

`app_config` コレクションは、コンテナ再起動後も維持される単一の設定ポイントを保持します。レーン一時停止フラグ・アクティブな埋め込みモデル・アクティブな VLM モデル・UMAP 計算状態を格納します。これらの設定へのランタイム変更は即座にこのコレクションに永続化されます。

---

## 高度な機能

### INT8 スカラー量子化

`embedding` と `embedding_small` の両方が起動時に INT8 スカラー量子化されます。

```python
ScalarQuantizationConfig(type=ScalarType.INT8, quantile=0.99, always_ram=True)
```

`always_ram=True` により量子化インデックスをメモリ上に保持して低レイテンシ検索を実現しつつ、フル float32 ベクトルはディスク上に残ります。`quantile=0.99` は上位 1% の値をクリップして外れ値の歪みを防ぎます。この操作はべき等で安全に再適用できます。

### アトミックコレクションマイグレーション

コレクションスキーマを変更する必要がある場合（例：別次元の `embedding_small` の追加、`color_vector` の追加）、データ損失を避けるためにアトミック再作成パターンを使用します。

1. 新しいスキーマで一時コレクションを作成する。
2. 既存ポイントをペイロードと全ベクトルを保持しながら 200 ポイントずつバッチでスクロールする。
3. 各バッチを一時コレクションへ upsert する。
4. 元のコレクションを削除する。
5. 一時コレクションを元の名前にリネームする。
6. 全ペイロードインデックスを再適用する。

2 つのマイグレーションが実装されています: `_migrate_small_dim()`（`embed_dim_small` 設定変更時にトリガー）と `_migrate_color_vector()`（既存コレクションに `color_vector` 名前付きベクトルがない場合にトリガー）。

### 起動シーケンス

`QdrantDBClient.start()` は毎回の起動時に以下のシーケンスを実行します。

1. 指数バックオフで Qdrant が利用可能になるまでポーリング（最大 180 秒）。
2. `images` コレクションの存在確認；なければ完全な名前付きベクトル設定で作成。
3. スキーマのずれを検出して適切なマイグレーションを実行（`_migrate_small_dim` または `_migrate_color_vector`）。
4. `embedding` と `embedding_small` にスカラー量子化を適用（べき等）。
5. 全ペイロードインデックスを作成（べき等な `create_payload_index()` 呼び出し）。
6. `app_config` コレクションがなければ作成。
7. `alignment` コレクションとそのインデックスがなければ作成。
8. MRL 利用可否・カラーベクトル利用可否を含む最終準備完了状態をログ出力。

---

## 設定

```python
# backend/app/config.py
qdrant_url: str = "http://qdrant:6333"
embed_dim: int = 768        # 埋め込みモデルの出力次元数と一致させる必要がある
embed_dim_small: int = 256  # MRL 打ち切り次元数；embed_dim 以下である必要がある
```

Qdrant サービスは `docker-compose.yml` で定義されています。

```yaml
qdrant:
  image: qdrant/qdrant:v1.20.2
  environment:
    QDRANT__TELEMETRY_DISABLED: "true"
```
