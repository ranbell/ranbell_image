"""The two caption steps, and the job that walks a bucket through them.

The job runs on the EVALUATION lane: that lane is auto-paused while a render,
a prompt or embeddings are running, so captioning waits for the card by itself
and never lands on top of a render (CLAUDE.md). One job per bucket; pictures
added while it runs are picked up by the same job.
"""
from __future__ import annotations

import asyncio
import io
import logging
import re
from pathlib import Path

from ..spooler.models import CancelToken, JobCancelled, ProgressReporter
from . import bucket as bk
from . import targets
from .active import ActiveJobs

logger = logging.getLogger(__name__)

#: An answer shorter than this did not describe a picture.
_MIN_CAPTION_CHARS = 20
#: A caption is a few hundred tokens. A model caught in a loop would
#: otherwise write until its context is full — minutes of the card per
#: picture — so both steps stop here, and a longer answer is an error the
#: Showrunner can retry. No thinking is asked for, so nothing else needs the
#: output budget (CLAUDE.md's num_predict note is about thinking).
_GEN_OPTIONS = {"num_predict": 1024}
_MAX_CAPTION_CHARS = 8000


class CaptionError(RuntimeError):
    pass


# ── Prompts ───────────────────────────────────────────────────────────────────

def describe_prompt(*, target_model: str = "krea2", stored_prompt: str = "",
                    tags: list[str] | None = None) -> str:
    """The VLM prompt for one picture — how captions read is the target's choice."""
    return targets.get(target_model).describe(stored_prompt, list(tags or []))


def strip_prompt(full_caption: str, targets: list[str]) -> str:
    listed = "\n".join(f"- {t}" for t in targets)
    return "\n".join([
        "Below is a caption of a picture used to train a LoRA. The LoRA has to learn "
        "the following on its own, through a trigger word:",
        listed,
        "",
        "Rewrite the caption so that it no longer describes any of those things — "
        "not by name and not by their visible features (for a person or character: "
        "their face, eyes, hair, body and other traits that make them who they are; "
        "for a style: the words that describe that style; for an object or outfit: its "
        "parts, colours and materials). Whatever the caption does not describe is what "
        "the trigger word will absorb.",
        "- A style target about colour, shading or lines (\"flat colors\", \"cel shading\", "
        "\"solid colors\") is about how the picture is rendered, not the colours of things in "
        "it. Keep \"dark brown hair\", \"a blue sweater\", \"a white leotard\" as they are; "
        "remove only the words that describe the rendering.",
        "- Keep everything else exactly as written: pose, action, the other people and "
        "things, colours of hair, eyes, clothes and objects, setting, composition, light. "
        "Do not add anything.",
        "- Keep the sentences grammatical; replace a removed subject with a neutral word "
        "(\"a woman\", \"the character\", \"the outfit\") rather than leaving a hole.",
        "- Do not mention that anything was removed. Answer with the caption only.",
        "",
        "Caption:",
        full_caption.strip(),
    ])


_LEAD_RE = re.compile(r"^\s*(?:\*\*)?(?:training )?caption(?:\*\*)?\s*:\s*(?:\*\*)?\s*", re.I)
_THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)


def clean_answer(text: str) -> str:
    """One line of caption text out of whatever the model wrapped it in."""
    text = _THINK_RE.sub("", text or "")
    text = text.strip().strip("`").strip()
    text = _LEAD_RE.sub("", text)
    # Bullet or heading lines are not caption prose; drop their markers.
    lines = [re.sub(r"^\s*(?:[-*#]+\s*)", "", ln).strip() for ln in text.splitlines()]
    text = re.sub(r"\s+", " ", " ".join(ln for ln in lines if ln)).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


# ── Calls ─────────────────────────────────────────────────────────────────────

async def _collect(stream, cancel: CancelToken | None) -> str:
    """Only the answer tokens. Thinking is streamed and discarded (CLAUDE.md:
    non-streaming lets thinking eat the output budget). An answer the model's
    window cut off is not a caption."""
    out: list[str] = []
    async for event in stream:
        if cancel is not None:
            cancel.raise_if_set()
        if event.get("type") == "token":
            out.append(event["text"])
        elif event.get("type") == "done" and event.get("reason") == "length":
            raise CaptionError("the answer was cut off at the length limit — the model may be looping")
    return "".join(out)


