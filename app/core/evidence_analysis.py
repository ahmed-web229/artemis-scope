import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse

import requests
import tldextract
from bs4 import BeautifulSoup

from app.database.db import (
    add_evidence,
    get_assets,
    update_asset_evidence,
)


USER_AGENT = (
    "ARTEMIS-Scope/0.1 "
    "(Passive External Intelligence Assessment)"
)

MAX_RESPONSE_BYTES = 512 * 1024
MAX_REDIRECTS = 3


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


def organization_tokens(text):
    words = re.findall(
        r"[a-zA-Z0-9]+",
        text.lower(),
    )

    return [
        word
        for word in words
        if len(word) >= 3
        and word not in STOP_WORDS
    ]


def get_root_domain(hostname):
    extracted = tldextract.extract(
        hostname
    )

    return (
        extracted.top_domain_under_public_suffix
        or hostname
    ).lower()


def hostname_is_public(hostname):
    try:
        results = socket.getaddrinfo(
            hostname,
            None,
        )
    except socket.gaierror:
        return False

    addresses = set()

    for result in results:
        address = result[4][0]

        try:
            ip = ipaddress.ip_address(
                address
            )
        except ValueError:
            continue

        addresses.add(ip)

    if not addresses:
        return False

    for ip in addresses:
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False

    return True


def safe_request(url):
    current_url = url

    session = requests.Session()

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": (
            "text/html,"
            "application/xhtml+xml"
        ),
    }

    for _ in range(MAX_REDIRECTS + 1):
        parsed = urlparse(
            current_url
        )

        hostname = (
            parsed.hostname
            or ""
        ).lower()

        if not hostname:
            raise requests.RequestException(
                "URL does not contain a valid hostname."
            )

        if not hostname_is_public(
            hostname
        ):
            raise requests.RequestException(
                "Destination is not a public Internet host."
            )

        response = session.get(
            current_url,
            headers=headers,
            timeout=8,
            allow_redirects=False,
            stream=True,
        )

        if response.status_code not in {
            301,
            302,
            303,
            307,
            308,
        }:
            return response

        location = response.headers.get(
            "Location"
        )

        if not location:
            return response

        next_url = urljoin(
            current_url,
            location,
        )

        next_parsed = urlparse(
            next_url
        )

        next_hostname = (
            next_parsed.hostname
            or ""
        ).lower()

        if not next_hostname:
            raise requests.RequestException(
                "Redirect does not contain a valid hostname."
            )

        if not hostname_is_public(
            next_hostname
        ):
            raise requests.RequestException(
                "Redirect destination is not public."
            )

        current_url = next_url

    raise requests.RequestException(
        "Too many redirects."
    )


def download_limited_html(url):
    response = safe_request(
        url
    )

    content_type = response.headers.get(
        "Content-Type",
        "",
    ).lower()

    if "text/html" not in content_type:
        return {
            "response": response,
            "html": "",
        }

    chunks = []
    total = 0

    for chunk in response.iter_content(
        chunk_size=16384
    ):
        if not chunk:
            continue

        remaining = (
            MAX_RESPONSE_BYTES
            - total
        )

        if remaining <= 0:
            break

        if len(chunk) > remaining:
            chunk = chunk[:remaining]

        chunks.append(chunk)

        total += len(chunk)

        if total >= MAX_RESPONSE_BYTES:
            break

    encoding = (
        response.encoding
        or "utf-8"
    )

    html = b"".join(
        chunks
    ).decode(
        encoding,
        errors="replace",
    )

    return {
        "response": response,
        "html": html,
    }


