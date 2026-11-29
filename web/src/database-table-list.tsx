import { For, Show } from "solid-js";
import { Icon } from "./icon";
import { Link } from "./navigation";

function RowCount(props: { count?: number }) {
  return <Show when={props.count !== undefined}>
    <span class="explorer-meta" title="Rows">{props.count?.toLocaleString()}</span>
  </Show>;
}

export function TableLinks(props: {
  tables: string[];
  counts?: Record<string, number>;
  table: string | null;
  search: string;
  href: (name: string) => string;
  pageOnly: boolean;
}) {
  const query = () => props.search.trim().toLowerCase();
  const matches = () => props.pageOnly ? props.tables.filter((name) => name.toLowerCase().includes(query())) : props.tables;
  return <>
    <Show when={query() && props.pageOnly}><p class="empty">Search is limited to this page until the zone agent is updated.</p></Show>
    <Show when={props.table !== null && !matches().includes(props.table)}>
      <ul class="explorer-items explorer-selection">
        <li><Link href={props.href(props.table ?? "")} current>
          <Icon name="table" /><span title={props.table ?? ""}>{props.table}</span><RowCount count={props.counts?.[props.table ?? ""]} />
        </Link></li>
      </ul>
    </Show>
    <Show when={matches().length} fallback={
      <p class="empty">{query() ? props.pageOnly ? "No matching tables on this page." : "No matching tables." : "No tables on this page."}</p>
    }>
      <ul class="explorer-items">
        <For each={matches()}>{(name) => <li>
          <Link href={props.href(name)} current={props.table === name}>
            <Icon name="table" /><span title={name}>{name}</span><RowCount count={props.counts?.[name]} />
          </Link>
        </li>}</For>
      </ul>
    </Show>
  </>;
}
