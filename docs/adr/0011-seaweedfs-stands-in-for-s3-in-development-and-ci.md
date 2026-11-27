# SeaweedFS stands in for S3 in development and CI

3.18 keeps Posters in S3 in production and asks for an S3-compatible store in Compose, so the same code runs everywhere with no
AWS account in tests. The store was to be picked from current sources (27 Nov 2026).

## Decision

**SeaweedFS** (`chrislusf/seaweedfs`, Apache-2.0, pinned by version and digest), started as `server -s3`: master, volume, filer
and S3 only. Long maintained (S3 since 2018, release 4.55 of 23 Nov 2026), one container with an ARM image, and one signing key
from the environment.

Tried against 4.55 with boto3 before the choice: a put keeps `Content-Type` and `Cache-Control`; 1,002 keys list as two pages;
anonymous GET works for one bucket while anonymous list, put and delete answer 403; a wrong secret answers
`SignatureDoesNotMatch`.

Two settings are needed on kept data, both found by trying (`docker-compose.yml`): `-master.raftHashicorp` and
`-ip=posters-store`. Without them a restart took 28 s before it could write, and a new container address broke every write.

## Options not taken

- **MinIO**: the usual answer until 2025; its community edition stopped publishing images, entered maintenance mode and was
  archived in 2026.
- **RustFS** (Apache-2.0): young, with few main contributors.
- **Garage** (AGPL-3.0): needs its own config file and a set-up step for keys and layout; built for clusters.
- **Adobe S3Mock, S3Proxy**: stand-ins for tests; not looked at further once SeaweedFS passed every check.

## Where it differs from S3

A put into a bucket that does not exist creates it (with the admin key), where S3 answers `NoSuchBucket`. The store does not add
`X-Content-Type-Options: nosniff`; in production CloudFront adds it.
