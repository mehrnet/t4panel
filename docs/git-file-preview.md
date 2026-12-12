# Git file preview

The file workspace can request a read-only preview of the selected path at one
exact Git commit. The user must select a file and then choose a commit in Git
history. The preview does not edit or restore the live file, change the index,
create a snapshot, or include database content. A committed symlink is shown as
its link text; the target is never opened by the preview. Text must be valid
UTF-8 without NUL and at most 64 KiB; binary and larger objects are reported
without returning their contents. An older zone or a file absent at the chosen
commit reports the preview as unavailable.

The workspace can load previewed text into an editable, clean file
editor. This does not save the file; the owner can undo the replacement or
explicitly save it through the existing expected-content check. Loading is
disabled while the editor has unsaved changes or a save is in progress. This
is a single-file editing aid, not a backup or an atomic bot rollback.
The workspace warns before navigation, account changes, sign-out or browser
unload with pending edits. If a session expires, it keeps the editor visible
until the owner chooses to leave so its contents can be copied. Browser and
quality checks for `4f911aa` passed in workspace run 48934225815 and the
`npm run check` step of full CI run 48934225861. This is not durable draft
storage; an unclean browser termination can still lose unsaved contents.

The owner-scoped agent accepts a bounded JSON selection and passes it through the
existing socket to the configured bot identity. The bridge validates the full
commit hash and relative path, verifies that the object is a commit, and uses
fixed `git cat-file` commands in the same no-child, no-socket seccomp sandbox
as the working-tree changes view. Git warnings, missing objects, access errors,
unsafe paths and unavailable sandbox support fail closed. These controls do not
prove full tenant isolation without the zone's filesystem permissions and
systemd sandbox. Full CI run 48818379911 and isolated upgrade/rollback run
48932328857 passed for `f88f945`. The candidate is installed on `pizza-next`
for the two test bots; their owner previews and cross-bot denials passed over
local agent and public HTTPS. The web build passed workspace CI run 48932336457
and is deployed. The public checks did not use an interactive owner browser
session, and this feature does not establish a safe production migration.
