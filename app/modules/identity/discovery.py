import re
import unicodedata
from urllib.parse import unquote, urlparse

from ddgs import DDGS
import tldextract

from app.database.db import (
    add_evidence,
    upsert_asset,
    upsert_authoritative_reference,
    upsert_public_account,
)


CONNECTOR_WORDS = {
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
}


ORGANIZATION_TYPE_WORDS = {
    "university",
    "college",
    "school",
    "institute",
    "academy",
    "company",
    "corporation",
    "corp",
    "inc",
    "ltd",
    "limited",
    "group",
    "hospital",
    "ministry",
    "department",
}


GENERIC_PAGE_WORDS = {
    "official",
    "website",
    "site",
    "home",
    "homepage",
    "about",
    "contact",
    "contacts",
    "news",
    "page",
    "portal",
    "welcome",
    "ranking",
    "rankings",
    "admission",
    "admissions",
    "overview",
    "profile",
    "information",
    "info",
    "international",
    "world",
}


CONFIDENCE_STOP_WORDS = (
    CONNECTOR_WORDS
    | ORGANIZATION_TYPE_WORDS
    | {
        "company",
        "corporation",
        "group",
    }
)


SOCIAL_PLATFORM_DOMAINS = {
    "facebook.com": "Facebook",
    "instagram.com": "Instagram",
    "tiktok.com": "TikTok",
    "x.com": "X",
    "twitter.com": "X",
    "linkedin.com": "LinkedIn",
    "youtube.com": "YouTube",
    "github.com": "GitHub",
    "gitlab.com": "GitLab",
}


GOVERNMENT_DOMAIN_LABELS = {
    "gov",
    "govt",
    "government",
}


GENERIC_ACCOUNT_SEGMENTS = {
    "about",
    "accounts",
    "channel",
    "channels",
    "direct",
    "events",
    "explore",
    "feed",
    "groups",
    "hashtag",
    "help",
    "home",
    "intent",
    "login",
    "p",
    "pages",
    "photo",
    "photos",
    "posts",
    "reel",
    "reels",
    "search",
    "share",
    "sharer",
    "shorts",
    "stories",
    "story.php",
    "tv",
    "watch",
}


DOMAIN_PATTERN = re.compile(
    r"(?<![@\w-])"
    r"((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z]{2,24})",
    flags=re.IGNORECASE,
)


SEARCH_BACKENDS = (
    "yahoo",
    "brave",
    "duckduckgo",
)


SEARCH_TIMEOUT_SECONDS = 6
SEARCH_MAX_RESULTS = 6

# The two strongest identity queries receive backend
# fallback coverage. Lower-priority enrichment queries
# use the primary backend only to avoid unnecessary
# timeout chains.
PRIMARY_FALLBACK_QUERY_COUNT = 2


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
        category = (
            unicodedata.category(
                character
            )
        )

        if (
            category.startswith("L")
            or category.startswith("N")
        ):
            cleaned.append(
                character
            )

        else:
            cleaned.append(" ")

    return " ".join(
        "".join(
            cleaned
        ).split()
    )


def tokenize(text):
    normalized = normalize_text(
        text
    )

    return re.findall(
        r"[^\W_]+",
        normalized,
        flags=re.UNICODE,
    )


def normalize_tokens(text):
    words = tokenize(
        text
    )

    return [
        word
        for word in words
        if (
            len(word) >= 3
            and word
            not in CONFIDENCE_STOP_WORDS
        )
    ]


def organization_core_tokens(
    organization,
):
    return [
        token
        for token in tokenize(
            organization
        )
        if token
        not in CONNECTOR_WORDS
    ]


