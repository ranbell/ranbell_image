"""LoRA comparison sheet: the graph ranbell builds, the cells, the job, the picture."""
from __future__ import annotations

import copy
import io
import sys
import types

import pytest

for _name in ("sklearn", "sklearn.cluster"):  # render → scanner → colour extractor
    sys.modules.setdefault(_name, types.ModuleType(_name))
sys.modules["sklearn.cluster"].KMeans = object

from app.lora import sheet as sh  # noqa: E402
from app.lora import sheet_graph as sg  # noqa: E402
from app.lora import sheet_grid  # noqa: E402
from app.lora.sheet_api import prefill_from_doc  # noqa: E402
from app.spooler.models import CancelToken, ProgressReporter  # noqa: E402

MODELS = {"unet": "krea2_turbo.safetensors", "clip": "qwen3vl_4b.safetensors",
          "vae": "qwen_image_vae.safetensors"}


def _body(**kw):
    body = {"models": dict(MODELS), "prompt": "a girl reading in a cafe", "seed": 42,
            "rows": [{"lora": "my_style/my_style-000010.safetensors", "trigger": "zqx_style"},
                     {"lora": "my_style/my_style.safetensors", "trigger": "zqx_style"}],
            "strengths": [0, 0.5, 1.0]}
    body.update(kw)
    return body


# ── Graph ─────────────────────────────────────────────────────────────────────

def _graph(lora=None, strength=0.0, **sampling):
    s = {"seed": 7, "width": 1024, "height": 1536, "steps": 8, "cfg": 1.0,
         "sampler": "euler", "scheduler": "simple"} | sampling
    return sg.build_krea2(models=sg.Models(**MODELS), sampling=sg.Sampling(**s),
                          prompt="zqx_style, a girl", lora=lora, strength=strength)


def _sampler(g):
    return next(n for n in g.values() if n["class_type"] == "KSampler")


def test_graph_is_core_nodes_only_with_every_wire_landing():
    for g in (_graph(), _graph("a.safetensors", 0.75)):
        assert {n["class_type"] for n in g.values()} <= sg.CORE_NODES
        for node in g.values():
            for v in node["inputs"].values():
                if isinstance(v, list):
                    assert str(v[0]) in g
        assert [n["class_type"] for n in g.values()].count("SaveImage") == 1
        assert not any(n["class_type"] == "PreviewImage" for n in g.values())
        assert set(g) == {k for k in g if k.isdigit()}  # API format, no stray keys


def test_strength_zero_has_no_lora_node():
    g = _graph("a.safetensors", 0.0)
    assert not any(n["class_type"] == "LoraLoaderModelOnly" for n in g.values())
    assert g[_sampler(g)["inputs"]["model"][0]]["class_type"] == "UNETLoader"


def test_lora_sits_between_the_model_and_the_sampler():
    g = _graph("my_style/a.safetensors", 0.75)
    lora = g[_sampler(g)["inputs"]["model"][0]]
    assert lora["class_type"] == "LoraLoaderModelOnly"
    assert lora["inputs"]["lora_name"] == "my_style/a.safetensors"
    assert lora["inputs"]["strength_model"] == 0.75
    assert g[lora["inputs"]["model"][0]]["class_type"] == "UNETLoader"


def test_krea2_negative_is_the_positive_zeroed_and_values_are_set():
    g = _graph(seed=123, steps=6, cfg=1.5, sampler="er_sde")
    ks = _sampler(g)["inputs"]
    neg = g[ks["negative"][0]]
    assert neg["class_type"] == "ConditioningZeroOut"
    assert neg["inputs"]["conditioning"] == ks["positive"]
    assert (ks["seed"], ks["steps"], ks["cfg"], ks["sampler_name"]) == (123, 6, 1.5, "er_sde")
    clip = next(n for n in g.values() if n["class_type"] == "CLIPLoader")
    assert clip["inputs"]["type"] == "krea2"
    lat = g[ks["latent_image"][0]]["inputs"]
    assert (lat["width"], lat["height"], lat["batch_size"]) == (1024, 1536, 1)


@pytest.mark.parametrize("bad", [{"width": 1000}, {"height": 32}, {"steps": 0}])
def test_bad_sampling_is_refused(bad):
    with pytest.raises(sg.SheetGraphError):
        _graph(**bad)


def test_missing_model_file_is_refused():
    with pytest.raises(sg.SheetGraphError, match="vae"):
        sg.build_krea2(models=sg.Models(unet="u", clip="c", vae=""),
                       sampling=sg.Sampling(1, 1024, 1024, 8, 1.0, "euler", "simple"), prompt="x")


# ── Sheet ─────────────────────────────────────────────────────────────────────

def test_rows_sharing_a_trigger_share_the_baseline():
    s = sh.new_sheet(_body())
    g = sh.grid(s)
    assert len(g) == 2 and len(g[0]) == 3
    assert g[0][0] == g[1][0]  # strength 0, same prompt → one picture
    assert len(s["renders"]) == 1 + 2 * 2
    first = next(iter(s["renders"].values()))
    assert first["strength"] == 0 and first["lora"] == ""  # the baseline is drawn first


def test_different_triggers_get_their_own_baseline_and_trigger_goes_in_front():
    s = sh.new_sheet(_body(rows=[{"lora": "a.safetensors", "trigger": "aaa"},
                                 {"lora": "b.safetensors", "trigger": ""}]))
    g = sh.grid(s)
    assert g[0][0] != g[1][0]
    assert s["renders"][g[0][2]]["prompt"] == "aaa, a girl reading in a cafe"
    assert s["renders"][g[1][2]]["prompt"] == "a girl reading in a cafe"


def test_no_trigger_column_is_full_strength_without_the_trigger():
    s = sh.new_sheet(_body(no_trigger_column=True))
    col = sh.columns(s)[-1]
    assert col == {"strength": 1.0, "trigger_on": False}
    r = s["renders"][sh.grid(s)[0][-1]]
    assert r["prompt"] == "a girl reading in a cafe" and r["strength"] == 1.0 and r["lora"]


