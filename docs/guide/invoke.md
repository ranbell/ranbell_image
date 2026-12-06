# Invoke — Creator's Guide

**Ranbell Image v0.6.0**

---

## What is Invoke?

For the moment when you cannot yet put into words what you want to make.

Invoke is a panel that **grows seeds from nothing**. All you give it is a mood, some colors and a rough impression. Six Spirits each read that through their own philosophy and grow up to six seeds in parallel. Adopt one, send it on to a full generation, or roll it again — the choice is yours.

```mermaid
graph LR
  IN["Your intent\n(emoji · sliders · colors)"]
  AX["Axis decomposition\n(10-dimension snapshot)"]
  M["映 Mirror"]
  R["逆 Counter"]
  S["漂 Wander"]
  L["奔 Surge"]
  O["瞰 Vantage"]
  P["愁 Poet"]
  OUT["Up to six seeds\n(prompt + image)"]

  IN --> AX
  AX --> M & R & S & L & O & P
  M & R & S & L & O & P --> OUT
```

---

## The Six Spirits

| Kanji | Name | Role | Gold / obsidian frame |
|:----:|------|------|----------------------------|
| **映** | Mirror — Faithful | Realizes the intent on its centerline, without drifting | Gold (alignment ≥ 85%) |
| **逆** | Counter — Rebel | Shows the shadow of the desire: inverts exactly one axis of the intent for contrast | Obsidian (alignment ≤ 15%) |
| **漂** | Wander — Stranger | Weaves in a semantically close but rare "guest" tag, as if it had always been there | Gold (alignment ≥ 85%) |
| **奔** | Surge — Lunatic | Accepts the impossible: commits to low-co-occurrence tags and counts even a failed picture as an answer | Obsidian (alignment ≤ 15%) |
| **瞰** | Vantage — Oracle | Complete creative freedom: reads your intent deeply and goes all in on a striking result | Gold (alignment ≥ 85%) |
| **愁** | Poet — Sorrow | All in on cinematic melancholy: however bright the input, it wraps it in film grain, muted colors and nostalgic light | Gold (alignment ≥ 85%) |

> **About the frame colors**  
> For 映, 漂, 瞰 and 愁, being close to the intent is a good result, so a high alignment earns a gold frame.  
> For 逆 and 奔, moving away from the intent is the point, so a low alignment earns an obsidian frame.

> **About 愁 (Poet)**  
> In the panel it starts switched on, with the other five. Turn it off under Spirit Selection when you do not want the melancholy tone. Its danbooru_tags always include `film_grain, depth_of_field, bokeh, muted_colors, analog_film, vintage_aesthetic`.

---

## Opening the Panel

![Panel overview](../screenshots/invoke_01_panel.png)

The panel has **two panes**.

| Pane | Contents |
|--------|------|
| **Left (input)** | Mode switch, all input fields and the Summon button. 340 px wide |
| **Right (output)** | Top: Today's Vision (Daily Oracle) / bottom: the session's Spirit cards |

Open it with the `召` icon at the right of the header, or from the navigation bar.

---

## Light Mode

The panel starts in Light mode. The controls run from top to bottom.

### Mood Emoji

![Emoji palette](../screenshots/invoke_03_emoji.png)

39 emoji in 7 categories. Pick as many as you like.

| Category | Examples |
|----------|----|
| Light & fire | ☀️ 🌙 🔥 ✨ |
| Weather & sky | ⛅ 🌧️ 🌈 ❄️ |
| Water & plants | 🌊 🍃 🌿 🌸 |
| Flowers & creatures | 🌺 🦋 🐈 🐦 |
| Terrain & places | 🏔️ 🌲 🏙️ 🏖️ |
| Mystic & tools | 🔮 📜 ⚙️ 🗝️ |
| Feelings & people | 💫 🎭 👁️ 💭 |

The emoji feed the mood and atmosphere axes. Pick none and it is "up to the Spirits".

---

### Image Text

A free-text box (up to 140 characters). A rough description or a list of words both work.

```
e.g. "dusk over ruins, silence, a little light"
e.g. "blue, melancholy, girl, rain"
```

You can **invoke with it empty**. Leaving everything to the emoji and sliders sometimes grows seeds you would not have expected.

