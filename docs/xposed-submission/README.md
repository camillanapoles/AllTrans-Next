# AllTrans Next

**AllTrans Next** translates **all text inside an app** from one language to another at runtime —
like Chrome's page translation, but for Android apps. It runs as a legacy Xposed API 82 module
with LSPosed, Vector, EdXposed, VirtualXposed or Taichi, and replaces text, hints, notifications,
web views and drawn text directly in the target app.

> **AllTrans Next** is the successor of the original **AllTrans** Xposed module created by
> [Akhil Kedia](https://github.com/akhilkedia). It uses its own application ID
> (`io.github.camillanapoles.alltransnext`) so it can be installed side by side with the original module.
> It is licensed under **GPL v3**; the corresponding source code is maintained at
> [camillanapoles/AllTrans-Next](https://github.com/camillanapoles/AllTrans-Next).

## Features

- Translates all text in an app at runtime: `TextView`, hints, notifications, web views and
  canvas-drawn text.
- Per-app enablement with a searchable app picker that separates user and system apps.
- Material 3 interface with bottom navigation, dynamic color (Material You) on Android 12+,
  and light, dark and AMOLED black themes.
- **Google ML Kit** translation works offline after the model download — no API key needed.
- Optional **Microsoft Azure Translator** (Global or regional resource, with configurable
  `Azure Region`) or **Yandex** translation using your own subscription key.
- Per-app overrides for language pair, aggressive mode, delays, caching and notifications.
- Built-in **Doctor** diagnostics, target-app test, and versioned **export / restore backup** of
  global and per-app settings via the Android file picker.
- Native ML Kit libraries aligned for 16 KB page sizes on Android 15+ (arm64-v8a and x86_64).

## Requirements

- Android **5.0 (API 21)** or newer. Tested on Android 15 and 16 (targetSdk 35).
- An Xposed-compatible framework: [LSPosed](https://github.com/LSPosed/LSPosed) is recommended;
  Vector, EdXposed, VirtualXposed and Taichi are also supported through the legacy API.

## Installation

1. Download the latest release APK from the [releases page](https://github.com/Xposed-Modules-Repo/io.github.camillanapoles.alltransnext/releases).
   Only the signed release APK is published here — no debug APK and no source code.
2. Install it. The package is `io.github.camillanapoles.alltransnext`, separate from the original AllTrans.
3. Open **LSPosed** and enable the **AllTrans Next** module.
4. Add these to the module scope:
   - **System Framework** (`android`)
   - **Settings Storage** (`com.android.providers.settings`)
   - the apps you want to translate
5. Reboot the phone.

## Usage

1. Open **AllTrans Next** and choose the **Translate From** and **Translate To** languages.
2. On the **Apps to Translate** screen, find the app and switch it on. Use the **User apps** and
   **System apps** filters to narrow the list.
3. Tap an app to open its settings if you need a per-app language pair or a different delay.
4. Force-stop and reopen the target app — its text is translated.

## Translation providers

- **Google (default)** — uses ML Kit, works offline after the language model is downloaded, and
  requires no key.
- **Microsoft Azure Translator** — requires your own Azure Translator key:
  - **Global resource:** leave **Azure Region** blank; no region header is sent.
  - **Regional resource:** set **Azure Region** to the resource **Location** shown in Azure Portal
    (for example `eastus`); the app sends it as `Ocp-Apim-Subscription-Region`.
  Use **Global Settings → Test Azure Translator Connection** to verify the key/region pair.
- **Yandex** — no new free keys are issued; an existing key may still work.

Never paste subscription keys into issues, logs or backups you share. Backups include settings in
plain text; store them securely.

## Privacy and security

- No embedded API keys, analytics or advertising SDKs.
- Subscriptions keys are stored in the app's local preferences and redacted from debug logs.
- Network access is used only for the translation providers you configure; ML Kit models download
  offline data.
- Full details: [PRIVACY.md](https://github.com/camillanapoles/AllTrans-Next/blob/feat/azure-region/PRIVACY.md)
  and [SECURITY.md](https://github.com/camillanapoles/AllTrans-Next/blob/feat/azure-region/SECURITY.md).

## License

GPL v3 — see [LICENSE.GPL](https://github.com/camillanapoles/AllTrans-Next/blob/feat/azure-region/LICENSE.GPL).
Corresponding source code: [camillanapoles/AllTrans-Next](https://github.com/camillanapoles/AllTrans-Next).