def build_acronyms(
    organization,
):
    all_tokens = tokenize(
        organization
    )

    core_tokens = [
        token
        for token in all_tokens
        if token
        not in CONNECTOR_WORDS
    ]

    acronyms = set()

    if len(all_tokens) >= 2:
        acronym = "".join(
            token[0]
            for token in all_tokens
            if token
        )

        if len(acronym) >= 3:
            acronyms.add(
                acronym
            )

    if len(core_tokens) >= 2:
        acronym = "".join(
            token[0]
            for token in core_tokens
            if token
        )

        if len(acronym) >= 3:
            acronyms.add(
                acronym
            )

    return acronyms


def extract_domain(url):
    try:
        parsed = urlparse(
            url
        )

        if parsed.scheme not in {
            "http",
            "https",
        }:
            return None

        domain = (
            parsed.netloc
            .lower()
            .strip()
        )

        if "@" in domain:
            domain = (
                domain.rsplit(
                    "@",
                    1,
                )[-1]
            )

        if ":" in domain:
            domain = (
                domain.split(
                    ":",
                    1,
                )[0]
            )

        if domain.startswith(
            "www."
        ):
            domain = domain[4:]

        if not domain:
            return None

        return domain

    except ValueError:
        return None


def extract_url_path_text(
    url,
):
    try:
        parsed = urlparse(
            url
        )

        path = unquote(
            parsed.path
            or ""
        )

        return normalize_text(
            path
        )

    except ValueError:
        return ""


def compact_domain(
    domain,
):
    return re.sub(
        r"[^a-z0-9]",
        "",
        (
            domain
            or ""
        ).lower(),
    )


def contains_contiguous_tokens(
    candidate_tokens,
    target_tokens,
):
    if not target_tokens:
        return False

    if (
        len(candidate_tokens)
        < len(target_tokens)
    ):
        return False

    target_length = len(
        target_tokens
    )

    for index in range(
        len(candidate_tokens)
        - target_length
        + 1
    ):
        window = (
            candidate_tokens[
                index:
                index
                + target_length
            ]
        )

        if window == target_tokens:
            return True

    return False


def remove_generic_page_words(
    tokens,
):
    return [
        token
        for token in tokens
        if (
            token
            not in GENERIC_PAGE_WORDS
            and token
            not in CONNECTOR_WORDS
        )
    ]


def domain_identity_signal(
    organization,
    domain,
):
    domain_value = compact_domain(
        domain
    )

    if not domain_value:
        return {
            "strong": False,
            "score": 0,
            "reason": None,
        }

    organization_tokens = tokenize(
        organization
    )

    organization_compact = "".join(
        organization_tokens
    )

    if (
        len(organization_compact) >= 6
        and organization_compact
        in domain_value
    ):
        return {
            "strong": True,
            "score": 50,
            "reason": (
                "The domain contains a compact "
                "form of the organization name."
            ),
        }

    for acronym in build_acronyms(
        organization
    ):
        if acronym in domain_value:
            return {
                "strong": True,
                "score": 50,
                "reason": (
                    "The domain contains an "
                    "organization-name acronym."
                ),
            }

    distinctive_tokens = (
        normalize_tokens(
            organization
        )
    )

    domain_matches = [
        token
        for token
        in distinctive_tokens
        if token in domain_value
    ]

    if (
        len(distinctive_tokens) >= 2
        and len(domain_matches)
        == len(distinctive_tokens)
    ):
        return {
            "strong": True,
            "score": 45,
            "reason": (
                "Multiple distinctive organization "
                "tokens appear in the domain."
            ),
        }

    if domain_matches:
        return {
            "strong": False,
            "score": 15,
            "reason": (
                "A distinctive organization token "
                "appears in the domain."
            ),
        }

    return {
        "strong": False,
        "score": 0,
        "reason": None,
    }