---

### Person Spec

![Person spec](../screenshots/invoke_04_person.png)

For when a person must be in the picture.

- **Gender**: `girl` / `boy` (neither pressed = not specified)
- **Count**: `1` / `2` / `3+` (none pressed = not specified)

With nothing pressed it means "no instruction about people", not "no people". A Spirit adds a person when it decides one is needed.

---

### Color Palette

![Color palette](../screenshots/invoke_05_color.png)

Add up to **6 colors** with the color picker. They go into the prompt's palette axis.

---

### Mood Sliders

![Mood sliders](../screenshots/invoke_06_sliders.png)

Four axes, each from −2 to +2. The center (0) is neutral.

| Axis | Left (−2) | Right (+2) |
|----|----------|----------|
| Warm / Cool | cold, blue | warm, orange |
| Still / Moving | still, quiet, stagnant | dynamic, motion, energy |
| Dense / Sparse | crowded, complex, busy | open space, simple, minimal |
| Concrete / Abstract | concrete, photographic, real | abstract, conceptual, geometric |

### Camera Work

Fix the shot size and the angle in advance. A choice is injected into the composition axis as a **lock**, so every enabled Spirit keeps to it. Leave both unset for "AI decides".

**Shot size** (7 choices)

| Button | Tag | Description |
|--------|------|------|
| Wide | `wide_shot` | wide angle, lots of background |
| Full body | `full_body` | the whole character in frame |
| Cowboy | `cowboy_shot` | thighs up |
| Upper body | `upper_body` | waist up |
| Bust | `bust` | chest up |
| Close-up | `close_up` | the face, large |
| Extreme close-up | `extreme_close_up` | one part (eyes, mouth) filling the frame |

**Angle** (7 choices)

| Button | Tag | Description |
|--------|------|------|
| From above | `from_above` | looking down |
| From below | `from_below` | looking up |
| Side | `from_side` | straight from the side |
| Behind | `from_behind` | from the back |
| Dutch | `dutch_angle` | a tilted camera for tension |
| Aerial | `aerial_view` | straight down, as if from the air |
| Worm's eye | `worm_eye_view` | from the ground, looking steeply up |

The buttons toggle: press again to clear.

---

## Pro Mode

![Pro mode](../screenshots/invoke_07_pro.png)

Switch with the `Light / Pro` toggle at the top left. It bypasses the Light inputs and lets you control the prompt directly.

---

### Character Tags

Tags put at the front of every Spirit's prompt. Use them to hold a particular character or look.

```
e.g. 1girl, blue_eyes, long_hair, school_uniform
```

---

### Today's Topic → Tag Generation

Write a topic in free text and press **🔮 Generate Tags**: Ollama turns it into Danbooru tags and a natural-language description.

```
Topic:  "a girl reading in a ruined library"
   ↓ Generate Tags
Tags:   ruins, library, 1girl, reading, book, dust, soft_light
Text:   "A girl quietly reading in a ruined library, shafts of light through broken windows"
```

The result goes straight into the prompt boxes below, where you can edit it.

---

### Creative Hints (per category)

Optional boxes for 👤 character (hair, eyes, outfit), 🌄 background / scene, 🎒 props & accessories,
🏃 action / pose, 🌀 mood / atmosphere and 📷 camera / composition. Type tags or words; tags are suggested
as you type. They are hints the Spirits work in, not hard locks.

---

### Direct Prompt Editing

Type the positive and negative prompts yourself. They are the **shared base** for every enabled Spirit; each Spirit adds its own personality on top.

---

### Per-Spirit Seeds

Fix a seed per Spirit. Empty means random. Handy for "the same seed, a little different".

---

## Common Settings

Shown in both Light and Pro mode.

### Prompt Format

| Choice | What it writes |
|--------|------|
| **DB+NL** (default) | Danbooru tags and an English scene description |
| **NL only** | natural language only (suits FLUX and Anima-family models) |
| **DB only** | Danbooru tags only (suits SD 1.5 / SDXL / Pony) |

### Workflow

Pick a ComfyUI workflow (required). The Summon button stays disabled until you do.

### Spirit Selection

