# sada-links

The publisher for the links file inside the Sada download.

The seven links the Sada program reads at startup live in Firestore, in the `links/current`
document of the `nostalgi-578d8` project. They are edited on https://sada-sama.web.app, not here.

This repository holds one thing: a scheduled GitHub Actions workflow that

1. reads `links/current` from Firestore (public read, no secret),
2. reads the last published state from https://sada-sama.web.app/app/publish.json,
3. stops immediately when the saved revision is already the published one,
4. otherwise downloads the zip that is live now, replaces only
   `Sada/resources/app/app/links.json` inside it, and publishes the result to
   https://sada-sama.web.app/sada.zip together with `/app/links.json`, the file list, and a
   `/app/publish.json` saying what happened.

The app itself is never in this repository. GitHub refuses files over 100 MB and `Sada.exe`
alone is 129.9 MB, so the zip is always pulled from the site and rebuilt in the runner.

Nothing the site serves changes until the last release call: the new zip is built and checked in
the runner, uploaded into a Hosting version nobody can see, and only then released. If a check
after the release fails, the workflow re-releases the previous version itself.

No secret is stored anywhere. The run signs in to Google with this repository's own identity
(GitHub OIDC -> Google Workload Identity, provider `sada-links`, condition
`assertion.repository == "nostalgi-app/sada-links"`) and impersonates the deploy service account
for the length of the run.

Runs every five minutes. GitHub's scheduler is not exact: a run can start a few minutes late, and
a scheduled run can be dropped when GitHub is busy. The next run picks the change up.
