import { Icon } from "./icon";
import { Link, workspaceUrl } from "./navigation";
import "./connections.css";

export function Connections(props: { botId: string }) {
  return <section class="panel connections" aria-labelledby="connections-title">
    <div class="panel-head"><Icon name="terminal" /><h2 id="connections-title">Connections</h2></div>
    <ul class="connection-list">
      <li>
        <Icon name="terminal" />
        <div><h3>Git over HTTPS</h3>
          <p>Clone your bot’s repository, push changes to an incoming branch, then review and merge them into the live working tree.</p>
          <p class="connection-note">Git access is planned.</p>
        </div>
      </li>
      <li>
        <Icon name="files" />
        <div><h3><Link href={workspaceUrl("files", props.botId)}>File manager</Link></h3>
          <p>Browse and edit your bot’s live files. Saved changes take effect in its working tree.</p>
        </div>
      </li>
      <li>
        <Icon name="database" />
        <div><h3><Link href={workspaceUrl("database", props.botId)}>Database manager</Link></h3>
          <p>Browse tables and schemas, run queries, and edit supported cells. <Link href={workspaceUrl("database", props.botId, { view: "recovery" })}>Import or export rows</Link> for one table at a time.</p>
        </div>
      </li>
      <li>
        <Icon name="terminal" />
        <div><h3>Management API</h3>
          <p>Automate tasks such as creating backups and checking operation status. Owner API access is planned.</p>
        </div>
      </li>
    </ul>
    <div class="connection-credentials">
      <Icon name="lock" />
      <div><h3>Access tokens</h3>
        <p>Use your bot ID and panel password to sign in here. Git and API access will use separate tokens scoped to your bot.</p>
      </div>
    </div>
  </section>;
}