def detect_conflicting_identity(
    organization,
    title,
    url,
):
    target_tokens = (
        organization_core_tokens(
            organization
        )
    )

    if not target_tokens:
        return False, None

    normalized_organization = (
        normalize_text(
            organization
        )
    )

    normalized_title = normalize_text(
        title
    )

    path_text = (
        extract_url_path_text(
            url
        )
    )

    if (
        normalized_organization
        and normalized_organization
        in normalized_title
    ):
        return False, None

    if (
        normalized_organization
        and normalized_organization
        in path_text
    ):
        return False, None

    candidate_sources = [
        (
            "title",
            remove_generic_page_words(
                tokenize(
                    normalized_title
                )
            ),
        ),
        (
            "URL path",
            remove_generic_page_words(
                tokenize(
                    path_text
                )
            ),
        ),
    ]

    target_set = set(
        target_tokens
    )

    for (
        source_name,
        candidate_tokens,
    ) in candidate_sources:
        if not candidate_tokens:
            continue

        candidate_set = set(
            candidate_tokens
        )

        target_overlap = (
            target_set
            & candidate_set
        )

        if (
            not target_overlap
            or not (
                target_set
                <= candidate_set
            )
        ):
            continue

        extra_tokens = [
            token
            for token
            in candidate_tokens
            if (
                token
                not in target_set
                and token
                not in GENERIC_PAGE_WORDS
            )
        ]

        has_org_type = any(
            token
            in ORGANIZATION_TYPE_WORDS
            for token
            in candidate_tokens
        )

        if (
            has_org_type
            and extra_tokens
        ):
            return (
                True,
                (
                    f"The {source_name} appears to "
                    "name a different organization. "
                    "Extra identity tokens: "
                    + ", ".join(
                        sorted(
                            set(
                                extra_tokens
                            )
                        )
                    )
                    + "."
                ),
            )

    return False, None


def assess_result_relevance(
    organization,
    title,
    body,
    url,
    domain,
):
    normalized_organization = (
        normalize_text(
            organization
        )
    )

    normalized_title = normalize_text(
        title
    )

    normalized_body = normalize_text(
        body
    )

    path_text = (
        extract_url_path_text(
            url
        )
    )

    target_core = (
        organization_core_tokens(
            organization
        )
    )

    title_core = (
        remove_generic_page_words(
            tokenize(
                normalized_title
            )
        )
    )

    path_core = (
        remove_generic_page_words(
            tokenize(
                path_text
            )
        )
    )

    score = 0
    reasons = []

    exact_title = (
        bool(
            normalized_organization
        )
        and normalized_organization
        in normalized_title
    )

    exact_body = (
        bool(
            normalized_organization
        )
        and normalized_organization
        in normalized_body
    )

    exact_path = (
        bool(
            normalized_organization
        )
        and normalized_organization
        in path_text
    )

    if exact_title:
        score += 60

        reasons.append(
            "Exact organization name appears "
            "in the search-result title."
        )

    if exact_path:
        score += 45

        reasons.append(
            "Exact organization name appears "
            "in the result URL path."
        )

    if exact_body:
        score += 25

        reasons.append(
            "Exact organization name appears "
            "in the public search snippet."
        )

    if (
        target_core
        and title_core
        and set(
            title_core
        )
        == set(
            target_core
        )
    ):
        score += 50

        reasons.append(
            "Search-result title contains the "
            "same core organization identity "
            "tokens."
        )

    elif contains_contiguous_tokens(
        title_core,
        target_core,
    ):
        score += 40

        reasons.append(
            "Organization core identity appears "
            "as a contiguous title phrase."
        )

    if (
        target_core
        and path_core
        and set(
            path_core
        )
        == set(
            target_core
        )
    ):
        score += 40

        reasons.append(
            "URL path contains the same core "
            "organization identity tokens."
        )

    domain_signal = (
        domain_identity_signal(
            organization,
            domain,
        )
    )

    score += domain_signal[
        "score"
    ]

    if domain_signal[
        "reason"
    ]:
        reasons.append(
            domain_signal[
                "reason"
            ]
        )

    conflict, conflict_reason = (
        detect_conflicting_identity(
            organization=organization,
            title=title,
            url=url,
        )
    )

    if (
        conflict
        and not exact_title
        and not domain_signal[
            "strong"
        ]
    ):
        return {
            "accepted": False,
            "score": min(
                score,
                100,
            ),
            "reason": (
                conflict_reason
                or (
                    "The result appears to refer "
                    "to a different organization."
                )
            ),
        }

    score = min(
        score,
        100,
    )

    accepted = (
        exact_title
        or (
            domain_signal[
                "strong"
            ]
            and score >= 50
        )
        or score >= 55
    )

    if not accepted:
        reasons.append(
            "The result did not contain enough "
            "independent organization identity "
            "signals."
        )

    return {
        "accepted": accepted,
        "score": score,
        "reason": " ".join(
            reasons
        ),
    }


