# Mimir private synthetic staging

The container runs the merged Canonical Research workspace on synthetic XAUUSD data. It does not allow chat/model calls, external data fetches, uploads, or broker execution. Data and results are temporary; export results to keep them. Do not import licensed or personal data in this mode.

Build without publishing an image:

```sh
docker build -f deploy/Dockerfile -t mimir-staging .
```

Create a random API token (at least 32 characters) in your hosting secret store. Do not commit or paste it into a build argument. For a local test, pass an environment variable already set in the current shell by name only:

```sh
docker run --rm --read-only --tmpfs /tmp -p 127.0.0.1:8080:8080 \
  -e MIMIR_BIND=0.0.0.0 -e MIMIR_API_TOKEN mimir-staging
```

For remote staging, put the service behind an identity-aware HTTPS gateway that allows **only the owner's account**. Do not deploy anonymously, bypass this gateway, enable public sharing or publish the image. Set `MIMIR_BIND=0.0.0.0` inside the private container, `PORT` to the internal listener, and `MIMIR_ALLOWED_ORIGINS` to the exact external HTTPS origin (no wildcard or trailing slash). The gateway should preserve the application's bearer authorization. If no qualifying gateway/account exists, keep the local-only test above.

## Acceptance

1. In logged-out Safari, verify that the app and its private routes are not available.
2. Sign into the gateway as owner, open the app, tap **Unlock API** and enter the runtime token.
3. Open **Research → Synthetic Mimir demo → long-5-bar-benchmark**. Use the fictional micro profile and $1,000 in simulated equity.
4. Run the backtest, confirm the synthetic label, and export the ledger. Reload and check that the app token is not retained in browser storage.
5. Confirm the service does not need live financial credentials, external quotes, or paid model keys. Do not make a platform release or connect a broker as part of staging.

## Render Free (synthetic test only)

Use a Hobby workspace with no payment method and the root `render.yaml` Blueprint
on this branch. It provisions one Free Docker web service, no storage, no paid
resources, and no automatic code deployments. Check the provider's terms and the
price on screen before proceeding. Paste a password-manager-generated random
32–128 character URL-safe value (letters, digits, hyphens and underscores) for
`MIMIR_API_TOKEN` in the Render dashboard only. Never share or reuse that value.

Render terminates HTTPS. The staging container requires its owner gate and uses
Render's exact HTTPS hostname for the browser API origin. On the HTTPS service
URL, sign in as `owner` with the generated value. Then enter the same value in
**Unlock API**. No other person should know it. The public service hostname and
a minimal liveness check are discoverable; the app, its assets and data are
credential-gated. Use a private Safari tab on shared devices and close it after
testing. To revoke access, rotate the environment secret and redeploy.

The demo supports canonical backtests and exports only; other research panels
may appear but are intentionally not enabled in this deployment. The free
instance wakes on demand after idling and discards server-side data on restart.