Switch each of the six Spirits on or off; at least one must be on. Narrow it down to compare particular Spirits. **愁 (Poet)** starts on as well — turn it off when you do not want the cinematic melancholy.

---

### Echoes of Resonance

Below Camera Work there is a **🌟 Echoes of Resonance** toggle.

Turned on, it takes the pictures you rated 4★ or more, computes the centroid of their embeddings, and injects the 20 Danbooru tags closest to your taste into the Spirits as "character_hints". The more you use the collection, the more quietly the seeds lean toward what you like.

| Shown | Meaning |
|---|---|
| 🌟 toggle (gray) | Resonance off |
| 🌟 toggle (purple) | Resonance on — the top 5 resonance tags are shown |
| "Rate 4★+ images to activate" | no picture rated 4★ or more yet (it falls back silently) |

> **How it works**: the embeddings of pictures with star_rating ≥ 4 are combined with weights 4★ × 1.0 and 5★ × 2.0 and L2-normalized, and the WD14 vocabulary is searched by meaning from that centroid. The more pictures you have rated 4★ or more, the sharper the centroid.

---

## Invoking

When everything is set, press **Summon**.

![Summoning](../screenshots/invoke_09_session.png)

### Status Flow

Each Spirit card moves through:

```
Waiting  →  Writing prompt...  →  Generating image...  →  Reading tags...  →  Done
```

The session is complete when every Spirit is "Done" or "Error".

### Spirit Monologue

![Monologue](../screenshots/invoke_10_monologue.png)

When its prompt is written, each Spirit's **inner monologue** appears on its card, in Japanese or English to match the UI language. Each Spirit types it out in its own way.

| Spirit | Animation |
|-----------|------|
| 映 Mirror | appears slowly, at a steady pace |
| 逆 Counter | an unsteady pace, with small jitters on letters |
| 漂 Wander | normal pace; now and then one letter glitches into another |
| 奔 Surge | chaotic pace; combining marks appear and then settle into the right letters |
| 瞰 Vantage | fades in over 700 ms |
| 愁 Poet | slow and steady, with an occasional long pause |

### Alignment Score

After the image is drawn, Ollama scores how well it matches your intent, 0–100%. The score is the badge at the top right of the card.

---

## Canceling

While it is running (**while the Summon button has turned into Cancel**), you can stop the session at any time.

Pressing **Cancel**:
- stops every running job
- marks Spirits not yet "Done" as errors
- keeps the results of Spirits that are already "Done"

---

## What to Do After

When a Spirit is "Done", three buttons appear at the bottom of its card.

![After completion](../screenshots/invoke_11_done.png)

### Respin

Generates **only that Spirit** again. The axes are not decomposed again; a new prompt is written from the same axis snapshot. The other Spirits' results are untouched.

### ⭐ Adopt

Brings the picture into your collection, with its genesis metadata: the Spirit, the session, the axis snapshot, the sibling Spirits' image hashes, the number of respins and so on.

### To Refine

Hands that Spirit's prompt (positive and negative) to the forging studio, for a full-parameter generation.

---

## Daily Oracle

![Today's Vision](../screenshots/invoke_12_oracle.png)

The top of the right pane shows **Today's Vision**: seeds from all six Spirits, grown by the **Daily Oracle**, which runs on its own every night.

- It is off by default; turn it on in the admin screen
- A date label and a thumbnail per Spirit (up to six)
- Click a picture to go from its detail view to the forging studio
- New seeds are waiting every morning, without invoking anything yourself

---

## Choosing the Right Spirit

| You want | Try |
|---|---|
| exactly the picture you have in mind | enable **映 Mirror** only |
| the opposite of the same intent, side by side | **映** and **逆** together |
| a surprising guest element | add **漂 Wander** |
| something completely off the rails | enable **奔 Surge** |
| to hand it all to the AI and be surprised | invoke with **瞰 Vantage** alone |
| a nostalgic, filmic look | enable **愁 Poet** only |
| seeds that lean toward your own taste | turn on **Echoes of Resonance** |
| every pattern, to compare | all Spirits on (how the panel starts) |

> 📖 How it works: [Technical Reference (Japanese)](../tech/invoke.ja.md)
