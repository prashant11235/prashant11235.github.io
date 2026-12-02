---
title: "Envelope encryption for stored API keys"
subtitle: "Disk encryption protects a stolen volume. It does not protect an API key from anyone who can query the running database."
description: "Why encryption at rest is not enough for stored API keys, and how envelope encryption with a KMS-wrapped data key changes the threat model."
date: 2026-11-27
tags: [security, encryption, kms, databases]
---

A typical integration stores a third-party API key in a row in Postgres or MySQL. The volume is encrypted, the managed database advertises encryption at rest, and automatic backups inherit that setting. Those controls are doing real work. They are also easy to over-read. They protect a stolen disk and an unmounted disk image. They do not protect the API key from anyone who can query the running database.

## What encryption at rest actually covers

Volume encryption and transparent data encryption (TDE) encrypt the bytes on durable storage. If a drive is removed from a rack, a decommissioned disk is not wiped correctly, or someone obtains a raw snapshot without the volume key, the pages are unreadable. Database TDE products extend the same idea to data files, transaction logs, and native backups, decrypting a page only as the database process reads it.

The key that unlocks those bytes is available for as long as the database is running. The query layer sees plaintext. A SQL client, an ORM, and a logical dump such as `pg_dump` all receive the API key as it was inserted.

## The plaintext that remains after the disk is encrypted

Once the database is mounted, several familiar failures expose the same plaintext:

- An application bug or a SQL injection that reads the `api_keys` table.
- A leaked database credential, including one found in a config file or a CI variable.
- A logical backup, an analytics replica, or a dump restored onto a laptop.
- An engineer running `SELECT`, or a support process that prints a row.
- Application logs, traces, and error reports that include a request header or a response body.

Disk encryption has nothing to say about these cases. The storage key has already done its job, which was to open the volume.

## Why hashing cannot protect keys you have to send

Password storage solved a related problem by refusing to store the secret at all. A slow hash is enough, because a later login only needs to be compared with the stored hash. API keys that you issue to your own customers can use the same method. You display the key once, store a hash, and on each inbound request you hash the presented value and compare. You never need the original again.

API keys that your service presents to someone else cannot be stored that way. To send a message or create a charge, the outbound request has to carry the real secret. A hash of a Twilio or payment-processor key is useless at the moment you need to use it. Those secrets have to be recoverable, which means they have to be encrypted, and the encryption has to remain effective when the table, its replicas, and its backups are copied elsewhere.

## Two keys, one stored next to the ciphertext

Envelope encryption uses two kinds of keys. A data encryption key (DEK) encrypts the API key. A key encryption key (KEK) encrypts the DEK. The wrapped DEK is stored next to the ciphertext. The KEK lives in a key management service (KMS) or a hardware security module (HSM), and in a cloud KMS it never leaves that service.

Google Cloud's documentation describes this as the standard way to use Cloud KMS at the application layer. AWS KMS implements it with `GenerateDataKey` to obtain a plaintext DEK plus a wrapped copy, and `Decrypt` to unwrap the DEK later. HashiCorp Vault Transit offers the same pattern through its `datakey` and `decrypt` APIs. Google Tink's `KmsEnvelopeAead` primitive performs the wrap and the local AES-GCM step for you, and concatenates the wrapped DEK with the ciphertext.

The stored row looks like the diagram below. The KEK stays in the KMS. The plaintext DEK and the API key exist only in application memory, and only for the duration of the operation. What is written to the database is a wrapped DEK plus an AES-256-GCM nonce, ciphertext, and tag, bound to the tenant and record identifiers.

![A KEK in a KMS wraps a DEK. The DEK encrypts the API key. The database row stores the wrapped DEK with the nonce, ciphertext, and tag, bound to tenant and record identifiers.](media/envelope-encryption-api-keys/key-wrapping.svg)

Figure: A KEK in a KMS wraps a DEK. The DEK encrypts the API key. The database row stores the wrapped DEK with the nonce, ciphertext, and tag, bound to tenant and record identifiers.

A single KEK can wrap many DEKs. That is the point of the envelope. Cloud KMS will encrypt at most 64 KiB in a single `Encrypt` call, and the AWS KMS `Encrypt` API accepts at most 4,096 bytes. Both services expect you to encrypt the real data locally and to send only a DEK to the KMS. The wrapped DEK is small, so it can sit in the same row as the ciphertext without a second datastore.

