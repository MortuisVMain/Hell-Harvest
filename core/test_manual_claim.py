"""POST /api/claim: a given drop_id claims only that drop; a rejected claim is not marked as claimed."""
import asyncio
import json
from types import SimpleNamespace
from unittest import mock

import sentinel_service as s


def make_drop(drop_id, current, required, claim_result=True):
    drop = SimpleNamespace(id=drop_id, name=drop_id, current_minutes=current, required_minutes=required,
                           is_claimed=False, claim_id="c", claimed_calls=0)

    async def claim():
        drop.claimed_calls += 1
        return claim_result

    drop.claim = claim
    drop.generate_claim = mock.AsyncMock()
    drop.display = mock.Mock()
    return drop


def call(drops, drop_id):
    campaign = SimpleNamespace(timed_drops={d.id: d for d in drops})
    client = SimpleNamespace(inventory=[campaign], change_state=mock.Mock())
    owner = SimpleNamespace(twitch_client=client)

    async def body():
        return {"drop_id": drop_id} if drop_id is not None else {}

    resp = asyncio.run(s.SentinelSupervisor.handle_claim(owner, SimpleNamespace(json=body)))
    return json.loads(resp.text)


def test_given_drop_id_claims_only_that_drop():
    ready = make_drop("ready", 60, 60)
    target = make_drop("target", 10, 60)
    call([ready, target], "target")
    assert ready.claimed_calls == 0
    assert target.claimed_calls == 1


def test_without_drop_id_the_first_finished_drop_is_claimed():
    early = make_drop("early", 10, 60)
    ready = make_drop("ready", 60, 60)
    body = call([early, ready], None)
    assert early.claimed_calls == 0 and ready.claimed_calls == 1
    assert body["success"] is True


def test_rejected_claim_is_not_marked_claimed_and_reports_failure():
    drop = make_drop("d", 60, 60, claim_result=False)
    body = call([drop], "d")
    assert drop.is_claimed is False
    assert body["success"] is False
    assert body["message"]
