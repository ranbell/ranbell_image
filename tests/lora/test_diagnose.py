"""Pre-training diagnosis: a wrong answer here is silent — it either cries
wolf over every bucket or waves a real burn-in through to an hour of training.
"""
from __future__ import annotations

import pytest
from app.lora import bucket as bk
from app.lora import diagnose as dg
from PIL import Image, ImageDraw


def _doc(sha, tags, scores=None):
    return {"sha256": sha, "wd14_tags": tags,
            "wd14_tags_scores": scores if scores is not None else [0.9] * len(tags)}


# ── does a caption say it ─────────────────────────────────────────────────────

def test_mentions_reads_tag_words_in_prose():
    assert dg.mentions("a woman in a navy school uniform", "school_uniform")
    assert dg.mentions("two school uniforms hang on the door", "school_uniform")
    assert dg.mentions("her uniform for school", "school_uniform")


def test_mentions_is_not_a_stemmer_and_not_a_bag_of_words():
    assert not dg.mentions("the light falls uniformly", "uniform")
    # Both words are there, but far apart and about different things.
    assert not dg.mentions("a black jacket over a white shirt, sitting by the window, her hair", "black_hair")


def test_a_tag_without_words_counts_as_said():
    assert dg.mentions("anything", "^_^")


# ── which tags count ──────────────────────────────────────────────────────────

def test_image_tags_drop_low_confidence_and_uninformative_tags():
    doc = _doc("a", ["1girl", "solo", "general", "no_humans", "watermark", "hat", "faint"],
               [0.99, 0.98, 0.9, 0.9, 0.8, 0.7, 0.2])
    # Burn-in classics survive; rating, head count and negations do not.
    assert dg.image_tags(doc) == ["watermark", "hat"]


def test_image_tags_without_scores_keep_every_tag():
    assert dg.image_tags({"wd14_tags": ["hat", "scarf"]}) == ["hat", "scarf"]


# ── burn-in ───────────────────────────────────────────────────────────────────

def _rows(caption="a woman stands in a field", n=5, tags=("serafuku", "hat")):
    return [(f"s{i}", list(tags), caption) for i in range(n)]


def test_a_tag_in_every_picture_and_no_caption_is_a_risk():
    out = dg.burn_in(_rows())
    assert {r["tag"]: r["status"] for r in out} == {"serafuku": "risk", "hat": "risk"}
    assert out[0]["present"] == 1.0 and out[0]["uncaptioned"] == 1.0
    assert len(out[0]["examples"]) == dg.EXAMPLES


def test_every_picture_that_leaves_it_out_is_listed_not_only_the_examples():
    rows = _rows(n=10) + [("said", ["serafuku", "hat"], "a woman in a serafuku and a hat")]
    out = {r["tag"]: r for r in dg.burn_in(rows)}
    assert out["hat"]["shas"] == [f"s{i}" for i in range(10)]
    assert len(out["hat"]["examples"]) == dg.EXAMPLES


def test_a_candidate_says_what_kind_of_thing_it_is():
    rows = [(f"s{i}", ["closed_mouth", "sketch"], "a woman stands") for i in range(5)]
    assert {r["tag"]: r["kind"] for r in dg.burn_in(rows)} == {"closed_mouth": "face", "sketch": "medium"}


@pytest.mark.parametrize("tag,kind", [
    ("closed_mouth", "face"), ("smile", "face"), ("closed_eyes", "face"),
    ("blue_eyes", "appearance"), ("long_hair", "appearance"), ("black_dress", "appearance"),
    ("sketch", "medium"), ("traditional_media", "medium"), ("watercolor_(medium)", "medium"),
    ("white_background", "background"), ("signature", "background"),
    ("standing", "pose"), ("upper_body", "pose"), ("indoors", "pose"), ("blue_sky", "pose"),
    ("backlighting", "light"), ("pastel_colors", "light"),
    ("holding", "other"),
])
def test_advise_sorts_tags_by_what_they_name(tag, kind):
    assert dg.advise(tag) == kind


