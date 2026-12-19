# OpenDLE Lib

OpenDLE Lib is the shared Python backend library for OpenDLE projects. It will
reduce duplicate code in `fj2`, `crewday`, `llmrouter`, `ontology`, `xbot`, and
future projects. `opendle-ui` has the same role for shared React frontend code.

This repository is public and source-available under FSL-1.1-ALv2. Each
version changes to Apache-2.0 on its license schedule. The current FSL version
is not an open-source release.

The package supplies a dependency-free OpenID Connect confidential client. It
validates canonical 256-bit Base64URL controls, creates RFC 7636 S256
challenges, and builds bounded authorization-code URLs. It also validates
discovery data, sends code exchanges with `client_secret_basic` or
`client_secret_post`, reads bounded JSON Web Key Sets, and verifies RS256 ID
token signatures and claims. Its standard-library transport does not follow
redirects. A host keeps its authorization, allowlists, sessions, cookies, and
CSRF policy. See `docs/oidc.md`.

General JSON contract values and RFC 8785 canonical JSON are available from
`opendle.contracts` and the top-level `opendle` package. The old
`opendle.ontology` imports remain compatibility aliases.

`opendle.provider_sessions` supplies `validate_session_header_name` and
`build_session_headers` for configurable provider session headers. A blank
header name disables the header. A configured name must be a non-reserved HTTP
token of at most 255 characters. The session ID must contain 1 to 255 printable
ASCII characters without whitespace. Invalid names and IDs raise `ValueError`.
The caller owns provider settings, session ID creation, conversation lifetime,
and request transport. Add the returned dictionary to each provider request.

The package also supplies the official dependency-free Python Router client,
provider-neutral Router model contract values, and a stateless multi-turn
harness. One client binds one private backend service key to the complete
native service-key API surface. The harness uses caller-owned conversation
state, tools, storage callbacks, and the client model-caller port. It supports
exact sticky routes, bounded pruning, and pinned model compaction. It does not
execute in Router and does not own durable storage. See `docs/router-sdk.md`
and `docs/router-harness.md` for the public APIs.

The package supplies a dependency-free parser for one selected model in a
public OpenRouter catalog snapshot. It accepts strict model identifiers and
supported HTTPS `openrouter.ai` model URLs. It validates fixed input,
container, field, and number bounds before and after JSON allocation. It maps
and validates model fields only in the exact selected row, and it rejects a
duplicate selected row. Snapshot-wide JSON safety bounds still apply to all
rows. It returns immutable typed source facts, including canonical slugs,
reasoning defaults, typed prices, and conditional price overrides. The caller
owns the catalog HTTP request, deadline, authority, cache, and product mapping.

The package supplies a dependency-free dynamic Ontology client. One client
binds one service API name and one backend-only service key. It has one method
for each operation that accepts a service key in the accepted Ontology OpenAPI
contract. It supports exact JSON and safe YAML ontology requests, bounded
cursor pages, value fingerprints, managed file transfer, and stable typed HTTP
errors. The key goes only in the HTTP `Authorization` header. Client and error
representations do not contain it. Successful response bodies have a finite
caller-configurable byte bound. The default is 16 MiB, which accepts the full
10 MiB managed-file limit. A caller that needs a larger bounded JSON response
can set `maximum_success_response_bytes` to a larger positive integer.
File uploads encode the exact UTF-8 file name as canonical unpadded Base64URL
after the ASCII `u8.` marker. The client does not normalize Unicode.

`OntologyAgentHelpers` binds the client to one explicit workspace. It can
return deterministic compact YAML for object, link, query, graph, and
changed-since results. Timestamps and expanded bags are opt-in. Each complete
YAML result has a caller-selected byte bound. These helpers are normal SDK
calls. They do not define an agent protocol or generate ontology-specific
types.

```python
from opendle import OntologyAgentHelpers, OntologyClient

client = OntologyClient(
    base_url=configuration.ontology_url,
    service_api_name=configuration.ontology_service,
    service_key=configuration.ontology_service_key,
    maximum_success_response_bytes=16_777_216,
)
helpers = OntologyAgentHelpers(client, workspace_api_name="conversation-42")
object_yaml = helpers.get_object_yaml("message-1")
```

Do not commit secrets, credentials, tokens, private data, internal-only
configuration, or unpublished third-party material.

## Package contract

- Distribution name: `opendle-lib`
- Import namespace: `opendle`
- Python: 3.14 only
- Runtime dependencies: none at this stage
- License: FSL-1.1-ALv2

