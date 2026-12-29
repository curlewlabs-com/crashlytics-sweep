# Crashlytics Sweep

File Firebase Crashlytics buckets as GitHub issues and link back from
Crashlytics so a recurring sweep can pick up fresh buckets without filing them
again. The sweep reads a rolling window, which gives late-arriving events
another chance to show up.

## Run from source

The first tagged release is pending. Use Python 3.14 and install the
[Firebase CLI](https://firebase.google.com/docs/cli) and the
[GitHub CLI](https://cli.github.com/). Sign in with `firebase login` and
`gh auth login --hostname github.com`. The Firebase account needs to read reports
and notes and, in filing mode, add notes. The GitHub account needs write access
to create labeled issues in the destination. Create the sweep's label once there,
using the same repository you pass to the command:

```sh
gh label create crashlytics-sweep --repo OWNER/REPO --description "Filed by Crashlytics Sweep"
```

From the source checkout:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m crashlytics_sweep --project-number PROJECT_NUMBER --app-id APP_ID --repo OWNER/REPO
```

Find the project number and Firebase App ID in Firebase project settings. The
App ID identifies the registered mobile app, such as
`1:123456789012:android:0123456789abcdef`. Run the command once per app.

The command previews new issues and backlink repairs for open Crashlytics
buckets. Add `--file` to apply the plan. If the number of new issues exceeds
`--max-file`, it prints the plan and exits before any writes. Adjust
`--lookback-days` if ingestion lag or an interrupted schedule calls for a wider
window.

Issue titles use the Crashlytics bucket title, which can include application
details. The issue body includes aggregate counts and a link to the console.
Choose a GitHub repository whose visibility is suitable for that information.

## How repeat runs work

A bucket's identity comes from its Firebase App ID and Crashlytics issue ID.
A note on the bucket records the GitHub API URL with the repository's numeric ID,
which stays stable across renames. The issue owns the bucket even after it closes.
To open it on GitHub, pass the note's URL to `gh api` and read `html_url`.

```sh
gh api 'https://api.github.com/repositories/REPOSITORY_ID/issues/ISSUE_NUMBER' --jq .html_url
```

If an issue was created but its backlink could not be written, the next run
looks for its exact marker among issues with the `crashlytics-sweep` label,
including closed issues. Keep the label and the marker on sweep filings.
A failed read aborts planning. If a note write failed and the bucket is
still in the report window, fix the reported problem and rerun. If the bucket
has closed or aged out, open the Firebase console link in the error and add
the exact printed note if it is missing. Run one filing process at a time for
each app and repository pair.

## License

Licensed under either of

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE))
- MIT license ([LICENSE-MIT](LICENSE-MIT))

at your option.

### Contribution

By submitting a contribution for inclusion in this project, you agree that it
is dual licensed as above, without any additional terms or conditions.
