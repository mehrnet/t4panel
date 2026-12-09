# Offline backup candidate

The scripts in `scripts/t4panel_backup_*.py` are an isolated recovery
prototype. They accept a previously fenced snapshot of a bot worktree and an
existing SQL dump. They produce a mode-0600 gzip archive containing a manifest,
SQL, the Git directory, private files and other worktree entries. The restore
prototype validates the manifest, bot ID, sizes, member order, paths, SHA-256
file contents and symlink destinations before publishing a new directory.
The newer version-2 manifest records the worktree root and every entry's source
UID, GID, full mode, modification time and bounded extended attributes,
including POSIX ACL attributes. Attribute names and values are stored as
base64, authenticated with the archive and must be treated as private data.
Capture rejects unsupported or changing metadata rather than silently dropping
it. Version-1 backups remain readable, but cannot recover metadata they never
contained. Older tools reject version-2 archives; upgrade the target before
transferring one.

Restoration keeps the extracted workspace private and does **not** apply the
recorded UIDs, GIDs or extended attributes. IDs and ACL entries can refer to
different users on a different zone; they need an explicit, reviewed mapping
and an isolated end-to-end restoration before activation. Mode bits and file
times follow the existing restore behavior. The version-2 record is a
recoverable source inventory, not yet an ownership-preserving live restore.
The focused [CI run 48197488044](https://github.com/mehrnet/t4panel/actions/runs/48197488044)
exercised real access and default ACLs, user attributes, metadata mutation,
malformed records and version-1 compatibility on a disposable runner.
The newer restore candidate syncs file contents and final metadata, then syncs
directories before atomically publishing the destination and syncing its
parent. If the final parent sync fails, the destination may already exist and
its durability is uncertain; inspect it before attempting another restore.
Full run [46816835907](https://github.com/mehrnet/t4panel/actions/runs/46816835907)
verified this candidate, including injected synchronization errors and
read-only files. All six downloaded artifacts passed checksum verification. The
candidate is not installed on a zone.

The prototype includes `t4panel_backup_sql.py` for a bounded MariaDB dump using
a private credentials file, a timeout and an output size limit. Its caller must
first fence all database writers, including external users. A transactional
dump alone does not provide a consistent snapshot of nontransactional tables
or protect against concurrent DDL. It does not stop or drain a bot, establish a
consistent filesystem/database snapshot, manage backup keys, preserve
all metadata, apply SQL, or provide an agent endpoint. It must not be used for
live recovery. The caller must stage immutable input in a trusted, isolated
directory; concurrent mutation or hostile filesystem ownership is not covered.
The source candidate also checks Linux mount IDs while walking and opening
worktree entries. It rejects nested mounts, including bind mounts on the same
device, and fails closed if `/proc/self/fdinfo` cannot provide a mount ID.
The operator must also keep the snapshot and mount table stable throughout
the operation. This check is not a substitute for a fenced, immutable snapshot
or a complete live backup. The offline Telegram state capture shares the same
archive walker and therefore also rejects nested mounts.
SQL snapshot hashing opens the final file without following symlinks, verifies
that it is a bounded regular file with one link, and rejects observed size or
metadata changes during hashing. Its parent directory must still be trusted.
The Debian 12 fixture in [CI run 47764608409](https://github.com/mehrnet/t4panel/actions/runs/47764608409)
passed these checks with Python 3.11.2, Git 2.39.5 and systemd 252.39; it did
not inspect or restore a live bot.

An authenticated offline bundle combines the dump and archive, and signs the
archive and bot ID with a separately managed HMAC key. Restore verifies a
private copy of the exact archive bytes before extraction. The manifest records
the source database name. SQL dumps may contain database-qualified names,
definers and privileges. Current CI restores into an empty database with the original name and does not
establish portability to a different account or database name.

Full GitHub Actions run [46592518757](https://github.com/mehrnet/t4panel/actions/runs/46592518757)
passed for `6a963e0045ef55471f2c69ba03dfdc818e193bfb`. It rehearsed Git
history, modified and untracked private files, a disposable MariaDB dump,
tables, data, a view and a trigger. It tested bot ID scoping, corrupted SQL,
unsafe manifest paths, symlinks and existing restore destinations. This was an
isolated disposable fixture; it did not read or restore any live bot.

Run [46593974700](https://github.com/mehrnet/t4panel/actions/runs/46593974700)
passed for `7c5522cd016d7830abbc2ba8565b5409cfdfe3c3`. It additionally checked
atomic restore publication against an existing destination, a stored procedure,
and enforcement of a restored foreign key. Its downloaded agent archive has
SHA-256 `bbc2af0bfdd05b23e0c2a5a95121a5462644b6e3b298fef5eb1763fcf1b85fbe`;
all downloaded artifact manifests verified. The agent artifact does not include
the offline backup prototype.

The next implementation must coordinate a durable bot stop and drain, capture
SQL and files consistently, authorize and expire downloadable artifacts, and
restore to a separately isolated instance with documented database identity,
metadata and secret handling. It also needs interruption recovery, quotas,
concurrent-mutation defenses and tests for the supported SQL object types.

An uninstalled offline transfer candidate can send an existing authenticated
backup to another zone over pinned mutual TLS. It binds the backup tag to the
bot, source, target, ownership epoch and migration operation, and verifies the
archive at the receiving side before publishing a private no-overwrite bundle.
An identical retry after a lost receipt is accepted; a changed backup or
handoff identity is rejected. The root-only
`t4panel_backup_transfer_command.py` provides single-shot `send` and `receive`
operations with explicit numeric addresses, a bounded network timeout, private
CA and certificate files, peer certificate pins and a protected backup key.
The receiver records authenticated transfer metadata alongside the original
backup receipt. Existing offline restore code can read the stored bundle, but
transfer does not restore SQL, start a bot or authorize a cutover. HMAC provides
integrity; TLS protects the archive in transit, and the receiving directory
must remain private. The caller must independently coordinate and prove writer
fencing, snapshot consistency, key provisioning and target database isolation.
An isolated two-container rehearsal builds separate disposable source and
target zones with local-only MariaDB servers, an internal Docker network and
separate writable filesystems. It transfers a synthetic Git tree and database,
then checks private and modified files, Git history, SQL data, views, triggers,
foreign keys and a stored procedure after restore. The fixture does not include
live bot files, Telegram state, real zone certificates or a cutover.

An opt-in agent candidate recognizes `T4PANEL_AGENT_MUTATION_FENCE_ROOT` as a
root-owned, non-writable directory containing one root-owned mode-0640 file
named `<botId>.lock` per bot. When configured, owner file mutations and database
writes acquire a nonblocking shared lock for their duration; a future snapshot
coordinator can acquire the exclusive lock to drain and block these operations.
Missing, unsafe or locked files reject mutations. The option is not configured
by default and no backup coordinator is wired to it. PHP, cron, direct database
users and external file access require separate fencing, and timeout/cancellation
semantics require an end-to-end rehearsal before using it as a consistency
guarantee.

The candidate retains its lock if a browser disconnects or its HTTP request
times out while a database operation is still running in the agent. Its
outcome remains unknown to the caller, and a stuck database operation can hold
the lock and a database permit until it finishes. Agent crashes or database
connection failures can still leave server-side work with an uncertain outcome.
Direct database and filesystem access are also outside this fence. Never use it
alone as evidence of a consistent snapshot.

Run [46619553505](https://github.com/mehrnet/t4panel/actions/runs/46619553505)
passed for `21bbc3b9a2b611fa5fe8c8d31aa6befe98f99c14`. A disposable MariaDB
trigger held an owner write beyond its HTTP deadline; the packaged agent kept
the bot's fence locked until that write completed. The run also checked peer
isolation, all owner database write routes and the disconnected-caller case.
All five downloaded artifact checksums verified; the agent archive SHA-256 is
`75a97f365ef73a0bbabf1020f3bfbfacbca9fe10a4f89ece89ba3537d09fef60`.

Run [46621980012](https://github.com/mehrnet/t4panel/actions/runs/46621980012)
passed for `ba2e6931980d56619c05022399c156bb6cda578c`, preserving the existing
bounded operation timeout when fencing is disabled while repeating the
packaged-agent slow-write rehearsal. All five downloaded checksums verified;
agent archive SHA-256:
`c3df8cacb2eb8b60fa2a63bc580b0d6bec5bd6bc1bb20dc20544dcde4ad287c1`.

Run [46600271926](https://github.com/mehrnet/t4panel/actions/runs/46600271926)
passed for `f959f6bbec3a29343235bc46b0a5e9c76a1ee377`. It created the SQL dump
with the bounded helper, rejected a size-limited dump, restored the archive to a
separate disposable MariaDB instance, and confirmed that the source remained
unchanged. All downloaded artifact checksums verified; the agent archive
SHA-256 is `940d3e139165991f644ec62837a9fd6bd47cade8da1062d79d6fdb8afb9e01d3`.
That artifact does not include the backup scripts. Subsequent CI builds package
them separately as `t4panel-backup-offline-*.tar.gz`; the package is an offline
candidate and does not install or activate backup operations on a zone.

Run [46601715575](https://github.com/mehrnet/t4panel/actions/runs/46601715575)
passed for `d88b8d87d25d68598b68cefe7e6a8c7caea6a497`. It additionally
verified restoration of binary data and a scheduled MariaDB event, rejected
symlinked or world-readable credential files and a missing source database,
and left the source database unchanged. All artifact checksums verified; the
agent archive SHA-256 is
`0bd93ae833072abcea6f7a3408b094c61811ca7ba5916108d3765208c77f75f8`.

Run [46606822440](https://github.com/mehrnet/t4panel/actions/runs/46606822440)
passed for `5dd843bcd674ba6c7396ed6e22cdbd8572b5f257`. It created an
authenticated bundle from a disposable source, restored it into a second
MariaDB instance and rejected a modified archive. All four artifact checksums
verified; the agent archive SHA-256 is
`2618b1d4b95a866e3f3aa784fede28e11308646a4c898f410cfeb4e2c1a55054`.
Key lifecycle, tenant authorization, live fencing, metadata preservation,
and automated SQL restoration remain open.

Run [46608942913](https://github.com/mehrnet/t4panel/actions/runs/46608942913)
passed for `e9e2c4074f2198c6c35999d5443c7885daba4e5c`. It additionally
verified preservation of file, directory and symlink modification times and
rejected an unreadable snapshot directory rather than omitting it. All four
artifact checksums verified; the agent archive SHA-256 is
`2abb731f07cdfd39e971ee44f300d2032aff1632bba73aebb6fee31c20db6635`.

Run [46613874947](https://github.com/mehrnet/t4panel/actions/runs/46613874947)
passed for `7a7b2328b0a2576d5596cf556444c4a150cbc1ef`. It repeated archive and
MariaDB recovery tests using the extracted offline backup package itself; all
downloaded artifact checksums verified. Its backup package SHA-256 is
`a9f19a71c937833bf6f636123a01ee95a12df672da95467eb055af86e5d6dbe4`.

Run [47868160285](https://github.com/mehrnet/t4panel/actions/runs/47868160285)
passed for `7afb05b`, including authenticated transfer between separate
containers and recovery into a second MariaDB instance. All six downloaded
agent and web artifacts passed their SHA-256 checks. The runtime-config
archive SHA-256 is
`51cdd51918adb4240c5e3e08a223e01155f7e927ba70b5cc6c1d6c0c1a098bbd`.
A later focused [run 47875397936](https://github.com/mehrnet/t4panel/actions/runs/47875397936)
for `13f4603` also executed a synthetic webhook through a disposable PHP-FPM
pool and a PHP CLI job using the restored tree and restricted database account.
It did not use real Telegram traffic or exercise the scheduler handoff.
The focused [run 47877340846](https://github.com/mehrnet/t4panel/actions/runs/47877340846)
for `49f890d` additionally ran the selected-PHP cron supervisor, lifecycle and
ownership guards, and managed bootstrap as a dedicated synthetic tenant. The
container disabled cgroup tracking and did not perform a scheduler handoff.
Focused [run 47878326663](https://github.com/mehrnet/t4panel/actions/runs/47878326663)
for `b148044` also checked tenant-owned file writes and denied read and write
access by a separate synthetic tenant identity.