The package starts at version `0.0.0`. Use pre-1.0 releases while the public
API can still change. Record a breaking public API change and update all known
consumers in the same work.

A project that imports `opendle` must depend directly on the latest `main`
branch:

```toml
dependencies = [
  "opendle-lib @ git+https://github.com/opendle/opendle-lib.git@main",
]
```

The consumer lock records the resolved Git commit. Refresh that lock after an
applicable library change.

## Development

The separate Node package `@opendle/dev-tools` supplies
`developmentFreshness` from `@opendle/dev-tools/vite`. Router and Ontology use
it through `git+https://github.com/opendle/opendle-lib.git#main`.
It sets `Cache-Control: no-store` on development and preview responses, gives
each development server a new dependency cache key, and reloads clients when
configured shared build directories change. Pass absolute paths through
`watchDirectories`. The host must deliver current shared files, for example
with Docker bind mounts. This helper does not build or copy shared packages.
Production builds keep Vite content-hashed assets. No Python dependency or API
changes. Run `npm test` to check the Node helper.

Install the exact locked environment:

```bash
./scripts/dependency-age-gate.sh sync
```

Add or remove a dependency through the age gate:

```bash
./scripts/dependency-age-gate.sh add PACKAGE
./scripts/dependency-age-gate.sh remove PACKAGE
```

`pyproject.toml` sets `[tool.uv] exclude-newer = "14 days"`. uv does not
select a release that is less than 14 days old. Dependabot opens weekly
grouped update pull requests with a 14-day cooldown.

Run all repository checks:

```bash
./scripts/check-repository.sh
```

The checks use strict Pyright and Mypy analysis. They also verify that each
public library symbol has a complete type and documentation contract. A
consumer must run its strict type check after it refreshes the library lock.

Use `uv` for dependency changes, commands, builds, and tools. Do not use
`pip`, `pipx`, Poetry, or a manually created virtual environment. Use
`uv run --frozen` for a command that uses the locked project environment.

## Repository map

- `src/opendle/`: public Python package
- `tests/`: package and behavior tests
- `docs/architecture.md`: package boundaries and evolution rules
- `docs/oidc.md`: shared OpenID Connect client API and provider sign-in
- `docs/router-harness.md`: Router contract and harness public API
- `docs/router-sdk.md`: official native Router Python client API
- `docs/shared-library-roadmap.md`: planned reusable backend capabilities
- `docs/decisions/`: accepted architecture decisions, including the shared
  passkey, session, and blob storage decision
- `scripts/`: deterministic repository checks
- `.claude/skills/`: reusable agent workflows

Read `AGENTS.md` before a change.

## Public HTTP destinations

Install `opendle-lib[public-http]` to use
`opendle.public_http.PinnedHTTPTransport` and `AsyncPinnedHTTPTransport` with
HTTPX. Set `trust_env=False` on the client. The transports reject any DNS
answer set that contains a non-public address and connect to a checked numeric
address. They retain the original URL for Host, TLS SNI, certificate checks,
and connection pooling. Each new connection, including redirect destinations,
gets this check. Callers retain redirect limits, authorization, content rules,
response byte limits, and operation deadlines.

`PinnedNetworkBackend` supports a resolver, socket factory, and optional
`ContinuationGuard` for an existing caller-owned operation deadline.
`DeadlineNetworkStream` applies that deadline to socket and TLS operations.
`SSRFError` rejects non-public destinations; network failures use HTTPX errors
when sent through the transports. `is_private_ip` classifies numeric addresses.
The optional adapter supports HTTPX 0.28.1 and HTTPcore 1.0.9; the dependency-free
base package does not import it.

## Passkey sign-in, sessions, and API tokens

`opendle.local_auth` has no dependency. `LocalSessions` creates browser
sessions and bearer API tokens and checks them. The caller implements
`SessionStore`; the store gets only SHA-256 hashes.

Install `opendle-lib[passkey]` to use `opendle.passkey.PasskeyService`. It
runs registration, addition, and sign-in ceremonies with discoverable
credentials, required user verification, and no attestation. Registration
needs a one-time setup grant from `create_setup_grant`; a grant for a current
user ID adds a recovery passkey. The caller implements `PasskeyStore`. A
refused operation raises `AuthError` with a stable `reason`. The service
raises it before it writes a user, passkey, or session record, so the caller
can commit and keep the used challenge used.

