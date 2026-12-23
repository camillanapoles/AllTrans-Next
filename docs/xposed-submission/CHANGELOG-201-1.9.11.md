## AllTrans Next 1.9.11

Public identity release for **AllTrans Next** (`io.github.camillanapoles.alltransnext`, separate from the
original AllTrans). Changes below are relative to the previous public release.

### Highlights
- New public application ID `io.github.camillanapoles.alltransnext` and new release signing identity
  (`CN=cnmfs, OU=AllTrans Next, O=cnmfs, C=BR`), installable side by side with the original
  AllTrans (`akhil.alltrans`). Users of the older fork signature must export backup, uninstall the
  old build and restore the backup after installing this release.

### Microsoft Azure Translator
- Configurable **Azure Region** in **Global Settings**, sent as `Ocp-Apim-Subscription-Region`.
  The public build defaults to **blank (Global)**; regional resources must set their Location
  (for example `eastus`).
- Embedded key/region state summary and **Test Azure Translator Connection** button.
- Provider HTTP errors are reported in the log with a specific hint for Azure HTTP 401 instead of
  silently returning the original text.
- Subscription keys are redacted from debug logs; no API key is embedded in the app.

### Doctor, target-app test and backup
- **Global Settings → Diagnostics & Backup**:
  - **Run Doctor**: grouped audit of system/framework, AllTrans module, translation service
    (including a real translation check), target app and backup state, with copyable Termux
    commands for fixes.
  - **Export backup / Restore backup**: versioned JSON export/restore of global and per-app
    preferences through the Android file picker (SAF).
- **Test this app with Doctor** on each app screen checks installation, enablement, per-app
  preferences and scope, and offers verification steps plus log commands.
- Clear warnings that backups include the subscription key in plain text; store backups safely and
  do not share them.

### Compatibility and artifacts
- `versionCode 201` / `versionName 1.9.11`, `minSdk 21`, `targetSdk 35`.
- Works with legacy Xposed frameworks including LSPosed/Vector, EdXposed, VirtualXposed and Taichi.
- 16 KB page-size compatible native ML Kit libraries on arm64-v8a and x86_64.
- Release APK: `AllTrans-1.9.11-release.apk`
  - SHA-256: `4c1bd87951a99db39c59c04330b7da0332fa96468edebe64e9d55f8c4a6f6ba7`
  - Signer certificate SHA-256: `14:44:FD:25:11:71:B0:81:68:E7:7F:AD:35:F2:E7:58:9E:9B:06:99:47:8E:89:94:76:D8:28:75:8C:03:E5:DF`
- Only the signed release APK is published in this module repository; source code is not hosted
  here. GPLv3 source: https://github.com/camillanapoles/AllTrans-Next