@pytest.mark.parametrize("bad, msg", [
    ({"rows": []}, "at least one"),
    ({"prompt": " "}, "prompt"),
    ({"strengths": [5]}, "out of range"),
    ({"models": {"unet": "u", "clip": "c"}}, "vae"),
])
def test_unusable_settings_are_refused(bad, msg):
    with pytest.raises(sh.SheetError, match=msg):
        sh.new_sheet(_body(**bad))


def test_defaults_come_from_the_target():
    s = sh.new_sheet(_body(seed=None))
    assert (s["steps"], s["cfg"], s["sampler"], s["scheduler"]) == (8, 1.0, "euler", "simple")
    assert isinstance(s["seed"], int)


def test_duplicate_keeps_settings_and_starts_empty():
    s = sh.new_sheet(_body())
    s["renders"][next(iter(s["renders"]))].update(status=sh.DONE, sha256="x")
    d = sh.duplicate(s, seed=99)
    assert d["id"] != s["id"] and d["seed"] == 99 and d["rows"] == s["rows"]
    assert all(r["status"] == sh.PENDING for r in d["renders"].values())


def test_draw_the_rest_retries_failures_and_keeps_what_is_done():
    s = sh.new_sheet(_body())
    keys = list(s["renders"])
    s["renders"][keys[0]].update(status=sh.DONE, sha256="x")
    s["renders"][keys[1]].update(status=sh.ERROR, error="boom")
    assert sh.request_rest(s) == len(keys) - 1
    assert s["renders"][keys[0]]["status"] == sh.DONE


def test_seconds_per_picture_is_the_median():
    s = sh.new_sheet(_body())
    for r, t in zip(s["renders"].values(), (10, 30, 20)):
        r.update(status=sh.DONE, seconds=t)
    assert sh.summary(s)["sec_median"] == 20
    assert sh.seconds_per_picture([sh.summary(s)]) == 20
    # The newest sheets only: an old slow card does not steer the estimate.
    fast = [{"sec_median": 5.0}] * sh.ESTIMATE_SHEETS
    assert sh.seconds_per_picture(fast + [{"sec_median": 99.0}] * 50) == 5.0


# ── Job ───────────────────────────────────────────────────────────────────────

@pytest.fixture
def store(monkeypatch):
    data: dict[str, dict] = {}

    async def load(db, sid):
        return copy.deepcopy(data.get(sid))

    async def save(db, s):
        data[s["id"]] = copy.deepcopy(s)
        return s

    async def delete(db, sid):
        data.pop(sid, None)

    monkeypatch.setattr(sh, "load", load)
    monkeypatch.setattr(sh, "save", save)
    monkeypatch.setattr(sh, "delete", delete)
    return data


def _reporter():
    from app.spooler.models import Job, JobLane
    return ProgressReporter(Job(id="gen-1", lane=JobLane.GENERATION, title="t"), lambda *a: None)


def _cancel():
    import asyncio
    return CancelToken(asyncio.Event(), [])


@pytest.mark.asyncio
async def test_job_draws_every_picture_and_a_failure_does_not_stop_it(store, monkeypatch):
    import app.jobs.render as render

    s = sh.new_sheet(_body())
    store[s["id"]] = s
    calls = []

    async def fake_render(reporter, cancel, **kw):
        calls.append(kw)
        if kw["payload_extra"]["lora_sheet"]["strength"] == 0.5 and "000010" in kw["payload_extra"]["lora_sheet"]["lora"]:
            raise RuntimeError("lora_name not in list")
        return {"sha256s": [f"sha{len(calls)}"]}

    monkeypatch.setattr(render, "run_render", fake_render)
    out = await sh.run_lora_sheet(_reporter(), _cancel(), db=None, comfy=None, sheet_id=s["id"])
    assert out == {"sheet_id": s["id"], "drawn": 4, "errors": 1}
    assert len(calls) == 5
    for kw in calls:
        assert kw["workflow"] is not None and kw["seed"] == 42 and kw["subdir"] == sh.SUBDIR
    saved = store[s["id"]]["renders"]
    assert sum(r["status"] == sh.DONE for r in saved.values()) == 4
    assert any("lora_name" in r["error"] for r in saved.values())
    assert not sh.is_drawing(s["id"])


@pytest.mark.asyncio
async def test_in_flight_frames_are_kept_per_cell_and_dropped_at_the_end(store, monkeypatch):
    import app.jobs.render as render

    s = sh.new_sheet(_body())
    store[s["id"]] = s
    seen = []

    async def fake_render(reporter, cancel, **kw):
        # Before the first frame the cell is already known (shown as drawing).
        before = sh.latest_preview(s["id"])
        reporter.update(0.0, "Step 3/8", key="step", v=3, m=8)
        await kw["preview"](b"jpeg-1")
        await kw["preview"](b"jpeg-2")
        now = sh.latest_preview(s["id"])
        assert (now["step"], now["steps"]) == (3, 8)
        seen.append((before["key"], before["jpeg"], now["key"], now["jpeg"]))
        return {"sha256s": [f"sha{len(seen)}"]}

    monkeypatch.setattr(render, "run_render", fake_render)
    await sh.run_lora_sheet(_reporter(), _cancel(), db=None, comfy=None, sheet_id=s["id"])
    keys = [k for k, *_ in seen]
    assert len(set(keys)) == len(keys) == len(s["renders"])
    assert all(b == b"" and k == k2 and j == b"jpeg-2" for k, b, k2, j in seen)
    assert sh.latest_preview(s["id"]) is None


@pytest.mark.asyncio
async def test_comfy_gone_leaves_the_rest_waiting(store, monkeypatch):
    import app.jobs.render as render
    import httpx

    s = sh.new_sheet(_body())
    store[s["id"]] = s

    async def gone(reporter, cancel, **kw):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(render, "run_render", gone)
    with pytest.raises(httpx.ConnectError):
        await sh.run_lora_sheet(_reporter(), _cancel(), db=None, comfy=None, sheet_id=s["id"])
    assert all(r["status"] == sh.PENDING for r in store[s["id"]]["renders"].values())


