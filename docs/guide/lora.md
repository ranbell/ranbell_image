# Making a LoRA — from the gallery to a LoRA (Krea 2 for now)

**Ranbell Image v0.6.0**

Gather pictures you like from the gallery into a **bucket**, and a VLM writes training captions for them.
When the set is ready, export it as a folder; training happens outside ranbell, in the trainer container
([external/musubi](../../external/musubi/README.md)). 日本語: [lora.ja.md](lora.ja.md) ·
How it works: [technical reference](../tech/lora.md)

```
gallery ─▶ bucket ─▶ captions ─▶ pre-training check ─▶ export ─▶ train ─▶ compare ─▶ publish
 (pick)    (gather)  (VLM, auto)  (what will burn in)  (folder)  (musubi)  (sheets)  (optional)
```

ranbell's part ends at the export. Starting and watching a training run are commands of the trainer container.

## At a glance

1. Select 30–50 pictures in the gallery → **📦 LoRA bucket** → create a bucket (model: Krea 2)
2. Set a made-up **trigger word** and the **targets** (what the LoRA should learn) → **Save and apply**
3. Wait for every row to be "done"; open **🩺 Pre-training check** and fix what it points at
4. **Export folder**
5. Pause the **GENERATION** lane in the Control Room
6. `docker compose exec musubi train <folder> --epochs 5` — a one-hour trial
7. Copy epochs 1, 3 and 5 into ComfyUI's loras folder, resume the GENERATION lane, compare them on a **📊 sheet**
8. If it heads the right way, train for real (`--epochs 30`); if not, fix the captions or targets and try again
9. Pick the epoch on a sheet, `publish` it if you share it

**Fewer failed runs:** a full run is hours, a trial is one. Most failures — pictures washing out, the prompt's
light or camera angle ignored, a prop in every picture — come from what the captions left unsaid, and they
already show at epoch 5. Check, trial, then train.

**What makes this easier:**

- The pre-training check counts what the strip took out of the captions, so you see what the trigger is about
  to learn — "brighter", "front view", a medium — before the card spends hours on it
- The full description marks the removed words; writing one back clears its mark, so a hand fix is a quick pass
- The VLM's description is kept: changing the targets reruns only the strip, in minutes, not the describe
- Comparison sheets share the bare-model column and stack on the same strengths, so epochs and strengths are
  read side by side on one seed
- Captioning and sheets queue behind renders on the same card, so a LoRA can be worked on while the rest of the
  app is in use (training itself still wants the GENERATION lane paused)

---

## 0. Setup (once)

1. **Mount the export folder.** In ranbell's `docker-compose.override.yml`, mount a host folder into the
   backend as `/mnt/lora_export` (writable) and recreate the backend.
   ```yaml
         - /path/to/lora/datasets:/mnt/lora_export
   ```
2. **Check it in the admin screen.** **Admin → Settings**, the two 📦 fields: under "Export folder"
   it should say "Writable". The other, "Caption model", falls back to the VLM model when empty —
   if you pick one, pick a **model that can read images**.
