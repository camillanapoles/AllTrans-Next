# Xposed-Modules-Repo submission (K17)

This directory contains the documentation payload for the public Xposed module repository
`Xposed-Modules-Repo/io.github.camillanapoles.alltransnext` and its `201-1.9.11` release. It intentionally
contains **no source code** — the module repository only hosts `SUMMARY.md`, `README.md` and the
signed release APK.

## Repository metadata

| Field | Value |
|---|---|
| Repository | `Xposed-Modules-Repo/io.github.camillanapoles.alltransnext` |
| Description (module display name) | `AllTrans Next` |
| Default branch | `main` |
| Contents | `SUMMARY.md`, `README.md` (no source code) |
| Submission issue | `Xposed-Modules-Repo/submission` — `[submission] io.github.camillanapoles.alltransnext` |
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
| APK SHA-256 | `4c1bd87951a99db39c59c04330b7da0332fa96468edebe64e9d55f8c4a6f6ba7` |
| Signer DN | `CN=cnmfs, OU=AllTrans Next, O=cnmfs, C=BR` |
| Signer cert SHA-256 | `14:44:FD:25:11:71:B0:81:68:E7:7F:AD:35:F2:E7:58:9E:9B:06:99:47:8E:89:94:76:D8:28:75:8C:03:E5:DF` |

## Requirements checklist

- [ ] Repository `io.github.camillanapoles.alltransnext` created with description `AllTrans Next`
- [ ] `SUMMARY.md` and `README.md` committed with no source code
- [ ] Release `201-1.9.11` titled `1.9.11` with changelog body and signed release APK asset
- [ ] Issue `[submission] io.github.camillanapoles.alltransnext` in `Xposed-Modules-Repo/submission`
- [ ] Links, hashes and signature verified

## Current status (blocked by namespace validation)

- Package: `io.github.camillanapoles.alltransnext` (built and verified in K21).
- Public identity: `cnmfs` (GitHub org `cnmfs-me`; maintainer account `@camillanapoles`).
- Automated submission issue:
  `https://github.com/Xposed-Modules-Repo/submission/issues/3355`
  — opened with title `[submission] io.github.camillanapoles.alltransnext`, automatically labelled
  `invalid` and closed by XposedBot because its prefix check requires the issue author GitHub
  username/org login to match `io.github.<login>` exactly.
- Appeal issue (open, waiting for human maintainer):
  `https://github.com/Xposed-Modules-Repo/submission/issues/3356`
  — requests manual creation of `Xposed-Modules-Repo/io.github.camillanapoles.alltransnext` or guidance.
- The GitHub account authenticated in this environment is `camillanapoles`; the `CNMFS` account
  is not available here, so the bot cannot auto-approve the package. No `Xposed-Modules-Repo`
  repository or release has been created yet.

## Pending steps once the repository exists

1. Set description `AllTrans Next` (web UI; API requires admin).
2. Commit `SUMMARY.md` and `README.md` from this directory (no source code).
3. Create release tag `201-1.9.11`, title `1.9.11`, body from
   `CHANGELOG-201-1.9.11.md`, upload `AllTrans-1.9.11-release.apk` (verified K21 artifact,
   SHA-256 `4c1bd87951a99db39c59c04330b7da0332fa96468edebe64e9d55f8c4a6f6ba7`).
4. Verify links, asset hash and signer certificate
   `14:44:FD:25:11:71:B0:81:68:E7:7F:AD:35:F2:E7:58:9E:9B:06:99:47:8E:89:94:76:D8:28:75:8C:03:E5:DF`.

No secrets, keystores or API keys are included in this directory.
