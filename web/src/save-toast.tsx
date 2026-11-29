import { createEffect, createSignal, onCleanup } from "solid-js";

export function SaveToast(props: { close: () => void }) {
  const [hovered, setHovered] = createSignal(false);
  const [held, setHeld] = createSignal(false);
  let remaining = 5000;
  createEffect(() => {
    if (hovered() || held()) return;
    const started = performance.now();
    const timer = window.setTimeout(props.close, remaining);
    onCleanup(() => { window.clearTimeout(timer); remaining = Math.max(0, remaining - (performance.now() - started)); });
  });
  return <div class="save-toast" role="status" onPointerEnter={() => setHovered(true)} onPointerLeave={() => setHovered(false)}>
    <button type="button" class="save-toast-toggle" aria-pressed={held()} title={held() ? "Resume timer" : "Pause timer"}
      onClick={() => setHeld(!held())}>File saved.<span>{held() ? "Paused" : ""}</span></button>
    <button type="button" class="save-toast-close" aria-label="Dismiss notification" onClick={props.close}>×</button>
  </div>;
}
