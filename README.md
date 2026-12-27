# sada-links

The publisher for the links file inside the Sada download.

The seven links the Sada program reads at startup live in Firestore, in the `links/current`
document of the `nostalgi-578d8` project. They are edited on https://sada-sama.web.app, not here.

This repository holds one thing: a workflow that publishes those links to the site. It runs only
when it is asked to. There is no schedule and no push trigger: nothing runs unless an edit happened.

What one run does:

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

## Storage: only the live version is kept

Hosting stores every version in full, and every version here carries the whole 107 MB zip. The free
allowance is 10 GB, so about 90 publishes would fill it and the site would be switched off.

So each successful run, after the new version is verified and released, deletes every other
version of the site: one call per version,
`DELETE https://firebasehosting.googleapis.com/v1beta1/sites/sada-sama/versions/<version id>`,
then it lists the versions and the run says how many are left. The live version is never a delete
target. The deletes happen strictly after the served zip, `/app/links.json` and `/app/publish.json`
have been checked, so a build that fails verification is rolled back and nothing is deleted.

If a delete fails, the run still succeeds and the site stays up on the live version; the versions
that could not be deleted are named in the run, and the next publish tries again.

**There is no older version to go back to.** After a successful publish the previous version is
gone, by choice: it is what keeps the storage inside the free allowance. What protects a bad build
is the check that runs before anything is released, not a rollback copy. A build that fails that
check is rolled back to the version that is live at the time, which has not been deleted yet.

## What can start a run, and what that can and cannot do

The page holds a fine-grained GitHub token so it can ask for a run when she presses Save. The page
is public, so treat that token as public. It is limited to:

* one repository: `nostalgi-app/sada-links`,
* one permission: **Actions, read and write**. Nothing else: no contents, no workflows, no
  packages, no pull requests, no secrets, no administration, and no access to any other
  repository or to her account.

What a copy of it can do: start a run of this workflow, and read the run list. That is all.

What a copy of it cannot do: change this workflow, change any file in this repository, read
anything private, or publish anything she did not save. A run reads `links/current` from Firestore
itself, and Firestore accepts writes to that document only from her signed-in account, so the
published links can only ever be the ones she saved on the page. The request that starts a run
carries no data the workflow reads.

To revoke it: GitHub -> Settings -> Developer settings -> Fine-grained tokens -> the token named
`sada-links dispatch` -> Delete. Publishing stops immediately; the site keeps serving the last
good zip. To replace it: create a new fine-grained token with access to `nostalgi-app/sada-links`
and the Actions permission only, then put it in `DISPATCH_TOKEN` in the page's script
(`sada/index.html` on https://sada-sama.web.app) and upload the page again.

Starting a run by hand: Actions -> Publish the links -> Run workflow. Same token can do it, and so
can anyone signed in to the repository.

## The Google side

No secret is stored anywhere. A run signs in to Google with this repository's own identity
(GitHub OIDC -> Google Workload Identity, provider `sada-links`, condition
`assertion.repository == "nostalgi-app/sada-links"`) and impersonates the deploy service account
for the length of the run. A run from any other repository cannot get that identity.
