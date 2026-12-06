# Prompt Alchemy — Technical Reference

**Ranbell Image v0.6.0**

How the forging studio (Prompt Refine Studio) turns reference pictures into a prompt: the job and its stream,
the two paths (tags from a mood board, or a scene sheet read picture by picture), the mix by weights, the
shaping, the last look, the script, and the read-back after the render. How to use it:
[Creator's Guide](../guide/prompt-alchemy.md). 日本語: [prompt-alchemy.ja.md](prompt-alchemy.ja.md)

Functions are named rather than located: the code moves, the names hold.

---

## Files

| File | Role |
|---|---|
| `backend/app/api/ai.py` | routes `/api/ai/refine`, `/refine/directions`, `/refine/{job_id}/stream`; `RefineRequest`; the tag-style instructions (`_STYLE_INSTRUCTIONS`, `_build_vlm_prompt`) |
| `backend/app/jobs/runners.py` | `run_refine_prompt` (the whole run), `run_refine_directions`, `run_sheet_check` |
| `backend/app/prompt/tag_merge.py` | WD14 tags of several pictures → one weighted context (`_build_weighted_wd14_context`), removal tags |
| `backend/app/prompt/visual_spec.py` | the Natural Language style's Visual Script: length, labelled sections, parsing |
| `backend/app/prompt/scene_sheet.py` | the scene sheet: reading, normalizing, merging, patches and locks, fusion, staging, the ledger, the last look, the script, the comparison |
| `backend/app/prompt/mix.py` | several references mixed by their weighted WD14 features |
| `backend/app/prompt/shaping.py` | mix, tag placing, staging and objects asked in one call, each applied through its own door |
| `backend/app/prompt/props.py` | the objects: keep, simplify, elaborate |
| `backend/app/prompt/moss.py` | MOSS-Image: caption, layout (JSON boxes), tags in its order |
| `backend/app/ai/tile_image.py` | the mood board for the tag styles (`create_tile_image`, 1008 px) |
| `frontend/src/components/refine/` | `SceneSheetEditor.vue` (the sheet, its tabs and locks), `RefineSteps.vue` (the phase diagram) |

---

## The job and its stream

```mermaid
sequenceDiagram
  participant UI as Studio
  participant API as /api/ai/refine
  participant SP as Spooler (PROMPT lane)
  participant RUN as run_refine_prompt
  UI->>API: POST RefineRequest
  API->>SP: submit(PROMPT, run_refine_prompt, group_id)
  API-->>UI: job_id, group_id
  UI->>API: GET /refine/{job_id}/stream (SSE)
  RUN-->>UI: phase · think · token · result events
  RUN->>SP: submit(GENERATION, render, same group_id)  [auto-submit]
```

- `POST /api/ai/refine` puts `run_refine_prompt` on the **PROMPT** lane with a `group_id`
  (`refine:xxxxxxxx`). The render it queues later carries the same label: one forging run is **one work
  package** in the Control Room, and Cancel stops the group. The label is metadata only — no job waits on
  another, because a parent blocking on a child would hold its lane for the whole render.
- Tokens go into a per-job `asyncio.Queue` read by `GET /refine/{job_id}/stream`. A dropped socket does not
  cancel the job and keeps the queue (`keep_queue_on_disconnect`), so a browser reload rejoins the run.
  Queues of finished jobs are reaped after a while (`_reap_refine_queues`).
- Event kinds: `phase` (the step names in `refine.phase.*`: `readingScene`, `mergingSheets`, `shapingScene`,
  `reconstructingScene`, `writingDescription`…), `think` (intermediate model output, shown in the thinking
  pane), `token` (the prompt as it is written), and the result with the prompt, the negative, the sheet and
  its ledger. Each model call is timed; the run logs the total and each step's share.
- The model client is `ollama.for_feature("refine")`: Ollama with `refine_model` (empty → `vlm_model`), or the
  external OpenAI-compatible server when Refine is pointed at it.

---

## Two paths

| | Tag path | Sheet path |
|---|---|---|
| Styles | `natural`, `danbooru`, MOSS `tags` | `detailed` (Krea 2), MOSS `caption` / `layout` |
| What the model sees | one mood board of all references (`create_tile_image`) | each reference with weight > 0, **one at a time**, at full resolution |
| Weights act through | WD14 tag budget and conflict resolution | the mix plan and the weighted WD14 recipe |
| Output | tags; tags + Visual Script | a script written from the scene sheet; a MOSS caption or layout |

Before either path:

- **Direct bypass** — with `direct_prompt` the model is not called; the prompt goes to post-processing and,
  with auto-submit, straight to ComfyUI.
- **Instruction** — `instruction_mode`: `none` passes it as it is; `basic` takes out the text to draw
  (`text "X"` literals) with a regex; `enhanced` also has the model sort the instruction. There is no
  translation step: the models read Japanese.
- **Reference seed** — with `use_ref_seed` and auto-submit, the first reference's seed is used.

---

## The tag path

1. **WD14 context** — `_build_weighted_wd14_context` splits the references' WD14 tags into what they share
   (ranked by mean confidence, kept to `wd14_common_ratio`) and what is each one's own (a budget per picture
   in proportion to its weight, `wd14_unique_count`). A token-overlap pass drops the lighter side of a
   contradiction (`blonde_hair` against `black_hair`). Roles (`both` / `style` / `content`) decide which of a
   picture's tags count.
