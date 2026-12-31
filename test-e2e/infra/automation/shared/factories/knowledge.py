# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Reconcile partial KB creation using exact, batch-unique ownership only."""
import asyncio
import re
import time

from shared.asset_registry import register_asset
from shared.http import client,assert_status,MODEL_TIMEOUT


async def process_owned_document(api, index, uploaded):
    """Correlate admission with the durable task and its public lifecycle."""
    from shared.postgres import postgres_scalar

    file_id = uploaded["record"]["file_id"]
    if not re.fullmatch(r"[a-f0-9]{32}", file_id) or not re.fullmatch(r"[A-Za-z0-9_.-]+", index):
        raise ValueError("Invalid owned file identity")
    spec = {
        "file_id": file_id, "path_or_url": uploaded["object_name"],
        "filename": uploaded["payload"]["uploaded_filenames"][0],
    }
    created = await api.post("/file/process", json={
        "files": [spec], "index_name": index, "destination": "minio", "chunking_strategy": "basic",
    })
    assert_status(created, 201)
    task_id = created.json()["process_tasks"]["task_id"]
    assert task_id
    # A fast worker may already have replaced latest_task_id with the forwarding job.
    persisted = await asyncio.to_thread(
        postgres_scalar,
        "SELECT process_task_id FROM nexent.knowledge_file_lifecycle_t "
        f"WHERE file_id='{file_id}' AND index_name='{index}' AND delete_flag='N'",
    )
    assert persisted == task_id
    deadline = time.monotonic() + 330
    while True:
        listing = await api.get(f"/indices/{index}/files")
        assert_status(listing, 200)
        body = listing.json()
        assert body["status"] == "success"
        matches = [item for item in body["files"] if item.get("file_id") == file_id]
        assert len(matches) == 1
        item = matches[0]
        assert item["path_or_url"] == spec["path_or_url"]
        assert item["latest_task_id"]
        if item["status"] == "COMPLETED":
            assert not item.get("error_code")
            return task_id
        assert item["status"] in {
            "WAIT_FOR_PROCESSING", "PROCESSING", "WAIT_FOR_FORWARDING", "FORWARDING",
        }, (item["status"], item.get("error_code"))
        assert time.monotonic() < deadline, f"Task {task_id} stalled in {item['status']}"
        await asyncio.sleep(2)


async def confirm_file_deletion(response, index_name, file_id, *, timeout=120):
    """A pending file disappears from the UI before the durable deletion completes."""
    from shared.postgres import postgres_scalar

    assert_status(response, 200)
    result = response.json()
    assert result.get("scope") == "full"
    if not result.get("deletion_pending"):
        assert result.get("status") == "success" and result.get("lifecycle_deleted") is True
        return
    assert result.get("status") == "pending" and result.get("lifecycle_status") == "DELETE_REQUESTED"
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", index_name) or not re.fullmatch(r"[a-f0-9]{32}", file_id):
        raise ValueError("Invalid owned file identity")
    sql = (
        "SELECT status || '/' || stage FROM nexent.knowledge_file_lifecycle_t "
        f"WHERE file_id='{file_id}' AND index_name='{index_name}'"
    )
    deadline = time.monotonic() + timeout
    while True:
        state = await asyncio.to_thread(postgres_scalar, sql)
        if state == "DELETED/DELETE_DONE":
            return
        if time.monotonic() >= deadline:
            raise AssertionError(f"Owned file deletion did not complete: {file_id}, last state={state}")
        await asyncio.sleep(1)


async def cleanup_registered_knowledge_files(identity,index_name):
    """Remove only this batch's registered files in this exact owned index."""
    from shared.asset_registry import all_registered_assets,mark_asset_state
    for key,entry in all_registered_assets().get('knowledge_files',{}).items():
        cleanup=entry.get('cleanup') or {}
        if entry.get('source')!='dynamic' or entry.get('state')=='DELETED':continue
        if str(cleanup.get('path','')).split('?',1)[0]!=f'/indices/{index_name}/documents':continue
        if cleanup.get('identity')!=identity.id:
            raise RuntimeError('knowledge file cleanup identity mismatch')
        async with client('config',token=identity.access_token) as api:
            removed=await api.delete(cleanup['path'])
        assert_status(removed,(200,404))
        if removed.status_code == 200 and removed.json().get('deletion_pending'):
            await confirm_file_deletion(removed, index_name, key)
        mark_asset_state('knowledge_files',key,'DELETED')


async def create_kb_chunk(identity,index_name,content,*,title,filename,path_or_url=None):
    payload={'content':content,'title':title,'filename':filename}
    if path_or_url is not None:payload['path_or_url']=path_or_url
    async with client('config',token=identity.access_token,timeout=MODEL_TIMEOUT) as api:
        response=await api.post(f'/indices/{index_name}/chunk',json=payload)
    assert_status(response,200)
    chunk_id=response.json().get('chunk_id')
    if not chunk_id:raise AssertionError('manual chunk creation omitted chunk_id')
    return str(chunk_id)


def register_partial_knowledge(identity, name, *, owner, role):
    # The API can insert its DB record before ES rejects creation. Do not parse
    # arbitrary error strings as IDs or enumerate unrelated tenant resources.
    from shared.factories.sharing import product_db
    product_db()
    from infrastructure.rdb.client import get_db_session
    from management.db.models import KnowledgeRecord
    from sqlalchemy import select
    with get_db_session() as session:
        records=session.execute(select(KnowledgeRecord).where(
            KnowledgeRecord.knowledge_name==name,
            KnowledgeRecord.tenant_id==str(identity.tenant_id),
            KnowledgeRecord.created_by==str(identity.user_id),
            KnowledgeRecord.delete_flag=='N',
        )).scalars().all()
        indices=[r.index_name for r in records]
    if len(indices)>1:
        raise RuntimeError('ambiguous partial KB ownership; refusing cleanup')
    for index in indices:
        register_asset('knowledge',role+'_partial_index',index,owner_case_id=owner,state='FAILED',cleanup={
            'service':'config','identity':identity.id,'method':'DELETE',
            'path':f'/indices/{index}','allowed_statuses':[200,404]})
    return indices
