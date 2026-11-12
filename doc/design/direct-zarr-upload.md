# Direct Zarr Upload

Status: draft

This is the first of two proposals that change how Zarr archives are uploaded
and checksummed. It takes the API out of the path of every object: clients
upload directly to S3 with temporary credentials. The second,
[Consistent Zarr Chunk Checksumming](./consistent-zarr-chunk-checksumming.md),
builds on it to base Zarr checksums on a SHA-1 of each object. This proposal
can be released on its own.

## Background

The current flow is described in [Zarr Upload Process Simplification](./zarr-performance-redesign.md).
In it, every object goes through the API. To upload, a client calls
`POST /zarr/{zarr_id}/files/` with up to 255 paths and receives a presigned
`PUT` URL for each. Each call takes a row lock on the Zarr, signs every URL, and
writes an audit record containing every path. To delete, the API server itself
issues a `HEAD` and a `DELETE` to S3 for each path, serially, inside the
request. A Zarr with millions of chunks needs thousands of API round trips
whose only purpose is to hand out permission to touch one key at a time.


## Proposal

The API mints temporary AWS credentials through STS that allow a client to
write and delete objects under one Zarr's S3 prefix (`zarr/<zarr_id>/`) and
nowhere else. The client then talks to S3 directly. Uploads remain single-part,
and the checksum is unchanged.

```mermaid
sequenceDiagram
    autonumber

    participant S3
    participant Client as dandi-cli
    participant Server
    participant STS
    participant Worker

    Client->>+Server: Create a Zarr Archive
    Server-->>-Client: PENDING Zarr Archive

    Client->>+Server: Request upload credentials for the Zarr
    Server->>+STS: AssumeRole (session policy scoped to zarr/<zarr_id>/)
    STS-->>-Server: Temporary credentials
    Server-->>-Client: Credentials, bucket, prefix, required tags, expiration

    loop until all files are uploaded and stale files removed
        Client->>S3: PutObject / DeleteObject under zarr/<zarr_id>/
        opt credentials near expiry
            Client->>Server: Request upload credentials again
        end
    end

    Client->>+Server: Finalize Zarr Archive
    Server-->>-Client: UPLOADED Zarr Archive
    Note over Server,Worker: Wait until the Zarr's upload credentials have expired
    Server->>Worker: Compute tree checksum for Zarr Archive

    loop
        Client->>+Server: Check for COMPLETE Zarr Archive
        Server-->>-Client: UPLOADED/INGESTING/COMPLETE Zarr Archive
    end

    Client->>Client: Verify zarr checksum with local
```

Creation, finalization, and the client-side checksum comparison are unchanged.
Ingestion is unchanged except for when it starts. One API call replaces all of
the per-batch calls.

## API

`POST /api/zarr/{zarr_id}/credentials/` takes no request body.

- The caller must be an owner of the Zarr's dandiset (`403` otherwise).
- The Zarr must not be `UPLOADED` or `INGESTING` (`400` otherwise).
- The dandiset must not have an unembargo in progress (`400`).
- The deployment must have an upload role configured (`501` otherwise), so
  that the application can be deployed before the infrastructure exists.

On success the Zarr is marked `PENDING` (checksum, size, and file count are
reset, as the upload endpoint does today), the expiration of the new
credentials is recorded on the Zarr, an audit record is written, and the
response is:

```json
{
  "credentials": {
    "access_key_id": "ASIA...",
    "secret_access_key": "...",
    "session_token": "...",
    "expiration": "2026-11-12T22:00:00Z"
  },
  "bucket": "dandiarchive",
  "prefix": "zarr/5ab8a7d5-3e0c-4b0e-9a37-0d8f6a2b9d11/",
  "region": "us-east-2",
  "endpoint_url": null,
  "object_tags": {"embargoed": "true"}
}
```

- `endpoint_url` is `null` on AWS and set for S3-compatible deployments (MinIO).
- `object_tags` are tags the client **must** send (as `x-amz-tagging`) with
  every upload. It is `{}` for a Zarr in an open dandiset, in which case the
  client must not send an `embargoed` tag at all. S3 rejects uploads that break
  either rule.

The endpoint may be called any number of times; each call returns an
independent set of credentials. This is how a long upload refreshes them.