2. **Conflict suppression** (`suppress_conflict_tags`) — WD14 tags that contradict the instruction are found
   by a model call (`_find_conflict_tags`) and removed.
3. **Transmute** (`divergence`, 0–1) — loosens the shared-tag lock (`common_ratio × (1 − 0.7·divergence)`)
   and samples mutation tags (`_sample_mutation_tags`); above 0.5 the reference tags are not re-anchored.
4. **Emotion shift** — the references' dominant emotion and the target are stated; mood, light, colour and
   atmosphere are rewritten toward it.
5. **Writing**
   - `danbooru`: one VLM call with `_STYLE_INSTRUCTIONS["danbooru"]` (subject count first, one unified
     scene, no collage tags, 80–120 tags by category).
   - `natural`: two passes. Pass 1 writes tags only; the subject anchor and the WD14 must-have tags are put
     back in code (`_ensure_subject_anchor`, `_inject_wd14_must_tags`). Pass 2 writes the **Visual Script**
     (`visual_spec.py`): prose with inline tags and labelled category sections, `prose_paragraphs` 3–7 long.
     `variation_count` 2–3 runs pass 2 again on a temperature ladder (0.5 / 0.8 / 1.1).
   - MOSS `tags`: the danbooru tags put into MOSS-Image's order and spelling (`moss.compile_tags`).
6. **Negative** — with `negative_prompt`, a labelled POSITIVE / NEGATIVE answer is parsed.

---

## The sheet path

```mermaid
graph TD
  R["Each reference<br/>(weight > 0)"] -->|"sheet_prompt · VLM"| S1["Sheets"]
  S1 -->|"normalize_sheet<br/>build_mix_plan · merge_sheets"| S2["One sheet"]
  S2 -->|"fusion (world = fuse)"| S3
  S2 --> S3["Sheet"]
  S3 -->|"shaping.shape_prompt<br/>mix · place · stage · props"| S4["Shaped sheet"]
  S4 -->|"patch_prompt (Say it)"| S5
  S4 --> S5["Sheet"]
  S5 -->|"reconstruct_prompt · VLM<br/>references + ledger"| S6["Rebuilt sheet"]
  S6 -->|"script_prompt · finish_script"| P["Script / MOSS caption · layout"]
```

### The scene sheet

A JSON of named **boxes**: medium, rendering, setting, fore/mid/background (`layers`), props, light, camera,
visible text, `unclassified` (WD14 tags no box took), and one entry per person (who, position, `signature` —
what makes the pose its own, the action now, hands, face, hair, clothes…). `normalize_sheet` keeps the
known boxes as plain strings and makes the count agree with the people.

### Reading

`sheet_prompt` asks the VLM to fill the boxes for **one** picture, with the instruction, the text literals,
the medium (`visual_medium`: from the reference, anime or photo — Krea 2 drifts to a photograph when the
medium is not stated), and optional **WD14 hints** (`wd14_hints`): the picture's most confident tags, offered
as a recommendation the reader may overrule — tags under `wd14_hint_min_score` are removed in code first.
For a restage the reader also names the **stock poses** it would fall into, so the staging can avoid them.
A sheet edited on screen (`sheet` in the request) is not read again.

### Several references

- `build_mix_plan` turns the weights into each picture's share, band and box ownership; the heaviest is the
  **lead** and gives the person. `merge_sheets` builds one sheet and records where each box came from.
  `combine_mode`: `merge` fuses the people into one cast, `coexist` keeps everyone.
- **The mix by features** (`mix.py`): the weighted WD14 analysis of the tag path is the recipe —
  `build_recipe` picks the features the weights put into the picture, the shaping call is asked to place
  them (`mix_rules`), and `force_in` puts any still missing into `unclassified`. Sentences cannot be forced
  in by proportion; features can.
- **Fusion** (`world_mode = fuse`): `pick_ingredients` draws WD14 tags from each source (foreign vocabulary
  for a single one) and `fuse_prompt` / `apply_fusion` work them into the scene; `divergence` is the chaos.
  People's identities are held.

### Shaping, in one call

