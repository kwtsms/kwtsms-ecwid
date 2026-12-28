# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.1] - 2026-12-30

### Fixed
- Decimal credit values (for example 1.5 credits per SMS) are now kept in the balance and SMS log instead of being cut to whole numbers. No upgrade step needed.
- Complete Arabic translation and better layout on phones.
- Unanswered sends are logged as "No answer" and not repeated.
- Bug fixes.

### Added
- Integration name and version sent with requests.
- The settings page now requires opening from the Ecwid admin. Set `ECWID_STORE_ID` in `.env` when upgrading.

### Changed
- Customer names in an SMS are limited to 30 characters and lose link and markup characters.
- UI colours now use --kwtsms-* theme tokens (light values unchanged); the privacy policy page follows the OS dark setting.
- Arabic: test mode, Sender ID and queue use the same words as the kwtSMS account.
- Test mode hint updated (English and Arabic).
- A notice shows when kwtSMS refuses the saved API username or API password.
- Payment and shipping SMS go to the recipient chosen for the event. With "both", the admin numbers also get them: check your choice after the update.

## [1.0.0] - 2026-03-18

### Added
- Ecwid webhook handling and native app authentication.
- Send, balance, Sender ID, coverage and validate support.
- SMS templates with six defaults seeded on first start.
- Daily sync of balance, Sender IDs and coverage.
- Six-tab settings UI in English and Arabic (RTL).
- Docker setup for production and development.
- Credentials cleared when the app is removed.
