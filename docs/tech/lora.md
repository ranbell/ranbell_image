# LoRA — Technical Reference

**Ranbell Image v0.6.0**

How LoRA buckets, captioning, the pre-training check, the dataset export, the trainer container and the
comparison sheets fit together. How to use them: [Making a LoRA](../guide/lora.md). 日本語: [lora.ja.md](lora.ja.md)

---

## Overview

ranbell prepares a dataset and compares results; it never trains. The trainer lives outside the app
([external/musubi](../../external/musubi/README.md)) and the only thing the two share is a folder.

```mermaid
flowchart LR
  G[Gallery] -->|pictures| B[(lora_buckets)]
  B --> C[Caption job<br/>ALIGNMENT (EVAL) lane]
  C -->|describe: VLM| C
  C -->|strip: LLM| B
  B --> D[Pre-training check<br/>on request]
  B --> E[Export job<br/>SYNC lane]
  E --> F[/export folder<br/>/mnt/lora_export/]
  F --> M[external/musubi<br/>train · status · publish]
  M --> L[/ComfyUI loras/]
  L --> S[Sheet job<br/>GENERATION lane]
  S --> SH[(lora_sheets)]
  S -->|pictures| G
```

| Piece | Code | Runs on |
|---|---|---|
| Buckets and captions | `backend/app/lora/bucket.py`, `captioner.py`, `api.py` | ALIGNMENT (EVAL) lane (`lora_caption`) |
| Target models | `backend/app/lora/targets.py` | — |
| Pre-training check | `backend/app/lora/diagnose.py` | the request (heavy parts in a worker thread) |
| Export | `backend/app/lora/export.py` | SYNC lane (`lora_export`) |
| Comparison sheets | `backend/app/lora/sheet.py`, `sheet_graph.py`, `sheet_grid.py`, `sheet_api.py` | GENERATION lane (`lora_sheet`) |
| Trainer | `external/musubi/work/bin/train_lora.py`, `train_status.py`, `publish_lora.py` | its own container |

Buckets and sheets are stored in Qdrant (`lora_buckets`, `lora_sheets`), as payload only. A job per bucket
and per sheet is tracked in `active.py` (`ActiveJobs`); the spooler is the truth about whether it still exists.

---

## A picture in a bucket

Each item holds `full_caption` (what the VLM saw), `caption` (what goes into the dataset), `status`,
`edited` and `stale`.

```mermaid
stateDiagram-v2
  [*] --> pending_describe: added
  pending_describe --> pending_strip: VLM describes
  pending_strip --> done: LLM strips the targets
  pending_describe --> error
  pending_strip --> error
  error --> pending_describe: retry errors
  done --> pending_strip: targets or trigger changed (not hand-edited)
  done --> pending_describe: target model changed / describe again
  done --> done: hand edit (edited = true)
```

- **Hand edits win.** A recompute leaves an `edited` caption alone and marks it `stale` instead. "Rebuild
  hand-edited too" (`step: strip, force: true`) and "Describe all again" (`step: describe, force: true`) replace them.
- **A picture waiting to be described stays waiting** when the targets change. The strip runs after the
  describe, with whatever the targets are then — otherwise the describe would be skipped and the old
  description stripped.
- **Results that arrive late are dropped.** `apply_stripped` stores a strip only if the description, the
  trigger and the targets (`strip_setting`) are what they were when the strip started.
- A trigger is put in front of each caption once (`with_trigger`).

### Describe

The target model owns the describe prompt (`targets.py`). For Krea 2 it asks for flowing English sentences:
medium and style first, then each subject, then objects, setting, composition and **the camera — height,
side and framing, even for an ordinary shot** (an unsaid eye-level front view is shared by most pictures, so the
trigger would learn it). The picture's stored prompt and WD14 tags go along as hints the model may overrule.

- Pictures over `VLM_MAX_SIDE` = 1536 px are sent scaled down (orientation applied); VLMs spend image
  tokens in proportion to pixels.
- Output is capped at 1024 tokens (`num_predict`; `max_tokens` on an OpenAI-compatible server). A reply
  cut off there, or longer than 8000 characters, is an error ("the model may be looping"). No thinking is
  requested, so nothing else needs the output budget.
- A model that cannot read images answers with nothing; that is an error naming the cause.

### Strip

A text call rewrites the description so it no longer describes the targets — by name or by their visible
features — keeping everything else as written. A style target about colour, shading or lines removes the
rendering words only and keeps "dark brown hair" or "a blue sweater". A removed subject becomes a neutral
word ("a woman", "the character").

---

## Pre-training check

