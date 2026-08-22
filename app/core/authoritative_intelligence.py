import re
import time
import unicodedata
from urllib.parse import (
    unquote,
    urljoin,
    urlparse,
)

import tldextract
from bs4 import BeautifulSoup
from ddgs import DDGS

from app.core.correlation import (
    compact_ascii,
    organization_identity_groups,
)

from app.core.evidence_analysis import (
    download_limited_html,
)

from app.database.db import (
    upsert_authoritative_reference,
)


# =========================================================
# SEARCH / PERFORMANCE CONFIGURATION
# =========================================================

MAX_QUERIES = 8
MAX_RESULTS_PER_QUERY = 6

MAX_AUTHORITATIVE_PAGES = 6
MAX_PAGES_PER_QUERY = 5


SEARCH_BACKENDS = (
    "yahoo",
    "brave",
    "duckduckgo",
)

SEARCH_TIMEOUT_SECONDS = 6

PRIMARY_FALLBACK_QUERY_COUNT = 3

SEARCH_QUERY_DELAY_SECONDS = 0.10
INITIAL_SEARCH_COOLDOWN_SECONDS = 0.20


# =========================================================
# EARLY STOP
# =========================================================

EARLY_STOP_MIN_REFERENCES = 3
EARLY_STOP_MIN_SOURCE_DOMAINS = 2


STRONG_REFERENCE_TYPES = {
    "OFFICIAL_DIRECTORY_REFERENCE",
    "OFFICIAL_REGISTRY_REFERENCE",
    "REGULATOR_REFERENCE",
}


# =========================================================
# COUNTRY SIGNALS
# =========================================================

ISO_ALPHA2 = {
    "ae",
    "af",
    "al",
    "am",
    "ao",
    "ar",
    "at",
    "au",
    "az",
    "ba",
    "bd",
    "be",
    "bf",
    "bg",
    "bh",
    "bi",
    "bj",
    "bn",
    "bo",
    "br",
    "bs",
    "bt",
    "bw",
    "by",
    "bz",
    "ca",
    "cd",
    "cf",
    "cg",
    "ch",
    "ci",
    "cl",
    "cm",
    "cn",
    "co",
    "cr",
    "cu",
    "cv",
    "cy",
    "cz",
    "de",
    "dj",
    "dk",
    "dm",
    "do",
    "dz",
    "ec",
    "ee",
    "eg",
    "er",
    "es",
    "et",
    "fi",
    "fj",
    "fm",
    "fr",
    "ga",
    "gb",
    "ge",
    "gh",
    "gm",
    "gn",
    "gq",
    "gr",
    "gt",
    "gw",
    "gy",
    "hn",
    "hr",
    "ht",
    "hu",
    "id",
    "ie",
    "il",
    "in",
    "iq",
    "ir",
    "is",
    "it",
    "jm",
    "jo",
    "jp",
    "ke",
    "kg",
    "kh",
    "ki",
    "km",
    "kn",
    "kp",
    "kr",
    "kw",
    "kz",
    "la",
    "lb",
    "lc",
    "li",
    "lk",
    "lr",
    "ls",
    "lt",
    "lu",
    "lv",
    "ly",
    "ma",
    "mc",
    "md",
    "me",
    "mg",
    "mh",
    "mk",
    "ml",
    "mm",
    "mn",
    "mr",
    "mt",
    "mu",
    "mv",
    "mw",
    "mx",
    "my",
    "mz",
    "na",
    "ne",
    "ng",
    "ni",
    "nl",
    "no",
    "np",
    "nr",
    "nz",
    "om",
    "pa",
    "pe",
    "pg",
    "ph",
    "pk",
    "pl",
    "pt",
    "pw",
    "py",
    "qa",
    "ro",
    "rs",
    "ru",
    "rw",
    "sa",
    "sb",
    "sc",
    "sd",
    "se",
    "sg",
    "si",
    "sk",
    "sl",
    "sm",
    "sn",
    "so",
    "sr",
    "ss",
    "st",
    "sv",
    "sy",
    "sz",
    "td",
    "tg",
    "th",
    "tj",
    "tl",
    "tm",
    "tn",
    "to",
    "tr",
    "tt",
    "tv",
    "tw",
    "tz",
    "ua",
    "ug",
    "us",
    "uy",
    "uz",
    "va",
    "vc",
    "ve",
    "vn",
    "vu",
    "ws",
    "ye",
    "za",
    "zm",
    "zw",
}


# =========================================================
# DOMAIN / IDENTITY CONSTANTS
# =========================================================

AUTHORITATIVE_DOMAIN_LABELS = {
    "gov",
    "govt",
    "government",
    "gouv",
    "gob",
}


IGNORED_EXTERNAL_ROOTS = {
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "linkedin.com",
    "youtube.com",
    "google.com",
    "goo.gl",
    "openstreetmap.org",
}


GENERIC_ORGANIZATION_WORDS = {
    "the",
    "and",
    "for",
    "of",
    "in",
    "at",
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

    "جامعة",
    "الجامعة",
    "جامعه",
    "الجامعه",
    "كلية",
    "الكلية",
    "كليه",
    "الكليه",
    "معهد",
    "المعهد",
}


COMMERCIAL_SUFFIX_HINTS = {
    "com",
    "biz",
}


