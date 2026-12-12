# Encrypted stopped test-bot backup sets

This operator-only candidate seals an existing authenticated stopped test-bot
backup set for a single native X25519 [age](https://github.com/FiloSottile/age)
recipient. It does not stop or start a bot, obtain a fresh backup, upload a
file, include local Telegram state, or authorize restoration over live state.
It accepts only the two approved test bot IDs and a matching backup operation ID.
The existing stopped-set HMAC key is still required independently of the age
identity: anyone with the public recipient can create age ciphertext, so age
alone does not establish who created the backup.

The tool frames exactly six expected files, with no supplied filenames, and
copies them to a private 0700 temporary directory. It verifies the set receipt,
archive HMAC, inbox receipt and inbox digest before opening its SQLite database.
Only then does it encrypt the exact frame to the recipient. Recovery checks a
bounded native age header, waits for successful decryption into private staging,
parses only the fixed frame and checks both HMAC layers and the inbox digest
before opening SQLite. A verified recovered set is published as a new directory;
it is not imported into a running bot. Existing destinations are never replaced.
The age secret identity must contain exactly one native X25519 identity under a
root-owned 0700 parent, with file mode 0600. The HMAC key is separately stored
under the same ownership and mode requirements. The recipient is public; do
not put the private identity or the HMAC key in logs, shell history, source
control or alongside the encrypted backup.

The candidate requires a root-owned `/usr/bin/age` and Python 3.11 or newer.
Inputs are capped at 2 GiB for the compressed backup and 1 GiB for the inbox;
the frame, encrypted file and child output have explicit limits. A cooperating
per-destination lock and initial free-space check reserve room for private
staging plus 1 GiB. Free space is rechecked while copying, but unrelated
writers and older helpers do not participate, and the reserve is not a disk
quota. Encryption and decryption are individually limited to ten minutes;
the age process has no separate memory cgroup. Temporary files include
plaintext and are removed on normal completion and failures. A forced kill or
host crash can leave a private `.sealed-backup-*` directory for an operator to
inspect and remove; unlinking files does not promise secure erasure on storage.
The original set remains plaintext until deliberately removed by an operator.

After verifying and extracting the exact CI artifact, a root operator can use:

```sh
python3 scripts/seal-test-bot-backup.py seal BOT_ID OPERATION_ID SOURCE_SET \
  /PRIVATE/DEST/BOT_ID-OPERATION_ID.age /PRIVATE/AUTH_KEY AGE_PUBLIC_RECIPIENT
python3 scripts/seal-test-bot-backup.py unseal BOT_ID OPERATION_ID ENCRYPTED_FILE \
  /PRIVATE/RESTORE/BOT_ID-OPERATION_ID /PRIVATE/AUTH_KEY /PRIVATE/AGE_IDENTITY
```

Both output parents must already exist as root-owned 0700 directories. Protect
and retain the age identity and HMAC key separately, and regularly test an
off-zone recovery with the separately contained verifier. Losing either key
prevents verification or recovery; the tool cannot recover it. The restored
set is point-in-time state and may be stale as soon as the bot resumes. It is
not a full migration, an owner-facing backup, an external-writer fence, a
Telegram handoff or a write-aware rollback.

## Test-zone observation

The exact packaged `e2d28cc` tools passed network-isolated synthetic recovery,
tamper, wrong-key, malformed-frame, concurrency and destination-preservation
checks in [CI run 48939882650](https://github.com/mehrnet/t4panel/actions/runs/48939882650).
The tools archive SHA-256 was
`f00f4e99d72a6de7dce93196a5760801a7610afdb0e7a7d5f05ba084025695b2`.
It was staged under `/root/t4panel-artifacts/e2d28cc` on `pizza-next`, with
Debian's `age` 1.2.1 installed separately. Both existing stopped-bot sets
were sealed and unsealed under private, network-isolated transient services.
The existing contained verifier then restored their 29 and 72 tables and
checked Git integrity in separate no-network containers. Both live bots stayed
running; no new bot capture or Telegram request occurred.

The encrypted zone copies are under
`/var/lib/t4panel-test-backups/encrypted-e2d28cc/sealed`. Matching encrypted
copies are under the operator's private local t4panel recovery directory; the
age identity is separately under its private backup-key directory. The
temporary zone identity and recovered plaintext copies were removed after
verification. The original plaintext backups and HMAC key remain. The local
identity and encrypted copies share one workstation, so this is not an
independent-host recovery or a redundant key custody arrangement. These old
sets remain stale and omit local Telegram state.

## Journal-aware test-bot sets

The newer framed format can also carry a schema-3 stopped-backup set with its
retained write journal; older frames remain readable. Its packaged
[exact-agent rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48975727720)
and [contained-verifier rehearsal](https://github.com/mehrnet/t4panel/actions/runs/48975301051)
covered encrypted synthetic sets, tampering and restoration.

The two new `3f929cd` test-bot sets are encrypted under
`/var/lib/t4panel-test-backups/journal-aware-3f929cd-encrypted`; matching
copies under the operator's private local t4panel recovery directory passed a
SHA-256 comparison. Each encrypted set was reopened on `pizza-next` and the
result restored in the constrained verifier, including its journal. The
separate age identity was briefly present in a private tmpfs directory during
that verification and removed along with the recovered plaintext; no verifier
container remained. The original captured sets remain plaintext on the zone.
The age identity, HMAC key and encrypted copies share one operator workstation,
so this does not establish independent-host recovery or redundant key custody.
These are point-in-time backups and do not include Telegram-local or session
state or authorize a live restore.

Later, the two `744000b` session-aware sets were encrypted under
`/var/lib/t4panel-test-backups/session-aware-744000b-encrypted`, copied to the
operator's private recovery directory and checksum-matched. Each encrypted
set was reopened and restored with the `744000b` contained verifier, including
its write-journal and session-state observations. The temporary age identity,
recovered plaintext and verifier containers were removed after verification;
the original plaintext source sets remain on the zone. The keys and off-zone
copies remain on one workstation, so they do not establish independent-host
recovery or redundant key custody. The sets are point-in-time, omit
Telegram-local state and do not authorize a live restore.

The later `572a3e3` sets include authenticated database object and per-table
row-count inventories. Their original and encrypted, reopened copies passed
the matching contained verifier; ciphertext copies were checksum-matched
off-zone. The original plaintext sets remain on `pizza-next`. Temporary zone
copies of the keys and reopened plaintext were removed. These checks do not
compare row values or object definitions, include Telegram-local state, or
establish independent key custody; see [test-bot backups](test-bot-backups.md).