```mermaid
flowchart TD
  subgraph kms [KMS or HSM]
    KEK["KEK: key encryption key"]
  end
  subgraph app [Application]
    DEK["DEK: data encryption key"]
    PT["API key plaintext"]
  end
  subgraph row [Database row]
    WDEK["Wrapped DEK"]
    CT["Nonce, ciphertext, and tag"]
    AAD["tenant_id and record_id as associated data"]
  end
  PT -->|"AES-256-GCM under the DEK"| CT
  DEK -->|"discarded after wrap"| WDEK
  KEK -->|"wrap, KEK stays in the KMS"| WDEK
  AAD -.->|"binds"| WDEK
  AAD -.->|"binds"| CT
```

The important split in that hierarchy is where the keys live. The KEK is a small number of keys, held centrally, and every wrap or unwrap can be authorized and logged. The DEKs can number one per record without filling the KMS. Google Cloud's guidance is to generate DEKs locally, store them only in wrapped form, keep each wrapped DEK near the data it protects, generate a new DEK on every write, and avoid using one DEK for data from two different users. AES-256-GCM is the algorithm it recommends for the DEK. Vault's documentation makes the same algorithmic recommendation, alongside ChaCha20-Poly1305.

For API keys, a DEK per record follows that guidance and keeps the blast radius of a leaked DEK to a single secret. A DEK per tenant is a reasonable alternative when you want one unwrap to cover many rows, and one destroy operation to cover a tenant. A single DEK for the whole application gives up most of the isolation the envelope is meant to provide.

## Binding the ciphertext to the record with AES-256-GCM

GCM is an authenticated encryption mode. It produces a ciphertext and a tag. If the ciphertext is altered, or if you decrypt it with the wrong associated data, the tag check fails and no plaintext is returned.

Associated data (AAD) is not encrypted and does not need to be secret. It is bound to the ciphertext. A practical choice for a stored API key is the tenant id and the record id. A row copied from tenant A into tenant B's table then fails to decrypt, because the AAD no longer matches.

AWS KMS provides a similar binding for the wrapped DEK itself, called an encryption context. The same key-value pairs must be presented to `Decrypt`, or the call fails. The context is recorded in CloudTrail in plaintext, so it should hold identifiers such as `tenant_id` and `record_id`, never the API key.

AES-GCM also requires a unique nonce for each encryption under a given key. A 12-byte random nonce is the usual choice. The nonce is stored with the ciphertext. It is not secret. Reusing a nonce with the same DEK can reveal the XOR of two plaintexts and can undermine the tag. A fresh DEK on every write, as Google Cloud recommends, makes a nonce collision much less likely. A fresh nonce is still required on every encryption.

## The encrypt and decrypt flows

The widget below steps through a write and a read, and shows at each step where the keys are. Orange items are readable secrets and blue items are safe to store.

```embed
type: iframe
src: embeds/envelope-key-wrapping/index.html
height: 640
title: Where the keys are at each step of a write and a read
```

On a write, the application generates a random DEK, encrypts the API key locally, asks the KMS to wrap the DEK under the KEK, discards the plaintext DEK, and stores the wrapped DEK with the nonce, ciphertext, and tag.

```mermaid
sequenceDiagram
  participant App as Application
  participant KMS as KMS or HSM
  participant DB as Database
  App->>App: Generate a random DEK
  App->>App: Encrypt the API key with AES-256-GCM, the DEK, and the AAD
  App->>KMS: Wrap the DEK under the KEK with the same AAD
  KMS-->>App: Wrapped DEK
  App->>App: Discard the plaintext DEK
  App->>DB: Store the wrapped DEK, nonce, ciphertext, and tag
```

The AWS `GenerateDataKey` API returns both the plaintext DEK and the wrapped DEK in one call, which avoids a separate generate-then-wrap step. Vault's `datakey/plaintext` endpoint does the same. After the local encrypt, the plaintext DEK should be removed from memory. The AWS documentation states this explicitly.

On a read, the application loads the row, asks the KMS to unwrap the DEK, decrypts the API key locally with the same AAD, and discards the DEK again.

```mermaid
sequenceDiagram
  participant App as Application
  participant DB as Database
  participant KMS as KMS or HSM
  App->>DB: Load the wrapped DEK, nonce, ciphertext, and tag
  DB-->>App: Stored row
  App->>KMS: Unwrap the DEK under the KEK with the AAD
  KMS-->>App: Plaintext DEK
  App->>App: Decrypt the API key with AES-256-GCM, the DEK, and the AAD
  App->>App: Discard the plaintext DEK
```

The KEK never sits in the application. A copy of the database, including its backups, contains only wrapped keys and ciphertext.