def test_a_tag_the_captions_say_is_not_a_risk():
    out = dg.burn_in(_rows(caption="a woman in a serafuku stands in a field"))
    assert [r["tag"] for r in out] == ["hat"]


def test_absorb_ok_turns_a_risk_into_intended_and_sorts_it_last():
    out = dg.burn_in(_rows(), absorb_ok=["Serafuku"])
    assert [(r["tag"], r["status"]) for r in out] == [("hat", "risk"), ("serafuku", "intended")]


def test_a_tag_in_few_pictures_is_not_a_candidate():
    rows = _rows(n=3) + [(f"t{i}", ["scarf"], "a woman") for i in range(3)]
    # serafuku/hat are in 3 of 6 (50%) — below BURN_PRESENT.
    assert {r["tag"] for r in dg.burn_in(rows)} == set()


def test_too_few_pictures_reads_nothing():
    assert dg.burn_in(_rows(n=dg.MIN_IMAGES - 1)) == []


# ── skew ──────────────────────────────────────────────────────────────────────

def test_skew_flags_one_distance_for_nearly_every_picture():
    lists = [["close-up", "hat"]] * 7 + [["full_body"]] * 3
    row = next(r for r in dg.skew(lists) if r["slot"] == "camera_distance")
    assert row["top_share"] == 0.7 and row["skewed"]  # exactly the threshold
    assert row["values"][0] == {"tag": "close-up", "count": 7}


def test_unknown_pictures_count_against_the_share():
    lists = [["close-up"]] * 3 + [["hat"]] * 7  # WD14 read a distance on 3 of 10
    row = next(r for r in dg.skew(lists) if r["slot"] == "camera_distance")
    assert row["unknown"] == 7 and not row["skewed"]


def test_synonymous_angles_are_one_value():
    lists = [["from_above"]] * 3 + [["high_angle"]] * 2
    row = next(r for r in dg.skew(lists) if r["slot"] == "camera_pitch")
    assert len(row["values"]) == 1 and row["values"][0]["count"] == 5


# ── near-duplicates ───────────────────────────────────────────────────────────

def _picture(path, seed, size=(256, 256)):
    im = Image.new("RGB", size, (20 * seed % 255, 90, 160))
    d = ImageDraw.Draw(im)
    for i in range(6):
        x = (seed * 37 + i * 41) % size[0]
        d.ellipse([x, i * 40, x + 60, i * 40 + 50], fill=(255, (seed * 70 + i * 30) % 255, 0))
    im.save(path)
    return path


def test_a_resized_copy_is_a_duplicate_and_another_picture_is_not(tmp_path):
    a = _picture(tmp_path / "a.png", 1)
    Image.open(a).resize((128, 128)).save(tmp_path / "a_small.jpg", quality=80)
    _picture(tmp_path / "b.png", 5)
    hashes = {k: dg.dhash(tmp_path / f) for k, f in
              (("a", "a.png"), ("a2", "a_small.jpg"), ("b", "b.png"))}
    pairs = dg.near_duplicates(hashes)
    assert [(p["a"], p["b"]) for p in pairs] == [("a", "a2")]


# ── the bucket ────────────────────────────────────────────────────────────────

def test_absorb_ok_is_stored_clean_and_never_recaptions():
    b = bk.new_bucket("x", slug="x")
    assert b["absorb_ok"] == []
    bk.add_items(b, ["a"])
    bk.set_caption(b, "a", "hand written")
    assert bk.update_settings(b, absorb_ok=["School Uniform", "school_uniform", " hat "]) is False
    assert b["absorb_ok"] == ["school_uniform", "hat"]
    assert b["items"][0]["caption"] == "hand written"


class FakeDb:
    def __init__(self, docs):
        self.docs = docs

    async def get_by_sha256s(self, shas):
        return [self.docs[s] for s in shas if s in self.docs]


