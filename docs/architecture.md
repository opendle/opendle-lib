# Architecture

## Purpose

OpenDLE Lib contains reusable Python backend behavior and common backend
contracts. It reduces duplicate implementation and makes tested improvements
available to all OpenDLE projects.

The repository is public and source-available under FSL-1.1-ALv2. Each version
changes to Apache-2.0 on the license schedule. Repository content must not
contain secrets, credentials, private data, internal-only configuration, or
unpublished third-party material.

The package does not own product behavior. Each consumer keeps its routes,
domain policy, application configuration, data ownership, and service
composition.

## Package shape

The distribution name is `opendle-lib`. The Python namespace is `opendle`.
Source code uses the `src/` layout so a test cannot import an uninstalled copy
by accident.

Use a small top-level module for each cohesive capability. Public imports must
be deliberate. A module can use a private `_internal` package, but a consumer
must not import it.

Framework-neutral code is the default. A framework integration must be in an
isolated module. If it adds a runtime dependency, use an optional extra unless
the dependency is necessary for all consumers.

The public `opendle.provider_sessions` module validates optional session header
names and builds request header dictionaries from caller-owned session IDs.
It rejects reserved transport, authentication, and provider control names.
Consumers own configuration, ID creation, conversation lifetime, and transport.
The module has no provider endpoint rules or mutable request state.

The public `opendle.oidc` module contains a dependency-free confidential OIDC
client. It owns bounded discovery, code exchange, JSON Web Key Set reads,
RS256 ID-token verification, strict JSON, safe endpoints, PKCE, state, nonce,
issuer, audience, and token-time checks. It supports `client_secret_basic` and
`client_secret_post`. Consumers keep identity allowlists, authorization,
sessions, cookies, CSRF, routes, error mapping, and deployment secrets.

The optional `opendle.oidc_httpx` module supplies one bounded HTTPX transport
for these clients. It owns pre-read header checks, identity encoding, response
byte limits, redirect rejection, and safe HTTP errors. Hosts keep client
lifetime and phase timeout policy. The base package does not import HTTPX.

The public `opendle.local_auth` module creates and checks browser sessions
and bearer API tokens. It has no dependency. It gives a secret one time and
stores only the SHA-256 hash through the caller-owned `SessionStore`.

The optional `opendle.passkey` module runs WebAuthn registration, addition,
and sign-in with the `webauthn` package. It owns challenge creation, one-time
challenge use, the cookie binding check, origin and relying party checks, the
setup grant, and the last-passkey rule. The caller implements `PasskeyStore`
and keeps its schema and migrations. The module has no rate limit.

The optional `opendle.passkey_fastapi` module joins the two modules to
FastAPI. It owns the routes, the `__Host-` cookies, the same-origin check for
session writes, and the dependencies that accept a session or a bearer token.
The host owns the path prefix, the unit of work, and all other routes.
`sign_in` starts a session after a check that the host owns, for example a
password or an email link.

The optional `opendle.oidc_sign_in` module joins `opendle.oidc` to
`PasskeyAuth` for sign-in with a provider such as Google. It owns the start
and callback routes, the flow cookie with state, nonce and PKCE verifier, the
result codes, and the Google address authority rule. The host owns the
identity table, account creation, links, removal, and client secrets.

The public `opendle.pictures` module checks, versions, and caches small
uploaded pictures such as avatars. It has no dependency and no store. The
optional `opendle.pictures_fastapi` module reads a raw upload body and serves
the bytes over FastAPI. The host owns the routes, the access rules, and the
place of the bytes (a database row or a blob bucket).

The public `opendle.password` module stores a password as an scrypt hash with
its cost and salt in one text value. It has no dependency and no rate limit.
`opendle.passkey_testing` supplies a software passkey for consumer tests.

The public `opendle.blob_store` module stores files and raw bytes by SHA-256
through a caller-supplied S3 client and keeps a local cache with a byte limit.
It deletes the oldest cache files first. It has no dependency. The host owns
the bucket, the credentials, and the rule for when a local copy is not
necessary.

The public `opendle.audio_master` module masters a song recording with one
fixed FFmpeg profile and writes the master, a comparison decode of the source,
and a processing record. It has no Python dependency; it runs the `ffmpeg` and
`ffprobe` programs. The host owns the storage of the files and the review of
the master.

The public `opendle.emoji` module finds and counts emoji in a text with one
regular expression. It has no dependency. The host owns the storage of the
counts and the rule for which texts it counts.

