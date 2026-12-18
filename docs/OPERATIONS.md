# Local database operations

## Backup

Run a backup against the configured database path. SQLite's online backup API creates a consistent snapshot while the application may still have the database open.

```powershell
wbops backup --output backups/wbops-YYYY-MM-DD.db
```

The output path must be new. The command refuses to overwrite an existing file, rejects a symbolic-link source, validates the source schema, copies through a temporary file in the destination directory, runs `PRAGMA integrity_check` on the copy, and atomically publishes the completed file. The temporary file is created with owner-only permissions where the filesystem supports them.

## Restore drill

Restore into a separate path first:

```powershell
wbops --db data/wbops-restore-check.db restore --input backups/wbops-YYYY-MM-DD.db
wbops --db data/wbops-restore-check.db status
```

The input must be a readable SQLite database with the WB Operations core tables. The command verifies the backup before copying and verifies the restored copy afterward. It never replaces an existing destination. The live database is not modified.

Compare the restored dataset summary and source-staging counts with the expected values. For a real recovery, stop the application and perform an operator-controlled file swap only after the restore check passes; keep the original file until the recovered database has been opened and checked.

## What is included

The snapshot includes canonical products, sales, orders, stock snapshots, inventory movements, dataset metadata, account-scoped product and warehouse identifier crosswalks, and any raw API staging pages present in the database. Raw staging payloads and identity mappings are intentionally retained to support provenance and safe reprocessing.

## Limits

- This is a local single-user SQLite backup workflow, not an off-site backup policy.
- Keep backups on a separate protected storage location; a backup beside the live database does not protect against disk loss.
- Backup files may contain commercially sensitive seller data and must remain outside Git, public issues and chat attachments.
- The CLI validates SQLite integrity and required tables, not business-level reconciliation against the live marketplace.
- Restore writes a new database path. It does not silently overwrite or switch the running application.
