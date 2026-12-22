# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Read the worker's published trajectory through an independent Ops application."""

import argparse
import json
from unittest.mock import patch

from fakeredis import FakeRedis
from fastapi.testclient import TestClient

from permission.identity.downstream import IDENTITY_HEADER, sign_identity
from infrastructure.rdb.client import db_client
from ops.api.application import app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--conversation", required=True)
    parser.add_argument("--trajectory", required=True)
    args = parser.parse_args()

    identity = {"kind": "session", "user_id": "admin", "tenant_id": "tenant", "user_roles": ["OPS"]}
    owner = {**identity, "user_id": "owner", "user_roles": ["USER"]}
    base = f"/trajectory/conversations/{args.conversation}"
    redis = FakeRedis(decode_responses=True)

    def signed_get(client, path, actor=identity, **params):
        request = client.build_request("GET", path, params=params)
        request.headers[IDENTITY_HEADER] = sign_identity(actor, "ops", "GET", path, request.url.query)
        return client.send(request)

    def data(response):
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private,no-store"
        return response.json()["data"]

    try:
        with (
            patch("ops.services.trajectory.redis_cache.Redis.from_url", return_value=redis),
            TestClient(app) as client,
        ):
            assert client.get("/health/ready").json() == {"status": "ready"}
            detail = data(signed_get(client, base, include="messages"))
            assert detail["trace_id"] == detail["conversation_id"] == args.conversation
            execution, = detail["executions"]
            assert execution["trajectory_id"] == args.trajectory
            assert execution["availability"] == "available" and execution["business_status"] == "completed"
            source, answer = detail["messages"]
            assert (source["role"], answer["role"]) == ("user", "assistant")
            assert answer["preview"] == "committed-answer"
            assert execution["source_message_id"] == source["message_id"]
            assert data(signed_get(client, f"{base}/contents/{answer['content_id']}"))["text"] == answer["preview"]

            snapshot = data(signed_get(client, base + "/snapshot", trajectory_id=args.trajectory))
            assert snapshot["coverage"]["complete"]
            outputs = {node["output"]["text"] or "" for node in snapshot["nodes"] if node["kind"] == "model"}
            assert any("archived-failed-partial" in body for body in outputs)
            assert any("committed-answer" in body for body in outputs)
            assert signed_get(client, base, actor=owner).status_code == 403

        assert not app.state.ready
        assert app.state.thread_manager.snapshot().active_count == 0
    finally:
        redis.close()
        db_client.engine.dispose()
    print(json.dumps({"source_message_id": source["message_id"], "answer_message_id": answer["message_id"],
                      "active_workers": 0}), flush=True)


if __name__ == "__main__":
    main()
