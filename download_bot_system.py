#!/usr/bin/env python3
"""
Download Bot System - Celery Task Dispatcher (v5 - File ID Only)

This FastAPI app receives requests from the main bot and dispatches them
to the full_download_workflow Celery worker.
"""

import logging
from typing import Dict, Optional

from fastapi import FastAPI, HTTPException
import os
from pydantic import BaseModel
import hashlib
# Import the new Celery tasks
from tasks import full_download_workflow, album_download_workflow, playlist_download_workflow

# Setup logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# FastAPI app
download_app = FastAPI(title="Download Bot API - Dispatcher", version="5.2.0")
EAGER = os.getenv("CELERY_EAGER", "0") == "1"

# --- Pydantic Models ---

class DownloadRequest(BaseModel):
    chat_id: int
    track_info: Dict
    spotify_track_id: Optional[str] = None
    status_message_id: int
    trace_id: str
    mode: str

class DispatchResponse(BaseModel):
    status: str
    message: str

# --- API Endpoints ---

@download_app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {"status": "healthy", "service": "Download Bot API - Dispatcher"}



def _select_queue(chat_id: int, trace_id: str) -> str | None:
    """Select a worker queue using consistent hashing over chat_id+trace_id.
    Returns None to use default queue if sharding is disabled.
    Controlled by env WORKER_SHARDS (int) and CELERY_QUEUE_PREFIX (str).
    """
    try:
        shards = int(os.getenv("WORKER_SHARDS", "0"))
    except Exception:
        shards = 0
    if shards <= 0:
        return None
    prefix = os.getenv("CELERY_QUEUE_PREFIX", "q_worker_")
    key = f"{chat_id}:{trace_id}".encode()
    h = int(hashlib.md5(key).hexdigest(), 16)
    idx = (h % shards) + 1
    return f"{prefix}{idx}"

def _dispatch_to_celery(request: DownloadRequest) -> DispatchResponse:
    """
    API endpoint for dispatching a download task based on the mode.
    (v6 - Mode-based dispatching)
    """
    logger.info(
        "Dispatching download",
        extra={
            "mode": request.mode,
            "query": request.track_info.get("query"),
            "chat_id": request.chat_id,
            "trace_id": request.trace_id,
        },
    )

    if request.mode == "track":
        queue = _select_queue(request.chat_id, request.trace_id)
        if EAGER:
            # Run synchronously for local testing
            full_download_workflow(
                chat_id=request.chat_id,
                track_info=request.track_info,
                spotify_track_id=request.spotify_track_id,
                status_message_id=request.status_message_id,
                trace_id=request.trace_id,
            )
        else:
            kwargs = dict(
                chat_id=request.chat_id,
                track_info=request.track_info,
                spotify_track_id=request.spotify_track_id,
                status_message_id=request.status_message_id,
                trace_id=request.trace_id,
            )
            if queue:
                full_download_workflow.apply_async(kwargs=kwargs, queue=queue)
            else:
                full_download_workflow.apply_async(kwargs=kwargs)
        return DispatchResponse(status="accepted", message="Full track download task has been accepted.")

    if request.mode == "album":
        queue = _select_queue(request.chat_id, request.trace_id)
        if EAGER:
            album_download_workflow(
                chat_id=request.chat_id,
                track_info=request.track_info,
                status_message_id=request.status_message_id,
                trace_id=request.trace_id,
            )
        else:
            kwargs = dict(
                chat_id=request.chat_id,
                track_info=request.track_info,
                status_message_id=request.status_message_id,
                trace_id=request.trace_id,
            )
            if queue:
                album_download_workflow.apply_async(kwargs=kwargs, queue=queue)
            else:
                album_download_workflow.apply_async(kwargs=kwargs)
        return DispatchResponse(status="accepted", message="Album download task has been accepted.")

    if request.mode == "playlist":
        queue = _select_queue(request.chat_id, request.trace_id)
        if EAGER:
            playlist_download_workflow(
                chat_id=request.chat_id,
                track_info=request.track_info,
                status_message_id=request.status_message_id,
                trace_id=request.trace_id,
            )
        else:
            kwargs = dict(
                chat_id=request.chat_id,
                track_info=request.track_info,
                status_message_id=request.status_message_id,
                trace_id=request.trace_id,
            )
            if queue:
                playlist_download_workflow.apply_async(kwargs=kwargs, queue=queue)
            else:
                playlist_download_workflow.apply_async(kwargs=kwargs)
        return DispatchResponse(status="accepted", message="Playlist download task has been accepted.")

    logger.warning(f"Invalid mode '{request.mode}' received.")
    raise HTTPException(status_code=400, detail=f"Invalid mode: {request.mode}")


@download_app.post("/download-new", response_model=DispatchResponse)
async def dispatch_download(request: DownloadRequest):
    """Unified endpoint that dispatches based on request.mode."""
    try:
        return _dispatch_to_celery(request)
    except Exception as e:
        logger.error(f"Failed to dispatch task to Celery: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error.")


# Backwards/forwards compatibility with callers expecting mode-specific endpoints
@download_app.post("/download-track", response_model=DispatchResponse)
async def dispatch_download_track(request: DownloadRequest):
    try:
        request.mode = "track"
        return _dispatch_to_celery(request)
    except Exception as e:
        logger.error(f"Failed to dispatch track task: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error.")


@download_app.post("/download-album", response_model=DispatchResponse)
async def dispatch_download_album(request: DownloadRequest):
    try:
        request.mode = "album"
        return _dispatch_to_celery(request)
    except Exception as e:
        logger.error(f"Failed to dispatch album task: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error.")


@download_app.post("/download-playlist", response_model=DispatchResponse)
async def dispatch_download_playlist(request: DownloadRequest):
    try:
        request.mode = "playlist"
        return _dispatch_to_celery(request)
    except Exception as e:
        logger.error(f"Failed to dispatch playlist task: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Internal server error.")

# The /send-archived endpoint has been removed as R2 fallback is disabled.


if __name__ == "__main__":
    print("To run the Download Bot API server, use a WSGI server like Gunicorn:")
    print("gunicorn -w 4 -k uvicorn.workers.UvicornWorker download_bot_system:download_app -b 0.0.0.0:8003")


