"""Make history events and submission tokens append only in the database itself.

The model methods already refuse edits, but a bulk update or a hand written SQL
statement would skip them. These triggers refuse an UPDATE or DELETE on either
table no matter where it comes from. TRUNCATE, which the test runner uses to
reset tables between tests, is a separate operation and is not blocked.
"""

from django.db import migrations

FORWARD = """
CREATE FUNCTION shipments_refuse_change() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% rows are append only', TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER historyevent_append_only
    BEFORE UPDATE OR DELETE ON shipments_historyevent
    FOR EACH ROW EXECUTE FUNCTION shipments_refuse_change();

CREATE TRIGGER submissiontoken_append_only
    BEFORE UPDATE OR DELETE ON shipments_submissiontoken
    FOR EACH ROW EXECUTE FUNCTION shipments_refuse_change();
"""

REVERSE = """
DROP TRIGGER IF EXISTS submissiontoken_append_only ON shipments_submissiontoken;
DROP TRIGGER IF EXISTS historyevent_append_only ON shipments_historyevent;
DROP FUNCTION IF EXISTS shipments_refuse_change();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("shipments", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
    ]