## Rotating the KEK without re-encrypting data

Rotating the KEK does not, by itself, rewrite the API keys. AWS KMS documents this clearly: key rotation changes the material used for new encrypt operations, leaves older material available for decrypt, and "does not rotate the data keys that the KMS key generated or re-encrypt any data protected by the KMS key." If a DEK has been compromised, rotating the KEK does not contain the damage. The data has to be encrypted again under a new DEK.

To move existing wrapped DEKs onto new KEK material, you rewrap them. AWS KMS `ReEncrypt` and Vault's `rewrap` endpoint decrypt the wrapped DEK and encrypt it under the current KEK inside the service, without returning the plaintext DEK to the caller. The application replaces the stored wrapped DEK. The AES-GCM ciphertext of the API key is unchanged, so a rotation can scan a table of wrapped DEKs without touching the secrets themselves.

Automatic rotation still matters. New wraps use the current material, and old wraps continue to unwrap until you rewrap or retire the old version. That is why a rotation job is a separate, deliberate step from enabling rotation on the KEK.

## Destroying a tenant key

If each tenant has its own KEK, destroying that KEK makes every DEK wrapped with it unrecoverable, including in backups that still hold the ciphertext. Google Cloud calls data encrypted under a destroyed key version crypto-shredded. The ciphertext can remain on disk. It is no longer useful.

Destruction is delayed on purpose. Cloud KMS defaults to a 30-day scheduled-destruction window. AWS KMS lets you schedule deletion with a waiting period of 7 to 30 days, defaulting to 30. During that window the key can be restored. Cached plaintext DEKs, memory dumps, logs, and any export of unwrapped keys sit outside this guarantee and have to be treated as their own copies of the secret.

## Who can unwrap, how often, and at what cost

Every wrap, unwrap, and rewrap can be recorded. In AWS, CloudTrail logs the principal, the key, the time, and the encryption context. That is a trail of who unwrapped a DEK, which volume encryption never produces.

The same identifiers that appear in the audit log are also the right way to shrink blast radius. A per-record DEK limits a leaked DEK to one secret. A per-tenant KEK limits a leaked or destroyed KEK to one tenant. IAM can go further. In AWS, a `kms:Decrypt` grant can be conditioned on `kms:EncryptionContext` so a role issued for tenant A cannot unwrap tenant B's DEKs, even when both tenants share a KMS key. Encrypt, rewrap, and decrypt permissions do not have to be granted to the same principal.

Each unwrap is a network call to the KMS. Local AES-GCM on a short API key is cheap next to that round trip. At high read rates the KMS call becomes the latency, the bill, and the quota problem. As of December 2026, the AWS KMS pricing page lists USD 1 per month for a customer-managed key, a free tier of 20,000 requests per month, and USD 0.03 per 10,000 symmetric requests thereafter. AWS's own example of 10,000 encrypts and 2,000,000 decrypts in a month totals USD 6.97 including the key. Those figures change. Check the current pricing page.

This is the usual reason to cache DEKs. The AWS Encryption SDK treats data key caching as an optional feature and keeps the default at a new data key per encryption, because reuse increases the damage if a cached key is compromised. Tink's `KmsEnvelopeAead` makes a KMS RPC on every encrypt and every decrypt. Tink also supports wrapping a local keyset with the KMS so later operations stay local. If you cache a DEK, give the entry a short lifetime, bind it to the same AAD used at wrap time, and accept that cache hits will not appear in the KMS audit log.

## What envelope encryption does not stop

A process that is allowed to call `Decrypt` for the relevant KEK can unwrap DEKs and read secrets. Envelope encryption moves the trust boundary from anyone who can read the table to anyone who can call `Decrypt` on this KEK, for this encryption context, right now. That is a smaller group, and an auditable one. It is still a group.

Keep that group small. Grant decrypt to a dedicated service that performs the outbound API call, not to the general application. The web process can be allowed to store a new secret without being allowed to read an old one, if those duties are actually separate. Clear plaintext DEKs after use. Treat a live compromise of the decrypt service as in scope, because it is.

## A local example you can run

The file `envelope_api_keys.py`, kept in the `tech-blogs` folder alongside this post, is a short, runnable model of this design. It uses the `cryptography` library for AES-256-GCM and an in-process `FakeKMS` in place of a network KMS, so it can be run without cloud credentials. The fake KMS is a teaching device. It holds KEKs in process memory, which a real KMS does not do.

The write path generates a per-record DEK, binds tenant and record identifiers as associated data, wraps the DEK, and stores only the wrapped material:

