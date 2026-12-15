# Security policy

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting instead:
**Security → Report a vulnerability** on this repository. You'll get a reply as soon as the maintainer can, and
credit in the release notes if you'd like it.

## What counts

Zogan's alerts say where elephants are, and that information is useful to poachers as well as to villagers. So
besides the usual software bugs, please report anything that could:

- let someone receive alerts, clips or photos without an operator's approval (Telegram `/subscribe` flow, ntfy topics);
- leak subscriber data (`logs/telegram_subscribers.json`), camera URLs or credentials from `.env`;
- make a device stop alerting without its operators being told (silent failure);
- let a remote party trigger, suppress or forge alerts.

## Supported versions

Only the latest release and `main` receive fixes while Zogan is a research prototype.
