# Offline legacy webhook inbox import candidate

This uninstalled candidate imports a **protected offline copy** of a Botsaz
webhook inbox into a stopped t4panel test-bot inbox. It is not a live migration
command or proof that the copied inbox contains every accepted update. The
caller must independently identify the source bot, fence all source webhook and
PHP dispatchers, account for outstanding work, obtain a complete immutable
copy, and keep both zones fenced while using this helper. Source Bot API
ownership, late deliveries and direct writers remain separate requirements.

The root-owned snapshot root and its `pending` and `done` directories must be
mode 0700, with protected ancestors; files must be root-owned mode 0600, regular
and unlinked elsewhere. The snapshot contains only those two directories. The
helper accepts canonical numeric update IDs and bounded valid Telegram JSON.
It also accepts legacy `sha256-<32 lowercase hex>` completion markers and
numeric done names outside the target update ID format, preserving their exact
names and contents separately. It refuses hashed or unsupported numeric pending
files, unknown filenames, malformed payloads, symlinks, extra entries,
changes during scanning, updates larger than the target inbox limit and copies
larger than its conservative offline limits. Refusal leaves the copy intact for
separate review; no file is silently skipped or truncated.

`sign_snapshot()` authenticates the snapshot digest together with the bot,
operation and epoch using a separate key. This protects the copy in transit but
does not attest its provenance or completeness. For the candidate Botsaz
capture format, `sign_captured()` additionally checks the private capture
receipt, bot, operation, target epoch, transition generation, contents and incomplete marker
before signing. It verifies the source's domain-separated HMAC using the shared
capture key. This authenticates possession of that key but does not distinguish
its holders or prove completeness or source drain. `import_fenced()` verifies the resulting tag while
holding the target scheduler, lifecycle, intake and dispatch locks;
the target must be stopped, drained, paused and protected by the matching
migration fence. Existing target Telegram journals or a nonempty inbox require
separate reconciliation.

Every imported pending update is marked **uncertain**, including one that also
has a legacy completion marker: a FastCGI response can be lost after the PHP
handler has already acted. A done-only numeric ID has no recoverable payload
hash and is stored as an unverified receipt. Unverified receipts do not expire
through normal receipt cleanup. When an authenticated redelivery arrives, the
candidate commits the payload as an **uncertain** attempt and retains the old
marker time, observed time, lease and payload hash in an audit ledger. It only
acknowledges the delivery after that transaction succeeds; a repeated matching
delivery is deduplicated and a conflicting payload is rejected. The update is
not executed until the owner explicitly retries it. The owner can instead mark
it complete without executing it, accepting that its original result is not
known. Neither decision is permitted while a migration fence remains active.

The update-status view reports unverified receipts and the owner can recognize
held redeliveries within the shared 100-item limit without exposing payloads.
An older agent may not report these additional records. A receipt without a
redelivery still has no payload to inspect or execute and remains guarded.
An opaque completion has no safely usable update ID or recoverable original
payload. It is counted for the owner and retained for review; it is
not used to suppress or acknowledge any future delivery. Resolving its meaning
requires separate evidence.

The pending rows, unverified receipts and operation record are committed in one
SQLite transaction after rechecking the copy. Repeating the same authenticated
operation reports that it was already applied and does not replay work; a
changed snapshot or conflicting operation is refused. Results never authorize
activation. The existing update-resolution flow cannot resolve imported
uncertainty while the migration fence is present, and release of that fence
must be designed with a trusted ownership authority before live use.

The focused GitHub Actions fixture also exits a disposable importer process
before and immediately after SQLite commit, checks recovery on reopening, and
verifies that a repeat of the committed operation does not insert work again.
Those checks do not prove that the copied source was complete or that a live
source cannot continue accepting updates.
The synthetic capture digest in Botsaz CI run 47708608241 is also checked by
the importer's independent fixture. Newer cross-runtime fixtures exercise the
epoch-bound receipt format directly; their keys and content are synthetic.

The offline rollback comparison retains the import and redelivery ledgers and rejects a
snapshot that changes or drops an already-started uncertain attempt. It also
refuses automatic rollback while the original inbox contains unverified
done-only IDs; their payloads cannot be compared. A separate reconciliation
procedure is still needed for those cases.

An uninstalled read-only reconciliation candidate can authenticate a protected
Botsaz journal evidence file against the same captured inbox and compare a
bounded page of its source states with the fenced target inbox. It reports
entries absent from the source journal as `legacy_unknown`, checks payload
identity when a captured payload exists, and does not retry, resolve or alter
updates. Source states cover only the protected journal; they do not prove
historical workers drained or that an update did not also reach an older path.
The result always reports source completeness and drain as unknown and never
authorizes activation. Evidence and snapshots remain private operator data.
The root-only `t4panel_legacy_journal_inspect.py` command reads the raw
32–64-byte capture key from a private file and emits a bounded JSON page.
It requires the target to be stopped, drained, intake-paused and protected by
the matching migration fence. The command does not install or activate a bot.

An uninstalled pinned-mutual-TLS transport candidate moves the authenticated
inbox capture and matching journal evidence together into a private destination
directory. It authenticates and persists the source and target zones, bot,
operation, epoch, generation, manifest and captured evidence on both sides,
bounds files and total inbox bytes, verifies the source HMACs, and atomically
publishes one bundle. A retry after a lost storage receipt is accepted only if
the existing bundle authenticates as the same capture. It does not transfer the
source journal itself, bot files, database or Telegram state, and it does not
prove source drain or activate either bot. Callers must bound the TLS
handshake and provision certificate pins and the capture key independently.
The root-owned mode-0600 `transfer.json` in each stored bundle contains the
authenticated zone binding. The sender, receiver and importer must agree on
both zone names. Older bundles without this binding are rejected and must be
retransferred; no unbound import fallback is provided.

The root-only `t4panel_legacy_transfer_command.py` provides single-shot `send`
and `receive` commands for this transport. Each side specifies the bot ID,
operation, epoch, source generation, source and target zone names, private
capture-key file, private CA, local certificate and key, and the other
certificate's SHA-256 pin. Credential
files must be root-owned regular mode-0600 files in root-owned mode-0700
directories with trusted ancestors. The receiver listens on an explicitly
specified numeric IP address and port, accepts one connection, and then exits;
its first JSON line reports the actual listen port. The sender connects to an
explicit numeric IP and verifies both the configured TLS server name and
certificate pin. The accept, connect, handshake and transfer are bounded. The
second receiver JSON line and sender JSON report only storage confirmation;
neither confirms a complete capture, ownership transfer or permission to start
the bot. Keys, certificates and pins must be provisioned independently before
the command is used. It is not a persistent service or migration coordinator.

The root-only `t4panel_legacy_bundle_command.py` can import a received bundle
into a pre-existing, stopped and drained target inbox under the matching
migration fence, with intake paused and its dispatcher idle. It authenticates
the entire bundle and the expected source and target zones first, imports
pending work as uncertain, and then compares a
bounded page of the captured journal with the imported records. It never starts
the bot or resolves an update. A failed command reports that the import may
already have committed: keep the target fenced and retry the same bundle. The
import ledger accepts an identical repeat, so a failed review can be repeated
without replaying updates. This procedure still does not establish historical
worker drain, source completeness or authority to change bot ownership. The
transfer HMAC uses a shared key, so either key holder can construct the binding;
it is not independent proof of which zone generated it.
