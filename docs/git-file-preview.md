# Git file preview candidate

The file workspace can request a read-only preview of the selected path at one
exact Git commit. The user must select a file and then choose a commit in Git
history. The preview does not edit or restore the live file, change the index,
create a snapshot, or include database content. A committed symlink is shown as
its link text; the target is never opened by the preview. Text must be valid
UTF-8 without NUL and at most 64 KiB; binary and larger objects are reported
without returning their contents. An older zone or a file absent at the chosen
commit reports the preview as unavailable.

The owner-scoped agent accepts a bounded JSON selection and passes it through the
existing socket to the configured bot identity. The bridge validates the full
commit hash and relative path, verifies that the object is a commit, and uses
fixed `git cat-file` commands in the same no-child, no-socket seccomp sandbox
as the working-tree changes view. Git warnings, missing objects, access errors,
unsafe paths and unavailable sandbox support fail closed. These controls do not
prove full tenant isolation without the zone's filesystem permissions and
systemd sandbox. The candidate must pass packaged and cross-tenant integration
tests, an isolated upgrade/rollback, and test-zone checks before live use.
