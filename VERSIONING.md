# Versioning Policy

Every release tag in `skyzea1/zero-dive` follows `vMAJOR.MINOR.PATCH` with fixed base-10 rollover on the 2nd and 3rd components:

- **1st number (`MAJOR`):** Unlimited non-negative integer (`0, 1, 2, ..., 9, 10, 11, ...`)
- **2nd number (`MINOR`):** `0` to `9` (max `9`)
- **3rd number (`PATCH`):** `0` to `9` (max `9`)

Regex enforced by GitHub Actions (`.github/workflows/release-windows.yml`):

```text
^v(0|[1-9][0-9]*)\.[0-9]\.[0-9]$
```

## Rollover Examples

| Current | Next |
|---|---|
| `v0.9.9` | `v1.0.0` |
| `v1.0.9` | `v1.1.0` |
| `v1.9.9` | `v2.0.0` |
| `v3.9.9` | `v4.0.0` |
| `v9.9.9` | `v10.0.0` |

Tags with a minor or patch number above `9` (such as `v1.0.10` or `v1.10.0`) are rejected automatically by CI.