def inspect_candidate(
    organization,
    asset,
):
    # Preserve the exact observed candidate host first.
    #
    # A regional or organizational subdomain can carry
    # important identity context, for example:
    #
    #     iq.example.com
    #
    # Falling back to the registrable root too early would
    # incorrectly inspect example.com instead.
    hostname = (
        asset["value"]
        or asset["root_domain"]
    ).lower()

    if not hostname_is_public(
        hostname
    ):
        return {
            "score": 0,
            "level": "NO_EVIDENCE",
            "reason": (
                "Hostname could not be safely "
                "resolved to public Internet addresses."
            ),
            "source_url": None,
        }

    candidate_root = get_root_domain(
        hostname
    )

    urls = [
        f"https://{hostname}",
        f"http://{hostname}",
    ]

    last_error = None

    for url in urls:
        try:
            result = download_limited_html(
                url
            )

            response = result[
                "response"
            ]

            html = result[
                "html"
            ]

            final_url = response.url

            final_hostname = (
                urlparse(
                    final_url
                ).hostname
                or ""
            ).lower()

            final_root = (
                get_root_domain(
                    final_hostname
                )
                if final_hostname
                else ""
            )

            score = 0
            reasons = []

            if response.status_code < 400:
                score += 10

                reasons.append(
                    "Homepage returned a "
                    "successful HTTP response."
                )

            if final_url.startswith(
                "https://"
            ):
                score += 10

                reasons.append(
                    "HTTPS endpoint was reachable."
                )

            if (
                final_root
                == candidate_root
            ):
                score += 20

                reasons.append(
                    "Final destination remained "
                    "on the candidate root domain."
                )

            else:
                reasons.append(
                    "Request ended on a "
                    "different root domain."
                )

            title = ""
            visible_text = ""

            if html:
                soup = BeautifulSoup(
                    html,
                    "html.parser",
                )

                if soup.title:
                    title = soup.title.get_text(
                        " ",
                        strip=True,
                    )

                visible_text = soup.get_text(
                    " ",
                    strip=True,
                )

            organization_lower = (
                organization.lower()
            )

            title_lower = title.lower()

            text_lower = (
                visible_text.lower()
            )

            if (
                organization_lower
                in title_lower
            ):
                score += 25

                reasons.append(
                    "Exact organization name "
                    "appears in the page title."
                )

            elif (
                organization_lower
                in text_lower
            ):
                score += 15

                reasons.append(
                    "Exact organization name "
                    "appears on the homepage."
                )

            tokens = organization_tokens(
                organization
            )

            if tokens:
                matched_tokens = sum(
                    1
                    for token in tokens
                    if (
                        token in title_lower
                        or token in text_lower
                    )
                )

                token_ratio = (
                    matched_tokens
                    / len(tokens)
                )

                score += int(
                    token_ratio
                    * 20
                )

                if matched_tokens:
                    reasons.append(
                        "Organization identity "
                        "tokens were observed "
                        "in homepage content."
                    )

            if (
                asset["confidence"]
                >= 80
            ):
                score += 10

                reasons.append(
                    "Prior correlation confidence "
                    "was high."
                )

            score = min(
                score,
                100,
            )

            if score >= 70:
                level = "STRONG"

            elif score >= 45:
                level = "MODERATE"

            elif score > 0:
                level = "WEAK"

            else:
                level = "NO_EVIDENCE"

            return {
                "score": score,
                "level": level,
                "reason": " ".join(
                    reasons
                ),
                "source_url": final_url,
            }

        except requests.RequestException as error:
            last_error = str(
                error
            )

    return {
        "score": 0,
        "level": "NO_EVIDENCE",
        "reason": (
            "Homepage evidence could not "
            "be collected safely. "
            f"Last error: {last_error}"
        ),
        "source_url": None,
    }


def analyze_assessment_evidence(
    assessment_id,
    organization,
):
    assets = get_assets(
        assessment_id
    )

    candidates = [
        asset
        for asset in assets
        if asset["classification"]
        == "ORGANIZATION_CANDIDATE"
    ]

    counters = {
        "processed": 0,
        "strong": 0,
        "moderate": 0,
        "weak": 0,
        "no_evidence": 0,
    }

    for asset in candidates:
        result = inspect_candidate(
            organization=organization,
            asset=asset,
        )

        update_asset_evidence(
            asset_id=asset["id"],
            evidence_score=result[
                "score"
            ],
            evidence_level=result[
                "level"
            ],
        )

        add_evidence(
            assessment_id=assessment_id,
            asset_id=asset["id"],
            source=(
                "Passive Homepage "
                "Identity Check"
            ),
            source_url=result[
                "source_url"
            ],
            reason=result[
                "reason"
            ],
        )

        counters[
            "processed"
        ] += 1

        level = result[
            "level"
        ]

        if level == "STRONG":
            counters["strong"] += 1

        elif level == "MODERATE":
            counters[
                "moderate"
            ] += 1

        elif level == "WEAK":
            counters["weak"] += 1

        else:
            counters[
                "no_evidence"
            ] += 1

    return counters
