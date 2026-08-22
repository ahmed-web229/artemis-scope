import re
import unicodedata

import tldextract

from app.database.db import (
    get_assets,
    update_asset_correlation,
)


REFERENCE_DOMAINS = {
    "wikipedia.org",
    "timeshighereducation.com",
    "grokipedia.com",
}

AUTHORITATIVE_REFERENCE_DOMAINS = {
    "mohesr.gov.iq",
}

THIRD_PARTY_PLATFORMS = {
    "browserstack.com",
    "github.com",
    "gitlab.com",
    "linkedin.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "youtube.com",
    "medium.com",
}

PUBLIC_DIRECTORY_DOMAINS = {
    "schoolandcollegelistings.com",
    "findglocal.com",
    "zoominfo.com",
    "eduatlashub.com",
}

LATIN_STOP_WORDS = {
    "the",
    "and",
    "for",
    "of",
    "in",
    "at",
    "on",
    "to",
    "a",
    "an",
    "company",
    "corporation",
    "corp",
    "inc",
    "ltd",
    "limited",
    "university",
    "college",
    "school",
    "institute",
    "academy",
    "group",
    "hospital",
    "ministry",
    "department",
    "organization",
    "organisation",
    "uni",
}

ARABIC_STOP_WORDS = {
    "جامعة",
    "الجامعة",
    "جامعه",
    "الجامعه",
    "كلية",
    "الكلية",
    "كليه",
    "الكليه",
    "مدرسة",
    "المدرسة",
    "مدرسه",
    "المدرسه",
    "معهد",
    "المعهد",
    "اكاديمية",
    "أكاديمية",
    "الأكاديمية",
    "الاكاديمية",
    "اكاديمي",
    "أكاديمي",
    "شركة",
    "الشركة",
    "شركه",
    "الشركه",
    "مؤسسة",
    "المؤسسة",
    "مؤسسه",
    "المؤسسه",
    "مجموعة",
    "المجموعة",
    "مجموعه",
    "المجموعه",
    "مستشفى",
    "المستشفى",
    "وزارة",
    "الوزارة",
    "دائرة",
    "الدائرة",
    "قسم",
    "القسم",
}

STOP_WORDS = LATIN_STOP_WORDS | ARABIC_STOP_WORDS

ARABIC_CHAR_MAP = {
    "ا": "a",
    "أ": "a",
    "إ": "i",
    "آ": "a",
    "ٱ": "a",
    "ب": "b",
    "ت": "t",
    "ث": "th",
    "ج": "j",
    "ح": "h",
    "خ": "kh",
    "د": "d",
    "ذ": "dh",
    "ر": "r",
    "ز": "z",
    "س": "s",
    "ش": "sh",
    "ص": "s",
    "ض": "d",
    "ط": "t",
    "ظ": "z",
    "ع": "a",
    "غ": "gh",
    "ف": "f",
    "ق": "q",
    "ك": "k",
    "ل": "l",
    "م": "m",
    "ن": "n",
    "ه": "h",
    "ة": "h",
    "و": "w",
    "ؤ": "w",
    "ي": "i",
    "ى": "a",
    "ئ": "i",
    "ء": "",
}

ROMANIZATION_VOWELS = {
    "a",
    "e",
    "i",
    "o",
    "u",
}


def normalize_text(text):
    text = (
        text
        or ""
    ).strip().lower()

    text = unicodedata.normalize(
        "NFKC",
        text,
    )

    cleaned = []

    for character in text:
        category = unicodedata.category(
            character
        )

        if (
            category.startswith("L")
            or category.startswith("N")
        ):
            cleaned.append(
                character
            )

        else:
            cleaned.append(
                " "
            )

    return " ".join(
        "".join(
            cleaned
        ).split()
    )


def tokenize(text):
    return re.findall(
        r"[^\W_]+",
        normalize_text(
            text
        ),
        flags=re.UNICODE,
    )


def contains_arabic(text):
    for character in (
        text
        or ""
    ):
        if (
            "\u0600"
            <= character
            <= "\u06ff"
        ):
            return True

    return False


def transliterate_arabic(
    text,
):
    output = []

    normalized = unicodedata.normalize(
        "NFKC",
        text
        or "",
    )

    for character in normalized:
        if character == "ـ":
            continue

        category = unicodedata.category(
            character
        )

        if category == "Mn":
            continue

        if character in ARABIC_CHAR_MAP:
            output.append(
                ARABIC_CHAR_MAP[
                    character
                ]
            )

        elif (
            character.isascii()
            and character.isalnum()
        ):
            output.append(
                character.lower()
            )

        else:
            output.append(
                " "
            )

    return re.sub(
        r"[^a-z0-9]+",
        "",
        "".join(
            output
        ).lower(),
    )


