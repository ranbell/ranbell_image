"""HTTP API for LoRA buckets: gather, caption, export."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import bucket as bk
from . import captioner, diagnose, export
from . import targets as target_models

router = APIRouter(prefix="/api/lora", tags=["lora"])


#: Input bounds. Far beyond any real use; they keep one request from filling
#: the store or the caption comparison (diagnose.DIFF_MAX_TOKENS) with junk.
_Name = Annotated[str, Field(max_length=200)]
_Word = Annotated[str, Field(max_length=200)]
_Words = Annotated[list[_Word], Field(max_length=64)]
MAX_CAPTION_CHARS = 8000  # as captioner._MAX_CAPTION_CHARS


class BucketCreate(BaseModel):
    name: _Name
    trigger: _Word = ""
    targets: _Words = Field(default_factory=list)
    target_model: str = "krea2"
    sha256s: list[str] = Field(default_factory=list)


class BucketPatch(BaseModel):
    name: _Name | None = None
    trigger: _Word | None = None
    targets: _Words | None = None
    target_model: str | None = None
    absorb_ok: Annotated[list[_Word], Field(max_length=500)] | None = None


class ImagesBody(BaseModel):
    sha256s: list[str]


class CaptionBody(BaseModel):
    caption: Annotated[str, Field(max_length=MAX_CAPTION_CHARS)]


class RecaptionBody(BaseModel):
    sha256s: list[str] = Field(default_factory=list)  # empty = every picture
    step: Literal["describe", "strip"] = "strip"
    force: bool = False  # also replace captions corrected by hand


def _db(request: Request):
    return request.app.state.db


def _view(bucket: dict) -> dict:
    trigger = bucket.get("trigger") or ""
    return bk.summary(bucket) | {
        # Where the caption dropped words of the full description, so a hand
        # fix knows what to write back. Read fresh: the caption may be a hand
        # edit, and putting a word back makes its mark go away. Finished rows
        # only — mid-caption the description and caption belong to two runs.
        "items": [it | {"removed": diagnose.removed_spans(
            it.get("full_caption") or "", diagnose.without_trigger(it.get("caption") or "", trigger),
        ) if it.get("status") == bk.DONE and it.get("full_caption") and it.get("caption") else []}
            for it in bucket["items"]],
        "absorb_ok": bucket.get("absorb_ok") or [],
        "captioning": captioner.is_captioning(bucket["id"]),
        "blockers": bk.export_blockers(bucket),
    }


async def _load(request: Request, bucket_id: str) -> dict:
    bucket = await bk.load(_db(request), bucket_id)
    if bucket is None:
        raise HTTPException(404, "bucket not found")
    return bucket


def _shas(values: list[str]) -> list[str]:
    try:
        return [bk.clean_sha(v) for v in values]
    except bk.BucketError as exc:
        raise HTTPException(400, str(exc)) from exc


def _start_captions(request: Request, bucket: dict) -> None:
    spooler = getattr(request.app.state, "spooler", None)
    if spooler is not None:
        captioner.ensure_job(spooler, db=_db(request), ollama=request.app.state.ollama, bucket=bucket)


async def _export_dir(request: Request) -> Path:
    from ..runtime_config import get_runtime_config

    cfg = await get_runtime_config(_db(request))
    path = Path(str(cfg.get("lora_export_dir") or "").strip() or "/mnt/lora_export")
    return path


#: Two buckets created at once with the same name must not get the same slug.
_create_lock = asyncio.Lock()


async def _export_names(request: Request) -> set[str]:
    try:
        d = await _export_dir(request)
        return {p.name for p in d.iterdir() if p.is_dir()} if d.is_dir() else set()
    except Exception:
        return set()


@router.get("/targets")
async def list_targets():
    """The models a bucket can be captioned and exported for."""
    return {
        "targets": [
            {"id": t.id, "label": t.label, "caption_style": t.caption_style}
            for t in target_models.available()
        ],
        "default": target_models.DEFAULT_TARGET,
    }


@router.get("/buckets")
async def list_buckets(request: Request):
    rows = await bk.list_all(_db(request))
    return {"buckets": [bk.summary(b) | {"captioning": captioner.is_captioning(b["id"])}
                        for b in rows]}


@router.post("/buckets")
async def create_bucket(body: BucketCreate, request: Request):
    db = _db(request)
    shas = _shas(body.sha256s)
    async with _create_lock:
        # Folders already in the export dir are taken too: a deleted bucket's
        # dataset keeps its name, and a new bucket must not export over it.
        taken = {b.get("slug", "") for b in await bk.list_all(db)} | await _export_names(request)
        try:
            bucket = bk.new_bucket(
                body.name, slug=bk.unique_slug(body.name, taken), trigger=body.trigger,
                targets=body.targets, target_model=body.target_model,
            )
        except bk.BucketError as exc:
            raise HTTPException(400, str(exc)) from exc
        bk.add_items(bucket, shas)
        async with bk.lock(bucket["id"]):
            await bk.save(db, bucket)
    _start_captions(request, bucket)
    return _view(bucket)


@router.get("/buckets/{bucket_id}")
async def get_bucket(bucket_id: str, request: Request):
    return _view(await _load(request, bucket_id))


@router.patch("/buckets/{bucket_id}")
async def patch_bucket(bucket_id: str, body: BucketPatch, request: Request):
    async with _create_lock, bk.lock(bucket_id):
        bucket = await _load(request, bucket_id)
        if body.name is not None:
            # The folder follows the name. Another bucket's slug or a folder
            # it does not own (a deleted bucket's dataset) is taken; this
            # bucket's own earlier folders are not, so a name can come back.
            others = {b.get("slug", "") for b in await bk.list_all(_db(request))
                      if b.get("id") != bucket_id}
            export_dir = await _export_dir(request)
            folders = {n for n in await _export_names(request)
                       if export.folder_owner(export_dir / n) != bucket_id}
            bk.rename_slug(bucket, body.name, others | folders)
        try:
            bk.update_settings(bucket, name=body.name, trigger=body.trigger, targets=body.targets,
                               target_model=body.target_model, absorb_ok=body.absorb_ok)
        except bk.BucketError as exc:
            raise HTTPException(400, str(exc)) from exc
        await bk.save(_db(request), bucket)
    _start_captions(request, bucket)
    return _view(bucket)


@router.get("/buckets/{bucket_id}/diagnosis")
async def bucket_diagnosis(bucket_id: str, request: Request):
    """Before training: burn-in, skew and near-duplicates (`diagnose`)."""
    return await diagnose.diagnose(_db(request), await _load(request, bucket_id))


@router.delete("/buckets/{bucket_id}")
async def delete_bucket(bucket_id: str, request: Request):
    """Removes the bucket only; an exported folder stays where it is. A caption
    job on it is stopped, and the delete waits for the job's save in flight so
    that save cannot bring the bucket back."""
    job_id = captioner._active.job(bucket_id)
    spooler = getattr(request.app.state, "spooler", None)
    if job_id and spooler is not None:
        await spooler.cancel(job_id)
    async with bk.lock(bucket_id):
        await _load(request, bucket_id)
        await bk.delete(_db(request), bucket_id)
    bk.forget_lock(bucket_id)
    return {"ok": True}


@router.post("/buckets/{bucket_id}/images")
async def add_images(bucket_id: str, body: ImagesBody, request: Request):
    shas = _shas(body.sha256s)
    async with bk.lock(bucket_id):
        bucket = await _load(request, bucket_id)
        added = bk.add_items(bucket, shas)
        await bk.save(_db(request), bucket)
    _start_captions(request, bucket)
    return _view(bucket) | {"added": len(added)}


@router.delete("/buckets/{bucket_id}/images/{sha256}")
async def remove_image(bucket_id: str, sha256: str, request: Request):
    if not bk.valid_id(bucket_id):
        raise HTTPException(404, "bucket not found")
    async with bk.lock(bucket_id):
        bucket = await _load(request, bucket_id)
        bk.remove_items(bucket, [sha256.lower()])
        await bk.save(_db(request), bucket)
    return _view(bucket)


@router.put("/buckets/{bucket_id}/images/{sha256}/caption")
async def put_caption(bucket_id: str, sha256: str, body: CaptionBody, request: Request):
    async with bk.lock(bucket_id):
        bucket = await _load(request, bucket_id)
        try:
            bk.set_caption(bucket, sha256, body.caption)
        except bk.BucketError as exc:
            raise HTTPException(404, str(exc)) from exc
        await bk.save(_db(request), bucket)
    return _view(bucket)


@router.post("/buckets/{bucket_id}/recaption")
async def recaption(bucket_id: str, body: RecaptionBody, request: Request):
    """Queue pictures again. Also resumes a bucket whose caption job was stopped."""
    async with bk.lock(bucket_id):
        bucket = await _load(request, bucket_id)
        try:
            n = bk.request_recaption(bucket, body.sha256s, step=body.step, force=body.force)
        except bk.BucketError as exc:
            raise HTTPException(400, str(exc)) from exc
        await bk.save(_db(request), bucket)
    _start_captions(request, bucket)
    return _view(bucket) | {"queued": n}


@router.post("/buckets/{bucket_id}/resume")
async def resume_captions(bucket_id: str, request: Request):
    """Start the caption job again for the pictures that were waiting when it
    stopped — finished captions are left alone."""
    async with bk.lock(bucket_id):
        bucket = await _load(request, bucket_id)
        n = bk.resume(bucket)
        await bk.save(_db(request), bucket)
    _start_captions(request, bucket)
    return _view(bucket) | {"queued": n}


@router.post("/buckets/{bucket_id}/stop")
async def stop_captions(bucket_id: str, request: Request):
    """Stop the caption job. Pictures still waiting stay waiting, with their
    old captions, until "resume" (or anything else that queues the bucket,
    a backend restart included) starts the job again."""
    bucket = await _load(request, bucket_id)
    job_id = captioner._active.job(bucket_id)
    spooler = getattr(request.app.state, "spooler", None)
    stopped = bool(job_id and spooler is not None and await spooler.cancel(job_id))
    return _view(bucket) | {"stopped": stopped}


@router.post("/buckets/{bucket_id}/export")
async def export_bucket(bucket_id: str, request: Request):
    from ..spooler.models import JobLane

    bucket = await _load(request, bucket_id)
    blockers = bk.export_blockers(bucket)
    if blockers:
        raise HTTPException(409, {"error": "not_ready", "blockers": blockers})
    export_dir = await _export_dir(request)
    if not export_dir.is_dir():
        raise HTTPException(409, {"error": "no_export_dir", "path": str(export_dir)})
    job_id = request.app.state.spooler.submit(
        JobLane.SYNC, "lora_export", export.run_lora_export,
        meta={"bucket_id": bucket_id, "bucket_name": bucket["name"]},
        db=_db(request), bucket_id=bucket_id, export_dir=str(export_dir),
    )
    return {"job_id": job_id, "path": str(export_dir / bucket["slug"])}


#: Buckets whose zip is being built. One at a time per bucket: each build
#: re-encodes every picture into a temp file, and a few impatient clicks
#: would fill the temp folder with copies of the same set.
_zipping: set[str] = set()


@router.get("/buckets/{bucket_id}/export.zip")
async def export_zip(bucket_id: str, request: Request):
    bucket = await _load(request, bucket_id)
    if bucket_id in _zipping:
        raise HTTPException(409, "a zip of this bucket is already being made")
    _zipping.add(bucket_id)
    try:
        # A download cut off mid-way never runs the unlink below; sweep those.
        await asyncio.to_thread(export.sweep_old_zips)
        try:
            entries = await export.plan(_db(request), bucket)
        except export.ExportError as exc:
            raise HTTPException(409, str(exc)) from exc
        path = await asyncio.get_running_loop().run_in_executor(
            None, export.write_zip, entries, bucket["slug"],
        )
    finally:
        _zipping.discard(bucket_id)
    return FileResponse(
        path, media_type="application/zip", filename=f"{bucket['slug']}.zip",
        background=BackgroundTask(os.unlink, path),
    )
