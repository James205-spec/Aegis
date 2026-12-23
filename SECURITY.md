# Security

## Reporting a vulnerability

Please report vulnerabilities **privately**, not as a public issue: on GitHub under
[Security → Report a vulnerability](https://github.com/jamiefrenzel05-spec/Aegis/security/advisories/new).

Helpful are the version (*Settings → Updates*), the way Ægis is installed (Mac or Windows app, Raspberry Pi, Docker), the
steps to reproduce it and what somebody could do with it. Please use an installation of your own with made-up data, and
leave time for a fix before you write about it publicly.

Ægis is a one-person project: there is no bug bounty and no guaranteed response time.

## Supported versions

Only the current state of `main`. Installations update themselves ([docs/builds.md](docs/builds.md)).

## What Ægis protects

An overview is in the [README](README.md#security). The assumptions behind it:

- **Administrators are trusted.** They can open a terminal on the server, change every setting and read every database.
- **Other accounts are not trusted with the server.** Reading other people's data, running code outside the
  [sandbox](docs/ai-team.md#sandbox) or getting more rights is a vulnerability.
- **Everything the AI reads is not trusted:** web pages, documents, e-mails, answers of tools. If such a text gets Ægis to
  do something that needs a confirmation without one, that is a vulnerability. If a model merely repeats nonsense from a
  page, it is not.
- **The computer Ægis runs on is trusted.** Whoever controls the system account of Ægis or has the master key and the
  databases can read everything.
- **HTTPS is needed as soon as Ægis is reachable for others.** The installers set it up; `--http` is meant for tests.