def compact_ascii(
    text,
):
    return re.sub(
        r"[^a-z0-9]+",
        "",
        (
            text
            or ""
        ).lower(),
    )


def token_variants(
    token,
):
    normalized = (
        normalize_text(
            token
        )
        .replace(
            " ",
            "",
        )
    )

    variants = set()

    if normalized:
        variants.add(
            normalized
        )

    transliterated = (
        transliterate_arabic(
            normalized
        )
    )

    if transliterated:
        variants.add(
            transliterated
        )

    if (
        normalized.startswith(
            "ال"
        )
        and len(
            normalized
        ) > 2
    ):
        without_article = (
            normalized[2:]
        )

        variants.add(
            without_article
        )

        transliterated_without_article = (
            transliterate_arabic(
                without_article
            )
        )

        if transliterated_without_article:
            variants.add(
                transliterated_without_article
            )

    if (
        transliterated.startswith(
            "al"
        )
        and len(
            transliterated
        ) >= 5
    ):
        variants.add(
            transliterated[2:]
        )

    return {
        variant
        for variant in variants
        if len(
            variant
        ) >= 3
    }


def organization_identity_groups(
    organization,
):
    groups = []

    for token in tokenize(
        organization
    ):
        if token in STOP_WORDS:
            continue

        variants = token_variants(
            token
        )

        if variants:
            groups.append(
                variants
            )

    return groups


def organization_tokens(
    organization,
):
    """
    Compatibility helper.

    Returns the flattened identity forms used
    by the multilingual correlation engine.
    """

    flattened = set()

    for group in organization_identity_groups(
        organization
    ):
        flattened.update(
            group
        )

    return sorted(
        flattened
    )


def text_identity_forms(
    text,
):
    forms = set()

    for token in tokenize(
        text
    ):
        forms.update(
            token_variants(
                token
            )
        )

    return forms


def ascii_variants(
    variants,
):
    output = set()

    for variant in variants:
        compact = compact_ascii(
            variant
        )

        if len(
            compact
        ) >= 3:
            output.add(
                compact
            )

    return output


def match_groups_in_domain(
    groups,
    domain_component,
):
    domain_compact = compact_ascii(
        domain_component
    )

    matched = []

    for group in groups:
        variants = ascii_variants(
            group
        )

        if any(
            variant in domain_compact
            for variant in variants
        ):
            matched.append(
                group
            )

    return matched


def single_vowel_edit_match(
    left,
    right,
):
    """
    Conservatively bridge common Arabic-to-Latin
    romanization differences.

    Examples:
        zin  -> zain
        nji  -> naji

    Only one inserted/deleted vowel or one vowel
    substitution is accepted. This intentionally
    avoids broad phonetic matching.
    """

    left = compact_ascii(
        left
    )

    right = compact_ascii(
        right
    )

    if (
        len(
            left
        ) < 3
        or len(
            right
        ) < 3
    ):
        return False

    if left == right:
        return True

    if abs(
        len(
            left
        )
        - len(
            right
        )
    ) > 1:
        return False

    if len(
        left
    ) == len(
        right
    ):
        differences = [
            (
                left_character,
                right_character,
            )
            for (
                left_character,
                right_character,
            )
            in zip(
                left,
                right,
            )
            if (
                left_character
                != right_character
            )
        ]

        return (
            len(
                differences
            ) == 1
            and differences[0][0]
            in ROMANIZATION_VOWELS
            and differences[0][1]
            in ROMANIZATION_VOWELS
        )

    if len(
        left
    ) > len(
        right
    ):
        longer = left
        shorter = right

    else:
        longer = right
        shorter = left

    for (
        index,
        character,
    ) in enumerate(
        longer
    ):
        if (
            character
            not in ROMANIZATION_VOWELS
        ):
            continue

        candidate = (
            longer[:index]
            + longer[
                index + 1:
            ]
        )

        if candidate == shorter:
            return True

    return False


def match_groups_in_domain_relaxed(
    groups,
    domain_component,
):
    """
    Return identity groups whose Latin variants are
    a conservative one-vowel romanization away from
    the complete registrable domain label.

    This is deliberately stricter than substring
    matching and is only used together with strong
    page-title identity evidence.
    """

    domain_compact = compact_ascii(
        domain_component
    )

    if len(
        domain_compact
    ) < 3:
        return []

    matched = []

    for group in groups:
        variants = ascii_variants(
            group
        )

        if any(
            single_vowel_edit_match(
                variant,
                domain_compact,
            )
            for variant in variants
        ):
            matched.append(
                group
            )

    return matched


