import base64
from datetime import datetime, timezone
from pathlib import Path

from app.core.location_intelligence import (
    discover_public_location,
)

from app.core.website import (
    get_primary_website,
)

from app.database.db import (
    get_assessment,
    get_assets,
    get_authoritative_references,
    get_connection,
    get_dashboard_stats,
    get_findings,
    get_public_accounts,
)


BASE_DIR = Path(__file__).resolve().parents[2]

REPORTS_DIR = (
    BASE_DIR
    / "reports"
)

LOGO_PATH = (
    BASE_DIR
    / "static"
    / "img"
    / "logo.png"
)


def utc_now():
    return datetime.now(
        timezone.utc
    ).isoformat()


def get_evidence_records(
    assessment_id,
):
    connection = get_connection()

    rows = connection.execute(
        """
        SELECT
            evidence.id,
            evidence.assessment_id,
            evidence.asset_id,
            evidence.source,
            evidence.source_url,
            NULL AS title,
            evidence.reason AS context,
            evidence.created_at,
            assets.value AS asset_value
        FROM evidence

        LEFT JOIN assets
            ON assets.id = evidence.asset_id

        WHERE evidence.assessment_id = ?

        ORDER BY evidence.id ASC
        """,
        (
            assessment_id,
        ),
    ).fetchall()

    connection.close()

    return rows


def load_logo_data_uri():
    if not LOGO_PATH.exists():
        return None

    try:
        raw = LOGO_PATH.read_bytes()

    except OSError:
        return None

    encoded = base64.b64encode(
        raw
    ).decode(
        "ascii"
    )

    return (
        "data:image/png;base64,"
        + encoded
    )


def build_report_context(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        raise ValueError(
            "Assessment not found."
        )

    assets = get_assets(
        assessment_id
    )

    public_accounts = (
        get_public_accounts(
            assessment_id
        )
    )

    authoritative_references = (
        get_authoritative_references(
            assessment_id
        )
    )

    findings = get_findings(
        assessment_id
    )

    evidence = get_evidence_records(
        assessment_id
    )

    stats = get_dashboard_stats(
        assessment_id
    )

    primary_website = (
        get_primary_website(
            assessment_id
        )
    )

    public_location = None

    try:
        public_location = (
            discover_public_location(
                organization=assessment[
                    "organization"
                ],
                primary_website=(
                    primary_website
                ),
            )
        )

    except Exception:
        public_location = None

    best_location = None

    if public_location:
        best_location = (
            public_location.get(
                "best_candidate"
            )
        )

    return {
        "assessment": assessment,
        "assets": assets,
        "public_accounts": (
            public_accounts
        ),
        "authoritative_references": (
            authoritative_references
        ),
        "findings": findings,
        "evidence": evidence,
        "stats": stats,
        "primary_website": (
            primary_website
        ),
        "public_location": (
            public_location
        ),
        "best_location": (
            best_location
        ),
        "generated_at": utc_now(),
        "logo_data_uri": (
            load_logo_data_uri()
        ),
    }


def get_report_path(
    assessment_id,
):
    REPORTS_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    return (
        REPORTS_DIR
        / (
            "artemis_scope_"
            f"{assessment_id}.html"
        )
    )


def save_report_html(
    assessment_id,
    html,
):
    report_path = get_report_path(
        assessment_id
    )

    report_path.write_text(
        html,
        encoding="utf-8",
    )

    return report_path