async def describe(ollama, image: bytes, *, model: str, target_model: str = "krea2",
                   stored_prompt: str = "", tags: list[str] | None = None,
                   cancel: CancelToken | None = None) -> str:
    prompt = describe_prompt(target_model=target_model, stored_prompt=stored_prompt, tags=tags)
    raw = await _collect(
        ollama.generate_vlm_stream(prompt, [image], model=model, think=False, with_done=True,
                                   options=dict(_GEN_OPTIONS)),
        cancel,
    )
    text = clean_answer(raw)
    if len(text) < _MIN_CAPTION_CHARS:
        # A model that cannot read pictures answers with nothing (CLAUDE.md).
        raise CaptionError(
            f"empty answer from {model} — it may not be able to read images"
            if not text else f"answer too short: {text!r}"
        )
    _check_length(text)
    return text


async def strip(ollama, full_caption: str, targets: list[str], *, model: str,
                cancel: CancelToken | None = None) -> str:
    if not targets:
        return full_caption
    raw = await _collect(
        ollama.generate_text_stream(strip_prompt(full_caption, targets), model=model, think=False,
                                    with_done=True, options=dict(_GEN_OPTIONS)),
        cancel,
    )
    text = clean_answer(raw)
    if len(text) < _MIN_CAPTION_CHARS:
        raise CaptionError(f"empty answer from {model} while removing the targets")
    _check_length(text)
    return text


def _check_length(text: str) -> None:
    if len(text) > _MAX_CAPTION_CHARS:
        raise CaptionError(f"answer too long ({len(text)} characters) — the model may be looping")


# ── Job ───────────────────────────────────────────────────────────────────────

#: Buckets that have a caption job queued or running.
_active = ActiveJobs()


def is_captioning(bucket_id: str) -> bool:
    return bucket_id in _active


def ensure_job(spooler, *, db, ollama, bucket: dict) -> str | None:
    """Queue a caption job for the bucket unless one is already on it."""
    from ..spooler.models import JobLane

    bucket_id = bucket["id"]
    if not bk.pending_count(bucket) or not _active.claim(bucket_id, spooler):
        return None
    try:
        job_id = spooler.submit(
            JobLane.EVALUATION, "lora_caption", run_lora_caption,
            meta={"bucket_id": bucket_id, "bucket_name": bucket["name"]},
            db=db, ollama=ollama, bucket_id=bucket_id,
        )
    except Exception:
        _active.drop(bucket_id)
        raise
    _active.submitted(bucket_id, job_id)
    return job_id


async def resume_all(spooler, *, db, ollama) -> int:
    """At startup: a restart drops queued jobs, so pick up every bucket that
    still has pictures waiting. Returns how many jobs were queued."""
    n = 0
    for bucket in bk.pending_buckets(await bk.list_all(db)):
        if ensure_job(spooler, db=db, ollama=ollama, bucket=bucket):
            n += 1
    return n


async def _caption_model(db) -> str:
    from ..runtime_config import get_runtime_config

    cfg = await get_runtime_config(db)
    return str(cfg.get("lora_caption_model") or "").strip() or cfg["vlm_model"]


def _same_model(a: str, b: str) -> bool:
    norm = lambda m: m if ":" in m else f"{m}:latest"  # noqa: E731
    return norm(a) == norm(b)


async def _check_reads_images(ollama, model: str) -> None:
    """A model that cannot read pictures does not fail — Ollama drops the image
    and it writes a caption from the hints in the prompt alone (CLAUDE.md).
    Refuse up front. An empty list means Ollama could not be asked; the
    picture-by-picture checks still stand then."""
    try:
        seeing = await ollama.vision_models()
    except Exception:
        return
    if seeing and not any(_same_model(model, m) for m in seeing):
        raise CaptionError(f"{model} cannot read images — choose a vision model for LoRA captions")


#: Longest side sent to the VLM. Qwen-style VLMs spend image tokens in
#: proportion to the pixels, so a 6000 px photo costs many times the VRAM and
#: time of a training-sized one and describes it no better.
VLM_MAX_SIDE = 1536


