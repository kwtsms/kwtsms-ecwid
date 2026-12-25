# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability, please report it responsibly:

1. **Do not** open a public GitHub issue
2. Email: support@kwtsms.com
3. Include a detailed description of the vulnerability
4. Allow 48 hours for an initial response

## Security Measures

### Access
- The settings API answers only after sign-in through the Ecwid admin, for the one store in `ECWID_STORE_ID`
- Only configured origins may show the settings page in a frame

### Credential Protection
- kwtSMS credentials and the Ecwid access token are encrypted at rest (Fernet)
- Credentials are not written to the logs and are masked in API responses
- App secrets and the encryption key are read from environment variables
- The SMS log stores recipient numbers and message texts unencrypted in the database; protect the database file and its backups. The settings page shows numbers masked.

### Webhooks
- Each webhook's HMAC-SHA256 signature (event time and event id) is checked; invalid ones are rejected
- The signature does not cover the rest of the body. Recipient and order details are read from the Ecwid API; which status changed is taken from the body.
- A repeated event id is processed once, also after a restart
- Bodies over 256 KB are refused on the webhook and sign-in endpoints

### Input Handling
- Database values are passed as query parameters
- The settings page inserts data as text, not as HTML
- Phone numbers are normalized and checked, and message text is cleaned before sending

### Communication
- The default kwtSMS and Ecwid API addresses use HTTPS
- kwtSMS calls use POST, so credentials are not in URLs
- Ecwid API calls use a Bearer token

### Sending
- A send request is not repeated automatically. Without a clear answer it is logged as "No answer" for you to check.
- The same number is not messaged again within 15 seconds (kept in memory, reset on restart)

### Not Included
- The app does not rate limit its own HTTP endpoints. Do that at the reverse proxy.

## Supported Versions

| Version | Supported |
|---------|-----------|
| 1.x     | Yes       |

## Dependencies

Report any concern about a third-party dependency to the email above.
