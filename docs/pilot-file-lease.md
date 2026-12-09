# Pilot config writer-fence rehearsal

`scripts/test-pilot-file-lease.py` is an isolated GitHub Actions experiment on
synthetic files. It checks whether an exclusive Linux file lease rejects an
already-open descriptor, reports a conflicting open, and combines with a
root-owned non-writable parent and a private replacement. It also reports
whether the runner permits a root-owned atomic replacement while the old inode
is leased.

The rehearsal also models a named-user directory ACL. It persists the original
and masked ACL before a synthetic process exits, checks that a writer holding
an already-open directory descriptor is denied, refuses an unexpected ACL
change, and restores the original ACL from the journal. This is a test of the
mechanism, not an installed transaction or proof of the live directory state.
It also checks an atomic [rename exchange](https://manpages.debian.org/bookworm/manpages-dev/renameat2.2.en.html)
that keeps both synthetic inodes reachable after a process exits. That alone
does not reconcile a writer that was already waiting on the old inode; the
rehearsal reports where such a synthetic waiting writer ends up. In focused
[CI run 48194955674](https://github.com/mehrnet/t4panel/actions/runs/48194955674),
the waiting writer modified the old inode after it had been exchanged into the
private stage. A private pathname and atomic exchange do not by themselves
make an already-open or waiting writer harmless.

A [Linux file lease](https://www.man7.org/linux/man-pages/man2/F_SETLEASE.2const.html)
is associated with an open file description, and a conflicting open initiates
a break that can eventually be forced by the kernel. A lease does not by itself
protect the directory entry, fence database clients, stop detached workers,
drain Telegram delivery, or make a config switch recoverable. This experiment
does not install a service, modify a bot, or authorize a live credential change.
Filesystem, kernel, privileges, active writers and directory ACLs must all be
independently verified before a coordinated live procedure is considered.

Focused [run 48191866737](https://github.com/mehrnet/t4panel/actions/runs/48191866737)
passed on the GitHub runner: an existing reader prevented the lease, a
competing open was detected, the unprivileged process could not rename in the
protected directory, and the root replacement stayed private. The pathname
could be replaced while the old inode remained leased, so the directory needs
its own protection. No part of the test ran against Pizza.