`GET /api/lora/buckets/{id}/diagnosis`, computed on request and never stored (captions and tags change
under it). No model calls. Advice only; it never blocks an export.

| Reading | Source | Rule (constants in `diagnose.py`) |
|---|---|---|
| **Burn-in** | WD14 tags (score ≥ `TAG_MIN_SCORE` 0.35) vs captions | a tag in ≥ `BURN_PRESENT` 60 % of the pictures and unsaid in ≥ `BURN_UNCAPTIONED` 70 % of their captions; not read below `MIN_IMAGES` 4. "Learn this" (`absorb_ok`) turns a risk into "intended" |
| **What the trigger learns** | each full description vs its caption | word-level diff; a word counts as taken out while the description has more of it than the caption, so writing it back anywhere clears it. Rewordings (`sitting` → `sits`), stop words, possessives and a subject swapped for a neutral word are not counted. Words are marked light/colour or style/medium. Top `STRIP_TOP` 40 |
| ↳ learning targets | full descriptions, captions | how many descriptions say each target word for word, and how many captions still do |
| ↳ words only this picture lost | same diff | pictures that lost ≥ `OWN_WORDS_MIN` 2 words no other caption lost |
| **Skew** | WD14 slots: distance, pitch, side, gaze, posture, room, time of day | one value ≥ `SKEW_SHARE` 70 % of all pictures; unknown counts against the share |
| **Near-duplicates** | dHash (9×8 grey) | ≤ `DUP_DISTANCE` 6 differing bits |

The diff is cached per (description, caption) pair (`lru_cache`, 4096), since the bucket view also uses it
on every poll to mark the removed words in the full text (`removed` spans, finished rows only). Either side
over `DIFF_MAX_TOKENS` 1500 tokens is not compared — `SequenceMatcher` slows to seconds on long repetitive
text — and is counted as `too_long`.

---

## The dataset format

`ranbell-lora-dataset/1`, written by `export.write_folder`:

```
<export folder>/<slug>/
  <sha256>.png    the picture, re-encoded: pixels only
  <sha256>.txt    its caption, trigger first, one line + newline
  meta.json
```

| `meta.json` key | Meaning |
|---|---|
| `format` | `"ranbell-lora-dataset/1"` |
| `bucket_id` | the bucket that owns the folder; another bucket never replaces it |
| `name`, `slug` | bucket name, folder name |
| `trigger`, `targets` | as set on the bucket |
| `target_model`, `caption_style` | e.g. `"krea2"`, `"prose"` — the trainer picks its recipe from this |
| `exported_at` | ISO 8601, UTC |
| `count` | number of pictures |
| `items[]` | `image`, `caption`, `sha256`, `width`, `height` (after orientation), `edited` |

- **Pixels only.** EXIF orientation and a non-sRGB ICC profile are applied, then the picture is written as a
  fresh PNG: no prompt, workflow, EXIF, XMP or ICC. Nothing names where the originals live.
- **Atomic.** The folder is built beside the old one and swapped in by rename; a trainer never sees half a set.
- **The slug follows the bucket name** (`[a-z0-9_-]`, 64 characters, `-2` when taken). The folder under an
  old name stays.
- The zip (`GET …/export.zip`) holds the same files under `<slug>/`. One build per bucket at a time; temp
  zips older than an hour are swept.
- Any trainer that reads image + same-name `.txt` pairs can use the folder (musubi-tuner, kohya sd-scripts,
  ai-toolkit).

---

## The trainer container

[external/musubi](../../external/musubi/README.md) mounts the export folder read-only at `/work/datasets`.