@pytest.mark.asyncio
async def test_diagnose_counts_what_it_could_not_read(tmp_path):
    b = bk.new_bucket("x", slug="x")
    shas = [f"{i:064x}" for i in range(7)]
    bk.add_items(b, shas)
    docs = {}
    for i, sha in enumerate(shas[:5]):
        bk.set_caption(b, sha, "a woman in a field")
        docs[sha] = _doc(sha, ["serafuku"]) | {"path": str(_picture(tmp_path / f"{i}.png", i + 1))}
    docs[shas[5]] = _doc(shas[5], [])            # not tagged yet, and its file is gone
    # shas[6] has no row in the library at all

    out = await dg.diagnose(FakeDb(docs), b)
    assert out["images"] == 7
    assert out["coverage"] == {"tagged": 5, "untagged": 2, "uncaptioned": 0, "unreadable": 2}
    assert not out["too_few"]
    assert [r["tag"] for r in out["burn_in"]] == ["serafuku"]


@pytest.mark.asyncio
async def test_diagnose_an_empty_bucket():
    out = await dg.diagnose(FakeDb({}), bk.new_bucket("x", slug="x"))
    assert out["images"] == 0 and out["too_few"] and out["burn_in"] == [] and out["duplicates"] == []


# ── what the strip step took out ──────────────────────────────────────────────

def test_removed_words_are_the_dropped_runs_not_the_rewordings():
    full = "Anime illustration of a girl sitting by a bright window, with flat colors and soft lighting."
    cap = "A girl sits by a window."
    runs = dg.removed_words(full, cap)
    words = [w for run in runs for w in run]
    assert ["anime", "illustration"] in runs
    assert {"bright", "flat", "colors", "soft", "lighting"} <= set(words)
    # "sitting" → "sits" is grammar the strip tidied, not something taken out.
    assert "sitting" not in words and "girl" not in words


def test_stripped_counts_captions_and_marks_light_and_medium():
    rows = [
        (f"s{i}", "Anime illustration of a woman in bright daylight.", "zqx, A woman in daylight.")
        for i in range(4)
    ] + [("s4", "Anime illustration of a cat on a sofa.", "zqx, A cat on a sofa.")]
    r = dg.stripped(rows, "zqx", ["anime illustration", "bright", "brigth"])
    words = {w["word"]: w for w in r["words"]}
    assert r["total"] == 5
    assert words["anime"]["count"] == 5 and words["anime"]["kind"] == "medium"
    assert words["bright"]["count"] == 4 and words["bright"]["kind"] == "light"
    assert words["bright"]["phrases"] == ["bright"]
    assert "zqx" not in words  # the trigger is put in front, not taken out
    targets = {t["target"]: t for t in r["targets"]}
    assert targets["bright"] == {"target": "bright", "in_full": 4, "in_caption": 0, "rare": False}
    # A target no description says word for word: a typo, most likely.
    assert targets["brigth"]["in_full"] == 0


def test_stripped_on_nothing():
    assert dg.stripped([], "zqx", ["x"]) == {
        "total": 0, "words": [], "targets": [{"target": "x", "in_full": 0, "in_caption": 0, "rare": False}],
        "pictures": [], "too_long": 0, "suggest": []}


@pytest.mark.asyncio
async def test_diagnose_says_how_many_hand_captions_still_read_the_old_targets():
    b = bk.new_bucket("x", slug="x", trigger="zqx", targets=["bright"])
    bk.add_items(b, ["a", "b"])
    for sha in ("a", "b"):
        bk.apply_described(b, sha, "A woman in bright daylight.")
        bk.apply_stripped(b, sha, "zqx, A woman in daylight.", expected_full="A woman in bright daylight.")
    bk.set_caption(b, "a", "zqx, A woman in daylight, eye level.")
    bk.update_settings(b, targets=["flat colors"])  # the hand caption is not redone
    out = await dg.diagnose(FakeDb({}), b)
    assert out["stripped"]["stale"] == 1


def test_possessives_and_swapped_subjects_are_not_taken_out():
    full = "Anime illustration of a girl. The anime girl's clothing has cel shading."
    cap = "A girl. The character's clothing has nothing special."
    words = [w for run in dg.removed_words(full, cap) for w in run]
    assert "s" not in words and "girl" not in words
    assert "anime" in words and "cel" in words


