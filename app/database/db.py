from pathlib import Path
from datetime import datetime, timezone
import sqlite3


BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"
DATABASE_PATH = DATA_DIR / "artemis_scope.db"


def utc_now():
    return datetime.now(
        timezone.utc
    ).isoformat()


def get_connection():
    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    connection = sqlite3.connect(
        DATABASE_PATH
    )

    connection.row_factory = sqlite3.Row

    connection.execute(
        "PRAGMA foreign_keys = ON"
    )

    return connection


def column_exists(
    connection,
    table,
    column,
):
    columns = connection.execute(
        f"PRAGMA table_info({table})"
    ).fetchall()

    return any(
        row["name"] == column
        for row in columns
    )


def init_database():
    connection = get_connection()

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS assessments (
            id TEXT PRIMARY KEY,
            organization TEXT NOT NULL,
            authorized INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'CREATED',
            created_at TEXT NOT NULL
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assessment_id TEXT NOT NULL,
            asset_type TEXT NOT NULL,
            value TEXT NOT NULL,
            title TEXT,
            source_url TEXT,
            confidence INTEGER NOT NULL DEFAULT 0,
            verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
            created_at TEXT NOT NULL,

            UNIQUE (
                assessment_id,
                asset_type,
                value
            ),

            FOREIGN KEY (assessment_id)
                REFERENCES assessments(id)
                ON DELETE CASCADE
        )
        """
    )

    if not column_exists(
        connection,
        "assets",
        "root_domain",
    ):
        connection.execute(
            """
            ALTER TABLE assets
            ADD COLUMN root_domain TEXT
            """
        )

    if not column_exists(
        connection,
        "assets",
        "classification",
    ):
        connection.execute(
            """
            ALTER TABLE assets
            ADD COLUMN classification TEXT
            NOT NULL DEFAULT 'UNVERIFIED'
            """
        )

    if not column_exists(
        connection,
        "assets",
        "correlation_reason",
    ):
        connection.execute(
            """
            ALTER TABLE assets
            ADD COLUMN correlation_reason TEXT
            """
        )

    if not column_exists(
        connection,
        "assets",
        "evidence_score",
    ):
        connection.execute(
            """
            ALTER TABLE assets
            ADD COLUMN evidence_score INTEGER
            NOT NULL DEFAULT 0
            """
        )

    if not column_exists(
        connection,
        "assets",
        "evidence_level",
    ):
        connection.execute(
            """
            ALTER TABLE assets
            ADD COLUMN evidence_level TEXT
            NOT NULL DEFAULT 'NOT_ANALYZED'
            """
        )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS evidence (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assessment_id TEXT NOT NULL,
            asset_id INTEGER NOT NULL,
            source TEXT NOT NULL,
            source_url TEXT,
            reason TEXT NOT NULL,
            created_at TEXT NOT NULL,

            FOREIGN KEY (assessment_id)
                REFERENCES assessments(id)
                ON DELETE CASCADE,

            FOREIGN KEY (asset_id)
                REFERENCES assets(id)
                ON DELETE CASCADE
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assessment_id TEXT NOT NULL,
            asset_id INTEGER,
            finding_type TEXT NOT NULL,
            title TEXT NOT NULL,
            severity TEXT NOT NULL,
            confidence INTEGER NOT NULL DEFAULT 0,
            description TEXT NOT NULL,
            evidence_summary TEXT,
            recommendation TEXT NOT NULL,
            created_at TEXT NOT NULL,

            UNIQUE (
                assessment_id,
                asset_id,
                finding_type
            ),

            FOREIGN KEY (assessment_id)
                REFERENCES assessments(id)
                ON DELETE CASCADE,

            FOREIGN KEY (asset_id)
                REFERENCES assets(id)
                ON DELETE CASCADE
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS public_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assessment_id TEXT NOT NULL,
            platform TEXT NOT NULL,
            handle TEXT NOT NULL,
            account_path TEXT NOT NULL,
            account_url TEXT NOT NULL,
            title TEXT,
            source_url TEXT,
            confidence INTEGER NOT NULL DEFAULT 0,
            verification_status TEXT NOT NULL
                DEFAULT 'UNVERIFIED',
            relationship_status TEXT NOT NULL
                DEFAULT 'PUBLIC_ACCOUNT_CANDIDATE',
            reason TEXT,
            created_at TEXT NOT NULL,

            UNIQUE (
                assessment_id,
                platform,
                account_url
            ),

            FOREIGN KEY (assessment_id)
                REFERENCES assessments(id)
                ON DELETE CASCADE
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS authoritative_references (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assessment_id TEXT NOT NULL,
            source_domain TEXT NOT NULL,
            source_url TEXT NOT NULL,
            title TEXT,
            linked_domain TEXT,
            confidence INTEGER NOT NULL DEFAULT 0,
            relationship_status TEXT NOT NULL
                DEFAULT 'AUTHORITATIVE_REFERENCE',
            reference_type TEXT NOT NULL
                DEFAULT 'AUTHORITATIVE_REFERENCE',
            reason TEXT,
            created_at TEXT NOT NULL,

            UNIQUE (
                assessment_id,
                source_url
            ),

            FOREIGN KEY (assessment_id)
                REFERENCES assessments(id)
                ON DELETE CASCADE
        )
        """
    )

    if not column_exists(
        connection,
        "authoritative_references",
        "reference_type",
    ):
        connection.execute(
            """
            ALTER TABLE authoritative_references
            ADD COLUMN reference_type TEXT
            NOT NULL DEFAULT 'AUTHORITATIVE_REFERENCE'
            """
        )

    connection.commit()
    connection.close()