@pytest.mark.asyncio
async def test_run_render_queues_a_given_graph_untouched():
    from app.jobs.render import run_render

    queued = []

    class Comfy:
        def load_workflow(self, name):
            raise AssertionError("must not read from disk")

        def patch_workflow(self, *a, **kw):
            raise AssertionError("must not patch")

        @staticmethod
        def new_client_id():
            return "c"

        async def queue_prompt(self, wf, preview=False, client_id=""):
            queued.append(wf)
            return "pid"

        async def stream_progress(self, pid, client_id=""):
            yield {"type": "comfy_done"}

        async def fetch_history(self, pid):
            return []

    class Reporter:
        def indeterminate(self): pass
        def update(self, *a, **k): pass

    class Cancel:
        def on_cancel(self, fn): pass
        def remove_handler(self, fn): pass
        def raise_if_set(self): pass

    g = _graph("a.safetensors", 1.0)
    await run_render(Reporter(), Cancel(), db=None, comfy=Comfy(), workflow_name="lora_sheet:krea2",
                     positive="x", seed=7, workflow=g)
    assert queued == [g]

    # With the real token: one picture after another leaves no handler behind,
    # so a cancel late in a long sheet does not fire one interrupt per picture.
    import asyncio

    handlers: list = []
    token = sh.CancelToken(asyncio.Event(), handlers)
    for _ in range(3):
        await run_render(Reporter(), token, db=None, comfy=Comfy(), workflow_name="lora_sheet:krea2",
                         positive="x", seed=7, workflow=g)
    assert handlers == []


# ── Picture and prefill ──────────────────────────────────────────────────────