def match_groups_in_text(
    groups,
    text,
):
    forms = text_identity_forms(
        text
    )

    matched = []

    for group in groups:
        if group & forms:
            matched.append(
                group
            )

    return matched


def extract_domain_parts(
    hostname,
):
    extracted = tldextract.extract(
        hostname
    )

    root_domain = (
        extracted.top_domain_under_public_suffix
        or hostname
    )

    return {
        "subdomain": (
            extracted.subdomain.lower()
        ),
        "domain": (
            extracted.domain.lower()
        ),
        "suffix": (
            extracted.suffix.lower()
        ),
        "root_domain": (
            root_domain.lower()
        ),
    }


def is_government_reference(
    root_domain,
):
    labels = (
        root_domain
        .lower()
        .split(".")
    )

    return (
        "gov"
        in labels
    )


def is_education_domain(
    root_domain,
):
    domain = (
        root_domain
        or ""
    ).lower()

    labels = domain.split(
        "."
    )

    return (
        "edu" in labels
        or "ac" in labels
    )


def matched_group_count(
    matched_groups,
):
    return len(
        matched_groups
    )


def correlate_asset(
    organization,
    asset,
):
    hostname = (
        asset[
            "value"
        ]
        or ""
    ).lower()

    title = (
        asset[
            "title"
        ]
        or ""
    )

    current_confidence = int(
        asset[
            "confidence"
        ]
        or 0
    )

    parts = extract_domain_parts(
        hostname
    )

    root_domain = parts[
        "root_domain"
    ]

    subdomain = parts[
        "subdomain"
    ]

    domain_name = parts[
        "domain"
    ]

    identity_groups = (
        organization_identity_groups(
            organization
        )
    )

    matched_root_groups = (
        match_groups_in_domain(
            identity_groups,
            domain_name,
        )
    )

    relaxed_root_groups = (
        match_groups_in_domain_relaxed(
            identity_groups,
            domain_name,
        )
    )

    matched_subdomain_groups = (
        match_groups_in_domain(
            identity_groups,
            subdomain,
        )
    )

    matched_title_groups = (
        match_groups_in_text(
            identity_groups,
            title,
        )
    )

    normalized_organization = (
        normalize_text(
            organization
        )
    )

    normalized_title = (
        normalize_text(
            title
        )
    )

    exact_title_identity = (
        bool(
            normalized_organization
        )
        and normalized_organization
        in normalized_title
    )

    full_title_identity = (
        bool(
            identity_groups
        )
        and len(
            matched_title_groups
        )
        == len(
            identity_groups
        )
    )

    classification = (
        "UNVERIFIED"
    )

    confidence = (
        current_confidence
    )

    reasons = []

    if (
        root_domain
        in AUTHORITATIVE_REFERENCE_DOMAINS
    ):
        classification = (
            "REFERENCE_SOURCE"
        )

        confidence = min(
            confidence,
            25,
        )

        reasons.append(
            "Known authoritative public "
            "reference source."
        )

    elif is_government_reference(
        root_domain
    ):
        classification = (
            "REFERENCE_SOURCE"
        )

        confidence = min(
            confidence,
            25,
        )

        reasons.append(
            "Result belongs to a public "
            "government reference domain."
        )

    elif (
        root_domain
        in REFERENCE_DOMAINS
    ):
        classification = (
            "REFERENCE_SOURCE"
        )

        confidence = min(
            confidence,
            20,
        )

        reasons.append(
            "Known public reference or "
            "information source."
        )

    elif (
        root_domain
        in PUBLIC_DIRECTORY_DOMAINS
    ):
        classification = (
            "PUBLIC_MENTION"
        )

        confidence = min(
            confidence,
            30,
        )

        reasons.append(
            "Result belongs to a known "
            "public directory or external "
            "listing service."
        )

        if matched_title_groups:
            reasons.append(
                "Organization identity appears "
                "in the listing context."
            )

    elif (
        root_domain
        in THIRD_PARTY_PLATFORMS
    ):
        if matched_subdomain_groups:
            classification = (
                "THIRD_PARTY_SERVICE"
            )

            confidence = min(
                confidence,
                30,
            )

            reasons.append(
                "Organization identity appears "
                "in a subdomain hosted on a "
                "known third-party platform."
            )

        else:
            classification = (
                "PUBLIC_MENTION"
            )

            confidence = min(
                confidence,
                25,
            )

            reasons.append(
                "Result belongs to a known "
                "third-party or social "
                "platform."
            )

            if matched_title_groups:
                reasons.append(
                    "Organization identity is "
                    "present in the public "
                    "page context."
                )

    elif matched_root_groups:
        classification = (
            "ORGANIZATION_CANDIDATE"
        )

        token_ratio = (
            matched_group_count(
                matched_root_groups
            )
            / max(
                len(
                    identity_groups
                ),
                1,
            )
        )

        candidate_score = int(
            65
            + (
                token_ratio
                * 20
            )
        )

        if is_education_domain(
            root_domain
        ):
            candidate_score += 5

            reasons.append(
                "The candidate uses an "
                "education-oriented domain "
                "namespace. This supports "
                "context but does not prove "
                "ownership."
            )

        confidence = max(
            confidence,
            candidate_score,
        )

        confidence = min(
            confidence,
            90,
        )

        if contains_arabic(
            organization
        ):
            reasons.append(
                "A transliteration-aware "
                "organization identity match "
                "appears inside the "
                "registrable root domain."
            )

        else:
            reasons.append(
                "Organization identity token "
                "appears inside the "
                "registrable root domain."
            )

    elif (
        relaxed_root_groups
        and (
            exact_title_identity
            or full_title_identity
        )
    ):
        classification = (
            "ORGANIZATION_CANDIDATE"
        )

        token_ratio = (
            matched_group_count(
                relaxed_root_groups
            )
            / max(
                len(
                    identity_groups
                ),
                1,
            )
        )

        candidate_score = int(
            68
            + (
                token_ratio
                * 12
            )
        )

        confidence = max(
            confidence,
            candidate_score,
        )

        confidence = min(
            confidence,
            82,
        )

        reasons.append(
            "The registrable root domain is a "
            "conservative one-vowel romanization "
            "match for an organization identity "
            "token, and the public page title "
            "independently carries the requested "
            "organization identity."
        )

        reasons.append(
            "This multilingual correlation is "
            "candidate evidence only and does not "
            "by itself prove ownership or control."
        )

    elif matched_subdomain_groups:
        classification = (
            "THIRD_PARTY_SERVICE"
        )

        confidence = min(
            confidence,
            40,
        )

        reasons.append(
            "Organization identity appears "
            "only inside the subdomain while "
            "the registrable root domain "
            "differs."
        )

    elif matched_title_groups:
        classification = (
            "PUBLIC_MENTION"
        )

        confidence = min(
            confidence,
            45,
        )

        reasons.append(
            "Organization identity is present "
            "in page context but not in the "
            "registrable root domain."
        )

    else:
        classification = (
            "UNVERIFIED"
        )

        confidence = min(
            confidence,
            35,
        )

        reasons.append(
            "No strong ownership relationship "
            "was identified."
        )

    if (
        classification
        == "ORGANIZATION_CANDIDATE"
        and confidence >= 60
    ):
        verification_status = (
            "PROBABLE"
        )

    else:
        verification_status = (
            "UNVERIFIED"
        )

    return {
        "root_domain": (
            root_domain
        ),

        "classification": (
            classification
        ),

        "confidence": (
            confidence
        ),

        "verification_status": (
            verification_status
        ),

        "reason": " ".join(
            reasons
        ),
    }


