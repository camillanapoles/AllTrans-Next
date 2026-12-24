# Security policy — AllTrans Next (public fork)

## Secrets must never be committed

Do not add keystores, Play Store OAuth/service credentials, API keys, Fabric/Crashlytics secrets,
Firebase configuration or embedded-key resources to the repository. The following paths are
ignored by git and must stay external (GitHub Actions secrets for CI signing, operator-private
storage for upload credentials):

- `android_sign_key.jks`, `*.jks`, `*.keystore`
- `PlayStore/client_secrets.json`, `PlayStore/google-play-api-key.json`,
  `PlayStore/androidpublisher.dat`
- `app/google-services.json`, `app/fabric.properties`
- `app/src/main/res/values/keys.xml`

The release workflow reads signing material only from repository secrets
(`KEYSTORE`, `KEYSTORE_PASSWORD`, `KEYSTORE_ALIAS`, `KEYSTORE_ALIAS_PASSWORD`) and publishes only
the signed release APK.

## Removed legacy material and rotation

The public-hardening change removed the legacy files listed above and the embedded feedback
token/UUID sender from the current tree. Removing files from the current tree does not rewrite
old git history or revoke credentials. Treat any credential that ever existed in the old tree as
potentially exposed and rotate it:

1. If `android_sign_key.jks` or any Play Store/Fabric/Firebase credential was real, revoke/rotate
   it in the issuing console (Play Console, Google Cloud, Firebase, Fabric/Crashlytics).
2. Keep the new release keystore and passwords only in private storage and GitHub Actions
   secrets; never re-add the old encrypted files.
3. If a Microsoft/Yandex translation key was ever pasted into an issue, chat, commit or backup
   shared publicly, regenerate it and update only the app's private preferences.
4. The feedback code no longer uses `github_key`, GitHub gists or `PREF_UNIQUE_ID`.

## Reporting a vulnerability

Open a private security advisory in the fork repository (or contact the maintainer privately)
with reproduction steps and affected version. Do not include real API keys, keystores, backup
JSON or personal data in reports or public issues.

## Data handling

See [PRIVACY.md](PRIVACY.md) for telemetry (none), network destinations, permissions, plaintext
manual backups and disabled Android auto backup.
