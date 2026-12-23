# Play Store tooling

This directory contains listing assets, translations and `update_listings.py`.

Sensitive credentials are **not** tracked in this repository:

- `client_secrets.json` and `google-play-api-key.json` (plus `androidpublisher.dat`) are ignored
  by `.gitignore`; supply your own credentials from private storage when updating listings.
- Never commit or paste these files into issues, evidence files or chat.
- Public releases publish only the signed release APK; see the root `README.md`,
  `PRIVACY.md` and `SECURITY.md`.
