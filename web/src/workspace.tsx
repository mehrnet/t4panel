import { Match, Show, Switch } from "solid-js";
import { currentSession } from "./api";
import { Database } from "./database";
import { Connections } from "./connections";
import { Files } from "./files";
import { PhpSettings } from "./php-settings";
import { RouterPreview } from "./router-preview";
import { RuntimeStatus } from "./runtime-status";
import { Icon } from "./icon";
import type { WorkspaceView } from "./navigation";
import { Status } from "./status";

type Selection = {
  botId: string;
  view: WorkspaceView;
  path: string | null;
  table: string | null;
  offset: number;
};

export function ReadView(props: Selection & { onExpired: () => void }) {
  return <Switch>
    <Match when={props.view === "files"}>
      <Files botId={props.botId} path={props.path} onExpired={props.onExpired} />
    </Match>
    <Match when={props.view === "database"}>
      <Database botId={props.botId} onExpired={props.onExpired} />
    </Match>
    <Match when={props.view === "overview"}>
      <Show when={currentSession()} fallback={<Status error title="View unavailable" detail="Your session is unavailable." />}>
        {(session) => <><section class="panel">
          <div class="panel-head"><Icon name="bot" /><h2>Placement</h2></div>
          <dl class="placement"><div><dt>Bot ID</dt><dd>{props.botId}</dd></div>
            <Show when={session().username}>{(username) => <div><dt>Username</dt><dd>@{username()}</dd></div>}</Show>
          <div><dt>Zone</dt><dd>{session().zoneId}</dd></div></dl>
        </section><RuntimeStatus botId={props.botId} /><PhpSettings botId={props.botId} /><RouterPreview botId={props.botId} /><Connections botId={props.botId} /></>}
      </Show>
    </Match>
  </Switch>;
}
