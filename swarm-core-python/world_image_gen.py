"""World image generation — Doubao Seedream (火山引擎 Ark) client.

Generates top-down pixel-art map images from a world's mapDescription,
downloads them, and saves into the frontend public directory so the browser
can render them as the WorldViewPanel background via /world-maps/<worldId>.png.

API contract (verified against the live endpoint):
  POST {base_url}/images/generations
  Authorization: Bearer {api_key}
  body: {"model": "...", "prompt": "...", "size": "1024x1024"}
  → {"data": [{"url": "https://...", "size": "...", "output_format": "..."}], ...}
"""
from __future__ import annotations

import asyncio
import os
import urllib.request

from config import settings


def _maps_dir() -> str:
    d = settings.world_maps_dir
    os.makedirs(d, exist_ok=True)
    return d


def _public_url(world_id: str) -> str:
    """The browser-facing path the frontend should use as the map src."""
    return f"/world-maps/{world_id}.png"


async def generate_image(prompt: str, save_path: str, size: str = "1024x1024") -> bool:
    """Call the image model, download the returned URL, save to save_path.

    Returns True on success. Uses urllib (stdlib) to avoid an httpx dependency.
    """
    if not settings.image_gen_api_key:
        return False

    url = f"{settings.image_gen_base_url.rstrip('/')}/images/generations"
    import json as _json

    body = _json.dumps({
        "model": settings.image_gen_model,
        "prompt": prompt,
        "size": size,
    }).encode()

    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {settings.image_gen_api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    # Run the blocking HTTP call in a thread so we stay async-friendly.
    def _do_request() -> str:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.read().decode("utf-8", errors="replace")

    try:
        raw = await asyncio.to_thread(_do_request)
        data = _json.loads(raw)
        items = data.get("data") or []
        if not items or not items[0].get("url"):
            return False
        image_url = items[0]["url"]
    except Exception as e:
        print(f"[world_image_gen] generation request failed: {e}")
        return False

    # Download the image bytes.
    try:
        def _download() -> bytes:
            with urllib.request.urlopen(image_url, timeout=180) as resp:
                return resp.read()

        img_bytes = await asyncio.to_thread(_download)
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        with open(save_path, "wb") as f:
            f.write(img_bytes)
        return True
    except Exception as e:
        print(f"[world_image_gen] image download failed: {e}")
        return False


async def generate_world_map(world_id: str, map_description: str, extra_style: str = "") -> str | None:
    """Generate a top-down map for a world. Returns the public URL path or None.

    The prompt enforces a top-down, no-people game-map look so the result works
    as a WorldViewPanel background that characters overlay on top of.
    """
    prompt = (
        f"{map_description}. Top-down overhead view, 2D pixel art game map, "
        f"flat tilemap layout, no people, no characters, no text, no UI. "
        f"{extra_style}".strip()
    )
    save_path = os.path.join(_maps_dir(), f"{world_id}.png")
    ok = await generate_image(prompt, save_path)
    if ok:
        return _public_url(world_id)
    return None
