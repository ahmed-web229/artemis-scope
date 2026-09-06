import os
from pathlib import Path
from dotenv import load_dotenv
from flask import (
    Flask,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)

from app.core.assessment import (
    create_assessment,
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

from app.core.full_assessment import (
    execute_full_assessment,
)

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
    get_dashboard_stats,
    get_findings,
    get_public_accounts,
    init_database,
    update_assessment_status,
)

from app.modules.identity.discovery import (
    discover_organization_identity,
)

from app.reporting.report import (
    build_report_context,
    save_report_html,
)

# Explicitly load the .env file from the nested app/database/ directory
env_path = Path("app/database/.env")
load_dotenv(dotenv_path=env_path)

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", default="1020304050")  # flask needs a secret key for session management without it you will get a runtime error or it will give false positive errors when trying to use the session object. This is a security measure to prevent tampering with session data. The secret key is used to sign the session cookie, ensuring that the data stored in the session cannot be modified by the client. If you don't set a secret key, Flask will raise an error when you try to use sessions. 


@app.route("/")
def index():
    return render_template(
        "index.html",
        error=None,
        organization="",
    )


@app.route(
    "/assessment/start",
    methods=["POST"],
)
def start_assessment():
    organization = request.form.get(
        "organization",
        "",
    ).strip()

    authorized = (
        request.form.get(
            "authorization"
        )
        == "on"
    )

    try:
        assessment_id = create_assessment(
            organization=organization,
            authorized=authorized,
        )

    except ValueError as error:
        return render_template(
            "index.html",
            error=str(error),
            organization=organization,
        ), 400

    return redirect(
        url_for(
            "assessment_dashboard",
            assessment_id=assessment_id,
        )
    )


@app.route(
    "/assessment/<assessment_id>",
)
def assessment_dashboard(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        return "Assessment not found.", 404

    primary_website = (
        get_primary_website(
            assessment_id
        )
    )

    public_location = None

    if assessment["status"] in {
        "LOCATION_READY",
        "FINDINGS_READY",
    }:
        try:
            public_location = (
                discover_public_location(
                    organization=assessment[
                        "organization"
                    ],
                    primary_website=primary_website,
                )
            )

        except Exception:
            public_location = None

    return render_template(
        "dashboard.html",

        assessment=assessment,

        stats=get_dashboard_stats(
            assessment_id
        ),

        assets=get_assets(
            assessment_id
        ),

        public_accounts=get_public_accounts(
            assessment_id
        ),

        authoritative_references=(
            get_authoritative_references(
                assessment_id
            )
        ),

        findings=get_findings(
            assessment_id
        ),

        primary_website=primary_website,

        public_location=public_location,

        message=request.args.get(
            "message"
        ),

        error=request.args.get(
            "error"
        ),
    )


@app.route(
    "/assessment/<assessment_id>/full/run",
    methods=["POST"],
)
def run_full_assessment(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        return "Assessment not found.", 404

    if not assessment["authorized"]:
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error="Authorization is required.",
            )
        )

    try:
        result = execute_full_assessment(
            assessment_id=assessment_id,
            organization=assessment[
                "organization"
            ],
        )

        website = result[
            "website"
        ]

        location_result = result[
            "location"
        ]

        if website:
            website_message = (
                " Website candidate: "
                f"{website['root_domain']} "
                f"({website['confidence']}% confidence)."
            )

        else:
            website_message = (
                " No reliable website candidate "
                "was identified."
            )

        best_location = None

        if location_result:
            best_location = (
                location_result.get(
                    "best_candidate"
                )
            )

        if best_location:
            location_message = (
                " Location candidate: "
                f"{best_location['city'] or 'Unknown city'}, "
                f"{best_location['country'] or 'Unknown country'} "
                f"({best_location['confidence']}% confidence)."
            )

        else:
            location_message = (
                " No public location candidate "
                "was identified."
            )

        message = (
            "Full assessment completed. "
            f"{result['discovery']['processed_results']} "
            "public results processed, "
            f"{result['correlation']['processed']} "
            "assets correlated, "
            f"{result['evidence']['processed']} "
            "candidates analyzed, "
            f"{result['findings']['generated']} "
            "findings generated, "
            f"{result['discovery'].get('public_accounts', 0)} "
            "public account candidates observed, "
            f"{result['discovery'].get('authoritative_references', 0)} "
            "authoritative references observed."
            + website_message
            + location_message
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                message=message,
            )
        )

    except Exception as error:
        update_assessment_status(
            assessment_id,
            "READY",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Full assessment failed: "
                    + str(error)
                ),
            )
        )


@app.route(
    "/assessment/<assessment_id>/identity/run",
    methods=["POST"],
)
def run_identity_discovery(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        return "Assessment not found.", 404

    if not assessment["authorized"]:
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error="Authorization is required.",
            )
        )

    try:
        update_assessment_status(
            assessment_id,
            "DISCOVERING",
        )

        result = discover_organization_identity(
            assessment_id=assessment_id,
            organization=assessment[
                "organization"
            ],
        )

        update_assessment_status(
            assessment_id,
            "IDENTITY_READY",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                message=(
                    "Identity discovery completed. "
                    f"{result['processed_results']} "
                    "public results processed, "
                    f"{result.get('public_accounts', 0)} "
                    "public account candidates stored, "
                    f"{result.get('authoritative_references', 0)} "
                    "authoritative references stored."
                ),
            )
        )

    except Exception as error:
        update_assessment_status(
            assessment_id,
            "READY",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Identity discovery failed: "
                    + str(error)
                ),
            )
        )


