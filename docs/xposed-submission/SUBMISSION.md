# Xposed-Modules-Repo submission (K17)

This directory contains the documentation payload for the public Xposed module
repository `Xposed-Modules-Repo/io.github.camillanapoles.alltransnext` and its
`201-1.9.11` release. It intentionally contains **no source code** — the module
repository hosts only `SUMMARY.md`, `README.md` and the signed release APK.

## Repository metadata

| Field | Value |
|---|---|
| Repository | `Xposed-Modules-Repo/io.github.camillanapoles.alltransnext` |
| Description (module display name) | `AllTrans Next` |
| Default branch | `main` |
| Contents | `SUMMARY.md`, `README.md` (no source code) |
| Submission issue | `Xposed-Modules-Repo/submission` — `[submission] io.github.camillanapoles.alltransnext` (#3357) |
| Source code (GPLv3) | https://github.com/camillanapoles/AllTrans-Next |

## Release

| Field | Value |
|---|---|
| Tag | `201-1.9.11` |
| Title | `1.9.11` |
| Body | `CHANGELOG-201-1.9.11.md` |
| Asset | `AllTrans-1.9.11-release.apk` (signed release APK) |
| Package | `io.github.camillanapoles.alltransnext` |
| versionCode / versionName | `201` / `1.9.11` |
| APK SHA-256 | `94283b763525da339d5f4b6dc0b23ca2ea4dafdafc23aca186076e46ed4db8c2` |
| Signer DN | `CN=cnmfs, OU=AllTrans Next, O=cnmfs, C=BR` |
| Signer cert SHA-256 | `14:44:FD:25:11:71:B0:81:68:E7:7F:AD:35:F2:E7:58:9E:9B:06:99:47:8E:89:94:76:D8:28:75:8C:03:E5:DF` |
| Build run | `51458991856` (Android Build Check, success) |

## Identity decision

The Xposed submission bot enforces `io.github.<login>` matching the submitting GitHub
account. The authenticated account is `camillanapoles`, so K20's public package was
aligned to `io.github.camillanapoles.alltransnext` (recommended fallback); the release
keystore/certificate from K20 and GPLv3 source remain unchanged. No functional app
behavior changed; in-screen runtime retest is waived per governance rule; build,
package, signature, SHA-256 and 16 KB alignment were re-verified.

## Requirements checklist

- [x] Repository `io.github.camillanapoles.alltransnext` created (bot created from issue #3357; invitation accepted, maintain role)
- [ ] Repository description set to `AllTrans Next` in GitHub web UI (API lacks permission; XposedBot requires web browser)
- [x] `SUMMARY.md` and `README.md` committed with no source code
- [x] Release `201-1.9.11` titled `1.9.11` with changelog body and signed release APK asset (`https://github.com/Xposed-Modules-Repo/io.github.camillanapoles.alltransnext/releases/tag/201-1.9.11`)
- [x] Issue `[submission] io.github.camillanapoles.alltransnext` (#3357) accepted by XposedBot; appeal #3356 closed
- [x] Links, hashes and signature verified after release (asset digest SHA-256 `94283b763525da339d5f4b6dc0b23ca2ea4dafdafc23aca186076e46ed4db8c2`; signer cert K20; 16 KB alignment verified)

## Submission history

- #3355 `[submission] io.github.cnmfs.alltransnext` — auto-closed invalid by XposedBot (prefix must match GitHub login).
- #3356 `[appeal] io.github.cnmfs.alltransnext` — closed superseded by aligned identity.
- #3357 `[submission] io.github.camillanapoles.alltransnext` — XposedBot created the module repository and closed with welcome instructions.
- Release published with asset `AllTrans-1.9.11-release.apk` and body `CHANGELOG-201-1.9.11.md` on 2026-12-23.
- **Manual remaining step:** set repository description `AllTrans Next` in the GitHub web UI at https://github.com/Xposed-Modules-Repo/io.github.camillanapoles.alltransnext (API returns 403/404 for maintain role; XposedBot requires web browser).
