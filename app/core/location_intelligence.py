import json
import re
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import (
    parse_qs,
    quote_plus,
    unquote,
    urljoin,
    urlparse,
)

import requests
import tldextract
from bs4 import BeautifulSoup

from app.core.correlation import (
    compact_ascii,
    organization_identity_groups,
    text_identity_forms,
)

from app.core.evidence_analysis import (
    download_limited_html,
)


BASE_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BASE_DIR / "data"
CACHE_PATH = DATA_DIR / "location_cache.json"

NOMINATIM_URL = (
    "https://nominatim.openstreetmap.org/search"
)

USER_AGENT = (
    "ARTEMIS-Scope/0.1 "
    "(External Intelligence Platform)"
)

REQUEST_INTERVAL = 1.05
REQUEST_TIMEOUT = 10

# Version 7:
#
# - Direct map references no longer require coordinates
#   to be present in the URL.
#
# - Google Maps Place identity can independently support
#   a direct official map candidate when it matches the
#   organization identity.
#
# - Generic Google services such as Scholar and Calendar
#   are no longer mistaken for map references.
#
# - Standalone public map identity records are capped at
#   PROBABLE because a matching organization name and
#   website establish record association, not whether the
#   place is a headquarters, main office, branch, campus,
#   store, or other location role.
#
# - Website-host matching preserves regional subdomains
#   when available (for example iq.example.com) instead
#   of treating every sibling under the same registrable
#   root as equivalent.
CACHE_VERSION = "8"

MAX_LOCATION_QUERIES = 8
MAX_WEBSITE_LOCATION_HINTS = 5
MAX_WEBSITE_PAGES = 3

MAX_MAP_REFERENCES = 8
MAX_MAP_REDIRECTS = 6

_request_lock = threading.Lock()
_cache_lock = threading.Lock()

_last_request_time = 0.0


STOP_WORDS = {
    "the",
    "and",
    "for",
    "of",
    "in",
    "company",
    "corporation",
    "corp",
    "inc",
    "ltd",
    "limited",
    "university",
    "college",
    "school",
    "group",
}


ADDRESS_STOP_WORDS = {
    "the",
    "and",
    "of",
    "in",
    "at",
    "on",
    "street",
    "st",
    "road",
    "rd",
    "district",
    "governorate",
    "municipality",
    "subdistrict",
    "iraq",
    "iq",

    "العراق",
    "شارع",
    "محلة",
    "محله",
    "منطقة",
    "منطقه",
    "قضاء",
    "ناحية",
    "ناحيه",
    "محافظة",
    "محافظه",
}


NAME_DETAIL_KEYS = (
    "name",
    "name:en",
    "name:ar",
    "official_name",
    "official_name:en",
    "official_name:ar",
    "alt_name",
    "alt_name:en",
    "alt_name:ar",
    "short_name",
    "short_name:en",
    "short_name:ar",
    "loc_name",
    "old_name",
)


INSTITUTION_TYPE_ALIASES = {
    "university": {
        "university",
        "جامعة",
        "الجامعة",
        "جامعه",
        "الجامعه",
    },

    "college": {
        "college",
        "كلية",
        "الكلية",
        "كليه",
        "الكليه",
    },

    "institute": {
        "institute",
        "معهد",
        "المعهد",
    },

    "school": {
        "school",
        "مدرسة",
        "المدرسة",
        "مدرسه",
        "المدرسه",
    },

    "hospital": {
        "hospital",
        "مستشفى",
        "المستشفى",
    },

    "company": {
        "company",
        "شركة",
        "الشركة",
        "شركه",
        "الشركه",
    },
}


WEBSITE_TYPE_TOKENS = {
    "uni": "University",
    "univ": "University",
    "university": "University",

    "college": "College",
    "school": "School",

    "institute": "Institute",
    "inst": "Institute",

    "hospital": "Hospital",
}


LOCATION_PAGE_KEYWORDS = {
    "contact",
    "contact-us",
    "contacts",
    "about",
    "about-us",
    "location",
    "locations",
    "address",
    "campus",
    "map",
    "maps",

    "اتصل",
    "اتصل-بنا",
    "تواصل",
    "تواصل-معنا",
    "العنوان",
    "عنوان",
    "الموقع",
    "موقع",
    "الخريطة",
    "خريطة",
}


LOCATION_LABELS = {
    "address",
    "location",
    "headquarters",
    "headquarter",
    "campus",
    "office address",
    "postal address",

    "العنوان",
    "عنوان",
    "الموقع",
    "موقع",
    "المقر",
    "مقر",
    "عنوان الجامعة",
    "موقع الجامعة",
}


MAP_CONTEXT_WORDS = {
    "map",
    "maps",
    "location",
    "directions",
    "address",
    "campus",

    "خريطة",
    "الخريطة",
    "الموقع",
    "موقع",
    "العنوان",
    "عنوان",
}


def utc_now():
    return datetime.now(
        timezone.utc
    ).isoformat()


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
            cleaned.append(
                " "
            )

    return " ".join(
        "".join(
            cleaned
        ).split()
    )


def normalize_tokens(text):
    words = re.findall(
        r"[^\W_]+",
        normalize_text(
            text
        ),
        flags=re.UNICODE,
    )

    return [
        word

        for word in words

        if (
            len(word) >= 2
            and word
            not in STOP_WORDS
        )
    ]


def address_tokens(text):
    words = re.findall(
        r"[^\W_]+",
        normalize_text(
            text
        ),
        flags=re.UNICODE,
    )

    return {
        word

        for word in words

        if (
            len(word) >= 2
            and word
            not in ADDRESS_STOP_WORDS
        )
    }


def compact_name(text):
    return re.sub(
        r"[^a-z0-9]+",
        "",
        normalize_text(
            text
        ),
    )


def normalize_root_domain(value):
    if not value:
        return None

    candidate = (
        value.strip()
    )

    if "://" not in candidate:
        candidate = (
            "https://"
            + candidate
        )

    parsed = urlparse(
        candidate
    )

    hostname = (
        parsed.hostname
        or ""
    ).lower()

    if not hostname:
        return None

    extracted = (
        tldextract.extract(
            hostname
        )
    )

    root_domain = (
        extracted.top_domain_under_public_suffix
        or hostname
    )

    return (
        root_domain.lower()
    )


def normalize_hostname(value):
    """
    Normalize a URL or hostname while preserving meaningful
    subdomains. A leading ``www.`` label is ignored because it
    is commonly only a presentation alias.

    Examples:

        https://www.iq.example.com/path -> iq.example.com
        iq.example.com                  -> iq.example.com
        example.com                     -> example.com
    """

    if not value:
        return None

    candidate = str(
        value
    ).strip()

    if not candidate:
        return None

    if "://" not in candidate:
        candidate = (
            "https://"
            + candidate
        )

    try:
        parsed = urlparse(
            candidate
        )

    except ValueError:
        return None

    hostname = (
        parsed.hostname
        or ""
    ).lower().strip(
        "."
    )

    if hostname.startswith(
        "www."
    ):
        hostname = hostname[4:]

    return (
        hostname
        or None
    )


def detect_institution_type(
    organization,
):
    tokens = set(
        re.findall(
            r"[^\W_]+",
            normalize_text(
                organization
            ),
            flags=re.UNICODE,
        )
    )

    for (
        english_type,
        aliases,
    ) in (
        INSTITUTION_TYPE_ALIASES.items()
    ):
        if tokens & aliases:
            return (
                english_type.title()
            )

    return None


def website_identity_tokens(
    website_root,
):
    if not website_root:
        return []

    extracted = (
        tldextract.extract(
            website_root
        )
    )

    domain_name = (
        extracted.domain
        or ""
    ).lower()

    raw_tokens = re.findall(
        r"[a-z0-9]+",
        domain_name,
    )

    output = []

    for token in raw_tokens:
        if (
            token
            in WEBSITE_TYPE_TOKENS
        ):
            output.append(
                WEBSITE_TYPE_TOKENS[
                    token
                ]
            )

        elif len(token) >= 3:
            output.append(
                token
            )

    return output