def calculate_confidence(
    organization,
    title,
    body,
    domain,
):
    organization_lower = (
        normalize_text(
            organization
        )
    )

    title_lower = normalize_text(
        title
    )

    body_lower = normalize_text(
        body
    )

    domain_lower = (
        domain
        or ""
    ).lower()

    tokens = normalize_tokens(
        organization
    )

    score = 20

    if (
        organization_lower
        and organization_lower
        in title_lower
    ):
        score += 25

    if (
        organization_lower
        and organization_lower
        in body_lower
    ):
        score += 10

    if tokens:
        title_matches = sum(
            1
            for token in tokens
            if token in title_lower
        )

        body_matches = sum(
            1
            for token in tokens
            if token in body_lower
        )

        domain_matches = sum(
            1
            for token in tokens
            if token in domain_lower
        )

        score += int(
            20
            * title_matches
            / len(tokens)
        )

        score += int(
            10
            * body_matches
            / len(tokens)
        )

        score += min(
            20,
            domain_matches * 10,
        )

    domain_signal = (
        domain_identity_signal(
            organization,
            domain,
        )
    )

    if domain_signal[
        "strong"
    ]:
        score += 15

    # Search-result confidence represents
    # candidate relevance only.
    # It does not prove ownership.
    return min(
        score,
        85,
    )


def confidence_status(
    confidence,
):
    if confidence >= 60:
        return "PROBABLE"

    return "UNVERIFIED"


def registrable_root(
    domain,
):
    extracted = (
        tldextract.extract(
            domain
        )
    )

    return (
        extracted.top_domain_under_public_suffix
        or domain
    ).lower()


def canonicalize_url(
    url,
):
    try:
        parsed = urlparse(
            url
        )

    except ValueError:
        return None

    if parsed.scheme not in {
        "http",
        "https",
    }:
        return None

    hostname = (
        parsed.hostname
        or ""
    ).lower()

    if not hostname:
        return None

    path = (
        parsed.path
        or "/"
    )

    return parsed._replace(
        scheme="https",
        netloc=hostname,
        path=path,
        params="",
        query="",
        fragment="",
    ).geturl()


def is_government_domain(
    domain,
):
    root = registrable_root(
        domain
    )

    labels = {
        label
        for label
        in root.split(".")
        if label
    }

    return bool(
        labels
        & GOVERNMENT_DOMAIN_LABELS
    )


def build_search_queries(
    organization,
):
    organization = (
        organization
        or ""
    ).strip()

    queries = [
        (
            f'"{organization}" '
            "official website"
        ),
        f'"{organization}"',
        (
            f'"{organization}" '
            "official registry"
        ),
        (
            f'"{organization}" '
            "government"
        ),
    ]

    organization_words = set(
        tokenize(
            organization
        )
    )

    university_words = {
        "university",
        "college",
        "جامعة",
        "الجامعة",
        "جامعه",
        "الجامعه",
        "كلية",
        "الكلية",
        "كليه",
        "الكليه",
    }

    if (
        organization_words
        & university_words
    ):
        queries.extend(
            [
                (
                    f'"{organization}" '
                    '"ministry of higher education"'
                ),
                (
                    f'"{organization}" '
                    '"وزارة التعليم العالي"'
                ),
            ]
        )

    output = []
    seen = set()

    for query in queries:
        key = (
            query
            .strip()
            .lower()
        )

        if (
            not key
            or key in seen
        ):
            continue

        seen.add(
            key
        )

        output.append(
            query
        )

    return output[:6]


