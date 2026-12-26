# Local private Mount Hua hosted provisioning (manual consent required)

**Do not execute provisioning until the owner has reviewed and accepted the applicable Google OAuth User Data Policy and approved the actual OAuth/Drive operations.** This utility is separate from the hosted service and is not copied by its Dockerfile. It never runs on import. It does not deploy the site, install dependencies, start Colab, scrape any novel, or upload private media on provisioning. No real OAuth/Drive operations were exercised in these tests.

## Prerequisites

1. Enable the standard Google Drive API in the owner's Google Cloud project. Configure the genuine OAuth consent screen, permitted test user (if applicable), and an official **Desktop app** OAuth client. Keep the downloaded JSON outside Git and the project's source directory. Google's [desktop OAuth instructions](https://developers.google.com/identity/protocols/oauth2/native-app) support loopback authorization on desktop apps; [Drive scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) describe `drive.file` per-file access. Review Google's [OAuth User Data Policy](https://developers.google.com/terms/api-services-user-data-policy) and the app's authorization/verification/testing requirements. Test-mode tokens can have limited lifetimes; do not bypass eligibility or verification. No payment plan is required by this utility.
2. If needed, install only the local provisioning dependencies in an existing suitable virtual environment after approval: `python -m pip install -r requirements-provision.txt`. No TTS/GPU packages are required by the utility. The hosted image does not include this separate OAuth flow.
3. Use a normal, interactive **local** terminal for hidden owner password entry (not an automated/redirected console). Choose a strong unique password/passphrase of at least 16 characters. The utility stores only its salted scrypt hash, not the password. It generates independent 32-byte random archive and session keys, refuses insecure state locations, and uses restrictive POSIX mode or owner-only Windows directory DACL plus existing-file verification. Back up the archive key and encrypted metadata separately under owner-only encrypted storage; losing the key loses access to archives.

## Explicit provisioning command (example, do not run before approval)

```
python backend/provision_hosted.py --state-dir "C:\Users\YOUR_USER\AppData\Local\MountHuaPrivate\HostedProvision" provision --client-json "C:\private\desktop-oauth-client.json" --confirm-oauth-policy
```

Optional `--folder-id` can attempt a previously selected owner-only folder. The utility opens the official system browser on `127.0.0.1` with a random loopback port and requests precisely `https://www.googleapis.com/auth/drive.file`. The owner must personally sign in and review the consent; the script neither automates nor bypasses that consent. A folder created by another connector may be invisible to this app under per-file scope. On a definite 404, the utility reserves and creates a new dedicated `Mount Hua Private Archive` folder using this same app rather than requesting a broader grant. An accessible shared/non-owner folder is rejected; uncertain API failures stop the operation. No Drive listing, publicly shared links, permission changes or full-Drive OAuth scopes are used.

The utility persists a reserved opaque folder ID **before creating it**, then separately reserves two distinct file IDs for the encrypted empty catalog and progress objects. It creates and reads back each object, checks the private folder/parent permission state and AES-GCM authentication, and never overwrites an existing valid object. Re-run the same state directory after a temporary failure; the reserved IDs, original keys, password hash, and any populated progress/catalog are preserved. Existing mismatched IDs, lost keys, corrupt metadata or changed permissions fail closed instead of creating duplicates or resets. Terminal output contains only neutral outcome messages, never tokens, keys or passwords.

Private state files (owner-only, never in Git):

- `drive-oauth.json` (authorized user refresh credential; only drive.file scope)
- `archive-key.b64` and `session-key.b64` (separate keys)
- `owner-password.hash` (salted scrypt representation for hosted owner sign-in)
- `provision-state.json` (reserved opaque IDs and key identity markers)
- `render-config.json` (IDs and paths, no raw secrets/passwords)

Render configuration mapping: `MOUNT_HUA_DRIVE_FOLDER_ID`, `MOUNT_HUA_CATALOG_ID`, and `MOUNT_HUA_PROGRESS_ID` from the private configuration file; provide the OAuth, archive-key and session-key files through the hosted reader's secret-file settings described in `HOSTED-READER.md` or that reader's explicit base64 secret-environment variants. Set `MOUNT_HUA_OWNER_PASSWORD_HASH` to the content of the owner-password hash file through Render's protected secret dashboard; the `_FILE` entry in `render-config.json` is a local path pointer, not an additional hosted setting. Do not send any key/hash/token in chat or store it in source control. Configure the exact canonical HTTPS origin and the hosted flags per `HOSTED-READER.md`. Never put credentials in browser code or plain deployment manifests.

## Publishing actual authorized chapters (not a demo)

The initial private catalog is intentionally empty. To add actual chapters, first produce a specifically authorized original/licensed, noncommercial edition using the existing AudioStudio/Mount Hua private production workflow. It must have completed the objective technical QA gate and atomically published a versioned private cache manifest. Then explicitly select **only** authorized chapter numbers from that private cache; this utility refuses a legacy chapter directory and never scans a raw novel repository.

```
python backend/provision_hosted.py --state-dir "C:\private\HostedProvision" publish --archive-root "H:\mount_hua_project\backend\data\cache\audiostudio-private" --chapter 1 --confirm-authorized-original-or-licensed --noncommercial
```

Repeat `--chapter` for only the particular authorized editions. The two confirmations are required and mean you have the rights to privately process/archive each selected source. Before any archive creation, all selected chapter pointers, manifests, media hashes, privacy/noncommercial flags and passing quality reports must match. The optional exact chapter text is included only if the existing private edition already contains an explicitly authorized, manifest-verified source artifact. The utility does not read or reconstruct legacy text. It encrypts/uploads each selected verified bundle through the dedicated same-app folder, reads back and authenticates the exact chapter/version before updating the catalog. An already verified compatible archive is reused. Existing catalog revisions cannot be silently replaced; differing chapter versions require separate explicit revision review. The reader sees new chapters only after a verified conditional encrypted catalog update. Existing progress is never modified. Publication can stop if the actual Drive API doesn't provide/accept the required conditional ETag; do not remove that safeguard or substitute a public link. A previously encrypted archive with a different key/folder must be explicitly migrated and verified rather than silently reused or rekeyed.

On-demand Colab processing remains a separate pipeline. This CLI publishes selected completed private editions only; it does not automatically start GPU jobs or create novel content. No actual data has been published by this development work. The real OAuth consent/browser exchange, Windows ACL behavior under the user's specific account, live owner-only folder creation and Drive conditional update still need authorized end-to-end verification. Run the mocked unit tests locally using `cd backend; python -B -m unittest discover -s tests -p test_provision_hosted.py`.