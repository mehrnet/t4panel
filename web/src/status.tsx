import { createSignal, Show } from "solid-js";
import { Icon } from "./icon";
import { signIn } from "./api";

export function Status(props: { title: string; detail?: string; action?: () => void; actionLabel?: string; loading?: boolean; error?: boolean }) {
  return <section class="status" classList={{ panel: !props.loading }}>
    <div class="status-message" role="status">
      <Show when={props.loading}><span class="spinner" aria-hidden="true" /></Show>
      <Show when={props.error}><Icon name="alert" /></Show>
      <div><h2>{props.title}</h2><Show when={props.detail}><p>{props.detail}</p></Show></div>
    </div>
    <Show when={props.action}>
      <button type="button" onClick={() => props.action?.()}>{props.actionLabel ?? "Retry"}</button>
    </Show>
  </section>;
}

export function SignIn(props: { expired: boolean; onSignedIn: () => void; onCancel?: () => void }) {
  const [pending, setPending] = createSignal(false);
  const [error, setError] = createSignal("");
  let bot!: HTMLInputElement;
  let input!: HTMLInputElement;
  async function submit(event: SubmitEvent) {
    event.preventDefault();
    const username = bot.value.trim();
    const password = input.value;
    if (!/^[1-9][0-9]{0,19}$/.test(username) || !/^[a-f0-9]{64}$/.test(password) || pending()) return;
    setError("");
    setPending(true);
    const result = await signIn(username, password);
    setPending(false);
    if (result.ok) {
      input.value = "";
      props.onSignedIn();
    } else if (result.status === 401) {
      input.value = "";
      setError("The bot ID or password is incorrect.");
      input.focus();
    } else if (result.error === "zone_unavailable") {
      setError("Your bot’s zone is unavailable. Contact your hosting operator.");
    } else {
      setError("Sign-in is unavailable. Try again.");
    }
  }

  return <main class="center">
    <form class="panel signin" onSubmit={submit}>
      <span class="mark signin-mark"><Icon name="lock" /></span>
      <h1>Sign in</h1>
      <p>{props.expired ? "Your session expired. Sign in again."
        : "Sign in with your bot ID and password."}</p>
      <label for="bot-id">Bot ID</label>
      <input ref={bot} id="bot-id" required inputmode="numeric" pattern="[1-9][0-9]{0,19}"
        autocomplete="username" readOnly={pending()} />
      <label for="password">Password</label>
      <input ref={input} id="password" type="password" required autocomplete="current-password" minlength={64} maxlength={64} pattern="[a-f0-9]{64}" spellcheck={false} readOnly={pending()} />
      <Show when={error()}><p class="error" role="alert">{error()}</p></Show>
      <button type="submit" class="primary" disabled={pending()}>{pending() ? "Signing in…" : "Sign in"}</button>
      <Show when={props.onCancel}><button type="button" disabled={pending()} onClick={() => props.onCancel?.()}>Cancel</button></Show>
    </form>
  </main>;
}
