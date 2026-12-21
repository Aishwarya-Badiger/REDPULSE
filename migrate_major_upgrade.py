"""
REDPULSE — Major Upgrade Database Migration
Extends the schema with:
1. Blood Request enhanced fields (patient name, hospital ID/name, required_by, contact details, country/state/city/district, search scope)
2. MFA fields for users (TOTP secret, recovery codes, attempts, locked_until)
3. Donor preferences & privacy (temporary break, leaderboard consent, live tracking consent, badges, appreciation notes)
4. District, state, country fields for hospitals and blood banks
5. Blood Camps table (blood_camps)
6. Stock Movement history table (stock_movements)
7. Live Tracking Sessions table (live_tracking_sessions)
8. Geocoding Cache table (geocoding_cache)
9. Notification opt-out preferences table (notification_preferences)
"""

import os
import pymysql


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


def add_column_if_missing(cursor, table_name, column_name, col_def):
    if not column_exists(cursor, table_name, column_name):
        sql = f"ALTER TABLE `{table_name}` ADD COLUMN `{column_name}` {col_def}"
        cursor.execute(sql)
        print(f"  + Added `{table_name}`.`{column_name}`")
    else:
        print(f"  ✓ Column `{table_name}`.`{column_name}` already exists")


def run_migration():
    conn = get_db_connection()
    cur = conn.cursor()
    print("==================================================")
    print("REDPULSE Major Upgrade Migration Starting...")
    print("==================================================")

    # 1. Users Table MFA Extensions
    print("\n[1/7] Checking users table...")
    add_column_if_missing(cur, "users", "mfa_enabled", "BOOLEAN DEFAULT FALSE")
    add_column_if_missing(cur, "users", "mfa_secret", "VARCHAR(64) NULL")
    add_column_if_missing(cur, "users", "mfa_recovery_codes", "TEXT NULL")
    add_column_if_missing(cur, "users", "mfa_failed_attempts", "INT DEFAULT 0")
    add_column_if_missing(cur, "users", "mfa_locked_until", "DATETIME NULL")

    # 2. Donors Table Preferences & Privacy
    print("\n[2/7] Checking donors table...")
    add_column_if_missing(cur, "donors", "temporary_break_until", "DATETIME NULL")
    add_column_if_missing(cur, "donors", "public_leaderboard_consent", "BOOLEAN DEFAULT TRUE")
    add_column_if_missing(cur, "donors", "live_tracking_consent", "BOOLEAN DEFAULT FALSE")
    add_column_if_missing(cur, "donors", "country", "VARCHAR(100) DEFAULT 'India'")
    add_column_if_missing(cur, "donors", "state", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "donors", "city", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "donors", "district", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "donors", "badges", "TEXT NULL")
    add_column_if_missing(cur, "donors", "appreciation_messages", "TEXT NULL")

    # 3. Blood Requests Table Enhanced Fields
    print("\n[3/7] Checking blood_requests table...")
    add_column_if_missing(cur, "blood_requests", "patient_name", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "blood_requests", "hospital_id", "INT NULL")
    add_column_if_missing(cur, "blood_requests", "hospital_name", "VARCHAR(150) NULL")
    add_column_if_missing(cur, "blood_requests", "required_by", "DATETIME NULL")
    add_column_if_missing(cur, "blood_requests", "contact_name", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "blood_requests", "contact_phone", "VARCHAR(25) NULL")
    add_column_if_missing(cur, "blood_requests", "country", "VARCHAR(100) DEFAULT 'India'")
    add_column_if_missing(cur, "blood_requests", "state", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "blood_requests", "city", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "blood_requests", "district", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "blood_requests", "search_radius_km", "FLOAT DEFAULT 15.0")
    add_column_if_missing(cur, "blood_requests", "search_stage", "VARCHAR(30) DEFAULT 'city'")
    add_column_if_missing(cur, "blood_requests", "notes", "TEXT NULL")

    # 4. Hospitals & Blood Banks Location Extensions
    print("\n[4/7] Checking hospitals and blood_banks tables...")
    add_column_if_missing(cur, "hospitals", "country", "VARCHAR(100) DEFAULT 'India'")
    add_column_if_missing(cur, "hospitals", "state", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "hospitals", "city", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "hospitals", "district", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "hospitals", "user_id", "INT NULL")

    add_column_if_missing(cur, "blood_banks", "country", "VARCHAR(100) DEFAULT 'India'")
    add_column_if_missing(cur, "blood_banks", "state", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "blood_banks", "city", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "blood_banks", "district", "VARCHAR(100) NULL")
    add_column_if_missing(cur, "blood_banks", "user_id", "INT NULL")

    # 5. Blood Inventory Component Extension
    print("\n[5/7] Checking blood_inventory table...")
    add_column_if_missing(cur, "blood_inventory", "component", "VARCHAR(50) DEFAULT 'Whole Blood'")
    add_column_if_missing(cur, "blood_inventory", "reserved_units", "INT DEFAULT 0")
    add_column_if_missing(cur, "blood_inventory", "issued_units", "INT DEFAULT 0")
    add_column_if_missing(cur, "blood_inventory", "expired_units", "INT DEFAULT 0")
    add_column_if_missing(cur, "blood_inventory", "hospital_id", "INT NULL")

    # 6. New Tables
    print("\n[6/7] Checking new tables...")

    # Blood Camps
    if not table_exists(cur, "blood_camps"):
        cur.execute("""
            CREATE TABLE `blood_camps` (
                `id` INT AUTO_INCREMENT PRIMARY KEY,
                `name` VARCHAR(150) NOT NULL,
                `organizer` VARCHAR(150) NOT NULL,
                `organizer_id` INT NULL,
                `hospital_id` INT NULL,
                `blood_bank_id` INT NULL,
                `location` VARCHAR(255) NOT NULL,
                `district` VARCHAR(100) NULL,
                `city` VARCHAR(100) NULL,
                `state` VARCHAR(100) NULL,
                `country` VARCHAR(100) DEFAULT 'India',
                `start_date` DATETIME NOT NULL,
                `end_date` DATETIME NOT NULL,
                `target_units` INT DEFAULT 50,
                `collected_units` INT DEFAULT 0,
                `contact_person` VARCHAR(100) NULL,
                `contact_phone` VARCHAR(25) NULL,
                `status` VARCHAR(30) DEFAULT 'scheduled',
                `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_camp_status (`status`),
                INDEX idx_camp_dates (`start_date`, `end_date`),
                INDEX idx_camp_district (`district`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)
        print("  + Created table `blood_camps`")
    else:
        print("  ✓ Table `blood_camps` exists")

    # Stock Movements
    if not table_exists(cur, "stock_movements"):
        cur.execute("""
            CREATE TABLE `stock_movements` (
                `id` INT AUTO_INCREMENT PRIMARY KEY,
                `blood_bank_id` INT NULL,
                `hospital_id` INT NULL,
                `blood_group` VARCHAR(10) NOT NULL,
                `component` VARCHAR(50) DEFAULT 'Whole Blood',
                `movement_type` VARCHAR(30) NOT NULL,
                `units` INT NOT NULL,
                `reference_type` VARCHAR(50) NULL,
                `reference_id` INT NULL,
                `performed_by_id` INT NULL,
                `notes` TEXT NULL,
                `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_stock_bank (`blood_bank_id`),
                INDEX idx_stock_hospital (`hospital_id`),
                INDEX idx_stock_group (`blood_group`),
                INDEX idx_stock_created (`created_at`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)
        print("  + Created table `stock_movements`")
    else:
        print("  ✓ Table `stock_movements` exists")

    # Live Tracking Sessions
    if not table_exists(cur, "live_tracking_sessions"):
        cur.execute("""
            CREATE TABLE `live_tracking_sessions` (
                `id` INT AUTO_INCREMENT PRIMARY KEY,
                `request_id` INT NOT NULL,
                `donor_id` INT NOT NULL,
                `is_active` BOOLEAN DEFAULT TRUE,
                `donor_consent` BOOLEAN DEFAULT FALSE,
                `requester_consent` BOOLEAN DEFAULT FALSE,
                `current_latitude` FLOAT NULL,
                `current_longitude` FLOAT NULL,
                `estimated_arrival_minutes` INT NULL,
                `started_at` DATETIME DEFAULT CURRENT_TIMESTAMP,
                `ended_at` DATETIME NULL,
                `updated_at` DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                INDEX idx_tracking_req (`request_id`),
                INDEX idx_tracking_donor (`donor_id`),
                INDEX idx_tracking_active (`is_active`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)
        print("  + Created table `live_tracking_sessions`")
    else:
        print("  ✓ Table `live_tracking_sessions` exists")

    # Geocoding Cache
    if not table_exists(cur, "geocoding_cache"):
        cur.execute("""
            CREATE TABLE `geocoding_cache` (
                `id` INT AUTO_INCREMENT PRIMARY KEY,
                `query_hash` VARCHAR(64) NOT NULL UNIQUE,
                `query_text` VARCHAR(255) NOT NULL,
                `latitude` FLOAT NOT NULL,
                `longitude` FLOAT NOT NULL,
                `display_name` VARCHAR(500) NULL,
                `country` VARCHAR(100) NULL,
                `state` VARCHAR(100) NULL,
                `city` VARCHAR(100) NULL,
                `district` VARCHAR(100) NULL,
                `created_at` DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_geo_hash (`query_hash`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)
        print("  + Created table `geocoding_cache`")
    else:
        print("  ✓ Table `geocoding_cache` exists")

    # Notification Preferences
    if not table_exists(cur, "notification_preferences"):
        cur.execute("""
            CREATE TABLE `notification_preferences` (
                `id` INT AUTO_INCREMENT PRIMARY KEY,
                `user_id` INT NOT NULL UNIQUE,
                `sms_enabled` BOOLEAN DEFAULT TRUE,
                `voice_enabled` BOOLEAN DEFAULT TRUE,
                `push_enabled` BOOLEAN DEFAULT TRUE,
                `max_alerts_per_day` INT DEFAULT 5,
                `updated_at` DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                INDEX idx_notif_pref_user (`user_id`)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
        """)
        print("  + Created table `notification_preferences`")
    else:
        print("  ✓ Table `notification_preferences` exists")

    print("\n[7/7] Database migration completed successfully!")
    print("==================================================")
    conn.close()


if __name__ == "__main__":
    run_migration()
