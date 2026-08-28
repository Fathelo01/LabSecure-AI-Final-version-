# Biometric Data Retention and Destruction Policy — TEMPLATE

> **⚠️ DRAFT — NOT LEGAL ADVICE. REQUIRES REVIEW BY A QUALIFIED PRIVACY LAWYER
> BEFORE PUBLICATION OR USE.**
>
> This is a starting document, not a finished policy. It was written to mirror
> what the software actually enforces, so a lawyer can start from something
> accurate rather than something aspirational. Jurisdiction, entity details,
> and legal basis must all be reviewed.

**Why this document must exist:** the Illinois Biometric Information Privacy Act
(BIPA) §15(a) requires any private entity in possession of biometric identifiers
to make a **publicly available written policy** establishing a retention schedule
and guidelines for permanent destruction. Comparable requirements exist under
Texas CUBI, Washington HB 1493, and GDPR Art. 5(1)(e). Operating without one is
itself a violation, independent of any breach.

---

## 1. Who we are

- **Organization:** `[LEGAL ENTITY NAME]`
- **Address:** `[ADDRESS]`
- **Data protection contact:** `[NAME, EMAIL, PHONE]`
- **Deployment / site:** `[SITE NAME]` (`LABSECURE_SITE_NAME`)

## 2. What we collect

LabSecure AI operates access control using facial recognition. For each enrolled
person we hold:

| Data | Form | Purpose |
|---|---|---|
| Face template | 128-dimension mathematical vector, AES-256-GCM encrypted | Matching a face at a door to an authorized identity |
| Enrollment photograph | Image file, access-controlled storage | Enrollment verification and audit |
| Access events | Timestamp, door, decision, reason | Security audit trail |
| Consent record | Timestamp, IP address, policy version | Evidence of informed consent |

**We do not** sell, lease, trade, or otherwise profit from biometric data, and we
do not disclose it except as described in §5.

The stored template is a mathematical representation. It is encrypted at rest and
cryptographically bound to the record of the person it belongs to, so it cannot be
transferred to another identity.

## 3. Legal basis and consent

Biometric data is collected only after **written informed consent** obtained
before enrollment, using the form in `BIOMETRIC-CONSENT-TEMPLATE.md`. Consent
states the specific purpose and the retention period. Enrollment is technically
blocked in software until consent is recorded.

`[LAWYER: confirm legal basis under GDPR Art. 9(2) if EU subjects are in scope —
explicit consent, or substantial public interest. Confirm whether an alternative
non-biometric access method must be offered.]`

## 4. Retention schedule

These periods are **enforced automatically in software**. They must match
`config.yaml` — if that file changes, this policy must change with it.

| Data | Retention | Enforcement |
|---|---|---|
| Face template — active person | While the account is active | — |
| Face template — deactivated person | **365 days** after deactivation | `retention.inactive_user_biometric_days` |
| Face template — guest/visitor | Destroyed when the pass expires | `purge_expired_guest_biometrics` |
| Access event log | **90 days** | `retention.event_log_days` |
| Consent records | Retained for the limitation period | `[LAWYER: specify]` |

Whichever comes first governs: the schedule above, or the date the purpose for
collection is satisfied.

## 5. Disclosure

Biometric data is disclosed only when:

1. The data subject consents to the specific disclosure; or
2. It completes a transaction requested by the data subject; or
3. Required by law, warrant, or subpoena.

Biometric data is held on `[ORGANIZATION]`'s own premises and infrastructure. It
is not transmitted to the software vendor.

## 6. Destruction

On expiry, templates and enrollment photographs are permanently deleted from the
database and from file storage. Deletion is recorded as an auditable event
(`biometric_purged`) containing no biometric content.

Because templates are encrypted, destruction of the master key renders all
templates permanently unrecoverable — this is a supported decommissioning method.

## 7. Data subject rights

| Right | How to exercise |
|---|---|
| Access — a copy of data held | `GET /api/users/{id}/data-export` via an administrator |
| Erasure | `POST /api/users/{id}/gdpr-erase` |
| Withdraw consent | Contact the data protection contact; withdrawal triggers erasure |
| Rectification | Contact the data protection contact |

The subject access export deliberately **excludes the raw face template**, on the
basis that disclosing it would create the risk the encryption exists to prevent.
Its existence, enrollment date, and consent status are reported instead.
`[LAWYER: confirm this position under GDPR Art. 15(4) / Art. 20 for your
jurisdiction.]`

## 8. Safeguards

- AES-256-GCM encryption of all templates, with per-record salts and nonces
- Ciphertext cryptographically bound to its owning record
- Master key held separately from backups; never transmitted
- Role-based access control with multi-factor authentication for administrators
- Full audit log of every access decision and administrative action
- Automated enforcement of the retention schedule above

## 9. Changes

Material changes are notified to enrolled persons and require renewed consent.

- **Policy version:** `[VERSION]` — must match `CURRENT_CONSENT_VERSION`
- **Effective date:** `[DATE]`