def extract_linked_domain(
    title,
    body,
    source_domain,
):
    source_root = (
        registrable_root(
            source_domain
        )
    )

    text = (
        f"{title or ''} "
        f"{body or ''}"
    ).lower()

    candidates = []

    for match in (
        DOMAIN_PATTERN.findall(
            text
        )
    ):
        candidate = (
            match
            .lower()
            .strip(".")
        )

        candidate_root = (
            registrable_root(
                candidate
            )
        )

        if (
            not candidate_root
            or candidate_root
            == source_root
        ):
            continue

        if candidate_root in {
            "facebook.com",
            "instagram.com",
            "tiktok.com",
            "x.com",
            "twitter.com",
            "linkedin.com",
            "youtube.com",
        }:
            continue

        candidates.append(
            candidate_root
        )

    if not candidates:
        return None

    return candidates[0]


def clean_account_handle(
    value,
):
    value = (
        unquote(
            value
            or ""
        )
        .strip()
        .strip("/")
    )

    if value.startswith(
        "@"
    ):
        clean = value[1:]

    else:
        clean = value

    if (
        not clean
        or len(clean) > 100
    ):
        return None

    if not re.fullmatch(
        r"[A-Za-z0-9._-]+",
        clean,
    ):
        return None

    if (
        clean.lower()
        in GENERIC_ACCOUNT_SEGMENTS
    ):
        return None

    return value


def extract_public_account(
    url,
    domain,
):
    root = registrable_root(
        domain
    )

    platform = (
        SOCIAL_PLATFORM_DOMAINS.get(
            root
        )
    )

    if not platform:
        return None

    try:
        parsed = urlparse(
            url
        )

    except ValueError:
        return None

    raw_segments = [
        unquote(
            segment
        ).strip()
        for segment
        in (
            parsed.path
            or ""
        ).split("/")
        if segment.strip()
    ]

    if not raw_segments:
        return None

    handle = None
    account_segments = []

    if root in {
        "facebook.com",
        "instagram.com",
        "x.com",
        "twitter.com",
        "github.com",
        "gitlab.com",
    }:
        first = raw_segments[0]

        if (
            first.lower()
            in GENERIC_ACCOUNT_SEGMENTS
            or (
                root in {
                    "x.com",
                    "twitter.com",
                }
                and first.lower()
                == "i"
            )
        ):
            return None

        handle = (
            clean_account_handle(
                first
            )
        )

        if handle:
            account_segments = [
                handle
            ]

    elif root == "tiktok.com":
        first = raw_segments[0]

        if not first.startswith(
            "@"
        ):
            return None

        handle = (
            clean_account_handle(
                first
            )
        )

        if handle:
            account_segments = [
                handle
            ]

    elif root == "linkedin.com":
        if len(
            raw_segments
        ) < 2:
            return None

        prefix = (
            raw_segments[0]
            .lower()
        )

        if prefix not in {
            "company",
            "school",
        }:
            return None

        handle = (
            clean_account_handle(
                raw_segments[1]
            )
        )

        if handle:
            account_segments = [
                prefix,
                handle,
            ]

    elif root == "youtube.com":
        first = raw_segments[0]

        if first.startswith(
            "@"
        ):
            handle = (
                clean_account_handle(
                    first
                )
            )

            if handle:
                account_segments = [
                    handle
                ]

        elif (
            first.lower()
            in {
                "channel",
                "c",
                "user",
            }
            and len(
                raw_segments
            ) >= 2
        ):
            handle = (
                clean_account_handle(
                    raw_segments[1]
                )
            )

            if handle:
                account_segments = [
                    first.lower(),
                    handle,
                ]

    if (
        not handle
        or not account_segments
    ):
        return None

    account_path = (
        "/"
        + "/".join(
            account_segments
        )
        + "/"
    )

    canonical_host = {
        "facebook.com": (
            "www.facebook.com"
        ),
        "instagram.com": (
            "www.instagram.com"
        ),
        "tiktok.com": (
            "www.tiktok.com"
        ),
        "x.com": "x.com",
        "twitter.com": "x.com",
        "linkedin.com": (
            "www.linkedin.com"
        ),
        "youtube.com": (
            "www.youtube.com"
        ),
        "github.com": (
            "github.com"
        ),
        "gitlab.com": (
            "gitlab.com"
        ),
    }[
        root
    ]

    account_url = (
        "https://"
        + canonical_host
        + account_path
    )

    display_handle = (
        handle[1:]
        if handle.startswith(
            "@"
        )
        else handle
    )

    return {
        "platform": (
            platform
        ),
        "handle": (
            display_handle
        ),
        "path": (
            account_path
        ),
        "url": (
            account_url
        ),
    }


