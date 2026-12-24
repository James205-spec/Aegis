"""Starts Ægis for the setup video (``node e2e/record_setup_video.mjs``).

Like a fresh install on a MacBook, but without network access: Ollama is simulated (``tests/ollama_fake``), the
hardware scan sees an Apple M3 Pro, and web searches get three fixed results. The recording therefore looks the same
on every machine and needs no API key.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MACBOOK = {"os": "macos", "os_version": "macOS 15.4", "machine": "arm64", "hostname": "MacBook-Pro",
           "cpu": "Apple M3 Pro", "chip": "M3 Pro", "cores": 12, "ram_gb": 36.0, "apple_silicon": True,
           "unified_memory": True, "gpu_cores": 18, "bandwidth_gbs": 150.0, "disk_free_gb": 412.0,
           "gpus": [{"name": "Apple M3 Pro (18 GPU-Kerne)", "vendor": "apple", "vram_gb": 24.1}]}

SEARCH_HITS = [
    {"title": "Sustainable packaging: what matters in 2027", "url": "https://packaging-weekly.example/trends-2027",
     "content": "Reusable systems and mono-materials are taking over. Retailers increasingly ask for proof of recyclability."},
    {"title": "Guide: recyclable shipping boxes", "url": "https://packaging-association.example/guide-shipping-boxes",
     "content": "Minimum requirements for material, adhesives and labelling of boxes used in e-commerce."},
    {"title": "Case study: switching to grass paper", "url": "https://smb-review.example/case/grass-paper",
     "content": "An online retailer reports on costs, delivery times and customer feedback after the switch."},
]

fixture = Path(tempfile.mkdtemp(prefix="aegis-hw-")) / "hw.json"
fixture.write_text(json.dumps(MACBOOK))
os.environ["AEGIS_HARDWARE_FIXTURE"] = str(fixture)
os.environ.setdefault("AEGIS_WINTER", "aus")  # the video looks the same all year round, also when recorded in December

from aegis import push  # noqa: E402
from aegis.app import create_app  # noqa: E402
from aegis.config import Config  # noqa: E402
from tests.ollama_fake import FakeOllama  # noqa: E402


def route_pi() -> None:
    """``AEGIS_VIDEO_ROUTE=name=http://127.0.0.1:port``: requests to the Pi's Tailscale name go to the local Pi server."""
    rule = os.environ.get("AEGIS_VIDEO_ROUTE", "")
    if "=" not in rule:
        return
    name, target = rule.split("=", 1)
    target_url = httpx.URL(target)

    def rewrite(request: httpx.Request) -> None:
        if request.url.host == name:
            request.url = request.url.copy_with(scheme=target_url.scheme, host=target_url.host, port=target_url.port)
            request.headers["host"] = f"{target_url.host}:{target_url.port}"

    sync_handle = httpx.HTTPTransport.handle_request
    async_handle = httpx.AsyncHTTPTransport.handle_async_request

    def handle(self, request):
        rewrite(request)
        return sync_handle(self, request)

    async def handle_async(self, request):
        rewrite(request)
        return await async_handle(self, request)

    httpx.HTTPTransport.handle_request = handle
    httpx.AsyncHTTPTransport.handle_async_request = handle_async


def main() -> None:
    route_pi()
    config = Config.from_env()
    app = create_app(config)
    core = app.state.core
    fake = FakeOllama({"llama3.2:3b": 2.0, "qwen3:8b": 5.2}, pull_delay=0.12)

    def internet(request: httpx.Request) -> httpx.Response:
        if push.allowed_endpoint(str(request.url)):
            return httpx.Response(201)
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"results": SEARCH_HITS})
        return httpx.Response(599, json={"error": "No internet in the recording"})

    fake.web = internet
    core.http_transport = fake.transport()
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


if __name__ == "__main__":
    main()