def build_organization_aliases(
    organization,
    website_root=None,
):
    aliases = []
    seen = set()

    def add_alias(value):
        value = (
            value
            or ""
        ).strip()

        if not value:
            return

        key = (
            normalize_text(
                value
            )
        )

        if (
            not key
            or key in seen
        ):
            return

        seen.add(
            key
        )

        aliases.append(
            value
        )

    add_alias(
        organization
    )

    institution_type = (
        detect_institution_type(
            organization
        )
    )

    identity_groups = (
        organization_identity_groups(
            organization
        )
    )

    latin_groups = []

    for group in identity_groups:
        variants = sorted(
            {
                compact_ascii(
                    variant
                )

                for variant in group

                if compact_ascii(
                    variant
                )
            },

            key=lambda value: (
                0
                if value.startswith(
                    "al"
                )
                else 1,

                -len(
                    value
                ),

                value,
            ),
        )

        if variants:
            latin_groups.append(
                variants[:2]
            )

    if latin_groups:
        primary = " ".join(
            group[0]

            for group
            in latin_groups
        )

        if institution_type:
            add_alias(
                f"{primary} "
                f"{institution_type}"
            )

        else:
            add_alias(
                primary
            )

        alternate = " ".join(
            (
                group[1]
                if len(group) > 1
                else group[0]
            )

            for group
            in latin_groups
        )

        if alternate != primary:
            if institution_type:
                add_alias(
                    f"{alternate} "
                    f"{institution_type}"
                )

            else:
                add_alias(
                    alternate
                )

    website_tokens = (
        website_identity_tokens(
            website_root
        )
    )

    if website_tokens:
        known_types = {
            value.lower()

            for value
            in WEBSITE_TYPE_TOKENS.values()
        }

        has_type = any(
            token.lower()
            in known_types

            for token
            in website_tokens
        )

        website_alias = " ".join(
            website_tokens
        )

        if (
            institution_type
            and not has_type
        ):
            website_alias += (
                " "
                + institution_type
            )

        add_alias(
            website_alias
        )

    return aliases[:6]


def load_cache():
    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    if not CACHE_PATH.exists():
        return {}

    try:
        return json.loads(
            CACHE_PATH.read_text(
                encoding="utf-8"
            )
        )

    except (
        json.JSONDecodeError,
        OSError,
    ):
        return {}