def test_a_dimension_word_stays_one_word_and_is_a_medium():
    full = "Anime illustration with a 2.5D aesthetic of a young woman."
    cap = "A young woman."
    r = dg.stripped([("a", full, "zqx, " + cap)], "zqx", [])
    words = {w["word"]: w["kind"] for w in r["words"]}
    assert words.get("2.5d") == "medium" and "5d" not in words


def test_a_picture_that_lost_its_own_words_is_listed():
    rows = [(f"s{i}", "Anime art of a cat on a sofa.", "zqx, A cat on a sofa.") for i in range(3)]
    rows.append(("odd", "Anime art of a cat under harsh light with dramatic shadows.",
                 "zqx, A cat under light with shadows."))
    r = dg.stripped(rows, "zqx", [])
    # "anime" and "art" were lost everywhere: common ground, not this picture's.
    assert r["pictures"] == [{"sha256": "odd", "words": ["dramatic", "harsh"]}]


def test_removed_spans_point_at_the_words_to_write_back():
    full = "Sunlight creates harsh rim lighting and the girl's dramatic shadows."
    cap = "Sunlight creates rim lighting and the girl's shadows."
    spans = dg.removed_spans(full, cap)
    assert [full[a:b] for a, b in spans] == ["harsh", "dramatic"]
    # Written back, nothing is marked any more.
    assert dg.removed_spans(full, full) == []


def test_a_word_written_back_anywhere_is_no_longer_missing():
    full = "Sunlight creates harsh rim lighting and dramatic shadows."
    cap = "Sunlight creates rim lighting and shadows. harsh, dramatic"
    assert dg.removed_spans(full, cap) == []
    # Twice in the description, once in the caption: one is still missing.
    full = "Soft light, soft shadows."
    cap = "Light, soft shadows."
    assert [full[a:b] for a, b in dg.removed_spans(full, cap)] == ["Soft"]


def test_a_looping_caption_is_not_compared_and_the_same_pair_is_cached():
    import time

    loop = "the cat sat on the mat " * 1500  # 9000 words, a VLM caught in a loop
    t = time.perf_counter()
    assert dg.removed_spans(loop, "the dog " + loop[200:]) == []
    assert time.perf_counter() - t < 0.5
    r = dg.stripped([("a", loop, "zqx, " + loop[:100])], "zqx", [])
    assert r["too_long"] == 1 and r["words"] == []

    full, cap = "Anime art of a cat on a sofa.", "A cat on a sofa."
    dg._removed_tokens.cache_clear()
    dg.removed_spans(full, cap)
    dg.removed_words(full, cap)
    assert dg._removed_tokens.cache_info().hits == 1


# ── learning targets: too few, too rare ───────────────────────────────────────

def _strip_rows(fulls):
    return [(f"s{i}", full, "t, a woman") for i, full in enumerate(fulls)]


def test_a_style_word_most_descriptions_use_is_suggested_as_a_target():
    rows = _strip_rows(["a sketch with loose lines, soft light"] * 4 + ["a woman"])
    got = {r["word"]: r["kind"] for r in dg.suggest_targets(rows, ["sketch"])}
    # "sketch" is a target already; "lines" is a medium word to consider.
    # Light words are not offered: "dark" of dark hair is noise.
    assert got == {"lines": "medium"}


def test_a_word_in_few_descriptions_is_not_suggested():
    rows = _strip_rows(["a sketch"] * 2 + ["a woman"] * 3)
    assert dg.suggest_targets(rows, []) == []


def test_a_target_few_descriptions_say_is_rare():
    rows = _strip_rows(["a watercolor of a woman"] + ["a woman"] * 9)
    out = {t["target"]: t for t in dg.stripped(rows, "t", ["watercolor", "ink"])["targets"]}
    assert out["watercolor"]["rare"] is True
    assert out["ink"]["rare"] is False  # never said: shown as "never said", not "rare"
