# external/musubi — LoRA の学習コンテナ（今は Krea 2）

ranbell が書き出した LoRA データセット（画像＋同名 `.txt`＋`meta.json`）を読んで、
[kohya-ss/musubi-tuner](https://github.com/kohya-ss/musubi-tuner) で LoRA を作るための
**外部リソースの設定例**です。ranbell 本体はこのコンテナを呼びません。接点は書き出しフォルダだけです。

使い方の流れ（バケット → キャプション → 書き出し → 学習 → 比較 → 公開）は
[LoRA の作り方ガイド](../../docs/guide/lora.ja.md) にまとめています。

構成は「イメージは薄く、venv とソースは `work/` に置く」形です（CUDA 13.2 / Ubuntu 24.04 / Python 3.12）。
イメージを作り直しても venv と musubi は残り、ベースイメージの差し替えも Dockerfile の1行で済みます。

## ライセンス

- このフォルダのファイル（compose、Dockerfile、`work/bin/` のスクリプト）は ranbell と同じ MIT License です。
- musubi-tuner 本体は同梱していません。`musubi-setup` が固定コミットを `git clone` します。
  musubi-tuner は Apache License 2.0 です（一部のフォルダは元のプロジェクトのライセンスに従います。
  詳しくは musubi-tuner の README の License 節）。
- Krea 2 のモデルは [Krea 2 Community License](https://krea.ai/krea-2-licensing) です。
  作った LoRA を配布するときは、名前を「Krea 2 …」で始める、ライセンスの表示を付ける、などの条件があります。

## 置き場所とマウント

このフォルダを ranbell のリポジトリの**外**にコピーして使います（`work/` に venv・モデル・学習結果が数十 GB 溜まるため）。

```sh
cp -r external/musubi /path/to/docker-musubi
cd /path/to/docker-musubi
```

| ホスト | コンテナ | 用途 |
|---|---|---|
| `./work` | `/work` | venv、musubi-tuner、`models/`、`cache/`、`output/` |
| `.env` の `LORA_DATASETS_DIR` | `/work/datasets`（読み取り専用） | ranbell の backend に `/mnt/lora_export` としてマウントしているのと同じフォルダ |

ranbell 側は `docker-compose.override.yml` の backend に、同じフォルダを書き込み可でマウントします。

```yaml
      - /path/to/lora/datasets:/mnt/lora_export
```

管理画面の LoRA 節で、書き出し先フォルダが「✓ 書き込めます」になっていれば準備完了です。

## 初回

```sh
cp .env.example .env          # LORA_DATASETS_DIR と、ComfyUI / Ollama の URL（学習前にこの2つを空ける）
docker compose up -d --build
docker compose exec musubi musubi-setup   # venv と musubi-tuner（固定コミット）
```

学習結果のフォルダ名に付く日時は、既定では UTC です。日本時間にするなら `.env` に `TZ=Asia/Tokyo` を書いて、コンテナを作り直してください。

## ファイルの配置（Krea 2）

```
docker-musubi/                      ← このフォルダをコピーした場所
├── .env                            LORA_DATASETS_DIR、ComfyUI / Ollama の URL
└── work/
    ├── models/
    │   └── krea2/                  ← 学習に使うモデル（自分で取得して置く）
    │       ├── raw.safetensors               Krea 2 Raw の DiT（bf16、約26GB）
    │       ├── qwen3vl_4b_bf16.safetensors   テキストエンコーダ（bf16、単一ファイル、約8.9GB）
    │       └── qwen_image_vae.safetensors    VAE（約250MB）
    ├── venv/  musubi-tuner/        musubi-setup が作る
    ├── cache/<bucket>/             latent とテキストエンコーダ出力のキャッシュ
    └── output/<bucket>-<日時>/     学習結果（epoch ごとの LoRA、train.log、summary.json）

<LORA_DATASETS_DIR>/<bucket>/       ranbell が書き出す（コンテナからは /work/datasets、読み取り専用）
    <sha>.png  <sha>.txt  meta.json

ComfyUI/models/loras/               選んだ LoRA を手でコピーする先
```

| ファイル | 取得元 |
|---|---|
| `raw.safetensors` | huggingface.co/krea/Krea-2-Raw（gated。ライセンスに同意してから取得） |
| `qwen3vl_4b_bf16.safetensors` | huggingface.co/Comfy-Org/Qwen3-VL の `text_encoders/` |
| `qwen_image_vae.safetensors` | huggingface.co/Comfy-Org/Qwen-Image-Edit_ComfyUI の `split_files/vae/` |

- **ComfyUI 用の fp8_scaled 版は使えません。** musubi は bf16 を読んで自分で量子化します。
  fp8 のファイルを渡すとスケールを掛けずに読まれ、エラーにならずに重みが壊れます。
- テキストエンコーダは HuggingFace のフォルダ形式ではなく、**単一の `.safetensors`** が必要です。
- `work/models/` 直下に3つを置いた古い配置もそのまま使えます。別の場所に置くなら `.env` の
  `KREA2_DIT` / `KREA2_TE` / `KREA2_VAE` でファイルごとに指定できます。
- RAM は 64GB 以上が推奨です（ブロック退避で DiT の一部を CPU 側に置くため）。

## 学習

```sh
docker compose exec musubi train                      # 書き出し済みのデータセット一覧
docker compose exec musubi train <bucket> --dry-run   # 確認だけ（コマンドと TOML を表示）
docker compose exec musubi train <bucket>             # 16gb プリセット（1024px、16 epoch）
docker compose exec musubi train <bucket> --epochs 30
docker compose exec musubi train <bucket> --preset 16gb-safe   # カードに他を載せたまま
```

`train` が順に行うこと：

1. **確認**：meta.json、全画像に空でない `.txt` があるか、モデル3点。欠けていれば走り出す前に止まる
2. **GPU を空ける**：ComfyUI に `POST /free`、Ollama は読み込み中のモデルを `keep_alive: 0` で降ろす。
   そのあと空き VRAM がプリセットの下限に届くまで最大20秒待ち、届かなければ止まる
3. **TOML 生成**：`output/<bucket>-<日時>/dataset.toml`（bucket 有効、拡大なし）
4. **実行**：latent キャッシュ → テキストエンコーダ出力キャッシュ → 学習
   - キャッシュは `cache/<bucket>/`。latent は画像名（sha）単位で使い回す
   - テキストエンコーダ出力はキャプションのハッシュが同じときだけ使い回す（キャプションを直したら作り直す）
   - VRAM 不足で落ちたら、blocks_to_swap を 4 増やして自動でやり直す（26 まで）
5. **報告**：`train.log`、`summary.json`（所要時間・ピーク VRAM・設定）、epoch ごとの `.safetensors`

Ctrl-C・端末を閉じる・SIGTERM のどれでも、学習はプロセスグループごと止まります（GPU を握ったまま残りません）。
長時間なので、`tmux` などの中で動かすのがおすすめです。

**学習中は ranbell で描画しないこと。** 同じカードなので、描画が始まると学習も描画も落ちます。
ranbell のコントロールルームで GENERATION レーンを一時停止しておくのが確実です。

### 進み具合を見る

```sh
docker compose exec musubi status            # いちばん新しい学習
docker compose exec musubi status <bucket>   # そのデータセットの最新
docker compose exec musubi status -w 60      # 60秒ごとに更新（Ctrl-C で抜ける）
docker compose exec musubi status --list     # 全部の学習と状態
```

進捗（step・s/step・残り時間）、epoch ごとの loss（平均・最小・最大）と保存済みファイル、
step ごとの loss のグラフを出します。tensorboard のログ（`output/<実行名>/logs`）を読んでいます。

**loss で良し悪しは決まりません。** 拡散モデルの loss は毎 step ランダムなノイズ量で測るので揺れが大きく、
あまり下がりません。見るのは異常（急な跳ね、NaN、止まった学習）だけで、効き具合は保存した epoch を
ComfyUI で比べて決めます。良さそうな epoch が出たら Ctrl-C で止めて構いません（そこまでの保存は残ります）。

### まずお試しで回す

45枚 × 30 epoch の本番は5時間を超えます。先に **5 epoch** だけ回して（45 × 5 = 225 step、約1時間）、
epoch 1・3・5 を比較シートで描き比べてください。5 epoch の時点で、LoRA がどちらへ向かうか
（明るくしすぎる、色を変える、正面の構図に寄せる など）が見えます。1 epoch では弱すぎて判断できません。

```sh
docker compose exec musubi train <bucket> --epochs 5
```

方向が合っていたら、本番を回します。途中から再開する機能（resume）はないので、本番は最初から回し直しになります
（latent のキャッシュは使い回すので、その分は速くなります）。

## プリセット（16GB カード向け）

RTX 4060 Ti 16GB（PCIe x8）での実測（rank 32）。

| | 解像度 | blocks_to_swap | GC CPU offload | ピーク VRAM | s/step |
|---|---|---|---|---|---|
| `16gb`（既定） | 1024 | 20 | — | 15.5 GiB | 15.3 |
| `16gb-safe` | 1024 | 26 | ✓ | 8.4 GiB※ | 16.7※ |

※ 1行キャプションの試しデータでの値。`16gb` は 18枚・VLM が書いたキャプション（数百語）での値。

共通：fp8（`--fp8_base --fp8_scaled`）、rank/alpha 32、lr 1e-4、adamw8bit、
`--timestep_sampling krea2_shift`、epoch ごと保存、`PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`。

分かったこと：

- **VRAM も速さも、ほぼ blocks_to_swap で決まる**（1ブロック約 0.45 GiB）。勾配チェックポイントが
  効いているので解像度の差は小さい。だから Raw の学習解像度に合わせて 1024 を既定にした
- **キャプションの長さも VRAM を食う**（Krea 2 は文章のトークンも画像と同じ列に並べる）。
  swap 16 は1行キャプションでは 13.6 GiB だったが、本番のキャプションでは 2 step 目に OOM
- デスクトップ（ブラウザ、エディタ等）が 1 GiB 前後カードを使っている。その分も見込むこと
- `16gb-safe` は ComfyUI など別のものをカードに載せたまま回したいとき用

### 1回あたりの固定費

学習本体の前に、DiT（26GB）の読み込みと fp8 化で 1〜3 分かかります。モデルが HDD にあると、
直前に読んだばかり（ページキャッシュに残っている）なら速く、そうでなければ遅くなります。
latent キャッシュは新しい画像と解像度を変えたときだけ作り直します。

## 出来た LoRA

`output/<bucket>-<日時>/<bucket>.safetensors`（途中 epoch は `-000004` などの連番）。
推論は Turbo 系で（公式の推奨は「Raw で学習 → Turbo で推論」）。ComfyUI への配置は手作業です。
キーは `lora_unet_blocks_*` 形式（792個）で、ComfyUI がそのまま読めます。**変換は要りません。**
コンテナは root で動きますが、出力はホストの `work/output/` の持ち主に渡し直します。

## 公開用のコピー（Civitai など）

```sh
docker compose exec musubi publish <bucket>              # 最新の学習の最終版
docker compose exec musubi publish <bucket> --epoch 20   # その epoch のもの
docker compose exec musubi publish <bucket> --all        # メタデータを全部消す
```

`output/<実行名>/publish/` にコピーを作ります。重みは1バイトも変えず、ファイル先頭のメタデータだけ書き換えます。

- **残す**：学習の設定（rank、lr、epoch、optimizer、解像度など）。使う人の参考になる
- **消す**：学習した日時、セッション ID、ベースモデル・VAE のファイル名、データセットのフォルダ名
- キャプションとタグは musubi がそもそも書きません。他のツールで作った LoRA を渡したとき用に、
  `ss_tag_frequency` などがあれば消します

## ターゲットモデルを増やすには

学習するモデルは、書き出された `meta.json` の `target_model` で決まります。モデルを1つ増やすには、両側に1件ずつ足します。

1. **ranbell 側：** `backend/app/lora/targets.py` の `TARGETS` に1件。キャプションの書き方（文章かタグか）と、
   VLM への描写の指示をここで決めます。`available=True` にするとバケット画面で選べるようになります。
2. **学習側：** `work/bin/train_lora.py` の `RECIPES` に `Recipe` を1件。モデルファイル、musubi のスクリプト名、
   `network_module`、そのモデル専用の学習フラグ、プリセットを書きます。

知らない `target_model` のデータセットを渡すと、学習は走り出す前に止まり、対応しているモデルの一覧を出します。

**Anima について（2026-11 時点の調査。対応は見送り）：**

- musubi-tuner は Anima に対応していません（main にも学習スクリプトがない）。学習するなら
  **kohya-ss/sd-scripts の `anima_train_network.py`**（公式ドキュメントあり）か、作者の diffusion-pipe。
  Recipe を足すなら「学習器ごとに設定ファイルとコマンドの組み立てを持つ」形に広げることになる
  （sd-scripts はデータセット TOML の書式が違い、キャッシュも学習コマンドのオプションで行う）
- 必要なファイル：DiT は **Base 版**（`anima-base-v1.0.safetensors`。モデルカードが「LoRA は Base で学習」と明記）、
  テキストエンコーダ `qwen_3_06b_base.safetensors`（Qwen3 0.6B）、VAE は Krea 2 と同じ `qwen_image_vae.safetensors`
- 注意点：**LLM アダプタは学習させない**（壊れやすい）。学習率は低め（モデルカードは rank 32 で 2e-5 から）。
  `--fp8_base` は使えないが 2B なので bf16 のままで収まる見込み。タイムステップは `sigmoid`、shift 1.0
- キャプションは Danbooru 式タグ（小文字・スペース区切り・決まった並び順）と文章の混在。ranbell 側の
  Target は `caption_style="tags"` にして、各画像の WD14 タグを推薦として渡すのが合う
- ライセンスは **CircleStone Labs Non-Commercial**（＋NVIDIA Open Model License）。モデルと LoRA は非商用。生成画像は対象外

見送った理由：Krea 2 Turbo のほうが速く、プロンプトへの追従もよい。**Anima の絵柄が欲しいときは、
Anima 系モデルで作った画像をバケットに集め、対象モデル Krea 2 のまま LoRA にする**ほうが実用的。
（元画像がどのモデル製でも、対象モデルとは関係ない。配布されている派生モデルは、出力の利用条件を個別に確認すること）

## 更新のしかた

このフォルダはコピーなので、ranbell を新しくしても、自動では新しくなりません。ranbell を更新したら、
変わったファイルをコピー先に移して、コンテナを作り直してください。**学習中はやらないでください**（コンテナが作り直されて、学習が止まります）。

```sh
cd /path/to/ranbell_image
diff -r external/musubi /path/to/docker-musubi -x work -x .env -x '__pycache__' -x .pytest_cache; \
  diff -r external/musubi/work/bin /path/to/docker-musubi/work/bin -x '__pycache__'   # 何が変わったか
cp external/musubi/{Dockerfile,compose.yml,.env.example} /path/to/docker-musubi/
cp external/musubi/work/bin/* /path/to/docker-musubi/work/bin/

cd /path/to/docker-musubi
docker compose up -d --build
docker compose exec musubi status --list     # コマンドが動き、これまでの学習が並べば OK
```

- `work/`（venv・musubi-tuner・モデル・キャッシュ・学習結果）はそのまま残ります。ダウンロードし直すものはありません。
- `.env.example` と自分の `.env` を見比べて、新しい設定項目がないか確かめてください。
- `work/bin/setup.sh` の `MUSUBI_COMMIT` が変わっていたら、`docker compose exec musubi musubi-setup` をもう一度実行します。

## うまくいかないとき

| 症状 | 原因と対処 |
|---|---|
| `exec: "status": executable file not found in $PATH` | イメージが、そのコマンドが入る前のものです。作り直してください（「更新のしかた」）。それまでは `docker compose exec musubi /work/bin/status` で動きます |
| `no configuration file provided: not found` | このフォルダの外で `docker compose` を実行しています。先に `cd /path/to/docker-musubi` するか、`-f /path/to/docker-musubi/compose.yml` を付けてください |
| `train` の一覧にデータセットがない・名前が違う | ranbell のバケット画面で「フォルダに書き出す」を押してください。フォルダ名はバケット画面に出ていて、バケット名に合わせて変わります。`LORA_DATASETS_DIR` は、ranbell が `/mnt/lora_export` にマウントしているフォルダと同じにします |
| 「only N GiB of VRAM is free (need M)」で止まる | ほかのものがカードを使っています。GENERATION レーンを止めるか、ほかの GPU アプリを閉じるか、`--preset 16gb-safe` を使ってください |
| 自動のやり直しのあとも VRAM 不足で落ちる | `--preset 16gb-safe` にしてください。キャプションが長いほど VRAM を使います |
| 学習と描画が両方落ちた | 同じカードで描画が始まりました。学習の前に GENERATION レーンを一時停止してください |
| LoRA で絵が白く飛ぶ・プロンプトの光や角度が効かない | キャプションに光（やカメラの位置）が書かれていなかったので、トリガーがそれを覚えました。[LoRA の作り方 — 学習対象の決め方](../../docs/guide/lora.ja.md#2-トリガーワードと学習対象を決める) を参照してください |

## テスト

```sh
python3 -m pytest tests     # GPU も musubi も要らない
```
