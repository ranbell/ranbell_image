# external/musubi — LoRA training container (Krea 2 for now)

An **example setup for an external resource**: it reads the LoRA datasets ranbell exports
(pictures + same-name `.txt` + `meta.json`) and trains a LoRA with
[kohya-ss/musubi-tuner](https://github.com/kohya-ss/musubi-tuner). ranbell itself never calls this
container — the only thing they share is the export folder.

The whole flow (bucket → captions → export → train → compare → publish) is in the
[LoRA guide](../../docs/guide/lora.md). 日本語: [README.ja.md](README.ja.md)

The image stays thin; the venv and the sources live in `work/` (CUDA 13.2 / Ubuntu 24.04 / Python 3.12).
Rebuilding keeps the venv and musubi, and swapping the base image is one line in the Dockerfile.

## License

- The files in this folder (compose, Dockerfile, the scripts in `work/bin/`) are MIT, like ranbell.
- musubi-tuner is not bundled; `musubi-setup` clones a pinned commit. musubi-tuner is Apache License 2.0
  (some directories follow their upstream projects' licenses — see the License section of its README).
- The Krea 2 models are under the [Krea 2 Community License](https://krea.ai/krea-2-licensing).
  Distributing a LoRA has conditions, e.g. the name must start with "Krea 2 …" and the notice must be kept.

## Where it lives, and mounts

Copy this folder **outside** the ranbell repository (`work/` grows to tens of GB: venv, models, results).

```sh
cp -r external/musubi /path/to/docker-musubi
cd /path/to/docker-musubi
```

| host | container | for |
|---|---|---|
| `./work` | `/work` | venv, musubi-tuner, `models/`, `cache/`, `output/` |
| `LORA_DATASETS_DIR` in `.env` | `/work/datasets` (read-only) | the folder ranbell's backend has mounted as `/mnt/lora_export` |

On the ranbell side, mount the same folder writable into the backend in `docker-compose.override.yml`:

```yaml
      - /path/to/lora/datasets:/mnt/lora_export
```

When the LoRA section of the admin screen says the export folder is "✓ Writable", it is ready.

## First run

```sh
cp .env.example .env          # LORA_DATASETS_DIR, and the ComfyUI / Ollama URLs (freed before training)
docker compose up -d --build
docker compose exec musubi musubi-setup   # venv and musubi-tuner (pinned commit)
```

Run folders are named with a time stamp in UTC; set `TZ` in `.env` (e.g. `TZ=Asia/Tokyo`) and rebuild for local time.

## File layout (Krea 2)

```
docker-musubi/                      ← where you copied this folder
├── .env                            LORA_DATASETS_DIR, ComfyUI / Ollama URLs
└── work/
    ├── models/
    │   └── krea2/                  ← training models (fetch and place them yourself)
    │       ├── raw.safetensors               Krea 2 Raw DiT (bf16, ~26 GB)
    │       ├── qwen3vl_4b_bf16.safetensors   text encoder (bf16, single file, ~8.9 GB)
    │       └── qwen_image_vae.safetensors    VAE (~250 MB)
    ├── venv/  musubi-tuner/        made by musubi-setup
    ├── cache/<bucket>/             latent and text-encoder caches
    └── output/<bucket>-<time>/     results (a LoRA per epoch, train.log, summary.json)

<LORA_DATASETS_DIR>/<bucket>/       written by ranbell (/work/datasets in the container, read-only)
    <sha>.png  <sha>.txt  meta.json

ComfyUI/models/loras/               where you copy the LoRA you pick
```

| file | source |
|---|---|
| `raw.safetensors` | huggingface.co/krea/Krea-2-Raw (gated — accept the license first) |
| `qwen3vl_4b_bf16.safetensors` | huggingface.co/Comfy-Org/Qwen3-VL `text_encoders/` |
| `qwen_image_vae.safetensors` | huggingface.co/Comfy-Org/Qwen-Image-Edit_ComfyUI `split_files/vae/` |

- **ComfyUI's fp8_scaled files do not work.** musubi reads bf16 and quantizes on its own; an fp8 file
  is read without its scales — no error, broken weights.
- The text encoder must be a **single `.safetensors`**, not a HuggingFace folder.
- The older flat layout (all three directly in `work/models/`) still works. To keep a file elsewhere,
  set `KREA2_DIT` / `KREA2_TE` / `KREA2_VAE` in `.env`.
- 64 GB of RAM is recommended (block swapping keeps part of the DiT on the CPU side).

## Training

```sh
docker compose exec musubi train                      # datasets exported so far
docker compose exec musubi train <bucket> --dry-run   # check only (prints the commands and TOML)
docker compose exec musubi train <bucket>             # 16gb preset (1024px, 16 epochs)
docker compose exec musubi train <bucket> --epochs 30
docker compose exec musubi train <bucket> --preset 16gb-safe   # with something else left on the card
```

What `train` does, in order:

1. **check** — meta.json, a non-empty `.txt` for every picture, the three models; stops before anything heavy
2. **free the GPU** — `POST /free` to ComfyUI, unload loaded Ollama models with `keep_alive: 0`, then wait
   up to 20 s for the preset's free-VRAM minimum, and stop if it is not reached
3. **TOML** — `output/<bucket>-<time>/dataset.toml` (bucketing on, no upscaling)
4. **run** — cache latents → cache text-encoder outputs → train
   - caches live in `cache/<bucket>/`; latents are reused per picture (sha)
   - text-encoder outputs are reused only while the captions hash the same
   - out of VRAM → retried with blocks_to_swap + 4 (up to 26)
5. **report** — `train.log`, `summary.json` (time, peak VRAM, settings), a `.safetensors` per epoch

Ctrl-C, closing the terminal or SIGTERM all stop the whole process group (nothing is left holding the GPU).
Runs are long; run it inside `tmux` or similar.

**Do not render in ranbell while training.** It is the same card; a render starting kills both.
Pause the GENERATION lane in ranbell's Control Room.

### Watching a run

```sh
docker compose exec musubi status            # latest run
docker compose exec musubi status <bucket>   # latest run of that dataset
docker compose exec musubi status -w 60      # refresh every 60 s (Ctrl-C to leave)
docker compose exec musubi status --list     # every run and its state
```

Progress (step, s/step, time left), per-epoch loss (mean/min/max) with the saved files, and a per-step
loss chart, read from the tensorboard logs in `output/<run>/logs`.

**Loss does not tell you which epoch is good.** Diffusion loss is measured at a random noise level each
step, so it is noisy and drops little. Read it for trouble (a jump, NaN, a run that stopped); judge the
saved epochs in ComfyUI. Once one looks right, Ctrl-C is fine — everything saved so far stays.

### A short trial first

A full run of 45 pictures × 30 epochs is over five hours. Run **5 epochs** first (45 × 5 = 225 steps,
about an hour) and draw epochs 1, 3 and 5 on a comparison sheet: by epoch 5 you can see where the LoRA is
heading — what it brightens, recolours or turns into a front view. Epoch 1 is too weak to judge.

```sh
docker compose exec musubi train <bucket> --epochs 5
```

If the direction is right, start the real run. There is no resume: a stopped run cannot be continued, so
the full run starts from the beginning (the latent cache is reused).

## Presets (16 GB cards)

Measured on an RTX 4060 Ti 16 GB (PCIe x8), rank 32.

| | resolution | blocks_to_swap | GC CPU offload | peak VRAM | s/step |
|---|---|---|---|---|---|
| `16gb` (default) | 1024 | 20 | — | 15.5 GiB | 15.3 |
| `16gb-safe` | 1024 | 26 | ✓ | 8.4 GiB* | 16.7* |

\* measured with one-line test captions; `16gb` with 18 pictures and VLM captions (hundreds of words).

Common: fp8 (`--fp8_base --fp8_scaled`), rank/alpha 32, lr 1e-4, adamw8bit,
`--timestep_sampling krea2_shift`, save every epoch, `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`.

Findings:

- **VRAM and speed follow blocks_to_swap** (~0.45 GiB per block); with gradient checkpointing the
  resolution matters little, so 1024 (what Raw was trained up to) is the default
- **Caption length costs VRAM too** (Krea 2 puts the text tokens in the same sequence as the image).
  Swap 16 fit one-line captions at 13.6 GiB and ran out on step 2 with real captions
- The desktop (browser, editor…) holds about 1 GiB of the card; leave room for it
- `16gb-safe` is for training with ComfyUI or similar still on the card

### Fixed cost per run

Before training, loading the 26 GB DiT and quantizing it to fp8 takes 1–3 minutes — fast when it was
just read (page cache), slower from an HDD. Latents are re-cached only for new pictures or a new resolution.

## The LoRA

`output/<bucket>-<time>/<bucket>.safetensors` (intermediate epochs as `-000004` and so on).
Use it with Turbo models (Krea's recommendation: train on Raw, infer on Turbo). Copy it to ComfyUI yourself.
Keys are `lora_unet_blocks_*` (792), which ComfyUI loads as is — **no conversion needed**.
The container runs as root; outputs are handed back to the owner of `work/output/` on the host.

## A copy to publish (Civitai etc.)

```sh
docker compose exec musubi publish <bucket>              # final LoRA of the latest run
docker compose exec musubi publish <bucket> --epoch 20   # that epoch
docker compose exec musubi publish <bucket> --all        # drop every metadata field
```

Writes `output/<run>/publish/`. The weights are copied byte for byte; only the metadata header changes.

- **kept**: training settings (rank, lr, epochs, optimizer, resolution…) — useful to users
- **removed**: training times, session id, base model / VAE file names, dataset folder names
- musubi never writes captions or tags; `ss_tag_frequency` and the like are removed in case a LoRA
  from another trainer is passed in

## Adding a target model

The dataset's `meta.json` names its `target_model`; that picks what gets trained. Adding a model is one entry on each side:

1. **ranbell:** one entry in `TARGETS` in `backend/app/lora/targets.py` — how captions read (prose or tags) and
   what the VLM is asked to describe. `available=True` makes it selectable in the bucket screen.
2. **trainer:** one `Recipe` in `RECIPES` in `work/bin/train_lora.py` — model files, musubi scripts,
   `network_module`, the model's own training flags, presets.

A dataset for a `target_model` without a recipe stops before anything runs and lists the supported ones.

**About Anima (looked into 2026-11; not supported for now):**

- musubi-tuner has no Anima support (no training script on main either). Anima trains with
  **kohya-ss/sd-scripts' `anima_train_network.py`** (documented) or the author's diffusion-pipe. A Recipe for
  it would need recipes to own their dataset-config and command building per trainer (sd-scripts uses a
  different dataset TOML and caches through options of the training command).
- Files: the **Base** DiT (`anima-base-v1.0.safetensors` — the model card says to train LoRAs on Base),
  the text encoder `qwen_3_06b_base.safetensors` (Qwen3 0.6B), and the same `qwen_image_vae.safetensors` as Krea 2.
- Notes: **do not train the LLM adapter** (it degrades easily); keep the learning rate low (the card: 2e-5 for
  rank 32); `--fp8_base` is unsupported, but at 2B bf16 should fit; `sigmoid` timesteps, shift 1.0.
- Captions mix Danbooru-style tags (lowercase, spaces, a fixed order) and prose; the ranbell Target would use
  `caption_style="tags"`, with each picture's WD14 tags passed as recommendations.
- License: **CircleStone Labs Non-Commercial** (+ NVIDIA Open Model License) — the model and LoRAs are
  non-commercial; generated images are not restricted.

Why it was set aside: Krea 2 Turbo is faster and follows prompts better. **To get an Anima look, gather pictures
made with an Anima model into a bucket and keep the target model at Krea 2.** (The source model of the
pictures is unrelated to the target. Check the output terms of any fine-tune you take pictures from.)

## Updating

This folder is a copy, so a newer ranbell does not reach it by itself. After updating ranbell, bring the
changed files across and rebuild — **not while a run is training** (the container is recreated):

```sh
cd /path/to/ranbell_image
diff -r external/musubi /path/to/docker-musubi -x work -x .env -x '__pycache__' -x .pytest_cache; \
  diff -r external/musubi/work/bin /path/to/docker-musubi/work/bin -x '__pycache__'   # what changed
cp external/musubi/{Dockerfile,compose.yml,.env.example} /path/to/docker-musubi/
cp external/musubi/work/bin/* /path/to/docker-musubi/work/bin/

cd /path/to/docker-musubi
docker compose up -d --build
docker compose exec musubi status --list     # the commands answer; past runs are listed
```

- `work/` (venv, musubi-tuner, models, caches, runs) is kept; nothing is downloaded again.
- Compare `.env.example` with your `.env` for new settings.
- If `MUSUBI_COMMIT` in `work/bin/setup.sh` changed, run `docker compose exec musubi musubi-setup` again.

## Troubleshooting

| What you see | Why, and what to do |
|---|---|
| `exec: "status": executable file not found in $PATH` | The image predates that command. Rebuild it (see Updating). Until then, `docker compose exec musubi /work/bin/status` works |
| `no configuration file provided: not found` | `docker compose` was run outside this folder. `cd /path/to/docker-musubi` first, or add `-f /path/to/docker-musubi/compose.yml` |
| `train` lists no dataset / not the one you expect | Export the bucket from ranbell ("Export folder"); the folder name is shown on the bucket screen and follows the bucket's name. `LORA_DATASETS_DIR` must be the folder ranbell mounts as `/mnt/lora_export` |
| Stops with "only N GiB of VRAM is free (need M)" | Something still holds the card: pause the GENERATION lane, close other GPU apps, or use `--preset 16gb-safe` |
| Out of memory after the automatic retries | `--preset 16gb-safe`; long captions cost VRAM too |
| Both the training and a render died | A render started on the same card. Pause the GENERATION lane before training |
| The LoRA washes pictures out / ignores the prompt's light or angle | The captions left the light (or the camera) unsaid, so the trigger learned it. See [Making a LoRA — what goes into the targets](../../docs/guide/lora.md#2-trigger-word-and-targets) |

## Tests

```sh
python3 -m pytest tests     # needs neither a GPU nor musubi
```