def save_cache(cache):
    DATA_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    CACHE_PATH.write_text(
        json.dumps(
            cache,
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def build_cache_key(
    organization,
    website_root,
):
    return (
        f"v{CACHE_VERSION}|"
        f"{normalize_text(organization)}|"
        f"{(website_root or '').lower()}"
    )


def get_cached_result(
    organization,
    website_root,
):
    cache_key = (
        build_cache_key(
            organization,
            website_root,
        )
    )

    with _cache_lock:
        cache = load_cache()

        return cache.get(
            cache_key
        )


def cache_result(
    organization,
    website_root,
    result,
):
    cache_key = (
        build_cache_key(
            organization,
            website_root,
        )
    )

    with _cache_lock:
        cache = load_cache()

        cache[
            cache_key
        ] = result

        save_cache(
            cache
        )


def rate_limited_request(
    params,
):
    global _last_request_time

    with _request_lock:
        elapsed = (
            time.monotonic()
            - _last_request_time
        )

        remaining = (
            REQUEST_INTERVAL
            - elapsed
        )

        if remaining > 0:
            time.sleep(
                remaining
            )

        response = requests.get(
            NOMINATIM_URL,
            params=params,
            headers={
                "User-Agent": (
                    USER_AGENT
                ),

                "Accept": (
                    "application/json"
                ),
            },
            timeout=REQUEST_TIMEOUT,
        )

        _last_request_time = (
            time.monotonic()
        )

    response.raise_for_status()

    return response.json()


def extract_result_name(
    result,
):
    namedetails = (
        result.get(
            "namedetails"
        )
        or {}
    )

    address = (
        result.get(
            "address"
        )
        or {}
    )

    name = (
        namedetails.get(
            "name"
        )
        or namedetails.get(
            "name:en"
        )
        or namedetails.get(
            "name:ar"
        )
        or address.get(
            "amenity"
        )
        or address.get(
            "university"
        )
        or address.get(
            "office"
        )
        or address.get(
            "building"
        )
        or ""
    )

    if name:
        return (
            name.strip()
        )

    display_name = (
        result.get(
            "display_name"
        )
        or ""
    )

    if display_name:
        return (
            display_name
            .split(",")[0]
            .strip()
        )

    return ""


def extract_name_variants(
    result,
):
    variants = set()

    namedetails = (
        result.get(
            "namedetails"
        )
        or {}
    )

    for key in NAME_DETAIL_KEYS:
        value = (
            namedetails.get(
                key
            )
        )

        if value:
            variants.add(
                value.strip()
            )

    for (
        key,
        value,
    ) in (
        namedetails.items()
    ):
        if (
            key.startswith(
                "name:"
            )
            and value
        ):
            variants.add(
                value.strip()
            )

    result_name = (
        extract_result_name(
            result
        )
    )

    if result_name:
        variants.add(
            result_name
        )

    display_name = (
        result.get(
            "display_name"
        )
        or ""
    )

    if display_name:
        first_component = (
            display_name
            .split(",")[0]
            .strip()
        )

        if first_component:
            variants.add(
                first_component
            )

    return sorted(
        variants
    )


def get_result_website(
    result,
):
    extratags = (
        result.get(
            "extratags"
        )
        or {}
    )

    return (
        extratags.get(
            "website"
        )
        or extratags.get(
            "contact:website"
        )
        or extratags.get(
            "url"
        )
    )


def normalize_location_hint(
    value,
):
    value = (
        value
        or ""
    )

    value = re.sub(
        r"\s+",
        " ",
        value,
    ).strip(
        " \t\r\n:-–—|"
    )

    if len(value) < 3:
        return None

    if len(value) > 240:
        value = (
            value[:240]
            .strip()
        )

    lower = (
        value.lower()
    )

    if lower.startswith(
        (
            "http://",
            "https://",
            "mailto:",
            "tel:",
        )
    ):
        return None

    if (
        "@" in value
        and " " not in value
    ):
        return None

    if not re.search(
        r"[A-Za-z\u0600-\u06FF]",
        value,
    ):
        return None

    return value


def add_location_hint(
    hints,
    seen,
    value,
    source,
    page_url,
):
    value = (
        normalize_location_hint(
            value
        )
    )

    if not value:
        return

    key = (
        normalize_text(
            value
        )
    )

    if (
        not key
        or key in seen
    ):
        return

    seen.add(
        key
    )

    hints.append(
        {
            "value": (
                value
            ),

            "source": (
                source
            ),

            "page_url": (
                page_url
            ),
        }
    )


def build_postal_address(
    value,
):
    if isinstance(
        value,
        str,
    ):
        return value

    if not isinstance(
        value,
        dict,
    ):
        return None

    parts = []

    for key in (
        "streetAddress",
        "addressLocality",
        "addressRegion",
        "postalCode",
        "addressCountry",
    ):
        item = (
            value.get(
                key
            )
        )

        if isinstance(
            item,
            dict,
        ):
            item = (
                item.get(
                    "name"
                )
                or item.get(
                    "@id"
                )
            )

        if item:
            item = (
                str(
                    item
                ).strip()
            )

            if (
                item
                and item
                not in parts
            ):
                parts.append(
                    item
                )

    if not parts:
        return None

    return ", ".join(
        parts
    )


def walk_jsonld(
    value,
    hints,
    seen,
    page_url,
):
    if isinstance(
        value,
        list,
    ):
        for item in value:
            walk_jsonld(
                item,
                hints,
                seen,
                page_url,
            )

        return

    if not isinstance(
        value,
        dict,
    ):
        return

    address_value = (
        value.get(
            "address"
        )
    )

    if address_value:
        address = (
            build_postal_address(
                address_value
            )
        )

        if address:
            add_location_hint(
                hints=hints,
                seen=seen,
                value=address,
                source=(
                    "Website JSON-LD "
                    "PostalAddress"
                ),
                page_url=page_url,
            )

    object_type = (
        value.get(
            "@type"
        )
    )

    if isinstance(
        object_type,
        list,
    ):
        object_types = {
            str(
                item
            ).lower()

            for item
            in object_type
        }

    else:
        object_types = {
            str(
                object_type
                or ""
            ).lower()
        }

    if (
        "postaladdress"
        in object_types
    ):
        address = (
            build_postal_address(
                value
            )
        )

        if address:
            add_location_hint(
                hints=hints,
                seen=seen,
                value=address,
                source=(
                    "Website JSON-LD "
                    "PostalAddress"
                ),
                page_url=page_url,
            )

    for child in (
        value.values()
    ):
        if isinstance(
            child,
            (
                dict,
                list,
            ),
        ):
            walk_jsonld(
                child,
                hints,
                seen,
                page_url,
            )


def extract_page_location_hints(
    html,
    page_url,
):
    hints = []
    seen = set()

    if not html:
        return hints

    soup = BeautifulSoup(
        html,
        "html.parser",
    )

    scripts = soup.find_all(
        "script",
        attrs={
            "type": (
                "application/ld+json"
            )
        },
    )

    for script in scripts:
        raw = (
            script.string
            or script.get_text(
                " ",
                strip=True,
            )
        )

        if not raw:
            continue

        try:
            data = json.loads(
                raw
            )

        except (
            json.JSONDecodeError,
            TypeError,
        ):
            continue

        walk_jsonld(
            data,
            hints,
            seen,
            page_url,
        )

    selectors = [
        '[itemprop="address"]',
        '[itemprop="streetAddress"]',
        '[itemprop="addressLocality"]',
        '[itemprop="addressRegion"]',
    ]

    for selector in selectors:
        for element in (
            soup.select(
                selector
            )
        ):
            value = (
                element.get(
                    "content"
                )
                or element.get_text(
                    " ",
                    strip=True,
                )
            )

            add_location_hint(
                hints=hints,
                seen=seen,
                value=value,
                source=(
                    "Website structured "
                    "address markup"
                ),
                page_url=page_url,
            )

    text = soup.get_text(
        "\n",
        strip=True,
    )

    lines = [
        re.sub(
            r"\s+",
            " ",
            line,
        ).strip()

        for line
        in text.splitlines()

        if line.strip()
    ]

    normalized_labels = {
        normalize_text(
            label
        )

        for label
        in LOCATION_LABELS
    }

    for (
        index,
        line,
    ) in enumerate(
        lines
    ):
        if (
            normalize_text(
                line
            )
            in normalized_labels
            and index + 1
            < len(lines)
        ):
            add_location_hint(
                hints=hints,
                seen=seen,
                value=lines[
                    index + 1
                ],
                source=(
                    "Website labeled "
                    "location text"
                ),
                page_url=page_url,
            )

        for label in (
            LOCATION_LABELS
        ):
            pattern = (
                r"^\s*"
                + re.escape(
                    label
                )
                + r"\s*[:\-–—]\s*(.+)$"
            )

            match = re.match(
                pattern,
                line,
                flags=re.IGNORECASE,
            )

            if match:
                add_location_hint(
                    hints=hints,
                    seen=seen,
                    value=match.group(
                        1
                    ),
                    source=(
                        "Website labeled "
                        "location text"
                    ),
                    page_url=page_url,
                )

    return hints


def canonical_page_url(
    url,
):
    parsed = urlparse(
        url
    )

    path = (
        parsed.path
        or "/"
    )

    if path != "/":
        path = (
            path.rstrip(
                "/"
            )
            + "/"
        )

    return (
        parsed._replace(
            path=path,
            fragment="",
        ).geturl()
    )


def discover_location_pages(
    html,
    base_url,
    website_root,
    website_host=None,
):
    if not html:
        return []

    soup = BeautifulSoup(
        html,
        "html.parser",
    )

    pages = []
    seen = set()

    for anchor in soup.find_all(
        "a",
        href=True,
    ):
        href = (
            anchor.get(
                "href"
            )
            or ""
        ).strip()

        if not href:
            continue

        full_url = urljoin(
            base_url,
            href,
        )

        parsed = urlparse(
            full_url
        )

        if parsed.scheme not in {
            "http",
            "https",
        }:
            continue

        hostname = (
            parsed.hostname
            or ""
        ).lower()

        if not hostname:
            continue

        normalized_host = (
            normalize_hostname(
                hostname
            )
        )

        if website_host:
            if (
                normalized_host
                != website_host
            ):
                continue

        elif (
            normalize_root_domain(
                hostname
            )
            != website_root
        ):
            continue

        anchor_text = (
            anchor.get_text(
                " ",
                strip=True,
            )
        )

        haystack = (
            normalize_text(
                anchor_text
                + " "
                + parsed.path
            )
        )

        matched = any(
            normalize_text(
                keyword
            )
            in haystack

            for keyword
            in LOCATION_PAGE_KEYWORDS
        )

        if not matched:
            continue

        normalized_url = (
            canonical_page_url(
                full_url
            )
        )

        if normalized_url in seen:
            continue

        seen.add(
            normalized_url
        )

        pages.append(
            normalized_url
        )

        if (
            len(pages)
            >= MAX_WEBSITE_PAGES
        ):
            break

    return pages


def is_known_map_host(
    hostname,
):
    hostname = (
        hostname
        or ""
    ).lower().strip(
        "."
    )

    # Deliberately strict.
    #
    # Do NOT accept every *.google.com host,
    # otherwise services such as:
    #
    # calendar.google.com
    # scholar.google.com
    #
    # would be incorrectly classified as maps.
    return hostname in {
        "maps.app.goo.gl",
        "goo.gl",
        "maps.google.com",
        "google.com",
        "www.google.com",
        "openstreetmap.org",
        "www.openstreetmap.org",
    }


def is_map_url(
    url,
):
    try:
        parsed = urlparse(
            url
        )

    except ValueError:
        return False

    if parsed.scheme not in {
        "http",
        "https",
    }:
        return False

    hostname = (
        parsed.hostname
        or ""
    ).lower()

    if not is_known_map_host(
        hostname
    ):
        return False

    path = (
        parsed.path
        or "/"
    ).lower()

    if hostname == "maps.app.goo.gl":
        return True

    if hostname == "goo.gl":
        return (
            path.startswith(
                "/maps"
            )
            or len(
                path.strip("/")
            ) >= 5
        )

    if hostname in {
        "maps.google.com",
    }:
        return True

    if hostname in {
        "google.com",
        "www.google.com",
    }:
        return (
            path.startswith(
                "/maps"
            )
        )

    if hostname in {
        "openstreetmap.org",
        "www.openstreetmap.org",
    }:
        return True

    return False


def map_context_score(
    text,
):
    normalized = (
        normalize_text(
            text
        )
    )

    score = 0

    for word in (
        MAP_CONTEXT_WORDS
    ):
        normalized_word = (
            normalize_text(
                word
            )
        )

        if (
            normalized_word
            and normalized_word
            in normalized
        ):
            score += 1

    return score


def extract_official_map_references(
    html,
    page_url,
):
    if not html:
        return []

    soup = BeautifulSoup(
        html,
        "html.parser",
    )

    references = []
    seen = set()

    def add_reference(
        raw_url,
        element_type,
        label,
    ):
        raw_url = (
            raw_url
            or ""
        ).strip()

        if not raw_url:
            return

        full_url = urljoin(
            page_url,
            raw_url,
        )

        if not is_map_url(
            full_url
        ):
            return

        if full_url in seen:
            return

        seen.add(
            full_url
        )

        references.append(
            {
                "url": (
                    full_url
                ),

                "source_page": (
                    page_url
                ),

                "element_type": (
                    element_type
                ),

                "label": (
                    label
                    or ""
                ).strip(),

                "context_score": (
                    map_context_score(
                        label
                    )
                ),
            }
        )

    for anchor in soup.find_all(
        "a",
        href=True,
    ):
        label = (
            anchor.get_text(
                " ",
                strip=True,
            )
        )

        add_reference(
            raw_url=anchor.get(
                "href"
            ),
            element_type="anchor",
            label=label,
        )

    for frame in soup.find_all(
        [
            "iframe",
            "embed",
        ]
    ):
        raw_url = (
            frame.get(
                "src"
            )
        )

        label = " ".join(
            filter(
                None,
                [
                    frame.get(
                        "title"
                    ),

                    frame.get(
                        "aria-label"
                    ),
                ],
            )
        )

        add_reference(
            raw_url=raw_url,
            element_type="iframe",
            label=label,
        )

    references.sort(
        key=lambda item: (
            item[
                "context_score"
            ],

            1
            if item[
                "element_type"
            ] == "iframe"
            else 0,
        ),

        reverse=True,
    )

    return references[
        :MAX_MAP_REFERENCES
    ]


def validate_coordinates(
    latitude,
    longitude,
):
    try:
        latitude = float(
            latitude
        )

        longitude = float(
            longitude
        )

    except (
        TypeError,
        ValueError,
    ):
        return None

    if not (
        -90.0
        <= latitude
        <= 90.0
        and -180.0
        <= longitude
        <= 180.0
    ):
        return None

    return {
        "latitude": (
            f"{latitude:.8f}"
            .rstrip(
                "0"
            )
            .rstrip(
                "."
            )
        ),

        "longitude": (
            f"{longitude:.8f}"
            .rstrip(
                "0"
            )
            .rstrip(
                "."
            )
        ),
    }


def extract_coordinates_from_text(
    text,
):
    text = unquote(
        text
        or ""
    )

    patterns = [
        (
            r"@(-?\d{1,2}(?:\.\d+)?),"
            r"(-?\d{1,3}(?:\.\d+)?)",

            "lat_lon",
        ),

        (
            r"!3d(-?\d{1,2}(?:\.\d+)?)"
            r"!4d(-?\d{1,3}(?:\.\d+)?)",

            "lat_lon",
        ),

        (
            r"!2d(-?\d{1,3}(?:\.\d+)?)"
            r"!3d(-?\d{1,2}(?:\.\d+)?)",

            "lon_lat",
        ),
    ]

    for (
        pattern,
        order,
    ) in patterns:
        match = re.search(
            pattern,
            text,
        )

        if not match:
            continue

        first = (
            match.group(
                1
            )
        )

        second = (
            match.group(
                2
            )
        )

        if order == "lon_lat":
            result = (
                validate_coordinates(
                    second,
                    first,
                )
            )

        else:
            result = (
                validate_coordinates(
                    first,
                    second,
                )
            )

        if result:
            return result

    return None


def extract_coordinates_from_map_url(
    url,
):
    if not url:
        return None

    direct = (
        extract_coordinates_from_text(
            url
        )
    )

    if direct:
        return direct

    try:
        parsed = urlparse(
            url
        )

    except ValueError:
        return None

    query = parse_qs(
        parsed.query
    )

    for key in (
        "q",
        "query",
        "ll",
        "destination",
        "center",
    ):
        for value in (
            query.get(
                key,
                [],
            )
        ):
            coordinates = (
                extract_coordinates_from_text(
                    value
                )
            )

            if coordinates:
                return coordinates

    return None


def extract_map_identity(
    url,
):
    if not url:
        return None

    try:
        parsed = urlparse(
            url
        )

    except ValueError:
        return None

    path = unquote(
        parsed.path
        or ""
    )

    match = re.search(
        r"/maps/place/([^/]+)",
        path,
        flags=re.IGNORECASE,
    )

    if not match:
        match = re.search(
            r"/place/([^/]+)",
            path,
            flags=re.IGNORECASE,
        )

    if match:
        value = (
            match.group(
                1
            )
            .replace(
                "+",
                " ",
            )
            .strip()
        )

        value = re.sub(
            r"\s+",
            " ",
            value,
        )

        if value:
            return value

    query = parse_qs(
        parsed.query
    )

    for key in (
        "q",
        "query",
        "destination",
    ):
        values = query.get(
            key,
            [],
        )

        for value in values:
            value = unquote(
                value
            ).strip()

            if not value:
                continue

            if (
                extract_coordinates_from_text(
                    value
                )
            ):
                continue

            return value

    return None


def resolve_public_map_reference(
    map_url,
):
    current_url = (
        map_url
    )

    history = []

    for _ in range(
        MAX_MAP_REDIRECTS
        + 1
    ):
        if not is_map_url(
            current_url
        ):
            return {
                "resolved_url": (
                    current_url
                ),

                "redirect_history": (
                    history
                ),

                "coordinates": None,

                "map_identity": None,

                "error": (
                    "Map redirect left the "
                    "allowed public map URL set."
                ),
            }

        history.append(
            current_url
        )

        coordinates = (
            extract_coordinates_from_map_url(
                current_url
            )
        )

        map_identity = (
            extract_map_identity(
                current_url
            )
        )

        # Coordinates are ideal, but a Google Maps
        # Place identity is also valuable.
        #
        # We deliberately continue through short URLs
        # because their final URL often contains the
        # Place identity.
        try:
            response = requests.get(
                current_url,
                headers={
                    "User-Agent": (
                        USER_AGENT
                    ),

                    "Accept": (
                        "text/html,"
                        "application/xhtml+xml"
                    ),
                },
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
                stream=True,
            )

        except (
            requests.RequestException
        ) as error:
            return {
                "resolved_url": (
                    current_url
                ),

                "redirect_history": (
                    history
                ),

                "coordinates": (
                    coordinates
                ),

                "map_identity": (
                    map_identity
                ),

                "error": str(
                    error
                ),
            }

        try:
            status_code = (
                response.status_code
            )

            location = (
                response.headers.get(
                    "Location"
                )
            )

        finally:
            response.close()

        if (
            status_code
            in {
                301,
                302,
                303,
                307,
                308,
            }
            and location
        ):
            next_url = urljoin(
                current_url,
                location,
            )

            if not is_map_url(
                next_url
            ):
                return {
                    "resolved_url": (
                        current_url
                    ),

                    "redirect_history": (
                        history
                    ),

                    "coordinates": (
                        coordinates
                    ),

                    "map_identity": (
                        map_identity
                    ),

                    "error": (
                        "Map redirect left the "
                        "allowed public map URL set."
                    ),
                }

            current_url = (
                next_url
            )

            continue

        # Final public map page.
        return {
            "resolved_url": (
                current_url
            ),

            "redirect_history": (
                history
            ),

            "coordinates": (
                extract_coordinates_from_map_url(
                    current_url
                )
                or coordinates
            ),

            "map_identity": (
                extract_map_identity(
                    current_url
                )
                or map_identity
            ),

            "error": None,
        }

    return {
        "resolved_url": (
            current_url
        ),

        "redirect_history": (
            history
        ),

        "coordinates": (
            extract_coordinates_from_map_url(
                current_url
            )
        ),

        "map_identity": (
            extract_map_identity(
                current_url
            )
        ),

        "error": (
            "Maximum map redirect count "
            "was reached."
        ),
    }


def calculate_name_score(
    organization,
    name_variants,
    aliases=None,
):
    aliases = (
        aliases
        or []
    )

    target_names = []
    seen_targets = set()

    for target in [
        organization,
        *aliases,
    ]:
        normalized = (
            normalize_text(
                target
            )
        )

        if (
            normalized
            and normalized
            not in seen_targets
        ):
            seen_targets.add(
                normalized
            )

            target_names.append(
                target
            )

    identity_groups = (
        organization_identity_groups(
            organization
        )
    )

    best_score = 0
    best_match = None
    best_reason = None

    for variant in (
        name_variants
    ):
        normalized_variant = (
            normalize_text(
                variant
            )
        )

        if not normalized_variant:
            continue

        variant_compact = (
            compact_name(
                variant
            )
        )

        score = 0
        reason = None

        for target in (
            target_names
        ):
            normalized_target = (
                normalize_text(
                    target
                )
            )

            target_compact = (
                compact_name(
                    target
                )
            )

            if (
                normalized_target
                == normalized_variant
                or (
                    target_compact
                    and target_compact
                    == variant_compact
                )
            ):
                score = 60

                reason = (
                    "Exact organization or alias "
                    "match found in a multilingual "
                    "public location name."
                )

                break

            if (
                normalized_target
                in normalized_variant
                or normalized_variant
                in normalized_target
            ):
                score = max(
                    score,
                    55,
                )

                reason = (
                    "Strong organization name or "
                    "alias match found in a public "
                    "location name variant."
                )

        if (
            score < 60
            and identity_groups
        ):
            variant_forms = (
                text_identity_forms(
                    variant
                )
            )

            matched_groups = [
                group

                for group
                in identity_groups

                if group
                & variant_forms
            ]

            multilingual_score = int(
                (
                    len(
                        matched_groups
                    )
                    / len(
                        identity_groups
                    )
                )
                * 42
            )

            if (
                multilingual_score
                > score
            ):
                score = (
                    multilingual_score
                )

                reason = (
                    "Transliteration-aware "
                    "organization identity tokens "
                    "match a public location "
                    "name variant."
                )

        if score > best_score:
            best_score = (
                score
            )

            best_match = (
                variant
            )

            best_reason = (
                reason
            )

    return {
        "score": (
            best_score
        ),

        "matched_name": (
            best_match
        ),

        "reason": (
            best_reason
        ),
    }


def score_official_map_reference(
    organization,
    aliases,
    reference,
    resolved,
    primary_website,
):
    resolved_url = (
        resolved.get(
            "resolved_url"
        )
    )

    if not resolved_url:
        return None

    coordinates = (
        resolved.get(
            "coordinates"
        )
    )

    map_identity = (
        resolved.get(
            "map_identity"
        )
        or ""
    )

    identity_candidates = []

    if map_identity:
        identity_candidates.append(
            map_identity
        )

    label = (
        reference.get(
            "label"
        )
        or ""
    ).strip()

    if label:
        identity_candidates.append(
            label
        )

    name_score = (
        calculate_name_score(
            organization=organization,
            name_variants=(
                identity_candidates
            ),
            aliases=aliases,
        )
    )

    website_confidence = int(
        (
            primary_website
            or {}
        ).get(
            "confidence"
        )
        or 0
    )

    evidence_level = (
        (
            primary_website
            or {}
        ).get(
            "evidence_level"
        )
        or ""
    ).upper()

    strong_map_identity = (
        name_score[
            "score"
        ]
        >= 55
    )

    # A direct map URL without explicit coordinates
    # is accepted only when its map identity strongly
    # matches the requested organization.
    #
    # This prevents generic map links from becoming
    # strong location candidates.
    if (
        not coordinates
        and not strong_map_identity
    ):
        return None

    if (
        evidence_level
        == "STRONG"
        and website_confidence >= 70
    ):
        score = 90

    elif (
        evidence_level
        == "STRONG"
        and website_confidence >= 60
    ):
        score = 87

    elif (
        evidence_level
        == "MODERATE"
        and website_confidence >= 50
    ):
        score = 82

    else:
        score = 74

    reasons = [
        (
            "A public Google Maps reference was "
            "published directly on the candidate "
            "website."
        ),
    ]

    if coordinates:
        score += 2

        reasons.append(
            "Explicit coordinates were present "
            "in the resolved public map reference."
        )

    if strong_map_identity:
        score += 6

        reasons.append(
            "The resolved Google Maps Place "
            "identity strongly matches the "
            "organization name or a multilingual "
            "organization alias."
        )

    elif map_identity:
        reasons.append(
            "A map identity was observed but was "
            "not used as independent identity proof."
        )

    if (
        reference.get(
            "context_score",
            0,
        )
        > 0
    ):
        score += 2

        reasons.append(
            "The link appears in map, location, "
            "or address context on the candidate "
            "website."
        )

    score = min(
        score,
        98,
    )

    if score >= 85:
        status = (
            "STRONG_CANDIDATE"
        )

    elif score >= 65:
        status = (
            "PROBABLE"
        )

    else:
        status = (
            "UNVERIFIED"
        )

    return {
        "confidence": (
            score
        ),

        "status": (
            status
        ),

        # 100% means:
        #
        # "This map reference was directly observed
        # on the candidate website."
        #
        # It does NOT mean absolute physical truth.
        "source_match": 100,

        "matched_name": (
            name_score[
                "matched_name"
            ]
        ),

        "map_identity": (
            map_identity
            or None
        ),

        "reason": " ".join(
            reasons
        ),
    }


def build_google_map_embed_url(
    map_identity,
    coordinates=None,
):
    if map_identity:
        query = quote_plus(
            map_identity
        )

        return (
            "https://maps.google.com/maps"
            f"?q={query}"
            "&z=18"
            "&output=embed"
        )

    if coordinates:
        latitude = (
            coordinates[
                "latitude"
            ]
        )

        longitude = (
            coordinates[
                "longitude"
            ]
        )

        return (
            "https://maps.google.com/maps"
            f"?q={latitude},{longitude}"
            "&z=18"
            "&output=embed"
        )

    return None


def build_official_map_candidate(
    organization,
    aliases,
    reference,
    resolved,
    primary_website,
):
    scoring = (
        score_official_map_reference(
            organization=organization,
            aliases=aliases,
            reference=reference,
            resolved=resolved,
            primary_website=(
                primary_website
            ),
        )
    )

    if scoring is None:
        return None

    coordinates = (
        resolved.get(
            "coordinates"
        )
    )

    latitude = None
    longitude = None

    if coordinates:
        latitude = (
            coordinates[
                "latitude"
            ]
        )

        longitude = (
            coordinates[
                "longitude"
            ]
        )

    resolved_url = (
        resolved.get(
            "resolved_url"
        )
        or reference[
            "url"
        ]
    )

    map_identity = (
        scoring[
            "map_identity"
        ]
    )

    map_embed_url = (
        build_google_map_embed_url(
            map_identity=(
                map_identity
            ),
            coordinates=(
                coordinates
            ),
        )
    )

    openstreetmap_url = None

    if (
        latitude
        and longitude
    ):
        openstreetmap_url = (
            "https://www.openstreetmap.org/"
            f"?mlat={latitude}"
            f"&mlon={longitude}"
            f"#map=18/"
            f"{latitude}/"
            f"{longitude}"
        )

    return {
        "organization": (
            organization
        ),

        "query_used": None,

        "matched_queries": [],

        "query_sources": [
            "official_map_reference"
        ],

        "website_source_pages": [
            reference[
                "source_page"
            ]
        ],

        "location_basis": (
            "DIRECT_OFFICIAL_MAP_REFERENCE"
        ),

        "location_role": (
            "WEBSITE_PUBLISHED_LOCATION"
        ),

        "location_role_basis": (
            "DIRECT_OFFICIAL_MAP_REFERENCE"
        ),

        "coordinate_basis": (
            "OFFICIAL_MAP_URL"
            if coordinates
            else "NOT_EXTRACTED"
        ),

        "name": (
            organization
        ),

        "geocoder_result_name": None,

        "matched_name": (
            scoring[
                "matched_name"
            ]
        ),

        "name_variants": (
            [
                map_identity
            ]
            if map_identity
            else []
        ),

        "display_name": (
            map_identity
            or organization
        ),

        "address": {},

        "city": None,

        "state": None,

        "country": None,

        "country_code": "",

        "postcode": None,

        # Only direct map coordinates belong here.
        #
        # Approximate Nominatim coordinates are kept
        # separately during enrichment.
        "latitude": (
            latitude
        ),

        "longitude": (
            longitude
        ),

        "fallback_geocode_latitude": None,

        "fallback_geocode_longitude": None,

        "boundingbox": [],

        "confidence": (
            scoring[
                "confidence"
            ]
        ),

        "status": (
            scoring[
                "status"
            ]
        ),

        "source_match": (
            scoring[
                "source_match"
            ]
        ),

        "reason": (
            scoring[
                "reason"
            ]
        ),

        "record_website": None,

        "record_website_root": None,

        "record_website_host": None,

        "website_match_basis": None,

        "category": (
            "website_map_reference"
        ),

        "type": (
            "official_map_reference"
        ),

        "geocoder_result_type": None,

        "map_identity": (
            map_identity
        ),

        "official_map_url": (
            resolved_url
        ),

        "official_map_source_url": (
            reference[
                "source_page"
            ]
        ),

        "official_map_original_url": (
            reference[
                "url"
            ]
        ),

        "map_redirect_history": (
            resolved.get(
                "redirect_history"
            )
            or []
        ),

        "map_embed_url": (
            map_embed_url
        ),

        "google_maps_url": (
            resolved_url
        ),

        "openstreetmap_url": (
            openstreetmap_url
        ),

        "source": (
            "Candidate website direct "
            "Google Maps reference"
        ),

        "attribution": (
            "Direct public map reference "
            "published by the candidate website."
        ),
    }


def collect_website_location_intelligence(
    primary_website,
):
    output = {
        "hints": [],
        "map_references": [],
        "pages_checked": [],
        "errors": [],
    }

    if not primary_website:
        return output

    website_root = (
        primary_website.get(
            "root_domain"
        )
        or normalize_root_domain(
            primary_website.get(
                "url"
            )
        )
    )

    website_host = (
        normalize_hostname(
            primary_website.get(
                "domain"
            )
            or primary_website.get(
                "url"
            )
        )
    )

    if not website_root:
        return output

    start_url = (
        primary_website.get(
            "url"
        )
        or (
            "https://"
            + website_root
        )
    )

    queue = [
        canonical_page_url(
            start_url
        )
    ]

    processed = set()

    all_hints = []
    seen_hints = set()

    all_map_references = []
    seen_map_references = set()

    while (
        queue
        and len(
            processed
        )
        < (
            MAX_WEBSITE_PAGES
            + 1
        )
    ):
        page_url = (
            canonical_page_url(
                queue.pop(
                    0
                )
            )
        )

        if page_url in processed:
            continue

        processed.add(
            page_url
        )

        try:
            result = (
                download_limited_html(
                    page_url
                )
            )

        except (
            requests.RequestException,
            ValueError,
        ) as error:
            output[
                "errors"
            ].append(
                {
                    "url": (
                        page_url
                    ),

                    "error": str(
                        error
                    ),
                }
            )

            continue

        response = (
            result[
                "response"
            ]
        )

        html = (
            result[
                "html"
            ]
        )

        final_url = (
            canonical_page_url(
                response.url
                or page_url
            )
        )

        final_root = (
            normalize_root_domain(
                final_url
            )
        )

        final_host = (
            normalize_hostname(
                final_url
            )
        )

        host_mismatch = bool(
            website_host
            and final_host
            and final_host
            != website_host
        )

        root_mismatch = bool(
            not website_host
            and final_root
            != website_root
        )

        if (
            host_mismatch
            or root_mismatch
        ):
            output[
                "errors"
            ].append(
                {
                    "url": (
                        page_url
                    ),

                    "error": (
                        "Page ended on a "
                        "different candidate host."
                        if website_host
                        else (
                            "Page ended on a "
                            "different root domain."
                        )
                    ),
                }
            )

            continue

        if (
            final_url
            not in output[
                "pages_checked"
            ]
        ):
            output[
                "pages_checked"
            ].append(
                final_url
            )

        page_hints = (
            extract_page_location_hints(
                html=html,
                page_url=final_url,
            )
        )

        for hint in page_hints:
            key = (
                normalize_text(
                    hint[
                        "value"
                    ]
                )
            )

            if (
                key
                and key
                not in seen_hints
            ):
                seen_hints.add(
                    key
                )

                all_hints.append(
                    hint
                )

        page_map_references = (
            extract_official_map_references(
                html=html,
                page_url=final_url,
            )
        )

        for reference in (
            page_map_references
        ):
            key = (
                reference[
                    "url"
                ]
            )

            if (
                key
                and key
                not in seen_map_references
            ):
                seen_map_references.add(
                    key
                )

                all_map_references.append(
                    reference
                )

        if len(processed) == 1:
            extra_pages = (
                discover_location_pages(
                    html=html,
                    base_url=final_url,
                    website_root=(
                        website_root
                    ),
                    website_host=(
                        website_host
                    ),
                )
            )

            for extra_url in (
                extra_pages
            ):
                extra_url = (
                    canonical_page_url(
                        extra_url
                    )
                )

                if (
                    extra_url
                    not in processed
                    and extra_url
                    not in queue
                ):
                    queue.append(
                        extra_url
                    )

    all_map_references.sort(
        key=lambda item: (
            item.get(
                "context_score",
                0,
            ),

            1
            if item.get(
                "element_type"
            ) == "iframe"
            else 0,
        ),

        reverse=True,
    )

    output[
        "hints"
    ] = all_hints[
        :MAX_WEBSITE_LOCATION_HINTS
    ]

    output[
        "map_references"
    ] = all_map_references[
        :MAX_MAP_REFERENCES
    ]

    return output


def collect_website_location_hints(
    primary_website,
):
    intelligence = (
        collect_website_location_intelligence(
            primary_website
        )
    )

    return {
        "hints": (
            intelligence[
                "hints"
            ]
        ),

        "pages_checked": (
            intelligence[
                "pages_checked"
            ]
        ),

        "errors": (
            intelligence[
                "errors"
            ]
        ),
    }


def build_location_query_plan(
    aliases,
    website_hints,
):
    plan = []
    seen = set()

    def add_query(
        value,
        source,
        page_url=None,
    ):
        value = (
            value
            or ""
        ).strip()

        if not value:
            return

        key = (
            normalize_text(
                value
            )
        )

        if (
            not key
            or key in seen
        ):
            return

        seen.add(
            key
        )

        plan.append(
            {
                "query": (
                    value
                ),

                "source": (
                    source
                ),

                "page_url": (
                    page_url
                ),
            }
        )

    for alias in aliases:
        add_query(
            alias,
            "organization_alias",
        )

    for hint in (
        website_hints
    ):
        add_query(
            hint.get(
                "value"
            ),

            "website_location_hint",

            page_url=hint.get(
                "page_url"
            ),
        )

    return plan[
        :MAX_LOCATION_QUERIES
    ]


def calculate_address_query_score(
    matched_queries,
    result,
):
    display_name = (
        result.get(
            "display_name"
        )
        or ""
    )

    result_tokens = (
        address_tokens(
            display_name
        )
    )

    if not result_tokens:
        return {
            "score": 0,
            "reason": None,
        }

    best_ratio = 0.0

    for query in (
        matched_queries
        or []
    ):
        query_tokens = (
            address_tokens(
                query
            )
        )

        if not query_tokens:
            continue

        overlap = (
            query_tokens
            & result_tokens
        )

        ratio = (
            len(
                overlap
            )
            / len(
                query_tokens
            )
        )

        best_ratio = max(
            best_ratio,
            ratio,
        )

    if best_ratio >= 0.75:
        return {
            "score": 14,

            "reason": (
                "The geocoded result strongly "
                "matches the website-provided "
                "address text."
            ),
        }

    if best_ratio >= 0.5:
        return {
            "score": 10,

            "reason": (
                "The geocoded result moderately "
                "matches the website-provided "
                "address text."
            ),
        }

    if best_ratio >= 0.3:
        return {
            "score": 6,

            "reason": (
                "The geocoded result partially "
                "matches the website-provided "
                "address text."
            ),
        }

    return {
        "score": 0,

        "reason": (
            "The geocoder returned a nearby "
            "geographic result, but textual "
            "address agreement was limited."
        ),
    }


def website_hint_base_score(
    primary_website,
):
    if not primary_website:
        return 45

    confidence = int(
        primary_website.get(
            "confidence"
        )
        or 0
    )

    level = (
        primary_website.get(
            "evidence_level"
        )
        or ""
    ).upper()

    if (
        level == "STRONG"
        and confidence >= 70
    ):
        return 70

    if (
        level == "STRONG"
        and confidence >= 60
    ):
        return 65

    if (
        level == "MODERATE"
        and confidence >= 50
    ):
        return 60

    if confidence >= 50:
        return 55

    return 45


def calculate_location_confidence(
    organization,
    result,
    website_root,
    aliases=None,
    matched_queries=None,
    query_sources=None,
    primary_website=None,
):
    matched_queries = (
        matched_queries
        or []
    )

    query_sources = (
        query_sources
        or []
    )

    name_variants = (
        extract_name_variants(
            result
        )
    )

    name_result = (
        calculate_name_score(
            organization,
            name_variants,
            aliases=aliases,
        )
    )

    score = (
        name_result[
            "score"
        ]
    )

    reasons = []

    if name_result[
        "reason"
    ]:
        reasons.append(
            name_result[
                "reason"
            ]
        )

    result_website = (
        get_result_website(
            result
        )
    )

    result_website_root = (
        normalize_root_domain(
            result_website
        )
    )

    result_website_host = (
        normalize_hostname(
            result_website
        )
    )

    candidate_website_host = (
        normalize_hostname(
            (
                primary_website
                or {}
            ).get(
                "domain"
            )
            or (
                primary_website
                or {}
            ).get(
                "url"
            )
        )
    )

    website_host_matches_record = bool(
        candidate_website_host
        and result_website_host
        and result_website_host
        == candidate_website_host
    )

    website_root_matches_record = bool(
        website_root
        and result_website_root
        and result_website_root
        == website_root
    )

    if (
        candidate_website_host
        and result_website_host
    ):
        website_matches_record = (
            website_host_matches_record
        )

        website_match_basis = (
            "EXACT_CANDIDATE_HOST"
            if website_matches_record
            else None
        )

    else:
        website_matches_record = (
            website_root_matches_record
        )

        website_match_basis = (
            "REGISTRABLE_ROOT_FALLBACK"
            if website_matches_record
            else None
        )

    if website_matches_record:
        if (
            website_match_basis
            == "EXACT_CANDIDATE_HOST"
        ):
            score += 35

            reasons.append(
                "Location record website host "
                "matches the observed organization "
                "website host."
            )

        else:
            score += 25

            reasons.append(
                "Location record website shares "
                "the discovered registrable root "
                "domain. Exact subdomain identity "
                "was not available for comparison."
            )

    from_website_hint = (
        "website_location_hint"
        in query_sources
    )

    if from_website_hint:
        score = max(
            score,

            website_hint_base_score(
                primary_website
            ),
        )

        reasons.append(
            "Location information was "
            "passively extracted from the "
            "candidate website and then "
            "geocoded."
        )

        address_result = (
            calculate_address_query_score(
                matched_queries,
                result,
            )
        )

        score += (
            address_result[
                "score"
            ]
        )

        if address_result[
            "reason"
        ]:
            reasons.append(
                address_result[
                    "reason"
                ]
            )

    category = (
        result.get(
            "category"
        )
        or result.get(
            "class"
        )
        or ""
    ).lower()

    result_type = (
        result.get(
            "type"
        )
        or ""
    ).lower()

    organization_types = {
        "university",
        "college",
        "school",
        "office",
        "company",
        "government",
        "hospital",
    }

    if (
        result_type
        in organization_types
        and (
            name_result[
                "score"
            ] > 0

            or website_matches_record
        )
    ):
        score += 5

        reasons.append(
            "Location object type is "
            "consistent with the organization."
        )

    importance = (
        result.get(
            "importance"
        )
    )

    try:
        importance = float(
            importance
            or 0
        )

    except (
        TypeError,
        ValueError,
    ):
        importance = 0.0

    importance = max(
        0.0,

        min(
            importance,
            1.0,
        ),
    )

    importance_score = int(
        importance
        * 5
    )

    score += (
        importance_score
    )

    if importance_score:
        reasons.append(
            "Public map prominence provides "
            "limited geographic support."
        )

    address_only = (
        from_website_hint
        and name_result[
            "score"
        ] == 0
        and not website_matches_record
    )

    if address_only:
        score = min(
            score,
            84,
        )

        reasons.append(
            "The returned map object name "
            "was not treated as organization "
            "identity because it did not "
            "match the organization or "
            "candidate website."
        )

    standalone_map_identity = (
        not from_website_hint
    )

    if standalone_map_identity:
        score = min(
            score,
            84,
        )

        reasons.append(
            "This is a standalone public map "
            "identity record. Name and website "
            "agreement can support association "
            "with the organization, but the "
            "record does not establish whether "
            "the place is a headquarters, main "
            "office, branch, campus, store, or "
            "another location role."
        )

        location_role = (
            "UNSPECIFIED_PUBLIC_LOCATION"
        )

        location_role_basis = (
            "MAP_RECORD_ROLE_NOT_ESTABLISHED"
        )

    else:
        location_role = (
            "WEBSITE_PUBLISHED_LOCATION"
        )

        location_role_basis = (
            "WEBSITE_LOCATION_HINT"
        )

    score = min(
        score,
        98,
    )

    if score >= 85:
        status = (
            "STRONG_CANDIDATE"
        )

    elif score >= 65:
        status = (
            "PROBABLE"
        )

    else:
        status = (
            "UNVERIFIED"
        )

    return {
        "confidence": (
            score
        ),

        "status": (
            status
        ),

        "reason": " ".join(
            reasons
        ),

        "matched_name": (
            name_result[
                "matched_name"
            ]
        ),

        "name_variants": (
            name_variants
        ),

        "record_website": (
            result_website
        ),

        "record_website_root": (
            result_website_root
        ),

        "record_website_host": (
            result_website_host
        ),

        "website_match_basis": (
            website_match_basis
        ),

        "location_role": (
            location_role
        ),

        "location_role_basis": (
            location_role_basis
        ),

        "category": (
            category
        ),

        "type": (
            result_type
        ),

        "address_only": (
            address_only
        ),
    }


def extract_city(
    address,
):
    for key in (
        "city",
        "town",
        "municipality",
        "village",
        "county",
    ):
        value = (
            address.get(
                key
            )
        )

        if value:
            return value

    return None


def build_location_result(
    organization,
    result,
    website_root,
    aliases=None,
    matched_queries=None,
    query_sources=None,
    source_pages=None,
    primary_website=None,
):
    address = (
        result.get(
            "address"
        )
        or {}
    )

    scoring = (
        calculate_location_confidence(
            organization=organization,
            result=result,
            website_root=website_root,
            aliases=aliases,

            matched_queries=(
                matched_queries
            ),

            query_sources=(
                query_sources
            ),

            primary_website=(
                primary_website
            ),
        )
    )

    latitude = str(
        result.get(
            "lat"
        )
        or ""
    )

    longitude = str(
        result.get(
            "lon"
        )
        or ""
    )

    coordinate_query = (
        quote_plus(
            f"{latitude},"
            f"{longitude}"
        )
    )

    geocoder_result_name = (
        extract_result_name(
            result
        )
    )

    if scoring[
        "address_only"
    ]:
        public_name = (
            organization
        )

        public_type = (
            "geocoded_address"
        )

        source = (
            "Candidate website address "
            "+ OpenStreetMap / "
            "Nominatim geocoding"
        )

        location_basis = (
            "WEBSITE_ADDRESS_GEOCODE"
        )

    else:
        public_name = (
            geocoder_result_name
        )

        public_type = (
            scoring[
                "type"
            ]
        )

        source = (
            "OpenStreetMap / "
            "Nominatim"
        )

        location_basis = (
            "MAP_IDENTITY_RECORD"
        )

    return {
        "organization": (
            organization
        ),

        "query_used": (
            matched_queries[0]
            if matched_queries
            else None
        ),

        "matched_queries": (
            matched_queries
            or []
        ),

        "query_sources": (
            query_sources
            or []
        ),

        "website_source_pages": (
            source_pages
            or []
        ),

        "location_basis": (
            location_basis
        ),

        "location_role": (
            scoring[
                "location_role"
            ]
        ),

        "location_role_basis": (
            scoring[
                "location_role_basis"
            ]
        ),

        "coordinate_basis": (
            "NOMINATIM_GEOCODE"
        ),

        "name": (
            public_name
        ),

        "geocoder_result_name": (
            geocoder_result_name
        ),

        "matched_name": (
            scoring[
                "matched_name"
            ]
        ),

        "name_variants": (
            scoring[
                "name_variants"
            ]
        ),

        "display_name": (
            result.get(
                "display_name"
            )
            or ""
        ),

        "address": (
            address
        ),

        "city": (
            extract_city(
                address
            )
        ),

        "state": (
            address.get(
                "state"
            )
            or address.get(
                "province"
            )
        ),

        "country": (
            address.get(
                "country"
            )
        ),

        "country_code": (
            address.get(
                "country_code"
            )
            or ""
        ).upper(),

        "postcode": (
            address.get(
                "postcode"
            )
        ),

        "latitude": (
            latitude
        ),

        "longitude": (
            longitude
        ),

        "fallback_geocode_latitude": None,

        "fallback_geocode_longitude": None,

        "boundingbox": (
            result.get(
                "boundingbox"
            )
            or []
        ),

        "confidence": (
            scoring[
                "confidence"
            ]
        ),

        "status": (
            scoring[
                "status"
            ]
        ),

        "source_match": None,

        "reason": (
            scoring[
                "reason"
            ]
        ),

        "record_website": (
            scoring[
                "record_website"
            ]
        ),

        "record_website_root": (
            scoring[
                "record_website_root"
            ]
        ),

        "record_website_host": (
            scoring[
                "record_website_host"
            ]
        ),

        "website_match_basis": (
            scoring[
                "website_match_basis"
            ]
        ),

        "category": (
            scoring[
                "category"
            ]
        ),

        "type": (
            public_type
        ),

        "geocoder_result_type": (
            scoring[
                "type"
            ]
        ),

        "map_identity": None,

        "official_map_url": None,

        "official_map_source_url": None,

        "official_map_original_url": None,

        "map_redirect_history": [],

        "map_embed_url": (
            "https://maps.google.com/maps"
            f"?q={coordinate_query}"
            "&z=18"
            "&output=embed"
        ),

        "google_maps_url": (
            "https://www.google.com/maps/"
            "search/?api=1&query="
            f"{coordinate_query}"
        ),

        "openstreetmap_url": (
            "https://www.openstreetmap.org/"
            f"?mlat={latitude}"
            f"&mlon={longitude}"
            f"#map=18/"
            f"{latitude}/"
            f"{longitude}"
        ),

        "source": (
            source
        ),

        "attribution": (
            "Map data © OpenStreetMap "
            "contributors"
        ),
    }


def location_result_key(
    result,
):
    osm_type = str(
        result.get(
            "osm_type"
        )
        or ""
    )

    osm_id = str(
        result.get(
            "osm_id"
        )
        or ""
    )

    if (
        osm_type
        and osm_id
    ):
        return (
            f"osm:"
            f"{osm_type}:"
            f"{osm_id}"
        )

    place_id = str(
        result.get(
            "place_id"
        )
        or ""
    )

    if place_id:
        return (
            "place:"
            + place_id
        )

    return (
        "fallback:"
        + str(
            result.get(
                "lat"
            )
            or ""
        )
        + ":"
        + str(
            result.get(
                "lon"
            )
            or ""
        )
        + ":"
        + normalize_text(
            result.get(
                "display_name"
            )
            or ""
        )
    )


def metadata_matches_official_map(
    official_candidate,
    metadata_candidate,
):
    map_identity = (
        official_candidate.get(
            "map_identity"
        )
        or ""
    )

    organization = (
        official_candidate.get(
            "organization"
        )
        or ""
    )

    map_tokens = set(
        normalize_tokens(
            map_identity
        )
    )

    organization_tokens = set(
        normalize_tokens(
            organization
        )
    )

    # Tokens present in the map identity but not
    # in the organization name are treated as
    # location evidence.
    #
    # Example:
    #   Alnaji University, Baghdad
    # becomes:
    #   {"baghdad"}
    location_tokens = (
        map_tokens
        - organization_tokens
    )

    metadata_parts = [
        metadata_candidate.get(
            "display_name"
        ),
        metadata_candidate.get(
            "city"
        ),
        metadata_candidate.get(
            "state"
        ),
        metadata_candidate.get(
            "country"
        ),
    ]

    address = metadata_candidate.get(
        "address"
    )

    if isinstance(
        address,
        dict,
    ):
        metadata_parts.extend(
            value
            for value in address.values()
            if isinstance(
                value,
                str,
            )
        )

    elif isinstance(
        address,
        str,
    ):
        metadata_parts.append(
            address
        )

    metadata_text = " ".join(
        str(part)
        for part in metadata_parts
        if part
    )

    metadata_tokens = set(
        normalize_tokens(
            metadata_text
        )
    )

    if (
        location_tokens
        and location_tokens
        & metadata_tokens
    ):
        return True

    # When the official map contains direct
    # coordinates, geocoder metadata may also be
    # accepted when it resolves to approximately
    # the same area. This supports map identities
    # that contain only the organization name.
    try:
        official_latitude = float(
            official_candidate.get(
                "latitude"
            )
        )
        official_longitude = float(
            official_candidate.get(
                "longitude"
            )
        )
        metadata_latitude = float(
            metadata_candidate.get(
                "latitude"
            )
        )
        metadata_longitude = float(
            metadata_candidate.get(
                "longitude"
            )
        )

    except (
        TypeError,
        ValueError,
    ):
        return False

    return (
        abs(
            official_latitude
            - metadata_latitude
        )
        <= 0.20
        and abs(
            official_longitude
            - metadata_longitude
        )
        <= 0.20
    )


def enrich_official_candidate(
    official_candidate,
    geocoded_candidates,
):
    if not official_candidate:
        return None

    if not geocoded_candidates:
        official_candidate[
            "metadata_enrichment_status"
        ] = "NO_GEOCODER_METADATA"

        return official_candidate

    compatible_candidates = [
        candidate

        for candidate
        in geocoded_candidates

        if metadata_matches_official_map(
            official_candidate,
            candidate,
        )
    ]

    if not compatible_candidates:
        official_candidate[
            "metadata_enrichment_status"
        ] = (
            "REJECTED_LOCATION_CONFLICT"
        )

        return official_candidate

    best_metadata = None

    for candidate in (
        compatible_candidates
    ):
        if (
            candidate.get(
                "location_basis"
            )
            == "WEBSITE_ADDRESS_GEOCODE"
        ):
            best_metadata = (
                candidate
            )

            break

    if best_metadata is None:
        best_metadata = (
            compatible_candidates[
                0
            ]
        )

    # Nominatim is used only for broad metadata
    # such as city, region and country after the
    # metadata has passed location consistency
    # validation against the official map.
    #
    # Its coordinates do NOT overwrite the
    # direct Google Maps reference.
    for field in (
        "city",
        "state",
        "country",
        "country_code",
        "postcode",
    ):
        if (
            not official_candidate.get(
                field
            )
            and best_metadata.get(
                field
            )
        ):
            official_candidate[
                field
            ] = (
                best_metadata[
                    field
                ]
            )

    if (
        not official_candidate.get(
            "address"
        )
        and best_metadata.get(
            "address"
        )
    ):
        official_candidate[
            "address"
        ] = (
            best_metadata[
                "address"
            ]
        )

    # Keep approximate geocoder coordinates
    # separately for audit/debug purposes only.
    official_candidate[
        "fallback_geocode_latitude"
    ] = best_metadata.get(
        "latitude"
    )

    official_candidate[
        "fallback_geocode_longitude"
    ] = best_metadata.get(
        "longitude"
    )

    official_candidate[
        "metadata_enrichment_status"
    ] = "ACCEPTED_CONSISTENT_GEOCODER_MATCH"

    return official_candidate


def discover_public_location(
    organization,
    primary_website=None,
):
    organization = (
        organization
        or ""
    ).strip()

    if not organization:
        return None

    website_root = None
    website_host = None

    if primary_website:
        website_root = (
            primary_website.get(
                "root_domain"
            )
            or normalize_root_domain(
                primary_website.get(
                    "url"
                )
            )
        )

        website_host = (
            normalize_hostname(
                primary_website.get(
                    "domain"
                )
                or primary_website.get(
                    "url"
                )
            )
        )

    cache_website_identity = (
        website_host
        or website_root
    )

    cached = (
        get_cached_result(
            organization,
            cache_website_identity,
        )
    )

    if cached is not None:
        return cached

    aliases = (
        build_organization_aliases(
            organization=organization,
            website_root=website_root,
        )
    )

    website_intelligence = (
        collect_website_location_intelligence(
            primary_website
        )
    )

    website_hints = (
        website_intelligence[
            "hints"
        ]
    )

    map_references = (
        website_intelligence[
            "map_references"
        ]
    )

    map_reference_results = []
    official_map_candidates = []

    for reference in (
        map_references
    ):
        resolved = (
            resolve_public_map_reference(
                reference[
                    "url"
                ]
            )
        )

        result_record = {
            **reference,

            "resolved_url": (
                resolved.get(
                    "resolved_url"
                )
            ),

            "coordinates": (
                resolved.get(
                    "coordinates"
                )
            ),

            "map_identity": (
                resolved.get(
                    "map_identity"
                )
            ),

            "redirect_history": (
                resolved.get(
                    "redirect_history"
                )
                or []
            ),

            "error": (
                resolved.get(
                    "error"
                )
            ),
        }

        map_reference_results.append(
            result_record
        )

        candidate = (
            build_official_map_candidate(
                organization=organization,
                aliases=aliases,
                reference=reference,
                resolved=resolved,
                primary_website=(
                    primary_website
                ),
            )
        )

        if candidate:
            official_map_candidates.append(
                candidate
            )

    official_map_candidates.sort(
        key=lambda item: (
            item[
                "confidence"
            ]
        ),
        reverse=True,
    )

    query_plan = (
        build_location_query_plan(
            aliases=aliases,
            website_hints=(
                website_hints
            ),
        )
    )

    raw_results = {}
    query_errors = []

    for query_item in (
        query_plan
    ):
        query = (
            query_item[
                "query"
            ]
        )

        params = {
            "q": (
                query
            ),

            "format": (
                "jsonv2"
            ),

            "addressdetails": 1,

            "extratags": 1,

            "namedetails": 1,

            "accept-language": (
                "en,ar"
            ),

            "limit": 5,

            "dedupe": 1,
        }

        try:
            results = (
                rate_limited_request(
                    params
                )
            )

        except (
            requests.RequestException,
            ValueError,
        ) as error:
            query_errors.append(
                {
                    "query": (
                        query
                    ),

                    "source": (
                        query_item[
                            "source"
                        ]
                    ),

                    "error": (
                        str(
                            error
                        )
                    ),
                }
            )

            continue

        for result in results:
            key = (
                location_result_key(
                    result
                )
            )

            if (
                key
                not in raw_results
            ):
                raw_results[
                    key
                ] = {
                    "result": (
                        result
                    ),

                    "queries": [],

                    "query_sources": [],

                    "source_pages": [],
                }

            entry = (
                raw_results[
                    key
                ]
            )

            if (
                query
                not in entry[
                    "queries"
                ]
            ):
                entry[
                    "queries"
                ].append(
                    query
                )

            source = (
                query_item[
                    "source"
                ]
            )

            if (
                source
                not in entry[
                    "query_sources"
                ]
            ):
                entry[
                    "query_sources"
                ].append(
                    source
                )

            page_url = (
                query_item.get(
                    "page_url"
                )
            )

            if (
                page_url
                and page_url
                not in entry[
                    "source_pages"
                ]
            ):
                entry[
                    "source_pages"
                ].append(
                    page_url
                )

    geocoded_candidates = []

    for entry in (
        raw_results.values()
    ):
        candidate = (
            build_location_result(
                organization=organization,

                result=entry[
                    "result"
                ],

                website_root=website_root,

                aliases=aliases,

                matched_queries=entry[
                    "queries"
                ],

                query_sources=entry[
                    "query_sources"
                ],

                source_pages=entry[
                    "source_pages"
                ],

                primary_website=(
                    primary_website
                ),
            )
        )

        geocoded_candidates.append(
            candidate
        )

    geocoded_candidates.sort(
        key=lambda item: (
            item[
                "confidence"
            ]
        ),
        reverse=True,
    )

    best_official_map = (
        official_map_candidates[
            0
        ]
        if official_map_candidates
        else None
    )

    if best_official_map:
        best_official_map = (
            enrich_official_candidate(
                best_official_map,
                geocoded_candidates,
            )
        )

    candidates = [
        *official_map_candidates,
        *geocoded_candidates,
    ]

    candidates.sort(
        key=lambda item: (
            item[
                "confidence"
            ],

            1
            if (
                item[
                    "location_basis"
                ]
                == "DIRECT_OFFICIAL_MAP_REFERENCE"
            )
            else 0,
        ),
        reverse=True,
    )

    # Direct map reference published by the
    # candidate website always takes priority
    # over approximate address geocoding when
    # its map identity passes identity matching.
    if best_official_map:
        best_candidate = (
            best_official_map
        )

    else:
        best_candidate = (
            geocoded_candidates[
                0
            ]
            if geocoded_candidates
            else None
        )

    output = {
        "query": (
            organization
        ),

        "queries": [
            item[
                "query"
            ]

            for item
            in query_plan
        ],

        "query_plan": (
            query_plan
        ),

        "aliases": (
            aliases
        ),

        "website_root": (
            website_root
        ),

        "website_host": (
            website_host
        ),

        "website_location_hints": (
            website_hints
        ),

        "website_map_references": (
            map_reference_results
        ),

        "website_pages_checked": (
            website_intelligence[
                "pages_checked"
            ]
        ),

        "website_errors": (
            website_intelligence[
                "errors"
            ]
        ),

        "best_candidate": (
            best_candidate
        ),

        "official_map_candidates": (
            official_map_candidates
        ),

        "geocoded_candidates": (
            geocoded_candidates
        ),

        "candidates": (
            candidates
        ),

        "query_errors": (
            query_errors
        ),

        "generated_at": (
            utc_now()
        ),

        "source": (
            "Candidate website direct map "
            "references + OpenStreetMap / "
            "Nominatim metadata fallback"
        ),

        "attribution": (
            "Public-source location intelligence. "
            "Direct map references are retained "
            "as published by the candidate website; "
            "OpenStreetMap data © OpenStreetMap "
            "contributors."
        ),
    }

    cache_result(
        organization,
        cache_website_identity,
        output,
    )

    return output
