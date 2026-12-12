import { createSignal } from "solid-js";
import { accounts, freshSession, sessionFollows, zoneRequest, type Result, type ZoneSession } from "./api";
import { attemptNavigation } from "./navigation";

export async function revokeSessions(botId: string): Promise<{
  result: Result<{ ok: true }>;
  session?: ZoneSession;
}> {
  const current = await freshSession(botId);
  if (!current.ok) return { result: current };
  const session = current.data;
  const result = await zoneRequest<{ ok: true }>(session, session.zoneEndpoint + "/v1/session/revoke", {
    method: "POST", headers: { Authorization: "Bearer " + session.accessToken },
    signal: AbortSignal.timeout(8000),
  });
  if (result.ok && (!result.data || result.data.ok !== true)) return { result: { ok: false, status: 502 }, session };
  return { result, session };
}

export function createSessionRevocation(currentBot: () => string | undefined, leave: (bot: string, expired: boolean) => void) {
  const [notice, setNotice] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  function signOutAll() {
    const bot = currentBot();
    if (!bot || busy()) return;
    attemptNavigation(() => {
      if (!window.confirm("Sign out all sessions for this bot, including this one?")) return;
      setBusy(true); setNotice("");
      void revokeSessions(bot).then(({ result, session }) => {
        if (result.ok) {
          setNotice("All sessions were signed out. You can sign in again shortly.");
          if (session && sessionFollows(session, accounts().find((entry) => entry.botId === bot) ?? null)) leave(bot, true);
        } else if (result.status === 404 || result.status === 405 || result.status === 501) {
          setNotice("Signing out all sessions is unavailable on this zone.");
        } else {
          setNotice("The sign-out could not be confirmed and may have completed. Sign in again if needed.");
        }
      }).finally(() => setBusy(false));
    });
  }
  return { notice, dismiss: () => setNotice(""), signOutAll };
}
