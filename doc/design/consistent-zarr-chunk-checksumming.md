# Consistent Zarr Chunk Checksumming

Status: draft

This is the second of two proposals that change how Zarr archives are uploaded
and checksummed. The first, [Direct Zarr Upload](./direct-zarr-upload.md), has
clients upload directly to S3 with temporary credentials. This one bases Zarr
checksums on a SHA-1 of each object, so that an object's checksum no longer
depends on how it was uploaded, and with that allows multipart uploads. It
depends on the first.

## Background

A Zarr's checksum is an aggregate of each object's S3 ETag. An ETag is the MD5
of the content only when the object was uploaded with a single `PUT`. For a
multipart upload it is derived from the MD5 of each part, so it depends on
where the part boundaries fall. A single `PUT` is limited to 5 GB, so the Zarr
checksum as defined today cannot cover larger objects without the client and
server also agreeing on part sizes.

## Proposal

The Zarr checksum is rebuilt on a SHA-1 of each object's content in place of
its ETag. During upload, the client computes the SHA-1 of each local file,
and uses that to construct the zarr checksum. For single-part uploads, this
SHA-1 checksum can be included in the request, and S3 will verify it, such that
if the upload succeeds, the client-provided SHA-1 is guaranteed to match the
object's content.

A Lambda function follows every upload and delete under `zarr/` and maintains a
DynamoDB table with one row per object, holding its SHA-1. For single-part
uploads where the SHA-1 is provided by the client, all the Lambda function needs
to do is place that value into the DynamoDB table. For multi-part uploads, the
Lambda function must first compute the SHA-1 checksum of the uploaded object.
This presents a limit on the size that a zarr chunk can reasonably be, before
hitting the Lambda 15 minute timeout. There are ways around this in theory,
but most zarr chunks should not be anywhere near this limit.

