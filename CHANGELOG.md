# Changelog

All notable changes to Ranbell Image are documented here.

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) · Versioning: [Semantic Versioning](https://semver.org/)

---

## [Unreleased]

---

## [0.6.0] — 2026-12-01

Make a LoRA of your own style or character from the gallery, train it with a
container next to ranbell, and compare the epochs on a fixed seed.

### Added

- **LoRA buckets** 📦 — gather pictures from the gallery, and a vision model writes each one a training caption
  - Pick the **target model** (Krea 2 for now), a **trigger word** and the **learning targets** — what the trigger should stand for. The VLM describes everything it sees, camera position and expression included; a second step takes the targets out of the description by meaning, not by word match. A style target about colour or shading takes out the rendering words and keeps the colours of things
  - Every caption can be corrected by hand, and a hand edit is never overwritten by a later rebuild unless you ask. **Describe all again** after the describe prompt changes, **Stop** while captioning, and captioning waits for the card while a render runs
  - The **full description** can be unfolded under each caption with the words the strip took out marked, so a hand fix knows what to write back; the mark goes once the word is back
  - Hover a picture to see the whole thumbnail, not the square crop
- **Pre-training check** 🩺 on each bucket, before an hour of training is spent. Advice only; it never blocks an export
  - **Burn-in forecast**: tags most pictures have and most captions leave out (from the library's WD14 tags). A tag you want learned can be marked "Learn this". Each tag says what kind of thing it is (style, expression, shot, light, appearance, background) with a rule of thumb for learning it or writing it; one click lists only the pictures whose captions leave it out, each marked 🔥 in the caption list until it is written in
  - **What the trigger learns**: the words the strip took out of the descriptions, counted per caption, with light/colour and style/medium words marked — the reading that shows a style LoRA about to learn "brighter". Each learning target says whether any description uses it at all (catching typos) or only a few do; style words most descriptions use that are not targets are listed too
  - **Words only one picture lost**, for captions the strip over-reached in; **composition skew** (one distance, angle, place or time of day); **near-duplicates**
- **Dataset export** — a folder of bare PNGs (no prompt, workflow, EXIF or colour profile; orientation and colour applied to the pixels), one `.txt` caption each and a `meta.json`. Nothing in it says where the originals live. The folder is named after the bucket and follows a rename; the old folder stays. Also as a zip. The admin screen says whether the export folder is mounted and writable
- **external/musubi** — a LoRA training container for Krea 2, built on kohya-ss/musubi-tuner, kept outside ranbell and reading the export folder. `train` checks the dataset and models, frees ComfyUI and Ollama from the card and trains with presets measured on a 16 GB card, retrying with more offload on out-of-memory; `status` shows progress, ETA and loss per epoch; `publish` writes a copy for sharing with the dates and file names taken out of the metadata
- **LoRA comparison sheets** 📊 — one seed and one prompt, LoRAs down and strengths across, with 0 as the bare model shared by rows with the same trigger. Optional no-trigger column. Opened from a bucket (its LoRAs and trigger filled in), from a gallery picture (its prompt, seed and shape) or empty
  - The picture being drawn shows as it forms; Stop, draw the rest, duplicate with a new seed. A sheet is capped at 4 MP a picture and 100 steps, so it cannot take down the shared card
  - **Stack sheets** on shared strength columns, showing only what differs between them; a **compare board** zooms and pans up to four pictures together; **Save PNG** with the headings written on, choosing what is written (strength, LoRA, model, details); with pins on the sheet, only the pinned pictures are saved, side by side at full size
  - The list groups by day, LoRA folder, LoRA or model, filters by period, model, LoRA folder, bucket and state, opens the newest three groups and shows 50 rows at a time — made for a thousand sheets
- **Compare in the gallery** ⇔ — select two to four pictures and put them side by side on the compare board: zoom and pan move them together, and Save PNG writes each one's LoRAs and strengths, base model and settings (read from its own graph), chosen as on the sheets
- **Refine can use its own Ollama model** (`refine_model` in the admin screen; empty falls back to the VLM model)
- **Checks on every push and pull request** (GitHub Actions): ruff, ESLint, the test suite, the frontend build, pip-audit / npm audit and a gitleaks secret scan. Images are published only after the checks pass, and a published image is scanned with Trivy
- **CodeQL** (Python, JavaScript, workflows) and **Dependabot** (pip, npm, Actions, Docker)
- **The same checks before a commit**: `scripts/check.sh` is what CI runs; `git config core.hooksPath .githooks` turns on a quick pre-commit check and lint before a push (tests and the rest run in CI)

### Changed

- **Qdrant 1.20.2** (from 1.20.0): faster batched searches that share a filter, and HNSW graphs built the classic way again. A patch update; the data needs no migration — checked by restoring this release's snapshots into 1.20.2
- **Refine rebuilds the sheet against the reference.** A ledger records what each step changed and why, and one last look at the reference rebuilds the whole sheet into one consistent picture — one story, one count, one body each, one place — keeping the reference's own pose. Placing leftover tags, staging and the objects are one call instead of three — each call had spent much of its time thinking afresh about the same sheet — and a new objects pass keeps, simplifies or elaborates the props
- **Mixing several references follows the sliders.** The weighted WD14 analysis — a share per reference in proportion to its weight, the lighter side of a contradiction dropped — is now the mix itself, not a hint the merge ignored
- **The screens load when first opened.** The first download was one 1.1 MB file with every screen in it; panels now load on first use, Vue is cached across releases, and the Analyzer's 3D plot uses a 1.6 MB build instead of 4.5 MB. A tab left open across an update reloads once instead of leaving dead buttons
- **The API token never travels in a URL** (query strings end up in proxy logs and history); the screens send it in a header or the same-origin cookie. The app's own page gets its token over plain HTTP on a LAN address too
- **Deleting every picture, erasing the cast's memory and resetting the cast ask for the phrase on the server too**, as schema changes and restores already did. A bare request used to run them; the dialogs now ask you to type `confirm`
- **A second press of a whole-library job button gets the job already waiting or running** instead of queueing it again. A job on a selection is queued every time
- **Other web pages can no longer reach the API through your browser.** CORS was open to every origin, so any page you opened could read the token from `/api/token` and call anything with it. CORS is off (set `CORS_ORIGINS` for a tool on another origin that needs it), `/api/token` answers only the app's own page, and the token cookie counts only on the app's own requests — not even from another service on the same host. Scripts and tools keep sending the token in a header as before
- **Clearing thumbnails deletes only thumbnails**: files laid out as the generator writes them, and nothing at all when the thumbnail folder is, contains or is inside a picture folder. It used to delete every `.webp` below the folder

### Fixed

- **The daily backup left out four collections**: the video studio's talks, the scan folders, and the LoRA buckets and sheets — hand-edited captions included. They are snapshotted and kept in the ledger like the Muse collections, and a test now fails when a new collection is not in the backup
- **Vision models that fail on WebP** get WebP pictures as PNG (Ollama and OpenAI-compatible clients)
- **Invoke opened with an empty workflow list** on its first open; the daily and stats panels stayed empty too
- **Behind nginx, the app's own page was refused its token** when served on a port (Host lost its port); nginx now passes Host as the browser sent it
- **A star set in the detail panel** did not show on the gallery grid after closing
- **`migrate-paths` with `/` as the old prefix moved the whole library**; both prefixes must now name a folder
- **A restore took any snapshot name as a path** on the Qdrant server; only a snapshot the collection has is accepted
- **The thumbnail route could serve a file outside the thumbnail folder**; only hex ids reach the path
- **The analyzer's 3D colour space answered with an error every time**, and the colour backfill failed at its last step
- **A picture id that is not one** (a typo, a cut-off link) is a 404 rather than a server error, on every picture route; so is a rating for a picture that is not there
- **The admin screen said "OK" when the server refused**; it now shows why
- **The AI tab's "cancel" button never appeared**, and the run buttons stayed pressable while the pipeline ran; both now follow the job, and cover WD14 tagging as well as embedding. The header shows the pipeline at either stage

### Removed

- `POST /api/ai/pipeline/cancel` — nothing called it, and it could not stop the tagging stage. The screen stops jobs by id

---

## [0.5.0] — 2026-11-03

The video studio, and a forging studio rebuilt for models that read sentences
instead of tags.

### Added

- **Video prompts — beta** 🧪
  - **Talk a still into a video.** Take any picture into the video studio and an actress looks at it with you. A still from a Muse shoot carries that shoot's theme and ledger in, and she remembers being in it; any other photograph gets an actress called in to riff on it with you
  - She proposes directions — carry on where it stands, let the camera reveal, go somewhere else, or change the world — and the one you pick is written into a timetable of segments and then into a video prompt
  - Each talk is its own record, searchable, with the pictures that became videos findable from the gallery. Quiet, moving or cut clips; camera moves planned on the timetable; what you said no to is held for the whole clip
  - It is beta: the shape of it may still change

- **The forging studio reads each reference on its own.** A multi-image mix used to be one tiled board capped at 336 px a picture, so six references arrived as thumbnails. Each is now read at full resolution in its own pass — about 9× the pixels at six references — and the sheets are merged in code rather than averaged by the model
- **The mix sliders decide who the picture belongs to.** They used to end up as nothing but a hint-word count, which is why they barely moved the result. The heaviest reference now owns identity, the rest contribute scene, and the plan is stated in the script
- **The finished picture is read back** and scored against the sheet it was written from, naming the boxes the render dropped, with a re-roll that emphasises them
- **Krea 2 prompts are written as a scene sheet** — JSON boxes filled by the model, then a visual script written from the sheet, with a length slider, re-asking when it comes back short, and what the people are doing written before how they look
- **MOSS-Image prompts** — caption, layout and tags
- **An external OpenAI-compatible server** can run Inspire and Refine, with every model in the list and the server's own temperature
- **A forging run is one work package**, so a browser reload rejoins it instead of losing it, and a progress diagram shows which phase is running and what is still to come
- **The studio remembers its dials** (output style, medium, staging) between visits

### Changed

- **Qdrant 1.20.0**, and the `images` collection is reached through an alias, so a future rebuild can be swapped in without downtime
- **Startup takes 52 ms where it took 15 s.** Payload indexes that already exist are no longer re-requested, and index drops look before deleting
- A collection copy is now bounded by **progress rather than a fixed deadline** — every call that returns resets the clock, and only a stall that lasts ends it. A fixed timeout failed the bigger library for being big
- Frontend on Vite 8, Vue I18n 11 and Node 22, with unused packages dropped; Pillow 13, decoding only PNG, JPEG and WebP
- Only ComfyUI's VRAM is freed, keeping its models in RAM, and every Ollama model is unloaded before any render is queued

### Fixed

- **A cancelled job is no longer reported as a success.** Cancelling is cooperative, and 11 of 47 runners never looked at the token — so the work ran to the end and the console said it had succeeded. Every runner now watches the token, and a job that returns with the token set is recorded as cancelled
- **Cancel reaches the render.** It used to work by dropping the socket, which never reached a queued ComfyUI job
- **A deleted picture takes its derived rows with it.** `images_color` and `alignment` were never deleted from, leaking a row for every file removed outside Ranbell — 398 of them on the live library. Existing leftovers are swept
- Drifted shot labels are read, and failed writes kept
- The video button sits in the action row where it belongs

---

## [0.4.1] — 2026-10-10

Scanning that touches only what changed, and prompt extraction for more ComfyUI workflows.

### Changed

- **A heal lists only folders whose mtime moved.** The scanner keeps a per-folder snapshot (`scan_dirs`); an unchanged folder is not opened, so a heal over an unchanged library is a stat per folder (~1 s over 16k images, where it used to stat and re-check every file)
- **A file is read only when it has to be** — `(size, mtime_ns)` matching what was recorded means unchanged; a file that vanished in one place and appeared in another with the same size and mtime is a rename or move, and its point is re-pathed without reading. New files are read once, the same bytes feed the hash, the metadata and the thumbnail, and they are processed in parallel
- **Copies of the same image are all remembered** (`dup_paths`). Before, two paths with the same bytes swapped places on every heal and one of them was re-hashed each time
- **The file watcher syncs only the folders that changed** (`scan_sync`), instead of running a whole-library heal for every saved file. Folders moved in or out, deleted or renamed are now picked up; changes arriving during a scan are queued, not dropped
- **A heal runs at startup**, so a newly mounted folder is picked up without pressing SCAN
- **Qdrant writes are batched**: identical updates share one operation, writes are sent without waiting and closed with a single wait, and the scanner's bulk calls use a long timeout. The first heal after an upgrade no longer times out
- Missing thumbnails are made when they are first requested, so scans no longer check every thumbnail
- The admin screen's mount counts and duplicate report come from the snapshot instead of walking and re-hashing the library

### Added

- **Strict check** in the admin screen — lists every folder, for files overwritten under the same name while the app was stopped. It is also the only scan that drops the images of a mount that was removed
- Metadata refresh can be limited to extraction methods (`POST /api/scan/refresh-metadata?methods=longest_text,direct_search`)

### Fixed

- **A mount that is missing or empty no longer loses its images.** A NAS late at boot, or a bind mount docker re-created empty, used to look like "everything in it was deleted"
- **Prompt extraction for more ComfyUI workflows** — text wired from `String Literal (Image Saver)` and `PrimitiveString`, through ControlNet / Inpaint / FluxGuidance conditioning, `SamplerCustomAdvanced` guiders, `StringConcatenate` (its delimiter is a separator, not a prefix), `KSamplerAdvanced //Inspire`, `ClownsharKSampler_Beta`, and `WD14Tagger` tags. Anima workflows built on Image Saver were falling back to the longest text and picking an unconnected prompt
- A negative wired through `ConditioningZeroOut` is no negative text (it used to report the positive), and Efficient Loader's negative is its own text instead of a copy of the positive

---

## [0.4.0] — 2026-09-20

The Muse release. A studio where you direct a photo shoot by talking to the model,
instead of writing a prompt.

### Added

- **Muse — shoot a picture by talking about it**
  - **The shot ledger is the record of truth** — clothes, pose, expression, place, light, background, framing and atmosphere are fields, rewritten as a diff on every turn. Say it again and the restatement lands on the next turn
  - **Three ways to shoot**: solo, duet (both written apart, each with her own lines and side of the frame), or a studio crew
  - **A crew of 30 across 17 jobs in 6 presets** (standard / vivid / photoreal / calm / flat / bold) — each seat argues for one ledger field in its own corner, and a single writer holds the pen, so the crew cannot overwrite each other
  - **Test shot → final**: the test shot draws a fresh seed on every press; the final keeps the seed you approved and only raises the steps, so what you approved is what gets finished
  - **Workflow families** — a workflow is recognised as `anima` or `krea2` from its filename, or from a `muse:family=…` marker in the graph. Each family names its own steps and whether a negative prompt is sent at all; cfg and resolution are whatever the workflow was saved with
  - **She answers as she writes** — her lines stream token by token over SSE, with ComfyUI preview frames during the render
  - **Characters**: 30 presets with four wardrobe sets each, reference boards for the roster, and chemistry between pairs that grows from what they shot together
  - **The green room** — after a shoot she writes a secret diary nobody sees, posts something short for the others to react to, now and then goes out with friends, and the Showrunner's habits are noted down. Those memories come back into the preamble of the next shoot
  - **Three layers of safety**: a clerk that reads one line at a time, a second reader before anything is stopped, and a floor that protects minors regardless of settings. Dark material is still shootable — only what must stop, stops

- **Control Room**
  - Retry and dismiss for finished and failed jobs (both used to 404 — the history, not the registry, is the source of truth)
  - A job whose resource is down now waits and runs when it comes back, instead of failing

- **Characters**
  - "Erase memory" — clears every character's accrued diary, chemistry and green-room data in one action

### Changed

- **One studio.** Muse Classic, Chronicle / Weave, the tag-driven Muse and the old three-stage redraw chain are retired. The URLs are folded into `/api/muse`
- **cfg and resolution come from the workflow**, not from Muse. They differ far more between checkpoints than between stages, and the graph already carries its author's answer. Muse's own canvas is kept for the reference boards in the roster, which have to match each other
- **Every code comment and docstring is in English** (about 6,200 lines) — the Japanese that remains is the text the product itself emits, kept in the original with an English gloss

### Fixed

- **Muse** — the chat input froze for good when a `muse_speaking` signal arrived mid-POST; a whole studio turn could leave it unusable
- **Muse** — the final render drew a different seed from the test shot that was approved (all six live sessions disagreed)
- **Muse** — `SAY:` and other field labels leaked into the bubbles; the eight-line costume block reached the screen as her dialogue
- **Muse** — two Muses' words piled into one bubble, and a seat's name tag showed a job title nobody in the room used
- **Muse** — the thumbnail vanished on exactly the turns she heckled
- **Muse** — a solo or duet turn crashed with a 500 for four days (a variable bound only inside the crew branch)
- **Muse** — her turn came back as "……" at 0.0 s whenever a new argument was added to the client but not to the facade
- **Muse** — the secret diary came back in kana with spaces between the words; the language rule read as "write it in kana" (measured 35% → 0%), and a kana page is now asked for again and the retry recorded
- **Muse** — the default outfit was not loaded when a studio shoot started
- **Muse** — prose and tags were cut mid-word; long prompts now stop at a sentence or a word boundary
- **Muse** — the chat rewound to the previous seat's words every time a new seat spoke
- **Muse** — a garment taken off and put back on never reached the picture again
- **ComfyUI** — every render shared one client id, so continuing a shoot with a retake broke image streaming and mixed up previews
- **ComfyUI** — a graph that zeroes its negative out (one text encoder, `ConditioningZeroOut`) had the negative prompt burned into the **positive**

---

## [0.3.1] — 2026-06-26

Version bump only; no user-visible change.

---

## [0.3.0] — 2026-06-21

### Added

- **Invoke / Pro Mode — major overhaul**
  - Topic-driven flow: free-text topic is converted to topic_tags + slogan before axis decomposition
  - Category section inputs: character / background / props / action / mood / camera
  - Topic expand button (⚡) — uses reference images as visual context to auto-fill 4 sections
  - WD14 tag autocomplete on all section inputs and character-tag field
  - Visual Spec tag adoption — click hair / clothing / accessory / pose / expression tags to append to character tags; +all button for batch adoption

- **Invoke / Light Mode**
  - Section inputs and theme expansion applied to Light Mode
  - BM25 tag normalization added

- **Invoke / shared quality**
  - VLM refinement pass added for axis_tag_hints before spirit composition
  - Alignment score improved with BM25 token-match component
  - Spirit card progress bar wired to real processing phases (composing / generating / tagging)
  - Seasonal emoji category added
  - ComfyUI prompt output standardized to English

- **Refine**
  - Visual Script + category tag card (WD14 hair / clothing / pose / expression tags) implemented
  - Literal text rendering redesigned as Anima format, injected without VLM pass
  - WD14 common/unique tag separation and contradiction post-processing

- **Control Room**
  - WAITED queue displayed in ISA-101 style (separate from active)
  - Invoke thumbnail retry added

### Fixed

- **Invoke / Pro Mode** — all spirits converging to the same situation when a topic is given
  - Per-spirit scene variant generation (`generate_scene_variants`) — each spirit receives a distinct scene description
  - topic_tags distributed in tiers per spirit (core / interpretive / divergent)
  - VLM filter prompt tightened to exclude generic scene-setting tags
- **Inspire** — images from multiple sources bleeding into each other
- **Inspire** — speed improvements, stronger progress bar feedback
- **Refine** — character subject and action tags dropping from output
- **Refine** — BM25 weight priority in tag injection and prose correction

---

## [0.2.0] — 2026-06-14

### Added

- **Invoke** — Five spirits generate seeds from nothing, in parallel, each driven by its own creative philosophy
  - **Five spirits**: 映 Mirror / 逆 Counter / 漂 Wander / 奔 Surge / 瞰 Vantage — each interprets the same intent through a different lens
  - **Light mode**: 39-emoji mood palette, 4-axis mood sliders (warm/cool · calm/dynamic · dense/sparse · concrete/abstract), color palette, person spec
  - **Pro mode**: Direct prompt editing, topic-to-tags conversion via Ollama, per-spirit seed control
  - **Prompt format selection**: Danbooru+natural / natural only / Danbooru only
  - **Real-time SSE streaming**: `axis_done → spirit_composed → image_ready → spirit_done → session_complete`
  - **Per-spirit monologue animations**: each spirit reveals its inner voice with a distinct text animation
  - **Alignment scoring**: Ollama evaluates how well each generated image matches the original intent (gold frame ≥ 85% / obsidian frame ≤ 15%)
  - **Respin**: regenerate a single spirit without restarting the session
  - **Adopt**: bring a seed into the collection with full genesis metadata
  - **Send to Refine**: hand off a spirit's prompt to the full ComfyUI generation pipeline
  - **Session cancel**: abort an in-flight session at any time

---

## [0.1.0] — initial release

### Added

- **Gallery** — thumbnail browser, detail panel, rating and tag management
- **Search** — semantic search (MRL two-phase), keyword search, tag search (AND/OR), color search (CIE L\*a\*b\*)
- **Inspire** — 9 creative exploration modes (Serendipity / Alchemy / Morph / Anomaly / Inversion / Discovery / Blend / Outlier / Group Search)
- **Brainstorm** — LLM-assisted idea expansion
- **Prompt Alchemy** — synthesize prompts from 1–6 reference images, one-click ComfyUI submit
- **Control Room** — job management, lane control, service health lamps
- **Job Spooler** — 5-lane parallel processing (SYNC / EMBED / EVAL / GEN / PROMPT), GPU semaphore, auto-pause
- **Analyze** — UMAP semantic map, Color 3D, Tag Network
- **Admin** — AI backfill, WD14 vocabulary import