Install `opendle-lib[passkey-fastapi]` to use
`opendle.passkey_fastapi.PasskeyAuth`. Give it a `PasskeyConfig`, a store
factory that returns a context manager for one unit of work, and a cookie
prefix. `router()` returns the routes for `/session`, `/register`, `/login`,
`/logout`, `/passkeys`, and `/tokens`. `principal` and `session_principal`
are request dependencies for host routes. A session request that is not safe
must have the configured `Origin`. There is no rate limit. After its own check,
for example a password or a one-time email link, a host calls `sign_in` to
start the browser session of that user.

Install `opendle-lib[oidc-sign-in]` to use `opendle.oidc_sign_in.OidcSignIn`.
It adds sign-in with an OpenID Connect provider to `PasskeyAuth`.
`google_provider` configures Google. The host maps each verified identity to
a user and owns account creation and links. See `docs/oidc.md`.

`opendle.password` hashes a password with `hashlib.scrypt` and a new salt, and
checks it in constant time. It has no dependency. A new password must have
from 12 to 256 characters. A check without a stored hash does the same work,
so an unknown account takes the same time. The host stores the hash and owns
the account identifier.

`opendle.passkey_testing.SoftPasskey` answers WebAuthn options in tests, so a
consumer can test its store and routes without a browser.

## Blob storage

`opendle.blob_store.BlobStore` stores files and raw bytes under their SHA-256
in an S3 bucket and keeps a local cache with a byte limit. Pass an S3 client
such as `boto3.client("s3", ...)`; the library does not import a vendor
package. `put_file` and `put_bytes` upload only new content. `local_path` and
`read_bytes` download a missing blob. The cache deletes the oldest files first
and keeps the blob of the current call. `drop_local` deletes a local copy when
the host does not need it. `delete` removes the bucket object and its local
copy. This requires a client with `delete_object(Bucket=..., Key=...)`. The
host must check all references before deletion. A bucket error keeps the local
copy. A repeated delete is safe.

## Workspace links

`opendle.workspace_links.workspace_link(path, workspace_id)` adds
`workspace=<workspace ID>` to an app path or URL, after the other query
parameters and before the `#fragment`. A link with a `workspace` parameter
stays as it is. An application adds it to each link that it sends (alerts,
push messages, emails), so the link opens in its workspace while another
workspace is current. The web app reads it with `WorkspaceLinkGate` of
`@opendle/ui`.

## Song mastering

`opendle.audio_master.master(source, out_dir)` masters a song recording with
the FFmpeg profile `light-balanced-v2`: a 28 Hz high-pass, a +3 dB bass shelf
at 90 Hz, a -1.5 dB cut at 300 Hz, a +2 dB treble shelf at 10 kHz, stereo
width 1.12, 2:1 glue compression, a -12 LUFS target, and a 4x oversampled
limiter with a -2 dBTP ceiling. It writes `master.wav` (24-bit PCM),
`original.wav` (a 32-bit float decode of the source with the same sample
count, for an A/B comparison), and `processing.json` (hashes, filters,
measurements). A folder with a master of the same source is reused; another
folder that is not empty is refused. The module also gives the loudness
measurement and the filter chains for hosts that make their own mixes. It
runs `ffmpeg` and `ffprobe` from `PATH` and raises `AudioError`.

## Byte counts

`opendle.sizes.format_bytes(size)` writes a byte count in decimal units for
people, for example `1.5 GB`. It uses the largest unit that keeps a value of
1 or more and one decimal place at most.

## Uploaded pictures

`opendle.pictures` checks and versions small uploaded pictures such as user
and workspace avatars. It has no dependency. `read_picture` reads an upload
body from an async iterable of chunks, stops as soon as the body passes the
limit (256 KiB by default, `PICTURE_MAXIMUM_BYTES`), and accepts only PNG,
JPEG, and WebP by their first bytes. It raises `PictureTooLargeError` or
`PictureTypeError`, both `PictureError`. `Picture.version` is a 16-character
URL-safe hash of the bytes: give it in the picture URL (`?v=<version>`).
`picture_cache_control` lets a browser keep the current version for one year
and makes it ask again for an old or missing version.

Install `opendle-lib[pictures-fastapi]` to use `opendle.pictures_fastapi`.
`read_picture_upload(request)` reads the raw request body and answers 413 or
415. `picture_response(...)` serves the bytes with the cache rule and
`X-Content-Type-Options: nosniff`, or answers 404 when the store has no bytes.
The host owns its routes, access rules, and store.