def create_assessment_record(
    assessment_id,
    organization,
    authorized,
    status,
    created_at,
):
    connection = get_connection()

    connection.execute(
        """
        INSERT INTO assessments (
            id,
            organization,
            authorized,
            status,
            created_at
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            assessment_id,
            organization,
            1 if authorized else 0,
            status,
            created_at,
        ),
    )

    connection.commit()
    connection.close()


def get_assessment(
    assessment_id,
):
    connection = get_connection()

    assessment = connection.execute(
        """
        SELECT
            id,
            organization,
            authorized,
            status,
            created_at
        FROM assessments
        WHERE id = ?
        """,
        (
            assessment_id,
        ),
    ).fetchone()

    connection.close()

    return assessment


def update_assessment_status(
    assessment_id,
    status,
):
    connection = get_connection()

    connection.execute(
        """
        UPDATE assessments
        SET status = ?
        WHERE id = ?
        """,
        (
            status,
            assessment_id,
        ),
    )

    connection.commit()
    connection.close()


def upsert_asset(
    assessment_id,
    asset_type,
    value,
    title,
    source_url,
    confidence,
    verification_status,
):
    connection = get_connection()

    existing = connection.execute(
        """
        SELECT
            id,
            confidence
        FROM assets
        WHERE assessment_id = ?
          AND asset_type = ?
          AND value = ?
        """,
        (
            assessment_id,
            asset_type,
            value,
        ),
    ).fetchone()

    if existing is None:
        cursor = connection.execute(
            """
            INSERT INTO assets (
                assessment_id,
                asset_type,
                value,
                title,
                source_url,
                confidence,
                verification_status,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                assessment_id,
                asset_type,
                value,
                title,
                source_url,
                confidence,
                verification_status,
                utc_now(),
            ),
        )

        asset_id = cursor.lastrowid

    else:
        asset_id = existing["id"]

        if confidence > existing["confidence"]:
            connection.execute(
                """
                UPDATE assets
                SET
                    title = ?,
                    source_url = ?,
                    confidence = ?,
                    verification_status = ?
                WHERE id = ?
                """,
                (
                    title,
                    source_url,
                    confidence,
                    verification_status,
                    asset_id,
                ),
            )

    connection.commit()
    connection.close()

    return asset_id


