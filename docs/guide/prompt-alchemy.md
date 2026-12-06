# Prompt Alchemy — Creator's Guide

**Ranbell Image v0.6.0**

"I want to make a picture like this one." The forging studio (Prompt Refine Studio) reads your reference
pictures and writes the prompt for you — as tags, as prose, as a Krea 2 visual script or as a MOSS-Image
prompt — and can send it straight to ComfyUI. 日本語: [prompt-alchemy.ja.md](prompt-alchemy.ja.md) ·
How it works: [technical reference](../tech/prompt-alchemy.md)

```mermaid
graph LR
  R["Reference pictures<br/>(1–6, with weights)"]
  I["Your instruction<br/>(optional)"]
  S{"Output style"}
  P["Prompt"]
  G["ComfyUI"]
  C["Read back<br/>(sheet styles)"]
  R --> S
  I --> S
  S --> P --> G --> C
  C -.->|"boxes that did not reach the picture"| P
```

---

## Opening the studio

Select pictures in the gallery (up to six) and press **✨ Refine** in the tray, or **Refine from this image** in a
picture's detail panel. Invoke's **To Refine** and Inspire's **✨ Refine with this** land here too.

![Reference slots with weight sliders](../screenshots/prompt-alchemy-01.png)

---

## Reference pictures, weights and roles

- **Weights** — drag each picture's slider; together they make 100%. A picture set to 0 is skipped.
- **Roles** — click to cycle a picture's role: **Both** → **Style** (its look only) → **Content** (its subject only).
- In the Krea 2 / MOSS styles the heaviest picture is the **LEAD**: the person on the sheet — face, hair,
  build — comes from it, and the others add to the scene in proportion to their weights.

How the weights work depends on the style:

| Style | What a weight does |
|---|---|
| natural, danbooru, MOSS tags | sets each picture's share of WD14 tags; a contradiction (`blonde_hair` vs `black_hair`) is settled for the heavier picture |
| detailed (Krea 2), MOSS caption / layout | each picture is read into its own scene sheet; the lead gives the person, and the weighted WD14 features of the others are mixed in by their share |

---

## Choosing an output style

![Output style](../screenshots/prompt-alchemy-03.png)

