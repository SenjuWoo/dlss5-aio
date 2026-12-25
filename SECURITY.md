# Security

Please do not describe a security problem in a public issue. Report it privately through
[a security advisory](https://github.com/SenjuWoo/dlss5-aio/security/advisories/new).

What matters most here:

- how downloads are checked before they are used (publisher signature, checksum, address),
- the app's update of itself,
- unpacking of archives,
- backup and restore, and anything that could write outside the chosen game folder,
- the changes to the registry and to NVIDIA's driver profiles.

A report is answered within a few days as far as free time allows. Fixes go into the newest release; older ones are not
updated. Reporters are credited if they want to be.

## Checking a download

Each release has a `SHA256SUMS.txt`, and from 3.0.0 on GitHub's signed record of the commit and the run that built the
ZIP:

```powershell
gh attestation verify DLSS5-AIO-v3.0.0-win-x64.zip --repo SenjuWoo/dlss5-aio
```