def upsert_public_account(
    assessment_id,
    platform,
    handle,
    account_path,
    account_url,
    title,
    source_url,
    confidence,
    verification_status,
    relationship_status,
    reason,
):
    connection = get_connection()

    existing = connection.execute(
        """
        SELECT
            id,
            confidence
        FROM public_accounts
        WHERE assessment_id = ?
          AND platform = ?
          AND account_url = ?
        """,
        (
            assessment_id,
            platform,
            account_url,
        ),
    ).fetchone()

    if existing is None:
        cursor = connection.execute(
            """
            INSERT INTO public_accounts (
                assessment_id,
                platform,
                handle,
                account_path,
                account_url,
                title,
                source_url,
                confidence,
                verification_status,
                relationship_status,
                reason,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                assessment_id,
                platform,
                handle,
                account_path,
                account_url,
                title,
                source_url,
                confidence,
                verification_status,
                relationship_status,
                reason,
                utc_now(),
            ),
        )

        account_id = cursor.lastrowid

    else:
        account_id = existing["id"]

        if confidence >= existing["confidence"]:
            connection.execute(
                """
                UPDATE public_accounts
                SET
                    handle = ?,
                    account_path = ?,
                    title = ?,
                    source_url = ?,
                    confidence = ?,
                    verification_status = ?,
                    relationship_status = ?,
                    reason = ?
                WHERE id = ?
                """,
                (
                    handle,
                    account_path,
                    title,
                    source_url,
                    confidence,
                    verification_status,
                    relationship_status,
                    reason,
                    account_id,
                ),
            )

    connection.commit()
    connection.close()

    return account_id


def upsert_authoritative_reference(
    assessment_id,
    source_domain,
    source_url,
    title,
    linked_domain,
    confidence,
    relationship_status,
    reason,
    reference_type="AUTHORITATIVE_REFERENCE",
):
    reference_type = (
        reference_type
        or "AUTHORITATIVE_REFERENCE"
    ).strip() or "AUTHORITATIVE_REFERENCE"

    connection = get_connection()

    existing = connection.execute(
        """
        SELECT id
        FROM authoritative_references
        WHERE assessment_id = ?
          AND source_url = ?
        """,
        (
            assessment_id,
            source_url,
        ),
    ).fetchone()

    if existing is None:
        cursor = connection.execute(
            """
            INSERT INTO authoritative_references (
                assessment_id,
                source_domain,
                source_url,
                title,
                linked_domain,
                confidence,
                relationship_status,
                reference_type,
                reason,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                assessment_id,
                source_domain,
                source_url,
                title,
                linked_domain,
                confidence,
                relationship_status,
                reference_type,
                reason,
                utc_now(),
            ),
        )

        reference_id = cursor.lastrowid

    else:
        reference_id = existing["id"]

        # Re-analysis of the same authoritative
        # source URL replaces the previous
        # interpretation.
        #
        # This is intentional even when the new
        # confidence is lower. A corrected analysis
        # must be able to remove stale linked
        # domains, incorrect classifications, or
        # previously inflated confidence values.
        connection.execute(
            """
            UPDATE authoritative_references
            SET
                source_domain = ?,
                title = ?,
                linked_domain = ?,
                confidence = ?,
                relationship_status = ?,
                reference_type = ?,
                reason = ?,
                created_at = ?
            WHERE id = ?
            """,
            (
                source_domain,
                title,
                linked_domain,
                confidence,
                relationship_status,
                reference_type,
                reason,
                utc_now(),
                reference_id,
            ),
        )

    connection.commit()
    connection.close()

    return reference_id


def update_asset_correlation(
    asset_id,
    root_domain,
    classification,
    confidence,
    verification_status,
    correlation_reason,
):
    connection = get_connection()

    connection.execute(
        """
        UPDATE assets
        SET
            root_domain = ?,
            classification = ?,
            confidence = ?,
            verification_status = ?,
            correlation_reason = ?
        WHERE id = ?
        """,
        (
            root_domain,
            classification,
            confidence,
            verification_status,
            correlation_reason,
            asset_id,
        ),
    )

    connection.commit()
    connection.close()


def update_asset_evidence(
    asset_id,
    evidence_score,
    evidence_level,
):
    connection = get_connection()

    connection.execute(
        """
        UPDATE assets
        SET
            evidence_score = ?,
            evidence_level = ?
        WHERE id = ?
        """,
        (
            evidence_score,
            evidence_level,
            asset_id,
        ),
    )

    connection.commit()
    connection.close()


