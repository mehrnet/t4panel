const { parentPort, workerData } = require("node:worker_threads");
const { DatabaseSync } = require("node:sqlite");

(async () => {
  const { beginFence } = await import(workerData.module);
  const sqlite = new DatabaseSync(workerData.database);
  sqlite.exec("PRAGMA busy_timeout=5000");
  const db = { prepare: (sql) => ({ bind: (...params) => ({ first: async () => sqlite.prepare(sql).get(...params) ?? null }) }) };
  const barrier = new Int32Array(workerData.barrier);
  parentPort.postMessage({ ready: true });
  Atomics.wait(barrier, 0, 0, 10000);
  try {
    const result = await beginFence(db, "8863203143", "pizza", workerData.target, 1, workerData.id);
    parentPort.postMessage({ result });
  } finally { sqlite.close(); }
})().catch((error) => { parentPort.postMessage({ error: String(error) }); });
