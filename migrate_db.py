"""
REDPULSE Safe Database Migration Script
Applies schema extensions (new columns, indexes, and tables) safely to the MySQL database
without deleting or modifying existing records.
"""

import os
import pymysql
from urllib.parse import quote_plus


def get_db_connection():
    host = os.environ.get("REDPULSE_DB_HOST", "localhost")
    port = int(os.environ.get("REDPULSE_DB_PORT", 3306))
    user = os.environ.get("REDPULSE_DB_USER", "root")
    password = os.environ.get("REDPULSE_DB_PASSWORD", "")
    database = os.environ.get("REDPULSE_DB_NAME", "redpulse")

    return pymysql.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        database=database,
        autocommit=True,
    )


def column_exists(cursor, table_name, column_name):
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM information_schema.columns
        WHERE table_schema = DATABASE()
          AND table_name = %s
          AND column_name = %s
        """,
        (table_name, column_name),
    )
    return cursor.fetchone()[0] > 0


def table_exists(cursor, table_name):
    cursor.execute(
        """
        SELECT COUNT(*)
        FROM information_schema.tables
        WHERE table_schema = DATABASE()
          AND table_name = %s
        """,
        (table_name,),
    )
    return cursor.fetchone()[0] > 0


def run_migration():
    conn = get_db_connection()
    cur = conn.cursor()
    print("Starting REDPULSE database migration...")

    # 1. users table extensions
    user_cols = [
        ("status", "VARCHAR(20) NOT NULL DEFAULT 'active'"),
        ("suspension_reason", "TEXT NULL"),
        ("created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
    ]
    for col, defn in user_cols:
        if not column_exists(cur, "users", col):
            print(f"Adding column '{col}' to 'users' table...")
            cur.execute(f"ALTER TABLE users ADD COLUMN {col} {defn}")
        else:
            print(f"Column '{col}' already exists in 'users'.")

    # 2. donors table extensions
    donor_cols = [
        ("verification_status", "VARCHAR(20) NOT NULL DEFAULT 'pending'"),
        ("last_donation_date", "DATETIME NULL"),
        ("next_eligible_date", "DATETIME NULL"),
        ("total_donations", "INT NOT NULL DEFAULT 0"),
        ("created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
    ]
    for col, defn in donor_cols:
        if not column_exists(cur, "donors", col):
            print(f"Adding column '{col}' to 'donors' table...")
            cur.execute(f"ALTER TABLE donors ADD COLUMN {col} {defn}")
        else:
            print(f"Column '{col}' already exists in 'donors'.")

    # 3. blood_requests table extensions
    req_cols = [
        ("matched_donor_id", "INT NULL"),
        ("matched_at", "DATETIME NULL"),
        ("completed_at", "DATETIME NULL"),
        ("cancelled_at", "DATETIME NULL"),
        ("cancellation_reason", "TEXT NULL"),
        ("created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP"),
    ]
    for col, defn in req_cols:
        if not column_exists(cur, "blood_requests", col):
            print(f"Adding column '{col}' to 'blood_requests' table...")
            cur.execute(f"ALTER TABLE blood_requests ADD COLUMN {col} {defn}")
        else:
            print(f"Column '{col}' already exists in 'blood_requests'.")

    # 4. donation_history table extensions
    dh_cols = [
        ("completed_at", "DATETIME NULL"),
        ("completed_by_id", "INT NULL"),
        ("units_donated", "INT NOT NULL DEFAULT 1"),
        ("notes", "TEXT NULL"),
    ]
    for col, defn in dh_cols:
        if not column_exists(cur, "donation_history", col):
            print(f"Adding column '{col}' to 'donation_history' table...")
            cur.execute(f"ALTER TABLE donation_history ADD COLUMN {col} {defn}")
        else:
            print(f"Column '{col}' already exists in 'donation_history'.")

    # 5. hospitals and blood_banks status
    for facility_table in ["hospitals", "blood_banks"]:
        if not column_exists(cur, facility_table, "status"):
            print(f"Adding column 'status' to '{facility_table}'...")
            cur.execute(f"ALTER TABLE {facility_table} ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'active'")
        if not column_exists(cur, facility_table, "created_at"):
            print(f"Adding column 'created_at' to '{facility_table}'...")
            cur.execute(f"ALTER TABLE {facility_table} ADD COLUMN created_at DATETIME DEFAULT CURRENT_TIMESTAMP")

    # 6. blood_inventory updated_at
    if not column_exists(cur, "blood_inventory", "updated_at"):
        print("Adding column 'updated_at' to 'blood_inventory'...")
        cur.execute("ALTER TABLE blood_inventory ADD COLUMN updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP")

    # 7. Create donor_documents table if not exists
    if not table_exists(cur, "donor_documents"):
        print("Creating table 'donor_documents'...")
        cur.execute("""
            CREATE TABLE donor_documents (
                id INT AUTO_INCREMENT PRIMARY KEY,
                donor_id INT NOT NULL,
                document_type VARCHAR(30) NOT NULL,
                document_category VARCHAR(50) NULL,
                filename VARCHAR(255) NOT NULL,
                original_filename VARCHAR(255) NOT NULL,
                file_path VARCHAR(500) NOT NULL,
                file_size INT NOT NULL,
                mime_type VARCHAR(100) NOT NULL,
                review_status VARCHAR(30) NOT NULL DEFAULT 'pending_review',
                ocr_text MEDIUMTEXT NULL,
                extracted_data TEXT NULL,
                ai_confidence FLOAT NULL,
                ai_flags TEXT NULL,
                reviewer_id INT NULL,
                reviewed_at DATETIME NULL,
                rejection_reason TEXT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_doc_donor (donor_id),
                INDEX idx_doc_status (review_status),
                FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
                FOREIGN KEY (reviewer_id) REFERENCES users(id) ON DELETE SET NULL
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
    else:
        print("Table 'donor_documents' already exists.")

    # 8. Create donor_notifications table if not exists
    if not table_exists(cur, "donor_notifications"):
        print("Creating table 'donor_notifications'...")
        cur.execute("""
            CREATE TABLE donor_notifications (
                id INT AUTO_INCREMENT PRIMARY KEY,
                donor_id INT NOT NULL,
                request_id INT NOT NULL,
                notification_type VARCHAR(20) NOT NULL DEFAULT 'push',
                delivery_status VARCHAR(20) NOT NULL DEFAULT 'sent',
                distance_km FLOAT NULL,
                acceptance_probability FLOAT NULL,
                sent_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                read_at DATETIME NULL,
                error_message TEXT NULL,
                UNIQUE KEY uq_donor_req_notif (donor_id, request_id, notification_type),
                INDEX idx_notif_donor (donor_id),
                INDEX idx_notif_request (request_id),
                FOREIGN KEY (donor_id) REFERENCES donors(id) ON DELETE CASCADE,
                FOREIGN KEY (request_id) REFERENCES blood_requests(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
    else:
        print("Table 'donor_notifications' already exists.")

    # 9. Create admin_audit_logs table if not exists
    if not table_exists(cur, "admin_audit_logs"):
        print("Creating table 'admin_audit_logs'...")
        cur.execute("""
            CREATE TABLE admin_audit_logs (
                id INT AUTO_INCREMENT PRIMARY KEY,
                admin_id INT NOT NULL,
                action VARCHAR(100) NOT NULL,
                target_type VARCHAR(50) NOT NULL,
                target_id INT NOT NULL,
                details TEXT NULL,
                ip_address VARCHAR(50) NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_audit_admin (admin_id),
                INDEX idx_audit_target (target_type, target_id),
                INDEX idx_audit_action (action),
                FOREIGN KEY (admin_id) REFERENCES users(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
    else:
        print("Table 'admin_audit_logs' already exists.")

    conn.close()
    print("REDPULSE database migration completed successfully!")


if __name__ == "__main__":
    run_migration()
