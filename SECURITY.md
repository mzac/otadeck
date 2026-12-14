# Security policy

Please report vulnerabilities privately through
[GitHub security advisories](https://github.com/mzac/tunerdeck/security/advisories/new),
not public issues. You'll get a reply within a few days.

Supported: the latest release.

Deployment advice: change the default password (you're forced to on first sign-in), give
family members *viewer* accounts, and serve TunerDeck over HTTPS (`COOKIE_SECURE=true`) or
a VPN if you use it outside your home network. See [docs/deployment.md](docs/deployment.md#security-notes).

What TunerDeck does to protect accounts and sessions, and the results of the v1.0.0 security review:
[docs/security.md](docs/security.md).