The public `opendle.contracts` module contains general JSON-equivalent types
and RFC 8785 canonical JSON encoding. Ontology keeps compatibility aliases for
these imports. Strict JSON, bounded standard-library HTTP, normalized headers,
and cursor iteration are private shared client implementation modules. Public
Router and Ontology transport and error types stay separate.

The public `opendle.openrouter` module validates strict model identifiers and
selects one exact row from a bounded public catalog JSON snapshot. It validates
model fields only in the selected row, so a malformed unrelated model does not
block the selection. It rejects a malformed or duplicate selected row.
Snapshot-wide JSON safety bounds apply to all rows. The module returns
immutable source facts for canonical slugs, modalities, capabilities, bounds,
reasoning defaults, constraints, and exact typed USD price values and
conditional overrides. It applies allocation bounds before and after JSON
decoding. It does not fetch a catalog, select a provider connection, map a host
contract, authorize an HTTP endpoint, apply a transaction, or infer a fact
that the catalog does not support. Stable errors do not include a model
reference or catalog content.

The public `opendle.router` module contains provider-neutral model messages,
tool parts, selectors, usage values, model call results, and the model caller
protocol. An exact provider-model selector identifies one configured provider
connection and wire model.

The public `opendle.router_client` module contains the dependency-free official
Python client for the native Router API. One client binds one private backend
service key to the Router base URL. It covers workspaces, assignments, service
keys, provider-model discovery, synchronous and streamed model calls,
embeddings, media jobs and content, and statistics. It does not expose global
administrator, provider-specific, compatibility, model-call recovery, or
hosted-agent operations.

The client sends the service key only in the `Authorization` header. Its
representations and client-created errors do not contain the key. It does not
follow redirects or retry accepted model, embedding, or media requests. A
transport loss after provider work can start has an uncertain result. The
client applies caller-selected response and pagination bounds. It parses the
closed native JSON and server-sent event contracts into typed values.

The public `opendle.harness` module contains the stateless multi-turn loop. It
accepts immutable caller-owned state and returns new state. The caller owns the
transport, tools, durable storage, authorization, effects, recovery, and domain
links. The module has no consumer import and no framework or data-store
dependency. Its in-memory store has finite limits and is only for tests or
short-lived processes.

The client can supply the harness model-caller port. The harness sends one
model call for an exact sticky route. It can send a
separate assignment call after a failure before visible output. The assignment
call carries an explicit exclusion for the failed sticky route. A transport
adapter must enforce this exclusion. A failure after visible output or an
uncertain failure stops the loop.

Model compaction uses a caller hook and the exact preceding successful route.
It does not resolve an assignment or use fallback. The hook must preserve the
system and tool prefix and the active compatible suffix. A selected failure
policy either stops or applies deterministic bounded pruning.

The public `opendle.ontology` module contains the dependency-free dynamic
Ontology HTTP client. One client has one service scope and one private service
key. Workspace operations require an explicit workspace API name. Only the
accepted service bulk operation can name more than one workspace. The module
uses the standard-library HTTP transport by default and accepts a small
transport port for tests or host integration. It does not import an Ontology
server, framework, data store, or generated service types.

The client sends a service key only in the `Authorization` header. It does not
log. Its representations and client-created exceptions redact the key. It
uses deterministic query and request encoding, caller-bounded cursor pages,
RFC 8785 value fingerprints, calculated file integrity headers, exact file
downloads, and stable typed public HTTP errors. It does not retry a mutation,
change a public limit, or add cancellation or receipt behavior.

The file-name upload header is ASCII `u8.` followed by canonical unpadded
Base64URL of the exact UTF-8 file-name bytes. The client validates the decoded
name rules before it encodes the header. It does not normalize Unicode or send
a legacy raw file name.

The client applies a finite byte bound to each successful response before it
parses or returns the body. The standard-library transport reads at most one
byte beyond that bound. A custom transport response has the same client check.
The response schemas bound page items and individual values, but they do not
define one aggregate encoded-byte maximum. The default bound is 16 MiB, which
is above the accepted 10 MiB managed-file maximum. A host can select a larger
positive integer when a bounded schema can produce a larger response. There is
no unbounded mode.

The public `opendle.ontology_agent` module contains compact YAML helpers. One
helper instance has one explicit service and workspace scope. Optional detail
is caller-selected, and each result has a strict byte bound. The helpers use
only the JSON-equivalent YAML subset. They do not define an agent protocol,
authorization model, or ontology-specific static type. Detail selection acts
only on recognized public response envelopes and property occurrences. It does
not remove fields with the same names from structured property values.

