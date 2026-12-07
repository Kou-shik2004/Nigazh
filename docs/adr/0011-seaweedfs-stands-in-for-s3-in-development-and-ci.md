# SeaweedFS stands in for S3 in development and CI

Status: accepted on 28 Nov 2026.

## Context

Posters are kept in S3 in production. Development, staging and the tests need an S3-compatible store in Docker
Compose, so the same code runs everywhere with no AWS account.

## Decision

SeaweedFS (`chrislusf/seaweedfs`, Apache-2.0, pinned by version and digest), started as `server -s3`: master, volume,
filer and S3 in one container, with one signing key from the environment. It has been maintained for years (S3 since
2018; release 4.55 on 23 Nov 2026) and has an ARM image.

Tried against 4.55 with boto3 before the choice: a put keeps `Content-Type` and `Cache-Control`; 1,002 keys list as
two pages; an anonymous GET works for one bucket while an anonymous list, put and delete answer 403; a wrong secret
answers `SignatureDoesNotMatch`.

Two settings in [`docker-compose.yml`](../../docker-compose.yml) are needed for kept data, both found by trying:
`-master.raftHashicorp` and `-ip=posters-store`. Without them, a restart took 28 s before it could write, and a new
container address broke every write.

## Options considered

- MinIO: the usual answer until 2025, but its community edition stopped publishing images, went into maintenance mode
  and was archived in 2026.
- RustFS (Apache-2.0): young, with few main contributors.
- Garage (AGPL-3.0): needs its own config file and a set-up step for keys and layout; built for clusters.
- Adobe S3Mock, S3Proxy: test stand-ins, not looked at further once SeaweedFS passed every check.

## Consequences

Two differences from S3 remain. A put into a bucket that does not exist creates it (with the admin key), where S3
answers `NoSuchBucket`. The store does not add `X-Content-Type-Options: nosniff`; in production, CloudFront adds it.
