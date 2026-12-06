<div align="center">

<img src="assets/ranbell_image_logo.png" alt="Ranbell Image" width="120" />

# Ranbell Image

**Local AI image studio — discover by meaning, synthesize by instinct.**

[![Version](https://img.shields.io/badge/version-0.6.0-blue)](https://github.com/ranbell/ranbell_image/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker)](docker-compose.yml)
[![ghcr.io](https://img.shields.io/badge/ghcr.io-ranbell%2Franbell--image-blue?logo=github)](https://github.com/ranbell/ranbell_image/pkgs/container/ranbell-image-backend)
[![Qdrant](https://img.shields.io/badge/Qdrant-v1.20-6B4FBB)](https://qdrant.tech/)
[![Ollama](https://img.shields.io/badge/Ollama-local_AI-grey)](https://ollama.ai/)
[![ComfyUI](https://img.shields.io/badge/ComfyUI-integration-orange)](https://github.com/comfyanonymous/ComfyUI)
[![WD14](https://img.shields.io/badge/WD14-tagger-pink)](https://huggingface.co/SmilingWolf)

**日本語版はこちら → [README.ja.md](README.ja.md)**

</div>

## Features at a glance

One studio for the whole loop — find pictures, make new ones, and teach a model what you like — with everything kept on your machine.

| | Feature | What you do with it |
|---|---|---|
| 🎬 | [**Muse**](#-muse--shoot-a-picture-by-talking) | Shoot a picture by talking with a cast; a board to approve, then the real take |
| 🔍 | [**Discover**](#-discover--search-by-mood) | Search the gallery by meaning, keywords, tags and colour — all at once |
| ⚗️ | [**Synthesis**](#-synthesis--prompt-alchemy-studio) | Forge a prompt from 1–6 reference pictures and send it to ComfyUI |
| 召 | [**Invoke**](#invoke--summon-seeds-from-nothing) | Up to six spirits grow prompt seeds in parallel from your mood, colours and rough intent |
| ✨ | [**Inspire**](#-inspire--9-exploration-modes) | Nine ways to wander the collection, and a brainstorm partner |
| 📊 | [**Analyze**](#-analyze--see-the-collection-as-a-whole) | See the whole collection: semantic map, colour space, tag network |
| 🧪 | [**LoRA**](#-lora--teach-a-model-your-style-or-your-character) | Turn chosen pictures into a dataset, train it next door, compare epochs on a fixed seed |
| 🎛️ | [**Control Room**](#-control-room--command-center-for-every-job) | Every job in one queue: pause, reorder, watch the GPU |

**Contents:** [Documentation](#documentation) · [System Requirements](#system-requirements) · [Quick Start](#quick-start) · [Development](#development) · [Architecture](#architecture) · [License](#license)



---

![Main Gallery](docs/screenshots/01_01_gallery.png)
![Detail Info](docs/screenshots/01_02_gallery.png)



## What is Ranbell Image?

It started with a single question: *"What if I could search my images by mood, not by filename?"*

After discovering [Qdrant](https://qdrant.tech/) and what semantic search could do, it felt like there was more here than search. What began as an experiment grew, feature by feature, into a studio for AI image creators.

Ranbell Image is a **fully local** application. Your images never leave the machine.

> *This application was designed and built in close collaboration with [Claude](https://claude.ai) (Anthropic). Architecture decisions, feature design, and every line of code emerged from that collaboration — a real example of what becomes possible when domain knowledge meets AI that can build.*

---



## Features



### 🎬 Muse — Shoot a picture by talking

You don't write a prompt. **You direct**, as the showrunner.

Start by picking one or two of 30 Muses (actresses).

![Muse studio](docs/screenshots/X1_muse_overview.png)

Say "walk down the park path chatting with each other" and the actress (and, if you called a crew, the crew) writes that state into a ledger, then turns it into an image prompt.

![Muse ledger](docs/screenshots/X2_muse_ledger.png)

Look at the test shot — *is this okay?* If it is, go to the final with **the same seed**.

![Muse take](docs/screenshots/X3_muse_take.png)

#### What else it does

- **The ledger holds the shot** — clothes, pose, expression, place, light, background, and framing are fields, rewritten as a diff on every turn. Say it again and it lands on the next turn
- **Solo, duet, or a full crew** — one actress, two (each with her own lines and side of the frame), or one of six crew presets
- **Test shot → final** — each test press draws a fresh seed; the final keeps **the seed you approved** and only raises the steps
- **It knows which model family a workflow belongs to** — Anima and Krea2 want different steps, and only one of them takes a negative prompt. cfg and resolution are whatever the workflow was saved with
- **After the shoot** — she writes a secret diary nobody sees, posts something short in the green room, and now and then goes out with friends. Next time, those memories are in her preamble
- **Video prompts — beta** 🧪 — take any still into a video studio and talk with an actress about what it could become. She proposes a few directions and writes the shot into a video prompt. Early days: the shape of it may still change

The Muse guide and technical reference are in Japanese:

> 📖 [Creator's Guide — Muse](docs/guide/muse.md) · [Technical Reference](docs/tech/muse.md)

---



### 🔍 Discover — Search by mood

Every image is stored in Qdrant as an [Ollama](https://ollama.ai/) embedding. Search works at the level of meaning.

- **Semantic search** — type `"a melancholy girl standing still"` and it finds images that *feel* like that
- **Keyword search** — full-text search across prompts, descriptions, and model names
- **Tag search** — [WD14](https://huggingface.co/SmilingWolf) tags every image with 1,000+ Danbooru categories; AND/OR filters and autocomplete
- **Color search** — pick a hex color; matching is perceptually accurate in CIE Lab space, with an option to exclude opposite hues
- **Filters compose** — semantic + tags + color + rating + alignment score at the same time

![Semantic search](docs/screenshots/JA_02_search_semantic.png)



### ⚗️ Synthesis — Prompt Alchemy Studio

Pick 1–6 reference images, set influence weights, write a short instruction, and the studio writes a prompt for the model you use — then sends it to ComfyUI.

**Example:** pin two character images at 70% / 30% and write *"add bunny ears and a summer dress."* For Krea 2, each picture is read on its own into a **scene sheet** — the heavier one gives the person, the lighter one's features are mixed in by its weight — and the prompt is written from the sheet. For tag-based models, WD14 pulls vocabulary from each image in proportion to its weight and settles contradictions (hair color, say) for the heavier one.

Choose an output style to match your model:


| Style                | Best for                     | Shape of the output                                      |
| -------------------- | ---------------------------- | -------------------------------------------------------- |
| **Natural Language** | Anima and similar models     | A tag line + a Visual Script (prose with inline tags)    |
| **Danbooru Tags**    | Tag-trained SD-family models | Comma-separated tags only                                |
| **Detailed**         | Krea 2                       | A visual script written from the scene sheet             |
| **MOSS-Image**       | MOSS-Image                   | A caption, a layout (JSON boxes) or tags in its order    |


- **A scene sheet you can steer** (Krea 2 / MOSS) — fix a box by hand, say a change in one line ("make it night"), or pick a direction for the light, camera, moment or world; lock what must stay. Writing again does not re-read the pictures
- **Staging and objects** — keep the reference's pose, catch it mid-movement, or restage it; keep, simplify or elaborate the props
- **One last look** — the reference and a ledger of every change are read back into one consistent picture before writing
- **The render is read back** and checked against the sheet box by box; "write it again, emphasising these" for what it dropped
- One-click ComfyUI submit, streamed output, and a run that survives a browser reload
- Runs on Ollama (its own model setting) or an external OpenAI-compatible server

> 📖 [Creator's Guide — Prompt Alchemy](docs/guide/prompt-alchemy.md) · [Technical Reference](docs/tech/prompt-alchemy.md)

![Prompt Studio-1](docs/screenshots/04_01_prompting.png)
![Prompt Studio-3](docs/screenshots/04_03_prompting.png)

---



### Invoke — Summon seeds from nothing

Up to six spirits take your mood, colors, and rough intent, and each grows a seed (prompt + image) **in parallel**, from its own philosophy. Adopt one into a full generation, or respin.



![Invoke panel](docs/screenshots/invoke_panel.png)


| Kanji | Name              | Role                                                          |
| ----- | ----------------- | ------------------------------------------------------------- |
| **映** | Mirror — Faithful | Realizes the intent on the centerline. Does not drift         |
| **逆** | Counter — Rebel   | Shows the shadow of the desire. Inverts exactly one axis      |
| **漂** | Wander — Stranger | Weaves in a rare guest element as if it had always been there |
| **奔** | Surge — Lunatic   | Accepts the impossible. Commits to low-co-occurrence tags     |
| **瞰** | Vantage — Oracle  | Full creative freedom. Striking results first                 |
| **愁** | Poet — Sorrow     | All in on cinematic melancholy: film grain, muted colours, nostalgic light |


- **Light mode**: 39 emojis, 4-axis mood sliders (warm/cool · still/moving · dense/sparse · concrete/abstract), color palette, person spec
- **Pro mode**: Direct prompt editing, topic-to-tags, per-spirit seeds
- **Live progress**: SSE streaming for prompt → image → score
- **Adopt / Respin / Send to generation**: keep it, roll that spirit again, or hand it off

> 📖 [Creator's Guide — Invoke](docs/guide/invoke.md) · [日本語版](docs/guide/invoke.ja.md) · [Technical Reference (Japanese)](docs/tech/invoke.ja.md)

---



### ✨ Inspire — 9 exploration modes


| Mode             | What it uses                   | Best for                                     |
| ---------------- | ------------------------------ | -------------------------------------------- |
| **Serendipity**  | Qdrant vector search           | Finding "similar, but not the same"          |
| **Alchemy**      | Qdrant vector math (A + B − C) | "This composition + that palette − the city" |
| **Morph**        | Qdrant LERP (5 steps)          | The taste that sits between A and B          |
| **Anomaly**      | WD14 tag co-occurrence         | Rare combinations, intellectual finds        |
| **Inversion**    | Qdrant + VLM (Ollama)          | Opposites: day↔night, light↔dark             |
| **Discovery**    | Qdrant DiscoverQuery           | "What is the anti-image of this?"            |
| **Blend**        | Qdrant weighted centroid       | Mixing moods by ratio                        |
| **Outlier**      | Qdrant + UMAP density          | The most isolated image in the collection    |
| **Group Search** | Qdrant GroupBy                 | Results grouped by model or category         |


> 📖 [Creator's Guide — Inspire & Brainstorm](docs/guide/inspire-brainstorm.md) · [Technical Reference](docs/tech/inspire-brainstorm.md)

![Inspire-1](docs/screenshots/05_01_inspire.png)
![Inspire-2](docs/screenshots/05_02_inspire.png)

---



### 📊 Analyze — See the collection as a whole

**Semantic map (UMAP)**
768-d embeddings compressed to a 2D scatter. Neighbors sit together. K-means finds clusters. Hover for a thumbnail. Click to search.

**Color 3D**
Each image's dominant color plotted in CIE Lab. Rotate it and the bias in your palette is obvious.

**Tag network**
Tags as nodes, co-occurrence as edges, force-directed. Dense clusters are your visual vocabulary. Click a node to search.

![Analyzer-1](docs/screenshots/JA_06_01_analyzer.png)
![Analyzer-2](docs/screenshots/06_02_analyzer.png)
![Analyzer-3](docs/screenshots/06_03_analyzer.png)



### 🧪 LoRA — Teach a model your style or your character

Pick the pictures that share what you want learned, and Ranbell Image turns them into a training set: a vision model writes each caption, and what the LoRA should learn is taken back out of the words — **whatever the captions leave unsaid is what the trigger word absorbs**. Training runs in a separate container next to ranbell; the result comes back to a comparison sheet.

```
Gallery ─▶ Bucket ─▶ Captions ─▶ Pre-training check ─▶ Export ─▶ Train ─▶ Compare ─▶ Publish
 (pick)    (gather)  (VLM, auto)  (what will burn in)  (folder)  (musubi)  (sheets)  (optional)
```

- **Captions written for you** — the VLM describes everything it sees, camera position included; your learning targets (how a style is painted, a character's hair and eyes…) are taken out by meaning. Fix any line by hand; the words taken out are marked in the full text
- **A check before an hour of training** — what most pictures share and the captions leave out, light and colour words the trigger is about to learn, a set shot one way, the same picture twice
- **A clean dataset** — bare PNGs with no prompt, workflow or EXIF, a caption per picture and a `meta.json`, readable by any trainer
- **Training outside ranbell** — [external/musubi](external/musubi/README.md) trains Krea 2 LoRAs with kohya-ss/musubi-tuner on a 16 GB card, frees ComfyUI and Ollama first, and reports progress per epoch
- **Comparison sheets** — one seed, LoRAs down and strengths across, 0 as the bare model; stack sheets, zoom four pictures together, save the grid as a PNG

**Handy in practice**

- **See what the trigger will learn before you train.** The check counts the words taken out of the captions — light and colour words included — so a LoRA about to learn "brighter" or "front view" shows up as a number, not after five hours
- **Write back what the strip took too much of.** The full description marks every removed word; put one back and the mark goes
- **Change the targets without describing again.** The VLM's description is kept, so a new target list only reruns the strip
- **Read the sheet against the bare model.** The 0 column is drawn once and shared, sheets stack on the same strength columns, and four pictures zoom together — telling epoch 10 from 20 takes one look
- **Stay in the studio.** The pictures come from your gallery and the sheets land back in it; captioning waits while a render runs, sheets go through the same job queue, and sizes are capped so a sheet cannot take the card down

[Making a LoRA →](docs/guide/lora.md) · [How it works →](docs/tech/lora.md)

<!-- screenshots: lora_01_bucket.png, lora_04_sheet.png (see docs/guide/lora.md) -->

---

### 🎛️ Control Room — command center for every job

Press `/` or the top-bar button to open the Control Room.

Scanning, tagging, embeddings, prompt alchemy, image generation, alignment scoring and LoRA captioning all run as jobs.

- Cancel, pause, resume, or reorder any job
- Pause a whole lane — PROMPT, GENERATION, TAGGING, EMBEDDING, ALIGNMENT. TAGGING is CPU-only and keeps running while the GPU is busy; scans and exports (SYNC) show in the job list
- ISA-101 style status lamps (Qdrant, Ollama, ComfyUI, GPU)
- All job history in one place

![Control Room](docs/screenshots/03_control_room.png)

---



## Documentation

Each feature has two kinds of docs. Pick the door that matches what you need.


| Feature                     | I want to use it                                                            | I want to understand how it works                        |
| --------------------------- | --------------------------------------------------------------------------- | -------------------------------------------------------- |
| **Muse** (shoot by talking) | [Creator's Guide →](docs/guide/muse.md)                             | [Technical Reference →](docs/tech/muse.md)       |
| **Invoke**                  | [Creator's Guide →](docs/guide/invoke.md) | [Technical Reference (Japanese) →](docs/tech/invoke.ja.md) |
| **Inspire & Brainstorm**    | [Creator's Guide →](docs/guide/inspire-brainstorm.md)                       | [Technical Reference →](docs/tech/inspire-brainstorm.md) |
| **Prompt Alchemy**          | [Creator's Guide →](docs/guide/prompt-alchemy.md)                           | [Technical Reference →](docs/tech/prompt-alchemy.md)     |
| **LoRA**                    | [Making a LoRA →](docs/guide/lora.md) · [Trainer container →](external/musubi/README.md) | [Technical Reference →](docs/tech/lora.md)       |


The **Creator's Guides** cover how to use each mode, when to pick it, and how inputs map to outputs — with diagrams, no implementation details.

The **Technical References** cover algorithm specs, the math (L2 normalization, iterative normalization, LERP, sign inversion), Qdrant query patterns (DiscoverQuery, GroupBy, MRL two-phase), and the VLM 3-stage pipeline.

Also:

- [Qdrant collection design →](docs/tech/qdrant.md)
- [Job Spooler & Task Scheduling →](docs/tech/spooler.md)

---



## System Requirements

> ⚠️ **Install and start the three services below on your machine before launching Ranbell Image.**



### Required services


| Service                                                  | Role                                                         | Default endpoint         |
| -------------------------------------------------------- | ------------------------------------------------------------ | ------------------------ |
| **Docker + Docker Compose v2**                           | App and Qdrant                                               | —                        |
| **[Ollama](https://ollama.ai/)**                         | Local LLM / VLM — prompt alchemy, image analysis, embeddings | `http://localhost:11434` |
| **[ComfyUI](https://github.com/comfyanonymous/ComfyUI)** | Image generation backend                                     | `http://localhost:8188`  |


An **NVIDIA GPU with 16 GB VRAM or more** is effectively required (comfortable VLM inference and generation).

### Verified models (Ollama)

These are the models used in development and confirmed to work:


| Role                                    | Model                                           | Install                             |
| --------------------------------------- | ----------------------------------------------- | ----------------------------------- |
| VLM — image analysis & prompt synthesis | `gemma4:e2b`                                    | `ollama pull gemma4:e2b`            |
| Embedding — semantic search             | `embeddinggemma:300m` ⚠️ required               | `ollama pull embeddinggemma:300m`   |
| **Muse — conversation, ledger, safety** | `gemma4:26b-a4b-it-qat` ⚠️ effectively required | `ollama pull gemma4:26b-a4b-it-qat` |


> ⚠️ **The embedding model must be** `embeddinggemma:300m`**.** The system uses Matryoshka embeddings for multi-resolution semantic search. Ordinary embedding models do not support this and cannot be substituted.
>
> Other Ollama-compatible models may work as a VLM, but they have not been tested.



### 🎬 Requirements for Muse

> ⚠️ **Muse is where the gap between "it runs" and "it works" is widest.** Nothing errors out with a smaller LLM or a different checkpoint — **but a shoot is only worth keeping with the combination below.**


|                 | What you need                                   | What happens without it                                                                                                          |
| --------------- | ----------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| **LLM**         | **Gemma 4 26B (A4B)** — `gemma4:26b-a4b-it-qat` | Neither the conversation nor the ledger lands where you aimed it. **With a smaller model a shoot does not come together at all** |
| **Image model** | An **Anima-family or Krea2-family** workflow    | Muse writes prompts with natural-language prose in them. A checkpoint that cannot read prose will not draw what it says          |


**Why Gemma 4 26B is needed**

- With a smaller LLM, **an instruction often fails to reach the picture.** The conversation carries on while the ledger stays still, which makes the failure **hard to notice**
- A studio shoot calls the LLM several times per turn — clerk, writer, actress, verify. One weak link and the whole turn degrades

**VRAM** — 26B (Q4_0) is about **15.6 GB**. It runs on a 16 GB card, **but not at the same time as image generation**: Muse always drops the LLM out of VRAM immediately before a render (`unload_vlm`, on by default). **24 GB or more leaves real headroom.**

**Workflows** — put the ComfyUI API-format json in `/mnt/comfy/workflows` (`COMFYUI_WORKFLOWS_DIR`). A filename containing `krea` is recognised as the Krea2 family, which **switches the step count and whether a negative prompt is sent** (Anima 20/30 steps with a negative; Krea2 4/8 steps without). cfg and resolution are taken from the workflow itself in both families.

### 🧪 Requirements for LoRA training (optional)

Collecting and captioning pictures needs nothing beyond the services above — **the VLM must be one that reads images**. Training runs in [external/musubi](external/musubi/README.md):

|                 | What you need                                                        |
| --------------- | -------------------------------------------------------------------- |
| **GPU**         | 16 GB VRAM (measured on an RTX 4060 Ti 16 GB: about 15 s a step at 1024 px) |
| **RAM**         | 64 GB recommended — part of the model is offloaded to the CPU side   |
| **Disk**        | About 40 GB for the Krea 2 Raw model (bf16, ~26 GB), text encoder (~8.9 GB) and VAE, plus ~0.5 GB per saved epoch |
| **Time**        | Pictures × epochs × ~15 s — 45 pictures × 30 epochs is about 5½ hours |

Training uses the same card as image generation: **pause the GENERATION lane in the Control Room while it runs.**

---



## Quick Start

**Prerequisites:** see [System Requirements](#system-requirements) above.

```bash
git clone https://github.com/ranbell/ranbell_image.git
cd ranbell_image

cp docker-compose.override.yml.example docker-compose.override.yml
# Edit docker-compose.override.yml — see the note below
```

> ⚠️ **Edit** `docker-compose.override.yml` **before you start:**
>
> - Source image folders: mount each as `/mnt/image/source/<label>` with `:ro` (read-only). The `<label>` becomes the folder name in the app.
> - Generated-image folder: mount as `/mnt/image/generated` **without** `:ro` (writable). Keep this separate from your source directories.

```bash
# Pre-built images from ghcr.io (recommended)
docker compose pull && docker compose up -d

# — or build locally —
docker compose up -d --build
```

Open **[http://localhost:3100](http://localhost:3100)** in your browser.

**LoRA training (optional):** mount a writable folder as `/mnt/lora_export` in the override — see [Using LoRA training](INSTALLATION.md#8-optional-lora-training).

**First run:** the app checks setup and opens **Admin → Diagnostics** if anything is missing (WD14 models, Ollama, INVOKE Vocab, ComfyUI workflows). Follow that, then click **SCAN** and run AI backfill from Admin. Full walkthrough: [INSTALLATION.md](INSTALLATION.md).

**Upgrading:** always update `docker-compose.yml` before you pull — new images with an old compose file run with yesterday's volumes (including the backup mounts) and service settings. Your `docker-compose.override.yml` is never overwritten. See [Upgrading an existing install](INSTALLATION.md#upgrading-an-existing-install).

---



## Development

The checks CI runs are one script, and the same script runs locally:

```bash
python -m pip install -r backend/requirements-dev.txt   # ruff, pytest, pip-audit
(cd frontend && npm ci)                                  # eslint
git config core.hooksPath .githooks   # once per clone: quick checks on commit, lint on push; CI runs the rest
scripts/check.sh                      # lint + test + build;  scripts/check.sh all  adds audit and secrets
```

A hook can be skipped with `--no-verify` when it has to be.

## Thanks

**[Qdrant](https://qdrant.tech/)** — this whole project exists because of Qdrant. The first time semantic vector search felt this graceful, I knew I had to build something with it. "Search images by meaning" became everything you see here. Thank you, Qdrant team.

**[Ollama](https://ollama.ai/)** — the local LLM/VLM that actually works. Every embedding, image analysis, prompt, and alignment score in Ranbell Image flows through it.

**[WD14 Tagger — SmilingWolf](https://huggingface.co/SmilingWolf)** — the EVA02-large model does large-scale Danbooru tagging with surprising accuracy. It underpins tag search, anomaly detection, and the danbooru vocabulary in prompt alchemy.

**[ComfyUI](https://github.com/comfyanonymous/ComfyUI)** — the most flexible generation environment. Ranbell Image closes the loop through its HTTP API: inspire → alchemy → generate → back into the collection.

**[UMAP](https://umap-learn.readthedocs.io/)** — turning 768-d embeddings into a map you can actually move around is still remarkable.

**[musubi-tuner — kohya-ss](https://github.com/kohya-ss/musubi-tuner)** — the trainer behind the LoRA workflow. It trains Krea 2 LoRAs on a 16 GB card with fp8 and block swapping, and its plain dataset format is what let ranbell hand a folder over and stay out of training altogether.

---



## Architecture



### System overview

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





### Job orchestration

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



## License

[MIT License](LICENSE)