@app.route(
    "/assessment/<assessment_id>/correlate",
    methods=["POST"],
)
def run_correlation(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        return "Assessment not found.", 404

    if not assessment["authorized"]:
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error="Authorization is required.",
            )
        )

    try:
        update_assessment_status(
            assessment_id,
            "CORRELATING",
        )

        result = correlate_assessment(
            assessment_id=assessment_id,
            organization=assessment[
                "organization"
            ],
        )

        update_assessment_status(
            assessment_id,
            "CORRELATED",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                message=(
                    "Correlation completed. "
                    f"{result['processed']} "
                    "assets analyzed."
                ),
            )
        )

    except Exception as error:
        update_assessment_status(
            assessment_id,
            "IDENTITY_READY",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Correlation failed: "
                    + str(error)
                ),
            )
        )


@app.route(
    "/assessment/<assessment_id>/evidence/run",
    methods=["POST"],
)
def run_evidence_analysis(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        return "Assessment not found.", 404

    if not assessment["authorized"]:
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error="Authorization is required.",
            )
        )

    try:
        update_assessment_status(
            assessment_id,
            "ANALYZING_EVIDENCE",
        )

        result = analyze_assessment_evidence(
            assessment_id=assessment_id,
            organization=assessment[
                "organization"
            ],
        )

        update_assessment_status(
            assessment_id,
            "EVIDENCE_READY",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                message=(
                    "Evidence analysis completed. "
                    f"{result['processed']} "
                    "candidates analyzed."
                ),
            )
        )

    except Exception as error:
        update_assessment_status(
            assessment_id,
            "CORRELATED",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Evidence analysis failed: "
                    + str(error)
                ),
            )
        )


@app.route(
    "/assessment/<assessment_id>/location/run",
    methods=["POST"],
)
def run_location_intelligence(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        return "Assessment not found.", 404

    if not assessment["authorized"]:
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error="Authorization is required.",
            )
        )

    if assessment["status"] not in {
        "EVIDENCE_READY",
        "LOCATION_READY",
        "FINDINGS_READY",
    }:
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Complete Evidence Analysis before "
                    "running Location Intelligence."
                ),
            )
        )

    try:
        update_assessment_status(
            assessment_id,
            "LOCATING",
        )

        primary_website = (
            get_primary_website(
                assessment_id
            )
        )

        result = discover_public_location(
            organization=assessment[
                "organization"
            ],
            primary_website=primary_website,
        )

        best_candidate = None

        if result:
            best_candidate = result.get(
                "best_candidate"
            )

        update_assessment_status(
            assessment_id,
            "LOCATION_READY",
        )

        if best_candidate:
            message = (
                "Location intelligence completed. "
                "Public location candidate: "
                f"{best_candidate['city'] or 'Unknown city'}, "
                f"{best_candidate['country'] or 'Unknown country'} "
                f"({best_candidate['confidence']}% confidence)."
            )

        else:
            message = (
                "Location intelligence completed. "
                "No sufficiently supported public "
                "location candidate was identified."
            )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                message=message,
            )
        )

    except Exception as error:
        update_assessment_status(
            assessment_id,
            "EVIDENCE_READY",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Location intelligence failed: "
                    + str(error)
                ),
            )
        )


@app.route(
    "/assessment/<assessment_id>/findings/run",
    methods=["POST"],
)
def run_findings(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        return "Assessment not found.", 404

    if not assessment["authorized"]:
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error="Authorization is required.",
            )
        )

    if assessment["status"] not in {
        "LOCATION_READY",
        "FINDINGS_READY",
    }:
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Run Location Intelligence before "
                    "generating Findings."
                ),
            )
        )

    try:
        update_assessment_status(
            assessment_id,
            "GENERATING_FINDINGS",
        )

        result = generate_findings(
            assessment_id
        )

        update_assessment_status(
            assessment_id,
            "FINDINGS_READY",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                message=(
                    "Findings generated. "
                    f"{result['generated']} "
                    "findings created."
                ),
            )
        )

    except Exception as error:
        update_assessment_status(
            assessment_id,
            "LOCATION_READY",
        )

        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Findings generation failed: "
                    + str(error)
                ),
            )
        )


@app.route(
    "/assessment/<assessment_id>/report",
)
def view_report(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        return "Assessment not found.", 404

    if assessment["status"] != "FINDINGS_READY":
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Generate Findings before "
                    "creating the report."
                ),
            )
        )

    context = build_report_context(
        assessment_id
    )

    html = render_template(
        "report.html",
        **context,
    )

    save_report_html(
        assessment_id,
        html,
    )

    return html


@app.route(
    "/assessment/<assessment_id>/report/download",
)
def download_report(
    assessment_id,
):
    assessment = get_assessment(
        assessment_id
    )

    if assessment is None:
        return "Assessment not found.", 404

    if assessment["status"] != "FINDINGS_READY":
        return redirect(
            url_for(
                "assessment_dashboard",
                assessment_id=assessment_id,
                error=(
                    "Generate Findings before "
                    "downloading the report."
                ),
            )
        )

    context = build_report_context(
        assessment_id
    )

    html = render_template(
        "report.html",
        **context,
    )

    report_path = save_report_html(
        assessment_id,
        html,
    )

    return send_file(
        report_path,
        mimetype="text/html",
        as_attachment=True,
        download_name=(
            f"artemis_scope_{assessment_id}.html"
        ),
    )


if __name__ == "__main__":
    init_database()

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=False,
    )
