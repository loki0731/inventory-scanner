"""Restore actor identities from historical audit data."""

from alembic import op

revision = "0020_audit_actors"
down_revision = "0019_logging_context"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        UPDATE audit_events
        SET actor_type = CASE WHEN details->>'actor' = 'API administrator' THEN 'service' ELSE 'user' END,
            actor_name = details->>'actor'
        WHERE actor_type IS NULL AND action IN (
            'role.created', 'role.updated', 'role.deleted', 'user.created', 'user.approved', 'user.access_updated'
        ) AND (details->>'actor' ~ '^[A-Za-z0-9_.-]{3,64}$' OR details->>'actor' = 'API administrator')
    """)
    # For self-service actions only, the user account is both actor and resource.
    op.execute("""
        UPDATE audit_events AS event
        SET actor_type = 'user', actor_id = account.id, actor_name = account.username
        FROM user_accounts AS account
        WHERE event.resource_type = 'user'
            AND event.resource_id = CAST(account.id AS TEXT)
            AND (
                (event.action IN ('user.registered', 'administrator.setup_completed')
                    AND (event.actor_type IS NULL OR event.actor_type = 'system'))
                OR (event.action IN ('user.signed_in', 'user.password_changed') AND event.actor_type IS NULL)
                OR (event.action = 'user.sign_in_failed' AND event.actor_id = account.id AND event.actor_name = 'user')
            )
    """)
    op.execute("""
        UPDATE audit_events
        SET actor_type = 'unknown', actor_name = NULL
        WHERE action = 'user.sign_in_failed' AND resource_type = 'authentication'
            AND actor_type = 'user' AND actor_id IS NULL AND actor_name = 'user'
    """)


def downgrade():
    # The restored values are valid in the previous schema.
    pass
