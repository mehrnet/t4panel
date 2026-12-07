import { rm } from "node:fs/promises";

async function stopBrowser(chrome) {
  if (!chrome.pid || chrome.exitCode !== null || chrome.signalCode !== null) return;
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("Browser did not exit after termination")), 5000);
    chrome.once("exit", () => { clearTimeout(timer); resolve(); });
    try {
      if (process.platform !== "win32" && chrome.pid) process.kill(-chrome.pid, "SIGKILL");
      else chrome.kill("SIGKILL");
    } catch (error) {
      if (error.code !== "ESRCH") { clearTimeout(timer); reject(error); }
    }
  });
}

export async function cleanupBrowser(chrome, server, profile) {
  try {
    await stopBrowser(chrome);
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
    await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  }
}