def correlate_assessment(
    assessment_id,
    organization,
):
    assets = get_assets(
        assessment_id
    )

    counters = {
        "organization_candidates": 0,
        "third_party_services": 0,
        "public_mentions": 0,
        "reference_sources": 0,
        "unverified": 0,
    }

    for asset in assets:
        result = correlate_asset(
            organization=organization,
            asset=asset,
        )

        update_asset_correlation(
            asset_id=asset[
                "id"
            ],

            root_domain=result[
                "root_domain"
            ],

            classification=result[
                "classification"
            ],

            confidence=result[
                "confidence"
            ],

            verification_status=result[
                "verification_status"
            ],

            correlation_reason=result[
                "reason"
            ],
        )

        classification = result[
            "classification"
        ]

        if (
            classification
            == "ORGANIZATION_CANDIDATE"
        ):
            counters[
                "organization_candidates"
            ] += 1

        elif (
            classification
            == "THIRD_PARTY_SERVICE"
        ):
            counters[
                "third_party_services"
            ] += 1

        elif (
            classification
            == "PUBLIC_MENTION"
        ):
            counters[
                "public_mentions"
            ] += 1

        elif (
            classification
            == "REFERENCE_SOURCE"
        ):
            counters[
                "reference_sources"
            ] += 1

        else:
            counters[
                "unverified"
            ] += 1

    counters[
        "processed"
    ] = len(
        assets
    )

    return counters
