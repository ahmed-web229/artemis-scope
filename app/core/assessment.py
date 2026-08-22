from datetime import datetime, timezone
from uuid import uuid4

from app.database.db import create_assessment_record


def create_assessment(organization, authorized):
    organization = organization.strip()

    if not organization:
        raise ValueError("Organization name is required.")

    if not authorized:
        raise ValueError(
            "Authorization confirmation is required before starting an assessment."
        )

    assessment_id = uuid4().hex[:12]

    created_at = datetime.now(timezone.utc).isoformat()

    status = "READY"

    create_assessment_record(
        assessment_id=assessment_id,
        organization=organization,
        authorized=authorized,
        status=status,
        created_at=created_at,
    )

    return assessment_id
