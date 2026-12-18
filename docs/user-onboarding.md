# User onboarding

Authorizing a user to use the production API (`https://sentiment-api.vipani.ai`) through the Chrome extension takes **two** independent steps. Both are required: the OAuth consent screen is a gate in front of the application's email allowlist.

1. Add the user as a **Google OAuth test user** (so they can obtain an ID token at all).
2. Add the user's email to **`AUTH_ALLOWED_EMAILS`** (so the backend authorizes the token).

Use real email addresses only in the live systems below — never commit them to the repository.

## Prerequisites

- Access to the Google Cloud project's **OAuth consent screen** configuration (to manage test users).
- `kubectl` access to the GKE cluster and the `default` namespace (to edit the ConfigMap).

## Step 1 — Add the user as a Google OAuth test user

The OAuth consent screen is in **Testing** mode, which limits sign-in to a list of test users (max 100). In the Google Cloud console:

1. Open **APIs & Services → OAuth consent screen**.
2. Under **Test users**, choose **Add users**.
3. Enter the user's Google account email and save.

Without this step the user cannot complete Google sign-in, and the extension never receives a token.

> If access needs to widen beyond a small group, the alternative is to **publish** the OAuth app rather than keep adding test users. That is a larger decision (verification, scopes) and is out of scope here.

## Step 2 — Add the email to the allowlist (`AUTH_ALLOWED_EMAILS`)

The allowlist lives in the ConfigMap `sentiment-api-config` in the `default` namespace — **not** in source control. Append the new email to the existing comma-separated value (do not drop existing entries).

Inspect the current value first:

```bash
kubectl get configmap sentiment-api-config -n default \
  -o jsonpath='{.data.AUTH_ALLOWED_EMAILS}{"\n"}'
```

Patch it, preserving every existing entry and appending the new one:

```bash
# Replace the whole comma-separated value: existing entries + the new email.
NEW="<existing,comma,separated,emails>,<new-user@example.com>"
kubectl patch configmap sentiment-api-config -n default --type merge \
  -p "{\"data\":{\"AUTH_ALLOWED_EMAILS\":\"$NEW\"}}"
unset NEW
```

> Patch only the `AUTH_ALLOWED_EMAILS` key. Do **not** change `AUTH_MODE`, `AUTH_AUDIENCES`, or any other key as part of onboarding.

## Step 3 — Roll the Deployment so the new value reaches the pods

The allowlist is read from the environment at container startup (`envFrom` the ConfigMap), so a running pod does **not** pick up the change until it restarts:

```bash
kubectl rollout restart deployment/sentiment-api -n default
kubectl rollout status  deployment/sentiment-api -n default --timeout=240s
```

## Step 4 — Verify

Confirm the new pod is Ready and that the **effective** allowlist in the running container contains every expected entry (emails are configuration, not secrets):

```bash
POD=$(kubectl get pods -n default -l app=sentiment-api \
  -o jsonpath='{.items[0].metadata.name}')
kubectl get pods -n default -l app=sentiment-api \
  -o jsonpath='{.items[0].metadata.name} ready={.items[0].status.containerStatuses[0].ready}{"\n"}'
kubectl exec "$POD" -n default -- printenv AUTH_ALLOWED_EMAILS | tr ',' '\n'
```

Then have the user sign in through the extension (with `BACKEND = "production"`) and analyze a video — a successful `200` confirms both gates are correctly configured.

## Removing a user

Reverse both steps: remove the email from `AUTH_ALLOWED_EMAILS` (patch + rollout restart as above) and remove them from the OAuth test users. Removing the allowlist entry is what immediately denies API access; after the rollout, that user's tokens receive `403`.

## Notes

- The email comparison is case-insensitive, but store addresses in their canonical form.
- The allowlist can include non-human identities (for example a service-account email used by CI's post-deployment test). Leave those in place when onboarding human users.
- Do not weaken authentication (e.g. `AUTH_MODE=disabled`) as a shortcut to grant access — that would remove auth for everyone on a public endpoint.