def public_account_confidence(
    relevance_score,
    result_confidence,
):
    score = max(
        int(
            relevance_score
            or 0
        ),
        int(
            result_confidence
            or 0
        ),
    )

    return min(
        max(
            score,
            50,
        ),
        85,
    )


def authoritative_reference_confidence(
    relevance_score,
):
    return min(
        max(
            int(
                relevance_score
                or 0
            ),
            65,
        ),
        95,
    )


def search_query_safely(
    query,
    allow_fallback=True,
):
    """
    Execute one public DDGS query using explicit backends.

    Yahoo is the primary backend in the current ARTEMIS
    environment. Brave and DuckDuckGo are passive
    fallbacks for the strongest identity queries.

    Startpage is intentionally excluded because repeated
    connection refusals and timeout delays were observed
    during testing.

    Empty result sets and individual provider failures
    must not terminate the complete assessment.
    """

    if allow_fallback:
        backends = SEARCH_BACKENDS

    else:
        backends = SEARCH_BACKENDS[:1]

    errors = []

    for backend in backends:
        try:
            results = DDGS(
                timeout=SEARCH_TIMEOUT_SECONDS,
            ).text(
                query=query,
                max_results=SEARCH_MAX_RESULTS,
                safesearch="moderate",
                backend=backend,
            )

            if results is None:
                continue

            results = list(
                results
            )

            if results:
                return (
                    results,
                    None,
                )

        except Exception as error:
            error_text = str(
                error
            )

            if (
                "no results found"
                in error_text.lower()
            ):
                continue

            errors.append(
                (
                    f"{backend}: "
                    f"{error_text}"
                )
            )

    if errors:
        return (
            [],
            " | ".join(
                errors
            ),
        )

    return (
        [],
        None,
    )