DOMAIN_PATTERN = re.compile(
    r"(?<![@\w-])"
    r"((?:[a-z0-9](?:[a-z0-9-]{0,61}"
    r"[a-z0-9])?\.)+[a-z]{2,24})",
    flags=re.IGNORECASE,
)


DIRECTORY_TERMS = {
    "directory",
    "universities",
    "private universities",
    "private colleges",
    "institutions list",
    "list of universities",

    "الجامعات الأهلية",
    "الجامعات الاهلية",
    "الكليات الأهلية",
    "الكليات الاهلية",
    "قائمة الجامعات",
    "دليل الجامعات",
}


REGISTRY_TERMS = {
    "registry",
    "register",
    "licensed institutions",
    "licensed universities",
    "accredited institutions",

    "السجل",
    "المؤسسات المرخصة",
    "الجامعات المرخصة",
    "الجامعات المعترف بها",
}


REGULATOR_TERMS = {
    "ranking",
    "classification",
    "accreditation",
    "quality assurance",
    "assessment results",

    "التصنيف",
    "التصنيف العراقي",
    "نتائج التصنيف",
    "الاعتماد",
    "ضمان الجودة",
}


INSTITUTIONAL_MENTION_TERMS = {
    "delegation",
    "delegation visited",
    "official visit",
    "visited",
    "meeting",
    "met with",
    "cooperation",
    "collaboration",
    "memorandum",
    "agreement",

    "وفد",
    "زيارة",
    "زياره",
    "قام بزيارة",
    "قام بزياره",
    "اجتماع",
    "التقى",
    "لقاء",
    "تعاون",
    "التعاون",
    "اتفاقية",
    "اتفاقيه",
    "مذكرة",
    "مذكره",
}


NEWS_PATH_TERMS = {
    "/news/",
    "/news-",
    "/news_",
    "/article/",
    "/articles/",
    "/blog/",
    "/press/",
}


# =========================================================
# TEXT HELPERS
# =========================================================

def normalize_text(
    value,
):
    value = (
        value
        or ""
    ).strip().lower()

    value = unicodedata.normalize(
        "NFKC",
        value,
    )

    output = []

    for character in value:
        category = unicodedata.category(
            character
        )

        if (
            category.startswith("L")
            or category.startswith("N")
        ):
            output.append(
                character
            )

        else:
            output.append(
                " "
            )

    return " ".join(
        "".join(
            output
        ).split()
    )


def tokenize(
    value,
):
    return re.findall(
        r"[^\W_]+",
        normalize_text(
            value
        ),
        flags=re.UNICODE,
    )


def organization_tokens(
    organization,
):
    return [
        token
        for token in tokenize(
            organization
        )
        if (
            len(token) >= 2
            and token
            not in GENERIC_ORGANIZATION_WORDS
        )
    ]


def contains_arabic(
    value,
):
    return bool(
        re.search(
            r"[\u0600-\u06FF]",
            value or "",
        )
    )


# =========================================================
# DOMAIN HELPERS
# =========================================================

def registrable_root(
    domain,
):
    domain = (
        domain
        or ""
    ).strip().lower()

    if not domain:
        return None

    extracted = tldextract.extract(
        domain
    )

    return (
        extracted.top_domain_under_public_suffix
        or domain
    ).lower()


def has_known_public_suffix(
    domain,
):
    if not domain:
        return False

    extracted = tldextract.extract(
        domain
    )

    return bool(
        extracted.suffix
    )