## Emoji counts

`opendle.emoji.emoji_counts(text)` returns each emoji of a text with its
number of uses, in the order of the first use. One emoji keeps its skin tone,
its tags and its joined parts. Flags and keycaps are one emoji. A symbol that
shows as text by default, such as `©`, counts only with U+FE0F or a skin tone
after it. `EMOJI_PATTERN` is the same expression with ASCII escapes only, so
PostgreSQL can use it in SQL.

## Higgsfield image requests

Install `opendle-lib[higgsfield]` to use `opendle.higgsfield.generate_image`.
Pass a caller-owned `httpx.Client`, the combined `KEY_ID:KEY_SECRET`, model ID,
and model arguments. The function submits once and polls for image URLs. It
returns `HiggsfieldImageResult` with `image_urls`, `request_id`, and `payload`.
The default deadline is 300 seconds with a two-second polling interval.

The client builds the documented `/requests/{request_id}/status` URL on the
configured HTTPS endpoint. It ignores response-supplied status URLs, so host
aliases cannot redirect credentials. It disables redirects.
`HiggsfieldGenerationError` reports `failed`, `nsfw`, or `canceled`.
`HiggsfieldProtocolError` rejects invalid responses. `HiggsfieldTimeoutError`
retains accepted request metadata for recovery. Protocol errors retain the
accepted request ID. HTTPX errors propagate with a request ID traceback note
after submission. Do not resubmit after an uncertain timeout.
Each network phase has a timeout; the
operation deadline is checked between requests. The host owns model settings,
moderation policy, image downloads, storage, and transport configuration.

See the [official request lifecycle](https://docs.higgsfield.ai/docs/concepts/requests)
and [retry guidance](https://docs.higgsfield.ai/docs/concepts/errors).


`opendle.reasoning` builds structured text-endpoint reasoning parameters and
applies a system-token policy without changing caller-owned requests. Hosts
supply the selected transport strategy, common level, and exact mapped value.
Hosts keep model configuration, inheritance, adapter defaults, and message
composition. The module has no framework or transport dependency.

`opendle.mail` builds UTF-8 plain text messages, or text and HTML messages,
and sends them through an SMTP submission server with STARTTLS or implicit
TLS. It verifies the server certificate. It has no dependency. Error text and
the settings representation do not contain the password. The caller owns
recipients, text and retries.

`opendle.mail_template` renders one branded email layout from one
`EmailContent`: a label, a heading, paragraphs, one main button, an optional
outlined secondary button after it, a preview card, sections of rows with links, a note and a footer. The preview card shows
a picture, a title, a short text and one row with a small picture for each
item. The HTML part and the text part come from the same content. The message
carries each PNG, JPEG or GIF picture as an inline `cid:` part, so the client
shows it without a remote request. The HTML uses tables and inline styles for the common
email clients and has dark colors for clients that support them. The module
escapes each value and accepts only HTTP and HTTPS links. The host supplies
the brand (name, URL, PNG logo, accent color, fonts) and the content.

`opendle.web_push` supplies validated browser subscriptions, stable VAPID
keys derived from a caller-owned secret and context, and encrypted Web Push
delivery. Install the `web-push` extra. It accepts the Chrome, Firefox, Apple
and Windows browser push services. The caller owns permission, subscription
storage, notification text, authorization and delivery timing. HTTP 404 or 410
means that the subscription must be removed.

## Rate limiting

`opendle.rate_limit` supplies `MemoryRateLimiter`, `RateLimitRule`,
`RateLimitDecision`, and `client_ip` with no dependency. `MemoryRateLimiter`
uses a thread-safe sliding-window counter with bounded LRU key storage. A
rejected check does not increase the counter and returns a `retry_after` value
of at least 1 second. `client_ip` reads `cf-connecting-ip`, the first non-empty
value in `x-forwarded-for`, `x-real-ip`, or `remote_addr` without case
sensitivity. The host owns rules, key composition, trust boundaries, and HTTP
responses.

## Proof of work

`opendle.pow` supplies self-contained SHA-256 HMAC proof-of-work challenges
and replay protection with no dependency. `create_challenge` signs a scoped,
expiring challenge with a key derived from the caller secret. `verify_solution`
validates fields, scope, expiration, signature, hash, and optional replay
claims through `ReplayStore` or `MemoryReplayStore`. `solve_challenge` solves a
challenge in Python tests and CLI clients. The host owns secrets, difficulty,
lifetimes, and HTTP endpoints.
