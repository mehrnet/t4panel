import { createEffect, createSignal, For, Match, onCleanup, Show, Switch } from "solid-js";
import { render } from "solid-js/web";
import { accounts, currentSession, refreshSession, removeAccount, selectAccount } from "./api";
import { Icon } from "./icon";
import { Link, navigate, routes, useLocation, views, workspaceRoute, workspaceUrl, type WorkspaceView } from "./navigation";
import { SignIn } from "./status";
import { ReadView } from "./workspace";
import "./style.css";

function WorkspaceNav(props: { botId: string; view: WorkspaceView; mobile?: boolean }) {
  return <nav class={props.mobile ? "bottom-nav" : "desktop-nav"} aria-label="Workspace">
    <For each={Object.keys(routes) as WorkspaceView[]}>{(key) =>
      <Link href={workspaceUrl(key, props.botId)} current={key === props.view}>
        <Icon name={key} /><span>{views[key]}</span>
      </Link>
    }</For>
  </nav>;
}

type AccountActions = { switchTo: (botId: string) => void; add: () => void; signOut: () => void };

function Accounts(props: { actions: AccountActions }) {
  let menu!: HTMLDetailsElement;
  const choose = (action: () => void) => { menu.open = false; action(); };
  return <details class="account-menu top-label" ref={menu}
    onKeyDown={(event) => { if (event.key === "Escape") { menu.open = false; menu.querySelector("summary")?.focus(); } }}>
    <summary aria-label="Bot accounts"><Icon name="bot" />
      <span>{currentSession()?.username ? "@" + currentSession()?.username : currentSession()?.botId}</span>
      <Icon name="chevron" />
    </summary>
    <div class="account-options">
      <For each={accounts()}>{(entry) =>
        <button type="button" aria-current={entry.botId === currentSession()?.botId ? "true" : undefined}
          onClick={() => choose(() => props.actions.switchTo(entry.botId))}>
          <span>{entry.username ? "@" + entry.username : entry.botId}</span>
          <Show when={entry.username}><small>{entry.botId}</small></Show>
        </button>
      }</For>
      <button type="button" onClick={() => choose(props.actions.add)}>Add account</button>
      <button type="button" onClick={() => choose(props.actions.signOut)}>Sign out of this account</button>
    </div>
  </details>;
}

function Header(props: { botId?: string; view?: WorkspaceView; actions?: AccountActions }) {
  return <><Show when={import.meta.env.VITE_T4PANEL_PREVIEW === "1"}>
    <div class="preview-notice" role="status">Read-only preview: this is a copy of the bot; the original is still running.</div>
  </Show><header class="top"><div class="top-inner">
    <span class="brand"><span class="mark"><Icon name="terminal" /></span>t4panel</span>
    <Show when={props.botId}>{(bot) =>
      <WorkspaceNav botId={bot()} view={props.view ?? "overview"} />
    }</Show>
    <Show when={props.actions} fallback={<span class="top-label">Owner workspace</span>}>
      <Accounts actions={props.actions!} />
    </Show>
  </div></header></>;
}

function Workspace(props: { botId: string; onExpired: () => void; actions: AccountActions }) {
  const location = useLocation();
  const route = () => workspaceRoute(location(), props.botId);
  const view = () => route().view;
  createEffect(() => navigate(route().href, true));
  const bot = () => props.botId;
  const path = () => view() === "files" ? location().searchParams.get("path") : null;
  const table = () => view() === "database" ? location().searchParams.get("table") : null;
  const offset = () => {
    const value = Number(location().searchParams.get("offset"));
    return view() === "database" && Number.isInteger(value) && value >= 0 && value <= 10_000 ? value : 0;
  };

  return <>
    <Header botId={bot()} view={view()} actions={props.actions} />
    <main id="workspace" class="workspace" classList={{ "workspace-explorer": view() !== "overview" }}>
      <Show keyed when={view()}>
        {(activeView) => <ReadView botId={bot()} view={activeView} path={path()} table={table()} offset={offset()}
          onExpired={props.onExpired} />}
      </Show>
    </main>
    <WorkspaceNav botId={bot()} view={view()} mobile />
  </>;
}

function App() {
  const [expired, setExpired] = createSignal(false);
  const [adding, setAdding] = createSignal(false);
  const botId = () => currentSession()?.botId;
  function leave(bot: string, timedOut: boolean) {
    const active = botId() === bot;
    removeAccount(bot);
    if (active) {
      setExpired(timedOut);
      const next = botId();
      if (next) navigate(workspaceUrl("overview", next));
    }
  }
  const timer = window.setInterval(() => {
    for (const entry of accounts()) {
      if (entry.expiresAt - Date.now() > 5 * 60_000) continue;
      void refreshSession(entry).then((result) => {
        if (!result.ok && result.status === 401 && accounts().includes(entry)) leave(entry.botId, true);
      });
    }
  }, 30_000);
  onCleanup(() => window.clearInterval(timer));

  const actions: AccountActions = {
    switchTo(bot) {
      selectAccount(bot);
      navigate(workspaceUrl("overview", bot));
    },
    add: () => setAdding(true),
    signOut() { const bot = botId(); if (bot) leave(bot, false); },
  };
  return <Switch>
    <Match when={!botId() || adding()}>
      <Header />
      <SignIn expired={expired()} onCancel={botId() ? () => setAdding(false) : undefined}
        onSignedIn={() => { setExpired(false); setAdding(false); }} />
    </Match>
    <Match when={botId()} keyed>{(bot) =>
      <Workspace botId={bot} onExpired={() => leave(bot, true)} actions={actions} />
    }</Match>
  </Switch>;
}

const root = document.getElementById("app");
if (!root) throw new Error("Missing app element");
render(() => <App />, root);
