# Offline backup candidate

The scripts in `scripts/t4panel_backup_*.py` are an isolated recovery
prototype. They accept a previously fenced snapshot of a bot worktree and an
existing SQL dump. They produce a mode-0600 gzip archive containing a manifest,
SQL, the Git directory, private files and other worktree entries. The restore
prototype validates the manifest, bot ID, sizes, member order, paths, SHA-256
file contents and symlink destinations before publishing a new directory.

The prototype includes `t4panel_backup_sql.py` for a bounded MariaDB dump using
a private credentials file, a timeout and an output size limit. Its caller must
first fence all database writers, including external users. A transactional
dump alone does not provide a consistent snapshot of nontransactional tables
or protect against concurrent DDL. It does not stop or drain a bot, establish a
consistent filesystem/database snapshot, authenticate the archive, preserve
all metadata, apply SQL, or provide an agent endpoint. It must not be used for
live recovery. The caller must stage immutable input in a trusted, isolated
directory; concurrent mutation or hostile filesystem ownership is not covered.
SQL dumps may contain database-qualified names, definers and privileges. The
current CI restores into an empty database with the original name and does not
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

Run [46600271926](https://github.com/mehrnet/t4panel/actions/runs/46600271926)
passed for `f959f6bbec3a29343235bc46b0a5e9c76a1ee377`. It created the SQL dump
with the bounded helper, rejected a size-limited dump, restored the archive to a
separate disposable MariaDB instance, and confirmed that the source remained
unchanged. All downloaded artifact checksums verified; the agent archive
SHA-256 is `940d3e139165991f644ec62837a9fd6bd47cade8da1062d79d6fdb8afb9e01d3`.
The backup scripts are not included in that artifact and remain offline only.

Run [46601715575](https://github.com/mehrnet/t4panel/actions/runs/46601715575)
passed for `d88b8d87d25d68598b68cefe7e6a8c7caea6a497`. It additionally
verified restoration of binary data and a scheduled MariaDB event, rejected
symlinked or world-readable credential files and a missing source database,
and left the source database unchanged. All artifact checksums verified; the
agent archive SHA-256 is
`0bd93ae833072abcea6f7a3408b094c61811ca7ba5916108d3765208c77f75f8`.
