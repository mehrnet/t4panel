import { createEffect, createResource, createSignal, createUniqueId, on, onCleanup, Show, type JSX } from "solid-js";
import { zoneRead, type Result } from "./api";
import { Icon } from "./icon";
import { Link } from "./navigation";
import { Status } from "./status";
import "./explorer.css";

export function createRead<T extends object>(
  view: "files" | "database",
  source: () => string | false,
  onExpired: () => void,
  fetcher?: (key: string, signal: AbortSignal) => Promise<Result<T>>,
) {
  let controller: AbortController | undefined;
  onCleanup(() => controller?.abort());
  createEffect(() => {
    if (source() === false) controller?.abort();
  });
  const [result, { refetch }] = createResource(source, async (key) => {
    controller?.abort();
    controller = new AbortController();
    const signal = controller.signal;
    const response = fetcher ? await fetcher(key, signal) : await zoneRead<T>(view,
      view === "files" && key !== "" ? key : null, view === "database" ? "?" + key : "", signal);
    if (!signal.aborted && !response.ok && response.status === 401) onExpired();
    return response;
  });
  return { result, retry: () => void refetch() };
}

function failure(status: number) {
  switch (status) {
    case 400: return "The requested selection is invalid.";
    case 404: return "The bot or requested item is no longer accessible.";
    case 422: return "This table does not support row browsing.";
    default: return "The workspace read could not be completed.";
  }
}

export function ReadResult<T extends object>(props: {
  read: ReturnType<typeof createRead<T>>;
  label: string;
  valid: (data: T) => boolean;
  children: (data: T) => JSX.Element;
}) {
  const data = () => {
    const response = props.read.result();
    return response?.ok && response.data && typeof response.data === "object" && props.valid(response.data)
      ? response.data : undefined;
  };
  return <Show when={!props.read.result.loading} fallback={<Status title={`Loading ${props.label}…`} loading />}>
    <Show when={data()} keyed fallback={
      <Status error title={`Could not load ${props.label}`} detail={failure(status())} action={props.read.retry} />
    }>{props.children}</Show>
  </Show>;

  function status() {
    const response = props.read.result();
    return response && !response.ok ? response.status : 0;
  }
}

export function Explorer(props: {
  title: string;
  icon: "files" | "database";
  selection: string | null;
  searchLabel: string;
  searchHint?: string;
  search: string;
  onSearch: (value: string) => void;
  sidebar: JSX.Element;
  actions?: JSX.Element;
  footer?: JSX.Element;
  children: JSX.Element;
}) {
  const id = createUniqueId();
  const [open, setOpen] = createSignal(props.selection === null);
  let toggle!: HTMLButtonElement;
  let main!: HTMLDivElement;
  createEffect(on(() => props.selection, (selection) => {
    if (selection === null || !open() || toggle.getClientRects().length === 0) return;
    setOpen(false);
    main.focus({ preventScroll: true });
    main.scrollIntoView({ block: "nearest" });
  }, { defer: true }));
  return <div class="panel explorer" classList={{ "explorer-open": open(), "database-explorer": props.icon === "database" }}>
    <button type="button" class="explorer-toggle" ref={toggle} aria-expanded={open()} aria-controls={id}
      onClick={() => setOpen(!open())}>
      <Icon name={props.icon} /><span>{props.title}</span><Icon name="chevron" />
    </button>
    <aside id={id} class="explorer-sidebar" aria-label={props.title}>
      <ExplorerSearch id={id} title={props.title} icon={props.icon} searchLabel={props.searchLabel}
        searchHint={props.searchHint} search={props.search} onSearch={props.onSearch} actions={props.actions} />
      <div class="explorer-list">{props.sidebar}</div>
      {props.footer}
    </aside>
    <div class="explorer-main" ref={main} tabindex="-1" aria-label={props.selection ?? undefined}>{props.children}</div>
  </div>;
}

function ExplorerSearch(props: {
  id: string; title: string; icon: "files" | "database"; searchLabel: string;
  searchHint?: string; search: string; onSearch: (value: string) => void;
  actions?: JSX.Element;
}) {
  const [searchOpen, setSearchOpen] = createSignal(false);
  let searchButton!: HTMLButtonElement;
  return <div class="explorer-tools">
    <div class="explorer-tools-row">
      <Show when={searchOpen()} fallback={<h2><Icon name={props.icon} />{props.title}</h2>}>
        <input id={props.id + "-search"} class="explorer-search" type="search" aria-label={props.searchLabel}
          placeholder={props.searchLabel} title={props.searchHint}
          ref={(input) => queueMicrotask(() => input.focus())}
          value={props.search} onInput={(event) => props.onSearch(event.currentTarget.value)}
          onKeyDown={(event) => {
            if (event.key !== "Escape") return;
            props.onSearch("");
            setSearchOpen(false);
            searchButton.focus();
          }} />
      </Show>
      <button class="explorer-search-button" type="button" ref={searchButton}
        aria-label={props.searchLabel} title={props.searchLabel} aria-expanded={searchOpen()}
        aria-controls={searchOpen() ? props.id + "-search" : undefined} onClick={() => {
          if (searchOpen()) props.onSearch("");
          setSearchOpen(!searchOpen());
        }}><Icon name="search" /></button>
      {props.actions}
    </div>
  </div>;
}

export function ExplorerEmpty(props: { icon: "file" | "table"; title: string; detail: string }) {
  return <div class="explorer-empty">
    <Icon name={props.icon} /><h2>{props.title}</h2><p>{props.detail}</p>
  </div>;
}

export function PageLinks(props: {
  label: string;
  offset: number;
  nextOffset: number | null;
  size: number;
  total?: number;
  href: (offset: number) => string;
}) {
  const page = () => Math.floor(props.offset / props.size) + 1;
  const total = () => props.total === undefined ? undefined : Math.max(1, Math.ceil(props.total / props.size));
  return <nav class="pagination explorer-pagination" aria-label={props.label}>
    <Show when={props.offset > 0} fallback={<button type="button" aria-label="Previous page" disabled>‹</button>}>
      <Link href={props.href(Math.max(0, props.offset - props.size))} label="Previous page">‹</Link>
    </Show>
    <span aria-label={`Page ${page()}${total() === undefined ? "" : " of " + total()}`}>{page()}{total() === undefined ? "" : "/" + total()}</span>
    <Show when={props.nextOffset !== null} fallback={<button type="button" aria-label="Next page" disabled>›</button>}>
      <Link href={props.href(props.nextOffset ?? 0)} label="Next page">›</Link>
    </Show>
  </nav>;
}
