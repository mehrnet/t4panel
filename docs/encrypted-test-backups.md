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
