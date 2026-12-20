# S3 sync: carrying one project memory between machines

The local SQLite file is still the source of truth. S3 is a courier: it holds a
snapshot of the database so a second machine can pull it and pick up where the
first one stopped. Nothing changes when a bucket is not configured.

## What is live, and what is not

| Piece | State |
| --- | --- |
| Sync code (`contextbridge/s3sync.py`, `contextbridge sync push/pull/sync/status`) | Written, in this branch |
| Round trip push -> pull -> search on a second database | Proven, `demo/s3-transcript.txt`, re-runnable with `demo/s3_stub.py` |
| Tests over the real boto3 client path | 4 tests in `tests/test_s3sync.py`, part of the 18 that pass |
| Run against a real AWS bucket | **Not done.** There is no AWS account and no credentials on the machine this was built on |

The honest sentence for a judge: "S3 sync is implemented and proven end to end
against an S3-compatible endpoint; it has not been run against AWS yet because
there is no account. The local-only build is what has been used daily."

## How it works

```bash
contextbridge sync push     # snapshot the database, upload it plus a manifest
contextbridge sync pull     # download the remote snapshot, merge it into the local one
contextbridge sync sync     # pull, then push the merged result, so both sides converge
contextbridge sync status   # is sync configured, and what does the bucket hold
```

Config is environment only, so no secret or bucket name ever lands in a file:

```bash
export CONTEXTBRIDGE_S3_BUCKET=my-contextbridge-bucket
export CONTEXTBRIDGE_S3_PREFIX=memory            # optional, default "contextbridge"
export CONTEXTBRIDGE_S3_REGION=us-east-1         # optional
export CONTEXTBRIDGE_SYNC_DEVICE=thinkpad        # optional, recorded in the manifest
```

Credentials come from the normal AWS chain: `AWS_ACCESS_KEY_ID` and
`AWS_SECRET_ACCESS_KEY`, `~/.aws/credentials`, or an instance role. The code
never writes them anywhere and never prints them.

**What travels:** projects, items, shares.
**What stays local:** the search log, and the vectors. Embeddings are recomputed
on the machine that reads them, so a laptop running the 60 MB model and a
machine on the lexical fallback stay consistent.

**Merge rules on pull**, chosen so that nothing is ever silently lost:

- projects match by name, case-insensitively, so the same project created on two
  machines becomes one;
- an item that exists on both sides keeps the copy with the later `updated_at`;
- a share is added when its item and its target project exist;
- a pull never deletes a local row.

A real conflict (both machines editing the same item) resolves last-write-wins.
That is a deliberate limitation, not a merge algorithm.

## Run it now, with no AWS account

```bash
python3 demo/s3_stub.py --port 9010 &

export CONTEXTBRIDGE_S3_BUCKET=contextbridge-demo
export CONTEXTBRIDGE_S3_PREFIX=memory
export CONTEXTBRIDGE_S3_ENDPOINT=http://127.0.0.1:9010
export CONTEXTBRIDGE_S3_REGION=us-east-1
export AWS_ACCESS_KEY_ID=demo AWS_SECRET_ACCESS_KEY=demo
export CONTEXTBRIDGE_EMBEDDER=hash

contextbridge --db laptop.db new-project ContextBridge
contextbridge --db laptop.db save --project ContextBridge \
  --title "Pool size" --kind constraint \
  --body "the pool is capped at 8 connections"
contextbridge --db laptop.db sync push

contextbridge --db desktop.db sync pull
contextbridge --db desktop.db search "pool capped" --project ContextBridge
```

`demo/s3-transcript.txt` is the captured output of exactly that sequence.

`demo/s3_stub.py` is a small S3-compatible server: PUT, GET, HEAD and
ListObjectsV2, in memory, on 127.0.0.1. boto3 reaches it through the same client
code that reaches AWS, over real HTTP. It is not AWS and does not pretend to be.

## Run it against a real bucket

Only needed once an account exists. Steps, in order:

1. **Account.** Sign up at aws.amazon.com. It asks for a card even on the free
   plan. Check the current free-plan terms on the AWS site before signing up;
   the terms change, and a card on file is a card that can be charged.
2. **A budget alarm first, not later.** Billing -> Budgets -> a zero-spend or
   one-dollar monthly budget with an email alert. Do this before creating the
   bucket, so a mistake costs an email instead of money.
3. **Bucket.** One region, Block Public Access on, versioning off. A name like
   `contextbridge-memory-<initials>`.
4. **IAM user for the app, not the root account.** One user, no console access,
   one policy:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": ["s3:PutObject", "s3:GetObject"],
         "Resource": "arn:aws:s3:::contextbridge-memory-xyz/memory/*"
       },
       {
         "Effect": "Allow",
         "Action": ["s3:ListBucket"],
         "Resource": "arn:aws:s3:::contextbridge-memory-xyz"
       }
     ]
   }
   ```

   That is enough for push and pull and nothing else: no delete, no other
   bucket, no IAM, no billing.
5. **Access key.** Create one access key for that user. It is a secret: it goes
   into the vault, or into `~/.aws/credentials` on the machine, never into chat,
   a README or a commit.
6. **First real run.**

   ```bash
   export CONTEXTBRIDGE_S3_BUCKET=contextbridge-memory-xyz
   contextbridge sync push
   contextbridge sync status
   ```

   Then on a second machine, or a fresh `CONTEXTBRIDGE_DB` path:
   `contextbridge sync pull` and search for something only the first machine
   wrote.

7. **Cost sanity.** The uploaded snapshot is a single SQLite file, tens of
   kilobytes, a few times a day. That is far below any free allowance, but
   "far below" is not "cannot bill": the budget alarm in step 2 is what makes it
   safe.

## What would be built next, if S3 becomes a real part of the demo

- Push on save, debounced, instead of a manual command.
- A per-device pointer instead of one shared key, so three machines do not
  overwrite each other's pushes.
- Object-level sync (one row per object) instead of a whole-database snapshot,
  which removes the last-write-wins limitation entirely.
