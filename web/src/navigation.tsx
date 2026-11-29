import { createSignal, onCleanup, type JSX } from "solid-js";
import { routes, type WorkspaceView } from "../../contracts/src/workspace";

export { routes, type WorkspaceView };

export const views = {
  overview: "Overview",
  files: "Files",
  database: "Database",
} satisfies Record<WorkspaceView, string>;

export function workspaceUrl(view: WorkspaceView, botId: string, extra?: Record<string, string>) {
  const query = new URLSearchParams(extra);
  return `/${botId}${routes[view].slice(routes.overview.length)}${query.size ? "?" + query : ""}`;
}

export function workspaceRoute(url: URL, botId: string) {
  const keys = Object.keys(routes) as WorkspaceView[];
  const pathname = url.pathname.replace(/\/$/, "");
  const view = keys.find((key) => workspaceUrl(key, botId) === pathname)
    ?? keys.find((key) => routes[key] === pathname && url.searchParams.get("botId") === botId);
  const params = new URLSearchParams(view ? url.search : "");
  params.delete("botId");
  return { view: view ?? "overview", href: workspaceUrl(view ?? "overview", botId, Object.fromEntries(params)) };
}

export function useLocation() {
  const [location, setLocation] = createSignal(new URL(window.location.href));
  const sync = () => setLocation(new URL(window.location.href));
  window.addEventListener("popstate", sync);
  onCleanup(() => window.removeEventListener("popstate", sync));
  return location;
}

export function navigate(href: string, replace = false) {
  if (href === window.location.pathname + window.location.search) return;
  if (replace) window.history.replaceState(null, "", href);
  else window.history.pushState(null, "", href);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function Link(props: { href: string; current?: boolean; label?: string; children: JSX.Element }) {
  return <a href={props.href} aria-label={props.label} aria-current={props.current ? "page" : undefined} onClick={(event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey
      || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(props.href);
  }}>{props.children}</a>;
}
