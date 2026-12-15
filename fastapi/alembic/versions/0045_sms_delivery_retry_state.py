"""Persist structured SMS failures and follow-up retry state."""

from alembic import op
import sqlalchemy as sa


revision = '0045_sms_delivery_retry_state'
down_revision = '0044_campaign_kind'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('conversations') as batch:
        batch.add_column(sa.Column('followup_retry_count', sa.Integer(), nullable=False,
                                   server_default='0'))
        batch.add_column(sa.Column('followup_last_failure_code', sa.String(50), nullable=True))
        batch.add_column(sa.Column('followup_last_http_status', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('followup_last_failure_reason', sa.Text(), nullable=True))
    with op.batch_alter_table('messages') as batch:
        batch.add_column(sa.Column('provider_http_status', sa.Integer(), nullable=True))
    with op.batch_alter_table('outbound_sms_jobs') as batch:
        batch.add_column(sa.Column('error_code', sa.String(50), nullable=True))
        batch.add_column(sa.Column('error_http_status', sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table('outbound_sms_jobs') as batch:
        batch.drop_column('error_http_status')
        batch.drop_column('error_code')
    with op.batch_alter_table('messages') as batch:
        batch.drop_column('provider_http_status')
    with op.batch_alter_table('conversations') as batch:
        batch.drop_column('followup_last_failure_reason')
        batch.drop_column('followup_last_http_status')
        batch.drop_column('followup_last_failure_code')
        batch.drop_column('followup_retry_count')
