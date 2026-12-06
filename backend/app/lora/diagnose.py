"""Before training: what a dataset will teach besides what it means to.

A LoRA learns its trigger word from whatever the pictures share and the
captions leave unsaid. That is the whole point of stripping the targets out
of the captions — and the whole danger: a uniform in every picture that no
caption mentions is learned too, and comes back every time the trigger is
used. The trainer cannot see this, and the caption step cannot either,
because each caption is written alone.

The library already knows enough to say it before the card spends an hour
on it: every picture's WD14 tags, every picture's caption, the slots a tag
belongs to (`tags.conflict`). Four readings, no model calls:

- **burn-in**: tags most pictures have and most captions do not say
- **stripped**: what the strip step took out of the VLM's description — the
  words the trigger is told to stand for. WD14 hardly tags style or light,
  so burn-in cannot see "bright daylight" taken out of half the captions;
  this can (a style LoRA, 2026-11: the trigger learned "brighter", and
  faces washed out at strength 1)
- **skew**:    one camera distance, one angle, one room, one hour for nearly all
- **duplicates**: pictures that are the same picture (dHash), which weigh twice

All three are advice. Nothing here blocks an export — a tag the Showrunner
wants learned is marked ``absorb_ok`` and shown as intended instead.

`tags.junk.strip_junk` is deliberately not used: it is a prompt filter and
throws away ``watermark``, ``signature`` and ``white_background`` — the
classic burn-ins. Only tags that say nothing about how a picture looks
(rating, head count, gender, negations) are left out.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import re
from collections import Counter
from pathlib import Path
from typing import Any

from ..tags import conflict
from . import export

logger = logging.getLogger(__name__)

#: A WD14 tag below this confidence is not counted as present.
TAG_MIN_SCORE = 0.35
#: Share of pictures a tag has to be in before it can burn in.
BURN_PRESENT = 0.6
#: Share of those pictures whose caption does not say it.
BURN_UNCAPTIONED = 0.7
#: Below this many captioned, tagged pictures, burn-in is not read at all:
#: with three pictures every tag is "in most of them".
MIN_IMAGES = 4
#: One value taking this share of all pictures in a slot is a skew.
SKEW_SHARE = 0.7
#: dHash bits that may differ for two pictures to count as the same picture.
DUP_DISTANCE = 6
#: Example pictures returned per burn-in tag.
EXAMPLES = 3

#: The slots that say how a set was shot, not who is in it.
SKEW_SLOTS = (
    "camera_distance", "camera_pitch", "camera_side", "gaze_target",
    "posture", "room", "time_of_day",
)

_RATING = frozenset({
    "general", "sensitive", "questionable", "explicit",
    "rating_general", "rating_safe", "rating_sensitive",
    "rating_questionable", "rating_explicit",
})
# "2.5d" is one word (a style), not "2" and a stray "5d"; "girl's" is "girl",
# not "girl" and a stray "s" (the possessive is matched and dropped).
_WORD_RE = re.compile(r"[0-9]+\.[0-9]+[a-z]*|[a-z0-9]+")
_TOKEN_RE = re.compile(r"[0-9]+\.[0-9]+[a-z]*|[a-z0-9]+(?:['\u2019]s\b)?")


def norm_tag(tag: str) -> str:
    return str(tag or "").strip().lower().replace(" ", "_")


def clean_tags(values: list[str] | None) -> list[str]:
    """Normalised, de-duplicated, order kept — how ``absorb_ok`` is stored."""
    out: list[str] = []
    for v in values or []:
        t = norm_tag(v)
        if t and t not in out:
            out.append(t)
    return out


def ignored(tag: str) -> bool:
    """A tag that says nothing a LoRA could learn by accident."""
    name = norm_tag(tag)
    return (not name or name in _RATING or name.startswith("no_")
            or conflict.count_of(name) is not None or conflict.gender_of(name) is not None)


def image_tags(doc: dict, min_score: float = TAG_MIN_SCORE) -> list[str]:
    """A picture's WD14 tags, most confident first, uninformative ones left out.

    Without scores (an old payload) every stored tag counts."""
    tags = list(doc.get("wd14_tags") or [])
    scores = list(doc.get("wd14_tags_scores") or [])
    if len(scores) == len(tags):
        pairs = sorted(zip(tags, scores), key=lambda p: -float(p[1] or 0))
        tags = [t for t, s in pairs if float(s or 0) >= min_score]
    out: list[str] = []
    for t in tags:
        name = norm_tag(t)
        if not ignored(name) and name not in out:
            out.append(name)
    return out


# ── Does a caption say it? ────────────────────────────────────────────────────

def _tokens(text: str) -> list[tuple[str, int, int]]:
    """(word, start, end) in the text, lower-cased, possessives dropped."""
    out = []
    for m in _TOKEN_RE.finditer(str(text or "").lower()):
        w = m.group(0)
        if w.endswith(("'s", "\u2019s")):
            w = w[:-2]
        out.append((w, m.start(), m.end()))
    return out


def _words(text: str) -> list[str]:
    return [w for w, _, _ in _tokens(text)]


def _forms(word: str) -> frozenset[str]:
    """The word and its plural. Not a stemmer: "uniform" must not match
    "uniformly", which says nothing about clothes."""
    forms = {word, word + "s", word + "es"}
    if word.endswith("y") and len(word) > 2:
        forms.add(word[:-1] + "ies")
    return frozenset(forms)


def mentions(caption: str | list[str], tag: str) -> bool:
    """True when every word of the tag appears in the caption close together.

    ``school_uniform`` is said by "a navy school uniform" and by "her uniform
    for school"; ``black_hair`` is not said by "a black jacket ... her hair".
    Prose and tag-style captions both read this way. A tag with no letters or
    digits at all (``^_^``) counts as said — there is nothing to look for."""
    words = caption if isinstance(caption, list) else _words(caption)
    want = [_forms(w) for w in _words(norm_tag(tag).replace("_", " "))]
    if not want:
        return True
    window = len(want) + 3
    for start in range(len(words)):
        span = words[start:start + window]
        if all(any(w in forms for w in span) for forms in want):
            return True
    return False


# ── What kind of thing a tag is ───────────────────────────────────────────────
#
# Whether the trigger should absorb a tag depends on what it is: a style LoRA
# wants the medium and nothing else; an expression or a pose learned by the
# trigger comes back every time (wta_style, 2026-12: closed_mouth in 62% of
# the pictures and unsaid in 72% of those — a VLM does not mention a mouth
# that is doing nothing). The kind is advice for the Showrunner, never a
# decision: the buttons stay "learn it" and "write it".

#: Tags that name the medium or the drawing, beyond the words in _MEDIUM.
_MEDIUM_TAGS = frozenset({
    "traditional_media", "sketch", "lineart", "no_lineart", "flat_color", "monochrome",
    "greyscale", "grayscale", "partially_colored", "limited_palette", "spot_color",
    "realistic", "painting_(medium)", "marker_(medium)", "colored_pencil_(medium)",
    "ink_(medium)", "graphite_(medium)", "official_art", "chibi", "oekaki",
})
#: Background and marks on the picture, not in it.
_BACKGROUND_TAGS = frozenset({
    "signature", "watermark", "artist_name", "text", "english_text", "border",
    "letterboxed", "dated", "web_address", "copyright", "logo", "frame",
})
#: Faces: what a face is doing. Eye *colour* is appearance, not expression.
_FACE_HEADS = frozenset({
    "smile", "grin", "blush", "mouth", "lips", "teeth", "tongue", "fang", "fangs",
    "eyes", "expressionless", "frown", "pout", "tears", "crying", "sweatdrop", "smirk",
})
_FACE_TAGS = frozenset({":d", ":o", ":3", ";d", ":p", "^_^", "o_o", "expressionless"})
#: How the picture was shot and where: camera, pose, gaze, place, time.
_POSE_SLOTS = frozenset({
    "posture", "arms", "camera_pitch", "camera_side", "camera_distance",
    "gaze_pitch", "gaze_target", "room", "time_of_day",
})
_POSE_TAGS = frozenset({
    "indoors", "outdoors", "solo_focus", "from_side", "from_behind", "from_above",
    "from_below", "dutch_angle", "profile", "looking_back", "looking_down",
    "looking_up", "head_tilt", "leaning_forward", "contrapposto", "dynamic_pose",
    "sky", "cloud", "day", "night", "scenery",
})
#: Where it is: a ``blue_sky`` is a place before it is a blue thing.
_PLACE_HEADS = frozenset({
    "sky", "cloud", "clouds", "tree", "trees", "grass", "water", "sea", "ocean",
    "window", "building", "buildings", "city", "street", "road", "field", "forest",
    "room", "floor", "wall", "beach", "snow", "rain", "cityscape", "scenery",
})
#: Appearance without a colour or length on it.
_APPEARANCE_HEADS = frozenset({
    "hair", "bangs", "sidelocks", "ponytail", "twintails", "braid", "ahoge", "bob",
    "eyes", "skin", "ears", "tail", "horns", "wings", "breasts", "dress", "skirt",
    "shirt", "blouse", "jacket", "coat", "sweater", "hoodie", "cardigan", "uniform",
    "hat", "cap", "hood", "ribbon", "bow", "bowtie", "hairband", "hairclip",
    "gloves", "boots", "shoes", "socks", "thighhighs", "pantyhose", "kneehighs",
    "earrings", "necklace", "choker", "jewelry", "glasses", "bag", "scarf",
    "collar", "sleeves", "apron", "kimono", "swimsuit", "bikini", "flower",
})

#: The kinds, in the order the screen explains them.
KINDS = ("medium", "face", "pose", "light", "appearance", "background", "other")


def advise(tag: str) -> str:
    """Which kind of thing a WD14 tag names — one of KINDS.

    ``closed_mouth`` → face, ``sketch`` → medium, ``long_hair`` → appearance,
    ``white_background`` → background. Order matters: ``blue_eyes`` is an eye
    colour (appearance) before it is an eye (face), and ``pastel_colors`` is
    light and colour before its "pastel" makes it look like a coloured thing."""
    from ..tags.conflict import _COLOURS, _LENGTHS, _PATTERNS, _parts, slot_of

    name = norm_tag(tag)
    if not name:
        return "other"
    words = _words(name.replace("_", " "))
    head, mods = _parts(name)
    if name in _BACKGROUND_TAGS or name.endswith("_background"):
        return "background"
    if name in _MEDIUM_TAGS or name.endswith("_(medium)") or any(w in _MEDIUM for w in words):
        return "medium"
    if head in ("eyes", "eye") and mods & _COLOURS:
        return "appearance"
    if (slot_of(name) in ("mouth", "eyes") or name in _FACE_TAGS
            or head in _FACE_HEADS):
        return "face"
    if slot_of(name) in _POSE_SLOTS or name in _POSE_TAGS or head in _PLACE_HEADS:
        return "pose"
    if head in _LIGHT or name in _LIGHT:
        return "light"
    if mods & (_COLOURS | _LENGTHS | _PATTERNS) or head in _APPEARANCE_HEADS:
        return "appearance"
    return "other"


# ── The three readings ────────────────────────────────────────────────────────

def burn_in(rows: list[tuple[str, list[str], str]], absorb_ok: list[str] | None = None) -> list[dict]:
    """Tags the trigger is likely to absorb.

    ``rows`` is (sha, tags, caption) for each picture that has both. A tag is
    a candidate when it is in at least BURN_PRESENT of the pictures and the
    caption leaves it out in at least BURN_UNCAPTIONED of those. Candidates
    in ``absorb_ok`` are "intended", the rest "risk"; risks come first, the
    surest first."""
    n = len(rows)
    if n < MIN_IMAGES:
        return []
    ok = set(clean_tags(absorb_ok))
    present: dict[str, list[str]] = {}
    unsaid: dict[str, list[str]] = {}
    for sha, tags, caption in rows:
        words = _words(caption)
        for tag in tags:
            present.setdefault(tag, []).append(sha)
            if not mentions(words, tag):
                unsaid.setdefault(tag, []).append(sha)
    out: list[dict] = []
    for tag, shas in present.items():
        share = len(shas) / n
        missed = unsaid.get(tag, [])
        missed_share = len(missed) / len(shas)
        if share < BURN_PRESENT or missed_share < BURN_UNCAPTIONED:
            continue
        out.append({
            "tag": tag,
            "count": len(shas),
            "present": round(share, 3),
            "uncaptioned": round(missed_share, 3),
            "status": "intended" if tag in ok else "risk",
            "kind": advise(tag),
            "examples": missed[:EXAMPLES],
            # Every picture whose caption leaves it out — the list to work
            # through, not three to look at.
            "shas": missed,
        })
    out.sort(key=lambda r: (r["status"] != "risk", -r["present"] * r["uncaptioned"], r["tag"]))
    return out


# ── What the strip step took out ──────────────────────────────────────────────

#: Words that carry nothing on their own once taken out of a sentence.
_STOP = frozenset("""
a an the of and or with in on at to for from by as into onto over under near
is are was were be been being has have had it its this that these those their
her his him she he they them there here while which who whose where when
very slightly some each one two three four five both all also than then
featuring features feature using uses use shot captured rendered drawn depicted
style styled look looks looking appearance overall entire whole scene image
picture composition perspective amidst against throughout across through
""".split())

#: Words about light and colour, and about the medium. Taken out, they are
#: learned by the trigger as how the picture is lit or what it is drawn as —
#: which comes back as a washed-out or recoloured picture at high strength.
_LIGHT = frozenset("""
bright brightly brightness light lighting lit lights sunlit sunlight sunny daylight
soft diffused diffuse glow glowing glowy luminous radiant airy shadow shadows shading
shaded highlight highlights contrast exposure overexposed backlit backlighting
pastel pastels colour colours color colors colored coloured colorful colourful vivid
vibrant saturated desaturated muted pale warm cool tone tones toned hue hues palette
gradient gradients gradation monochrome golden volumetric cinematic haze hazy
illuminate illuminates illuminated illuminating illumination sidelighting rim
rays sunbeams glows dim dark darker high key lowkey
""".split())
_MEDIUM = frozenset("""
anime illustration illustrated manga cartoon cel vector flat painting painted
watercolor watercolour sketch drawing digital render rendered photograph photo
photorealistic realistic lineart lines linework art artwork aesthetic
2d 2.5d 3d chibi
""".split())

#: Who a picture is about. The strip prompt replaces a removed subject with a
#: neutral word ("a woman", "the character"), so one of these swapped for
#: another is a rewording, not something taken out.
_SUBJECTS = frozenset("""
girl girls boy boys woman women man men lady person people character characters
figure figures subject subjects child children kid kids female male outfit
""".split())

#: Rows returned, most frequent first.
STRIP_TOP = 40
#: Longer than this (either side) is not compared. SequenceMatcher slows to
#: seconds on long repetitive text — a VLM caught in a loop — and the bucket
#: view compares every caption on every poll. A caption is ~100–300 words.
DIFF_MAX_TOKENS = 1500
#: A picture that lost this many words no other caption lost is listed: one
#: picture's lighting sentence taken apart ("harsh", "dramatic", "sharp") is
#: hidden among dozens of one-off words, and it is fixed in that one caption.
OWN_WORDS_MIN = 2


def _stem(word: str) -> str:
    """Enough to see "sitting" and "sits" as one word, not a real stemmer.
    Used only to tell a removal from a rewording."""
    for suffix in ("ing", "ies", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if len(word) > 3 and word[-1] == word[-2]:
        word = word[:-1]  # "sitt" → "sit"
    return word


def without_trigger(caption: str, trigger: str) -> str:
    text, trigger = (caption or "").strip(), (trigger or "").strip()
    if trigger and text.lower().startswith(trigger.lower()):
        text = text[len(trigger):].lstrip(" ,.:;")
    return text


def removed_words(full: str, caption: str) -> list[list[str]]:
    """The runs of words the caption dropped from the full description.

    A word the caption says again in other form ("sitting" → "sits") is a
    rewording, not a removal, and is left out; so are stop words. Each run is
    what was taken out at one place, e.g. ["anime", "illustration"]."""
    return [[w for w, _, _ in run] for run in _removed_tokens(full, caption)]


def removed_spans(full: str, caption: str) -> list[list[int]]:
    """Where in the full description the caption's removed words are, as
    [start, end) pairs — for marking what to write back by hand."""
    return [[a, b] for run in _removed_tokens(full, caption) for _, a, b in run]


def too_long(full: str, caption: str) -> bool:
    return len(_tokens(full)) > DIFF_MAX_TOKENS or len(_tokens(caption)) > DIFF_MAX_TOKENS


@functools.lru_cache(maxsize=4096)
def _removed_tokens(full: str, caption: str) -> tuple[tuple[tuple[str, int, int], ...], ...]:
    """Cached: the bucket view asks for the same pairs on every poll, and the
    answer depends on the two strings only. Tuples, so no caller can change it."""
    from difflib import SequenceMatcher

    src_t = _tokens(full)
    src, dst = [w for w, _, _ in src_t], _words(caption)
    if len(src) > DIFF_MAX_TOKENS or len(dst) > DIFF_MAX_TOKENS:
        return ()
    runs: list[list[tuple[str, int, int]]] = []
    for op, a0, a1, b0, b1 in SequenceMatcher(None, src, dst, autojunk=False).get_opcodes():
        if op not in ("delete", "replace"):
            continue
        kept = {_stem(w) for w in dst[b0:b1]}
        reworded_subject = any(w in _SUBJECTS for w in dst[b0:b1])
        run = [t for t in src_t[a0:a1] if (w := t[0]) not in _STOP and _stem(w) not in kept
               and not w.isdigit() and len(w) > 1
               and not (reworded_subject and w in _SUBJECTS)]
        if run:
            runs.append(run)
    # A word written back anywhere in the caption is no longer missing — a
    # hand fix often appends ("..., harsh, dramatic") instead of putting it
    # back in place. Counted per word: "soft" twice in the description and
    # once in the caption is still one "soft" missing.
    missing = Counter(_stem(w) for w in src)
    missing.subtract(Counter(_stem(w) for w in dst))
    out: list[tuple[tuple[str, int, int], ...]] = []
    for run in runs:
        left = []
        for t in run:
            stem = _stem(t[0])
            if missing[stem] > 0:
                missing[stem] -= 1
                left.append(t)
        if left:
            out.append(tuple(left))
    return tuple(out)


def _kind(word: str) -> str:
    return "light" if word in _LIGHT else "medium" if word in _MEDIUM else "other"


def stripped(rows: list[tuple[str, str, str]], trigger: str, targets: list[str]) -> dict[str, Any]:
    """What the trigger is told to stand for, read from the captions.

    ``rows`` is (sha, full description, caption) for each captioned picture.
    ``pictures``: pictures that lost OWN_WORDS_MIN or more words no other
    caption lost, with those words — the strip over-reaching in one caption.
    ``words``: each word taken out, the number of captions it was taken out
    of, and the phrases it was in (most common first). ``targets``: for each
    learning target, how many full descriptions say it word for word and how
    many captions still do — a target no description says is a typo or a word
    the VLM never uses (the strip still reads meaning, so it may yet have
    removed its paraphrases)."""
    n = len(rows)
    word_count: Counter[str] = Counter()
    phrases: dict[str, Counter[str]] = {}
    examples: dict[str, list[str]] = {}
    per_picture: dict[str, set[str]] = {}
    long_ones = 0
    for sha, full, caption in rows:
        if too_long(full, without_trigger(caption, trigger)):
            long_ones += 1
        seen: set[str] = per_picture.setdefault(sha, set())
        for run in removed_words(full, without_trigger(caption, trigger)):
            for k, w in enumerate(run):
                # The word with a little of its run around it, not the run:
                # a dropped sentence would make an unreadable "phrase".
                phrase = " ".join(run[max(0, k - 2):k + 3])
                phrases.setdefault(w, Counter())[phrase] += 1
                if w not in seen:
                    seen.add(w)
                    word_count[w] += 1
                    ex = examples.setdefault(w, [])
                    if len(ex) < EXAMPLES:
                        ex.append(sha)
    words = [{
        "word": w,
        "count": c,
        "share": round(c / n, 3) if n else 0.0,
        "kind": _kind(w),
        "phrases": [p for p, _ in phrases[w].most_common(3)],
        "examples": examples[w],
    } for w, c in word_count.most_common(STRIP_TOP)]

    # Words only this picture lost: not learned by the trigger (one picture
    # is no common ground), but that caption no longer says what it shows.
    pictures = []
    for sha, lost in per_picture.items():
        own = sorted((w for w in lost if word_count[w] == 1),
                     key=lambda w: (_kind(w) != "light", w))
        if len(own) >= OWN_WORDS_MIN:
            pictures.append({"sha256": sha, "words": own})
    pictures.sort(key=lambda r: (-len(r["words"]), r["sha256"]))

    per_target = []
    for target in targets or []:
        said = sum(1 for _, full, _ in rows if mentions(full, target))
        left = sum(1 for _, _, cap in rows if mentions(without_trigger(cap, trigger), target))
        per_target.append({"target": target, "in_full": said, "in_caption": left,
                           # Said in a few descriptions only: the strip has
                           # little to take out, so it teaches the trigger little.
                           "rare": 0 < said < n * TARGET_RARE_SHARE})
    return {"total": n, "words": words, "targets": per_target, "pictures": pictures,
            "too_long": long_ones, "suggest": suggest_targets(rows, targets)}


#: A medium word in this share of the descriptions, and not a target, is
#: offered as a target to consider.
SUGGEST_SHARE = 0.5
#: A target said in fewer than this share of the descriptions is "rare".
TARGET_RARE_SHARE = 0.2


def suggest_targets(rows: list[tuple[str, str, str]], targets: list[str] | None) -> list[dict]:
    """Style words most descriptions use that are not learning targets.

    Left in the captions they stay words — the LoRA will not draw that way
    unless the prompt says so. Medium words only: light and colour words were
    tried and were noise ("dark" of dark hair, "light" of light brown, "high"
    of a high angle — wta_style, 2026-12), and a trigger that learns light
    brightens every picture anyway. Read from the full descriptions, as the
    VLM wrote them, so a word already stripped still counts."""
    n = len(rows)
    if n < MIN_IMAGES:
        return []
    taken = {_stem(w) for t in targets or [] for w in _words(t)}
    seen: Counter[str] = Counter()
    for _, full, _ in rows:
        seen.update({w for w in _words(full) if w in _MEDIUM})
    out = [{"word": w, "count": c, "share": round(c / n, 3), "kind": _kind(w)}
           for w, c in seen.items() if c >= n * SUGGEST_SHARE and _stem(w) not in taken]
    out.sort(key=lambda r: (-r["count"], r["word"]))
    return out


def _slot_value(slot: str, tag: str) -> str:
    """Synonyms of one camera angle count as one value."""
    if slot == "camera_pitch":
        family = conflict.pitch_family(tag)
        if family:
            return min(family)
    return tag


def skew(tag_lists: list[list[str]]) -> list[dict]:
    """For each shooting slot, how the pictures spread over its values.

    Each picture gives a slot at most one value: its most confident tag in
    that slot (``tag_lists`` come most confident first). A picture with no
    tag in the slot is "unknown" and counts against the share, so a slot
    WD14 rarely reads is not called skewed on three pictures."""
    n = len(tag_lists)
    out: list[dict] = []
    for slot in SKEW_SLOTS:
        counts: Counter[str] = Counter()
        for tags in tag_lists:
            value = next((_slot_value(slot, t) for t in tags if conflict.slot_of(t) == slot), None)
            if value is not None:
                counts[value] += 1
        if not counts:
            continue
        top = counts.most_common(1)[0][1]
        share = top / n
        out.append({
            "slot": slot,
            "total": n,
            "unknown": n - sum(counts.values()),
            "values": [{"tag": t, "count": c} for t, c in counts.most_common()],
            "top_share": round(share, 3),
            "skewed": n >= MIN_IMAGES and share >= SKEW_SHARE,
        })
    out.sort(key=lambda r: (not r["skewed"], -r["top_share"], r["slot"]))
    return out


def dhash(path: Path) -> int:
    """64-bit difference hash: each bit says whether a pixel is brighter than
    the one to its right, on a 9×8 grey thumbnail. A resized or recompressed
    copy keeps nearly every bit."""
    from PIL import Image

    with export._open(path) as im:
        im.draft("L", (64, 64))  # JPEG: decode small, the hash needs 9×8
        small = im.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        px = small.tobytes()  # mode "L": one byte per pixel, row by row
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def near_duplicates(hashes: dict[str, int], max_distance: int = DUP_DISTANCE) -> list[dict]:
    """Pairs of pictures whose hashes differ in at most ``max_distance`` bits."""
    items = list(hashes.items())
    pairs: list[dict] = []
    for i, (a, ha) in enumerate(items):
        for b, hb in items[i + 1:]:
            d = (ha ^ hb).bit_count()
            if d <= max_distance:
                pairs.append({"a": a, "b": b, "distance": d})
    pairs.sort(key=lambda p: (p["distance"], p["a"], p["b"]))
    return pairs


# ── Reading a bucket ──────────────────────────────────────────────────────────

#: sha256 → dHash. A sha names the file's bytes, so an entry never goes stale.
_hash_cache: dict[str, int] = {}
_HASH_CACHE_MAX = 50_000


def _hash_docs(docs: dict[str, dict]) -> tuple[dict[str, int], int]:
    """Hashes for every picture that can be read; the count that could not."""
    out: dict[str, int] = {}
    unreadable = 0
    for sha, doc in docs.items():
        h = _hash_cache.get(sha)
        if h is None:
            src = export._source_path(doc)
            if src is None:
                unreadable += 1
                continue
            try:
                h = dhash(src)
            except Exception as exc:
                logger.debug("dhash failed for %s: %s", sha[:12], exc)
                unreadable += 1
                continue
            if len(_hash_cache) >= _HASH_CACHE_MAX:
                _hash_cache.clear()
            _hash_cache[sha] = h
        out[sha] = h
    return out, unreadable


async def diagnose(db, bucket: dict) -> dict[str, Any]:
    """All four readings for one bucket. Computed on request, never stored:
    captions and tags change under it and a stale diagnosis would mislead."""
    items = bucket.get("items") or []
    shas = [it["sha256"] for it in items]
    docs = {d["sha256"]: d for d in await db.get_by_sha256s(shas)} if shas else {}

    tag_lists: list[list[str]] = []
    rows: list[tuple[str, list[str], str]] = []
    untagged = uncaptioned = 0
    for it in items:
        doc = docs.get(it["sha256"])
        tags = image_tags(doc) if doc else []
        if not tags:
            untagged += 1
            continue
        tag_lists.append(tags)
        caption = (it.get("caption") or "").strip()
        if not caption:
            uncaptioned += 1
            continue
        rows.append((it["sha256"], tags, caption))

    # Read from the bucket alone: a picture without WD14 tags still has a
    # description and a caption.
    strip_rows = [(it["sha256"], it.get("full_caption") or "", it.get("caption") or "")
                  for it in items if (it.get("full_caption") or "").strip()
                  and (it.get("caption") or "").strip()]

    hashes, unreadable = await asyncio.to_thread(_hash_docs, docs)
    # Off the event loop: it compares every caption (~120 ms for 44).
    strip_reading = await asyncio.to_thread(
        stripped, strip_rows, bucket.get("trigger") or "", bucket.get("targets") or [])
    return {
        "images": len(items),
        "coverage": {
            "tagged": len(tag_lists),
            "untagged": untagged,
            "uncaptioned": uncaptioned,
            "unreadable": unreadable + (len(shas) - len(docs)),
        },
        "too_few": len(rows) < MIN_IMAGES,
        "burn_in": burn_in(rows, bucket.get("absorb_ok")),
        # Hand captions the last target change did not reach: the reading is
        # of the captions as they are, so these still show the old strip.
        "stripped": strip_reading | {"stale": sum(1 for it in items if it.get("stale"))},
        "skew": skew(tag_lists),
        "duplicates": near_duplicates(hashes),
        "thresholds": {
            "burn_present": BURN_PRESENT, "burn_uncaptioned": BURN_UNCAPTIONED,
            "skew_share": SKEW_SHARE, "min_images": MIN_IMAGES,
        },
    }