`shaping.shape_prompt` asks for up to four parts at once — the **mix**, **placing** leftover tags into boxes
(`place_rules`), **staging** (`staging`: `read` / `move` / `restage`, `stage_rules`) and the **objects**
(`props_mode`: `keep` / `simplify` / `elaborate`, `props.props_task`). Measured on the dev box, seven separate
calls spent almost half their tokens thinking afresh about the same sheet; one call shares that reading.
`apply_shape` applies each part through **its own door**, in order (`apply_mix`, `apply_placement`,
`apply_staging`, `apply_props`).

### Doors and locks

The model proposes, code decides. Every change is a patch through `apply_patch` or a scoped variant:

- locked boxes and people (`locked`, 🔒 on screen) are refused;
- a door may only touch its scope (`scope_locks`, `direction_locks`): staging changes how people move, not
  who they are; a direction changes one lens; fusion and directions add or remove no one;
- unwritten items keep their value; one object is named once; a rewrite must stay the same object; simplify
  only takes away;
- every refusal and drop is reported in the thinking pane.

### The ledger and the last look

Each step after the reading adds a line to the **ledger** (`ledger_step`: which step, what for, what it
changed). When any step changed the sheet, `reconstruct_prompt` shows the VLM **the references and the
ledger** and asks for one coherent picture (`rebuild_rules`: one story, one count, one body each, footing,
one place, the reference's own pose). `apply_reconstruction` applies the answer; boxes that hedge
("a pier or a dock", `hedged_boxes`) are opened to it. This exists because each step only ever changed its
own boxes, and nothing looked at the whole sheet against the picture.

### Retakes and directions

- **Say it** (`sheet_instruction`): `patch_prompt` turns one line into a patch on the sheet; only the boxes
  it names change.
- **Directions** (`POST /refine/directions`, `run_refine_directions`, PROMPT lane): one call per lens —
  `light`, `camera`, `moment`, `world` — with `direction_prompt`; `avoid` holds the titles already proposed,
  for "again". The chosen one is applied with `apply_direction`.
- Both write the script again without reading the references.

### The script

- Krea 2: `script_prompt` asks for one faithful paragraph per subject group, attributes with their owner, no
  tags, lists or markdown (Krea's own expansion guidance), `prose_paragraphs` long. `finish_script` removes
  tag syntax the writer let through (`clean_script`) and puts back what it dropped; `uncovered` lists sheet
  boxes the script does not cover. `emphasise` names boxes to call out (from the read-back).
- MOSS-Image: `caption` uses the same writer with the MOSS rules; `layout` lists the boxes in code
  (`layout_items`), asks the writer where each goes (`layout_prompt`) and compiles MOSS-Image's JSON
  (`compile_layout`, centre-origin pixels). Kana in visible text gets a note (`kana_note`).
- Visible text is woven in as a quoted sentence.

---

## After the prompt

- **Post-processing** (tag styles): the admin `prompt_removal_tags` are removed, and `text "X"` literals are
  appended at the end. Sentence outputs are not cut by comma.
- **Auto-submit**: one render per variant on the GENERATION lane, with the same `group_id`, the workflow,
  node IDs (`positive_node_id` / `negative_node_id`), `batch_count` and the seed. A run that produced an
  empty prompt is refused rather than sent.

### The read-back

When a render whose creation record carries a scene sheet is saved, `run_sheet_check` is queued on the
**EVALUATION** lane (ALIGNMENT in the Control Room). That lane is auto-paused while GENERATION, PROMPT or
EMBEDDING are active, so the read waits for the card by itself. The VLM reads the finished picture against
the sheet and `compare_sheets` returns the boxes that did not reach it; the detail panel shows the result,
and **Write it again, emphasising these** sends the same sheet back with `emphasise` set (no new read). It is
skipped while the lane is paused or when the runtime setting `auto_sheet_check` is off.

---

## Models and settings

| Setting | Where | Effect |
|---|---|---|
| `refine_model` | Admin → Settings | Ollama model for forging, directions and the read-back; empty → `vlm_model`. Some steps read pictures |
| External LLM server | Admin → Settings | Refine (and Inspire) on an OpenAI-compatible server; its model list and default temperature apply (`temperature: null` sends none) |
| `num_ctx` | request | context window on Ollama; unused on an external server |
| `prompt_removal_tags` | Admin | tags never written into a prompt |
| `auto_sheet_check` | runtime config | read finished sheet-style pictures back (default on) |

## Notes

- How WD14 is used differs by step. In the tag path its tags are the context the prompt is built from.
  In the sheet path the **hints** are a recommendation the reader may overrule (filtered by
  `wd14_hint_min_score`), while the **mix recipe** is binding: a weighted feature the sheet lacks is put into
  `unclassified` (`mix.force_in`), because with sentences alone the lighter references never reached the picture.
- `tag_merge.py` belongs to Inspire/Refine; Muse does not use it.
