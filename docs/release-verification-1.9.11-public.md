# Public candidate verification — AllTrans Next 1.9.11 (aligned public identity)

Verification date: 2026-12-23 (UTC). This record contains no API keys, signing
secrets or keystore material; it only lists public hashes, package metadata and
verification observations.

## Identity alignment

The public candidate was initially built as `io.github.cnmfs.alltransnext`, but
`Xposed-Modules-Repo/submission` requires the `io.github.<login>` prefix to match the
submitting GitHub account. The authenticated account is `camillanapoles`, so the
package was aligned to **`io.github.camillanapoles.alltransnext`** (the recommended
fallback). App functionality is unchanged; only package/namespace/providers/docs
were renamed. The release signing certificate is the new public keystore from K20
(DN `CN=cnmfs, OU=AllTrans Next, O=cnmfs, C=BR`).

## CI build

- Workflow: **Android Build Check** (`workflow_dispatch`), run
  [`51458991856`](https://github.com/camillanapoles/AllTrans-Next/actions/runs/51458991856)
- Ref/commit: `chore/k17` at `1e09b03ddb73589a8245e3e3e90b56a2a0a85570`
  (includes K15, K18, K20, K21 and the aligned identity rename).
- Result: **success** (release build + package/signature verification + artifact upload).
- Artifact: `AllTrans-release-check` (id `17715579595`, 34,846,219 bytes compressed),
  file `app-release.apk` (37,345,544 bytes).

## Release APK metadata and integrity

| Field | Value |
|---|---|
| Package | `io.github.camillanapoles.alltransnext` |
| versionName | `1.9.11` |
| versionCode | `201` |
| minSdkVersion | `21` |
| targetSdkVersion | `35` |
| APK SHA-256 | `94283b763525da339d5f4b6dc0b23ca2ea4dafdafc23aca186076e46ed4db8c2` |
| Signer DN | `CN=cnmfs, OU=AllTrans Next, O=cnmfs, C=BR` |
| Signer cert SHA-256 | `14:44:FD:25:11:71:B0:81:68:E7:7F:AD:35:F2:E7:58:9E:9B:06:99:47:8E:89:94:76:D8:28:75:8C:03:E5:DF` |
| 16 KB composite alignment | `zipalign`/native libs verified: arm64-v8a and x86_64 PT_LOAD align 16384; armeabi-v7a and x86 remain 4096 (upstream ML Kit) |

## Runtime verification and waiver

- The same functional app was already runtime-approved in K13 (through 1.9.11):
  Azure Translator HTTP 200, Doctor 0 failures, FlyMD target translation, backup/restore.
- K21 additionally ran the public candidate runtime test on the previous package ID;
  no functional app change occurred between K21 and this aligned identity rename.
- Per the governance rule recorded on 2026-12-23 22:28, the in-screen runtime retest for
  K17/K21 was **waived** because functionality did not change; build, package identity,
  signature, SHA-256, 16 KB alignment and artifacts were still verified above.

## Artifacts

- Aligned release APK: `/data/data/com.termux/files/usr/tmp/opencode/k17-build/AllTrans-1.9.11-release.apk`
  (also attached to `Xposed-Modules-Repo/io.github.camillanapoles.alltransnext` release
  tag `201-1.9.11`: https://github.com/Xposed-Modules-Repo/io.github.camillanapoles.alltransnext/releases/tag/201-1.9.11).
- No API keys, keystores or private signing material are in this repository or archive.
