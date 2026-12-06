<div align="center">

<img src="assets/ranbell_image_logo.png" alt="Ranbell Image" width="120" />

# Ranbell Image

**ローカル AI 画像スタジオ — 意味で探し、感覚で錬成する。**

[![Version](https://img.shields.io/badge/version-0.6.0-blue)](https://github.com/ranbell/ranbell_image/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker)](docker-compose.yml)
[![ghcr.io](https://img.shields.io/badge/ghcr.io-ranbell%2Franbell--image-blue?logo=github)](https://github.com/ranbell/ranbell_image/pkgs/container/ranbell-image-backend)
[![Qdrant](https://img.shields.io/badge/Qdrant-v1.20-6B4FBB)](https://qdrant.tech/)
[![Ollama](https://img.shields.io/badge/Ollama-local_AI-grey)](https://ollama.ai/)
[![ComfyUI](https://img.shields.io/badge/ComfyUI-integration-orange)](https://github.com/comfyanonymous/ComfyUI)
[![WD14](https://img.shields.io/badge/WD14-tagger-pink)](https://huggingface.co/SmilingWolf)

**English version → [README.md](README.md)**

</div>

## 機能一覧

画像を探す、新しく作る、好みをモデルに覚えさせる。その一連を1つのスタジオで、すべて手元のマシンの中で行えます。

| | 機能 | できること |
|---|---|---|
| 🎬 | [**Muse**](#-muse--会話しながら一枚を撮る) | キャストと会話しながら一枚を撮る。ボードで確かめて、本番を撮る |
| 🔍 | [**探索**](#-探索--なんとなくの雰囲気で検索) | 意味・キーワード・タグ・色を組み合わせてギャラリーを探す |
| ⚗️ | [**錬成**](#-錬成--プロンプト錬金術スタジオ) | 1〜6枚の参照画像からプロンプトを錬成し、ComfyUI に送る |
| 召 | [**Invoke**](#召-invoke--無から種を召喚する) | 最大6つの精霊が、雰囲気・色・おおまかな意図から、プロンプトの種を並行して育てる |
| ✨ | [**インスパイア**](#-インスパイア--9-つの探索モード) | 9つのモードでコレクションを巡り、ブレストの相手もする |
| 📊 | [**アナライズ**](#-アナライズ--コレクション全体を俯瞰する) | 意味の地図・色空間・タグのネットワークで、コレクション全体を見る |
| 🧪 | [**LoRA**](#-lora--自分の画風やキャラクターをモデルに覚えさせる) | 選んだ画像をデータセットにし、隣のコンテナで学習し、epoch を同じシードで比べる |
| 🎛️ | [**コントロールルーム**](#-コントロールルーム--すべてのジョブの指令センター) | すべてのジョブを1つの列で管理。一時停止・並び替え・GPU の様子 |

**目次:** [ドキュメント](#ドキュメント) ・ [システム要件](#システム要件-system-requirements) ・ [クイックスタート](#クイックスタート) ・ [開発](#開発) ・ [アーキテクチャ](#アーキテクチャ) ・ [ライセンス](#ライセンス)

---

![Main Gallery](docs/screenshots/JA_01_01_gallery.png)
![Detail Info](docs/screenshots/JA_01_02_gallery.png)
---

## Ranbell Image とは

「ファイル名ではなく、雰囲気で画像を探せたら」という思いつきから始まりました。

[Qdrant](https://qdrant.tech/) というベクターデータベースに出会い、セマンティック検索の可能性を知ったとき、検索だけではなく色々できるかも？と感じました。最初は検索の実験でしかなかったものが、機能を重ねるうちに、AI 画像クリエイターのための創作スタジオになりました。

Ranbell Image は**完全ローカル動作**のアプリケーションです。画像はあなたのマシンの外に出ません。

> *このアプリは [Claude](https://claude.ai)（Anthropic）との緊密な共同作業によって設計・実装されました。アーキテクチャと機能設計、スタジオを支えるロジックはその協働から生まれています。ドメイン知識を持つ人間と、それを実装できる AI が組み合わさったときに何が生まれるか、その一例です。*
>
> *UI をポップにして UX を高めるところは [Cursor](https://cursor.com) 上の [Grok](https://x.ai) の力を借りました。かわいらしい撮影室にできたのは、そのおかげです。本当に助かりました。ありがとう。*

---

## 主な機能

### 🎬 Muse — 会話しながら一枚を撮る

プロンプトを書くのではなく、**撮影監督として指示する** ことで画像生成することができます。

はじめに 30人の Muse (女優) から1人もしくは2人を選びます。
![Muse 撮影室](docs/screenshots/JA_X1_muse_overview.png)


「公園の遊歩道をおしゃべりしながら歩いて」と指示すると、女優（Muse）と撮影班が台帳（ledger）にその状態を書き起こして最終的に画像プロンプトにしてくれます。

![Muse 台帳](docs/screenshots/JA_X2_muse_ledger.png)

試し撮りを見て「これでいい？」を確かめ、OK なら**同じ種のまま**本番へ。

![Muse 撮影](docs/screenshots/JA_X3_muse_take.png)

#### 特徴とその他機能
- **台帳で状態を管理** — 服・姿勢・表情・場所・光・背景・画角を欄で持ち、会話のたびに差分で書き換わります。言い直しは次のターンで必ず効く
- **一人撮り / W 撮り / スタジオ撮り** — 一人、二人（それぞれの台詞と立ち位置を書き分け）、または 6 プリセットの撮影班を選んで特徴ある撮影が可能です
- **試し撮り → 本番** — 試し撮りは押すたびに seed を引き直し、本番は**OK を出した seed のまま**　steps だけ上げて仕上げます
- **ワークフローの系統を自動で見分ける** — anima 系と krea2 系で steps・negative の要不要が違います。cfg と解像度はワークフローに焼かれた値をそのまま使います
- **撮影のあと** — 彼女は誰にも見せない秘密の日記を書き、楽屋に短い投稿をし、たまに友達と出かけます。次の撮影ではその記憶が前置きに入ります
- **動画プロンプト作成 — ベータ版** 🧪 — 一枚の写真を動画スタジオに持ち込み、女優と「この絵がどんな動画になるか」を話します。彼女が方向性をいくつか出し、決まったものを動画プロンプトに書き上げます。まだ試験公開で、仕様は変わる可能性があります

詳細は、以下を参考にしてください。
> 📖 [クリエイターガイド — Muse](docs/guide/muse.ja.md) ／ [技術リファレンス](docs/tech/muse.ja.md)

---

### 🔍 探索 — なんとなくの雰囲気で検索

すべての画像は [Ollama](https://ollama.ai/) による埋め込みベクターとして Qdrant に格納されます。検索は意味のレベルで機能します。

- **セマンティック検索** — `「憂鬱な少女が佇んでいる」` と自然言語で入力すると、そういう雰囲気の画像を見つけてきます
- **キーワード検索** — プロンプト・説明・モデル名の全文検索
- **タグ検索** — [WD14](https://huggingface.co/SmilingWolf) が全画像を 1,000 以上の Danbooru カテゴリで自動タグ付け。AND/OR 絞り込みとオートコンプリート対応
- **カラー検索** — Hex カラーを指定すると CIE L\*a\*b\* 空間での知覚的に正確なカラーマッチング。反対色の除外オプション付き
- **フィルターの組み合わせ** — セマンティック + タグ + カラー + 評価 + 適合度スコアを同時に使用可能

![Semanctic](docs/screenshots/JA_02_search_semantic.png)
---



### ⚗️ 錬成 — プロンプト錬金術スタジオ

参照画像を 1〜6 枚選び、影響度ウェイトを設定して短い指示を書くだけで、使うモデルに合わせたプロンプトを書き、そのまま ComfyUI に送れます。

**例：** キャラクター画像を 2 枚ピン留めして 70% / 30% に設定し、*「ウサ耳をつけてサマードレスにして」* と書くだけ。Krea 2 なら、画像を1枚ずつ **設計図** に読み、重いほうから人物を、軽いほうからは特徴を重みの割合で混ぜて、設計図からプロンプトを書きます。タグで学習したモデルなら、WD14 がウェイトに比例して各画像から語彙を取り出し、矛盾（例: 髪色）を重いほう優先で解決します。

モデルに合わせた出力スタイルを選択できます：

| スタイル | 向いているモデル | 出力の形 |
|---|---|---|
| **自然文** | Anima など | タグの行 + ビジュアルスクリプト（タグを織り込んだ文章） |
| **Danbooruタグ** | SD 系タグ学習モデル | カンマ区切りタグのみ |
| **詳細構造** | Krea 2 | 設計図から書くビジュアルスクリプト |
| **MOSS-Image** | MOSS-Image | キャプション、レイアウト（JSON の箱）、その並び順のタグのどれか |

- **設計図を操れる**（Krea 2 / MOSS）—— 箱を手で直す、1行で頼む（「夜にして」）、光・カメラ・瞬間・世界の演出案から選ぶ。変えたくないものは固定。書き直しは画像を読み直しません
- **演出と小道具** —— 参照どおりのポーズ、動きの途中、作り直しを選べ、小道具はそのまま・シンプル化・精緻化から選べます
- **最後の見直し** —— 書く前に、参照画像とすべての変更の台帳を見て、1枚の筋の通った絵にまとめ直します
- **描いた絵を読み返し**、設計図と箱ごとに照らし合わせます。抜けたものは「これを強調して再生成」
- ComfyUI へのワンクリック送信、ストリーミング表示、ブラウザを再読み込みしても続く錬成
- Ollama（専用のモデル設定）でも、外部の OpenAI 互換サーバーでも動きます

> 📖 [クリエイターガイド — プロンプト錬成](docs/guide/prompt-alchemy.ja.md) · [技術リファレンス](docs/tech/prompt-alchemy.ja.md)

![Prompt Studio-1](docs/screenshots/JA_04_01_prompting.png)
![Prompt Studio-3](docs/screenshots/JA_04_03_prompting.png)

---

### 召 Invoke — 無から種を召喚する

最大6つのスピリットが、あなたの雰囲気・色・ざっくりしたイメージを受け取り、それぞれの哲学で種（プロンプト + 画像）を**並列で**生み出します。どれかを採用して本生成へ送るか、再振りするか——選択はあなたの手に。

<!-- スクリーンショット: Invoke パネル（スピリットカード群） -->
![Invoke パネル](docs/screenshots/JA_invoke_panel.png)

| 漢字 | 英名 | 役割 |
|:----:|------|------|
| **映** | Mirror — Faithful | 意図を忠実に実現。軸の中心線から一切ぶれない |
| **逆** | Counter — Rebel | 欲望の「影」を見せる。1軸だけ反転して対比を生む |
| **漂** | Wander — Stranger | 珍しいゲスト要素を自然に織り込む |
| **奔** | Surge — Lunatic | 不可能を受け入れる。低共起タグで予測不能な結果を追求 |
| **瞰** | Vantage — Oracle | 完全な創作の自由。印象に残る結果を最優先 |
| **愁** | Poet — Sorrow | シネマティックな哀愁に全振り。フィルムグレイン・くすんだ色・郷愁の光 |

- **ライトモード**: 絵文字 39 種・4軸ムードスライダー（暖冷/静動/密疎/具抽）・カラーパレット・人物指定
- **プロモード**: プロンプト直接編集・お題→タグ変換・スピリット別シード指定
- **リアルタイム進行**: SSE ストリーミングでプロンプト生成 → 画像生成 → 評価を即時反映
- **採用 / 再振り / 本生成へ**: 気に入った種をコレクションに取り込むか、もう一度振り直すか選択

> 📖 [クリエイターガイド — 召喚](docs/guide/invoke.ja.md) ・ [技術リファレンス](docs/tech/invoke.ja.md)

---

### ✨ インスパイア — 9 つの探索モード

| モード | 何を使うか | 向いている用途 |
|---|---|---|
| **セレンディピティ** | Qdrant ベクター検索 | 「似てるけど違う何か」を見つける |
| **錬金術** | Qdrant ベクター演算（A + B − C） | 「この構図＋あの色合い−都会っぽさ」 |
| **モーフ** | Qdrant LERP（5 段階） | A と B の間にある美意識を見る |
| **アノマリー** | WD14 タグ共起分析 | 珍しい組み合わせから知的な発見を |
| **インバージョン** | Qdrant + VLM（Ollama） | 昼↔夜・明↔暗など対極の世界を探す |
| **ディスカバリー** | Qdrant DiscoverQuery | 「この画像の対極は何か？」 |
| **ブレンド** | Qdrant 加重重心 | 複数の雰囲気を割合を指定して混ぜる |
| **アウトライアー** | Qdrant + UMAP 密度 | コレクション内で最も孤立した画像を探す |
| **グループ検索** | Qdrant GroupBy | モデル・カテゴリ別に結果をグルーピング |

> 📖 [クリエイターガイド — インスパイア & ブレスト](docs/guide/inspire-brainstorm.ja.md) · [技術リファレンス](docs/tech/inspire-brainstorm.ja.md)

![Inspire-1](docs/screenshots/JA_05_01_inspire.png)
![Inspire-2](docs/screenshots/JA_05_02_inspire.png)

---



### 📊 アナライズ — コレクション全体を俯瞰する

**セマンティックマップ（UMAP）**
768 次元の埋め込みを 2D 散布図に圧縮。近い作品は近くに配置されます。K-means でクラスターを自動検出。ポイントをホバーするとサムネイルを表示。クリックで検索。

**カラー 3D**
各画像の支配色を CIE L\*a\*b\* 3 次元空間にプロット。回転して見ることで、自分のカラーパレットの偏りが一目でわかります。

**タグネットワーク**
タグを節点、共起を辺とする力指向グラフ。密集したクラスターが自分の「視覚的な語彙」を示します。ノードをクリックすると検索に移動。

![Analyzer-1](docs/screenshots/JA_06_01_analyzer.png)
![Analyzer-2](docs/screenshots/06_02_analyzer.png)
![Analyzer-3](docs/screenshots/06_03_analyzer.png)
---

### 🧪 LoRA — 自分の画風やキャラクターをモデルに覚えさせる

覚えさせたいものが共通している画像を選ぶと、Ranbell Image が学習用のデータセットに仕立てます。VLM が1枚ずつキャプションを書き、LoRA に覚えさせたいものは言葉から抜き取ります。**キャプションに書かれなかったものを、トリガーワードが覚えます。** 学習は ranbell の外の学習コンテナで行い、出来た LoRA は比較シートで描き比べます。

```
ギャラリー ─▶ バケット ─▶ キャプション ─▶ 学習前診断 ─▶ 書き出し ─▶ 学習 ─▶ 比較 ─▶ 公開
  (選ぶ)      (溜める)     (VLM が自動)   (焼き付き予報)  (フォルダ)  (musubi)  (シート)  (任意)
```

- **キャプションは自動** — VLM が見えるものをすべて（カメラの位置も）書き、学習対象（画風の塗り方、キャラの髪や目など）は意味で抜き取ります。どの行も手で直せて、抜き取りで消えた言葉は全文に印が付きます
- **学習の前に診断** — ほとんどの画像に写っているのにキャプションに書かれていないもの、トリガーが覚えそうな光・色の言葉、撮り方の偏り、同じ画像の重複を予報します
- **きれいなデータセット** — プロンプト・ワークフロー・EXIF を含まない PNG、画像ごとのキャプション、`meta.json`。どの学習器でも読めます
- **学習は ranbell の外で** — [external/musubi](external/musubi/README.ja.md) が kohya-ss/musubi-tuner で Krea 2 の LoRA を 16 GB のカードで学習します。始める前に ComfyUI と Ollama のメモリを空け、epoch ごとの進み具合を出します
- **比較シート** — シードを固定して、行に LoRA、列に strength（0 は素のモデル）。シートを並べて比べ、4枚まで同じ場所を拡大し、表を PNG で保存できます

**使ってみて便利なところ**

- **学習の前に、トリガーが何を覚えるかが分かります。** キャプションから消えた言葉を、光・色の言葉も含めて数えます。「明るくする」「正面から描く」を覚えそうな LoRA に、5時間後ではなく、学習の前に数字で気づけます
- **抜き取りすぎた言葉を書き戻せます。** 全文には消えた言葉に印が付き、書き戻すと印が消えます
- **学習対象を変えても、描写し直さずに済みます。** VLM の描写は残してあるので、学習対象を変えたら抜き取りだけをやり直します
- **素のモデルと見比べながら選べます。** 0 の列は1枚だけ描いて共有し、シートは strength の列をそろえて並べられ、4枚を同じ場所で拡大できます。epoch 10 と 20 の違いが一目で分かります
- **スタジオの中で完結します。** 画像はギャラリーから選び、比較シートの絵もギャラリーに戻ります。キャプション処理は描画中は待ち、比較シートも同じジョブの列で描き、大きさに上限があるので、シートがカードを落とすことはありません

[LoRA の作り方 →](docs/guide/lora.ja.md) ・ [仕組み →](docs/tech/lora.ja.md)

<!-- スクリーンショット: JA_lora_01_bucket.png, JA_lora_04_sheet.png（docs/guide/lora.ja.md を参照） -->

---

### 🎛️ コントロールルーム — すべてのジョブの指令センター

`/` キーまたは上部ボタンでコントロールルームを開きます。

スキャン・タグ付け・埋め込み生成・プロンプト錬成・画像生成・適合度評価・LoRA のキャプション作成のすべてがジョブとして管理されます。

- 個々のジョブのキャンセル・一時停止・再開・並び替え
- レーン単位の一時停止 —— PROMPT・GENERATION・TAGGING・EMBEDDING・ALIGNMENT。TAGGING は CPU だけで動くので、GPU が使用中でも止まりません。スキャンや書き出し（SYNC）はジョブの一覧に出ます
- ISA-101 スタイルのステータスランプ（Qdrant・Ollama・ComfyUI・GPU）
- 全ジョブ履歴を一元管理

![Control Room](docs/screenshots/03_control_room.png)

---

## ドキュメント

各機能に 2 種類のドキュメントがあります。目的に合った入り口を選んでください。

| 機能 | 使い方を知りたい | 仕組みを深く知りたい |
|---|---|---|
| **Muse（会話で撮る）** | [クリエイターガイド →](docs/guide/muse.ja.md) | [技術リファレンス →](docs/tech/muse.ja.md) |
| **召喚（Invoke）** | [クリエイターガイド →](docs/guide/invoke.ja.md) | [技術リファレンス →](docs/tech/invoke.ja.md) |
| **インスパイア & ブレスト** | [クリエイターガイド →](docs/guide/inspire-brainstorm.ja.md) | [技術リファレンス →](docs/tech/inspire-brainstorm.ja.md) |
| **プロンプト錬成** | [クリエイターガイド →](docs/guide/prompt-alchemy.ja.md) | [技術リファレンス →](docs/tech/prompt-alchemy.ja.md) |
| **LoRA** | [LoRA の作り方 →](docs/guide/lora.ja.md) ・ [学習コンテナ →](external/musubi/README.ja.md) | [技術リファレンス →](docs/tech/lora.ja.md) |

**クリエイターガイド** は、各モードの使い方・使い分け・入出力の関係を図解で説明します。実装の詳細には踏み込みません。

**技術リファレンス** は、アルゴリズム仕様・数学的基盤（L2 正規化・反復正規化・LERP・符号反転）・Qdrant クエリパターン（DiscoverQuery・GroupBy・MRL 2フェーズ）・VLM 3ステージパイプラインをカバーします。

その他: 
- [Qdrant コレクション設計 →](docs/tech/qdrant.ja.md) 
-  [ジョブスプーラー & タスクスケジューリング →](docs/tech/spooler.ja.md)

---

## システム要件 (System Requirements)

> ⚠️ **Ranbell Image を起動する前に、以下の 3 つの外部サービスをあなたのマシンにインストールし、起動済みにしてください。**

### 必須サービス

| サービス | 役割 | デフォルトアドレス |
|---|---|---|
| **Docker + Docker Compose v2** | アプリ本体・Qdrant の起動 | — |
| **[Ollama](https://ollama.ai/)** | ローカル LLM / VLM 推論 — プロンプト錬成・画像解析・埋め込み生成 | `http://localhost:11434` |
| **[ComfyUI](https://github.com/comfyanonymous/ComfyUI)** | 画像生成バックエンド | `http://localhost:8188` |

**NVIDIA GPU（VRAM 16GB 以上推奨）** が実質必須です（VLM 推論と画像生成の快適な動作に必要）。

### 動作検証済みモデル (Ollama)

以下のモデルで開発・動作確認を行っています：

| 用途 | モデル | インストール |
|---|---|---|
| VLM — 画像解析・プロンプト錬成 | `gemma4:e2b` | `ollama pull gemma4:e2b` |
| 埋め込み — セマンティック検索 | `embeddinggemma:300m` ⚠️ 必須 | `ollama pull embeddinggemma:300m` |
| **Muse — 会話・台帳・安全弁** | **`gemma4:26b-a4b-it-qat`** ⚠️ 実質必須 | `ollama pull gemma4:26b-a4b-it-qat` |

> ⚠️ **埋め込みモデルは `embeddinggemma:300m` が必須です。** システムはマルチ解像度セマンティック検索にマトリョーシカ埋め込みを使用しており、通常の埋め込みモデルはこれに対応していないため代替できません。
>
> VLM については他の Ollama 対応モデルでも動作する可能性はありますが、テストは行っていません。

### 🎬 Muse を使う場合の要件

> ⚠️ **Muse は「一応動く」と「使える」の差がいちばん大きい機能です。** どの LLM・どの画像モデルでもエラーにはなりませんが、**満足できる撮影になるのは次の組み合わせに限られます。**

| | 必要なもの | 外すとどうなるか |
|---|---|---|
| **LLM** | **Gemma 4 26B（A4B）** —— `gemma4:26b-a4b-it-qat` | 会話も台帳も狙いどおりに届きません。**小さいモデルでは、撮影そのものが成立しません** |
| **画像モデル** | **Anima 系列・Krea2 系列**のワークフロー | Muse が出すのは自然文まじりのプロンプトです。自然文を読めないモデルでは絵になりません |

**Gemma4 26B が必要な理由**

- より小型の LLM で撮影した場合、**「指示したのに画に反映されない」ことが多く発生します。** 会話は続くのに台帳が書き換わらないので、**壊れていることに気づきにくい**のが厄介です
- 撮影班（スタジオ撮り）は 1 ターンに何度も LLM を呼びます。判定・台本・女優・確認が噛み合って初めて一枚になるため、**どれか一つが弱いと全体が崩れます**

**VRAM** — 26B（Q4_0）で約 **15.6GB**。**16GB のカードでも動きますが、画像生成と同時には載りません**。Muse は描画の直前に LLM を VRAM から必ず降ろします（`unload_vlm`、既定 on）。**24GB 以上あると余裕があります。**

**画像モデル（ワークフロー）** — ComfyUI の API 形式 json を `/mnt/comfy/workflows`（`COMFYUI_WORKFLOWS_DIR`）に置いてください。ファイル名に `krea` が入っていれば Krea2 系として自動で見分け、**step 数と negative prompt の要不要を切り替えます**（Anima 系 20/30 step・negative あり／Krea2 系 4/8 step・negative なし）。cfg と解像度は、**どちらの系統でもワークフローに焼き込まれた値をそのまま使います。**

### 🧪 LoRA を学習する場合（任意）

画像を集めてキャプションを付けるまでは、上のサービスだけで使えます。**VLM は画像を読めるモデルにしてください。** 学習は [external/musubi](external/musubi/README.ja.md) で行います。

| | 必要なもの |
|---|---|
| **GPU** | VRAM 16 GB（実測 RTX 4060 Ti 16 GB で、1024 px のとき1 step 約15秒） |
| **メモリ** | 64 GB 推奨（モデルの一部を CPU 側に退避するため） |
| **ディスク** | Krea 2 Raw（bf16、約26 GB）・テキストエンコーダ（約8.9 GB）・VAE で約40 GB。ほかに保存する epoch ごとに約0.5 GB |
| **時間** | 画像の枚数 × epoch × 約15秒。45枚 × 30 epoch で約5時間半 |

学習は画像生成と同じカードを使います。**学習中はコントロールルームで GENERATION レーンを一時停止してください。**

---

## クイックスタート

**前提条件:** 上記の[システム要件](#システム要件-system-requirements)を満たしていること。

```bash
git clone https://github.com/ranbell/ranbell_image.git
cd ranbell_image

cp docker-compose.override.yml.example docker-compose.override.yml
# docker-compose.override.yml を編集（下記参照）
```

> ⚠️ **起動前に `docker-compose.override.yml` を必ず編集してください：**
>
> - 元画像フォルダ: `/mnt/image/source/<ラベル名>` として `:ro`（読み取り専用）でマウント。`<ラベル名>` がアプリ内のフォルダ表示名になります。
> - 生成画像フォルダ: `/mnt/image/generated` として **`:ro` なし**（書き込み可）でマウント。元画像フォルダとは必ず別ディレクトリにしてください。

```bash
# ghcr.io のビルド済みイメージを使う（推奨）
docker compose pull && docker compose up -d

# またはローカルビルド
docker compose up -d --build
```

ブラウザで **http://localhost:3100** を開きます。

**LoRA 学習を使う場合（任意）:** override で書き込み可のフォルダを `/mnt/lora_export` にマウントします。詳しくは [LoRA 学習を使う場合](INSTALLATION.ja.md#8-lora-学習を使う場合任意) を参照してください。

**初回起動後:** アプリが自動でセットアップ状態を確認し、未設定の項目があれば **管理 → 診断** タブを自動で開きます（WD14 モデル・Ollama 接続・INVOKE Vocab・ComfyUI ワークフローを確認）。案内に従って必要な設定を行ったあと、ヘッダーの **SCAN** ボタンをクリックし、**Admin** パネルから AI バックフィルを実行してください。詳細は [INSTALLATION.ja.md](INSTALLATION.ja.md) を参照してください。

**更新するとき:** `pull` の前に **`docker-compose.yml` を必ず最新にしてください**。イメージだけ新しくしても、compose が古いままだと以前のマウント（バックアップの行き先を含む）やサービス設定で動きます。`docker-compose.override.yml` は上書きされません。詳細は [更新するとき](INSTALLATION.ja.md#更新するとき既存の環境を新しい版へ)。

---

## 開発

CI が走らせるチェックは1本のスクリプトで、手元でも同じものが動きます。

```bash
python -m pip install -r backend/requirements-dev.txt   # ruff, pytest, pip-audit
(cd frontend && npm ci)                                  # eslint
git config core.hooksPath .githooks   # clone ごとに1回: コミット時に軽いチェック、push 時に lint。残りは CI
scripts/check.sh                      # lint + test + build。scripts/check.sh all で監査と秘密情報も
```

どうしても飛ばすときは `--no-verify`。

## 感謝

**[Qdrant](https://qdrant.tech/)** — このプロジェクト全体がQdrantによって存在しています。セマンティックベクター検索をこれほど優雅に扱えるものに初めて出会ったとき、これで何か作らなければという気持ちになりました。「意味で画像を検索できたら」という思いつきが、今あなたが見ているすべてになりました。Qdrant チームに心より感謝します。

**[Ollama](https://ollama.ai/)** — ローカルで動く LLM/VLM 推論の決定版。Ranbell Image のすべての埋め込み生成・画像解析・プロンプト錬成・適合度評価は Ollama を通じて流れています。

**[WD14 Tagger — SmilingWolf](https://huggingface.co/SmilingWolf)** — EVA02-large モデルは大規模な Danbooru タグ予測を驚くほどの精度で行います。タグ検索・アノマリー検出・プロンプト錬成の Danbooru 語彙の根幹を担っています。

**[ComfyUI](https://github.com/comfyanonymous/ComfyUI)** — 最も柔軟な画像生成環境。Ranbell Image は ComfyUI の HTTP API を通じてインスパイア→錬成→生成→コレクションへの還流というクリエイティブループを完結させます。

**[UMAP](https://umap-learn.readthedocs.io/)** — 768 次元の埋め込みを操作可能な 2D マップに変換する技術は、本当に驚異的です。

**[musubi-tuner — kohya-ss](https://github.com/kohya-ss/musubi-tuner)** — LoRA 学習を支える学習器です。fp8 とブロックの退避で、Krea 2 の LoRA を 16 GB のカードで学習できます。素直なデータセット形式のおかげで、ranbell はフォルダを渡すだけで済み、学習そのものに踏み込まずにいられます。

---

## アーキテクチャ

### システム概要

```mermaid
graph LR
    User(("User"))

    subgraph FE ["Frontend · Vue 3 / Vite"]
        UI["Control Room"]
        IP["Inspire Panel"]
        INV["Invoke Panel"]
        MUSE["Muse Studio"]
    end

    subgraph BE ["Backend · FastAPI"]
        API["FastAPI"]
    end

    subgraph SP ["Job Spooler · spooler.py"]
        Spl["JobSpooler"]
        SYNC["SYNC"]
        EMBED["EMBED"]
        GEN_L["GEN"]
        PROMPT_L["PROMPT"]
        EVAL_L["EVAL"]
        TAG_L["TAGGING<br/>(CPU)"]
    end

    subgraph INF ["Local Inference"]
        EMB["Ollama<br/>(embeddings)"]
        VLM_N["Ollama (VLM)"]
        WD14_N["WD14 Tagger"]
        LAB_N["Color Extractor<br/>(CIE L*a*b*)"]
        UMAP_N["UMAP"]
    end

    COMFY_N["ComfyUI"]

    subgraph DB ["Qdrant · Vector DB"]
        QC["AsyncQdrantClient"]
        IMG[("'images'<br/>768d + 256d + 3d")]
        ALN[("'alignment'")]
        CFG[("'app_config'")]
        REST[("muse_* · lora_* ·<br/>character_* · …")]
    end

    User -->|"clicks"| UI
    UI & IP & INV & MUSE -- "REST /api" --> API
    API -- "SSE /api/jobs/stream" --> UI
    API -- "spooler.submit()" --> Spl
    Spl --> SYNC & EMBED & GEN_L & PROMPT_L & EVAL_L & TAG_L
    SYNC --> QC
    EMBED --> EMB
    TAG_L --> WD14_N & LAB_N
    GEN_L -- "POST /prompt" --> COMFY_N
    PROMPT_L & EVAL_L --> VLM_N
    EMB & WD14_N & LAB_N & UMAP_N --> QC
    VLM_N --> QC
    COMFY_N -.->|"generated image → SYNC"| SYNC
    QC --> IMG & ALN & CFG & REST

    classDef fe fill:#dbeafe,stroke:#3b82f6,color:#1e3a8a
    classDef api fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef spooler fill:#faf5ff,stroke:#7c3aed,color:#581c87
    classDef lane fill:#ede9fe,stroke:#7c3aed,color:#3b0764
    classDef infer fill:#e0f2fe,stroke:#0369a1,color:#0c4a6e
    classDef gen fill:#ffedd5,stroke:#c2410c,color:#7c2d12
    classDef db fill:#f0fdf4,stroke:#15803d,color:#14532d

    class UI,IP,INV,MUSE fe
    class API api
    class Spl spooler
    class SYNC,EMBED,GEN_L,PROMPT_L,EVAL_L,TAG_L lane
    class EMB,VLM_N,WD14_N,LAB_N,UMAP_N infer
    class COMFY_N gen
    class QC,IMG,ALN,CFG,REST db
```

### ジョブ管理

```mermaid
graph TD
    subgraph Spooler ["JobSpooler · in-memory singleton"]
        PQ["Priority Queue<br/>(one per lane)"]
        AP["Auto-Pause Logic"]
    end

    GPU{"GPU Semaphore<br/>concurrency = 1"}

    subgraph Workers ["Lane Workers · asyncio tasks"]
        sw["SYNC"]
        ew["EMBED"]
        gw["GEN"]
        pw["PROMPT"]
        ev["EVAL"]
        tw["TAGGING<br/>(CPU, never paused)"]
    end

    PQ --> sw & ew & gw & pw & ev & tw
    gw & ew -->|"async with semaphore"| GPU
    AP -.->|"Tier 1 · pause when GEN / PROMPT active"| ew
    AP -.->|"Tier 1+2 · pause when GEN / PROMPT / EMBED active"| ev

    classDef worker fill:#ede9fe,stroke:#7c3aed,color:#3b0764
    classDef spooler fill:#faf5ff,stroke:#7c3aed,color:#581c87
    classDef gpu fill:#fef3c7,stroke:#d97706,color:#78350f

    class sw,ew,gw,pw,ev,tw worker
    class PQ,AP spooler
    class GPU gpu
```

---

## ライセンス

[MIT License](LICENSE)
