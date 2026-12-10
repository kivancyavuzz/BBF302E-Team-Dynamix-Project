"""Raw SQL of the notifications module (owner: Ömer Faruk Güveloğlu, FR-24).

The Flask version of the notifications part of
sql/crud/05_omer_payments_notifications_crud.sql. Every statement filters on
user_id = the logged-in user, so nobody can read or change someone else's
notifications (NFR-03: values only as %(name)s parameters).
"""

# CREATE: used by notify() in app/notifications/__init__.py. The message is cut
# to the column's 255 characters; the CHECK on notif_type refuses unknown types.
INSERT = """
INSERT INTO notifications (user_id, trip_id, notif_type, message)
VALUES (%(user_id)s, %(trip_id)s, %(notif_type)s, LEFT(%(message)s, 255))
RETURNING notification_id
"""

# READ: the bell in the navigation bar.
UNREAD_COUNT = """
SELECT COUNT(*) AS n FROM notifications
WHERE user_id = %(user_id)s AND NOT is_read
"""

# READ: unread notifications per type (filter buttons of the inbox).
UNREAD_BY_TYPE = """
SELECT notif_type, COUNT(*) AS n
FROM notifications
WHERE user_id = %(user_id)s AND NOT is_read
GROUP BY notif_type
ORDER BY n DESC, notif_type
"""

# READ: the inbox, newest first, one page at a time. LEFT JOIN because trip_id
# may be NULL; COUNT(*) OVER () gives the number of matching rows for paging.
INBOX = """
SELECT n.notification_id, n.trip_id, n.notif_type, n.message, n.is_read, n.created_at,
       t.name AS trip_name,
       COUNT(*) OVER () AS total
FROM notifications n
LEFT JOIN trips t ON t.trip_id = n.trip_id
WHERE n.user_id = %(user_id)s
  AND (NOT %(unread_only)s OR NOT n.is_read)
  AND (%(notif_type)s = '' OR n.notif_type = %(notif_type)s)
ORDER BY n.created_at DESC, n.notification_id DESC
LIMIT %(limit)s OFFSET %(offset)s
"""

# UPDATE: open one notification (marks it read and returns where it points to).
MARK_READ = """
UPDATE notifications
SET is_read = TRUE
WHERE notification_id = %(notification_id)s AND user_id = %(user_id)s
RETURNING notification_id, trip_id, notif_type
"""

# UPDATE: "mark all as read".
MARK_ALL_READ = """
UPDATE notifications
SET is_read = TRUE
WHERE user_id = %(user_id)s AND NOT is_read
"""

# DELETE: one notification.
DELETE_ONE = """
DELETE FROM notifications
WHERE notification_id = %(notification_id)s AND user_id = %(user_id)s
RETURNING notification_id
"""

# DELETE: clear all read notifications.
DELETE_READ = """
DELETE FROM notifications
WHERE user_id = %(user_id)s AND is_read
"""
