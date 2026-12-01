"""Envelope encryption for stored API keys, with a local fake KMS.

A production system should wrap data encryption keys (DEKs) with a real
KMS or HSM, such as AWS KMS, Google Cloud KMS, HashiCorp Vault Transit,
or Tink's KmsEnvelopeAead. FakeKMS exists so this file can be run without
network access or cloud credentials. It holds key-encryption keys (KEKs)
in process memory, which a real KMS does not do.

The stored row contains only a wrapped DEK and an AES-256-GCM ciphertext.
The API key plaintext is recovered only after the KEK unwraps the DEK.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timezone

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

NONCE_SIZE = 12
DEK_SIZE = 32
KEK_SIZE = 32
GCM_TAG_SIZE = 16


class EnvelopeError(Exception):
    """Raised when wrapping, unwrapping, or authenticated decryption fails."""


class KeyDestroyedError(EnvelopeError):
    """Raised when the KEK required to unwrap a DEK has been destroyed."""


@dataclass
class AuditEvent:
    action: str
    kek_id: str
    principal: str
    context: bytes
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class FakeKMS:
    """An in-process stand-in for a KMS that only wraps and unwraps DEKs.

    wrap and unwrap authenticate the same associated data that the
    application binds to the API-key ciphertext. A wrapped DEK copied
    onto another tenant's row then fails to unwrap.

    destroy deletes the key material. Later unwraps with that kek_id
    fail, which is the local equivalent of crypto-shredding.
    """

    def __init__(self, principal: str = "secrets-service") -> None:
        self.principal = principal
        self._keks: dict[str, bytes] = {}
        self.audit_log: list[AuditEvent] = []

    def create_kek(self, kek_id: str) -> None:
        if kek_id in self._keks:
            raise EnvelopeError(f"KEK already exists: {kek_id}")
        self._keks[kek_id] = secrets.token_bytes(KEK_SIZE)
        self._audit("create_kek", kek_id, b"")

    def wrap(self, kek_id: str, dek: bytes, context: bytes) -> bytes:
        kek = self._require_kek(kek_id)
        nonce = secrets.token_bytes(NONCE_SIZE)
        wrapped = AESGCM(kek).encrypt(nonce, dek, context)
        self._audit("wrap", kek_id, context)
        return kek_id.encode("utf-8") + b"\x00" + nonce + wrapped

    def unwrap(self, wrapped_dek: bytes, context: bytes) -> bytes:
        kek_id, nonce, ciphertext = self._split(wrapped_dek)
        kek = self._require_kek(kek_id)
        try:
            dek = AESGCM(kek).decrypt(nonce, ciphertext, context)
        except InvalidTag as exc:
            self._audit("unwrap_failed", kek_id, context)
            raise EnvelopeError("DEK unwrap failed") from exc
        self._audit("unwrap", kek_id, context)
        return dek

    def rewrap(self, wrapped_dek: bytes, new_kek_id: str, context: bytes) -> bytes:
        """Unwrap under the old KEK and wrap under new_kek_id.

        A real KMS (AWS KMS ReEncrypt, Vault transit rewrap) performs this
        without returning the plaintext DEK to the caller. This method
        keeps the DEK in local scope and does not expose it to the
        application on purpose, though it still exists in this process.
        """
        dek = self.unwrap(wrapped_dek, context)
        try:
            return self.wrap(new_kek_id, dek, context)
        finally:
            self._forget(dek)

    def destroy(self, kek_id: str) -> None:
        if kek_id not in self._keks:
            raise EnvelopeError(f"unknown or already destroyed KEK: {kek_id}")
        self._forget(self._keks.pop(kek_id))
        self._audit("destroy", kek_id, b"")

    def _require_kek(self, kek_id: str) -> bytes:
        if kek_id not in self._keks:
            raise KeyDestroyedError(f"KEK is missing or destroyed: {kek_id}")
        return self._keks[kek_id]

    def _split(self, wrapped_dek: bytes) -> tuple[str, bytes, bytes]:
        try:
            kek_id_bytes, rest = wrapped_dek.split(b"\x00", 1)
            kek_id = kek_id_bytes.decode("utf-8")
            nonce, ciphertext = rest[:NONCE_SIZE], rest[NONCE_SIZE:]
        except (ValueError, UnicodeDecodeError) as exc:
            raise EnvelopeError("malformed wrapped DEK") from exc
        if len(nonce) != NONCE_SIZE or len(ciphertext) <= GCM_TAG_SIZE:
            raise EnvelopeError("malformed wrapped DEK")
        return kek_id, nonce, ciphertext

    def _audit(self, action: str, kek_id: str, context: bytes) -> None:
        self.audit_log.append(
            AuditEvent(action=action, kek_id=kek_id, principal=self.principal, context=context)
        )

    @staticmethod
    def _forget(key: bytes) -> None:
        # Best-effort overwrite of a bytes object. Python memory is not a
        # reliable place to promise zeroisation; a real implementation would
        # also avoid copying the key and would use a locked buffer.
        if not isinstance(key, bytes) or len(key) == 0:
            return
        mutable = bytearray(key)
        os.urandom(len(mutable))  # keep a side channel from being "free"
        for i in range(len(mutable)):
            mutable[i] = 0


def associated_data(tenant_id: str, record_id: str) -> bytes:
    if "|" in tenant_id or "|" in record_id:
        raise EnvelopeError("tenant_id and record_id must not contain '|'")
    return f"{tenant_id}|{record_id}".encode("utf-8")


@dataclass
class StoredSecret:
    tenant_id: str
    record_id: str
    wrapped_dek: bytes
    nonce: bytes
    ciphertext: bytes


class EnvelopeStore:
    """In-memory table of envelope-encrypted API keys, one DEK per record."""

    def __init__(self, kms: FakeKMS) -> None:
        self.kms = kms
        self._rows: dict[tuple[str, str], StoredSecret] = {}
        self._tenant_kek: dict[str, str] = {}

    def provision_tenant(self, tenant_id: str) -> str:
        kek_id = f"kek:{tenant_id}:v1"
        self.kms.create_kek(kek_id)
        self._tenant_kek[tenant_id] = kek_id
        return kek_id

    def put_api_key(self, tenant_id: str, record_id: str, api_key: str) -> StoredSecret:
        kek_id = self._tenant_kek.get(tenant_id)
        if kek_id is None:
            raise EnvelopeError(f"unknown tenant: {tenant_id}")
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

    def get_api_key(self, tenant_id: str, record_id: str) -> str:
        row = self._rows.get((tenant_id, record_id))
        if row is None:
            raise EnvelopeError(f"no such record: {tenant_id}/{record_id}")
        return self._decrypt_row(row, tenant_id, record_id)

    def rotate_tenant_kek(self, tenant_id: str) -> str:
        """Rewrap every DEK for the tenant under a new KEK version.

        API-key ciphertexts are not re-encrypted. Only the wrapped DEK
        in each row is replaced.
        """
        old_kek_id = self._tenant_kek.get(tenant_id)
        if old_kek_id is None:
            raise EnvelopeError(f"unknown tenant: {tenant_id}")
        version = int(old_kek_id.rsplit(":v", 1)[1]) + 1
        new_kek_id = f"kek:{tenant_id}:v{version}"
        self.kms.create_kek(new_kek_id)
        for (tid, record_id), row in list(self._rows.items()):
            if tid != tenant_id:
                continue
            aad = associated_data(tid, record_id)
            row.wrapped_dek = self.kms.rewrap(row.wrapped_dek, new_kek_id, aad)
        self._tenant_kek[tenant_id] = new_kek_id
        self.kms.destroy(old_kek_id)
        return new_kek_id

    def shred_tenant(self, tenant_id: str) -> None:
        kek_id = self._tenant_kek.pop(tenant_id, None)
        if kek_id is None:
            raise EnvelopeError(f"unknown tenant: {tenant_id}")
        self.kms.destroy(kek_id)

    def stored_rows(self) -> list[StoredSecret]:
        return list(self._rows.values())

    def _decrypt_row(self, row: StoredSecret, tenant_id: str, record_id: str) -> str:
        aad = associated_data(tenant_id, record_id)
        dek = self.kms.unwrap(row.wrapped_dek, aad)
        try:
            plaintext = AESGCM(dek).decrypt(row.nonce, row.ciphertext, aad)
        except InvalidTag as exc:
            raise EnvelopeError("API key decryption failed") from exc
        finally:
            FakeKMS._forget(dek)
        return plaintext.decode("utf-8")


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run_self_test() -> None:
    kms = FakeKMS(principal="secrets-service")
    store = EnvelopeStore(kms)
    store.provision_tenant("acme")
    store.provision_tenant("globex")

    twilio = "SKaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    stripe = "sk_live_example_not_a_real_key"
    store.put_api_key("acme", "twilio", twilio)
    store.put_api_key("acme", "stripe", stripe)
    store.put_api_key("globex", "twilio", "SK_globex_different_key")

    _assert(store.get_api_key("acme", "twilio") == twilio, "round-trip failed")
    _assert(store.get_api_key("acme", "stripe") == stripe, "second record failed")

    dump = repr(store.stored_rows()).encode("utf-8")
    _assert(twilio.encode() not in dump, "plaintext API key leaked into the stored rows")
    _assert(stripe.encode() not in dump, "plaintext API key leaked into the stored rows")

    acme_twilio = store._rows[("acme", "twilio")]
    try:
        store._decrypt_row(acme_twilio, "globex", "twilio")
        raise AssertionError("expected AAD mismatch to fail")
    except EnvelopeError:
        pass

    tampered = StoredSecret(
        tenant_id=acme_twilio.tenant_id,
        record_id=acme_twilio.record_id,
        wrapped_dek=acme_twilio.wrapped_dek,
        nonce=acme_twilio.nonce,
        ciphertext=bytes([acme_twilio.ciphertext[0] ^ 0x01]) + acme_twilio.ciphertext[1:],
    )
    try:
        store._decrypt_row(tampered, "acme", "twilio")
        raise AssertionError("expected tamper detection to fail")
    except EnvelopeError:
        pass

    new_kek = store.rotate_tenant_kek("acme")
    _assert(new_kek == "kek:acme:v2", f"unexpected kek id: {new_kek}")
    _assert(store.get_api_key("acme", "twilio") == twilio, "decrypt failed after KEK rotation")
    _assert(store.get_api_key("acme", "stripe") == stripe, "second record failed after rotation")
    _assert(store.get_api_key("globex", "twilio") == "SK_globex_different_key", "other tenant affected")

    store.shred_tenant("acme")
    try:
        store.get_api_key("acme", "twilio")
        raise AssertionError("expected crypto-shredded tenant to be unreadable")
    except KeyDestroyedError:
        pass
    _assert(store.get_api_key("globex", "twilio") == "SK_globex_different_key", "shred crossed tenants")

    actions = [event.action for event in kms.audit_log]
    _assert("wrap" in actions and "unwrap" in actions, "KMS audit log missing wrap/unwrap")
    _assert("destroy" in actions, "KMS audit log missing destroy")
    print("All envelope encryption self-tests passed.")
    print(f"KMS audit events recorded: {len(kms.audit_log)}")
    for event in kms.audit_log:
        context = event.context.decode("utf-8") if event.context else "-"
        print(f"  {event.at.isoformat()}  {event.principal:16}  {event.action:14}  {event.kek_id}  {context}")


if __name__ == "__main__":
    run_self_test()
