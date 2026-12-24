# Privacy and data safety — AllTrans Next (public fork)

This document describes what AllTrans Next stores, sends over the network and excludes from
backup. It applies to the hardened public-release line (public identity **cnmfs**, package
`io.github.camillanapoles.alltransnext`, repository `camillanapoles/AllTrans-Next`).

## No developer telemetry

- No analytics, crash reporting, advertising SDK, account system or developer-operated backend is
  used.
- The obsolete "Send Anonymous Crash and Usage Data" setting and the legacy feedback sender were
  removed. The old feedback path posted to a hardcoded GitHub gist endpoint with a random UUID
  stored in `PREF_UNIQUE_ID`; both the endpoint call and UUID generation were removed.
- The rating dialog stores only local `rating_*` counters/flags. Feedback typed there is **not**
  transmitted; the app only tells the user to open an issue on GitHub if they want to share
  feedback. Never include API keys, backup files or personal data in an issue.

## Network access

AllTrans only contacts external services that you configure or that are needed by the selected
translation provider:

| Provider | When | Destination | Data |
| --- | --- | --- | --- |
| Google ML Kit (default) | Model download only; translation runs offline after download | Google Play services / ML Kit model delivery | Language pair and model download metadata |
| Microsoft Azure Translator | Only if you select provider **Microsoft** and save your own key | `https://api.cognitive.microsofttranslator.com/translate` | Text being translated; the `Ocp-Apim-Subscription-Region` header only when Azure Region is set (regional resource; blank = Global, no header) |
| Yandex Translate | Only if you select provider **Yandex** and save an existing key | `https://translate.yandex.net/api/v1.5/tr/translate` | Text being translated |

The developer does not operate a proxy for these requests and does not receive your text, key or
translation history. As with any third-party API, the chosen provider's own terms and privacy
policy apply.

### Azure region header (Global vs regional)

`AzureRegion` defaults to **blank** in the public build (Global behavior, no
`Ocp-Apim-Subscription-Region` header). A regional Azure Translator resource requires its
**Location** value in Azure Region so the app sends the header. Validation recorded for the
public build: a regional resource key with its matching region header returned **HTTP 200**
(translation `Olá` → `Hello`), while the same regional key with no region header returned
**HTTP 401** — expected for a regional key, since blank is only for a Global resource. Global
and regional keys are not interchangeable; the app and Doctor show actionable 401/404 hints and
never log the key.

## Permissions

- `INTERNET` and `ACCESS_NETWORK_STATE`: online translation providers and ML Kit model download.
- `WAKE_LOCK`: keeps background translation work from being interrupted.
- `QUERY_ALL_PACKAGES`: required by the app picker to list installed apps so you can choose which
  apps to translate.

## API keys and preferences

- Microsoft/Yandex keys are stored only in the app's private `AllTransPref.xml` preferences on
  the device. They are **not** committed to this repository, build logs, CI, evidence files or
  the Doctor report (the UI and Doctor show only that a key is saved, never its value).
- Because this module uses the legacy Xposed API, shared preferences and per-app preference files
  must be readable by hooked apps (world-readable mode). Do not install the module on shared or
  untrusted user profiles if that is a concern.
- The Doctor report and debug logcat sanitize keys; avoid enabling debug logging while sharing
  logs publicly.

## Backup and restore

- **Android automatic backup is disabled:** `android:allowBackup="false"`,
  `android:fullBackupContent="false"` and `app/src/main/res/xml/data_extraction_rules.xml`
  exclude root/files/database/sharedpref/external domains from both cloud backup and
  device-to-device transfer. This prevents the plaintext API key from being uploaded to cloud
  backup automatically.
- **Manual export is explicit and contains the key:** Settings → Export backup uses the system
  SAF file picker and writes a versioned JSON containing global and per-app preferences,
  including the saved subscription key in **plaintext**. The app shows a warning before saving.
  Store that JSON as a secret (private storage, never attach it to issues/commits/chat) and
  delete it after use.
- Restoring a backup replaces current preferences, including the key and per-app settings. Only
  restore files you exported yourself.

## Repository security

- Release signing material and credentials live only in GitHub Actions secrets or outside the
  repository.
- Legacy files (`android_sign_key.jks`, `PlayStore/client_secrets.json`,
  `PlayStore/google-play-api-key.json`, `app/google-services.json`, `app/fabric.properties` and
  `app/src/main/res/values/keys.xml`) were removed from the current tree and are ignored by git.
- See [SECURITY.md](SECURITY.md) for rotation guidance and vulnerability reporting.

## License

The app is licensed under GPLv3; see [LICENSE.GPL](LICENSE.GPL) and the source in this repository.
