# Optional public board snapshots

Version 0.1.0 · 2026-12-01 UTC. Public sharing is disabled by default. Director does not provision hosting, change firewall rules, deploy a service, upload the live workspace, or publish anything when the export dialog opens.

ShotDeck deck exports are for private reference. Director excludes those original JPEGs from public snapshots. Local contact sheets carry the credit and reference-use notice. [ShotDeck image-use guidance](https://help.shotdeck.com/content/how-can-i-use-the-images-on-shotdeck/)

## Operator setup

An operator may separately provision an ordinary static web host with a dedicated writable directory and public HTTPS directory URL, then set both variables before launching Director:

```text
DIRECTOR_SHARE_DIR=/operator/provisioned/static/director
DIRECTOR_SHARE_BASE_URL=https://your-host.example/director/
```

On Windows the directory can be an absolute Windows path. The directory must already exist, must not be a symlink, and must be entirely separate from Director's application folder and private data directory. It cannot contain either of those folders, and cannot be nested inside them. Only the operator controls these settings; the browser cannot choose an arbitrary output directory or hosting destination. The URL must use HTTPS without embedded credentials, query, fragment, or traversal segments. Director checks configuration locally; it does not claim the external URL works or that TLS/hosting has been deployed.

The host should serve files statically, disable directory listing, and avoid long-lived caching of share directories. Set `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and an appropriate static-page Content Security Policy. Generated HTML also carries a restrictive CSP meta tag and noindex/nofollow/noarchive instructions. These are requests to browsers/search engines, not access controls. The host must not expose Director's private data folder, source tree, or local API. Keep static-host credentials and provisioning outside Director.

## Deliberate per-board publication

Open a canvas's export/share dialog. If hosting is configured, select one to 50 image frames, review the public title, and choose whether to include the selected frames' notes or the board's project notes. Notes are excluded by default. The selected frames retain the board's order. Direction-note cards and unrelated frames are not published. Publishing rejects stale board revisions so a changed selection must be reviewed again.

Confirm both publication rights and public visibility, then click **Publish selected snapshot**. A new, hard-to-guess link is created for each publication; existing snapshots do not silently update. Anyone who obtains that URL can view and copy the content. This is public, unlisted static hosting, not password protection or authenticated collaboration. Review recognizable people, personal details visible within the image itself and any notes before making them public.

Every included image needs an attribution. Source images must declare supported CC BY, CC BY-SA, CC0, or public-domain reuse rights, and retain the source's original license, attribution and source link. Personal imports need an explicit public-sharing permission/license recorded in their editable metadata; the default “Personal reference” label is insufficient. Confirming rights is the owner's assertion of permission, not an independent legal clearance. Existing privacy, personality and trademark rights are not waived by an image copyright license.

Each snapshot contains only:

- Escaped public title and chosen frame titles.
- The selected image bytes, with embedded EXIF/XMP/IPTC and other metadata removed.
- Attribution and license for each selected image. HTTP(S) source and license links appear when they have no credentials, query string or fragment. Use a canonical public credit URL to keep account-specific or signed links out of the snapshot.
- The optional notes explicitly selected for publication.
- A small standalone stylesheet and view-only HTML page.

No raw board JSON, prompts, chat history, private knowledge, absolute source paths, live database, account token or live workspace API is copied. External source links are ordinary user-clicked links with no-referrer protections; the snapshot makes no script, analytics, font, account or remote API requests. Embedded color profiles are removed with metadata, so public previews can differ slightly from the original color appearance. Metadata removal cannot remove personal information that is part of the visible image pixels.

An individual image is limited to 16 MiB, a snapshot to 64 MiB, and the workspace to 200 active snapshots. This bounds a publication operation. All generation is local filesystem work; the configured host exposes the resulting files according to its own provisioning.

## Revoke and preserve

Use **Revoke this link** and confirm. Director removes only its inventoried generated files from that token's directory and retains a private revocation record. It validates token format, directory containment and file types before deleting anything. Unknown operator-added files are preserved and reported; Director does not recursively clear the hosting root. Original library images and board contents are unchanged.

Revoking removes the host's origin files. If the operator changes the configured static directory, restore the original directory before revoking its snapshots. Revocation cannot recall files downloaded by viewers, third-party mirrors, screenshots or independently cached copies. The operator should purge a CDN/cache if one is configured. Deleting or editing a private board does not automatically revoke its snapshots; use the recorded links while the board exists, or the recorded token with the revoke endpoint. Private records persist at `<data-directory>/sharing.json`, outside the static host.

Snapshot ownership and its generated-file inventory are saved privately before the public directory becomes visible. If completion recording fails after files become visible, the durable record still permits revocation after restart. An interrupted record can remain marked `preparing`; check or revoke that link rather than assuming publication failed and repeating it.

## Local API and verification

**Replace link** moves a complete published snapshot to a fresh URL at the same configured origin. It preserves the previously selected frames, visible notes, and credits. If a change is interrupted, use **Finish replacing link** to resume or **Revoke this link** to remove Director’s files from the live snapshot directory. Director preserves unrelated host files and reports an ambiguous state if both snapshot directories exist. Previously downloaded or cached copies can remain outside that origin.

Read-only status is available at `GET /api/sharing/status`. Per-board records are at `GET /api/sharing/boards/<board-id>`. Publish with `POST /api/sharing/boards/<board-id>` using `frame_ids`, `title`, `include_notes`, `include_board_notes`, `expected_revision`, `confirmed: true`, and `rights_confirmed: true`. Send `confirmed: true` to `POST /api/sharing/rotate/<token>` or `POST /api/sharing/revoke/<token>`. All mutations use the existing local session token and Origin checks.

`static/sharing.js` exports `mountSharing(container, ctx, board)`. Mounting performs only a local read. All frame selections and permission boxes begin unchecked; publication is attached only to the form's submit event. No per-board permission is inherited from merely enabling the operator's host.

Tests use temporary directories and an independent loopback static HTTP fixture. They check snapshot retrieval and revocation, selected-frame privacy, escaping and safe links, rights/consent/revision gates, embedded-metadata removal, traversal rejection, preservation of unowned files, and the live local HTTP authorization route. No real public host or production share was created during development.
