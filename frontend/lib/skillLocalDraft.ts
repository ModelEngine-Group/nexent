// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

export interface SkillDraftRecord<T> {
  draftId: string;
  name: string;
  savedAt: string;
  data: T;
}

const store = "drafts";
let opening: Promise<IDBDatabase> | undefined;

function openDatabase() {
  if (!opening) {
    opening = new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open("nexent-skill-drafts", 1);
      request.onupgradeneeded = () => request.result.createObjectStore(store);
      request.onerror = () => reject(request.error);
      request.onsuccess = () => {
        const db = request.result;
        db.onversionchange = () => {
          db.close();
          opening = undefined;
        };
        resolve(db);
      };
    });
    opening.catch(() => {
      opening = undefined;
    });
  }
  return opening;
}

// Resolve only after the transaction commits, including quota checks.
async function transact<T>(
  mode: IDBTransactionMode,
  run: (table: IDBObjectStore) => IDBRequest<T>
) {
  const db = await openDatabase();
  return new Promise<T>((resolve, reject) => {
    const tx = db.transaction(store, mode);
    const request = run(tx.objectStore(store));
    tx.oncomplete = () => resolve(request.result);
    tx.onabort = () => reject(tx.error);
  });
}

export const skillLocalDraft = {
  read: <T>(key: string): Promise<SkillDraftRecord<T> | undefined> =>
    transact("readonly", (table) => table.get(key)),
  put: <T>(key: string, value: SkillDraftRecord<T>) =>
    transact("readwrite", (table) => table.put(value, key)),
  remove: (key: string) => transact("readwrite", (table) => table.delete(key)),
};

export function skillDraftKey(
  user: { tenantId?: unknown; id?: unknown } | null | undefined,
  kind: string,
  id?: number
) {
  if (user?.tenantId == null || user.id == null) return null;
  return JSON.stringify([user.tenantId, user.id, kind, id]);
}
