# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Integration name and version sent with requests.

### Changed
- Arabic: test mode, Sender ID and queue use the same words as the kwtSMS account.
- Test mode hint updated (English and Arabic).

## [1.0.0] - 2026-03-18

### Added
- Ecwid webhook handling and native app authentication.
- Send, balance, Sender ID, coverage and validate support.
- SMS templates with six defaults seeded on first start.
- Daily sync of balance, Sender IDs and coverage.
- Six-tab settings UI in English and Arabic (RTL).
- Docker setup for production and development.
- Credentials cleared when the app is removed.