def add_evidence(
    assessment_id,
    asset_id,
    source,
    source_url,
    reason,
):
    connection = get_connection()

    existing = connection.execute(
        """
        SELECT id
        FROM evidence
        WHERE assessment_id = ?
          AND asset_id = ?
          AND source = ?
          AND COALESCE(source_url, '') = COALESCE(?, '')
          AND reason = ?
        """,
        (
            assessment_id,
            asset_id,
            source,
            source_url,
            reason,
        ),
    ).fetchone()

    if existing is None:
        connection.execute(
            """
            INSERT INTO evidence (
                assessment_id,
                asset_id,
                source,
                source_url,
                reason,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                assessment_id,
                asset_id,
                source,
                source_url,
                reason,
                utc_now(),
            ),
        )

    connection.commit()
    connection.close()


def clear_findings(
    assessment_id,
):
    connection = get_connection()

    connection.execute(
        """
        DELETE FROM findings
        WHERE assessment_id = ?
        """,
        (
            assessment_id,
        ),
    )

    connection.commit()
    connection.close()


def upsert_finding(
    assessment_id,
    asset_id,
    finding_type,
    title,
    severity,
    confidence,
    description,
    evidence_summary,
    recommendation,
):
    connection = get_connection()

    connection.execute(
        """
        INSERT INTO findings (
            assessment_id,
            asset_id,
            finding_type,
            title,
            severity,
            confidence,
            description,
            evidence_summary,
            recommendation,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

        ON CONFLICT (
            assessment_id,
            asset_id,
            finding_type
        )
        DO UPDATE SET
            title = excluded.title,
            severity = excluded.severity,
            confidence = excluded.confidence,
            description = excluded.description,
            evidence_summary = excluded.evidence_summary,
            recommendation = excluded.recommendation,
            created_at = excluded.created_at
        """,
        (
            assessment_id,
            asset_id,
            finding_type,
            title,
            severity,
            confidence,
            description,
            evidence_summary,
            recommendation,
            utc_now(),
        ),
    )

    connection.commit()
    connection.close()


def get_assets(
    assessment_id,
):
    connection = get_connection()

    assets = connection.execute(
        """
        SELECT
            id,
            asset_type,
            value,
            title,
            source_url,
            confidence,
            verification_status,
            root_domain,
            classification,
            correlation_reason,
            evidence_score,
            evidence_level,
            created_at
        FROM assets
        WHERE assessment_id = ?
        ORDER BY
            confidence DESC,
            id ASC
        """,
        (
            assessment_id,
        ),
    ).fetchall()

    connection.close()

    return assets


def get_public_accounts(
    assessment_id,
):
    connection = get_connection()

    accounts = connection.execute(
        """
        SELECT
            id,
            platform,
            handle,
            account_path,
            account_url,
            title,
            source_url,
            confidence,
            verification_status,
            relationship_status,
            reason,
            created_at
        FROM public_accounts
        WHERE assessment_id = ?
        ORDER BY
            confidence DESC,
            platform ASC,
            handle ASC,
            id ASC
        """,
        (
            assessment_id,
        ),
    ).fetchall()

    connection.close()

    return accounts


def get_authoritative_references(
    assessment_id,
):
    connection = get_connection()

    references = connection.execute(
        """
        SELECT
            id,
            source_domain,
            source_url,
            title,
            linked_domain,
            confidence,
            relationship_status,
            reference_type,
            reason,
            created_at
        FROM authoritative_references
        WHERE assessment_id = ?
        ORDER BY
            confidence DESC,
            source_domain ASC,
            id ASC
        """,
        (
            assessment_id,
        ),
    ).fetchall()

    connection.close()

    return references


def get_findings(
    assessment_id,
):
    connection = get_connection()

    findings = connection.execute(
        """
        SELECT
            findings.id,
            findings.asset_id,
            findings.finding_type,
            findings.title,
            findings.severity,
            findings.confidence,
            findings.description,
            findings.evidence_summary,
            findings.recommendation,
            findings.created_at,
            assets.value AS asset_value
        FROM findings

        LEFT JOIN assets
            ON assets.id = findings.asset_id

        WHERE findings.assessment_id = ?

        ORDER BY
            CASE findings.severity
                WHEN 'REVIEW' THEN 1
                WHEN 'INFO' THEN 2
                ELSE 3
            END,
            findings.confidence DESC,
            findings.id ASC
        """,
        (
            assessment_id,
        ),
    ).fetchall()

    connection.close()

    return findings


def get_dashboard_stats(
    assessment_id,
):
    connection = get_connection()

    confirmed = connection.execute(
        """
        SELECT COUNT(*) AS total
        FROM assets
        WHERE assessment_id = ?
          AND verification_status = 'CONFIRMED'
        """,
        (
            assessment_id,
        ),
    ).fetchone()["total"]

    candidate_hosts = connection.execute(
        """
        SELECT COUNT(*) AS total
        FROM assets
        WHERE assessment_id = ?
          AND classification = 'ORGANIZATION_CANDIDATE'
        """,
        (
            assessment_id,
        ),
    ).fetchone()["total"]

    candidate_roots = connection.execute(
        """
        SELECT COUNT(
            DISTINCT COALESCE(
                NULLIF(root_domain, ''),
                value
            )
        ) AS total
        FROM assets
        WHERE assessment_id = ?
          AND classification = 'ORGANIZATION_CANDIDATE'
        """,
        (
            assessment_id,
        ),
    ).fetchone()["total"]

    evidence_count = connection.execute(
        """
        SELECT COUNT(*) AS total
        FROM evidence
        WHERE assessment_id = ?
        """,
        (
            assessment_id,
        ),
    ).fetchone()["total"]

    findings_count = connection.execute(
        """
        SELECT COUNT(*) AS total
        FROM findings
        WHERE assessment_id = ?
        """,
        (
            assessment_id,
        ),
    ).fetchone()["total"]

    public_accounts_count = connection.execute(
        """
        SELECT COUNT(*) AS total
        FROM public_accounts
        WHERE assessment_id = ?
        """,
        (
            assessment_id,
        ),
    ).fetchone()["total"]

    authoritative_references_count = connection.execute(
        """
        SELECT COUNT(*) AS total
        FROM authoritative_references
        WHERE assessment_id = ?
        """,
        (
            assessment_id,
        ),
    ).fetchone()["total"]

    connection.close()

    return {
        "confirmed": confirmed,
        "candidate_hosts": candidate_hosts,
        "candidate_roots": candidate_roots,

        # Backward compatibility.
        "candidates": candidate_hosts,

        "evidence": evidence_count,
        "findings": findings_count,
        "public_accounts": public_accounts_count,
        "authoritative_references": (
            authoritative_references_count
        ),
    }
