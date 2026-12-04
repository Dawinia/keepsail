---
id: d-keepsail-gh-cli-not-rest
status: retired
ratified_by: dawinialo@163.com
ratified_at: '2026-10-23T14:02:33.540862Z'
supersedes: d-gh-cli-not-rest
ratified_text_hash: sha256:81a1099345427bec038644c8c91efda883790c1b421ea30e88f00b545ee710f3
authority: constraint
applies_to:
  global: true
recognition:
  decision: retire
  by: keepsail-product-owner
  process: keepsail-owner-knowledge
  at: '2026-12-04T09:30:47.631650Z'
  change_id: 2026-12-04-first-knowledge-recognition
  fields_digest: sha256:3ea5b83fcb1cc2ff714f6a2a4e7d37790ccc99c73a42897aa0f73254ea729b42
  human_authorization:
    by: keepsail-product-owner
    at: '2026-12-04T09:30:47.631650Z'
    statement: interactive confirmation 'recognize 6' of retire for d-policy-replay-offline-v3
      (status), d-state-pure-fold (status), d-fixed-transition-matrix (status), d-keepsail-single-gate-policy
      (status), d-keepsail-identity-resolution-order (status), d-keepsail-gh-cli-not-rest
      (status)
authoring_time: true
---
GitHub access goes through the gh CLI, never raw REST.

`gh api /repos/...` (REST *through* gh, relative paths, never the host) is allowed.
"Raw REST" = bypassing gh to hit the API host directly. The faithful mechanical
signature of that bypass is naming the host `api.github.com` in source.

```check
! grep -rn 'api\.github\.com' src/
```

```counterexample path=src/keepsail/_ce_raw_rest.py
import requests
requests.get("https://api.github.com/repos/owner/repo")
```