```python
def put_api_key(self, tenant_id: str, record_id: str, api_key: str) -> StoredSecret:
    kek_id = self._tenant_kek[tenant_id]
    aad = associated_data(tenant_id, record_id)
    dek = secrets.token_bytes(DEK_SIZE)
    nonce = secrets.token_bytes(NONCE_SIZE)
    ciphertext = AESGCM(dek).encrypt(nonce, api_key.encode("utf-8"), aad)
    wrapped = self.kms.wrap(kek_id, dek, aad)
    FakeKMS._forget(dek)
    row = StoredSecret(
        tenant_id=tenant_id,
        record_id=record_id,
        wrapped_dek=wrapped,
        nonce=nonce,
        ciphertext=ciphertext,
    )
    self._rows[(tenant_id, record_id)] = row
    return row
```

The self-test stores two tenants' keys, checks that a dump of the stored rows does not contain the plaintext, rejects a row decrypted under the wrong tenant id, rejects a tampered ciphertext, rewraps one tenant onto a new KEK version without re-encrypting the API keys, and destroys that tenant's KEK so its rows become unreadable while the other tenant continues to decrypt.

```bash
# From the post folder in tech-blogs:
pip install -r code/requirements.txt
python3 code/envelope_api_keys.py
```

A production system should wrap DEKs with AWS KMS, Cloud KMS, Vault Transit, or Tink, rather than a hand-rolled in-process KMS. Ciphertext formats, key identifiers, and versioning are easy to get wrong, and the KEK should not share memory with the application.

## A short threat model

| Threat | Encryption at rest or TDE | Envelope encryption |
| --- | --- | --- |
| Stolen or discarded disk, or an unmounted snapshot without the volume key | Protects | Also protects, provided the KEK is not stored on that disk |
| Logical dump, replica, or backup of the table | The dump contains plaintext | The dump contains ciphertext and wrapped DEKs, which are useless without the KEK |
| SQL injection or a leaked database credential | Does not protect | An attacker with only database access still sees only ciphertext |
| An insider with SQL access | Does not protect | Same, unless the insider also has KMS decrypt rights |
| Keys printed in application logs | Does not protect | Does not protect. Encrypting the table cannot retract a log line. |
| A compromised identity that can call `Decrypt` | The running application already sees plaintext | That identity can unwrap the secrets its IAM policy allows |
| Forgetting one tenant, including copies in backups | Deleting rows leaves copies in backups | Destroying a per-tenant KEK crypto-shreds those copies after the deletion window |
| A compromised KEK | Not applicable | Every DEK wrapped under that KEK can be unwrapped. Create a new KEK, rewrap, and re-encrypt any data whose DEK may have leaked. |
| A compromised DEK | Not applicable | Secrets under that DEK must be re-encrypted under a new DEK. Rotating the KEK is not enough. |

Envelope encryption does not make a stored API key disappear. It changes who has to be trusted, and it gives you a way to shrink that set, audit it, and, if you destroy a key, to make old copies of the table stop mattering.

## Sources

- [Google Cloud, Envelope encryption](https://docs.cloud.google.com/kms/docs/envelope-encryption)
- [Google Cloud, Destroy and restore key versions](https://docs.cloud.google.com/kms/docs/destroy-restore)
- [Google Cloud, Client-side encryption with Tink](https://docs.cloud.google.com/kms/docs/client-side-encryption)
- [AWS KMS, GenerateDataKey](https://docs.aws.amazon.com/kms/latest/APIReference/API_GenerateDataKey.html)
- [AWS KMS, ReEncrypt](https://docs.aws.amazon.com/kms/latest/APIReference/API_ReEncrypt.html)
- [AWS KMS, Rotate AWS KMS keys](https://docs.aws.amazon.com/kms/latest/developerguide/rotate-keys.html)
- [AWS KMS, Delete an AWS KMS key](https://docs.aws.amazon.com/kms/latest/developerguide/deleting-keys.html)
- [AWS KMS pricing](https://aws.amazon.com/kms/pricing/)
- [AWS Encryption SDK, Data key caching](https://docs.aws.amazon.com/encryption-sdk/latest/developer-guide/data-key-caching.html)
- [HashiCorp Vault, Transit envelope encryption](https://developer.hashicorp.com/vault/docs/secrets/transit/envelope-encryption)
- [HashiCorp Vault, Transit HTTP API](https://developer.hashicorp.com/vault/api-docs/secret/transit)
- [Google Tink, Client-side encryption with a cloud KMS](https://developers.google.com/tink/client-side-encryption)
