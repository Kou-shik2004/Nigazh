# Going back to the previous version

Use this when a deploy broke the site or the API and the fix is not ready.

## Before you start

Find the commits to go back to. Every run of the `deploy` workflow writes in its summary which backend and frontend
commits it made live ("backend is now …", "frontend is now …"). The commits before them are in the summary of the
deploy before.

## Steps

1. In the repository on GitHub: Actions, `deploy`, "Run workflow", branch `main`.
2. Fill only the side that is broken, each with the full 40-character commit that was live before:
   - `rollback_backend`: the API, workers and scheduler. The old image is deployed without migrating.
   - `rollback_frontend`: the page. The old build's `index.html` is put back.
3. Run it.

## Check it worked

The workflow checks its own work: the backend side runs `scripts/smoke.sh` against the site, and the page side loads
the page and calls `/api/health`. Then open the site and do the step that
was broken.

## Limits

- No migration is undone. The API only adds within `v1`, and each migration works with the code before it, so the old
  image runs against the newer database. A migration that broke data is fixed forward, or the database is restored
  ([database-restore.md](database-restore.md)).
- The bucket keeps the files of the last three page builds, so the page can go back two builds at most.
- A backend rollback wakes a sleeping database first, like every deploy, and can take up to 15 minutes longer
  ([sleeping-database.md](sleeping-database.md)).

Run a rollback once on a quiet day before it is ever needed.
