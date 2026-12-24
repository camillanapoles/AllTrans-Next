<p align="center">
  <img src="https://raw.githubusercontent.com/rushiranpise/AllTrans-Next/master/app/src/main/res/mipmap-hdpi/ic_launcher.png" alt="AllTrans Next" width="128" />
</p>

# AllTrans Next

**AllTrans Next** translates **all text inside an app** from one language to another at runtime -
like Chrome's page translation, but for Android apps. It works through LSPosed/Xposed, so it
replaces text, hints, notifications, web views and drawn text directly in the target app.

> **AllTrans Next** is the successor of the original **AllTrans** Xposed module created by
> [Akhil Kedia](https://github.com/akhilkedia). It is a separate project with a new package name
> (`io.github.camillanapoles.alltransnext`) and a Material 3 UI, so it can be installed side-by-side with the
> original AllTrans. This repository is maintained by
> [@rushiranpise](https://github.com/rushiranpise); this fork
> ([camillanapoles/AllTrans-Next](https://github.com/camillanapoles/AllTrans-Next)) adds
> regional Azure support, backup/restore, the in-app Doctor and public-release hardening, and
> publishes the public identity **cnmfs** under the package
> `io.github.camillanapoles.alltransnext`.

[![License: GPL v3](https://img.shields.io/badge/License-GPL%20v3-green.svg)](https://www.gnu.org/licenses/gpl-3.0)
![GitHub downloads](https://img.shields.io/github/downloads/camillanapoles/AllTrans-Next/total?style=social)

Download the latest APK from the [GitHub releases](https://github.com/camillanapoles/AllTrans-Next/releases).

## Features

- Translates **all text in an app** at runtime: `TextView`, hints, notifications, web views and
  canvas-drawn text.
- **Per-app enablement** with an app picker that separates user and system apps and includes a
  search field.
- **Material 3 interface** with bottom navigation, dynamic color (Material You) on Android 12+,
  and light, dark and AMOLED black themes.
- **Google ML Kit translation** works offline after the model download (~30-60 MB per language
  pair). No API key needed.
- Optional **Microsoft** or **Yandex** translation with your own subscription key.
- Per-app overrides for language pair, aggressive mode, delays, caching and notifications.
- Works with **LSPosed** (and EdXposed) on rooted devices, and with VirtualXposed/Taichi.
- 16 KB page-size compatible ML Kit native libraries on Android 15+.

## Requirements

- Android **5.0 (API 21)** or newer. Tested on Android 15 and 16 (targetSdk 35).
- An Xposed-compatible framework: [LSPosed](https://github.com/LSPosed/LSPosed) is recommended.

## Installation

1. Download the latest release APK from the [releases page](https://github.com/camillanapoles/AllTrans-Next/releases). Public releases publish only the signed release APK (no debug APK).
2. Install it. The package is `io.github.camillanapoles.alltransnext`, so it can coexist with the original AllTrans.
3. Open **LSPosed** and enable the **AllTrans Next** module (it appears as a new module, separate
   from the original AllTrans).
4. Add these to the module's scope:
   - **System Framework** (`android`)
   - **Settings Storage** (`com.android.providers.settings`)
   - the apps you want to translate
5. Reboot the phone.

## Usage

1. Open **AllTrans Next** and pick the **Translate From** and **Translate To** languages.
2. On the **Apps to Translate** screen, find the app and switch it on. Use the **User apps** and
   **System apps** buttons to filter the list.
3. Tap an app to open its settings if you need a per-app language pair or a different delay.
4. Force-stop and reopen the target app - its text is translated.

## Translation providers

- **Google (default)** - uses ML Kit, works offline after the model is downloaded, no key needed.
- **Microsoft** - requires a free Azure Translator key. Create a *Translator* resource with the
  **F0** tier and choose the endpoint model:
  - **Global resource:** leave **Azure Region** blank; the app sends no
    `Ocp-Apim-Subscription-Region` header.
  - **Regional resource:** set **Azure Region** to the resource **Location** shown in Azure Portal
    (for example `eastus`); the app sends that value as `Ocp-Apim-Subscription-Region` and it must
    match the resource's region.
  Paste **KEY 1** into the app's *Microsoft / Yandex Subscription Key* setting.
- **Yandex** - no new free keys are issued. An existing key may still work, but Microsoft is
  recommended.

### Azure Global vs regional region header

The public build leaves `AzureRegion` **blank by default** (Global behavior, no region header).
Both paths are supported and can be tested in **Global Settings → Test Azure Translator
Connection**:

| Resource type | Azure Region setting | Header sent | Expected with matching resource/key |
| --- | --- | --- | --- |
| Global | blank | none | HTTP 200 |
| Regional | resource Location (e.g. `eastus`) | `Ocp-Apim-Subscription-Region: <region>` | HTTP 200 |

A regional key used with a blank region (no header) is rejected with HTTP 401, while the same key
with its matching region header returns HTTP 200; a Global resource must remain blank. HTTP 401/404
hints in the app explain whether the key/region or the resource type is wrong. Never put keys in
logs, issues, evidence files or the repository. Residual probes are documented in
[PRIVACY.md](PRIVACY.md).

## Privacy, permissions and data safety

Full details are in [PRIVACY.md](PRIVACY.md) and [SECURITY.md](SECURITY.md).

- **No telemetry, analytics or crash reporting.** The obsolete anonymous-usage toggle and the
  legacy GitHub-gist feedback endpoint/UUID sender were removed. The rating dialog keeps feedback
  local.
- **Network:** translation text is sent only to the provider you select (Microsoft Azure
  Translator or Yandex) using your own key; Google ML Kit runs offline after model download.
  There is no developer-operated backend collecting translations or keys.
- **Own keys:** Microsoft/Yandex subscription keys stay in app-private preferences and are never
  committed to this repository or CI. Per-app prefs are world-readable only because the legacy
  Xposed API requires it for hooked apps.
- **Android backup disabled:** `allowBackup=false`, `fullBackupContent=false` and
  `data_extraction_rules` exclude all domains from cloud backup and device transfer, so the
  plaintext key is not uploaded automatically. The manual SAF export remains available as an
  explicit user action and warns that the JSON includes the key in plaintext.
- **Permissions:** `INTERNET`/`ACCESS_NETWORK_STATE` for online providers and model downloads,
  `WAKE_LOCK` for translation work, and `QUERY_ALL_PACKAGES` for the app picker so you can choose
  which installed apps to translate.
- **No secrets in the repo:** legacy keystore, Play Store credentials, Fabric secret, Firebase
  config and embedded-key resource were removed and are ignored by git. If any of those values
  were real, rotate them; see SECURITY.md. Release signing secrets live only in GitHub Actions
  secrets.

## Troubleshooting

- **Nothing is translated** - check that AllTrans Next is enabled in LSPosed and scoped to System
  Framework, Settings Storage and the target app. For Google translation, make sure the language
  model finished downloading.
- **The app is stuck on its splash screen or force-closes** - open the app in AllTrans Next and
  increase *Delay Before Replacing with Translated Text* (try 2000 ms).
- **Text inside web views is not translated** - increase *Delay Before Starting to Translate
  WebViews* (try 2000 ms).
- **Only parts of an app are translated** - enable *Aggressive Mode* for that app.
- **Games** - many games cannot be translated due to how they render text; this is a limitation of
  the in-app text hooks.
- Still stuck? Open an issue at
  [camillanapoles/AllTrans-Next/issues](https://github.com/camillanapoles/AllTrans-Next/issues) with the
  app name, your Android version and a logcat. Do not attach API keys, backup JSON files or
  private preference files.

## Screenshots

| Apps to Translate | Global Settings |
| --- | --- |
| ![](screenshots/AllTransNext-apps.png) | ![](screenshots/AllTransNext-settings.png) |

| Per-app settings |
| --- |
| ![](screenshots/AllTransNext-app.png) |

## Building

```bash
./gradlew :app:assembleDebug   # local debug build only; never attached to releases
```

The release build is signed when the `RELEASE_STORE_FILE`, `RELEASE_STORE_PASSWORD`,
`RELEASE_KEY_ALIAS` and `RELEASE_KEY_PASSWORD` Gradle properties are provided. The
[GitHub Actions workflow](.github/workflows/build.yml) builds **only** the signed release variant
from repository secrets and publishes exactly one `AllTrans-<version>-release.apk` asset per
release. Never commit a keystore, `client_secrets.json`, API keys or `google-services.json`; see
`.gitignore` and SECURITY.md.

## Credits

- Original **AllTrans** created by [Akhil Kedia](https://github.com/akhilkedia) (2017).
- **AllTrans Next** maintained by [@rushiranpise](https://github.com/rushiranpise), with a
  Material 3 redesign, updated ML Kit and a working CI pipeline.
- Public identity/hardening fork **cnmfs** (`io.github.camillanapoles.alltransnext`), repository at
  [camillanapoles/AllTrans-Next](https://github.com/camillanapoles/AllTrans-Next).

## Support

If you like this project, you can buy me a coffee:

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-yellow?logo=buymeacoffee)](https://buymeacoffee.com/rushiranpise)

## License

This program is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without
even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
General Public License for more details.

You should have received a copy of the GNU General Public License along with this program. If not,
see <https://www.gnu.org/licenses/>. The license text is in [LICENSE.GPL](LICENSE.GPL), and the
corresponding source is this repository (including the `governance/` and build files).

Copyright (C) 2017 Akhil Kedia