3. **Prepare the trainer.** Follow [external/musubi's README](../../external/musubi/README.md) to build the
   container, and put the three models Krea 2 training needs in place:

   ```
   docker-musubi/work/models/krea2/
     raw.safetensors               Krea 2 Raw (bf16, ~26 GB; accept the license on Hugging Face first)
     qwen3vl_4b_bf16.safetensors   text encoder (bf16, single file)
     qwen_image_vae.safetensors    VAE
   ```

   ComfyUI's fp8 files (`*_fp8_scaled`) **do not work** — the trainer reads bf16 and quantizes on its own.
   The full layout and download sources are in [external/musubi, "File layout"](../../external/musubi/README.md#file-layout-krea-2).

The full installation steps are in [INSTALLATION — Optional: LoRA training](../../INSTALLATION.md#8-optional-lora-training).

---

## 1. Gather pictures

Select pictures in the gallery and press **"📦 LoRA bucket"** in the tray at the bottom.

- For a new bucket, pick the **model** at the top left, type a name and press "Create with N".
  The model is which image model the LoRA is for (Krea 2 only for now); captions read differently per model.
- To add to an existing one, pick it in the list and press "Add N selected". Pictures already in it are skipped.
- Hover a picture to see the whole thumbnail, not the square crop.

Captioning starts in the background as pictures come in (it pauses itself while a render runs).

**How many, and which?**

| you want | pictures | how to pick |
|---|---|---|
| a style (rendering, lines, palette) | 30–50 | **same style, varied content** — people, objects, scenery, framing |
| a character | 20–30 | **same face, everything else varied** — expressions, angles, outfits, backgrounds |

If every picture shares a composition or a prop, that gets learned too. **Vary the camera** as well —
from above, from below, eye level: a set shot mostly from the front teaches the trigger "front view".
768 px on the short side is plenty. Resizing happens at training time (never upscaled).

---

## 2. Trigger word and targets

Set both at the top of the bucket screen and press **"Save and apply"**.
(Changing the "Model" in the same row later describes every picture again; hand-edited rows are kept and marked.)

### Trigger word

The word that calls the LoRA; it goes in front of every caption.
Use a **made-up word** (`zqx_style`, `rnbl_girl`). A real word mixes with what the model already knows.

### Targets (keywords)

What you list here, and the descriptions it stands for, **is removed from the captions**.

> **The trigger word learns what the captions leave undescribed.**
> So remove what it should learn, and describe everything else.

| you want | targets, e.g. | leave out |
|---|---|---|
| a style | the words for **how it is painted** — fills, shading, lines | the content: people, clothes, backgrounds — **and the light** |
| a character | their look (`white hair, blue eyes, hair ornament`…) | clothes, poses, backgrounds (things you want to change) |

- A **medium word such as "anime illustration" gets learned too** if you add it — the LoRA then turns a
  photograph-like prompt into an illustration. Leave it out to learn the style only.
- Colour or shading targets do not remove the colours of hair and clothes — only the words about rendering.
- Targets can change later; only the removal step runs again, the pictures are not re-read.

**Keep light and brightness out of the targets.** This is the mistake that breaks a style LoRA most:

- Take brightness or lighting words out of the captions and the trigger learns **"brighter"**. As the strength
  rises, faces and clothes wash out to white, and the prompt's own lighting (`golden hour`, `dramatic shadow`)
  turns into flat daylight.
- A soft look belongs to **how it is painted**, not to the light — say it with a painting word, and leave the
  light described in the captions.
- A **palette** word in the targets is learned as part of the style: it recolours clothes and hair at high
  strength. Put one in only when the palette is the style.

Make the targets about **how it is painted**, and let the captions keep saying how it is lit.
The pre-training check (below) shows how many captions each word was taken out of.

---

## 3. Check the captions

The VLM describes everything it sees, **camera position included** (eye level / from above / from below,
front / three-quarter / side, close-up to full body), and **the expression every time** (mouth open or closed,
eyes open or closed, where they look) — an ordinary front view and a mouth doing nothing are said too, so the
trigger does not absorb them.

When everything is "done", open **"Full"** on a few rows. The full description shows **the words the strip
took out, marked**:

- **A marked word is not a target** (`sleeves`, `dramatic` in "dramatic shadows") → write it back into the
  caption. The caption is saved when you click outside it, and the mark goes. Putting it back where it
  was reads best; appending it at the end also clears the mark
- **A word that should be gone is still there** (`minimalist`, `stylized` for a style) → add it to the targets and apply
- **Content disappeared** → edit that row directly

Hand edits are never overwritten by a recompute. To rebuild them after changing the targets, press
"Rebuild hand-edited too" — **it replaces what you added by hand**, so add by hand last.
Remove off-style pictures with "Remove" so the result does not blur.

After the describe prompt changes (a ranbell update, say), "Describe all again" has the VLM look at every
picture again. It starts on the second press and replaces hand-edited captions too.
"⏹ Stop" stops captioning; waiting pictures stay waiting and "Resume" goes on from there.

### Pre-training check

**🩺 Pre-training check** above the caption list forecasts what the trigger will learn besides its targets.

- **Burn-in forecast**: things in most pictures that the captions leave out (read from WD14 tags).
  Each row shows its kind (table below). Mark one "Learn this" if that is the point. To write it instead,
  "Show these n pictures" lists only the pictures that leave it out, each marked 🔥. Add it to a caption and
  click outside the box: that picture's mark goes away. The bar above the list counts the ones left
- **What the trigger learns**: the words the strip took out of the full descriptions, and how many captions lost each.
  **Light/colour** words (bright, sunlight, warm…) and **style/medium** words (anime illustration…) are marked,
  and the header counts light/colour words taken out of 20 % or more of the captions.
  Words lost from one caption only are folded away ("Show one-off words too")
- **Learning targets**: a target no description says word for word — a typo (`brigth`), or a word the VLM
  never uses (the strip may still take out its paraphrases). A target in fewer than 20 % of the descriptions
  is shown as weak too
- **Style words that are not targets**: style/medium words in more than half of the descriptions that are not
  targets. They stay in the captions, so the trigger does not learn them (they work only when a prompt says
  them). Add one to the targets if the trigger should carry it
- **Words only this picture lost**: a picture that lost two or more words no other caption lost — the strip
  over-reaching in one caption. Click it to go to the caption, with the full text open
- **Composition skew**: one distance, angle, place or time of day for nearly every picture
- **Near-duplicates**: the same picture twice

A notice says when hand-edited captions were not rebuilt after the targets changed — their old wording is
still counted.

#### Learn it, or write it?

Hover a burn-in row's kind label for a rule of thumb. When unsure, **write it**: written, it appears only when a
prompt asks for it; learned, it comes back every time the trigger is used.

| Kind | Examples | Rule of thumb |
|---|---|---|
| Style/medium | `sketch`, `traditional_media` | Learn it if it is the style you are training; another medium, write it |
| Expression | `closed_mouth`, `smile` | Write it (learned, every picture gets that expression) |
| Shot/place | `upper_body`, `indoors` | Write it, or make the set less one-sided |
| Light/colour | `backlighting`, `pastel_colors` | Write it (learned, brightness and colour shift at high strength) |
| Hair/clothes/items | `long_hair`, `black_dress` | For a style LoRA, write it; for a character LoRA, learning it is fine |
| Background/marks | `white_background`, `signature` | Write it, or drop the picture |

---

## 4. Export

**"Export folder"** writes `<folder>/` into the export folder:

```
<export folder>/<folder>/
  <sha>.png   picture, converted to PNG with every bit of metadata removed
  <sha>.txt   caption
  meta.json   model, trigger, targets, each picture's size
```

JPEG and WebP pictures become PNG too. The prompt, the ComfyUI workflow, EXIF and colour
profiles are all dropped (orientation and colour are applied to the pixels first, so nothing
looks different). Nothing says where the originals live, so the dataset can be handed on as it is.

The trainer reads the model from `meta.json` and picks that model's recipe. The format is described in the
[technical reference](../tech/lora.md#the-dataset-format); other trainers can read the folder too.

- When it is done, "Export finished (N pictures)" pops up.
- Pending or failed pictures block the export (hover the button for the reason).
- Exporting again replaces the whole folder. "Download zip" gives the same as a zip.
- The folder name comes from the bucket name (shown as "Folder"). Rename the bucket and
  "Save and apply", and the next export goes to a new folder. The folder under the old name stays,
  so v1 and v2 can be trained side by side.

---

## 5. Train

**Pause the GENERATION lane in ranbell's Control Room first.** It is the same GPU; a render during training kills both.

```sh
cd /path/to/docker-musubi
docker compose exec musubi train <folder> --dry-run    # check, run nothing
docker compose exec musubi train <folder> --epochs 5   # trial: about an hour for 45 pictures
docker compose exec musubi train <folder> --epochs 30  # the real run
```

- ComfyUI and Ollama are asked to free the card before training.
- A LoRA is saved every epoch. Total steps = pictures × epochs.
- Time on a 16 GB card: about 15 s a step; 45 pictures × 30 epochs ≈ 5 h 40 min, × 5 epochs ≈ 1 hour.
- Run it inside `tmux` or similar. Ctrl-C stops it; everything saved so far stays.
- A stopped run cannot be resumed; the real run starts over (the latent cache is reused).
- `--dry-run` shows whether the text-encoder outputs are rebuilt — they are whenever a caption changed.

### Watching

```sh
docker compose exec musubi status -w 60
```

Progress, time left, per-epoch loss and saved files. **Loss is for spotting trouble (jumps, NaN);
judge quality by the pictures.** A loss that barely moves is normal for diffusion models.

If `status` is "not found", the trainer image is older than the command — see
[external/musubi, Updating](../../external/musubi/README.md#updating).

---

## 6. Compare on a sheet

When training ends, resume the GENERATION lane and copy LoRAs from `output/<folder>-<time>/` into
ComfyUI's loras folder. To compare epochs, keep them **in a subfolder**
(`loras/Krea2/my_style/my_style-000010.safetensors`). Start with 3–4 spaced apart (e.g. epochs 10, 20, 30;
1, 3, 5 for a trial). The last epoch is saved without a number (`my_style.safetensors`): give it one when copying.

```sh
run=$(ls -d /path/to/docker-musubi/work/output/my_style-* | tail -1)
dst=/path/to/ComfyUI/models/loras/Krea2/my_style
mkdir -p "$dst"
cp "$run"/my_style-000001.safetensors "$run"/my_style-000003.safetensors "$dst"/
cp "$run"/my_style.safetensors "$dst"/my_style-000005.safetensors
```

ranbell's **📊 LoRA comparison sheet** draws them with one seed and one prompt, each LoRA across strengths.

- Three ways in:
  - "📊 Compare this bucket's LoRAs" on the bucket screen (the LoRA list filtered by the bucket name, and the bucket's trigger filled in as the trigger for rows you add)
  - select one picture in the gallery, then "📊 Compare LoRAs" in the tray (its prompt, seed and models carry over, and its aspect ratio — set the size in megapixels, 1 MP = 1024×1024)
  - open it with nothing selected and set it up from scratch
- The new-sheet form is kept as a draft and comes back when the screen is reopened; "Reset" starts from the defaults
- **Rows are LoRAs, columns are strengths** (0 / 0.25 / 0.5 / 0.75 / 1 / 1.25 by default; type any list, up to 10,
  from −2 to 3). **The 0 column has no LoRA**: it is the bare model, the baseline. Rows with the same trigger share one 0 picture
- Each row's trigger goes in front of the prompt (do not write it in the prompt box)
- "No-trigger column" adds strength 1 without the trigger, to spot an overbaked LoRA
- ranbell builds the graph from ComfyUI's core nodes (no saved workflow needed; the LoRA goes in through
  `LoraLoaderModelOnly`). Pick the DiT, text encoder and VAE from ComfyUI's folders; sampling defaults to Turbo (8 steps / cfg 1)
- Pictures are up to 4 MP (each side 256–4096 px), 1–100 steps and 160 pictures a sheet, so a sheet cannot take down the shared card
- Cells are drawn through the job scheduler and fill in as they finish. Stopping keeps what is drawn; "Draw the rest" finishes it
- "🎲 Duplicate with a new seed" makes the same sheet on another seed, so one lucky seed does not decide
- "⬇ Save PNG" gives one labelled picture (no metadata; fine to post)
- The list on the left can be searched and grouped by date, LoRA folder (epochs of one run together), LoRA or model.
  Filter by period (today / 7 days / 30 days / all), model, LoRA folder, bucket and state (drawing / with errors).
  The newest three groups start open and each shows 50 at a time ("Show more" for the rest). Filters and folding are remembered in the browser.
  Click a sheet's title to rename it
- **Side by side**: tick two or more sheets in the list and press "⇅ Compare". They stack on shared strength columns, and
  each sheet's heading shows **only what differs** (model, seed, prompt…) — official Turbo against a merge, or one seed against another.
  This view saves as a PNG too
- **Compare board**: pin up to four cells with 📌 (or `P` in the full-size view) and open the board. They sit large side by side,
  and zoom (wheel) and pan (drag) move all of them together, so hands or background details are compared in the same spot.
  **It opens from the gallery too**: select two to four pictures and press "⇔ Compare" in the selection tray. Pictures from
  outside the sheets (another model, another LoRA) compare the same way, and the PNG writes each one's LoRAs and strengths,
  model and settings, read from its own workflow
- **Save PNG**: under "Write", pick what goes on the picture one by one — Strength, LoRA, Model, Details (title, settings,
  prompt); the browser remembers the choice. For posting without the prompt, keep only Strength. When cells of the open
  sheet are pinned, only the pinned pictures are saved, side by side at full size (the button reads "Save 📌 n as PNG").
  The compare board saves the same way

Anyone's Krea2 LoRAs in the loras folder can sit on the same sheet.
Another sheet with a prompt unlike the training set (cars, food, streets) shows whether it generalizes.
Put **light and camera words in the test prompt** (`golden hour, dramatic shadow, dutch angle`) — they show
whether the LoRA took over things the prompt should decide.

| you see | then |
|---|---|
| weak early, right later on | good — pick the most natural epoch |
| already strong at an early epoch | pick an early one; next time train shorter |
| weak to the end | more pictures or more epochs, another run |
| works without the trigger; props or compositions of the training pictures show up | too strong — an earlier epoch or a lower strength |
| faces and clothes wash out as strength rises | the trigger learned brightness: light words were taken out of the captions. Keep them out of the targets and retrain |
| the prompt's light (`golden hour`, `dramatic shadow`) turns into flat daylight from about 0.5 | the same cause |
| the prompt's camera (`dutch angle`, from above) turns into an eye-level front view | the captions left the camera unsaid, or the set is mostly front views. Describe again (the camera is always written now), add pictures from other angles |
| hair or background drift to the training set's palette | a palette word in the targets at work — wanted for a palette style, otherwise drop it |

How it reacts can differ between base models (official Krea 2 Turbo vs. fine-tunes). For a strong LoRA, a
recommended strength below 1 (0.5–0.75) is normal.

---

## 7. Publish (optional)

```sh
docker compose exec musubi publish <folder> --epoch 20
```

Writes a copy without training times, file names and so on to `output/<run>/publish/` (weights unchanged).
`--epoch` with the last epoch finds the file saved without a number. The copy is for sharing; for your own
use the files already in ComfyUI are the same weights.

Distributing a Krea 2 LoRA follows section 3 of the [Krea 2 Community License](https://krea.ai/krea-2-licensing):

- start the model name with **"Krea 2"** (e.g. "Krea 2 Flat Style")
- say in the description that it was trained on (modified from) Krea 2
- keep the license notice (Civitai shows it when Krea 2 is chosen as the base model)
- do not suggest it is an official or endorsed Krea product

For users, add the trigger word, a recommended strength, and the base models you tried.

---

## When something is off

| symptom | fix |
|---|---|
| captions stay "to describe" | they pause while rendering. Check the Control Room: is the ALIGNMENT (evaluation) lane paused? Then press "Resume" |
| caption error "may not be able to read images" | pick an image-reading model in the 📦 caption model setting, then "Retry errors" |
| caption error "too long … may be looping" | the model repeated itself; "Describe again" on that row (or "Retry errors") |
| "Export folder missing" | check the backend mount (until the admin screen says "Writable") |
| the export went to the old folder name | rename the bucket and "Save and apply" before exporting; the screen shows the folder name |
| a word written back is still marked | the caption is saved when you click outside the box; a misspelled word does not count |
| `train` does not list the folder | export first; `LORA_DATASETS_DIR` must be the same host folder as `/mnt/lora_export` |
| `status` not found | rebuild the trainer image ([Updating](../../external/musubi/README.md#updating)) |
| training runs out of VRAM | it retries with more swapped blocks; if it still fails, `--preset 16gb-safe` |
| training is slow | revisit pictures × epochs; if an earlier epoch is good enough, Ctrl-C is fine |
| pictures wash out / the prompt's light or angle is ignored | see the last rows of the table in section 6 |

## Screenshots

To be added: `docs/screenshots/lora_01_bucket.png` (bucket screen), `lora_02_diagnosis.png` (pre-training check),
`lora_03_fulltext.png` (full text with marks), `lora_04_sheet.png` (a sheet), `lora_05_stack.png` (sheets side by side),
`lora_06_sheet_list.png` (the sheet list with filters).
