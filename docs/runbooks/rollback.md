# Going back to the previous version

Every deploy's summary in GitHub says which backend and frontend commits are live. The ones before it are in the
summary of the deploy before.

1. In the repository: Actions, `deploy`, "Run workflow", branch `main`.
2. `rollback_backend`: the full 40-character commit that was live before. `rollback_frontend`: the same for the page.
   Fill only the side that is broken.
3. Run. The backend side deploys the old image **without migrating**; the page side copies the old `index.html` back.

No migration is undone. The API only ever adds within `v1`, and each migration works with the code before it, so the
old image runs against the newer database. A migration that broke data is fixed forward, or the database is restored
(`database-restore.md`).

Only the last three builds' files are kept in the bucket, so the page can go back two builds at most.

Run it once on a quiet day before it is ever needed (D40).
