# Biometric Data Consent and Release — TEMPLATE

> **⚠️ DRAFT — NOT LEGAL ADVICE. REQUIRES REVIEW BY A QUALIFIED PRIVACY LAWYER
> BEFORE USE.**
>
> BIPA §15(b) requires a **written release, executed before collection**, that
> informs the subject (i) that a biometric identifier is being collected and
> stored, and (ii) the specific purpose and length of term. A consent form that
> misses any element is a violation carrying statutory damages per person.
>
> Ship this to customers as a starting point — it is their obligation to their
> own users, but supplying it protects everyone.

---

## Consent to Collection and Storage of Biometric Data

**Organization:** `[LEGAL ENTITY NAME]`
**Location / site:** `[SITE NAME]`
**Policy version:** `[VERSION]` (must match `CURRENT_CONSENT_VERSION` in software)

### 1. What is being collected

`[ORGANIZATION]` will capture a photograph of your face and convert it into a
**face template** — a mathematical representation used to recognize you at
controlled doors. Both the photograph and the template are stored.

The template is not a picture and cannot be viewed as one. It is stored in
encrypted form.

### 2. Why it is being collected

Solely to:

- Verify your identity at controlled doors at `[SITE NAME]`
- Record attendance for sessions you are enrolled in
- Maintain a security audit trail of entry to controlled areas

It will **not** be used for any other purpose, and will **not** be sold, leased,
traded, or otherwise disclosed for profit.

### 3. How long it is kept

| If you are | Your template is destroyed |
|---|---|
| An active member | While your account is active |
| Deactivated | **365 days** after deactivation |
| A guest or visitor | When your visitor pass expires |

Access event records are kept for **90 days**.

You may withdraw consent at any time (§6), which triggers destruction sooner.

### 4. Who can access it

Only authorized administrators of `[ORGANIZATION]`. Biometric data remains on
`[ORGANIZATION]`'s own systems and is not transmitted to the software vendor.

Disclosure to third parties occurs only with your separate consent, or where
required by law, warrant, or subpoena.

### 5. Your rights

You may:

- Request a copy of the data held about you
- Request deletion of your biometric data
- Withdraw this consent at any time
- Request correction of inaccurate records

Contact: `[DATA PROTECTION CONTACT — NAME, EMAIL, PHONE]`

### 6. Withdrawing consent

Withdrawal is by written notice to the contact above. On withdrawal your face
template and enrollment photograph are permanently destroyed.

`[LAWYER: state the alternative access method available after withdrawal — badge,
PIN, or staffed entry. If no alternative exists, consent is arguably not freely
given, which undermines the legal basis.]`

### 7. Voluntary nature

`[LAWYER: confirm and complete. If biometric enrollment is a condition of
employment or enrollment, say so explicitly and confirm this is lawful in the
jurisdiction. If an alternative exists, describe it here.]`

---

### Acknowledgement and Release

By signing below I confirm that:

- I have read and understood this notice and the Biometric Data Retention and
  Destruction Policy
- I have been informed that a biometric identifier is being collected and stored
- I have been informed of the specific purpose and the length of term
- I consent to the collection, storage, and use of my biometric data as described
- I understand I may withdraw this consent at any time

| | |
|---|---|
| **Full name** | `_______________________________` |
| **Identifier** (student/employee no.) | `_______________________________` |
| **Signature** | `_______________________________` |
| **Date** | `_______________________________` |

---

**For office use** — record in the system at enrollment:

- `biometric_consent: true`
- `consent_timestamp:` date and time of signature
- `consent_version:` `[VERSION]`
- Retain the signed original per the records schedule.

> When the policy version changes, consent must be obtained again. The software
> reports `reconsent_required` on the data export endpoint when a person's
> recorded version no longer matches the current one.