| Style | For | What it writes |
|---|---|---|
| **Natural Language** | models that read tags and prose (Anima and similar) | a tag line, then a *Visual Script*: prose with inline tags and labelled sections. 3–7 paragraphs (**Prose length**) |
| **Danbooru Tags** | SD 1.5 / SDXL anime models | a flat comma-separated tag list |
| **Detailed** | **Krea 2** | a visual script written from a *scene sheet* — one faithful paragraph per subject group, no tags |
| **MOSS-Image** | MOSS-Image | a **Caption** (long prose), a **Layout** (a JSON box for each person, prop and text) or **Tags** (in MOSS-Image's order) |

Options shared by the styles:

- **Negative Prompt** — also write a negative (MOSS-Image adds its recommended one)
- **Temperature** — creativity. On an external server, "server default" sends none
- **Divergence (Transmute)** — move style and scene away from the references while keeping the subject: 0% distils, 100% transmutes
- **Emotion shift** — rewrite mood, light and atmosphere toward an emotion, keeping the subject
- **Prose variations** (Natural Language) — run the prose 1–3 times at rising temperatures and pick the reading you like

---

## Krea 2 and MOSS-Image: the scene sheet

The **Detailed** style (and MOSS-Image's Caption and Layout) does not write straight from the picture. It
first reads each reference into a **scene sheet** — medium, rendering, setting, fore/mid/background,
objects, light, camera, and for every person who they are, where, what they are doing, hands, face, hair
and clothes — and then writes the prompt from the sheet. The sheet is shown under the result.

Settings, top to bottom:

| Setting | Choices |
|---|---|
| **Medium** | From reference / Anime / Photo — Krea 2 drifts to a photograph unless the medium is stated |
| **People across references** | **Merge** (fuse each picture's character into one) / **Coexist** (keep everyone, side by side) |
| **World** | **Blend** (restate the references) / **Fuse** (mix the worlds with WD14 tags as ingredients; Divergence is the chaos) |
| **Hand WD14's top tags to the reader** | the tagger's most confident tags are suggested to the reader, so trims, patterns and colours are not lost. Below **Minimum confidence** they are dropped first |
| **How much it moves** | **As read** / **Move** (the reference's action, caught mid-movement with a reason) / **Restage** (same people, clothes and place, a different, larger action) |
| **Objects** | **As read** / **Simplify** (only the few the scene needs, at most 3) / **Elaborate** (fit each to the place and moment, add a few the place would have) |

After the read, the studio keeps a **ledger** of what each step changed and why, and takes **one last look**
at the reference with the ledger to rebuild the sheet into one consistent picture — one story, one count,
one body each, one place, the reference's own pose.

### Fixing the sheet and writing again

Under the result, the sheet has three tabs:

- **✏️ Edit by hand** — fix a misread count, what someone holds, open or closed eyes; then **Write the prompt again from this sheet**
- **💬 Say it** — one line ("make it night", "give the girl on the right an umbrella"): only the boxes it names change, and the prompt is written again
- **🎬 Directions** — the AI proposes one bold direction per kind (**Light & colour**, **Camera & framing**, **The moment**, **Another world**); pick one and write with it, or ask **Again**

🔒 Lock a box or a whole person to keep it out of "Say it" and fusion (editing by hand still works).
Writing again does not read the pictures again — it is quick.

### The picture is read back

When a sheet-style prompt is rendered, the finished picture is **read back** and compared with the sheet,
box by box. The result is in the picture's detail panel ("✓ all 12 boxes reached the picture", or "3 boxes
never reached the picture"); **Write it again, emphasising these** rewrites the script from the same sheet
with the missing boxes called out, without reading the references again. The check runs on the ALIGNMENT
lane, so it waits for the card, and it is skipped while that lane is paused.

---

## Instructions

![The studio](../screenshots/prompt-alchemy-02.png)

Write extra instructions in any language (the models read Japanese directly). **Instruction mode**:

| Mode | What happens |
|---|---|
| **None** | the instruction goes to the model as it is |
| **Basic** (default) | text to draw in the picture is taken out first and added at the end of the prompt, bypassing the model; the rest goes to the model |
| **Enhanced** | the model also sorts the instruction before writing (same text extraction as Basic) |

**Suppress Conflict Tags** (Natural Language / Danbooru) removes WD14 tags that contradict your instruction
(say "short hair" when the reference has long hair).

### Text in the picture

Write the text in quotes — `add text "Hello"`, `「Good!」と書いた看板` — and it is added to the end of the
prompt as `text "Hello"`, the form Anima-family models draw literally. In the sheet styles the text goes
into the sheet's text box and is woven in as a quoted sentence.

---

## Direct prompt — skip the model

Opened with a prompt already in hand (from Invoke, Inversion or a picture's detail panel), the studio goes
into **Direct Bypass**: no model is called, and the prompt is sent to ComfyUI as it is. Clear it to return
to reading the references.

---

## Sending to ComfyUI

- Pick a **Workflow** (the API-format files in `/comfy/workflows/`); **Specify node IDs directly (advanced)** if the workflow needs them
- **Batch size** overrides the workflow's batch
- **Use source image seed** applies the first reference's seed
- **Auto-submit to ComfyUI after refine** queues the render the moment the prompt is ready

A forging run and the render it queues are **one work package** in the Control Room: a browser reload
rejoins it, Cancel stops both, and the progress diagram shows which phase is running (reading the scene,
mixing, staging, writing…).

---

## Models

- The studio runs on Ollama by default, on **Prompt forging studio LLM** in **Admin → Settings** (empty uses
  the VLM model). Some steps read pictures, so pick a model that can.
- It can run on an **external OpenAI-compatible server** instead (Admin → Settings → External LLM server);
  then the server's model list and its own defaults apply.

---

## Quick reference

| You want | Do |
|---|---|
| a Krea 2 prompt | Style **Detailed**; set **Medium** if the reference is ambiguous |
| a prompt for Anima-family models | Style **Natural Language** |
| SD 1.5 / SDXL tags | Style **Danbooru Tags** |
| one picture's person, another's world | make the person's picture the heaviest (LEAD); Krea 2: **Merge**, **World: Fuse** |
| more life than the reference | **How much it moves: Move** or **Restage** |
| a cleaner frame | **Objects: Simplify** |
| a different light or camera | **🎬 Directions** |
| a quick change ("make it night") | **💬 Say it** |
| something the render dropped | **Write it again, emphasising these** after the read back |
| text in the picture | write it in quotes in the instruction |
| to skip the model | open with a prompt (Direct Bypass) |