def extract_domain(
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

    if hostname.startswith(
        "www."
    ):
        hostname = hostname[4:]

    return (
        hostname
        or None
    )


def canonical_url(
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

    return parsed._replace(
        scheme=parsed.scheme.lower(),
        netloc=hostname,
        path=parsed.path or "/",
        params="",
        fragment="",
    ).geturl()


def is_authoritative_domain(
    domain,
):
    domain = (
        domain
        or ""
    ).lower().strip(".")

    if not domain:
        return False

    labels = [
        label
        for label in domain.split(".")
        if label
    ]

    label_set = set(
        labels
    )

    if (
        label_set
        & AUTHORITATIVE_DOMAIN_LABELS
    ):
        return True

    if (
        "go" in label_set
        and labels
        and len(labels[-1]) == 2
    ):
        return True

    return False


# =========================================================
# COUNTRY SIGNAL
# =========================================================

def normalize_country_hostname(
    value,
):
    value = (
        value
        or ""
    ).strip().lower()

    if not value:
        return None

    if "://" in value:
        try:
            value = (
                urlparse(
                    value
                ).hostname
                or ""
            ).lower()

        except ValueError:
            return None

    value = value.strip(
        "."
    )

    if value.startswith(
        "www."
    ):
        value = value[4:]

    return (
        value
        or None
    )


def infer_country_signal(
    website_host,
):
    hostname = normalize_country_hostname(
        website_host
    )

    if not hostname:
        return {
            "country_code": None,
            "basis": None,
        }

    extracted = tldextract.extract(
        hostname
    )

    suffix = (
        extracted.suffix
        or ""
    ).lower()

    suffix_labels = [
        label
        for label in suffix.split(".")
        if label
    ]

    if suffix_labels:
        candidate = suffix_labels[-1]

        if (
            len(candidate) == 2
            and candidate in ISO_ALPHA2
        ):
            return {
                "country_code": candidate,
                "basis": "COUNTRY_CODE_TLD",
            }

    subdomain_labels = [
        label
        for label in (
            extracted.subdomain
            or ""
        ).lower().split(".")
        if (
            label
            and label != "www"
        )
    ]

    if subdomain_labels:
        nearest_root_label = (
            subdomain_labels[-1]
        )

        if (
            len(
                nearest_root_label
            ) == 2
            and nearest_root_label
            in ISO_ALPHA2
        ):
            return {
                "country_code": (
                    nearest_root_label
                ),
                "basis": (
                    "COUNTRY_SUBDOMAIN_HINT"
                ),
            }

    return {
        "country_code": None,
        "basis": None,
    }


def infer_country_code(
    website_root,
):
    return infer_country_signal(
        website_root
    )["country_code"]


def build_authority_site_domains(
    website_root,
):
    country_code = infer_country_code(
        website_root
    )

    if not country_code:
        return []

    return [
        f"gov.{country_code}",
        f"go.{country_code}",
        f"gob.{country_code}",
        f"gouv.{country_code}",
    ]


# =========================================================
# SECTOR SEARCH SIGNAL
# =========================================================

def commercial_domain_hint(
    website_host,
):
    """
    Detect whether the public website namespace supplies
    a weak commercial search-planning signal.

    This does NOT establish that the organization is
    legally a company or commercial entity.
    """

    hostname = normalize_country_hostname(
        website_host
    )

    if not hostname:
        return False

    extracted = tldextract.extract(
        hostname
    )

    suffix = (
        extracted.suffix
        or ""
    ).lower()

    labels = [
        label
        for label in suffix.split(".")
        if label
    ]

    return any(
        label
        in COMMERCIAL_SUFFIX_HINTS
        for label in labels
    )


def infer_sector_signal(
    organization,
    website_root=None,
):
    tokens = set(
        tokenize(
            organization
        )
    )

    if tokens & {
        "university",
        "college",
        "institute",
        "جامعة",
        "الجامعة",
        "جامعه",
        "الجامعه",
        "كلية",
        "الكلية",
        "كليه",
        "الكليه",
        "معهد",
        "المعهد",
    }:
        return {
            "sector": (
                "higher_education"
            ),
            "basis": (
                "ORGANIZATION_NAME"
            ),
            "strength": (
                "EXPLICIT"
            ),
        }

    if tokens & {
        "school",
        "مدرسة",
        "المدرسة",
        "مدرسه",
        "المدرسه",
    }:
        return {
            "sector": (
                "education"
            ),
            "basis": (
                "ORGANIZATION_NAME"
            ),
            "strength": (
                "EXPLICIT"
            ),
        }

    if tokens & {
        "hospital",
        "clinic",
        "مستشفى",
        "المستشفى",
        "عيادة",
        "العيادة",
        "عياده",
        "العياده",
    }:
        return {
            "sector": (
                "health"
            ),
            "basis": (
                "ORGANIZATION_NAME"
            ),
            "strength": (
                "EXPLICIT"
            ),
        }

    if tokens & {
        "company",
        "corporation",
        "corp",
        "شركة",
        "الشركة",
        "شركه",
        "الشركه",
    }:
        return {
            "sector": (
                "business"
            ),
            "basis": (
                "ORGANIZATION_NAME"
            ),
            "strength": (
                "EXPLICIT"
            ),
        }

    if commercial_domain_hint(
        website_root
    ):
        return {
            "sector": (
                "business"
            ),
            "basis": (
                "COMMERCIAL_DOMAIN_SEARCH_HINT"
            ),
            "strength": (
                "WEAK_HINT"
            ),
        }

    return {
        "sector": None,
        "basis": None,
        "strength": None,
    }


def detect_organization_sector(
    organization,
    website_root=None,
):
    """
    Compatibility helper.

    Returns only the inferred search sector. For evidence
    semantics use infer_sector_signal() so the caller can
    distinguish EXPLICIT from WEAK_HINT.
    """

    return infer_sector_signal(
        organization=organization,
        website_root=website_root,
    )["sector"]


def sector_authority_terms(
    organization,
    website_root=None,
):
    sector_signal = infer_sector_signal(
        organization=organization,
        website_root=website_root,
    )

    sector = sector_signal[
        "sector"
    ]

    if sector == "higher_education":
        terms = [
            "ministry of higher education",
            "وزارة التعليم العالي",
        ]

    elif sector == "education":
        terms = [
            "ministry of education",
            "وزارة التربية",
        ]

    elif sector == "health":
        terms = [
            "ministry of health",
            "وزارة الصحة",
        ]

    elif sector == "business":
        terms = [
            "company registry",
            "ministry of commerce",
            "وزارة التجارة",
        ]

    else:
        terms = []

    if contains_arabic(
        organization
    ):
        terms = sorted(
            terms,
            key=lambda value: (
                not contains_arabic(
                    value
                )
            ),
        )

    return terms


# =========================================================
# QUERY BUILDING
# =========================================================

def build_authoritative_queries(
    organization,
    website_root=None,
):
    organization = (
        organization
        or ""
    ).strip()

    authority_sites = (
        build_authority_site_domains(
            website_root
        )
    )

    primary_authority_site = (
        authority_sites[0]
        if authority_sites
        else None
    )

    sector_terms = (
        sector_authority_terms(
            organization=organization,
            website_root=website_root,
        )
    )

    queries = []

    # Strongest targeted queries first.
    if primary_authority_site:
        for term in sector_terms:
            queries.append(
                (
                    f"site:{primary_authority_site} "
                    f'"{organization}" '
                    f'"{term}"'
                )
            )

    # General identity search inside the primary public
    # authority namespace.
    if primary_authority_site:
        queries.append(
            (
                f"site:{primary_authority_site} "
                f'"{organization}"'
            )
        )

    # Search for public-authority pages that directly
    # reference the currently observed website host.
    if (
        primary_authority_site
        and website_root
    ):
        queries.append(
            (
                f"site:{primary_authority_site} "
                f'"{website_root}"'
            )
        )

    # Alternate government naming conventions.
    for site_domain in authority_sites[1:]:
        queries.append(
            (
                f"site:{site_domain} "
                f'"{organization}"'
            )
        )

    # Broader public search fallback.
    for term in sector_terms:
        queries.append(
            (
                f'"{organization}" '
                f'"{term}"'
            )
        )

    queries.extend(
        [
            f'"{organization}" government',
            f'"{organization}" ministry',
        ]
    )

    output = []
    seen = set()

    for query in queries:
        key = query.lower().strip()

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

    return output[
        :MAX_QUERIES
    ]


# =========================================================
# SEARCH BACKEND
# =========================================================

def search_query_safely(
    query,
    allow_fallback=True,
):
    if allow_fallback:
        backends = SEARCH_BACKENDS

    else:
        backends = SEARCH_BACKENDS[
            :1
        ]

    errors = []

    for backend in backends:
        try:
            results = DDGS(
                timeout=SEARCH_TIMEOUT_SECONDS,
            ).text(
                query=query,
                max_results=MAX_RESULTS_PER_QUERY,
                safesearch="moderate",
                backend=backend,
            )

            results = list(
                results
                or []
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

            lowered = (
                error_text.lower()
            )

            if (
                "no results found"
                in lowered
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


# =========================================================
# SEARCH RESULT HELPERS
# =========================================================

def result_url(
    result,
):
    if not isinstance(
        result,
        dict,
    ):
        return None

    return (
        result.get("href")
        or result.get("url")
        or None
    )


def result_title(
    result,
):
    if not isinstance(
        result,
        dict,
    ):
        return ""

    return (
        result.get("title")
        or ""
    ).strip()


def result_body(
    result,
):
    if not isinstance(
        result,
        dict,
    ):
        return ""

    return (
        result.get("body")
        or ""
    ).strip()


def url_path_text(
    url,
):
    try:
        parsed = urlparse(
            url
        )

    except ValueError:
        return ""

    return unquote(
        parsed.path
        or ""
    )


# =========================================================
# IDENTITY
# =========================================================

def identity_forms_for_domain(
    organization,
):
    forms = set()

    groups = (
        organization_identity_groups(
            organization
        )
    )

    for group in groups:
        for variant in group:
            compact = compact_ascii(
                variant
            )

            if len(compact) >= 3:
                forms.add(
                    compact
                )

    for token in organization_tokens(
        organization
    ):
        compact = compact_ascii(
            token
        )

        if len(compact) >= 3:
            forms.add(
                compact
            )

    return forms


def domain_identity_score(
    organization,
    domain,
):
    root = (
        registrable_root(
            domain
        )
        or ""
    )

    compact_domain = re.sub(
        r"[^a-z0-9]",
        "",
        root.lower(),
    )

    if not compact_domain:
        return 0

    for form in identity_forms_for_domain(
        organization
    ):
        if (
            len(form) >= 4
            and form in compact_domain
        ):
            return 100

    return 0


def page_identity_score(
    organization,
    text,
):
    normalized_org = normalize_text(
        organization
    )

    normalized_text = normalize_text(
        text
    )

    if (
        normalized_org
        and normalized_org
        in normalized_text
    ):
        return 100

    target_tokens = (
        organization_tokens(
            organization
        )
    )

    if not target_tokens:
        return 0

    text_tokens = set(
        tokenize(
            text
        )
    )

    matched = [
        token
        for token in target_tokens
        if token in text_tokens
    ]

    ratio = (
        len(matched)
        / len(target_tokens)
    )

    if ratio >= 1.0:
        return 85

    if ratio >= 0.75:
        return 70

    return 0


# =========================================================
# EXTERNAL DOMAIN CORRELATION
# =========================================================

def is_valid_external_domain(
    root,
    source_root,
):
    if not root:
        return False

    root = root.lower().strip()

    if not has_known_public_suffix(
        root
    ):
        return False

    if (
        source_root
        and root == source_root
    ):
        return False

    if root in IGNORED_EXTERNAL_ROOTS:
        return False

    if is_authoritative_domain(
        root
    ):
        return False

    return True


def extract_linked_domain_from_text(
    organization,
    text,
    source_domain,
    website_root=None,
):
    source_root = registrable_root(
        source_domain
    )

    website_registrable_root = (
        registrable_root(
            website_root
        )
        if website_root
        else None
    )

    candidates = []

    for match in DOMAIN_PATTERN.findall(
        (text or "").lower()
    ):
        candidate_root = (
            registrable_root(
                match
            )
        )

        if not is_valid_external_domain(
            candidate_root,
            source_root,
        ):
            continue

        if (
            website_registrable_root
            and candidate_root
            == website_registrable_root
        ):
            return candidate_root

        score = domain_identity_score(
            organization,
            candidate_root,
        )

        if score <= 0:
            continue

        candidates.append(
            (
                score,
                candidate_root,
            )
        )

    if not candidates:
        return None

    candidates.sort(
        reverse=True
    )

    return candidates[0][1]


def external_link_root(
    href,
    source_url,
):
    href = (
        href
        or ""
    ).strip()

    if not href:
        return None

    full_url = urljoin(
        source_url,
        href,
    )

    domain = extract_domain(
        full_url
    )

    if not domain:
        return None

    return registrable_root(
        domain
    )


def choose_linked_domain(
    organization,
    soup,
    source_url,
    website_root=None,
):
    source_domain = extract_domain(
        source_url
    )

    source_root = registrable_root(
        source_domain
    )

    website_registrable_root = (
        registrable_root(
            website_root
        )
        if website_root
        else None
    )

    normalized_org = normalize_text(
        organization
    )

    candidates = []

    for text_node in soup.find_all(
        string=True
    ):
        node_text = str(
            text_node
        )

        if (
            normalized_org
            not in normalize_text(
                node_text
            )
        ):
            continue

        container = text_node.parent

        for _ in range(5):
            if container is None:
                break

            container_text = (
                container.get_text(
                    " ",
                    strip=True,
                )
            )

            if (
                len(container_text)
                <= 3000
            ):
                for anchor in container.find_all(
                    "a",
                    href=True,
                ):
                    root = external_link_root(
                        anchor.get(
                            "href"
                        ),
                        source_url,
                    )

                    if not is_valid_external_domain(
                        root,
                        source_root,
                    ):
                        continue

                    if (
                        website_registrable_root
                        and root
                        == website_registrable_root
                    ):
                        return root

                    score = domain_identity_score(
                        organization,
                        root,
                    )

                    if score > 0:
                        candidates.append(
                            (
                                score,
                                root,
                            )
                        )

            container = container.parent

    if not candidates:
        for anchor in soup.find_all(
            "a",
            href=True,
        ):
            root = external_link_root(
                anchor.get(
                    "href"
                ),
                source_url,
            )

            if not is_valid_external_domain(
                root,
                source_root,
            ):
                continue

            if (
                website_registrable_root
                and root
                == website_registrable_root
            ):
                return root

            score = domain_identity_score(
                organization,
                root,
            )

            if score > 0:
                candidates.append(
                    (
                        score,
                        root,
                    )
                )

    if not candidates:
        return None

    candidates.sort(
        reverse=True
    )

    return candidates[0][1]


# =========================================================
# REFERENCE CLASSIFICATION
# =========================================================

def contains_any_term(
    text,
    terms,
):
    normalized = normalize_text(
        text
    )

    for term in terms:
        normalized_term = (
            normalize_text(
                term
            )
        )

        if (
            normalized_term
            and normalized_term
            in normalized
        ):
            return True

    return False


def extract_organization_local_context(
    soup,
    organization,
):
    normalized_org = normalize_text(
        organization
    )

    if not normalized_org:
        return ""

    contexts = []
    seen = set()

    for text_node in soup.find_all(
        string=True
    ):
        node_text = str(
            text_node
        )

        if (
            normalized_org
            not in normalize_text(
                node_text
            )
        ):
            continue

        element = text_node.parent
        chosen_text = ""

        for _ in range(5):
            if element is None:
                break

            candidate = (
                element.get_text(
                    " ",
                    strip=True,
                )
            )

            if (
                candidate
                and len(candidate)
                <= 1800
            ):
                chosen_text = candidate

            element = element.parent

        if not chosen_text:
            chosen_text = node_text

        key = normalize_text(
            chosen_text
        )

        if (
            not key
            or key in seen
        ):
            continue

        seen.add(
            key
        )

        contexts.append(
            chosen_text
        )

        if len(contexts) >= 3:
            break

    return " ".join(
        contexts
    )


def classify_reference_type(
    organization,
    source_url,
    title="",
    snippet="",
    local_context="",
    linked_domain=None,
    website_root=None,
):
    title = title or ""
    snippet = snippet or ""
    local_context = (
        local_context
        or ""
    )

    path = url_path_text(
        source_url
    )

    structural_context = " ".join(
        [
            title,
            path,
        ]
    )

    mention_context = " ".join(
        [
            title,
            snippet,
            local_context,
        ]
    )

    normalized_website = (
        registrable_root(
            website_root
        )
        if website_root
        else None
    )

    normalized_linked = (
        registrable_root(
            linked_domain
        )
        if linked_domain
        else None
    )

    if contains_any_term(
        structural_context,
        REGISTRY_TERMS,
    ):
        return (
            "OFFICIAL_REGISTRY_REFERENCE"
        )

    if contains_any_term(
        structural_context,
        REGULATOR_TERMS,
    ):
        return (
            "REGULATOR_REFERENCE"
        )

    if contains_any_term(
        structural_context,
        DIRECTORY_TERMS,
    ):
        return (
            "OFFICIAL_DIRECTORY_REFERENCE"
        )

    normalized_path = (
        path.lower()
    )

    if (
        "private_universit"
        in normalized_path
        or "universities"
        in normalized_path
        or "institutions"
        in normalized_path
    ):
        return (
            "OFFICIAL_DIRECTORY_REFERENCE"
        )

    if (
        normalized_website
        and normalized_linked
        == normalized_website
    ):
        return (
            "OFFICIAL_DIRECTORY_REFERENCE"
        )

    if contains_any_term(
        mention_context,
        INSTITUTIONAL_MENTION_TERMS,
    ):
        return (
            "OFFICIAL_INSTITUTIONAL_MENTION"
        )

    if any(
        term in normalized_path
        for term in NEWS_PATH_TERMS
    ):
        return (
            "OFFICIAL_NEWS_MENTION"
        )

    return (
        "AUTHORITATIVE_REFERENCE"
    )


def reference_type_description(
    reference_type,
):
    descriptions = {
        "OFFICIAL_DIRECTORY_REFERENCE": (
            "The authoritative source lists or "
            "associates the organization within "
            "an official public directory or "
            "institution listing."
        ),

        "OFFICIAL_REGISTRY_REFERENCE": (
            "The authoritative source references "
            "the organization in an official "
            "registry, licensing, or recognition "
            "context."
        ),

        "REGULATOR_REFERENCE": (
            "The authoritative source references "
            "the organization in a regulator, "
            "classification, accreditation, or "
            "assessment context."
        ),

        "OFFICIAL_INSTITUTIONAL_MENTION": (
            "The authoritative source documents "
            "an institutional interaction such as "
            "an official visit, delegation, meeting, "
            "cooperation activity, or agreement."
        ),

        "OFFICIAL_NEWS_MENTION": (
            "The authoritative source contains "
            "a public news or announcement "
            "mention of the organization."
        ),

        "AUTHORITATIVE_REFERENCE": (
            "The authoritative public source "
            "references the organization, but "
            "ARTEMIS did not assign a more "
            "specific subtype."
        ),
    }

    return descriptions.get(
        reference_type,
        descriptions[
            "AUTHORITATIVE_REFERENCE"
        ],
    )


# =========================================================
# RESULT PRIORITY
# =========================================================

def authoritative_result_priority(
    organization,
    result,
    website_root=None,
):
    url = result_url(
        result
    )

    if not url:
        return 0

    domain = extract_domain(
        url
    )

    if not (
        domain
        and is_authoritative_domain(
            domain
        )
    ):
        return 0

    title = result_title(
        result
    )

    body = result_body(
        result
    )

    path = url_path_text(
        url
    )

    search_context = " ".join(
        [
            title,
            body,
            path,
        ]
    )

    identity = page_identity_score(
        organization,
        search_context,
    )

    score = identity

    structural_context = " ".join(
        [
            title,
            path,
        ]
    )

    if contains_any_term(
        structural_context,
        DIRECTORY_TERMS,
    ):
        score += 40

    if contains_any_term(
        structural_context,
        REGISTRY_TERMS,
    ):
        score += 40

    if contains_any_term(
        structural_context,
        REGULATOR_TERMS,
    ):
        score += 40

    normalized_path = (
        path.lower()
    )

    if (
        "private_universit"
        in normalized_path
        or "universities"
        in normalized_path
        or "institutions"
        in normalized_path
    ):
        score += 30

    if website_root:
        normalized_root = (
            registrable_root(
                website_root
            )
        )

        combined = (
            search_context.lower()
        )

        if (
            normalized_root
            and normalized_root
            in combined
        ):
            score += 35

    return score


# =========================================================
# PAGE ANALYSIS
# =========================================================

def analyze_authoritative_page(
    organization,
    source_url,
    title="",
    snippet="",
    website_root=None,
):
    source_domain = extract_domain(
        source_url
    )

    if not (
        source_domain
        and is_authoritative_domain(
            source_domain
        )
    ):
        return None

    search_context = " ".join(
        [
            title or "",
            snippet or "",
            url_path_text(
                source_url
            ),
        ]
    )

    search_identity = page_identity_score(
        organization,
        search_context,
    )

    linked_domain = (
        extract_linked_domain_from_text(
            organization=organization,
            text=search_context,
            source_domain=source_domain,
            website_root=website_root,
        )
    )

    html = None
    final_url = source_url
    fetch_error = None

    local_context = ""

    try:
        downloaded = (
            download_limited_html(
                source_url
            )
        )

        html = (
            downloaded.get(
                "html"
            )
            or ""
        )

        response = downloaded.get(
            "response"
        )

        if response is not None:
            final_url = (
                response.url
                or source_url
            )

    except Exception as error:
        fetch_error = str(
            error
        )

    final_domain = extract_domain(
        final_url
    )

    if (
        final_domain
        and not is_authoritative_domain(
            final_domain
        )
    ):
        return None

    page_identity = 0

    if html:
        soup = BeautifulSoup(
            html,
            "html.parser",
        )

        page_text = soup.get_text(
            " ",
            strip=True,
        )

        page_identity = page_identity_score(
            organization,
            page_text,
        )

        local_context = (
            extract_organization_local_context(
                soup,
                organization,
            )
        )

        if page_identity >= 70:
            html_linked_domain = (
                choose_linked_domain(
                    organization=organization,
                    soup=soup,
                    source_url=final_url,
                    website_root=website_root,
                )
            )

            if html_linked_domain:
                linked_domain = (
                    html_linked_domain
                )

            elif not linked_domain:
                linked_domain = (
                    extract_linked_domain_from_text(
                        organization=organization,
                        text=local_context,
                        source_domain=(
                            final_domain
                            or source_domain
                        ),
                        website_root=website_root,
                    )
                )

    identity_score = max(
        search_identity,
        page_identity,
    )

    if identity_score < 70:
        return None

    reference_type = (
        classify_reference_type(
            organization=organization,
            source_url=final_url,
            title=title,
            snippet=snippet,
            local_context=local_context,
            linked_domain=linked_domain,
            website_root=website_root,
        )
    )

    confidence = 70

    reasons = [
        (
            "A public result from a government "
            "or public-authority domain references "
            "the requested organization."
        )
    ]

    if page_identity >= 100:
        confidence += 15

        reasons.append(
            "The exact organization name was "
            "observed directly in the fetched "
            "public authority page."
        )

    elif page_identity >= 70:
        confidence += 10

        reasons.append(
            "Organization identity tokens were "
            "observed directly in the fetched "
            "public authority page."
        )

    elif search_identity >= 100:
        confidence += 10

        reasons.append(
            "The exact organization name was "
            "observed in public search context."
        )

    elif search_identity >= 70:
        confidence += 5

        reasons.append(
            "Organization identity was observed "
            "in public search context."
        )

    if linked_domain:
        confidence += 10

        normalized_linked = (
            registrable_root(
                linked_domain
            )
        )

        normalized_website = (
            registrable_root(
                website_root
            )
            if website_root
            else None
        )

        if (
            normalized_website
            and normalized_linked
            == normalized_website
        ):
            reasons.append(
                "The authoritative public source "
                "also references the current "
                "organization website candidate."
            )

        else:
            reasons.append(
                "A separate public domain with a "
                "strong organization identity "
                "relationship was observed."
            )

    confidence = min(
        confidence,
        95,
    )

    reasons.append(
        (
            f"Reference Type: "
            f"{reference_type}. "
        )
        + reference_type_description(
            reference_type
        )
    )

    if fetch_error:
        reasons.append(
            "Direct page retrieval was not "
            "available, so confidence relies "
            "more heavily on public search "
            "context."
        )

    reasons.append(
        "This authoritative reference supports "
        "public identity correlation. It does "
        "not by itself establish legal ownership "
        "or operational control of a linked domain."
    )

    return {
        "source_domain": (
            final_domain
            or source_domain
        ),

        "source_url": (
            canonical_url(
                final_url
            )
            or final_url
        ),

        "title": (
            title
            or final_domain
            or source_domain
        ),

        "linked_domain": (
            linked_domain
        ),

        "confidence": confidence,

        "relationship_status": (
            "AUTHORITATIVE_REFERENCE"
        ),

        "reference_type": (
            reference_type
        ),

        "reason": " ".join(
            reasons
        ),

        "page_identity_score": (
            page_identity
        ),

        "search_identity_score": (
            search_identity
        ),

        "local_context": (
            local_context
        ),

        "fetch_error": (
            fetch_error
        ),
    }


# =========================================================
# EARLY STOP
# =========================================================

def should_early_stop(
    stored,
    website_root=None,
    queries_executed=0,
):
    if not stored:
        return (
            False,
            None,
        )

    source_domains = {
        item.get(
            "source_domain"
        )
        for item in stored
        if item.get(
            "source_domain"
        )
    }

    reference_types = {
        item.get(
            "reference_type"
        )
        for item in stored
        if item.get(
            "reference_type"
        )
    }

    has_strong_type = bool(
        reference_types
        & STRONG_REFERENCE_TYPES
    )

    normalized_website = (
        registrable_root(
            website_root
        )
        if website_root
        else None
    )

    strong_website_anchor = False

    if normalized_website:
        strong_website_anchor = any(
            (
                registrable_root(
                    item.get(
                        "linked_domain"
                    )
                )
                == normalized_website

                and item.get(
                    "confidence",
                    0,
                )
                >= 90

                and item.get(
                    "reference_type"
                )
                in STRONG_REFERENCE_TYPES
            )
            for item in stored
            if item.get(
                "linked_domain"
            )
        )

    if (
        strong_website_anchor
        and len(stored) >= 2
        and (
            len(source_domains) >= 2
            or len(reference_types) >= 2
        )
    ):
        return (
            True,
            (
                "A strong authoritative reference "
                "links the website candidate and "
                "additional authoritative evidence "
                "has been collected."
            ),
        )

    if (
        strong_website_anchor
        and queries_executed >= 2
    ):
        return (
            True,
            (
                "A high-confidence authoritative "
                "website-linking reference was "
                "confirmed and the two strongest "
                "priority searches were completed."
            ),
        )

    if (
        len(stored)
        >= EARLY_STOP_MIN_REFERENCES
        and len(source_domains)
        >= EARLY_STOP_MIN_SOURCE_DOMAINS
        and has_strong_type
    ):
        return (
            True,
            (
                "Enough diverse authoritative "
                "references were collected."
            ),
        )

    return (
        False,
        None,
    )


# =========================================================
# MAIN DISCOVERY
# =========================================================

def discover_authoritative_references(
    assessment_id,
    organization,
    website_root=None,
):
    country_signal = infer_country_signal(
        website_root
    )

    sector_signal = infer_sector_signal(
        organization=organization,
        website_root=website_root,
    )

    queries = build_authoritative_queries(
        organization=organization,
        website_root=website_root,
    )

    seen_urls = set()
    stored_urls = set()

    query_errors = []

    total_search_results = 0
    queries_with_results = 0

    authoritative_results_seen = 0
    fetched_authoritative_pages = 0

    queries_executed = 0

    early_stopped = False
    early_stop_reason = None

    stored = []

    if (
        queries
        and INITIAL_SEARCH_COOLDOWN_SECONDS
        > 0
    ):
        time.sleep(
            INITIAL_SEARCH_COOLDOWN_SECONDS
        )

    for query_index, query in enumerate(
        queries
    ):
        queries_executed += 1

        allow_fallback = (
            query_index
            < PRIMARY_FALLBACK_QUERY_COUNT
        )

        results, error = (
            search_query_safely(
                query,
                allow_fallback=allow_fallback,
            )
        )

        if error:
            query_errors.append(
                {
                    "query": query,
                    "error": error,
                }
            )

        if results:
            queries_with_results += 1

        total_search_results += len(
            results
        )

        ranked_results = sorted(
            results,
            key=lambda result: (
                authoritative_result_priority(
                    organization=organization,
                    result=result,
                    website_root=website_root,
                )
            ),
            reverse=True,
        )

        pages_this_query = 0

        for result in ranked_results:
            if (
                fetched_authoritative_pages
                >= MAX_AUTHORITATIVE_PAGES
            ):
                break

            if (
                pages_this_query
                >= MAX_PAGES_PER_QUERY
            ):
                break

            priority = (
                authoritative_result_priority(
                    organization=organization,
                    result=result,
                    website_root=website_root,
                )
            )

            if priority <= 0:
                continue

            url = result_url(
                result
            )

            if not url:
                continue

            url = canonical_url(
                url
            )

            if not url:
                continue

            if url in seen_urls:
                continue

            seen_urls.add(
                url
            )

            domain = extract_domain(
                url
            )

            if not (
                domain
                and is_authoritative_domain(
                    domain
                )
            ):
                continue

            authoritative_results_seen += 1

            pages_this_query += 1

            fetched_authoritative_pages += 1

            analyzed = (
                analyze_authoritative_page(
                    organization=organization,
                    source_url=url,
                    title=result_title(
                        result
                    ),
                    snippet=result_body(
                        result
                    ),
                    website_root=website_root,
                )
            )

            if not analyzed:
                continue

            upsert_authoritative_reference(
                assessment_id=assessment_id,

                source_domain=(
                    analyzed[
                        "source_domain"
                    ]
                ),

                source_url=(
                    analyzed[
                        "source_url"
                    ]
                ),

                title=(
                    analyzed[
                        "title"
                    ]
                ),

                linked_domain=(
                    analyzed[
                        "linked_domain"
                    ]
                ),

                confidence=(
                    analyzed[
                        "confidence"
                    ]
                ),

                relationship_status=(
                    analyzed[
                        "relationship_status"
                    ]
                ),

                reason=(
                    analyzed[
                        "reason"
                    ]
                ),

                reference_type=(
                    analyzed[
                        "reference_type"
                    ]
                ),
            )

            if (
                analyzed[
                    "source_url"
                ]
                not in stored_urls
            ):
                stored_urls.add(
                    analyzed[
                        "source_url"
                    ]
                )

                stored.append(
                    analyzed
                )

        stop, reason = (
            should_early_stop(
                stored=stored,
                website_root=website_root,
                queries_executed=(
                    queries_executed
                ),
            )
        )

        if stop:
            early_stopped = True
            early_stop_reason = reason

            break

        if (
            query_index
            < len(queries) - 1
            and SEARCH_QUERY_DELAY_SECONDS
            > 0
        ):
            time.sleep(
                SEARCH_QUERY_DELAY_SECONDS
            )

    stored.sort(
        key=lambda item: (
            item[
                "confidence"
            ],
            item[
                "source_domain"
            ],
        ),
        reverse=True,
    )

    return {
        "organization": (
            organization
        ),

        "website_root": (
            website_root
        ),

        "country_code": (
            country_signal[
                "country_code"
            ]
        ),

        "country_signal_basis": (
            country_signal[
                "basis"
            ]
        ),

        "sector": (
            sector_signal[
                "sector"
            ]
        ),

        "sector_signal_basis": (
            sector_signal[
                "basis"
            ]
        ),

        "sector_signal_strength": (
            sector_signal[
                "strength"
            ]
        ),

        "authority_site_domains": (
            build_authority_site_domains(
                website_root
            )
        ),

        "search_backends": (
            list(
                SEARCH_BACKENDS
            )
        ),

        "queries": (
            queries
        ),

        "queries_executed": (
            queries_executed
        ),

        "total_search_results": (
            total_search_results
        ),

        "queries_with_results": (
            queries_with_results
        ),

        "authoritative_results_seen": (
            authoritative_results_seen
        ),

        "fetched_authoritative_pages": (
            fetched_authoritative_pages
        ),

        "stored_count": len(
            stored
        ),

        "stored": (
            stored
        ),

        "query_errors": (
            query_errors
        ),

        "early_stopped": (
            early_stopped
        ),

        "early_stop_reason": (
            early_stop_reason
        ),
    }
