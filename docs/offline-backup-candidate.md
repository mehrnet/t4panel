# Offline backup candidate

The scripts in `scripts/t4panel_backup_*.py` are an isolated recovery
prototype. They accept a previously fenced snapshot of a bot worktree and an
existing SQL dump. They produce a mode-0600 gzip archive containing a manifest,
SQL, the Git directory, private files and other worktree entries. The restore
prototype validates the manifest, bot ID, sizes, member order, paths, SHA-256
file contents and symlink destinations before publishing a new directory.

The prototype does not stop or drain a bot, obtain a database dump, establish a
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
