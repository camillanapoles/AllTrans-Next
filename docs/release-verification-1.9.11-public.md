# Public candidate verification — AllTrans Next 1.9.11 (public identity)

Verification date: 2026-12-23 (UTC). This record contains no API keys, signing
secrets or keystore material; it only lists public hashes, package metadata and
runtime observations.

## CI build

- Workflow: **Android Build Check** (`workflow_dispatch`), run
  [`51447998710`](https://github.com/camillanapoles/AllTrans-Next/actions/runs/51447998710)
- Branch/ref: `feat/azure-region` at `dd781fe2565a8691f4d77d074a7ce86ca00fa904`
  (includes K15, K18 and K20)
- Result: **success** (release build + package/signature verification + artifact
  upload)
- Artifact: `AllTrans-release-check` (artifact id `17709414330`), file
  `app-release.apk` (37,345,186 bytes). It can be re-downloaded with:
  `gh run download 51447998710 -R camillanapoles/AllTrans-Next -n AllTrans-release-check`
- Local verification copy (outside git):
  `/data/data/com.termux/files/usr/tmp/opencode/k21-build/app-release.apk`

## Release APK metadata and integrity

| Field | Value |
|---|---|
| Package | `io.github.cnmfs.alltransnext` |
| versionName | `1.9.11` |
| versionCode | `201` |
| minSdkVersion | `21` |
| targetSdkVersion | `35` |
| APK SHA-256 | `4c1bd87951a99db39c59c04330b7da0332fa96468edebe64e9d55f8c4a6f6ba7` |
| Signer DN | `CN=cnmfs, OU=AllTrans Next, O=cnmfs, C=BR` |
| Signer certificate SHA-256 | `14:44:FD:25:11:71:B0:81:68:E7:7F:AD:35:F2:E7:58:9E:9B:06:99:47:8E:89:94:76:D8:28:75:8C:03:E5:DF` |
| Signature scheme | APK Signature Scheme v2 signer present; certificate matches the new public identity |

### 16 KB alignment

- `zipalign -c -P 16 4 app-release.apk` -> `Verification successful` (exit 0).
- Native library `PT_LOAD` alignment:
  - `lib/arm64-v8a/*.so` and `lib/x86_64/*.so`: **16384 bytes** (16 KB).
  - `lib/armeabi-v7a/*.so` and `lib/x86/*.so`: **4096 bytes** (4 KB, upstream
    ML Kit 17.0.3/17.0.6 limitation already recorded in K11).

## Runtime retest (public candidate)

Device: Android 16 (API 36), arm64-v8a, KernelSU + Vector 2.2. The new package
was installed over a clean install and enabled in Vector with the documented
scope (`android`, `com.android.providers.settings`, `com.android.settings`,
`com.chaomixian.vflow`, `com.flymd`, `com.termux`, `system`).

- Package manager: `versionName=1.9.11`, `versionCode=201`, `minSdk=21`,
  `targetSdk=35`, `signatures=[af35a04]` (new signature, distinct from the old
  package identity).
- Fresh install default: `AzureRegion` is empty (Global, no region header);
  Microsoft provider exposes the Global summary and the regional-resource hint.
- Configured provider Microsoft (`m`) with region `westus3` and the existing
  device key (value never printed or stored in this record):
  - In-app **Test Azure connection** dialog: `Connection successful`,
    `HTTP 200`, test translation `Olá` -> `Hello`; no HTTP 401.
  - Doctor: **16 ok, 3 warnings, 0 failures**; warnings are the expected legacy
    Xposed bridge / Vector 2.x scope inventory notices and backup state notice.
  - Target app `com.flymd` (enabled, local prefs copied/restored): real text
    replacement observed in logcat (`zh-Hans`/`en` -> `pt`), including
    `Font size` -> `Tamanho da fonte`, `Line height` -> `Altura da linha`,
    `经典衬线` -> `Serif Clássico`, with no HTTP 401/404 errors.
- Backup round-trip: exported via SAF to a JSON file (20 global settings + 1
  app setting; plaintext-key warning displayed), then restored through SAF:
  dialog reported `Backup restaurado` — 20 global settings and 1 app setting
  restored from v1.9.11. The exported file was moved to private storage outside
  the repository and removed from Download; no API key was logged or committed.

## Result

Public candidate build verified and runtime-retested successfully. No API keys,
keystore files or signing secrets were added to the repository.

For the manual K21 evidence record, this document can be referenced as a
repository artifact (its SHA-256 is recorded by the evidence file). When writing
`observed` fields, use abbreviated hashes if needed because the evidence
validator rejects long hex strings as possible secret material; the complete
APK SHA-256 and signer fingerprint remain recorded above.