def _for_vlm(path: Path) -> bytes:
    """The picture as the VLM should see it: upright, at most VLM_MAX_SIDE.
    A picture already small enough goes as it is. Blocking."""
    from PIL import Image, ImageOps

    from .export import _open

    try:
        im = _open(path)
    except Exception:
        # Not something Pillow reads: send it as it is, as before; the VLM
        # says whether it can see it.
        return path.read_bytes()
    with im:
        if max(im.size) <= VLM_MAX_SIDE and im.getexif().get(0x0112) in (None, 1):
            return path.read_bytes()
        im.draft("RGB", (VLM_MAX_SIDE, VLM_MAX_SIDE))  # JPEG: decode small
        im = ImageOps.exif_transpose(im)
        has_alpha = "A" in im.getbands() or "transparency" in im.info
        im = im.convert("RGBA" if has_alpha else "RGB")
        im.thumbnail((VLM_MAX_SIDE, VLM_MAX_SIDE), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        if has_alpha:
            im.save(buf, format="PNG")
        else:
            im.save(buf, format="JPEG", quality=95)
        return buf.getvalue()


async def _read_image(doc: dict) -> bytes:
    """The picture to describe, from its path or any duplicate of it."""
    candidates = [doc.get("path") or ""] + [d.get("path") or "" for d in doc.get("dup_paths") or []]
    for p in candidates:
        path = Path(p)
        if p and path.is_file():
            return await asyncio.get_running_loop().run_in_executor(None, _for_vlm, path)
    raise CaptionError("the picture file is missing")


async def run_lora_caption(
    reporter: ProgressReporter,
    cancel: CancelToken,
    *,
    db,
    ollama,
    bucket_id: str,
) -> dict:
    _active.started(bucket_id, reporter)
    model = await _caption_model(db)
    worked = 0
    errors = 0
    failure: BaseException | None = None
    try:
        await _check_reads_images(ollama, model)
        while True:
            cancel.raise_if_set()
            await cancel.pause_checkpoint()

            async with bk.lock(bucket_id):
                bucket = await bk.load(db, bucket_id)
                item = bk.next_pending(bucket) if bucket else None
                if item is None:
                    # Decided under the lock, so a picture added right now
                    # either is seen here or finds no job and starts one.
                    _active.drop(bucket_id)
                    break
                remaining = bk.pending_count(bucket)
                sha, status = item["sha256"], item["status"]
                full, targets, trigger = item["full_caption"], list(bucket["targets"]), bucket["trigger"]
                setting = bk.strip_setting(bucket)
                target_model = bucket.get("target_model") or "krea2"

            reporter.update(
                worked / (worked + remaining) if worked + remaining else 0.0,
                f"{worked}/{worked + remaining}", key="images",
                done=worked, total=worked + remaining,
            )

            try:
                if status == bk.PENDING_DESCRIBE:
                    doc = await db.get(sha)
                    if not doc:
                        raise CaptionError("the picture is no longer in the gallery")
                    image = await _read_image(doc)
                    text = await describe(
                        ollama, image, model=model, target_model=target_model,
                        stored_prompt=str(doc.get("positive_prompt") or ""),
                        tags=list(doc.get("wd14_tags") or []), cancel=cancel,
                    )
                    async with bk.lock(bucket_id):
                        bucket = await bk.load(db, bucket_id)
                        if bucket is None:
                            break
                        bk.apply_described(bucket, sha, text)
                        await bk.save(db, bucket)
                else:
                    text = bk.with_trigger(
                        trigger, await strip(ollama, full, targets, model=model, cancel=cancel),
                    )
                    async with bk.lock(bucket_id):
                        bucket = await bk.load(db, bucket_id)
                        if bucket is None:
                            break
                        bk.apply_stripped(bucket, sha, text, expected_full=full,
                                          expected_setting=setting)
                        await bk.save(db, bucket)
                    worked += 1
            except JobCancelled:
                raise
            except Exception as exc:
                from ..spooler.spooler import _is_unreachable

                if _is_unreachable(exc):
                    # Ollama is restarting: the spooler waits and runs the job
                    # again. The picture is not at fault and stays waiting.
                    raise
                errors += 1
                logger.warning("[lora_caption] %s %s: %s", bucket_id[:8], sha[:12], exc)
                async with bk.lock(bucket_id):
                    bucket = await bk.load(db, bucket_id)
                    if bucket is None:
                        break
                    bk.apply_error(bucket, sha, str(exc) or exc.__class__.__name__)
                    await bk.save(db, bucket)
    except BaseException as exc:
        failure = exc
        raise
    finally:
        _active.ended(bucket_id, failure)

    reporter.update(1.0, f"{worked} captions", key="images", done=worked, total=worked)
    return {"bucket_id": bucket_id, "captioned": worked, "errors": errors}
