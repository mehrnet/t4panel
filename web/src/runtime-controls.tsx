import { createSignal, Show } from "solid-js";
import { setBotLifecycle } from "./api";

export function RuntimeControls(props: {
  botId: string;
  state: string;
  refresh: () => void;
}) {
  const [busy, setBusy] = createSignal(false);
  const [message, setMessage] = createSignal("");

  async function change(action: "start" | "stop") {
    setBusy(true);
    setMessage("");
    const result = await setBotLifecycle(props.botId, action);
    setBusy(false);
    if (!result.ok) {
      setMessage(result.error === "session_moved_retry" ? "Your bot moved to another zone. Try again."
        : result.status === 0 || result.status >= 500 ? "The change could not be confirmed. Refresh and check before retrying."
        : result.status === 409 ? "The bot remains fenced while active work drains." : "Could not change bot state.");
      props.refresh();
      return;
    }
    setMessage(action === "stop" ? "Bot stopped. PHP, scheduled runs, and its public route are fenced; Telegram's webhook registration is unchanged." : "Bot started.");
    props.refresh();
  }

  return <div class="runtime-controls">
    <Show when={props.state === "running" || props.state === "unknown"}>
      <button type="button" disabled={busy()} onClick={() => void change("stop")}>Stop bot</button>
    </Show>
    <Show when={props.state === "stopped" || props.state === "unknown"}>
      <button type="button" disabled={busy()} onClick={() => void change("start")}>Start bot</button>
    </Show>
    <Show when={props.state === "starting" || props.state === "stopping"}>
      <p role="status">Bot is {props.state}; refresh health to check progress.</p>
    </Show>
    <Show when={message()}><p role="status">{message()}</p></Show>
  </div>;
}
