from datetime import datetime, timezone

from app.database.db import (
    clear_findings,
    get_assets,
    get_connection,
)


EVIDENCE_PRIORITY = {
    "STRONG": 4,
    "MODERATE": 3,
    "WEAK": 2,
    "NO_EVIDENCE": 1,
    "NOT_ANALYZED": 0,
}


def utc_now():
    return datetime.now(
        timezone.utc
    ).isoformat()


def calculate_finding_confidence(
    correlation,
    evidence,
):
    correlation = int(
        correlation or 0
    )

    evidence = int(
        evidence or 0
    )

    if evidence <= 0:
        return correlation

    return int(
        (
            correlation
            + evidence
        )
        / 2
    )


def choose_representative_asset(
    assets,
):
    if not assets:
        return None

    def asset_score(asset):
        evidence_level = (
            asset["evidence_level"]
            or "NOT_ANALYZED"
        )

        evidence_priority = (
            EVIDENCE_PRIORITY.get(
                evidence_level,
                0,
            )
        )

        correlation = int(
            asset["confidence"]
            or 0
        )

        evidence = int(
            asset["evidence_score"]
            or 0
        )

        combined = (
            correlation
            + evidence
        )

        exact_root_bonus = 0

        if (
            asset["root_domain"]
            and asset["value"]
            == asset["root_domain"]
        ):
            exact_root_bonus = 1

        return (
            evidence_priority,
            combined,
            exact_root_bonus,
        )

    return max(
        assets,
        key=asset_score,
    )


def group_organization_candidates(
    assets,
):
    groups = {}

    for asset in assets:
        if (
            asset["classification"]
            != "ORGANIZATION_CANDIDATE"
        ):
            continue

        root_domain = (
            asset["root_domain"]
            or asset["value"]
        )

        if root_domain not in groups:
            groups[root_domain] = []

        groups[root_domain].append(
            asset
        )

    return groups


def insert_finding(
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

        ON CONFLICT(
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


def generate_organization_findings(
    assessment_id,
    assets,
):
    generated = 0

    groups = (
        group_organization_candidates(
            assets
        )
    )

    for root_domain, group in groups.items():
        representative = (
            choose_representative_asset(
                group
            )
        )

        if representative is None:
            continue

        hosts = sorted(
            {
                asset["value"]
                for asset in group
            }
        )

        correlation = max(
            int(
                asset["confidence"]
                or 0
            )
            for asset in group
        )

        evidence = max(
            int(
                asset["evidence_score"]
                or 0
            )
            for asset in group
        )

        strongest_level = max(
            (
                asset["evidence_level"]
                or "NOT_ANALYZED"
                for asset in group
            ),
            key=lambda level: (
                EVIDENCE_PRIORITY.get(
                    level,
                    0,
                )
            ),
        )

        finding_confidence = (
            calculate_finding_confidence(
                correlation,
                evidence,
            )
        )

        hosts_text = ", ".join(
            hosts
        )

        if strongest_level == "STRONG":
            title = (
                "Strong organization identity "
                "association observed"
            )

            severity = "REVIEW"

            description = (
                f"The root domain {root_domain} "
                "shows a strong public identity "
                "association with the organization."
            )

            recommendation = (
                "Review the supporting evidence "
                "and independently confirm ownership "
                "and authorized scope before treating "
                "this root domain as a confirmed "
                "organization asset."
            )

        elif strongest_level == "MODERATE":
            title = (
                "Moderate organization identity "
                "association observed"
            )

            severity = "INFO"

            description = (
                f"The root domain {root_domain} "
                "shows a moderate public association "
                "with the organization."
            )

            recommendation = (
                "Collect additional independent "
                "ownership evidence before treating "
                "this root domain as a confirmed "
                "organization asset."
            )

        else:
            title = (
                "Unverified organization identity "
                "candidate observed"
            )

            severity = "INFO"

            description = (
                f"The root domain {root_domain} "
                "was observed as a possible "
                "organization-related asset, but "
                "supporting evidence is currently "
                "limited."
            )

            recommendation = (
                "Keep this root domain unverified "
                "until stronger independent ownership "
                "evidence becomes available."
            )

        evidence_summary = (
            f"Root domain: {root_domain}. "
            f"Observed related hosts: {hosts_text}. "
            f"Correlation: {correlation}%. "
            f"Evidence: {evidence}%. "
            f"Evidence level: {strongest_level}."
        )

        insert_finding(
            assessment_id=assessment_id,
            asset_id=representative["id"],
            finding_type=(
                "ORGANIZATION_IDENTITY_ASSOCIATION"
            ),
            title=title,
            severity=severity,
            confidence=finding_confidence,
            description=description,
            evidence_summary=evidence_summary,
            recommendation=recommendation,
        )

        generated += 1

    return generated


def generate_third_party_findings(
    assessment_id,
    assets,
):
    generated = 0

    seen_values = set()

    for asset in assets:
        if (
            asset["classification"]
            != "THIRD_PARTY_SERVICE"
        ):
            continue

        value = asset["value"]

        if value in seen_values:
            continue

        seen_values.add(
            value
        )

        confidence = int(
            asset["confidence"]
            or 0
        )

        description = (
            f"{value} appears publicly associated "
            "with the organization while being hosted "
            "on or represented through a third-party "
            "platform."
        )

        evidence_summary = (
            f"Observed asset: {value}. "
            f"Correlation confidence: "
            f"{confidence}%."
        )

        recommendation = (
            "Treat this as an organization-related "
            "third-party presence only. Do not assume "
            "ownership of the underlying hosting "
            "platform or unrelated infrastructure."
        )

        insert_finding(
            assessment_id=assessment_id,
            asset_id=asset["id"],
            finding_type=(
                "THIRD_PARTY_SERVICE_ASSOCIATION"
            ),
            title=(
                "Third-party service "
                "association observed"
            ),
            severity="INFO",
            confidence=confidence,
            description=description,
            evidence_summary=evidence_summary,
            recommendation=recommendation,
        )

        generated += 1

    return generated


def generate_findings(
    assessment_id,
):
    assets = get_assets(
        assessment_id
    )

    clear_findings(
        assessment_id
    )

    organization_findings = (
        generate_organization_findings(
            assessment_id=assessment_id,
            assets=assets,
        )
    )

    third_party_findings = (
        generate_third_party_findings(
            assessment_id=assessment_id,
            assets=assets,
        )
    )

    generated = (
        organization_findings
        + third_party_findings
    )

    return {
        "generated": generated,
        "organization_findings": (
            organization_findings
        ),
        "third_party_findings": (
            third_party_findings
        ),
    }