def discover_organization_identity(
    assessment_id,
    organization,
):
    queries = build_search_queries(
        organization
    )

    seen_urls = set()
    accepted_urls = set()

    seen_account_urls = set()
    seen_authoritative_urls = set()

    total_seen = 0
    accepted_count = 0
    rejected_count = 0
    duplicate_count = 0
    invalid_url_count = 0

    public_account_count = 0
    authoritative_reference_count = 0

    successful_queries = 0
    empty_queries = 0
    failed_queries = 0

    query_errors = []

    for query_index, query in enumerate(
        queries
    ):
        allow_fallback = (
            query_index
            < PRIMARY_FALLBACK_QUERY_COUNT
        )

        results, query_error = (
            search_query_safely(
                query,
                allow_fallback=allow_fallback,
            )
        )

        if query_error:
            failed_queries += 1

            query_errors.append(
                {
                    "query": (
                        query
                    ),
                    "error": (
                        query_error
                    ),
                }
            )

            continue

        if not results:
            empty_queries += 1
            continue

        successful_queries += 1

        for result in results:
            total_seen += 1

            if not isinstance(
                result,
                dict,
            ):
                invalid_url_count += 1
                continue

            url = (
                result.get(
                    "href"
                )
                or result.get(
                    "url"
                )
                or ""
            ).strip()

            if not url:
                invalid_url_count += 1
                continue

            canonical_result_url = (
                canonicalize_url(
                    url
                )
            )

            if not canonical_result_url:
                invalid_url_count += 1
                continue

            if (
                canonical_result_url
                in seen_urls
            ):
                duplicate_count += 1
                continue

            seen_urls.add(
                canonical_result_url
            )

            domain = extract_domain(
                canonical_result_url
            )

            if domain is None:
                invalid_url_count += 1
                continue

            title = (
                result.get(
                    "title"
                )
                or domain
            ).strip()

            body = (
                result.get(
                    "body"
                )
                or ""
            ).strip()

            relevance = (
                assess_result_relevance(
                    organization=organization,
                    title=title,
                    body=body,
                    url=(
                        canonical_result_url
                    ),
                    domain=domain,
                )
            )

            authoritative_domain = (
                is_government_domain(
                    domain
                )
            )

            if (
                not relevance[
                    "accepted"
                ]
                and authoritative_domain
            ):
                normalized_organization = (
                    normalize_text(
                        organization
                    )
                )

                authoritative_context = (
                    normalize_text(
                        (
                            f"{title} "
                            f"{body} "
                            f"{extract_url_path_text(canonical_result_url)}"
                        )
                    )
                )

                if (
                    normalized_organization
                    and normalized_organization
                    in authoritative_context
                ):
                    relevance = {
                        "accepted": (
                            True
                        ),

                        "score": max(
                            int(
                                relevance[
                                    "score"
                                ]
                            ),
                            65,
                        ),

                        "reason": (
                            "Exact organization name "
                            "appears in a government-domain "
                            "public result context. "
                            + relevance[
                                "reason"
                            ]
                        ),
                    }

            if not relevance[
                "accepted"
            ]:
                rejected_count += 1
                continue

            confidence = (
                calculate_confidence(
                    organization=organization,
                    title=title,
                    body=body,
                    domain=domain,
                )
            )

            verification_status = (
                confidence_status(
                    confidence
                )
            )

            asset_id = upsert_asset(
                assessment_id=(
                    assessment_id
                ),
                asset_type=(
                    "DOMAIN_CANDIDATE"
                ),
                value=domain,
                title=title,
                source_url=(
                    canonical_result_url
                ),
                confidence=confidence,
                verification_status=(
                    verification_status
                ),
            )

            reason = (
                "Public search result passed "
                "organization identity relevance "
                "filtering. "
                f"Observed domain: {domain}. "
                "Search Identity Relevance: "
                f"{relevance['score']}%. "
                "Ownership Status: NOT_ESTABLISHED. "
                "The relevance score measures how "
                "strongly this individual search "
                "result refers to the requested "
                "organization. It does not establish "
                "that the organization owns, controls, "
                "operates, or endorses the observed "
                "domain. Domain relationship and "
                "ownership require later correlation "
                "and independent supporting evidence. "
                f"Reason: "
                f"{relevance['reason']}"
            )

            add_evidence(
                assessment_id=(
                    assessment_id
                ),
                asset_id=(
                    asset_id
                ),
                source=(
                    "DDGS Public Search"
                ),
                source_url=(
                    canonical_result_url
                ),
                reason=(
                    reason
                ),
            )

            account = (
                extract_public_account(
                    url=(
                        canonical_result_url
                    ),
                    domain=(
                        domain
                    ),
                )
            )

            if account:
                account_confidence = (
                    public_account_confidence(
                        relevance_score=(
                            relevance[
                                "score"
                            ]
                        ),
                        result_confidence=(
                            confidence
                        ),
                    )
                )

                account_reason = (
                    "A public search result that "
                    "passed organization identity "
                    "relevance filtering points to "
                    f"a {account['platform']} "
                    "account path. "
                    "Relationship Status: "
                    "PUBLIC_ACCOUNT_CANDIDATE. "
                    "The account path is preserved "
                    "separately from the platform "
                    "domain. This does not by itself "
                    "establish organization ownership "
                    "or control of the account."
                )

                upsert_public_account(
                    assessment_id=(
                        assessment_id
                    ),
                    platform=(
                        account[
                            "platform"
                        ]
                    ),
                    handle=(
                        account[
                            "handle"
                        ]
                    ),
                    account_path=(
                        account[
                            "path"
                        ]
                    ),
                    account_url=(
                        account[
                            "url"
                        ]
                    ),
                    title=(
                        title
                    ),
                    source_url=(
                        canonical_result_url
                    ),
                    confidence=(
                        account_confidence
                    ),
                    verification_status=(
                        "PROBABLE"
                        if (
                            account_confidence
                            >= 60
                        )
                        else "UNVERIFIED"
                    ),
                    relationship_status=(
                        "PUBLIC_ACCOUNT_CANDIDATE"
                    ),
                    reason=(
                        account_reason
                    ),
                )

                if (
                    account[
                        "url"
                    ]
                    not in seen_account_urls
                ):
                    seen_account_urls.add(
                        account[
                            "url"
                        ]
                    )

                    public_account_count += 1

            if authoritative_domain:
                linked_domain = (
                    extract_linked_domain(
                        title=title,
                        body=body,
                        source_domain=(
                            domain
                        ),
                    )
                )

                reference_confidence = (
                    authoritative_reference_confidence(
                        relevance[
                            "score"
                        ]
                    )
                )

                reference_reason = (
                    "A government-domain public "
                    "search result passed organization "
                    "identity relevance filtering and "
                    "is stored as an authoritative "
                    "public reference. "
                    "This reference supports identity "
                    "correlation but does not by itself "
                    "prove ownership of any linked "
                    "domain or account."
                )

                if linked_domain:
                    reference_reason += (
                        " A separate domain was "
                        "observed in the public result "
                        "context and is retained as a "
                        "linked-domain hint: "
                        f"{linked_domain}."
                    )

                upsert_authoritative_reference(
                    assessment_id=(
                        assessment_id
                    ),
                    source_domain=(
                        registrable_root(
                            domain
                        )
                    ),
                    source_url=(
                        canonical_result_url
                    ),
                    title=(
                        title
                    ),
                    linked_domain=(
                        linked_domain
                    ),
                    confidence=(
                        reference_confidence
                    ),
                    relationship_status=(
                        "AUTHORITATIVE_REFERENCE"
                    ),
                    reason=(
                        reference_reason
                    ),
                )

                if (
                    canonical_result_url
                    not in seen_authoritative_urls
                ):
                    seen_authoritative_urls.add(
                        canonical_result_url
                    )

                    authoritative_reference_count += 1

            accepted_urls.add(
                canonical_result_url
            )

            accepted_count += 1

    return {
        "processed_results": (
            accepted_count
        ),

        "results_seen": (
            total_seen
        ),

        "accepted_results": (
            accepted_count
        ),

        "rejected_irrelevant": (
            rejected_count
        ),

        "duplicate_urls": (
            duplicate_count
        ),

        "invalid_urls": (
            invalid_url_count
        ),

        "unique_urls": len(
            seen_urls
        ),

        "accepted_unique_urls": len(
            accepted_urls
        ),

        "public_accounts": (
            public_account_count
        ),

        "authoritative_references": (
            authoritative_reference_count
        ),

        "queries": (
            queries
        ),

        "search_backends": (
            list(
                SEARCH_BACKENDS
            )
        ),

        "successful_queries": (
            successful_queries
        ),

        "empty_queries": (
            empty_queries
        ),

        "failed_queries": (
            failed_queries
        ),

        "query_errors": (
            query_errors
        ),
    }
