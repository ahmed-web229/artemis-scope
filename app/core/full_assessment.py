from app.core.authoritative_intelligence import (
    discover_authoritative_references,
)

from app.core.correlation import (
    correlate_assessment,
)

from app.core.evidence_analysis import (
    analyze_assessment_evidence,
)

from app.core.findings import (
    generate_findings,
)

from app.core.location_intelligence import (
    discover_public_location,
)

from app.core.website import (
    get_primary_website,
)

from app.database.db import (
    update_assessment_status,
)

from app.modules.identity.discovery import (
    discover_organization_identity,
)


def extract_website_root(
    website,
):
    """
    Return the most specific observed website host.

    ARTEMIS keeps the candidate host separate from the
    registrable root domain because subdomains can carry
    meaningful public identity or geographic context.

    Example:

        domain:
            iq.zain.com

        root_domain:
            zain.com

    For downstream intelligence, iq.zain.com is therefore
    preferred over zain.com.
    """

    if not website:
        return None

    if isinstance(
        website,
        str,
    ):
        value = website.strip()

        return (
            value
            or None
        )

    keys = (
        "domain",
        "root_domain",
        "value",
    )

    for key in keys:
        try:
            value = website[
                key
            ]

        except (
            KeyError,
            TypeError,
            IndexError,
        ):
            continue

        if value:
            return (
                str(
                    value
                )
                .strip()
                or None
            )

    return None


def execute_full_assessment(
    assessment_id,
    organization,
):
    update_assessment_status(
        assessment_id,
        "DISCOVERING",
    )

    discovery_result = (
        discover_organization_identity(
            assessment_id=assessment_id,
            organization=organization,
        )
    )

    update_assessment_status(
        assessment_id,
        "CORRELATING",
    )

    correlation_result = (
        correlate_assessment(
            assessment_id=assessment_id,
            organization=organization,
        )
    )

    update_assessment_status(
        assessment_id,
        "ANALYZING_EVIDENCE",
    )

    evidence_result = (
        analyze_assessment_evidence(
            assessment_id=assessment_id,
            organization=organization,
        )
    )

    update_assessment_status(
        assessment_id,
        "GENERATING_FINDINGS",
    )

    findings_result = (
        generate_findings(
            assessment_id
        )
    )

    website = get_primary_website(
        assessment_id
    )

    website_root = (
        extract_website_root(
            website
        )
    )

    update_assessment_status(
        assessment_id,
        "DISCOVERING_AUTHORITATIVE_REFERENCES",
    )

    authoritative_result = (
        discover_authoritative_references(
            assessment_id=assessment_id,
            organization=organization,
            website_root=website_root,
        )
    )

    update_assessment_status(
        assessment_id,
        "LOCATING",
    )

    location_result = (
        discover_public_location(
            organization=organization,
            primary_website=website,
        )
    )

    update_assessment_status(
        assessment_id,
        "FINDINGS_READY",
    )

    return {
        "discovery": (
            discovery_result
        ),

        "correlation": (
            correlation_result
        ),

        "evidence": (
            evidence_result
        ),

        "findings": (
            findings_result
        ),

        "website": (
            website
        ),

        "website_root": (
            website_root
        ),

        "authoritative": (
            authoritative_result
        ),

        "location": (
            location_result
        ),
    }
