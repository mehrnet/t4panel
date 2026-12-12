import { Show } from "solid-js";
import { trackedWriteCapacity } from "./tracked-write-capacity-state";

type Props = { botId: string; availability: () => string };

export function TrackedWriteCapacity(props: Props) {
  const { snapshot, checking, unavailable, refresh } = trackedWriteCapacity(() => props.botId, props.availability);
  const near = () => { const value = snapshot(); return !!value && value.count * 5 >= value.limit * 4; };
  const title = () => unavailable() ? "Write history could not be refreshed. Click to retry."
    : near() ? "Write history is near or at its limit. New tracked writes stop at the limit; contact your administrator. Click to refresh."
    : "Saved tracked write operations from the last check. Click to refresh.";
  const full = () => { const value = snapshot(); return !!value && value.count === value.limit; };
  const prefix = () => unavailable() ? "History unavailable" : full() ? "History full" : near() ? "History near limit" : "History";
  const short = () => unavailable() ? "Unavailable" : full() ? "Full" : near() ? "Near" : "";
  const count = () => snapshot() && !unavailable() ? `${snapshot()!.count} / ${snapshot()!.limit}` : "";
  return <Show when={props.availability() === "available" && (snapshot() || unavailable())}>
    <button class="database-write-capacity" classList={{ "is-near": near(), "is-unavailable": unavailable() }}
      type="button" aria-label={`${prefix()} ${count()}`.trim()} title={title()} disabled={checking()} onClick={() => void refresh()}>
      <span class="database-capacity-long" aria-hidden="true">{prefix()}</span>
      <span class="database-capacity-short" aria-hidden="true">{short()}</span>
      <Show when={count()}><span aria-hidden="true">{count()}</span></Show>
    </button>
  </Show>;
}