## Extraction rule

Shared syntax is not sufficient evidence for a shared abstraction. Extract
code only when the consumers also need the same behavior, invariants, and
change lifecycle. Prefer a clear local implementation when the domains can
diverge.

When an extraction starts, preserve behavior with tests in the source project.
Move or reproduce the relevant tests here. Update all affected consumers and
run their applicable checks before delivery.

## Compatibility

The initial version is `0.0.0`, and the first development releases will remain
below version 1.0. Even before version 1.0, an agent must identify breaking
changes, record the reason, and update all known consumers in the same work.

The supported runtime is Python 3.14. The package ships a `py.typed` marker.
Public code must pass strict static analysis.

Each consumer depends directly on the Git `main` branch. Its lock records the
resolved commit for reproducibility. A shared-library change refreshes each
affected consumer lock and runs its strict type check. This check detects a
changed signature, return type, or public type before runtime.

## Quality

The user requested shared development cache control for Router and Ontology
on 2026-09-07. The separate, dependency-free `@opendle/dev-tools` Node package
owns this Vite integration. It does not enter the Python wheel or change the
Python runtime contract. See [decision 0002](decisions/0002-share-development-cache-control.md).

The repository uses Ruff, Pyright, Mypy, pytest, coverage, pip-audit, Hatchling,
and Twine. The lock file and exact development versions make local and CI
checks reproducible. `[tool.uv] exclude-newer = "14 days"` in
`pyproject.toml` prevents selection of releases that are less than 14
complete days old. `uv.lock` records this relative span, so the lock stays
valid as time passes. `scripts/dependency-age-gate.sh check` rejects a lock
without a span of 14 days or more.

Dependabot (`.github/dependabot.yml`) opens one weekly grouped pull request
for each ecosystem (`uv`, `npm`, `github-actions`) and one grouped pull
request for security updates. Its 14-day cooldown applies the same rule,
because Dependabot does not read `exclude-newer`.

Pyright package verification rejects an unknown or ambiguous public type. It
also rejects a public function or class without documentation. This package
check and consumer type checks form the static compatibility gate.

CI builds both the source archive and wheel. It validates package metadata and
runs the complete repository check.

`opendle.public_http` is an optional HTTPX adapter. It owns public IP checks,
DNS address pinning, and verified transport identity. Product code retains
content policy, redirect bounds, response byte bounds, authorization, and
operation deadlines. The adapter uses the HTTPcore socket backend boundary so
TCP addresses cannot change after validation while Host, TLS SNI, certificate
checks, and pool origins continue to use the original hostname. Its isolated
HTTPX pool adapter is tested against the exact optional dependency versions.


The public `opendle.reasoning` module builds effort, nested effort, thinking
switch, and native switch parameters. It applies a system token or a
direct-answer instruction once to one system message. Hosts own model state,
strategy resolution, common-level mappings, request assembly, and transport.
It shares the protocol behavior needed by Router and the FJ2 thinking controls.

The `opendle.mail` module uses `smtplib` and `email` from the standard
library. It always uses TLS and rejects line breaks in headers. A failure
raises `MailError` with the server name and the error type only, so a server
reply cannot show a credential. The host owns the recipients, the message text
and the retry policy.
`opendle.mail_template` keeps the email design in one place: the host gives
structured content and a brand, never HTML. One content gives the text and
the HTML part, so the two parts cannot differ. Content pictures go in the
message as `multipart/related` parts, not as remote URLs: a private picture
needs no public route, and clients show inline parts without a remote image
prompt.

The optional `opendle.web_push` module validates browser push destinations
and encryption keys, derives VAPID keys with a separate HKDF context, and uses
`pywebpush` for payload encryption and delivery. The host owns storage,
permissions, notification rules and delivery timing.

The public `opendle.rate_limit` module provides a thread-safe, bounded-memory
sliding-window counter and case-insensitive client IP header extraction. It has
no dependency. The host owns limit rules, key naming, proxy trust boundaries,
and HTTP error responses.

The public `opendle.pow` module creates, solves, and verifies SHA-256 HMAC
proof-of-work challenges with scoped expiration and optional bounded replay
protection. It has no dependency. The host owns secrets, difficulty, lifetimes,
and transport endpoints.
