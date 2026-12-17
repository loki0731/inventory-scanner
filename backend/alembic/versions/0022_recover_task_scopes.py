"""Preserve task ownership for scans whose task was deleted before 0021."""
from alembic import op

revision = "0022_recover_task_scopes"
down_revision = "0021_scan_scope"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        UPDATE scans AS scan
        SET scope = 'task_target'
        WHERE scan.scope = 'individual'
            AND (
                scan.error = 'Scan task deleted'
                OR EXISTS (
                    SELECT 1 FROM audit_events AS event
                    WHERE event.action = 'scan_task.started'
                        AND event.correlation_id = scan.correlation_id
                )
            )
    """)


def downgrade():
    # The corrected scopes are valid in the preceding revision.
    pass