`POST` and `DELETE /zarr/{zarr_id}/files/` are removed, once a dandi-cli
release that uses credentials is available (see [Rollout](#rollout)). Every
write to a Zarr then goes through this endpoint.
`GET /zarr/{zarr_id}/files/` (listing) is unaffected and remains how a client
discovers what is already uploaded.

## Credential scope

Credentials come from `sts:AssumeRole` on a dedicated upload role, with an
inline session policy generated per request. For an embargoed Zarr:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:PutObjectTagging"],
      "Resource": "arn:aws:s3:::<bucket>/zarr/<zarr_id>/*",
      "Condition": {
        "StringEquals": {"s3:RequestObjectTag/embargoed": "true"}
      }
    },
    {
      "Effect": "Allow",
      "Action": "s3:DeleteObject",
      "Resource": "arn:aws:s3:::<bucket>/zarr/<zarr_id>/*"
    }
  ]
}
```

S3 requires `s3:PutObjectTagging` in addition to `s3:PutObject` for an upload
that sets tags, so both are granted, and both only when the request sets
`embargoed=true`. That also permits the standalone tagging call, but only to
set `embargoed=true` again; removing the tag needs `s3:DeleteObjectTagging`,
which is not granted.

For an open Zarr the first statement grants `s3:PutObject` alone, with the
condition `{"Null": {"s3:RequestObjectTag/embargoed": "true"}}`. An owner
therefore cannot tag objects in an open dandiset as embargoed and make them
publicly unreadable.

| Operation | Result |
| --- | --- |
| `PutObject` under its own prefix, correctly tagged | allowed |
| `DeleteObject` under its own prefix | allowed (creates a delete marker; the bucket is versioned) |
| Anything under another Zarr's prefix, `blobs/`, `dandisets/` | denied |
| Changing or removing the `embargoed` tag on an existing object | denied |
| `GetObject`, `ListBucket`, `PutObjectAcl` | not granted by the session |
| `DeleteObjectVersion` | not granted, and already denied for everyone by the bucket policy |

- **Duration**: 15 minutes by default (setting), and clients refresh.
  `AssumeRole` allows 15 minutes to 12 hours, bounded by the role's
  `MaxSessionDuration`. The default is the shortest available because the
  lifetime is also the longest a client waits for ingestion after it
  finalizes (see
  [Ingestion waits for credentials to expire](#ingestion-waits-for-credentials-to-expire)).
- **Session name**: `u<user_id>-z<zarr_id>` (fits the 64 character limit). It
  appears as the requester in S3 server access logs, which are already enabled
  on the bucket, so every object write and delete remains attributable to a user.
- **Revocation**: individual credentials cannot be revoked. All sessions issued
  before a point in time can be, by attaching a deny on `aws:TokenIssueTime` to
  the role; a single Zarr or user can be blocked with an explicit deny. These
  are operator actions, so routine events rely on the short lifetime instead.

## Policies

Three policies are permanent infrastructure, one set per bucket. The fourth is
the session policy above, built per request and never stored in AWS.

1. **Role trust policy**: only the bucket's API IAM user may assume the role.
2. **Role permission policy**: `s3:PutObject`, `s3:PutObjectTagging`, and
   `s3:DeleteObject` on `<bucket>/zarr/*`. This is a ceiling that the
   application cannot exceed, whatever session policy it passes.
3. **Bucket policy statement**: the same actions on `zarr/*`, granted to the
   role. This is required for the production bucket, which is in a different
   account from the role, and harmless for the sandbox bucket.

A request succeeds only if the role policy, the session policy, and (across
accounts) the bucket policy all allow it. Neither static policy mentions an
individual Zarr or the embargo tag.

## What the server no longer controls

With presigned URLs the server chose the key, pinned the `Content-MD5`, and
forced a single-part `PUT`. With credentials the client drives S3 directly.

**Integrity.** Unchanged in effect. The Zarr checksum is built from each
object's ETag, the client compares the server-computed checksum with its
locally computed one, and a mismatch means something is missing or corrupt.
Clients should still send `Content-MD5` so that S3 rejects a corrupted transfer
immediately.

**Single-part uploads.** Uploads must be single-part, because the
checksum still depends on the ETag. This is a client contract and is not
enforced: `s3:PutObject` also authorizes creating a multipart upload, uploading
its parts, and completing it, and IAM has no condition that separates them. A
client that breaks the contract gets a Zarr whose server-computed checksum does
not match its local one, which is the existing signal that an upload went
wrong. Note that boto3's `upload_file` switches to multipart at 8 MB by
default, so a client cannot leave this to its SDK.
[Consistent Zarr Chunk Checksumming](./consistent-zarr-chunk-checksumming.md)
removes the dependency altogether.

**Key hygiene.** `validate_zarr_path` exists because the server builds an S3
key from a path the client supplies and normalizes it, so a `..` segment could
make a requested presigned URL point outside its Zarr. With credentials the
server builds no key. IAM matches the literal key, so a `..` segment cannot
escape the prefix. It can now exist as a literal object key under the Zarr's
own prefix, which is acceptable: it is listed and counted like any other
object, and the API still rejects such a path wherever it accepts one. Keys
are not validated at ingestion, and ingestion still cannot reject a Zarr.

**Writes after finalize.** Credentials stay valid until they expire, including
after the client calls finalize, and cannot be revoked at that point.
Ingestion waits for them instead, as described in the next section.

**Audit.** `upload_zarr_chunks` and `delete_zarr_chunks` records list every
path. The server no longer sees paths, so the new flow writes a single
`issue_zarr_credentials` record per call (user, Zarr, expiration). Per-object
history moves to the S3 access logs, keyed by session name. The two older
record types are no longer written, and existing records are kept.

## Ingestion waits for credentials to expire

A Zarr is not ingested while any credentials issued for it can still be used.

- The Zarr records the latest expiration among the credentials issued for it.
- Finalize is accepted at any time and moves the Zarr to `UPLOADED`. No
  credentials are issued for an `UPLOADED` or `INGESTING` Zarr, so from that
  point the recorded expiration cannot move.
- Ingestion starts once that expiration and a short grace period have passed.
  This holds however ingestion is requested, including from the admin and the
  management command. A periodic task starts the ingestion of `UPLOADED` Zarrs
  as they become eligible, so that no task has to be scheduled far ahead.

What this changes:

- **The checksum describes the bucket.** Nothing can write to the Zarr during
  or after ingestion. Today a presigned URL stays valid for 6 hours after it
  is issued, and a client can change a Zarr after its checksum has been
  recorded. This holds once the presigned URL endpoints have been removed.
- **Clients wait.** After finalizing, a client waits for as long as its newest
  credentials have left to run, which is up to the full lifetime. Today
  ingestion starts immediately. A Zarr that uploads in seconds will wait most
  of 15 minutes for its checksum. A client that is close to finishing should
  not refresh its credentials. See [Open questions](#open-questions).
- **Requests in progress.** A request that began before the credentials
  expired is expected to be allowed to finish. The grace period covers small
  objects. A large upload still in progress when its credentials expire can
  land after ingestion has started, which is a much narrower version of
  today's window.

## Embargo

- For a Zarr in an embargoed dandiset, the session policy only allows an upload
  that carries `embargoed=true`, replacing the tag that is baked into presigned
  URLs today.
- The bucket policy's embargo `Deny` is conditioned on `s3:ExistingObjectTag`,
  which S3 documents as unsupported for the `PUT Object` and `DELETE Object`
  operations. It should therefore not block the upload role from overwriting or
  deleting embargoed objects. Whether that holds for the `s3:PutObjectTagging`
  check made as part of a tagged overwrite is not stated in the documentation
  and must be confirmed on the sandbox bucket. If the overwrite is denied, the
  upload role has to be exempted from that statement, paired with a second
  `Deny` that keeps it away from every action other than its own.
- Credentials are not issued while an unembargo is in progress, and an
  unembargo does not start while any Zarr in the dandiset has credentials that
  have not expired. Together these prevent credentials issued shortly before
  an unembargo from writing `embargoed=true` objects after the tags have been
  removed. The same race exists with presigned URLs today, with a 6 hour
  window, and closes when their endpoints are removed.

## Changes

In `dandi-infrastructure`, per bucket: the role and the three policies above; a
lifecycle rule aborting incomplete multipart uploads under `zarr/` (none exists
today, and nothing prevents a client from starting one); and a config var with
the role ARN for each Heroku app.

In `dandi-archive`: settings for the role ARN and credential lifetime; an
`AssumeRole` helper on the storage class; the `credentials` endpoint; the
`issue_zarr_credentials` audit record type; the latest credential expiration
on the Zarr, with ingestion and unembargo held until it has passed;
advertising the capability in `/api/info/`; and, as the last step of the
rollout, removing `POST` and `DELETE /zarr/{zarr_id}/files/` with their
presigned URL and audit code, and raising `cli-minimal-version`.

In `dandi-cli`: use the credentials with an S3 client, obey `object_tags`,
upload with single-part puts and `Content-MD5`, refresh before `expiration`
but not when nearly finished, batch deletes with `DeleteObjects`, and expect
ingestion to start only after the credentials expire. boto3 is currently only
an optional dependency of dandi-cli.

## Rollout

1. **Infrastructure.** The upload role and its policies are created, and the
   role ARN is set on each app.
2. **Server.** The credentials endpoint and the wait for credentials to expire
   are released. The old upload and delete endpoints still work, so released
   clients are unaffected.
3. **Client.** A dandi-cli release uploads and deletes with credentials when
   the server advertises them.
4. **Removal.** `POST` and `DELETE /zarr/{zarr_id}/files/` are removed, and
   `cli-minimal-version` is raised to that dandi-cli release.

Between steps 2 and 4 a Zarr can still be written through presigned URLs,
which the wait for credentials and the unembargo rule do not cover. From step
4 on they cover every write.

After step 4 a deployment without an upload role cannot upload Zarrs at all.
Every deployment of the archive therefore needs the role before it takes that
release. MinIO issues credentials without a role, so the development and test
settings only carry a placeholder ARN and need nothing more.

## Local development and testing

The MinIO image used by `docker-compose.yml` implements `AssumeRole` with an
inline policy, using the existing root credentials and no extra configuration.
It enforces the prefix scoping and both tag conditions, so the test suite
exercises real enforcement rather than mocking STS. Two differences from S3:

- MinIO rejects keys containing `..` outright, whereas S3 accepts them.
- MinIO authorizes a tagged upload with `s3:PutObject` alone, whereas S3 also
  requires `s3:PutObjectTagging`. A policy that is missing that action passes
  locally and fails on AWS.

## Alternatives considered

**`GetFederationToken` in place of `AssumeRole`.** It needs no role, but the
session policy would be the only thing narrowing the API user's `s3:*`, all
outstanding sessions could only be revoked by rotating the API user's key, and
MinIO does not implement it.

## Verification status

Verified against real AWS: a test bucket was created, along with a test role
that is permitted to write to that bucket. A temporary session was then
created through STS, with a session policy scoped to one Zarr prefix. With the
credentials of that session, uploads succeeded only beneath the Zarr prefix
that the session allowed, and were denied everywhere else in the bucket.

Not yet verified against real AWS:

- A tagged overwrite of an existing embargoed object by the upload role. This
  can be tried on the sandbox bucket.
- The cross-account combination of role policy, session policy, and bucket
  policy. This cannot be tried on the sandbox bucket, which is in the same
  account as its role; only the production bucket is cross-account.
- Whether a request that is in progress when its credentials expire is allowed
  to finish. The design assumes that it is.

## Open questions

1. **The wait after finalize.** A client waits for ingestion for as long as
   its newest credentials have left to run, and STS does not issue credentials
   for less than 15 minutes. A small Zarr can therefore wait most of 15
   minutes for a checksum that is available almost immediately today. If that
   is too long, a condition on `aws:CurrentTime` in the session policy could
   end a session's access before its STS expiration, at the price of more
   frequent refreshes. This has not been tried.
2. **Requests in progress at expiry.** How long the grace period should be,
   and whether a large upload that is still in progress when its credentials
   expire needs more than a grace period.
3. **Audit detail.** Whether credential-level audit records plus S3 access
   logs are an acceptable replacement for per-path audit records. A 15 minute
   lifetime means four records per hour of upload.