def test_grid_png_has_a_cell_per_column_and_no_metadata():
    from PIL import Image

    s = sh.new_sheet(_body(no_trigger_column=True))
    keys = list(s["renders"])
    s["renders"][keys[0]].update(status=sh.DONE, sha256="aa")
    s["renders"][keys[1]].update(status=sh.ERROR, error="x")

    def open_image(sha):
        return Image.new("RGB", (64, 96), (200, 0, 0)) if sha == "aa" else None

    data = sheet_grid.compose(s, open_image)
    with Image.open(io.BytesIO(data)) as im:
        assert im.format == "PNG" and not im.text
        cols = len(sh.columns(s))
        assert im.width == sheet_grid.LABEL_W + sheet_grid.CELL_W * cols + sheet_grid.PAD
        cell_h = round(sheet_grid.CELL_W * s["height"] / s["width"])
        assert im.height > cell_h * len(s["rows"])
        # the baseline cell (row 0, column 0) is the red picture
        y = im.height - sheet_grid.PAD - cell_h * 2 + cell_h // 2
        assert im.getpixel((sheet_grid.LABEL_W + sheet_grid.CELL_W // 2, y)) == (200, 0, 0)
    assert sheet_grid.column_label({"strength": 0.0, "trigger_on": True}) == "0 · base"
    assert sheet_grid.row_label({"lora": "my_style/my_style-000010.safetensors"}) == "my_style-000010"


def test_prefill_reads_the_graph_the_picture_was_drawn_with():
    graph = {
        "37": {"class_type": "UNETLoader", "inputs": {"unet_name": "jank.safetensors"}},
        "38": {"class_type": "CLIPLoader", "inputs": {"clip_name": "te.safetensors", "type": "krea2"}},
        "39": {"class_type": "VAELoader", "inputs": {"vae_name": "vae.safetensors"}},
        "3": {"class_type": "KSampler", "inputs": {
            "seed": ["82", 0], "steps": ["84", 0], "cfg": ["83", 0],
            "sampler_name": ["85", 0], "scheduler": ["86", 0]}},
        "62": {"class_type": "EmptyLatentImage", "inputs": {"width": ["80", 0], "height": ["81", 0]}},
        "80": {"class_type": "PrimitiveInt", "inputs": {"value": 1284}},
        "81": {"class_type": "PrimitiveInt", "inputs": {"value": 1824}},
        "82": {"class_type": "Seed Generator", "inputs": {"seed": 555}},
        "83": {"class_type": "Cfg Literal", "inputs": {"float": 1}},
        "84": {"class_type": "Int Literal", "inputs": {"int": 8}},
        "85": {"class_type": "Sampler Selector", "inputs": {"sampler_name": "er_sde"}},
        "86": {"class_type": "Scheduler Selector", "inputs": {"scheduler": "simple"}},
    }
    doc = {"positive_prompt": "a girl", "raw_metadata": {"content": graph}}
    p = prefill_from_doc(doc)
    assert p["models"] == {"unet": "jank.safetensors", "clip": "te.safetensors", "vae": "vae.safetensors"}
    assert (p["seed"], p["steps"], p["cfg"], p["sampler"], p["scheduler"]) == ("555", 8, 1, "er_sde", "simple")
    assert (p["width"], p["height"], p["prompt"]) == (1284, 1824, "a girl")
    # ranbell's own record wins for prompt and seed
    doc["creation_record"] = {"positive_prompt_generated": "rendered", "seed": 9}
    assert (prefill_from_doc(doc)["prompt"], prefill_from_doc(doc)["seed"]) == ("rendered", "9")


@pytest.mark.asyncio
async def test_model_lists_come_from_models_or_object_info():
    import httpx
    from app.ai.comfy import ComfyUIClient

    def handler(request):
        path = request.url.path
        if path == "/models/loras":
            return httpx.Response(200, json=["b.safetensors", "my/a.safetensors"])
        if path == "/models/vae":  # an older ComfyUI
            return httpx.Response(404)
        if path == "/object_info/VAELoader":
            return httpx.Response(200, json={"VAELoader": {"input": {"required": {
                "vae_name": [["v1.safetensors", "v0.safetensors"]]}}}})
        if path == "/object_info/KSampler":
            return httpx.Response(200, json={"KSampler": {"input": {"required": {
                "sampler_name": ["COMBO", {"options": ["euler", "er_sde"]}],
                "scheduler": [["simple", "karras"]]}}}})
        return httpx.Response(404)

    c = ComfyUIClient()
    c._http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://x")
    import app.ai.comfy as comfy_mod
    old = comfy_mod.settings.comfyui_url
    comfy_mod.settings.comfyui_url = "http://x"
    try:
        assert await c.list_models("loras") == ["b.safetensors", "my/a.safetensors"]
        assert await c.list_models("vae") == ["v0.safetensors", "v1.safetensors"]
        assert await c.sampler_choices() == {"samplers": ["euler", "er_sde"],
                                             "schedulers": ["simple", "karras"]}
        with pytest.raises(ValueError):
            await c.list_models("../etc")
    finally:
        comfy_mod.settings.comfyui_url = old


def test_default_name_is_the_lora_and_the_base_model():
    unet = sh.short_model(MODELS["unet"])
    # epochs in one folder: the folder
    assert sh.new_sheet(_body())["name"] == f"my_style · {unet}"
    # one file in a shared folder is named by itself, not 'Krea2'
    one = sh.new_sheet(_body(rows=[{"lora": "Krea2/my_style.safetensors"}]))
    assert one["name"] == f"my_style · {unet}"
    # different LoRAs: the first, and how many more
    two = sh.new_sheet(_body(rows=[{"lora": "x/a.safetensors"}, {"lora": "b.safetensors"}]))
    assert two["name"] == f"a +1 · {unet}"
    long = sh.new_sheet(_body(models=dict(MODELS, unet="Krea2/" + "D" * 50 + ".safetensors")))
    assert long["name"] == "my_style · " + "D" * 29 + "…"


def test_rename_and_list_summary():
    s = sh.new_sheet(_body())
    assert sh.rename(s, "  epochs  ")["name"] == "epochs"
    with pytest.raises(sh.SheetError):
        sh.rename(s, " ")
    sm = sh.summary(s)
    assert sm["loras"] == ["my_style", "my_style-000010"]
    assert sm["unet"] == sh.short_model(MODELS["unet"]) and sm["strengths"] == [0, 0.5, 1.0]


def test_stacked_sheets_name_only_what_differs():
    from app.lora import sheet_compare as cmp

    a = sh.new_sheet(_body())
    b = sh.new_sheet(_body(seed=7, strengths=[0, 0.75], no_trigger_column=True))
    c = sh.new_sheet(_body(models=dict(MODELS, unet="Krea2/dasiwa.safetensors")))
    common, per = cmp.diff_fields([a, b])
    assert per == [["seed 42"], ["seed 7"]]
    assert any(x.startswith("model ") for x in common) and not any("seed" in x for x in common)
    common, per = cmp.diff_fields([a, c])
    assert per[1] == ["model dasiwa"] and any(x == "seed 42" for x in common)
    assert cmp.diff_fields([a, a]) [1] == [[], []]
    p = sh.new_sheet(_body(prompt="another"))
    assert cmp.diff_fields([a, p])[1] == [["prompt a girl reading in a cafe"], ["prompt another"]]

    cols = cmp.merged_columns([a, b])
    assert [(c["strength"], c["trigger_on"]) for c in cols] == [
        (0, True), (0.5, True), (0.75, True), (1.0, True), (1.0, False)]
    g = cmp.aligned_grid(a, cols)
    assert [k == "" for k in g[0]] == [False, False, True, False, True]
    assert g[0][0] == sh.grid(a)[0][0]


def test_stack_png_has_a_section_per_sheet():
    import io

    from app.lora import sheet_grid
    from PIL import Image

    a = sh.new_sheet(_body())
    b = sh.new_sheet(_body(seed=7))
    one = Image.open(io.BytesIO(sheet_grid.compose(a, lambda sha: None)))
    both = Image.open(io.BytesIO(sheet_grid.compose_stack([a, b], lambda sha: None)))
    cell_h = round(sheet_grid.CELL_W * a["height"] / a["width"])
    assert both.width == one.width
    assert both.height >= one.height + cell_h * len(b["rows"])
    assert not both.info  # no metadata


def test_strength_only_png_writes_nothing_but_the_strengths():
    # For posting: the prompt, settings and LoRA names must not be readable
    # off the picture. Only the strength row and the cells remain.
    import io

    from app.lora import sheet_grid
    from PIL import Image

    a = sh.new_sheet(_body())
    b = sh.new_sheet(_body(seed=7))
    s = a
    first = sh.grid(s)[0][0]
    s["renders"][first].update(status=sh.DONE, sha256="aa")

    def open_image(sha):
        return Image.new("RGB", (64, 96), (200, 0, 0)) if sha == "aa" else None

    cols = len(sh.columns(s))
    cell_h = round(sheet_grid.CELL_W * s["height"] / s["width"])
    pad, cw = sheet_grid.PAD, sheet_grid.CELL_W
    with Image.open(io.BytesIO(sheet_grid.compose(s, open_image, strength_only=True))) as im:
        assert not im.text
        # no title/settings/prompt block above, no LoRA-name column beside
        assert im.size == (pad + cw * cols + pad, sheet_grid.HEAD_H + cell_h * len(s["rows"]) + pad)
        assert im.getpixel((pad + cw // 2, sheet_grid.HEAD_H + cell_h // 2)) == (200, 0, 0)
        # the left margin is bare: no label written where the LoRA name was
        margin = im.crop((0, sheet_grid.HEAD_H, pad, im.height))
        assert margin.getcolors() == [(margin.width * margin.height, sheet_grid.BG)]

    # stacked: no section headings either, just the cells one under the other
    with Image.open(io.BytesIO(sheet_grid.compose_stack([a, b], lambda sha: None,
                                                        strength_only=True))) as im:
        rows = len(a["rows"]) + len(b["rows"])
        assert im.height == sheet_grid.HEAD_H + cell_h * rows + pad


def test_png_captions_are_chosen_one_by_one():
    # Strength, LoRA, model and details are each switched on or off. With
    # nothing chosen only the pictures remain; an unknown name is ignored.
    import io

    from app.lora import sheet_grid
    from PIL import Image

    s = sh.new_sheet(_body())
    cols, rows = len(sh.columns(s)), len(s["rows"])
    cw, pad, head = sheet_grid.CELL_W, sheet_grid.PAD, sheet_grid.HEAD_H
    cell_h = round(cw * s["height"] / s["width"])

    def size(captions):
        with Image.open(io.BytesIO(sheet_grid.compose(s, lambda sha: None, captions=captions))) as im:
            assert not im.text
            return im.size

    bare = (pad + cw * cols + pad, pad + cell_h * rows + pad)
    assert size([]) == bare
    assert size(["nonsense"]) == bare
    assert size(["strength"]) == (bare[0], head + cell_h * rows + pad)
    assert size(["lora"])[0] == sheet_grid.LABEL_W + cw * cols + pad
    model_only = size(["model"])[1]
    assert bare[1] < model_only < size(["details"])[1]
    # the default and the old strength_only flag are unchanged
    assert size(None) == size(list(sheet_grid.CAPTIONS))
    assert sheet_grid.captions_of(None, strength_only=True) == {"strength"}


def test_pins_png_has_only_the_pinned_pictures_captioned_as_chosen():
    import io

    from app.lora import sheet_grid
    from PIL import Image

    s = sh.new_sheet(_body())
    keys = sh.grid(s)[0]
    s["renders"][keys[1]].update(status=sh.DONE, sha256="aa")
    s["renders"][keys[2]].update(status=sh.DONE, sha256="bb")
    colors = {"aa": (200, 0, 0), "bb": (0, 0, 200)}

    def open_image(sha):
        return Image.new("RGB", (90, 160), colors[sha]) if sha in colors else None

    items = [(s, keys[1]), (s, keys[2])]
    pad, gap = sheet_grid.PAD, sheet_grid.PIN_GAP
    with Image.open(io.BytesIO(sheet_grid.compose_pins(items, open_image, []))) as im:
        assert not im.text
        # two pictures at their own size, nothing written
        assert im.size == (pad + 90 + gap + 90 + pad, pad + 160 + pad)
        assert im.getpixel((pad + 45, pad + 80)) == (200, 0, 0)
        assert im.getpixel((pad + 90 + gap + 45, pad + 80)) == (0, 0, 200)
    with Image.open(io.BytesIO(sheet_grid.compose_pins(items, open_image, ["strength"]))) as im:
        assert im.width == pad + 90 + gap + 90 + pad and im.height > pad + 160 + pad

    lora = s["rows"][0]
    r = s["renders"][keys[1]]
    assert sheet_grid.pin_caption(s, keys[1], frozenset({"strength"})) == [f"{r['strength']:g}"]
    line = sheet_grid.pin_caption(s, keys[1], frozenset({"lora", "strength", "model"}))[0]
    assert sheet_grid.row_label(lora) in line and sh.file_stem(s["models"]["unet"]) in line
    assert len(sheet_grid.pin_caption(s, keys[1], frozenset({"details"}))) == 1
    assert "seed" in sheet_grid.pin_caption(s, keys[1], frozenset({"details"}))[0]


def test_prefill_takes_the_shape_from_the_picture_itself():
    # The latent said 1024x1024, but the picture on disk is 832x1216 (cropped,
    # or drawn by a graph whose size node ranbell cannot read): the file wins.
    doc = {"raw_metadata": {"content": {
        "1": {"class_type": "EmptyLatentImage", "inputs": {"width": 1024, "height": 1024}}}}}
    p = prefill_from_doc(doc, (832, 1216))
    assert (p["source_width"], p["source_height"]) == (832, 1216)
    # Without the file the latent size is the fallback; without either, nothing.
    p = prefill_from_doc(doc)
    assert (p["source_width"], p["source_height"]) == (1024, 1024)
    assert "source_width" not in prefill_from_doc({})


def test_prefill_reads_the_pixel_size_from_the_file_header(tmp_path):
    from app.lora.sheet_api import _pixel_size
    from PIL import Image

    path = tmp_path / "x.png"
    Image.new("RGB", (640, 960)).save(path)
    assert _pixel_size(str(path)) == (640, 960)
    assert _pixel_size(str(tmp_path / "missing.png")) is None


def test_prefill_from_another_models_picture_keeps_only_prompt_seed_and_shape():
    # An Anima picture opened for a Krea2 sheet: taking its text encoder made
    # ComfyUI fail ("expects 12x2560 features but got 1024").
    graph = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "anima.safetensors"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen_3_06b.safetensors",
                                                      "type": "stable_diffusion"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
        "4": {"class_type": "KSampler", "inputs": {"seed": 77, "steps": 30, "cfg": 4.5,
                                                   "sampler_name": "er_sde", "scheduler": "sgm_uniform"}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": 896, "height": 1152}},
    }
    doc = {"positive_prompt": "a girl", "raw_metadata": {"content": graph}}
    p = prefill_from_doc(doc, None, "krea2")
    assert p["foreign"] == {"clip_types": ["stable_diffusion"]}
    assert (p["prompt"], p["seed"], p["source_width"], p["source_height"]) == ("a girl", "77", 896, 1152)
    assert not p.get("models")
    assert not {"steps", "cfg", "sampler", "scheduler"} & p.keys()
    # The same picture, opened with no target in mind, still gives everything.
    assert prefill_from_doc(doc)["models"]["clip"] == "qwen_3_06b.safetensors"
    # A Krea2 picture is not foreign.
    graph["2"]["inputs"]["type"] = "krea2"
    p = prefill_from_doc(doc, None, "krea2")
    assert "foreign" not in p and p["cfg"] == 4.5


def test_a_sheet_whose_job_left_the_spooler_is_not_drawing():
    # Cancelled while still queued: the runner never starts, so its `finally`
    # never clears the sheet. The spooler's registry is the truth.
    class Spooler:
        def __init__(self):
            self._registry = {}

        def submit(self, lane, title, func, meta=None, **kw):
            self._registry["job-1"] = object()
            return "job-1"

    sp = Spooler()
    s = sh.new_sheet(_body())
    assert sh.submit(sp, db=None, comfy=None, sheet=s) == "job-1"
    assert sh.is_drawing(s["id"]) and sh.active_job(s["id"]) == "job-1"
    assert sh.submit(sp, db=None, comfy=None, sheet=s) is None  # one job per sheet
    sp._registry.clear()
    assert not sh.is_drawing(s["id"]) and sh.active_job(s["id"]) is None


def test_rename_and_stack_png_routes(store, monkeypatch):
    from app.lora import sheet_api
    from app.lora.sheet_api import router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    # Other suites may re-import app.lora.sheet; patch the module the routes use.
    monkeypatch.setattr(sheet_api.sh, "load", sh.load)
    monkeypatch.setattr(sheet_api.sh, "save", sh.save)

    class DB:
        async def get(self, sha):
            return None

    app = FastAPI()
    app.include_router(router)
    app.state.db = DB()
    a, b = sheet_api.sh.new_sheet(_body()), sheet_api.sh.new_sheet(_body(seed=7))
    store[a["id"]], store[b["id"]] = a, b
    client = TestClient(app)
    r = client.patch(f"/api/lora/sheets/{a['id']}", json={"name": "epochs"})
    assert r.status_code == 200 and store[a["id"]]["name"] == "epochs"
    assert client.patch(f"/api/lora/sheets/{a['id']}", json={"name": ""}).status_code == 400
    r = client.post("/api/lora/sheets/stack.png", json={"ids": [a["id"], b["id"]]})
    assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.post("/api/lora/sheets/stack.png", json={"ids": ["nope"]}).status_code == 404
    r = client.post("/api/lora/sheets/stack.png", json={"ids": [a["id"]], "captions": ["strength"]})
    assert r.status_code == 200
    r = client.get(f"/api/lora/sheets/{a['id']}/grid.png?captions=strength,lora")
    assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    key = sheet_api.sh.grid(a)[0][1]
    pins = {"items": [{"sheet_id": a["id"], "key": key}, {"sheet_id": b["id"], "key": key}],
            "captions": ["strength", "lora"]}
    r = client.post("/api/lora/sheets/pins.png", json=pins)
    assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    bad = {"items": [{"sheet_id": a["id"], "key": "nope"}]}
    assert client.post("/api/lora/sheets/pins.png", json=bad).status_code == 404


def test_a_picture_without_a_prompt_starts_from_its_wd14_tags():
    from app.lora.sheet_api import wd14_prompt

    doc = {"positive_prompt": None, "wd14_tags": ["general", "1girl", "long_hair", "^_^", "1girl"]}
    p = prefill_from_doc(doc, (800, 1200), "krea2")
    assert p["prompt"] == "1girl, long hair, ^_^"
    assert p["prompt_source"] == "wd14"
    assert prefill_from_doc({"positive_prompt": "a cat"})["prompt_source"] == "prompt"
    # Neither a prompt nor tags: nothing to carry over.
    assert "prompt" not in prefill_from_doc({}) and "prompt_source" not in prefill_from_doc({})
    assert len(wd14_prompt([f"t{i}" for i in range(80)]).split(", ")) == 40


def test_prefill_reads_config_nodes_by_name_and_the_first_pass_sampler():
    graph = {
        # one config node feeding steps, cfg, sampler and scheduler
        "9": {"class_type": "KSampler Config (rgthree)", "inputs": {
            "steps_total": 30, "cfg": 4.5, "sampler_name": "euler", "scheduler": "normal"}},
        "8": {"class_type": "Size", "inputs": {"width": 832, "height": 1216}},
        "5": {"class_type": "EmptyLatentImage", "inputs": {"width": ["8", 0], "height": ["8", 1]}},
        # hires-fix pass first in dict order, lower denoise, fed by an upscale
        "20": {"class_type": "KSampler", "inputs": {"seed": 1, "steps": 10, "cfg": 2.0,
               "sampler_name": "dpmpp_2m", "scheduler": "karras", "denoise": 0.4,
               "latent_image": ["21", 0]}},
        "21": {"class_type": "LatentUpscale", "inputs": {"samples": ["3", 0]}},
        "3": {"class_type": "KSampler", "inputs": {"seed": 77, "steps": ["9", 0], "cfg": ["9", 1],
              "sampler_name": ["9", 2], "scheduler": ["9", 3], "denoise": 1.0,
              "latent_image": ["5", 0]}},
    }
    p = prefill_from_doc({"positive_prompt": "x", "raw_metadata": {"content": graph}})
    assert (p["steps"], p["cfg"], p["sampler"], p["scheduler"]) == (30, 4.5, "euler", "normal")
    assert (p["seed"], p["width"], p["height"]) == ("77", 832, 1216)


def test_prefill_from_a_sheet_picture_does_not_double_the_trigger():
    doc = {"positive_prompt": "zqx, a girl", "creation_record": {"positive_prompt_generated": "zqx, a girl"},
           "lora_sheet": {"prompt": "a girl"}}
    assert prefill_from_doc(doc)["prompt"] == "a girl"


def test_seeds_are_checked_and_kept_exact():
    big = str((1 << 64) - 1)
    assert sh.new_sheet(_body(seed=big))["seed"] == (1 << 64) - 1
    for bad in [str(1 << 64), "-1", "1.5", "abc"]:
        with pytest.raises(sh.SheetError):
            sh.new_sheet(_body(seed=bad))
    huge = {"positive_prompt": "x", "creation_record": {"seed": (1 << 63) + 1}}
    assert prefill_from_doc(huge)["seed"] == str((1 << 63) + 1)


def test_a_missing_lora_graph_error_is_caught_at_creation():
    # The first picture is the bare 0 column; the LoRA picture is checked too.
    with pytest.raises(sh.SheetError):
        sh.new_sheet(_body(rows=[{"lora": ""}]))


@pytest.mark.asyncio
async def test_comfy_down_mid_render_keeps_the_cell_waiting_and_the_sheet_drawing(store, monkeypatch):
    import app.jobs.render as render
    import httpx

    s = sh.new_sheet(_body())
    store[s["id"]] = s

    class Comfy:
        async def is_available(self):
            return False

    async def dropped(reporter, cancel, **kw):
        raise RuntimeError("ComfyUI failed: connection closed")

    monkeypatch.setattr(render, "run_render", dropped)
    sh._active.claim(s["id"], None)
    try:
        with pytest.raises(httpx.ConnectError):
            await sh.run_lora_sheet(_reporter(), _cancel(), db=None, comfy=Comfy(), sheet_id=s["id"])
        assert all(r["status"] == sh.PENDING for r in store[s["id"]]["renders"].values())
        assert sh.is_drawing(s["id"])  # the spooler runs it again
    finally:
        sh._active.drop(s["id"])


def test_sheet_job_progress_never_jumps_back_to_zero():
    seen = []

    class R:
        def update(self, progress, text=None, *, key="", **p):
            seen.append(round(progress, 3))

        def indeterminate(self):
            pass

    rep = sh._StepReporter(R(), "x", done=2, total=4)
    rep.update(0.0, "Waiting", key="comfyQueue")
    rep.update(0.5, "Step 4/8", key="step", v=4, m=8)
    rep.update(1.0, "1 image(s)", key="imagesSaved")
    assert seen == [0.5, 0.625, 0.75]


def test_routes_draw_rest_says_drawing_and_png_names_survive_japanese(store, monkeypatch):
    from urllib.parse import unquote

    from app.lora import sheet_api
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr(sheet_api.sh, "load", sh.load)
    monkeypatch.setattr(sheet_api.sh, "save", sh.save)
    monkeypatch.setattr(sheet_api.sh, "delete", sh.delete)

    class Spooler:
        def __init__(self):
            self._registry = {}
            self.cancelled = []

        def submit(self, lane, title, func, meta=None, **kw):
            self._registry["gen-1"] = object()
            return "gen-1"

        async def cancel(self, job_id):
            self.cancelled.append(job_id)
            self._registry.pop(job_id, None)
            return True

    class DB:
        async def get(self, sha):
            return None

    app = FastAPI()
    app.include_router(sheet_api.router)
    app.state.db, app.state.spooler, app.state.comfy = DB(), Spooler(), None
    s = sheet_api.sh.new_sheet(_body(name="テスト比較"))
    store[s["id"]] = s
    client = TestClient(app)

    r = client.post(f"/api/lora/sheets/{s['id']}/render")
    assert r.status_code == 200 and r.json()["drawing"] is True and r.json()["job_id"] == "gen-1"

    r = client.get(f"/api/lora/sheets/{s['id']}/grid.png")
    assert r.status_code == 200
    cd = r.headers["content-disposition"]
    assert "filename*=UTF-8''" in cd and unquote(cd.split("UTF-8''")[1]) == "テスト比較.png"

    # Deleting stops the job and the sheet stays gone.
    assert client.delete(f"/api/lora/sheets/{s['id']}").status_code == 200
    assert app.state.spooler.cancelled == ["gen-1"] and s["id"] not in store
    assert not sheet_api.sh.is_drawing(s["id"])


def test_a_huge_stack_png_shrinks_its_cells():
    from app.lora import sheet_grid

    secs = [{"ratio": 1216 / 832, "keys": [[""] * 6] * 16} for _ in range(12)]
    cw = sheet_grid._cell_width(6, secs)
    total = 6 * sum(cw * cw * s["ratio"] * len(s["keys"]) for s in secs)
    assert cw < sheet_grid.CELL_W and total <= sheet_grid.MAX_PIXELS
    assert sheet_grid._cell_width(6, secs[:1]) == sheet_grid.CELL_W


# ── What one sheet may ask of the shared card ────────────────────────────────

@pytest.mark.parametrize("kw, says", [
    ({"width": 8192, "height": 8192}, "256 to 4096"),
    ({"width": 4096, "height": 4096}, "4 MP"),
    ({"width": 64, "height": 1024}, "256 to 4096"),
    ({"steps": 10000}, "steps"),
    ({"steps": 0}, "steps"),
    ({"cfg": 99}, "cfg"),
    ({"width": "big"}, "not a number"),
    ({"prompt": "x" * 4001}, "longer than"),
])
def test_a_sheet_the_card_cannot_take_is_refused(kw, says):
    with pytest.raises(sh.SheetError, match=says):
        sh.new_sheet(_body(**kw))


def test_sizes_are_snapped_to_16_and_defaults_fill_in():
    s = sh.new_sheet(_body(width=1100, height="1430", steps="", cfg=None))
    assert (s["width"], s["height"]) == (1088, 1424)
    assert s["steps"] == 8 and s["cfg"] == 1.0  # Krea 2 Turbo defaults
    assert len(sh.new_sheet(_body(name="n" * 300))["name"]) == sh.MAX_NAME


def test_preview_is_not_sent_again_for_the_frame_already_shown(monkeypatch):
    from app.lora import sheet_api
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    frame = {"key": "k1", "seq": 7, "step": 3, "steps": 8, "jpeg": b"\xff\xd8jpeg"}
    monkeypatch.setattr(sheet_api.sh, "latest_preview", lambda sheet_id: frame)
    app = FastAPI()
    app.include_router(sheet_api.router)
    client = TestClient(app)

    r = client.get("/api/lora/sheets/s1/preview")
    assert r.status_code == 200 and r.content == frame["jpeg"]
    r = client.get("/api/lora/sheets/s1/preview?after=7")
    assert r.status_code == 204 and r.headers["X-Step"] == "3" and r.headers["X-Sheet-Key"] == "k1"
    assert client.get("/api/lora/sheets/s1/preview?after=6").status_code == 200


class _FakeQc:
    """Enough of the Qdrant client for the sheet store: payload selection too."""

    def __init__(self):
        self.points: dict[str, dict] = {}
        self.full_reads = 0

    async def upsert(self, collection_name, points):
        for p in points:
            self.points[str(p.id)] = dict(p.payload)

    async def retrieve(self, collection_name, ids, with_payload=True):
        from types import SimpleNamespace
        self.full_reads += len(ids)
        return [SimpleNamespace(id=i, payload=dict(self.points[str(i)])) for i in ids if str(i) in self.points]

    async def scroll(self, collection_name, limit, offset=None, with_payload=True):
        from types import SimpleNamespace
        keys = sorted(self.points)
        start = int(offset or 0)
        page = keys[start:start + limit]
        def pick(pl):
            if with_payload is True:
                self.full_reads += 1
                return dict(pl)
            return {k: pl[k] for k in with_payload if k in pl}
        pts = [SimpleNamespace(id=k, payload=pick(self.points[k])) for k in page]
        nxt = start + limit if start + limit < len(keys) else None
        return pts, nxt

    async def set_payload(self, collection_name, payload, points):
        for i in points:
            self.points[str(i)].update(payload)


@pytest.mark.asyncio
async def test_the_list_reads_summaries_only_and_fills_in_old_sheets():
    from types import SimpleNamespace

    db = SimpleNamespace(_qc=_FakeQc())
    sheets = [sh.new_sheet(_body(name=f"s{i}")) for i in range(300)]
    for s in sheets[:299]:
        await sh.save(db, s)
    # One saved before summaries existed: the whole sheet, no summary.
    old = sheets[299]
    db._qc.points[old["id"]] = dict(old)

    out = await sh.list_summaries(db)
    assert len(out) == 300 and {r["name"] for r in out} == {f"s{i}" for i in range(300)}
    assert db._qc.full_reads == 1  # only the old sheet was read whole
    assert "summary" in db._qc.points[old["id"]]
    assert db._qc.points[old["id"]]["updated_at"] == old["updated_at"]

    db._qc.full_reads = 0
    await sh.list_summaries(db)
    assert db._qc.full_reads == 0
    # Loading a sheet never hands back the stored summary as part of it.
    assert "summary" not in await sh.load(db, sheets[0]["id"])


# ── Gallery pictures on the compare board ─────────────────────────────────────

def _drawn_doc(path=""):
    return {"positive_prompt": "a cat on a sofa", "path": path, "raw_metadata": {"content": {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "Krea2/krea2_turbo.safetensors"}},
        "2": {"class_type": "LoraLoaderModelOnly",
              "inputs": {"lora_name": "Krea2/my_style/my_style-000020.safetensors", "strength_model": 0.75}},
        "3": {"class_type": "LoraLoader", "inputs": {"lora_name": "detail.safetensors", "strength_model": ["9", 0]}},
        "9": {"class_type": "PrimitiveFloat", "inputs": {"value": 0.5}},
        "5": {"class_type": "KSampler", "inputs": {"seed": 42, "steps": 8, "cfg": 1.0,
                                                   "sampler_name": "er_sde", "scheduler": "simple"}},
    }}}


def test_a_gallery_picture_is_captioned_from_its_own_graph():
    from app.lora.sheet_api import picture_caption, picture_loras

    doc = _drawn_doc()
    # The wired strength is followed to its literal.
    assert picture_loras(doc) == [("my_style-000020", 0.75), ("detail", 0.5)]
    lines, prompt = picture_caption(doc, frozenset({"lora", "strength", "model", "details"}))
    assert lines[0] == sheet_grid.SEP.join(["my_style-000020 0.75", "detail 0.5", "krea2_turbo"])
    assert "seed 42" in lines[1] and "8 steps" in lines[1] and "er_sde/simple" in lines[1]
    assert prompt == "a cat on a sofa"
    assert picture_caption(doc, frozenset({"strength"}))[0] == [sheet_grid.SEP.join(["0.75", "0.5"])]
    assert picture_caption({"raw_metadata": {"content": {}}}, frozenset({"lora"}))[0] == ["no LoRA"]
    assert picture_caption({}, frozenset({"lora"}))[0] == []  # no graph: unknown, not "none"
    assert picture_caption(doc, frozenset())[0] == []
    # A comparison sheet's own picture names its row's LoRA and strength.
    sheet_pic = {"lora_sheet": {"lora": "Krea2/a/b.safetensors", "strength": 1.25}}
    assert picture_loras(sheet_pic) == [("b", 1.25)]


def test_compare_png_route_draws_gallery_pictures_side_by_side(tmp_path):
    from app.lora.sheet_api import router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from PIL import Image

    a, b = "a" * 64, "b" * 64
    for sha, color in ((a, (200, 0, 0)), (b, (0, 0, 200))):
        Image.new("RGB", (90, 160), color).save(tmp_path / f"{sha}.png")
    docs = {a: _drawn_doc(str(tmp_path / f"{a}.png")), b: _drawn_doc(str(tmp_path / f"{b}.png"))}

    class DB:
        async def get(self, sha):
            return docs.get(sha)

    app = FastAPI()
    app.include_router(router)
    app.state.db = DB()
    client = TestClient(app)
    r = client.post("/api/lora/compare.png", json={"sha256s": [a, b], "captions": []})
    assert r.status_code == 200
    pad, gap = sheet_grid.PAD, sheet_grid.PIN_GAP
    with Image.open(io.BytesIO(r.content)) as im:
        assert im.size == (pad + 90 + gap + 90 + pad, pad + 160 + pad)
        assert im.getpixel((pad + 45, pad + 80)) == (200, 0, 0)
        assert im.getpixel((pad + 90 + gap + 45, pad + 80)) == (0, 0, 200)
    r = client.post("/api/lora/compare.png", json={"sha256s": [a, b], "captions": ["lora", "details"]})
    assert r.status_code == 200
    assert client.post("/api/lora/compare.png", json={"sha256s": ["c" * 64]}).status_code == 404
    assert client.post("/api/lora/compare.png", json={"sha256s": ["../etc"]}).status_code == 422
