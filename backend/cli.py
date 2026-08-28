"""
LabSecure AI v2 — Operator CLI

    python -m backend.cli backup   /var/backups/labsecure-2026-08-28.lsb
    python -m backend.cli verify   /var/backups/labsecure-2026-08-28.lsb
    python -m backend.cli restore  /var/backups/labsecure-2026-08-28.lsb
    python -m backend.cli rotate-key --new-key <64-hex>
    python -m backend.cli genkey

Every command needs LABSECURE_MASTER_KEY (or the persisted key file) because
archives are encrypted with it.
"""

import argparse
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger("labsecure")


def _default_archive_name() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"labsecure-{stamp}.lsb"


def cmd_backup(args) -> int:
    from backend.services.backup import create_backup, BackupError

    destination = Path(args.destination or _default_archive_name())
    try:
        manifest = create_backup(destination)
    except BackupError as e:
        logger.error(str(e))
        return 1

    print(f"\nBackup written: {destination}")
    print(f"  created:   {manifest['created_at']}")
    print(f"  documents: {manifest['total_documents']}")
    for name, count in sorted(manifest["collections"].items()):
        print(f"    {name:<14} {count}")

    if args.verify:
        print("\nRunning restore drill…")
        return _report_verify(destination)

    print(
        "\nThis archive is encrypted with the master key. Store the key SEPARATELY —\n"
        "without it the archive cannot be read. Run `verify` to prove it restores."
    )
    return 0


def _report_verify(archive: Path) -> int:
    from backend.services.backup import verify_backup, BackupError

    try:
        result = verify_backup(archive)
    except BackupError as e:
        logger.error(str(e))
        return 1

    print(f"  decrypted:          {'yes' if result['decrypted'] else 'no'}")
    print(f"  documents restored: {result['documents']}")
    print(f"  templates checked:  {result['templates_checked']}")
    print(f"  templates decrypted:{result['templates_ok']}")

    for problem in result["problems"]:
        print(f"  ! {problem}")
    for note in result.get("notes", []):
        print(f"  note: {note}")

    if result["ok"]:
        print("\nPASS — this archive plus the current master key can rebuild the system.")
        return 0

    print("\nFAIL — this archive is NOT a usable backup. Do not rely on it.")
    return 1


def cmd_verify(args) -> int:
    return _report_verify(Path(args.archive))


def cmd_restore(args) -> int:
    from backend.services.backup import restore_backup, read_manifest, BackupError

    archive = Path(args.archive)
    try:
        manifest = read_manifest(archive)
    except BackupError as e:
        logger.error(str(e))
        return 1

    print(f"Archive:    {archive}")
    print(f"  created:  {manifest.get('created_at')}")
    print(f"  documents:{manifest.get('total_documents')}")

    if not args.yes:
        print(
            "\nThis overwrites live records whose ids appear in the archive.\n"
            "Re-run with --yes to proceed."
        )
        return 1

    try:
        result = restore_backup(archive, collections=args.collections or None)
    except BackupError as e:
        logger.error(str(e))
        return 1

    print("\nRestored:")
    for name, count in sorted(result["restored"].items()):
        print(f"  {name:<14} {count}")
    return 0


def cmd_rotate_key(args) -> int:
    from backend.services.backup import rotate_master_key, BackupError

    new_key = args.new_key or os.environ.get("LABSECURE_NEW_MASTER_KEY", "")
    if not new_key:
        logger.error("Provide the new key with --new-key or LABSECURE_NEW_MASTER_KEY.")
        return 1

    if not args.yes and not args.dry_run:
        print(
            "Key rotation re-encrypts every biometric template and TOTP secret.\n"
            "Take a backup first, and keep the OLD key until you have verified the\n"
            "result — records that fail are left on the old key and reported.\n\n"
            "Re-run with --yes to proceed, or --dry-run to preview."
        )
        return 1

    try:
        summary = rotate_master_key(new_key, dry_run=args.dry_run)
    except BackupError as e:
        logger.error(str(e))
        return 1

    label = "would re-encrypt" if args.dry_run else "re-encrypted"
    print(f"\n{label}: {summary['rotated']} record(s)")
    print(f"skipped (no ciphertext): {summary['skipped']}")

    for failure in summary["failed"]:
        print(f"  ! {failure}")

    if summary["ok"]:
        if not args.dry_run:
            print(
                "\nDone. Set LABSECURE_MASTER_KEY to the new key and restart.\n"
                "Keep the old key until you have run `verify` against a fresh backup."
            )
        return 0

    print("\nSome records did not rotate. They remain readable with the OLD key.")
    print("Fix the reported records, then re-run. Do not discard the old key.")
    return 1


def cmd_prune(args) -> int:
    from backend.services.backup import prune_unreadable_templates, BackupError

    try:
        summary = prune_unreadable_templates(dry_run=not args.yes)
    except BackupError as e:
        logger.error(str(e))
        return 1

    print(f"\nTemplates checked: {summary['checked']}")
    print(f"Unreadable:        {len(summary['unreadable'])}")
    for item in summary["unreadable"]:
        print(f"  - {item['collection']}/{item['id']}  ({item['name']})")

    for failure in summary["failed"]:
        print(f"  ! {failure}")

    if summary["dry_run"]:
        if summary["unreadable"]:
            print("\nDry run — nothing changed. Re-run with --yes to clear these.")
            print("Those people will then show as needing enrolment, which is accurate.")
        else:
            print("\nNothing to prune — every template decrypts.")
        return 0

    print(f"\nCleared {summary['cleared']} unreadable template(s).")
    return 0 if summary["ok"] else 1


def cmd_genkey(args) -> int:
    from backend.core.encryption import BiometricEncryptor

    print(BiometricEncryptor.generate_master_key())
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend.cli",
        description="LabSecure operator tools: backup, restore, verify, key rotation.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_backup = sub.add_parser("backup", help="Write an encrypted archive of the deployment.")
    p_backup.add_argument("destination", nargs="?", help="Output path (default: timestamped).")
    p_backup.add_argument("--verify", action="store_true",
                          help="Run the restore drill immediately after writing.")
    p_backup.set_defaults(func=cmd_backup)

    p_verify = sub.add_parser(
        "verify",
        help="Prove an archive restores and its templates decrypt under the current key.",
    )
    p_verify.add_argument("archive")
    p_verify.set_defaults(func=cmd_verify)

    p_restore = sub.add_parser("restore", help="Restore an archive into the live datastore.")
    p_restore.add_argument("archive")
    p_restore.add_argument("--yes", action="store_true", help="Confirm the overwrite.")
    p_restore.add_argument("--collections", nargs="*",
                           help="Restore only these collections.")
    p_restore.set_defaults(func=cmd_restore)

    p_rotate = sub.add_parser("rotate-key", help="Re-encrypt all secrets under a new master key.")
    p_rotate.add_argument("--new-key", help="New 64-char hex key.")
    p_rotate.add_argument("--dry-run", action="store_true", help="Report without writing.")
    p_rotate.add_argument("--yes", action="store_true", help="Confirm the rotation.")
    p_rotate.set_defaults(func=cmd_rotate_key)

    p_prune = sub.add_parser(
        "prune-unreadable",
        help="Clear biometric templates that no longer decrypt (dry run by default).",
    )
    p_prune.add_argument("--yes", action="store_true", help="Actually clear them.")
    p_prune.set_defaults(func=cmd_prune)

    p_genkey = sub.add_parser("genkey", help="Print a new random 256-bit master key.")
    p_genkey.set_defaults(func=cmd_genkey)

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
