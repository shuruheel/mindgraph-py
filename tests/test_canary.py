"""Zero-leak 5-step synthetic canary for live MindGraph Cloud endpoints.

Verifies the core customer wire path against a dedicated canary org and
guarantees cleanup in `finally`:
  1. GET /health
  2. memory.remember() with unique custom_id
  3. memory.list() + memory.context() read-back
  4. memory.remember() idempotent upsert on same custom_id
  5. memory.forget() cleanup + absence check

Gated on MINDGRAPH_CANARY=1 and API_KEY (or MINDGRAPH_API_KEY).
"""
import os
import secrets
import time

import pytest

from mindgraph import MindGraph

API_KEY = os.environ.get("API_KEY") or os.environ.get("MINDGRAPH_API_KEY") or ""
BASE_URL = os.environ.get("MINDGRAPH_BASE_URL") or os.environ.get("BASE_URL") or "https://api.mindgraph.cloud"
CANARY_ENABLED = os.environ.get("MINDGRAPH_CANARY") == "1" and bool(API_KEY)


@pytest.mark.skipif(not CANARY_ENABLED, reason="live canary disabled (set MINDGRAPH_CANARY=1 and API_KEY)")
def test_five_step_zero_leak_canary():
    run_id = f"{int(time.time())}-{secrets.token_hex(3)}"
    custom_id = f"canary-py-{run_id}"
    with MindGraph(base_url=BASE_URL, api_key=API_KEY, max_retries=1) as client:
        assert client.health()["status"] == "ok"
        memory = client.memory(space_uid="space:sdk-canary")
        saved_uid = ""
        try:
            saved = memory.remember(f"canary marker {run_id}", custom_id=custom_id)
            assert saved["uid"]
            saved_uid = saved["uid"]

            listed = memory.list()["items"]
            assert saved["uid"] in [item["uid"] for item in listed]

            context = memory.context(
                query=f"canary marker {run_id}",
                article_limit=0,
                chunk_limit=0,
                ontology={"mode": "off"},
                format="text",
                max_tokens=1000,
            )
            assert context["budget"]["used"] <= 1000

            upserted = memory.remember(f"canary marker updated {run_id}", custom_id=custom_id)
            assert upserted["uid"] == saved["uid"]
        finally:
            try:
                memory.forget(custom_id=custom_id)
            except Exception:
                pass

        after = memory.list()["items"]
        assert saved_uid not in [item["uid"] for item in after]
