from urllib.parse import urlparse

from app.database.db import get_connection


def normalize_hostname(
    hostname,
):
    hostname = (
        hostname
        or ""
    ).strip().lower().strip(".")

    if hostname.startswith(
        "www."
    ):
        hostname = hostname[4:]

    return (
        hostname
        or None
    )


def homepage_matches_candidate_host(
    homepage_url,
    candidate_host,
):
    """
    Accept an evidence-derived homepage URL only when
    it preserves the same observed candidate host.

    ARTEMIS deliberately does not collapse a regional
    or organizational subdomain such as:

        iq.example.com

    into:

        example.com

    because the subdomain may carry meaningful public
    identity or geographic context.
    """

    if not (
        homepage_url
        and candidate_host
    ):
        return False

    try:
        parsed = urlparse(
            homepage_url
        )

    except ValueError:
        return False

    if parsed.scheme not in {
        "http",
        "https",
    }:
        return False

    homepage_host = normalize_hostname(
        parsed.hostname
    )

    candidate_host = normalize_hostname(
        candidate_host
    )

    if not (
        homepage_host
        and candidate_host
    ):
        return False

    return (
        homepage_host
        == candidate_host
    )


def get_primary_website(
    assessment_id,
):
    connection = get_connection()

    try:
        website = connection.execute(
            """
            SELECT
                assets.id,
                assets.value,
                assets.root_domain,
                assets.confidence,
                assets.evidence_score,
                assets.evidence_level,

                (
                    SELECT evidence.source_url
                    FROM evidence
                    WHERE evidence.asset_id = assets.id
                      AND evidence.source = 'Passive Homepage Identity Check'
                      AND evidence.source_url IS NOT NULL
                      AND evidence.source_url != ''
                    ORDER BY evidence.id DESC
                    LIMIT 1
                ) AS homepage_url

            FROM assets

            WHERE assets.assessment_id = ?
              AND assets.classification = 'ORGANIZATION_CANDIDATE'
              AND assets.evidence_level != 'NOT_ANALYZED'

            ORDER BY
                CASE assets.evidence_level
                    WHEN 'STRONG' THEN 1
                    WHEN 'MODERATE' THEN 2
                    WHEN 'WEAK' THEN 3
                    WHEN 'NO_EVIDENCE' THEN 4
                    ELSE 5
                END,

                (
                    assets.confidence
                    + assets.evidence_score
                ) DESC,

                assets.id ASC

            LIMIT 1
            """,
            (
                assessment_id,
            ),
        ).fetchone()

    finally:
        connection.close()

    if website is None:
        return None

    candidate_host = (
        normalize_hostname(
            website["value"]
        )
    )

    root_domain = (
        normalize_hostname(
            website["root_domain"]
        )
        or candidate_host
    )

    homepage_url = (
        website["homepage_url"]
        or None
    )

    if homepage_matches_candidate_host(
        homepage_url=homepage_url,
        candidate_host=candidate_host,
    ):
        url = homepage_url

        url_basis = (
            "PASSIVE_HOMEPAGE_EVIDENCE"
        )

    else:
        url = (
            f"https://{candidate_host}/"
            if candidate_host
            else None
        )

        url_basis = (
            "OBSERVED_CANDIDATE_HOST"
        )

    correlation = int(
        website["confidence"]
        or 0
    )

    evidence = int(
        website["evidence_score"]
        or 0
    )

    combined_confidence = int(
        (
            correlation
            + evidence
        )
        / 2
    )

    evidence_level = (
        website["evidence_level"]
        or "NO_EVIDENCE"
    )

    if (
        evidence_level
        == "STRONG"
        and combined_confidence
        >= 70
    ):
        status = (
            "STRONG_CANDIDATE"
        )

    elif (
        evidence_level
        == "MODERATE"
        and combined_confidence
        >= 50
    ):
        status = (
            "PROBABLE"
        )

    else:
        status = (
            "UNVERIFIED"
        )

    return {
        "asset_id": (
            website["id"]
        ),

        "domain": (
            candidate_host
        ),

        "root_domain": (
            root_domain
        ),

        "url": (
            url
        ),

        "url_basis": (
            url_basis
        ),

        "correlation": (
            correlation
        ),

        "evidence": (
            evidence
        ),

        "evidence_level": (
            evidence_level
        ),

        "confidence": (
            combined_confidence
        ),

        "status": (
            status
        ),
    }