Zarr ingestion queries the DynamoDB table, keeping it efficient. A SHA-1 of the
content is the same however the object was uploaded, which is also what makes
[multipart uploads](#multipart-uploads) possible.



## The Lambda function

The function keeps the DynamoDB table equal to the current contents of every `sha1`
Zarr. It does not write to the bucket.

- **Trigger.** S3 event notifications for `s3:ObjectCreated:*` and
  `s3:ObjectRemoved:*`, filtered to the `zarr/` prefix, delivered to a queue
  that the function consumes, with a dead-letter queue for events it cannot
  process. Created events cover single-part uploads, completed multipart
  uploads, and copies, whichever flow created the object.
- **Uploads.** A created event names the object's key, version, size, and
  ETag. The function reads that version: it takes the stored full-object SHA-1
  if S3 has one, or else streams the object and computes it. It then writes the
  row.
- **Deletes.** The bucket is versioned, and upload credentials can only delete
  without naming a version, which creates a delete marker and produces
  `s3:ObjectRemoved:DeleteMarkerCreated`. The function marks the row as deleted
  (`deleted` is set and `sha1` removed). The row is kept as a tombstone for the
  reason given under ordering. The permanent deletion of one version produces
  `s3:ObjectRemoved:Delete`. Nothing in the upload flow can do that, and the
  function acts on it only if it names the version the row describes.
- **Ordering.** S3 delivers events at least once, usually within seconds but
  sometimes after a minute or more, and not necessarily in order. Created and
  removed events both carry a `sequencer`, which orders the events for one key.
  The function stores it with the row, padded to a fixed width so that it
  compares as a string, and makes every write conditional on the row not
  already holding the same or a later sequencer. A duplicate event does
  nothing. An upload event that arrives after the event for a later delete of
  the same key does not bring the object back, which is why a delete leaves a
  tombstone in place of removing the row. Tombstones are removed by the table's
  TTL after a period longer than the queue retains events, and readers skip
  them.
- **Restores.** Removing a delete marker makes the previous version current
  again and produces no created event. An operator who restores objects this
  way has to reconcile the Zarr afterwards (see [Ingestion](#ingestion)).
- **Garbage collection.** Deleting a Zarr's objects produces the same removed
  events, so its rows are cleaned up without the API being involved.
- **Permissions.** The function's role needs to read object versions and their
  attributes under `zarr/`, and to write to the table. It must also be added to
  the principals exempted from the bucket policy's embargo `Deny`, alongside
  the API user, or it cannot read embargoed objects.
- **Limits.** An invocation can run for at most 15 minutes, which caps the
  size of object the function can hash. See [Open questions](#open-questions).


## The DynamoDB table

This design constructs a DynamoDB table, with one row per zarr chunk.
Neither object tags nor S3's stored checksums are returned by an object
listing, so a digest kept on the object costs one request per object to read.
A table can be read in bulk.

| Attribute | Content |
| --- | --- |
| `zarr_id` (partition key) | The Zarr the object belongs to |
| `key` (sort key) | The object's depth and its path within the Zarr, for example `0003#0/0/1` |
| `sha1` | SHA-1 of the object's content |
| `size`, `etag`, `version_id` | The object version the SHA-1 was computed from |
| `sequencer` | Position of the S3 event that produced the row, used to order events |
| `deleted`, `expires` | Set when the object has been deleted (see below) |

**Sort key.** DynamoDB returns the rows of one partition ordered by the bytes
of the sort key, ascending or descending. The sort key is the path within the
Zarr prefixed by its depth (the number of path segments, zero padded), so a
query returns a Zarr's objects ordered by depth, and by path within one depth.
Depth is the measure `zarr_checksum` already orders its tree by. Read deepest
first, this gives ingestion two things:

- Every entry of a directory arrives before anything shallower, and entries of
  the same directory are adjacent. The checksum tree can digest each directory
  as soon as the read moves past it, where today it holds every object of the
  Zarr in memory before it starts.
- Each depth is a contiguous range of sort keys, so the depths can be read in
  parallel.

An S3 key is at most 1,024 bytes, which is also the limit on a sort key. The
`zarr/<zarr_id>/` prefix that the sort key leaves out is longer than the depth
prefix it adds, so every valid key fits.


## Flow Diagram
```mermaid
flowchart TD
    subgraph client["Client, using upload credentials"]
        put["Single-part upload<br/>PutObject, with x-amz-checksum-sha1"]
        mpu["Multipart upload<br/>create, upload parts, complete"]
        del["Delete<br/>DeleteObject"]
        fin["Finalize Zarr"]
    end

    put --> created(["S3 event: object created"])
    mpu --> created
    del --> removed(["S3 event: delete marker created"])

    subgraph lambda["Lambda function"]
        stored{"Does S3 hold a verified<br/>full-object SHA-1?"}
        copy["Take the stored SHA-1"]
        hash["Stream the object<br/>and compute the SHA-1"]
        tomb["Mark the row as deleted"]
        newer{"Is the event newer than<br/>the row's sequencer?"}
        drop["Discard the event"]
    end

    created --> stored
    stored -- "Yes: single-part upload that sent one" --> copy
    stored -- "No: multipart upload, or none sent" --> hash
    removed --> tomb
    copy --> newer
    hash --> newer
    tomb --> newer
    newer -- No --> drop
    newer -- Yes --> table[("DynamoDB table<br/>one row per object")]

    subgraph ingest["Ingestion"]
        expired{"Have the Zarr's upload<br/>credentials expired?"}
        wait["Wait"]
        read["Read the Zarr's rows, deepest first,<br/>and list its objects in S3"]
        match{"Does the table match<br/>the listing?"}
        reconcile["Wait and retry, then invoke the<br/>function for the paths that differ"]
        complete["Record the tree checksum<br/>Zarr is COMPLETE"]
    end

    fin --> expired
    expired -- No --> wait
    wait --> expired
    expired -- Yes --> read
    table -.-> read
    read --> match
    match -- Yes --> complete
    match -- No --> reconcile
    reconcile --> read
```

**S3's own checksums.** S3 does have a built-in way to store a checksum on an
object, and it was considered as the store:

- A client can send `x-amz-checksum-sha1` with a `PutObject`. S3 verifies it
  against the bytes it received, rejects the upload on a mismatch, and stores
  it with the object.
- For a multipart upload, S3 offers a full-object checksum only for CRC-based
  algorithms. For SHA-1 it stores a composite checksum derived from the
  checksum of each part, which has the same dependence on part boundaries as a
  multipart ETag.
- A stored checksum cannot be added to an existing object. Copying the object
  onto itself can add one, but that creates a new object version, is limited to
  the size that `CopyObject` supports, and yields a composite checksum for
  larger objects.
- IAM has no condition key for checksums, so a session policy cannot require
  the client to send one.

The built-in checksum therefore cannot be the store: it does not cover
multipart objects or existing objects, it is optional for the client, and it
cannot be read in bulk. It is still used in two ways. Clients should send
`x-amz-checksum-sha1` with single-part uploads, which replaces `Content-MD5` as
the transfer integrity check. And when an object already carries a full-object
SHA-1 that S3 has verified, the function copies that value into the row without
downloading the object.


## Ingestion

A Zarr is not ingested until its upload credentials have expired (see
[Ingestion waits for credentials to expire](./direct-zarr-upload.md#ingestion-waits-for-credentials-to-expire)
in Direct Zarr Upload). This proposal relies on that in two ways. Nothing is
writing to the Zarr while it is ingested, so the table and the bucket can be
compared without either one moving. And the function has had the remaining
lifetime of the credentials to work through the Zarr's events, so the table is
normally complete when ingestion begins.

Ingestion should not start at the moment the credentials expire. A small buffer
is left between the expiration and the start of ingestion, so that ingestion
does not act while events for the last writes may still be on their way to
the function or being processed by it. This is the grace period that Direct
Zarr Upload already places after the expiration, and its length has to allow
for the function as well as for requests still in progress. S3 gives no upper
bound on how long an event can take to arrive, so the buffer makes a late
event unlikely and does not rule one out. The check against the listing below
is what catches the rest.

For a `sha1` Zarr, ingestion:

1. Reads every row for the Zarr from the table, deepest first, with a strongly
   consistent query, skips tombstones, and feeds each path, size, and SHA-1 to
   the checksum tree.
2. Lists the Zarr's objects in S3, as it does today. The listing returns each
   object's key, size, and ETag.
3. Checks the table against the listing: the number of objects, their total
   size, and a digest over every (path, ETag) pair that does not depend on
   order, since the two sources are ordered differently.
4. If they agree, records the checksum computed in the first step. If they do
   not, the function is behind or an event was lost. Ingestion waits and
   retries for a bounded time, then reconciles: it finds the paths that
   differ, invokes the function for them directly, and checks again. A Zarr
   with an object the function cannot process does not complete.

A table query returns up to 1 MB per request. At an estimated 250 bytes per
row that is about 4,000 objects, compared with 1,000 for a listing request.
Ingestion therefore costs today's listing plus a smaller number of table
reads. It is no faster than today's ingestion, but it stays in the same range
for a Zarr with millions of objects, which one request per object would not.
The listing is now the larger part of the cost; whether to keep it is an
[open question](#open-questions).


## Checksum schemes

Each Zarr has a checksum scheme, stored on `ZarrArchive`:

- `md5`: the current scheme, built from ETags. Every existing Zarr has it.
- `sha1`: the new scheme, built from SHA-1s. Every Zarr created after this
  proposal is released has it.

Writing requires the `sha1` scheme. Once this proposal is released, credentials are
not issued for an `md5` Zarr, so an existing Zarr stays readable and keeps its
checksum, but must be converted before it can be modified (see
[Converting an existing Zarr](#converting-an-existing-zarr)).

The tree algorithm that combines per-object digests into one Zarr checksum is
unchanged; only the per-object digest differs. The two schemes produce
different values for the same content, so the result has to be distinguishable
in asset metadata. See [Open questions](#open-questions).

## Converting an existing Zarr

Converting an `md5` Zarr to `sha1` means computing a SHA-1 for every object it
already contains, then switching its scheme and ingesting it again. It is the
reconcile step from ingestion applied to a Zarr that has no rows yet: the
function is invoked over the Zarr's existing objects instead of by upload
events. The Zarr's checksum changes, so the digest in its asset metadata
changes and the draft version returns to `PENDING`, as after any ingestion.

Conversion is per Zarr and happens only when needed. Zarrs that are never
modified are never converted, and have no rows in the table.

## Client

- Compute a SHA-1 of each file in place of an MD5, and the Zarr checksum
  according to the Zarr's scheme. `zarr_checksum` needs the same change.
- Send `x-amz-checksum-sha1` with each single-part upload.
- **Detecting unchanged files.** dandi-cli decides what to upload by comparing
  each local file's MD5 with the ETag in the listing from
  `GET /zarr/{zarr_id}/files/`. For a `sha1` Zarr it uses a new paginated
  endpoint (for example `GET /zarr/{zarr_id}/digests/`) that returns the path,
  size, and SHA-1 of every object in the Zarr, read from the table in table
  order. The table trails the bucket by the function's delay. An object that
  is not in the table yet is uploaded again, which is harmless, and the final
  checksum comparison still catches any other disagreement.

A client that predates this proposal computes an `md5` checksum locally and
would report every upload to a `sha1` Zarr as a mismatch. Its release therefore
raises the minimum dandi-cli version again. The presigned URL endpoints are
already gone by then (see [Direct Zarr Upload](./direct-zarr-upload.md#rollout)),
so every write to a Zarr goes through credentials and is covered by the wait
for them to expire.

## Multipart uploads

With the checksum independent of the upload method, nothing ties a Zarr object
to a single `PUT`. A client may upload an object with a multipart upload, made
directly against S3, which lifts the 5 GB limit on a Zarr object. There are no
server endpoints for it and no record of uploads in progress. It needs little
beyond the rest of this proposal, and can be enabled with it or afterwards.

- **Permissions.** Nothing has to be granted to make multipart uploads
  possible, since `s3:PutObject` already authorizes them. The session policy,
  role policy, and bucket policy statement gain `s3:ListMultipartUploadParts`
  and `s3:AbortMultipartUpload`, so that a client can resume or abandon an
  upload.
- **Client contract.** The single-part requirement of direct upload is
  lifted. A client may use any part size. Only `sha1` Zarrs are affected,
  since `md5` Zarrs can no longer be written.
- **Embargo tag.** Only the request that creates a multipart upload carries
  tags, but the embargoed session policy requires the tag on every request
  authorized by `s3:PutObject`, which includes the part and completion
  requests. On MinIO those requests are denied unless they also carry the
  `x-amz-tagging` header, and succeed when they do. Whether S3 behaves the same
  way has not been verified.
- **Credential expiry.** Each part and the completion request are authorized
  separately, so an upload that outlasts its credentials continues with
  refreshed ones. An upload that is not completed before the last credentials
  expire never becomes an object, and is not part of the Zarr that is ingested.
- **Abandoned uploads.** The lifecycle rule added for direct upload removes
  the parts of uploads that were never completed.
- **Checksum.** The function handles a completed multipart upload like any
  other new object. S3 has no full-object SHA-1 for it, so the function always
  streams it, and the 15 minute limit applies to exactly these objects.

## Embargo

The function only reads objects, so it cannot interfere with the tag changes
that unembargo makes. It needs the exemption described above and nothing else.

## Changes

In `dandi-infrastructure`: the table; the function, its role, its queues, and
the bucket notification; the function's role added to the embargo exemption;
permission for the API user to read the table and invoke the function; and
the two multipart actions on the upload role and its bucket policy statement.

In `dandi-archive`: the checksum scheme field; refusing credentials for `md5`
Zarrs; ingestion from the table, with the check against the listing and the
reconcile step; the digest listing endpoint; conversion; and the two multipart
actions in the session policy.

In `dandi-schema`, `zarr_checksum`, and `dandi-cli`: the `sha1` scheme.

## Local development and testing

Local development has neither Lambda nor DynamoDB. To facilitate local dev,
the digest store could also be implemented via a table in the application
database. In that mode there is no lambda function, instead invoked via a
celery task. The lambda function itself could remain unchanged, with the input
to it made to match that of S3 events. I am not a huge fan of this approach,
as it introduces significant divergence between dev and prod.

[AWS Emulator](https://github.com/aws/aws-emulator) could potentially be
employed to run the real path locally: the S3 events, the queue, the function,
and the DynamoDB table. Whether it covers each of those services closely enough
has not been evaluated.

## Alternatives considered

**A per-Zarr upload type with server-tracked multipart uploads.** Multipart
ETags can be reproduced by the client if the server dictates the part sizes.
This keeps the checksum tied to the upload method, needs initialize and
complete endpoints and a model for uploads in progress, and cannot mix
single-part and multipart objects in one Zarr. Furthermore, it puts huge load
on the API, as each zarr chunk requires 3 API requests for upload.

**S3's full-object CRC-64/NVME checksum in place of SHA-1.** S3 verifies a
client-supplied full-object CRC-64/NVME for both single-part and multipart
uploads, and computes one itself when the client sends none, so no Lambda
function would be needed. It is rejected because a 64 bit CRC has far too high
a collision rate to serve as the leaf digest of a Merkle tree checksum. SHA-1
is a requirement.

**Object tags as the store.** A `sha1=<hex digest>` tag keeps the digest with
the object, so there is no second store to keep consistent with the bucket.
Three things count against it:

1. Tags are not returned by a listing, so ingestion needs one request per
   object, which is millions of requests for a large Zarr.
2. A tag set can only be replaced as a whole, so the function and unembargo
   would both read, modify, and write it, and could overwrite each other's
   change to the `embargoed` tag.
3. Clients of embargoed Zarrs may set tags, so the session policy would have
   to stop them from setting this one.

**S3 Inventory or S3 Metadata tables to read tags in bulk.** An inventory
report contains neither tags nor checksum values, and is produced daily at
best. S3 Metadata tables do include tags, but the table of current objects is
refreshed about hourly, covers the whole bucket, and is queried through
Athena.

## Open questions

1. **Keeping the listing at ingestion.** The check against the S3 listing is
   what detects a function that is behind, a lost event, and a restored
   object. Dropping it would make ingestion faster than it is today, and
   would leave ingestion trusting the table as it stands when the credentials
   expire.
2. **Identifying the scheme in metadata.** Whether a `sha1` Zarr checksum is
   recorded under a new digest type in `dandi-schema` or under the existing
   `dandi:dandi-zarr-checksum` with a distinguishable format, and whether the
   tree algorithm also switches its own hashing from MD5 to SHA-1.
3. **Triggering conversion.** Whether an owner converts a Zarr explicitly,
   whether requesting credentials for an `md5` Zarr starts conversion, or
   whether it is an administrative operation. Also how conversion interacts
   with Zarr publishing, since a published Zarr's checksum must not change.
4. **Where the function and the table live.** The production bucket is in the
   sponsored account and the API's other resources are in the project
   account. Which account hosts the function, its queues, and the table
   affects the permissions needed and who is billed for them.
5. **Cost of the table.** DynamoDB bills for each write and for storage. This
   should be estimated for the rate of Zarr uploads and for the number of
   objects in the Zarrs expected to be converted.
6. **Objects too large for the function.** The 15 minute limit caps the size
   of object that can be hashed, and IAM cannot limit the size of an upload,
   so a larger object can always arrive. Once the function's throughput has
   been measured, either add a second mechanism that hashes what the function
   cannot, in which case ingestion only takes longer, or set a maximum object
   size and let ingestion reject a Zarr that exceeds it. Rejection would be
   the first way for ingestion to fail on a Zarr's content, and
   `ZarrArchiveStatus` has no failure state: the options are to return the
   Zarr to `PENDING` with an error message recorded on it, or to add a
   `FAILED` status.
