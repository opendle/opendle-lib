# OpenID Connect client

`opendle.oidc` supplies a dependency-free confidential OpenID Connect client.
It does not define host authorization or browser-session policy.

## Client flow

Create one `OidcClient` with an exact issuer, client ID, client secret, and
redirect URI. Select `OidcClientAuthenticationMethod.CLIENT_SECRET_BASIC` or
`CLIENT_SECRET_POST` to match the provider registration.

1. Call `discover()` and keep the returned `OidcMetadata` for the flow.
2. A host that must check key availability before it sends a one-use code can
   call `fetch_signing_keys()` and keep its immutable `OidcSigningKeys` result.
3. Call `authorization_url()` with caller-generated state, nonce, and PKCE
   verifier values.
4. The host must validate and consume its state before it exchanges the code.
5. Call `exchange_code()` with the code and the same PKCE verifier.
6. Call `verify_id_token()` with the returned token, expected nonce, and the
   preflight key snapshot. A host that does not supply a snapshot gets a new
   bounded key read.
7. Apply host authorization to the verified issuer and subject.

The verified result contains the issuer, subject, audiences, issue time,
expiry time, and a read-only claims mapping. The client validates RS256, the
exact signing key, issuer, audience, authorized party, expiry, issue time,
optional not-before time, and nonce.

## Transport and bounds

The default transport uses the Python standard library. It disables proxy
environment variables, does not follow redirects, and reads no more than one
byte above the selected document limit. It validates response status, header
count, header bytes, critical duplicate headers, content length, media type,
UTF-8 JSON, duplicate JSON keys, non-finite numbers, and Unicode text.

A host can inject an `OidcTransport`. The transport must not follow redirects
or use an untrusted proxy. It must bound response headers and bytes before it
returns. It must not log request headers, request bodies, provider response
bodies, or URL query values. The client applies the same response and document
checks to an injected transport. Client-created errors do not contain the
client secret, provider response content, token content, or transport error
text.

## HTTPX transport

Install `opendle-lib[oidc-httpx]` to use
`opendle.oidc_httpx.HttpxOidcTransport`. It is the common HTTPX transport for
Ontology and Router. The dependency-free client remains available.

The transport checks header count, header bytes, duplicate critical headers,
and Content-Length before it reads the body. It requests identity encoding
and rejects compressed responses before it reads the body. It checks each
body chunk before it adds the chunk to the response. It does not follow redirects. HTTPX
errors become fixed `OidcTransportError` messages without provider content.

Supply `transport` for an injected HTTPX transport. By default, each request
creates and closes an HTTPX client with environment proxies disabled. A host
can instead supply `client` and own its lifetime. That client must have
`trust_env=False`. An optional `httpx.Timeout` keeps host phase timeouts.
Set `maximum_response_bytes` to the host document bound.

## Host-owned policy

The host must keep these controls outside the shared client:

- administrator or user allowlists;
- grants, roles, and permissions;
- OIDC state storage and replay prevention;
- local sessions and revocation;
- cookies, CSRF, and allowed origins;
- return-path rules and route behavior;
- application error mapping and audit records;
- client-secret storage and deployment configuration.

## Provider sign-in with FastAPI

Install `opendle-lib[oidc-sign-in]` to use `opendle.oidc_sign_in`. It adds
sign-in with an OpenID Connect provider to `opendle.passkey_fastapi`.

1. Create one `SignInProvider` for each provider. `google_provider` sets the
   Google issuer, the scopes `openid email profile`, and the account choice.
   The redirect URI is `<origin><mount prefix>/<provider id>/callback`.
2. Create `OidcSignIn` with the `PasskeyAuth` of the site, the providers, and
   two host callbacks. `resolve_user` returns the user ID of an
   `ExternalIdentity`. `link_identity` adds an identity to the signed-in
   user. A callback raises `SignInRefused(code)` to stop the flow.
3. Mount `router()`. `GET /{provider}/start?intent=sign-in` or
   `intent=link` sends the browser to the provider.
   `GET /{provider}/callback` checks the answer and starts the session.
4. Show a button for each item of `views()`. Without providers, show none.

The flow keeps the state, nonce, and PKCE verifier in one `__Host-` cookie
for 10 minutes. Each callback answer removes the cookie, so a state is good
for one callback. Each answer is a redirect to `signed_in_path` or
`linked_path`. A result code goes in the fragment, for example
`/#sign-in=cancelled`: `linked`, `cancelled`, `expired`, `failed`,
`signed-out`, `refused`, or a host code. A session that the store refuses,
for example for a locked user, gives `refused`.

`ExternalIdentity.email` is an address that the provider verified.
`trusted_email` is an address that the provider is the authority for now.
Only `trusted_email` can join an identity to a known user with that address.
`google_trusted_email` accepts a verified `gmail.com` address and a verified
address of the Google Workspace domain in the `hd` claim. Key the identity
on `issuer` and `subject`, not on the address.

The host keeps the identity table, account creation, link conflicts,
identity removal, rate limits on the routes, and the client secret.