- `train <folder>` reads `meta.json`, checks every picture has a non-empty caption and the model files exist,
  frees the card (`POST /free` to ComfyUI, `keep_alive: 0` to Ollama, then waits for the preset's free VRAM),
  writes `dataset.toml`, caches latents (per sha) and text-encoder outputs (per caption hash), and trains.
  Out of memory → retried with 4 more swapped blocks, up to 26.
- Runs go to `work/output/<folder>-<time>/` with `train.log`, `summary.json` and a LoRA per epoch; the
  last one has no number.
- `status` reads the tensorboard logs; `publish` copies one epoch with the dates, session id and file names
  taken out of the safetensors metadata (weights byte for byte).
- A new target model is one entry in `targets.py` (ranbell) and one `Recipe` in `train_lora.py` (trainer) —
  see [Adding a target model](../../external/musubi/README.md#adding-a-target-model).

---

## Comparison sheets

A sheet is LoRA rows × strength columns on one seed, prompt, model set and sampling.

- **Render key** = hash of (final prompt, LoRA, strength). Strength 0 drops the LoRA, so rows with the same
  trigger share one 0 picture. The optional no-trigger column is strength 1 without the trigger.
- **Drawing order**: the shared 0 column first, then row by row (one LoRA stays loaded across its strengths).
  The job saves after every picture, so a stopped sheet keeps what it has; "draw the rest" retries failures too.
- **Graph**: built from ComfyUI core nodes per target model (`sheet_graph.py`, Krea 2: `LoraLoaderModelOnly`).
  Pictures go through the shared render path into the generated folder (`lora_sheet/`), with a `lora_sheet`
  payload naming the sheet, LoRA and strength.
- **Preview**: the newest in-flight JPEG frame per sheet, polled every 600 ms; `?after=<seq>` answers 204
  with the step only when the frame is the one already shown.
- **List**: each sheet is stored with its list summary (`summary`, versioned); the list reads only those.
  The time estimate is the median of the newest 30 sheets' medians.
- **PNG**: `sheet_grid.py` composes the grid (cells shrink to stay under 60 MP); a stack of up to 12 sheets
  shows only the settings that differ.

---

## The shared card

The app, ComfyUI, Ollama and the trainer share one GPU. The rules from [CLAUDE.md](../../CLAUDE.md) apply:

| Rule | Here |
|---|---|
| GPU work goes through the job scheduler | captions on ALIGNMENT (EVAL, auto-paused while rendering), sheets on GENERATION. Training is outside — pause the GENERATION lane by hand |
| Unload the VLM before drawing | the shared render path does it before a sheet picture is queued |
| The latent size is what fills VRAM | a sheet is capped at 4 MP a picture |
| A model that cannot read images fails silently | an empty describe is an error naming the cause |

### Limits

| | Limit | Where |
|---|---|---|
| Sheet picture | sides 256–4096 px, ≤ 4 MP, snapped to 16 | `sheet.py` `_clean_sampling` |
| Sheet sampling | steps 1–100, cfg 0–30 | same |
| Sheet shape | ≤ 16 LoRAs, ≤ 10 strengths (−2 to 3), ≤ 160 pictures, prompt ≤ 4000 | `sheet.py` |
| Stacked PNG | ≤ 12 sheets | `sheet_api.py` |
| Caption | ≤ 8000 characters (hand edit and VLM reply); VLM reply ≤ 1024 tokens | `api.py`, `captioner.py` |
| Bucket | name ≤ 200, ≤ 64 targets of ≤ 200 | `api.py` |

---

## API

All under `/api/lora`, behind the API token like the rest of `/api`.

| Method | Path | Does |
|---|---|---|
| GET | `/targets` | target models and their caption style |
| GET / POST | `/buckets` | list (summaries) / create (with pictures) |
| GET / PATCH / DELETE | `/buckets/{id}` | read (items with `removed` spans) / settings (name → folder, trigger, targets, model, `absorb_ok`) / delete (the exported folder stays) |
| GET | `/buckets/{id}/diagnosis` | the pre-training check |
| POST | `/buckets/{id}/images` | add pictures |
| DELETE | `/buckets/{id}/images/{sha}` | remove a picture |
| PUT | `/buckets/{id}/images/{sha}/caption` | hand edit |
| POST | `/buckets/{id}/recaption` | `{sha256s, step: describe\|strip, force}`; empty list = every picture |
| POST | `/buckets/{id}/resume` · `/stop` | captioning on / off; waiting pictures stay waiting |
| POST | `/buckets/{id}/export` | queue the folder export |
| GET | `/buckets/{id}/export.zip` | the same as a zip |
| GET | `/sheet-options` | ComfyUI model lists, samplers, target defaults, time estimate |
| GET | `/sheet-prefill/{sha}` | a gallery picture's prompt, seed, models and shape |
| GET / POST | `/sheets` | list (summaries) / create (and start) |
| GET / PATCH / DELETE | `/sheets/{id}` | read / rename / delete (stops the job) |
| POST | `/sheets/{id}/render` · `/cancel` · `/duplicate` | draw the rest / stop / copy with a new seed |
| GET | `/sheets/{id}/preview?after=` | the in-flight frame |
| GET | `/sheets/{id}/grid.png` | the sheet as a PNG |
| POST | `/sheets/stack.png` | several sheets stacked as a PNG |

---

## Tests

`tests/lora/` (no GPU, no models): item states and hand edits, captioning with a stubbed LLM, the
pre-training check, export (bare PNG, atomic swap, ownership), sheets (graph, render keys, limits, list
summaries) and the routes. `external/musubi/tests/` covers the trainer scripts.
